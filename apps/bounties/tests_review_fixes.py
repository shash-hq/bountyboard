"""Fixes from the review of the restyled app screens."""
import re
from datetime import timedelta

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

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
        self.assertEqual(self.when(2026, 12, 20, 9, 0), "20 Dec, 9 am")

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
