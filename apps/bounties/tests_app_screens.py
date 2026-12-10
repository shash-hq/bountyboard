"""The restyled app screens: the board's defaults, the badges on cards, the price hint, the tab bar,
the no-JavaScript confirmations and the helpers behind them."""
import re
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import StaffSource
from apps.accounts.testing import create_verified_user
from apps.bounties import services
from apps.bounties.models import Bounty, BountyStatus, Category
from apps.bounties.ui import PRICE_HINT_MIN_DONE, _percentile, due_label, initials, price_hints

PW = "pw-for-tests-123"


def mk(poster, title="A perfectly ordinary task", hours=30, reward=150, category=Category.ERRANDS):
    b = Bounty(poster=poster, title=title, description="Twenty characters of text here.", category=category,
               reward=reward, deadline=timezone.now() + timedelta(hours=hours))
    b.save()
    return b


class BoardTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.me = create_verified_user("viewer", "viewer@example.org", PW)
        self.poster = create_verified_user("poster", "poster@example.org", PW, campus=True)
        self.client.force_login(self.me)

    def titles(self, query=""):
        return [b.title for b in self.client.get(reverse("board") + query).context["bounties"]]

    def test_default_is_open_tasks_only_ending_soonest_first(self):
        mk(self.poster, "Later one", hours=60)
        mk(self.poster, "Sooner one", hours=5)
        done = mk(self.poster, "Finished one")
        Bounty.objects.filter(pk=done.pk).update(status=BountyStatus.CANCELLED)
        r = self.client.get(reverse("board"))
        self.assertEqual([b.title for b in r.context["bounties"]], ["Sooner one", "Later one"])
        self.assertEqual(r.context["sort"], "deadline_soon")
        self.assertContains(r, "Ending soon")

    def test_open_only_is_a_plain_link_that_shows_every_status_and_back(self):
        done = mk(self.poster, "Cancelled one")
        Bounty.objects.filter(pk=done.pk).update(status=BountyStatus.CANCELLED)
        r = self.client.get(reverse("board"))
        self.assertContains(r, 'class="open-switch num" href="?status=all"')
        self.assertContains(r, ">Open only</a>")
        self.assertIn("Cancelled one", self.titles("?status=all"))
        r = self.client.get(reverse("board") + "?status=all")
        self.assertContains(r, ">All tasks</a>")
        self.assertContains(r, 'href="?"')   # and back to open only

    def test_the_header_counts_open_tasks_and_those_ending_today(self):
        mk(self.poster, hours=1)
        mk(self.poster, hours=24 * 5)
        r = self.client.get(reverse("board"))
        self.assertEqual(r.context["open_total"], 2)
        self.assertLessEqual(r.context["ending_today"], 2)
        self.assertContains(r, "2 open, ")

    def test_category_chips_are_links_that_keep_the_other_filters(self):
        r = self.client.get(reverse("board") + "?q=abc&sort=newest")
        urls = {c["label"]: c["url"] for c in r.context["chips"]}
        self.assertEqual(set(urls), {"All", *Category.labels})
        self.assertIn("category=Tech", urls["Tech"])
        self.assertIn("q=abc", urls["Tech"])
        self.assertIn("sort=newest", urls["Tech"])
        self.assertNotIn("category", urls["All"])

    def test_search_still_filters(self):
        mk(self.poster, "Print and bind forty pages")
        mk(self.poster, "Fix my build")
        self.assertEqual(self.titles("?q=print"), ["Print and bind forty pages"])

    def test_cards_show_a_check_for_verified_posters_and_a_staff_chip_only_with_both(self):
        staff = create_verified_user("staffer", "staffer@example.org", PW, campus=True)
        staff.staff_source, staff.staff_since = StaffSource.MODERATOR, timezone.now()   # as a moderator's grant leaves it
        staff.save(update_fields=["staff_source", "staff_since"])
        plain = create_verified_user("plainone", "plainone@example.org", PW)
        mk(self.poster, "By a verified student")
        mk(staff, "By a staff member")
        mk(plain, "By an unverified user")
        html = self.client.get(reverse("board")).content.decode()
        card = lambda title: re.search(r'<a class="task-card".*?</a>', html[html.index(title) - 600:], re.S).group(0)
        self.assertIn('aria-label="Campus verified"', card("By a verified student"))
        self.assertIn('class="staff-chip">Staff', card("By a staff member"))
        self.assertNotIn("Campus verified", card("By an unverified user"))
        self.assertNotIn("staff-chip", card("By an unverified user"))

    def test_the_whole_card_is_one_link_with_no_nested_controls(self):
        mk(self.poster)
        html = self.client.get(reverse("board")).content.decode()
        card = re.search(r'<a class="task-card".*?</a>', html, re.S).group(0)
        self.assertNotIn("<button", card)
        self.assertEqual(card.count("<a "), 1)

    def test_recently_viewed_sits_below_the_list_in_the_quiet_caption_style(self):
        b = mk(self.poster, "Look at me")
        self.client.get(b.get_absolute_url())
        html = self.client.get(reverse("board")).content.decode()
        self.assertGreater(html.index('class="recent-strip"'), html.index('class="bounty-grid"'))


