"""Fixes from the review of the restyled app screens."""
from datetime import timedelta

from django.conf import settings
from django.test import TestCase
from django.utils import timezone

from apps.accounts.testing import create_verified_user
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
