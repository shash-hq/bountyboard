"""Fixes from the review of the restyled app screens."""
import re
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import Group
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.forms import ContactHandleForm
from apps.accounts.testing import create_verified_user
from apps.bounties import services, ui
from apps.bounties.models import Bounty

PW = "pw-for-tests-123"


def person(name, **kwargs):
    kwargs.setdefault("campus", True)
    return create_verified_user(name, f"{name}@example.org", PW, **kwargs)


def task(poster, title="A task to pitch on", hours=48):
    b = Bounty(poster=poster, title=title, description="Twenty characters of text here.", category="Tech",
               reward=300, deadline=timezone.now() + timedelta(hours=hours))
    b.save()
    return b


def static(path):
    return (settings.BASE_DIR / "static" / path).read_text()


class StickyPitchBarTests(TestCase):
    """The bar is a plain anchor without JavaScript; app.js hides it while the form is on screen."""

    def test_the_bar_is_an_anchor_to_the_form_and_carries_the_hooks(self):
        poster, viewer = person("sticky_poster"), person("sticky_viewer")
        self.client.force_login(viewer)
        html = self.client.get(task(poster).get_absolute_url()).content.decode()
        self.assertIn('<a href="#pitch" class="btn-main bar-cta" data-focus-pitch>', html)
        self.assertIn('id="pitch"', html)
        self.assertIn("data-pitch-bar", html)
        self.assertIn("data-pitch-form", html)
        self.assertIn("IntersectionObserver", static("js/app.js"))
        self.assertIn(".bottom-bar[hidden] { display: none; }", static("css/pages.css"))


def at(*args):
    return timezone.make_aware(timezone.datetime(*args))


class DateFormatTests(SimpleTestCase):
    NOW = at(2026, 12, 9, 12, 0)  # a Wednesday

    def when(self, *args):
        return ui.when(at(*args), self.NOW)

    def test_times_are_lowercase_without_dots_or_zero_minutes(self):
        self.assertEqual(ui.clock(at(2026, 12, 9, 16, 59)), "4:59 pm")
        self.assertEqual(ui.clock(at(2026, 12, 9, 18, 0)), "6 pm")
        self.assertEqual(ui.clock(at(2026, 12, 9, 0, 5)), "12:05 am")

    def test_ahead_of_now(self):
        self.assertEqual(self.when(2026, 12, 9, 15, 0), "Today 3 pm")
        self.assertEqual(self.when(2026, 12, 9, 21, 0), "Tonight 9 pm")
        self.assertEqual(self.when(2026, 12, 10, 16, 59), "Tomorrow 4:59 pm")
        self.assertEqual(self.when(2026, 12, 11, 14, 59), "Fri, 2:59 pm")
        self.assertEqual(self.when(2026, 12, 20, 9, 0), "20 Dec")

    def test_the_past(self):
        self.assertEqual(self.when(2026, 12, 9, 11, 59), "just now")
        self.assertEqual(self.when(2026, 12, 9, 10, 0), "2h ago")
        self.assertEqual(self.when(2026, 12, 6, 12, 0), "3d ago")
        self.assertEqual(self.when(2026, 11, 13, 12, 0), "13 Nov")

    def test_dates_name_the_year_only_when_it_is_not_this_one(self):
        self.assertEqual(ui.day(at(2026, 12, 13, 8, 0), self.NOW), "13 Dec")
        self.assertEqual(ui.day(at(2027, 12, 9, 8, 0), self.NOW), "9 Dec 2027")
        self.assertEqual(ui.month(at(2026, 12, 13, 8, 0)), "Dec 2026")

    def test_no_template_formats_a_date_any_other_way(self):
        banned = re.compile(r"\|\s*(date|time|timesince|timeuntil)\b|\{\{\s*(?!form\.)[\w.]*(_at|_on|deadline|date_joined|staff_since)\s*\}\}")
        for path in (settings.BASE_DIR / "templates").rglob("*.html"):
            with self.subTest(path=path.name):
                self.assertIsNone(banned.search(path.read_text()))


