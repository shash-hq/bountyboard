"""send_test_email sends the real messages and records domains, never addresses."""
import json
import os
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.management.commands import send_test_email
from apps.accounts.testing import create_verified_user, freeze_rate_limit_window


class SendTestEmailTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "email.json"
        # Never the caller's EMAIL_URL: it is exported to use the command, and tests must not send mail.
        environment = mock.patch.dict("os.environ")
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("EMAIL_URL", None)
        # The test backend delivers nothing, which the command refuses; here it stands in for SMTP.
        allowed = mock.patch.object(send_test_email, "NOT_DELIVERING", ("console", "dummy", "filebased"))
        allowed.start()
        self.addCleanup(allowed.stop)
        site = override_settings(SITE_URL="https://bounty.example")
        site.enable()
        self.addCleanup(site.disable)

    def run_command(self, *args):
        call_command("send_test_email", *args, "--out", str(self.out), stdout=StringIO(), stderr=StringIO())
        return json.loads(self.out.read_text())

    def test_both_messages_go_to_each_address_with_links_on_site_url(self):
        report = self.run_command("--to", "secret.name@gmail.com,other.name@outlook.com")
        self.assertEqual(len(mail.outbox), 4)
        subjects = {m.subject for m in mail.outbox}
        self.assertEqual(subjects, {"[Bounty Board] Confirm your email", "[Bounty Board] Reset your account password"})
        for message in mail.outbox:
            self.assertIn("https://bounty.example/accounts/", message.body)
        self.assertEqual({s["recipient_domain"] for s in report["sends"]}, {"gmail.com", "outlook.com"})
        self.assertTrue(all(s["sent"] for s in report["sends"]))
        text = self.out.read_text()
        self.assertNotIn("secret.name", text)
        self.assertNotIn("other.name", text)

    def test_it_refuses_a_backend_that_delivers_nothing(self):
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend"):
            with self.assertRaisesMessage(CommandError, "nothing would be delivered"):
                self.run_command("--to", "a@gmail.com")

    def test_a_failure_is_recorded_and_fails_the_command(self):
        with mock.patch("apps.accounts.services.send_mail", side_effect=OSError("smtp down")):
            with self.assertRaisesMessage(CommandError, "1 message(s) could not be sent"):
                self.run_command("--to", "a@gmail.com")
        sends = json.loads(self.out.read_text())["sends"]
        self.assertEqual([(s["kind"], s["sent"]) for s in sends], [("verification", False), ("password_reset", True)])

    def test_a_real_run_refuses_the_in_memory_backend(self):
        with mock.patch.object(send_test_email, "NOT_DELIVERING", ("console", "dummy", "filebased", "locmem")):
            with self.assertRaisesMessage(CommandError, "nothing would be delivered"):
                self.run_command("--to", "a@gmail.com")

    def test_links_must_be_https(self):
        with override_settings(SITE_URL="http://localhost:8000"):
            with self.assertRaisesMessage(CommandError, "Set SITE_URL"):
                self.run_command("--to", "a@gmail.com")
        self.assertEqual(mail.outbox, [])

    def test_email_url_chooses_the_backend(self):
        os.environ["EMAIL_URL"] = "consolemail://"
        with self.assertRaisesMessage(CommandError, "console.EmailBackend"):
            self.run_command("--to", "a@gmail.com")

    def test_something_that_is_not_an_address_is_neither_sent_nor_written(self):
        with self.assertRaisesMessage(CommandError, "complete email addresses") as raised:
            self.run_command("--to", "a@gmail.com,secretname")
        self.assertNotIn("secretname", str(raised.exception))
        self.assertEqual(mail.outbox, [])
        self.assertFalse(self.out.exists())

    def test_placement_and_score_accumulate(self):
        self.run_command("--placement", "gmail.com=inbox")
        report = self.run_command("--placement", "lpu.co.in=spam", "--mail-tester-score", "9.1")
        self.assertEqual({d: p["where"] for d, p in report["placement"].items()}, {"gmail.com": "inbox", "lpu.co.in": "spam"})
        self.assertEqual(report["mail_tester"]["score_out_of_10"], 9.1)

    def test_bad_input_is_refused(self):
        for args in (["--placement", "me@gmail.com=inbox"], ["--placement", "gmail.com=elsewhere"],
                     ["--mail-tester-score", "11"], []):
            with self.subTest(args=args), self.assertRaises(CommandError):
                self.run_command(*args)


class PasswordResetLinkHostTests(TestCase):
    @override_settings(SITE_URL="https://bounty.example")
    def test_the_reset_link_comes_from_site_url_not_the_request_host(self):
        cache.clear()
        freeze_rate_limit_window(self)
        create_verified_user("resetme", "resetme@gmail.com", "pw-12345-abc")
        self.client.post(reverse("accounts:password_reset"), {"email": "resetme@gmail.com"})
        [message] = mail.outbox
        self.assertIn("https://bounty.example/accounts/", message.body)
        self.assertNotIn("testserver", message.body)
