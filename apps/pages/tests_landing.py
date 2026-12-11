"""The public landing page shows how many tasks are open and, per task, a category, a reward and a
coarse deadline. It must never show anything that identifies a real task or person."""
import json
import re
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.testing import create_verified_user
from apps.bounties import services
from apps.bounties.models import Bounty, BountyStatus, Category
from apps.bounties.ui import CATEGORY_COLORS
from apps.pages import landing as landing_mod
from apps.pages.landing import apnumber, coarse_deadline, inr, reward_range

SECRET_TITLE = "Zq-secret-title-7391"
SECRET_DESC = "Zq-secret-description-5528 that nobody outside the board may read"
POSTER = "zq_poster_8842"
POSTER_EMAIL = "zq.poster.8842@example.org"


def make_bounty(poster, hours=30, reward=150, category=Category.ERRANDS, title="A perfectly ordinary task", **kw):
    b = Bounty(poster=poster, title=title, description=SECRET_DESC if title == SECRET_TITLE else "Twenty characters of text here.",
               category=category, reward=reward, deadline=timezone.now() + timedelta(hours=hours), **kw)
    b.save()
    return b


class LandingTestBase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.poster = create_verified_user(POSTER, POSTER_EMAIL, "pw-for-tests-123", campus=True)

    def get(self):
        return self.client.get(reverse("landing"))


class NoLeakTests(LandingTestBase):
    def test_no_title_description_poster_or_id_appears_anywhere_in_the_response(self):
        b = make_bounty(self.poster, title=SECRET_TITLE)
        claimer = create_verified_user("zq_claimant_1", "zq.claimant@example.org", "pw-for-tests-123", campus=True)
        services.create_claim(b.pk, claimer, "I would like to do this task for you.")
        with override_settings(LANDING_BOARD_MIN_OPEN=1):
            body = self.get().content.decode()
        for secret in (SECRET_TITLE, "secret-title", SECRET_DESC, "Zq-secret-description", POSTER, POSTER_EMAIL,
                       "zq_claimant_1", "zq.claimant", b.slug, str(b.get_absolute_url())):
            self.assertNotIn(secret, body)
        # the json_script payload carries only category, reward and a coarse deadline
        payload = json.loads(re.search(r'<script id="landing-data" type="application/json">(.*?)</script>', body, re.S).group(1))
        for task in payload["tasks"]:
            self.assertEqual(set(task), {"c", "r", "d"})
        for note in payload["notices"]:
            self.assertEqual(set(note), {"c", "r"})

    def test_the_query_never_selects_those_columns(self):
        make_bounty(self.poster, title=SECRET_TITLE)
        with CaptureQueriesContext(connection) as ctx:
            self.get()
        for q in ctx.captured_queries:
            select = q["sql"].split(" FROM ")[0]
            if "COUNT" in select:
                continue
            for column in ("title", "description", "poster_id", '"id"', "slug"):
                self.assertNotIn(column, select)


class WhatCountsAsOpenTests(LandingTestBase):
    def payload(self, min_open=1):
        with override_settings(LANDING_BOARD_MIN_OPEN=min_open):
            return self.get().context

    def test_only_open_visible_future_tasks_count(self):
        make_bounty(self.poster)                                   # counts
        make_bounty(self.poster, is_hidden=True)                   # hidden
        past = make_bounty(self.poster)
        Bounty.objects.filter(pk=past.pk).update(deadline=timezone.now() - timedelta(hours=1))   # overdue, not yet swept
        for status in (BountyStatus.CANCELLED, BountyStatus.EXPIRED):
            b = make_bounty(self.poster)
            Bounty.objects.filter(pk=b.pk).update(status=status)
        # CLAIMED and DONE need an accepted claim; build them through the service so the constraints hold
        for finish in (False, True):
            b = make_bounty(self.poster)
            c = create_verified_user(f"zq_c_{finish}", f"zq.c.{finish}@example.org", "pw-for-tests-123", campus=True)
            claim = services.create_claim(b.pk, c, "I can do this one for you, promise.")
            services.accept_claim(claim.pk, self.poster)
            if finish:
                services.mark_bounty_done(b.pk, self.poster)
        ctx = self.payload()
        self.assertEqual(ctx["open_count"], 1)
        self.assertEqual(len(ctx["payload"]["tasks"]), 1)
        self.assertEqual(len(ctx["payload"]["notices"]), 0)   # fewer than 3 open