class DatesOnPagesTests(TestCase):
    def test_no_page_shows_a_django_default_time(self):
        poster, claimant = person("date_poster"), person("date_claimant")
        b = task(poster)
        services.create_claim(b.pk, claimant, "I can do this one this week.")
        self.client.force_login(poster)
        for url in (reverse("board"), b.get_absolute_url(), reverse("me")):
            html = self.client.get(url).content.decode()
            self.assertNotRegex(html, r"[ap]\.m\.", url)

    def test_the_due_value_never_wraps(self):
        self.assertIn(".facts dd { white-space: nowrap;", static("css/pages.css"))


class NameTests(TestCase):
    def setUp(self):
        self.named = person("meera_biotech", first_name="Meera", last_name="Nair")
        self.plain = person("dev_s")

    def test_full_name_card_name_and_the_fallback(self):
        self.assertEqual((self.named.display_name, self.named.card_name), ("Meera Nair", "Meera N."))
        self.assertEqual((self.plain.display_name, self.plain.card_name), ("dev_s", "dev_s"))
        self.assertEqual(self.named.staff_name, "Meera Nair (@meera_biotech)")
        self.assertEqual(self.plain.staff_name, "dev_s")

    def test_pages_use_the_name_when_set(self):
        b = task(self.named)
        self.client.force_login(self.plain)
        board = self.client.get(reverse("board")).content.decode()
        self.assertIn('<span class="task-by">Meera N.</span>', board)
        self.assertNotIn("Meera Nair", board)
        page = self.client.get(b.get_absolute_url()).content.decode()
        self.assertIn("Meera Nair sees your pitch", page)
        self.assertNotIn("meera_biotech", page)
        self.client.force_login(self.named)
        self.assertContains(self.client.get(reverse("me")), '<h1 class="ez me-name">Meera Nair</h1>')

    def test_pages_fall_back_to_the_username(self):
        b = task(self.plain)
        self.client.force_login(self.named)
        self.assertContains(self.client.get(reverse("board")), '<span class="task-by">dev_s</span>')
        self.assertContains(self.client.get(b.get_absolute_url()), "dev_s sees your pitch")

    def test_notifications_use_the_name(self):
        b = task(self.plain)
        services.create_claim(b.pk, self.named, "I can do this one this week.")
        self.assertTrue(self.plain.notifications.get().message.startswith("Meera N. pitched for"))

    def test_the_settings_form_saves_names(self):
        self.client.force_login(self.plain)
        self.client.post(reverse("accounts:contact_handle"), {"first_name": "  Devika ", "last_name": "D'Souza-Rao"})
        self.plain.refresh_from_db()
        self.assertEqual((self.plain.first_name, self.plain.last_name), ("Devika", "D'Souza-Rao"))
        self.client.post(reverse("accounts:contact_handle"), {"first_name": "", "last_name": ""})
        self.plain.refresh_from_db()
        self.assertEqual(self.plain.display_name, "dev_s")

    def test_a_name_cannot_carry_contact_details(self):
        self.client.force_login(self.plain)
        for bad in ("98765 43210", "me@example.org", "www.example.com", "t.me/dev", "..."):
            r = self.client.post(reverse("accounts:contact_handle"), {"first_name": bad})
            self.assertEqual(r.status_code, 200, bad)
            self.assertTrue(r.context["form"].errors["first_name"], bad)
        self.plain.refresh_from_db()
        self.assertEqual(self.plain.first_name, "")