class DueLabelTests(TestCase):
    def test_labels(self):
        now = timezone.make_aware(timezone.datetime(2026, 12, 9, 9, 0))
        d = lambda **kw: due_label(now + timedelta(**kw), now)
        self.assertEqual(d(minutes=40), ("40 min left", True))
        self.assertEqual(d(seconds=20), ("1 min left", True))
        self.assertEqual(d(minutes=119), ("1 hour left", True))
        self.assertEqual(d(hours=3), ("3 hours left", True))
        self.assertEqual(d(hours=11, minutes=59), ("11 hours left", True))
        self.assertEqual(d(hours=12), ("Tonight 9 pm", False))
        self.assertEqual(d(hours=24), ("Tomorrow 9 am", False))
        self.assertEqual(d(hours=38, minutes=59), ("Tomorrow 11:59 pm", False))
        self.assertEqual(d(days=3), ("Sat, 9 am", False))
        self.assertEqual(d(days=11), ("20 Dec", False))

    def test_initials(self):
        self.assertEqual([initials(n) for n in ("meera_biotech", "Aman Kumar", "dev", "sr", "")], ["MB", "AK", "DE", "SR", "?"])


class PriceHintTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.poster = create_verified_user("hintposter", "hp@example.org", PW, campus=True)
        self.doer = create_verified_user("hintdoer", "hd@example.org", PW, campus=True)

    def finish(self, reward, category=Category.DESIGN):
        b = mk(self.poster, reward=reward, category=category)
        c = services.create_claim(b.pk, self.doer, "I can do this one, sorry for the rush.")
        services.accept_claim(c.pk, self.poster)
        services.mark_bounty_done(b.pk, self.poster)

    def test_no_hint_below_ten_finished_tasks(self):
        for r in range(100, 100 + 100 * (PRICE_HINT_MIN_DONE - 1), 100):
            self.finish(r)
        self.assertEqual(price_hints(), {})

    def test_hint_is_the_25th_to_75th_percentile_of_done_rewards_at_ten(self):
        rewards = [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000]
        for r in rewards:
            self.finish(r)
        self.assertEqual(price_hints()[Category.DESIGN], (320, 780))
        self.assertEqual(_percentile(rewards, 0.25), 325.0)
        self.client.force_login(self.poster)
        r = self.client.get(reverse("bounties:create"))
        self.assertEqual(r.context["price_hints"][Category.DESIGN], [320, 780])
        self.assertContains(r, 'id="price-hints"')

    def test_only_done_tasks_count_and_other_categories_stay_without_a_hint(self):
        for r in range(100, 1100, 100):
            self.finish(r, Category.TECH)
        open_one = mk(self.poster, reward=10000, category=Category.TECH)
        self.assertNotIn(Category.DESIGN, price_hints())
        self.assertEqual(price_hints()[Category.TECH], (320, 780))
        self.assertEqual(open_one.status, BountyStatus.OPEN)


