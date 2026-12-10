"""Error text keeps its quiet look, but screen readers still hear that it is an error."""
import re
from pathlib import Path

from django.contrib.messages import constants
from django.contrib.messages.storage.base import Message
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

ROOT = Path(__file__).resolve().parents[2]


class ErrorAnnouncementTests(SimpleTestCase):
    def render(self, level):
        return render_to_string("partials/messages.html", {"messages": [Message(level, "Something broke")]})

    def test_error_messages_are_alerts_with_a_hidden_error_prefix(self):
        html = self.render(constants.ERROR)
        self.assertIn('role="alert"', html)
        self.assertRegex(html, r'<span class="sr">Error: </span>Something broke')

    def test_other_messages_are_status_without_the_prefix(self):
        for level in (constants.SUCCESS, constants.INFO, constants.WARNING):
            html = self.render(level)
            self.assertIn('role="status"', html)
            self.assertNotIn("Error:", html)

    def test_every_field_error_in_a_template_is_an_alert_with_the_prefix(self):
        for path in (ROOT / "templates").rglob("*.html"):
            for tag in re.findall(r'<div class="field-error"[^>]*>(?:<span class="sr">Error: </span>)?', path.read_text()):
                with self.subTest(path=str(path.relative_to(ROOT)), tag=tag):
                    self.assertIn('role="alert"', tag)
                    self.assertTrue(tag.endswith('<span class="sr">Error: </span>'), tag)


class FieldErrorOnAPageTests(TestCase):
    def test_a_failed_login_announces_its_error(self):
        r = self.client.post(reverse("accounts:login"), {"username_or_email": "nobody", "password": "wrong"})
        self.assertContains(r, '<span class="sr">Error: </span>')
        self.assertContains(r, 'role="alert"')