class InboxTests(TestCase):
    def setUp(self):
        self.poster = person("inbox_poster")
        self.client.force_login(self.poster)

    def pitch(self, title, count=1):
        b = task(self.poster, title)
        for i in range(count):
            services.create_claim(b.pk, person(f"pitcher{b.pk}_{i}"), "I can do this one this week.")
        return b

    def inbox(self):
        html = self.client.get(reverse("me")).content.decode()
        return html[html.index('id="inbox"'):html.index('id="account-h"') if 'id="account-h"' in html else None]

    def test_the_title_is_the_link_in_curly_quotes(self):
        b = self.pitch("Fix Alice's <b>poster</b> 'draft'")
        html = self.inbox()
        self.assertIn(f'\u201c<a href="{b.get_absolute_url()}">Fix Alice&#x27;s &lt;b&gt;poster&lt;/b&gt; &#x27;draft&#x27;</a>\u201d', html)
        self.assertNotIn("View task", html)
        self.assertNotIn("New:", html)
        self.assertIn('<span class="sr">Unread: </span>', html)
        self.assertIn('class="unread-dot"', html)

    def test_the_tab_badge_stops_at_nine(self):
        self.pitch("Nine pitches on this one", 9)
        self.assertContains(self.client.get(reverse("board")), '<span class="count-dot">9<span class="sr"> unread')
        self.pitch("Two more on this one", 2)
        self.assertContains(self.client.get(reverse("board")), '<span class="count-dot">9+<span class="sr"> unread', count=2)


class HeaderTests(TestCase):
    def setUp(self):
        self.user = person("header_user")
        self.client.force_login(self.user)

    def header(self, url):
        html = self.client.get(url).content.decode()
        return html[html.index("<header class=\"site-header"):html.index("</header>", html.index("<header class=\"site-header"))]

    def test_the_header_has_the_sound_toggle_and_no_log_out(self):
        head = self.header(reverse("board"))
        self.assertIn("data-sound-toggle", head)
        self.assertNotIn("Log out", head)
        self.assertNotIn(reverse("accounts:logout"), head)

    def test_log_out_lives_on_me(self):
        self.assertContains(self.client.get(reverse("me")), f'action="{reverse("accounts:logout")}"')

    def test_the_boards_own_speaker_and_avatar_are_phone_only(self):
        self.assertContains(self.client.get(reverse("board")), '<div class="app-top-actions bar-mobile-only">')

    @override_settings(DEBUG=False)
    def test_no_styleguide_link_without_debug(self):
        for url in (reverse("board"), reverse("me"), reverse("pages:about")):
            self.assertNotContains(self.client.get(url), "Styleguide")
        self.client.logout()
        for url in (reverse("pages:about"), reverse("landing")):
            self.assertNotContains(self.client.get(url), "Styleguide")

    @override_settings(DEBUG=True)
    def test_the_styleguide_link_shows_in_debug(self):
        self.assertContains(self.client.get(reverse("pages:about")), ">Styleguide</a>")


class PitchNoteTests(TestCase):
    NOTE = "Contact details are shared with both of you only after you accept a pitch."
    VERIFY = "You can accept pitches once your campus identity is verified."

    def page(self, poster, pitches):
        b = task(poster)
        for i in range(pitches):
            services.create_claim(b.pk, person(f"note{b.pk}_{i}"), "I can do this one this week.")
        self.client.force_login(poster)
        return self.client.get(b.get_absolute_url()).content.decode()

    def test_the_contact_note_shows_once_above_the_pitches(self):
        html = self.page(person("note_poster"), 3)
        self.assertEqual(html.count(self.NOTE), 1)
        self.assertLess(html.index(self.NOTE), html.index('<article class="claim-item'))
        self.assertNotIn(self.VERIFY, html)

    def test_an_unverified_poster_is_told_once_too(self):
        html = self.page(person("note_unverified", campus=False), 1)
        self.assertEqual((html.count(self.NOTE), html.count(self.VERIFY)), (1, 1))

    def test_no_pitches_no_note(self):
        self.assertNotIn(self.NOTE, self.page(person("note_empty"), 0))


class SafeAreaTests(TestCase):
    def test_content_clears_the_tab_bar_and_the_home_indicator(self):
        css = static("css/pages.css")
        self.assertIn(".has-tabbar { padding-bottom: calc(var(--tabbar-h) + var(--safe-bottom)); }", css)
        self.assertIn("height: calc(var(--tabbar-h) + var(--safe-bottom))", css)
        self.assertContains(self.client.get(reverse("pages:about")), "viewport-fit=cover")