class BoardThresholdTests(LandingTestBase):
    def seed(self, n):
        for _ in range(n):
            make_bounty(self.poster)

    def test_absent_below_the_threshold_and_present_at_it(self):
        self.seed(3)
        with override_settings(LANDING_BOARD_MIN_OPEN=4):
            body = self.get().content.decode()
        self.assertNotIn('id="board"', body)
        self.assertNotIn('href="#board"', body)
        self.assertNotIn("open right now", body)
        cache.clear()
        with override_settings(LANDING_BOARD_MIN_OPEN=3):
            body = self.get().content.decode()
        self.assertIn('id="board"', body)
        self.assertIn('href="#board"', body)

    def test_background_notices_need_three_open_tasks(self):
        self.seed(2)
        with override_settings(LANDING_BOARD_MIN_OPEN=1):
            self.assertEqual(self.get().context["payload"]["notices"], [])
        cache.clear()
        self.seed(1)
        with override_settings(LANDING_BOARD_MIN_OPEN=1):
            self.assertEqual(len(self.get().context["payload"]["notices"]), 3)

    def test_notices_are_the_eight_most_recent(self):
        self.seed(10)
        with override_settings(LANDING_BOARD_MIN_OPEN=1):
            self.assertEqual(len(self.get().context["payload"]["notices"]), 8)

    def test_blocks_are_capped_at_sixty(self):
        self.seed(3)
        with override_settings(LANDING_BOARD_MIN_OPEN=1), mock.patch.object(landing_mod, "BLOCK_LIMIT", 2):
            self.assertEqual(len(self.get().context["payload"]["tasks"]), 2)


class HeadlineTests(LandingTestBase):
    def headline(self, n):
        for _ in range(n):
            make_bounty(self.poster)
        with override_settings(LANDING_BOARD_MIN_OPEN=1):
            return re.search(r"<h2[^>]*board-h[^>]*>(.*?)</h2>", self.get().content.decode(), re.S).group(1).strip()

    def test_one_task_is_singular(self):
        self.assertEqual(self.headline(1), "1 task open right now.")

    def test_many_are_plural(self):
        self.assertEqual(self.headline(2), "2 tasks open right now.")


class ContextTests(LandingTestBase):
    def test_two_queries_then_the_cache(self):
        make_bounty(self.poster)
        with self.assertNumQueries(2):
            self.get()
        with self.assertNumQueries(0):
            self.get()
        self.assertIsNotNone(cache.get(landing_mod.CACHE_KEY))

    def test_the_cache_lasts_sixty_seconds(self):
        self.assertEqual(landing_mod.CACHE_SECONDS, 60)

    def test_cached_context_is_what_the_next_request_sees(self):
        self.get()
        make_bounty(self.poster)            # not visible until the cache expires
        self.assertEqual(self.get().context["open_count"], 0)
        cache.clear()
        self.assertEqual(self.get().context["open_count"], 1)

    def test_reward_range_comes_from_the_model_validators(self):
        self.assertEqual(reward_range(), (10, 10000))
        body = self.get().content.decode()
        self.assertIn("Tasks from ₹10 to ₹10,000.", body)

    def test_cap_word_follows_the_setting(self):
        with override_settings(OPEN_BOUNTY_CAP_CAMPUS_VERIFIED=3):
            self.assertIn("at most three open tasks", self.get().content.decode())
        cache.clear()
        with override_settings(OPEN_BOUNTY_CAP_CAMPUS_VERIFIED=12):
            self.assertIn("at most 12 open tasks", self.get().content.decode())

    def test_signed_in_users_still_go_to_the_board(self):
        self.client.force_login(self.poster)
        r = self.get()
        self.assertRedirects(r, reverse("board"), fetch_redirect_response=False)


class LinkTests(LandingTestBase):
    def test_links_go_where_the_brief_says(self):
        body = self.get().content.decode()
        login, signup, board = reverse("accounts:login"), reverse("accounts:signup"), reverse("board")
        self.assertIn(f'href="{signup}"', body)
        self.assertIn(f'href="{login}?next={board}"', body)
        for name in ("pages:about", "pages:guidelines", "pages:terms", "pages:privacy"):
            self.assertIn(f'href="{reverse(name)}"', body)


class HelperTests(TestCase):
    def test_apnumber(self):
        self.assertEqual([apnumber(n) for n in (1, 5, 9, 10)], ["one", "five", "nine", "10"])

    def test_inr_grouping(self):
        self.assertEqual([inr(n) for n in (10, 999, 1000, 10000, 150000)], ["10", "999", "1,000", "10,000", "1,50,000"])

    def test_coarse_deadline_labels(self):
        tz_now = timezone.make_aware(timezone.datetime(2026, 12, 9, 9, 0))   # 09:00 local
        d = lambda **kw: coarse_deadline(tz_now + timedelta(**kw), tz_now)
        self.assertEqual(d(minutes=30), "under an hour left")
        self.assertEqual(d(hours=3), "3 hours left")
        self.assertEqual(d(hours=9), "tonight")        # 18:00 the same day
        self.assertEqual(d(hours=7), "today")          # 16:00 the same day
        self.assertEqual(d(hours=24), "tomorrow")
        self.assertEqual(d(hours=48), "in 2 days")
        self.assertEqual(d(days=5), "this week")
        self.assertEqual(d(days=9), "over a week")