class TabBarTests(TestCase):
    def setUp(self):
        self.user = create_verified_user("tabby", "tabby@example.org", PW, campus=True)

    def test_signed_in_pages_have_the_five_item_tab_bar_with_the_raised_post_button(self):
        self.client.force_login(self.user)
        html = self.client.get(reverse("board")).content.decode()
        bar = re.search(r'<nav class="tabbar".*?</nav>', html, re.S).group(0)
        self.assertEqual(bar.count("<a "), 5)
        self.assertIn(reverse("bounties:create"), bar)
        self.assertIn(reverse("me") + "#inbox", bar)
        self.assertIn('class="tab-post"', bar)
        self.assertRegex(bar, r'aria-current="page"[^>]*>.*?Board')

    def test_the_inbox_shows_the_unread_count(self):
        other = create_verified_user("other1", "other1@example.org", PW, campus=True)
        b = mk(self.user)
        services.create_claim(b.pk, other, "I can do this one, sorry for the rush.")
        self.client.force_login(self.user)
        bar = re.search(r'<nav class="tabbar".*?</nav>', self.client.get(reverse("board")).content.decode(), re.S).group(0)
        self.assertRegex(bar, r'class="count-dot">1<span class="sr"> unread</span>')

    def test_anonymous_visitors_get_no_tab_bar(self):
        self.assertNotContains(self.client.get(reverse("landing")), 'class="tabbar"')
        self.assertNotContains(self.client.get(reverse("accounts:login")), 'class="tabbar"')


class ConfirmationTests(TestCase):
    """Cancelling, finishing, accepting, rejecting and withdrawing need a second step, with JavaScript off."""

    def setUp(self):
        self.poster = create_verified_user("cposter", "cposter@example.org", PW, campus=True)
        self.claimant = create_verified_user("cclaimant", "cclaimant@example.org", PW, campus=True)
        self.bounty = mk(self.poster)
        self.claim = services.create_claim(self.bounty.pk, self.claimant, "I can do this one, sorry for the rush.")

    def test_the_poster_page_uses_details_not_dialogs(self):
        self.client.force_login(self.poster)
        html = self.client.get(self.bounty.get_absolute_url()).content.decode()
        self.assertNotIn("onclick", html)
        self.assertEqual(html.count('<details class="confirm'), 3)   # cancel task, accept, reject
        for url in (reverse("bounties:cancel", args=[self.bounty.pk]), reverse("claim_accept", args=[self.claim.pk]), reverse("claim_reject", args=[self.claim.pk])):
            self.assertIn(f'action="{url}"', html)

    def test_the_claimant_can_withdraw_through_a_confirmation(self):
        self.client.force_login(self.claimant)
        html = self.client.get(self.bounty.get_absolute_url()).content.decode()
        self.assertIn(f'action="{reverse("claim_withdraw", args=[self.claim.pk])}"', html)
        self.assertIn('<details class="confirm', html)

    def test_me_lists_use_confirmations_too(self):
        self.client.force_login(self.poster)
        html = self.client.get(reverse("me")).content.decode()
        self.assertNotIn("onclick", html)
        self.assertIn('<details class="confirm', html)

    def test_the_underlying_post_still_works(self):
        self.client.force_login(self.poster)
        self.client.post(reverse("bounties:cancel", args=[self.bounty.pk]))
        self.bounty.refresh_from_db()
        self.assertEqual(self.bounty.status, BountyStatus.CANCELLED)


class LeftOutThingsTests(TestCase):
    """No ratings, no 'paid on time', no meet-at, no Save task, no DELIVERED or DISPUTED anywhere."""

    def test_the_screens_do_not_promise_what_the_backend_cannot_do(self):
        user = create_verified_user("lefty", "lefty@example.org", PW, campus=True)
        b = mk(user)
        self.client.force_login(user)
        for url in (reverse("board"), b.get_absolute_url(), reverse("bounties:create"), reverse("me")):
            html = self.client.get(url).content.decode()
            for banned in ("★", "paid on time", "Save task", "DELIVERED", "DISPUTED", "Meet at", "ratings"):
                self.assertNotIn(banned, html, f"{banned!r} on {url}")
