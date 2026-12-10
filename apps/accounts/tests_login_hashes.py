"""A login costs exactly one password hash, whatever was typed: so it is not slow twice, and the
time it takes does not say which accounts exist."""
from unittest import mock

from django.contrib.auth.hashers import get_hasher
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .testing import create_verified_user, freeze_rate_limit_window

PW = "pw-for-tests-123"


class LoginHashCountTests(TestCase):
    def setUp(self):
        freeze_rate_limit_window(self)
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = create_verified_user("hasher", "hasher@example.org", PW)

    def login(self, identifier, password=PW):
        """(hashes, response). Every hasher call goes through encode, to check or to dummy-hash."""
        cls = type(get_hasher())
        real, calls = cls.encode, []

        def counted(hasher, *args, **kwargs):
            calls.append(1)
            return real(hasher, *args, **kwargs)

        with mock.patch.object(cls, "encode", counted):
            response = self.client.post(reverse("accounts:login"), {"username_or_email": identifier, "password": password})
        return len(calls), response

    def assert_one_hash(self, identifier, password=PW, logged_in=False):
        self.client.logout()
        hashes, response = self.login(identifier, password)
        self.assertEqual(hashes, 1, identifier)
        self.assertEqual("_auth_user_id" in self.client.session, logged_in, identifier)
        return response

    def test_username(self):
        self.assert_one_hash("hasher", logged_in=True)

    def test_email_in_any_case(self):
        self.assert_one_hash("hasher@example.org", logged_in=True)
        self.assert_one_hash("Hasher@Example.ORG", logged_in=True)

    def test_unknown_username_and_unknown_email(self):
        self.assert_one_hash("nobody")
        self.assert_one_hash("nobody@example.org")

    def test_wrong_password_by_either(self):
        self.assert_one_hash("hasher", "wrong")
        self.assert_one_hash("hasher@example.org", "wrong")

    def test_inactive_user_by_either(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assert_one_hash("hasher")
        self.assert_one_hash("hasher@example.org")

    def test_an_account_with_no_usable_password(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=["password"])
        self.assert_one_hash("hasher")
        self.assert_one_hash("hasher@example.org")

    def test_unconfirmed_email(self):
        self.user.email_verified_at = None
        self.user.save(update_fields=["email_verified_at"])
        self.assertContains(self.assert_one_hash("hasher@example.org"), "Confirm your email first")

    def test_a_username_that_is_someone_elses_email_cannot_lock_them_out(self):
        create_verified_user("hasher@example.org", "squatter@example.org", "squatter-pw-123456")
        self.assert_one_hash("hasher@example.org", logged_in=True)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_the_log_line_has_a_duration_and_no_one(self):
        with self.assertLogs("apps.accounts.forms", "INFO") as logs:
            self.login("hasher@example.org")
        self.assertRegex(logs.output[0], r"login password check took \d+ ms$")
        self.assertNotIn("hasher", logs.output[0].split(":", 2)[2])


class PendingButtonTests(TestCase):
    def test_the_login_form_is_a_plain_post_marked_as_slow(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertContains(response, 'data-pending="Logging in…"')
        self.assertContains(response, 'method="post"')
        self.assertNotContains(response, "disabled")