class NameRuleTests(TestCase):
    def setUp(self):
        self.user = person("rules_user")

    def errors(self, value, field="first_name"):
        form = ContactHandleForm({field: value}, instance=self.user)
        form.is_valid()
        return form.errors.get(field), form.cleaned_data.get(field)

    def test_real_names_are_accepted(self):
        for name in ("K. Ramesh", "D'Souza", "D’Souza", "Mary-Ann", "शशांक रंजन", "கார்த்திக்", "K.Ramesh", "Zöe"):
            self.assertEqual(self.errors(name), (None, name), name)

    def test_spaces_are_trimmed_and_collapsed(self):
        self.assertEqual(self.errors("  Mary    Ann  ")[1], "Mary Ann")

    def test_contact_details_are_rejected(self):
        for bad in ("9876543210", "+91 98765 43210", "९८७६", "me@example.org", "@handle",
                    "https://example.com", "www.example", "example.com", "t.me", "Ramesh+"):
            self.assertTrue(self.errors(bad)[0], bad)

    def test_forty_characters_per_field(self):
        for field in ("first_name", "last_name"):
            self.assertIsNone(self.errors("a" * 40, field)[0])
            self.assertTrue(self.errors("a" * 41, field)[0])

    def test_a_card_initial_keeps_its_vowel_sign(self):
        self.user.first_name, self.user.last_name = "अमन", "सिंह"
        self.assertEqual(self.user.card_name, "अमन सिं.")


class NotificationWordingTests(TestCase):
    """New messages use the app's words (task, pitch). Stored rows are never rewritten."""

    def test_every_kind_a_task_can_produce(self):
        poster = person("word_poster", first_name="Meera", last_name="Nair")
        dev = person("word_dev", first_name="Dev", last_name="Sharma")
        other = person("word_other")
        b = task(poster, "Clean up slides")
        services.create_claim(b.pk, dev, "I can do this one this week.")
        self.assertEqual(poster.notifications.get().message,
                         "Dev S. pitched for “Clean up slides”. Open the task to review pitches.")
        mine = services.create_claim(b.pk, other, "I can do this one this week.")
        services.withdraw_claim(mine.pk, other)
        claim = b.claims.get(claimant=dev)
        services.accept_claim(claim.pk, poster)
        services.mark_bounty_done(b.pk, poster)
        cancelled = task(poster, "Print a record")
        services.create_claim(cancelled.pk, dev, "I can do this one this week.")
        services.cancel_bounty(cancelled.pk, poster)
        lapsed = task(poster, "Lapsed one")
        services.create_claim(lapsed.pk, dev, "I can do this one this week.")
        services.expire_bounty(lapsed.pk, now=timezone.now() + timedelta(days=30))
        messages = [n.message for u in (poster, dev) for n in u.notifications.all()]
        self.assertGreater(len(messages), 6)
        for message in messages:
            self.assertNotRegex(message, r"(?i)\b(claim|claimed|bounty|bounties)\b")


class PhoneHeaderTests(TestCase):
    """Below 900px a signed-in page has the wordmark and speaker in the header and the tab bar, nothing else."""

    def test_the_header_hides_its_links_and_button_on_phones(self):
        self.assertIn(".app-header .nav-links, .app-header .nav-actions > a { display: none; }", static("css/pages.css"))
        self.client.force_login(person("phone_user"))
        for name in ("accounts:contact_handle", "pages:about", "accounts:renew"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertIn('class="site-header app-header"', html, name)
            self.assertIn('class="tabbar"', html, name)

    def test_desk_and_identity_stay_reachable_from_me(self):
        verifier = person("phone_verifier")
        verifier.groups.add(Group.objects.get(name="Verifiers"))
        self.client.force_login(verifier)
        account = self.client.get(reverse("me")).content.decode().split('id="account-h"')[1].split("</section>")[0]
        self.assertIn(reverse("accounts:desk"), account)
        self.assertNotIn(reverse("accounts:mod_index"), account)
