"""The rule for new usernames; accounts that already exist are left as they are."""
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .forms import SignupForm
from .testing import create_verified_user, freeze_rate_limit_window
from .usernames import RULE, follows_the_rule

User = get_user_model()
PW = "Tr1cky-horse-battery"


def errors(username):
    form = SignupForm({"username": username, "email": "new@example.org", "password": PW, "password_confirm": PW})
    form.is_valid()
    return form.errors.get("username")


class SignupRuleTests(TestCase):
    def test_allowed(self):
        for name in ("abc", "arjun_ece", "a1_", "123", "x" * 30):
            self.assertIsNone(errors(name), name)

    def test_refused_with_the_rule_in_the_message(self):
        for name in ("ab", "x" * 31, "Arjun", "arjun.ece", "arjun-ece", "arjun ece", "a@example.org", "अर्जुन", "naïve", "abc!"):
            self.assertEqual(errors(name), [f"Use {RULE}"], name)

    def test_surrounding_spaces_are_trimmed_not_refused(self):
        self.assertIsNone(errors("  arjun_ece  "))

    def test_a_trailing_newline_does_not_slip_through(self):
        self.assertFalse(follows_the_rule("arjun\n"))

    def test_the_page_explains_and_shows_the_error(self):
        freeze_rate_limit_window(self)
        cache.clear()
        self.assertContains(self.client.get(reverse("accounts:signup")), RULE)
        r = self.client.post(reverse("accounts:signup"),
                             {"username": "Bad Name", "email": "new@example.org", "password": PW, "password_confirm": PW})
        self.assertContains(r, f"Use {RULE}")
        self.assertContains(r, 'autocapitalize="none"')
        self.assertFalse(User.objects.filter(email="new@example.org").exists())


class ExistingAccountsTests(TestCase):
    """Names made before the rule keep working."""

    def test_they_log_in_by_name_and_by_email(self):
        freeze_rate_limit_window(self)
        cache.clear()
        create_verified_user("Old.Name@campus", "old@example.org", PW)
        for identifier in ("Old.Name@campus", "old@example.org"):
            self.client.logout()
            r = self.client.post(reverse("accounts:login"), {"username_or_email": identifier, "password": PW})
            self.assertEqual(r.status_code, 302, identifier)

    def test_they_can_still_use_the_app(self):
        user = create_verified_user("X", "x@example.org", PW, campus=True)
        self.client.force_login(user)
        for url in (reverse("board"), reverse("me"), reverse("accounts:contact_handle")):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        r = self.client.post(reverse("accounts:contact_handle"), {"first_name": "Xavier"})
        self.assertEqual(r.status_code, 302)


class CountCommandTests(TestCase):
    def run_command(self):
        out = StringIO()
        call_command("count_odd_usernames", stdout=out)
        return out.getvalue()

    def test_prints_only_the_count(self):
        for name in ("fine_one", "Not.Fine", "ab", "also-not"):
            create_verified_user(name, f"{name.lower()}@example.org", PW)
        gone = create_verified_user("Gone-Now", "gone@example.org", PW)
        User.objects.filter(pk=gone.pk).update(deleted_at=timezone.now(), is_active=False)
        self.assertEqual(self.run_command(), "3\n")

    def test_zero(self):
        self.assertEqual(self.run_command(), "0\n")


class CountCommandIsReadOnlyTests(TransactionTestCase):
    def test_it_only_selects(self):
        create_verified_user("Not.Fine", "nf@example.org", PW)
        with CaptureQueriesContext(connection) as queries:
            call_command("count_odd_usernames", stdout=StringIO())
        writes = [q["sql"] for q in queries.captured_queries if q["sql"].split()[0] in ("INSERT", "UPDATE", "DELETE")]
        self.assertEqual(writes, [])
        if connection.vendor == "postgresql":
            self.assertIn("SET TRANSACTION READ ONLY", [q["sql"] for q in queries.captured_queries])
