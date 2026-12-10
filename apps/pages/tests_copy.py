"""The app says "task" and "pitch". Pages, messages and emails are rendered in many states and read
the way a person reads them: visible text, plus tooltips, labels, placeholders and preview tags.
URLs, classes and other code are not looked at.

Left out on purpose: the product's name, the five status stamps and their like, and the landing's
headline ("Got skills? Claim it."), which is the slogan.
"""
import re
from datetime import timedelta
from html.parser import HTMLParser

from django.core import mail
from django.contrib.auth.models import Group
from django.contrib.auth.tokens import default_token_generator
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.testing import create_verified_user, freeze_rate_limit_window
from apps.bounties import services
from apps.bounties.models import Bounty, ReportReason

PW = "pw-for-tests-123"
OLD = re.compile(r"\b(bount(y|ies)|claim(s|ed|ing|ant|ants)?)\b", re.I)
NAME = re.compile(r"bounty board|got skills\? claim it\.?", re.I)  # the name and the slogan
STAMPS = {"stamp-badge", "hstamp", "trk-pill", "donestamp", "resolved"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr", "use", "path"}


class Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.out = [], []

    def hidden(self):
        return any(self.stack_skips)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        skip = tag in ("script", "style") or bool(STAMPS & set((a.get("class") or "").split())) or "data-claim" in a
        if not (skip or any(s for _, s in self.stack)):
            for key in ("title", "aria-label", "placeholder", "alt", "data-sub"):
                if a.get(key):
                    self.out.append(a[key])
            if tag == "meta" and a.get("name", a.get("property", "")).split(":")[-1] in ("title", "description", "site_name"):
                self.out.append(a.get("content", ""))
            if tag == "input" and a.get("type") in ("submit", "button"):
                self.out.append(a.get("value", ""))
        if tag not in VOID:
            self.stack.append((tag, skip))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data.strip() and not any(s for _, s in self.stack):
            self.out.append(data.strip())


def visible(html):
    parser = Visible()
    parser.feed(html)
    return NAME.sub("", " ".join(" ".join(parser.out).split()))


@override_settings(LANDING_BOARD_MIN_OPEN=1)
class CopyTests(TestCase):
    def setUp(self):
        freeze_rate_limit_window(self)  # many posts in a row

    def check(self, where, text):
        found = OLD.search(text)
        if found:
            self.fail(f"{where}: …{text[max(0, found.start() - 70):found.end() + 70]}…")

    def see(self, url, *, post=None, status=200):
        response = self.client.get(url) if post is None else self.client.post(url, post, follow=True)
        self.assertEqual(response.status_code, status, url)
        self.check(f"{'POST' if post is not None else 'GET'} {url}", visible(response.content.decode()))
        return response

    def person(self, name, campus=True):
        return create_verified_user(name, f"{name}@lpu.co.in", PW, campus=campus)

    def task(self, poster, title, hours=48):
        b = Bounty(poster=poster, title=title, description="Twenty characters of text here.", category="Tech",
                   reward=300, deadline=timezone.now() + timedelta(hours=hours))
        b.save()
        return b

    def test_pages_for_a_visitor(self):
        self.task(self.person("copy_poster"), "A task on the landing page")
        self.client.logout()
        for url in ("/", "/about/", "/terms/", "/privacy/", "/guidelines/", "/accounts/signup/", "/accounts/login/",
                    "/accounts/password-reset/", "/accounts/password-reset/done/", "/accounts/password-reset/complete/",
                    "/accounts/verify-email/resend/"):
            self.see(url)
        self.see("/accounts/verify-email/1/bad/", status=400)
        self.see("/accounts/login/", post={"username_or_email": "nobody", "password": "wrong"})
        self.see("/accounts/signup/", post={"username": "x y", "email": "no", "password": "1", "confirm_password": "2"})
        user = self.person("copy_reset")
        link = f"/accounts/password-reset/{urlsafe_base64_encode(force_bytes(user.pk))}/{default_token_generator.make_token(user)}/"
        form = self.client.get(link, follow=True)
        self.check("password reset form", visible(form.content.decode()))

    def test_error_pages(self):
        for name in ("400", "403", "404", "429", "500"):
            self.check(name, visible(render_to_string(f"errors/{name}.html")))

    def test_tasks_pitches_and_the_messages_they_raise(self):
        poster, worker = self.person("copy_a"), self.person("copy_b")
        unchecked = self.person("copy_c", campus=False)
        b, spare, cancelled, hidden = (self.task(poster, t) for t in ("Open one", "Spare one", "Cancel one", "Hide one"))
        self.client.force_login(worker)
        self.see(reverse("board"))
        self.see(b.get_absolute_url())
        self.see(reverse("bounties:claim", args=[b.pk]), post={"message": "short"})
        self.see(reverse("bounties:claim", args=[b.pk]), post={"message": "I can do this one this week."})
        self.see(reverse("bounties:claim", args=[b.pk]), post={"message": "I can do this one this week."})
        self.see(reverse("bounties:report", args=[b.pk]), post={"reason": "SCAM", "note": "Testing."})
        self.see(reverse("bounties:claim", args=[spare.pk]), post={"message": "I can do this one this week."})
        withdraw = b.claims.model.objects.get(bounty=spare, claimant=worker)
        self.see(reverse("claim_withdraw", args=[withdraw.pk]), post={})
        self.see(reverse("claim_withdraw", args=[withdraw.pk]), post={})
        services.create_claim(b.pk, unchecked, "I can do this one this week.")

        self.client.force_login(poster)
        mine = b.claims.get(claimant=worker)
        theirs = b.claims.get(claimant=unchecked)
        self.see(b.get_absolute_url())
        self.see(reverse("bounties:edit", args=[b.pk]))
        self.see(reverse("bounties:edit", args=[b.pk]), post={"title": "Changed", "reward": "1"})
        self.see(reverse("claim_accept", args=[theirs.pk]), post={})
        self.see(reverse("claim_reject", args=[theirs.pk]), post={})
        self.see(reverse("claim_reject", args=[theirs.pk]), post={})
        self.see(reverse("claim_accept", args=[mine.pk]), post={})
        self.see(reverse("claim_accept", args=[mine.pk]), post={})
        self.see(reverse("bounties:cancel", args=[b.pk]), post={})
        self.see(b.get_absolute_url())
        self.see(reverse("bounties:done", args=[b.pk]), post={})
        self.see(reverse("bounties:done", args=[b.pk]), post={})
        self.see(reverse("bounties:cancel", args=[cancelled.pk]), post={})
        self.see(cancelled.get_absolute_url())
        self.see(reverse("bounties:create"))
        self.see(reverse("bounties:create"), post={"title": "x"})
        self.see(reverse("bounties:create"), post={"title": "Posted from the form", "description": "Twenty characters of text here.",
                                                   "category": "Tech", "reward": "100", "deadline": "2099-01-01T10:00"})
        self.see(reverse("me"))
        self.see(reverse("board") + "?status=all")

        self.client.force_login(worker)
        self.see(b.get_absolute_url())
        self.see(reverse("me"))
        self.see(reverse("bounties:edit", args=[hidden.pk]), status=403)

        for note in (n for u in (poster, worker, unchecked) for n in u.notifications.all()):
            self.check("notification", note.message)

    def test_moderator_desk_and_account_pages(self):
        boss, other = self.person("copy_mod"), self.person("copy_subject")
        boss.is_superuser = True
        boss.save()
        boss.groups.add(Group.objects.get(name="Verifiers"))
        b = self.task(other, "A reported one")
        for reason in ReportReason.values:
            b.reports.create(reporter=boss, reason=reason)
        self.client.force_login(boss)
        self.see(reverse("bounties:mod_queue"))
        self.see(reverse("bounties:toggle_hide", args=[b.pk]), post={})
        self.see(reverse("bounties:mod_queue"))
        self.see(reverse("bounties:resolve_report", args=[b.reports.first().pk]), post={"action": "resolve"})
        self.see(reverse("accounts:mod_user", args=[other.pk]))
        for name in ("mod_reveal_contact", "mod_grant_staff", "mod_revoke_staff"):
            self.see(reverse(f"accounts:{name}", args=[other.pk]), post={"reason": "Checking the wording."})
        self.see(reverse("accounts:mod_revoke", args=[other.pk]), post={"reason_code": "POLICY_VIOLATION", "reason": "Wording."})
        self.see(reverse("accounts:mod_user", args=[other.pk]))
        for name in ("mod_index", "mod_reviews", "desk", "contact_handle", "renew"):
            self.see(reverse(f"accounts:{name}"))
        with self.settings(DEBUG=True):
            self.see("/styleguide/")
        self.see("/nope/", status=404)

    def test_reports_about_people(self):
        poster, worker, boss = self.person("rep_a"), self.person("rep_b"), self.person("rep_mod")
        boss.is_superuser = True
        boss.save()
        b = self.task(poster, "Reported over")
        claim = services.create_claim(b.pk, worker, "I can do this one this week.")
        services.accept_claim(claim.pk, poster)
        self.client.force_login(poster)
        url = reverse("claim_report", args=[claim.pk])
        self.see(url)
        self.see(url, post={"reason": "", "note": ""})
        self.see(url, post={"reason": "NO_SHOW", "note": "They did not come to the library."})
        self.see(url)
        self.see(b.get_absolute_url())
        self.see(reverse("me"))
        report = claim.party_reports.get()
        self.client.force_login(boss)
        self.see(reverse("bounties:mod_queue"))
        self.see(reverse("bounties:resolve_party_report", args=[report.pk]), post={"outcome": "REVOKED"})
        for user in (poster, worker):
            for note in user.notifications.all():
                self.check("notification", note.message)

    def test_emails(self):
        poster, worker = self.person("mail_a"), self.person("mail_b")
        b = self.task(poster, "Mailed one")
        claim = services.create_claim(b.pk, worker, "I can do this one this week.")
        with self.captureOnCommitCallbacks(execute=True):
            services.accept_claim(claim.pk, poster)
        self.assertEqual(len(mail.outbox), 1)
        for m in mail.outbox:
            self.check("email", NAME.sub("", re.sub(r"https?://\S+", "", m.subject + " " + m.body)))
