"""Send the real verification and password-reset messages to test addresses, to check delivery.

    EMAIL_URL=... DEFAULT_FROM_EMAIL=... SITE_URL=https://... \\
      python manage.py send_test_email --to you@gmail.com,you@outlook.com

These test delivery only: the links carry a made-up token for a user that does not exist, so neither
can confirm an account or reset a password. Then record where each message landed:

    python manage.py send_test_email --placement gmail.com=inbox --placement outlook.com=spam

Results accumulate in docs/report/data/ops/email.json. Only recipients' domains are written, never
addresses.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import environ
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.template.loader import render_to_string
from django.test.utils import override_settings
from django.urls import resolve, reverse
from django.utils.http import urlsafe_base64_encode

from apps.accounts import services
from scripts.harness.common import git_state

DEFAULT_OUT = Path("docs/report/data/ops/email.json")
PLACEMENTS = ("inbox", "spam", "promotions", "missing")
DUMMY_TOKEN = "this-is-a-delivery-test"
NOT_DELIVERING = ("console", "dummy", "filebased", "locmem")


def send_password_reset(address):
    """The reset templates exactly as the view sends them, for a user that is never saved."""
    # The view as configured in urls.py: its templates and context, so this cannot drift from it.
    match = resolve(reverse("accounts:password_reset"))
    view = match.func.view_class(**match.func.view_initkwargs)
    context = {
        "user": get_user_model()(username="delivery-test"), "email": address,
        "uid": urlsafe_base64_encode(b"0"), "token": DUMMY_TOKEN,
        **view.extra_email_context,
    }
    subject = "".join(render_to_string(view.subject_template_name, context).splitlines())
    body = render_to_string(view.email_template_name, context)
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [address])


KINDS = {
    "verification": lambda address: services._deliver_verification(0, address, "delivery-test", DUMMY_TOKEN),
    "password_reset": send_password_reset,
}


def domain_of(address):
    return address.rsplit("@", 1)[-1].lower().rstrip(">")


class Command(BaseCommand):
    help = "Send the verification and password-reset messages to test addresses and record the result."

    def add_arguments(self, parser):
        parser.add_argument("--to", help="comma-separated addresses")
        parser.add_argument("--placement", action="append", default=[], metavar="DOMAIN=WHERE",
                            help=f"where the messages landed: {', '.join(PLACEMENTS)}")
        parser.add_argument("--mail-tester-score", type=float, help="out of 10, from mail-tester.com")
        parser.add_argument("--out", type=Path, default=settings.BASE_DIR / DEFAULT_OUT)

    def handle(self, *args, to, placement, mail_tester_score, out, **options):
        if not (to or placement or mail_tester_score is not None):
            raise CommandError("Nothing to do: give --to, --placement or --mail-tester-score.")
        report = json.loads(out.read_text()) if out.exists() else {"sends": [], "placement": {}}
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for entry in placement:
            domain, _, where = entry.partition("=")
            if "@" in domain or "." not in domain or where not in PLACEMENTS:
                raise CommandError(f"--placement wants a domain and one of {PLACEMENTS}, got {entry!r}")
            report["placement"][domain.lower()] = {"where": where, "recorded_at": now}
        if mail_tester_score is not None:
            if not 0 <= mail_tester_score <= 10:
                raise CommandError("The mail-tester score is out of 10.")
            report["mail_tester"] = {"score_out_of_10": mail_tester_score, "recorded_at": now}
        failed = 0
        if to:
            addresses = [a.strip() for a in to.split(",") if a.strip()]
            for address in addresses:
                try:
                    validate_email(address)
                except ValidationError:
                    # Not echoed and not recorded: whatever was typed may be personal.
                    raise CommandError("--to wants complete email addresses; one of them is not.")
            failed = self.send(addresses, report, now)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n")
        self.stdout.write(self.style.SUCCESS(f"Wrote {out}"))
        if failed:
            raise CommandError(f"{failed} message(s) could not be sent")

    def send(self, addresses, report, now):
        # Production reads EMAIL_URL in its settings module; this reads it the same way wherever it runs.
        url = os.environ.get("EMAIL_URL")
        overrides = environ.Env.email_url_config(url) if url else {}
        with override_settings(**overrides):
            backend = settings.EMAIL_BACKEND
            if any(name in backend for name in NOT_DELIVERING):
                raise CommandError(f"The email backend is {backend}: nothing would be delivered. Set EMAIL_URL.")
            if not settings.SITE_URL.startswith("https://"):
                raise CommandError("Set SITE_URL to the deployed https:// address, so the links look as they will.")
            failed = 0
            for address in addresses:
                for kind, send in KINDS.items():
                    result = {"at": now, **git_state(), "recipient_domain": domain_of(address), "kind": kind,
                              "from_domain": domain_of(settings.DEFAULT_FROM_EMAIL), "sent": True}
                    try:
                        send(address)
                    except Exception as exc:  # noqa: BLE001 - recorded; the others are still tried
                        failed += 1
                        result.update(sent=False, error=type(exc).__name__)
                        self.stderr.write(f"{kind} to {domain_of(address)}: {type(exc).__name__}: {exc}")
                    report["sends"].append(result)
        return failed