class CategoryColourTests(TestCase):
    def test_python_and_css_agree_on_every_category_colour(self):
        from pathlib import Path

        css = (Path(__file__).resolve().parents[2] / "static/css/tokens.css").read_text()
        for category, hex_ in CATEGORY_COLORS.items():
            name = f"--cat-{category.value.lower()}"
            self.assertRegex(css, rf"{name}:\s*{hex_};", category)
        self.assertEqual(set(CATEGORY_COLORS), set(Category))


class FaqInertSourceTests(TestCase):
    """The behaviour itself is checked in a browser by scripts/verify_landing.py; this guards the source."""

    def test_the_faq_script_makes_closed_panels_inert_and_aria_hidden(self):
        from pathlib import Path

        js = (Path(__file__).resolve().parents[2] / "static/js/landing.js").read_text()
        self.assertIn("setAttribute('inert', '')", js)
        self.assertIn("setAttribute('aria-hidden', 'true')", js)
        self.assertIn("removeAttribute('inert')", js)


class LoginLineTests(LandingTestBase):
    def test_the_already_have_an_account_line_links_to_login(self):
        body = self.get().content.decode()
        self.assertRegex(body, r'class="ld-have">Already have an account\? <a href="%s">Log in</a>' % reverse("accounts:login"))

    def test_the_css_shows_it_at_800px_and_below_after_the_base_rule_that_hides_it(self):
        from pathlib import Path

        css = (Path(__file__).resolve().parents[2] / "static/css/landing.css").read_text()
        base = css.index(".ld-have { display: none;")
        shown = css.index("@media (max-width: 800px) { .ld-login { display: none; } .ld-have { display: block; } }")
        self.assertLess(base, shown, "an earlier media query is overridden by the later base rule, which hid the line")


class SoundDefaultTests(SimpleTestCase):
    """A fresh profile (nothing in localStorage) starts with sound ON. scripts/verify_landing.py checks the
    behaviour in a browser, at desktop and phone widths; this guards the three places that decide it."""

    def read(self, rel):
        from pathlib import Path

        return (Path(__file__).resolve().parents[2] / rel).read_text()

    def test_the_script_defaults_to_on(self):
        self.assertIn("sound: read('bb.sound') !== 'off'", self.read("static/js/bb.js"))

    def test_the_toggle_markup_starts_pressed_with_the_sound_on_title(self):
        html = self.read("templates/partials/sound_toggle.html")
        self.assertIn('aria-pressed="true"', html)
        self.assertIn('title="Sound on. Click to mute"', html)

    def test_the_off_icon_is_hidden_until_the_toggle_is_unpressed(self):
        css = self.read("static/css/components.css")
        self.assertIn('[data-sound-toggle] .i-off, [data-motion-toggle] .i-off { display: none; }', css)
        self.assertIn('[data-sound-toggle][aria-pressed="false"] .i-off', css)


class LandingWeightTests(TestCase):
    def test_the_landing_page_does_not_load_the_app_screens_stylesheet(self):
        self.assertNotContains(self.client.get("/"), "css/pages.css")
        self.assertContains(self.client.get("/about/"), "css/pages.css")


class FallbackFontTests(SimpleTestCase):
    """Stand-in fonts for each platform, each scaled to the web font it holds the place of."""

    def test_every_stand_in_is_declared_and_in_the_stacks(self):
        css = (settings.BASE_DIR / "static/css/tokens.css").read_text()
        for family, local in (("Eczar Fallback", "Georgia Bold"), ("Eczar Fallback Android", "Noto Serif Bold"),
                              ("Anek Fallback", "Arial"), ("Anek Fallback Android", "Roboto")):
            face = re.search(r"@font-face \{\s*font-family: '" + family + r"';[^}]*\}", css)
            self.assertIsNotNone(face, family)
            for override in ("size-adjust", "ascent-override", "descent-override", "line-gap-override"):
                self.assertIn(override, face[0], family)
            self.assertIn(f"local('{local}')", face[0], family)
        self.assertIn("'Eczar', 'Eczar Fallback', 'Eczar Fallback Android', Georgia", css)
        self.assertIn("'Anek Latin', 'Anek Fallback', 'Anek Fallback Android', system-ui", css)
