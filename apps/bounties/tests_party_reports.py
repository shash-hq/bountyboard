"""Reports between the two people on a task (docs/adr/0009)."""
import re
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AuditEvent, CampusVerification
from apps.accounts.testing import create_verified_user, freeze_rate_limit_window
from apps.accounts.testing import requires_postgres
from apps.bounties import invariants, reports, services
from apps.bounties.exceptions import DomainError, InvalidTransition, NotPermitted
from apps.bounties.models import (
    Bounty, BountyStatus, ClaimStatus, Notification, NotificationKind, PartyReport,
)
from apps.bounties.policies import report_target

PW = "pw-for-tests-123"
NOTE = "ZQX-note: they did not turn up at the library."


def person(name, campus=True, first="", last=""):
    return create_verified_user(name, f"{name}@example.org", PW, campus=campus, first_name=first, last_name=last)


def moderator(name="mod"):
    user = person(name)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


def open_task(poster, title="Carry the boxes"):
    b = Bounty(poster=poster, title=title, description="Twenty characters of text here.", category="Errands",
               reward=200, deadline=timezone.now() + timedelta(days=2))
    b.save()
    return b


class Base(TestCase):
    def setUp(self):
        freeze_rate_limit_window(self)
        cache.clear()
        self.addCleanup(cache.clear)
        self.poster = person("rposter", first="Meera", last="Nair")
        self.worker = person("rworker", first="Dev", last="Sharma")
        self.other = person("rother")
        self.mod = moderator()
        self.task = open_task(self.poster)
        self.claim = services.create_claim(self.task.pk, self.worker, "I can do this one this week.")
        self.losing = services.create_claim(self.task.pk, self.other, "I can do this one this week.")

    def accept(self):
        services.accept_claim(self.claim.pk, self.poster)
        self.refresh()

    def refresh(self):
        self.task.refresh_from_db()
        self.claim.refresh_from_db()
        self.losing.refresh_from_db()

    def url(self, claim=None):
        return reverse("claim_report", args=[(claim or self.claim).pk])

    def get(self, user, claim=None):
        self.client.force_login(user)
        return self.client.get(self.url(claim))

    def post(self, user, claim=None, **data):
        self.client.force_login(user)
        return self.client.post(self.url(claim), {"reason": "NO_SHOW", "note": NOTE, **data})

    def file(self, user, reason="NO_SHOW"):
        return reports.file_report(self.claim.pk, user, reason, NOTE)

    def assert_404(self, user, claim=None):
        self.assertEqual(self.get(user, claim).status_code, 404)
        self.assertEqual(self.post(user, claim).status_code, 404)
        self.assertFalse(PartyReport.objects.exists())


class WhoMayReportTests(Base):
    def test_both_parties_can_and_reach_each_other(self):
        self.accept()
        for who, about in ((self.poster, self.worker), (self.worker, self.poster)):
            self.assertEqual(self.get(who).status_code, 200)
            self.assertRedirects(self.post(who), self.task.get_absolute_url(), fetch_redirect_response=False)
            self.assertEqual(PartyReport.objects.get(reporter=who).reported, about)

    def test_nobody_before_acceptance(self):
        for user in (self.poster, self.worker, self.other):
            self.assert_404(user)

    def test_a_stranger_the_other_pitcher_and_a_moderator_get_404(self):
        self.accept()
        for user in (person("stranger"), self.other, self.mod):
            self.assert_404(user)
            self.assert_404(user, self.losing)

    def test_the_poster_cannot_report_over_a_pitch_that_was_not_accepted(self):
        self.accept()
        self.assert_404(self.poster, self.losing)

    def test_an_unknown_pitch_looks_the_same(self):
        self.client.force_login(self.poster)
        self.assertEqual(self.client.get(reverse("claim_report", args=[999999])).status_code, 404)

    def test_the_service_refuses_too_not_only_the_view(self):
        self.accept()
        for user in (self.other, self.mod):
            with self.assertRaises(reports.NotReportable):
                reports.file_report(self.claim.pk, user, "OTHER", NOTE)
        with self.assertRaises(reports.NotReportable):
            reports.file_report(self.losing.pk, self.poster, "OTHER", NOTE)

    def test_signed_out_is_sent_to_log_in(self):
        self.accept()
        self.client.logout()
        self.assertIn(reverse("accounts:login"), self.client.get(self.url()).url)

    def test_a_hidden_task_still_allows_it(self):
        self.accept()
        services.hide_bounty(self.task.pk, self.mod, is_hidden=True)
        self.assertEqual(self.post(self.worker).status_code, 302)
        self.assertEqual(PartyReport.objects.count(), 1)


class WindowTests(Base):
    def allowed(self, user, days):
        self.refresh()
        return report_target(user, self.claim, timezone.now() + timedelta(days=days)) is not None

    def test_done_sets_closed_at_and_gives_thirty_days(self):
        self.accept()
        self.assertIsNone(self.task.closed_at)
        self.assertTrue(self.allowed(self.worker, 400))  # no limit while CLAIMED
        services.mark_bounty_done(self.task.pk, self.poster)
        self.refresh()
        self.assertIsNotNone(self.task.closed_at)
        for user in (self.poster, self.worker):
            self.assertTrue(self.allowed(user, 29.9))
            self.assertFalse(self.allowed(user, 30.1))

    def test_the_view_refuses_after_the_window(self):
        self.accept()
        services.mark_bounty_done(self.task.pk, self.poster)
        Bounty.objects.filter(pk=self.task.pk).update(closed_at=timezone.now() - timedelta(days=31))
        self.assert_404(self.poster)
        self.assert_404(self.worker)

    def test_hiding_a_closed_task_does_not_extend_the_window(self):
        self.accept()
        services.mark_bounty_done(self.task.pk, self.poster)
        long_ago = timezone.now() - timedelta(days=31)
        Bounty.objects.filter(pk=self.task.pk).update(closed_at=long_ago)
        services.hide_bounty(self.task.pk, self.mod, is_hidden=True)
        self.assert_404(self.worker)

    def test_a_cancel_after_acceptance_keeps_thirty_days(self):
        self.accept()
        CampusVerification.objects.filter(user=self.worker).update(
            revoked_at=timezone.now(), revoke_reason="POLICY_VIOLATION")
        services.cancel_after_counterparty_revocation(self.task.pk, self.poster)
        self.refresh()
        self.assertEqual((self.task.status, self.claim.status), (BountyStatus.CANCELLED, ClaimStatus.CANCELLED))
        self.assertIsNotNone(self.task.closed_at)
        for user in (self.poster, self.worker):
            self.assertTrue(self.allowed(user, 29.9))
            self.assertFalse(self.allowed(user, 30.1))
        self.assertEqual(self.post(self.poster).status_code, 302)

    def test_a_cancel_with_no_accepted_pitch_gives_no_window(self):
        services.cancel_bounty(self.task.pk, self.poster)
        self.refresh()
        self.assertIsNotNone(self.task.closed_at)
        self.assert_404(self.poster)
        self.assert_404(self.worker)


class FilingTests(Base):
    def setUp(self):
        super().setUp()
        self.accept()

    def test_one_per_person_per_pitch_with_a_friendly_message(self):
        self.file(self.poster)
        with self.assertRaisesMessage(InvalidTransition, "You have already reported this."):
            self.file(self.poster, "OTHER")
        response = self.post(self.poster)
        self.assertEqual(response.status_code, 302)
        self.assertContains(self.client.get(response.url), "You have already reported this.")
        self.assertEqual(PartyReport.objects.count(), 1)

    def test_the_database_refuses_a_duplicate_and_a_self_report(self):
        report = self.file(self.poster)
        for values in ({"reporter": self.poster, "reported": self.worker}, {"reporter": self.mod, "reported": self.mod}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                PartyReport.objects.create(claim=report.claim, reason="OTHER", note=NOTE, **values)

    def test_the_database_wants_an_outcome_with_resolved(self):
        report = self.file(self.poster)
        for values in ({"status": "RESOLVED"}, {"outcome": "WARNED"}, {"resolved_at": timezone.now()}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                PartyReport.objects.filter(pk=report.pk).update(**values)

    def test_the_note_is_required_and_bounded(self):
        for note, message in (("", "Say what happened."), ("too short", "at least 10 characters"),
                              ("x" * 1001, "Keep it to 1,000 characters.")):
            self.assertContains(self.post(self.poster, note=note), message)
        for note in ("", "x" * 9, "x" * 1001):
            with self.assertRaises(InvalidTransition):
                reports.file_report(self.claim.pk, self.poster, "OTHER", note)
        self.assertFalse(PartyReport.objects.exists())
        self.assertEqual(self.post(self.poster, note="x" * 1000).status_code, 302)

    def test_a_reason_is_required(self):
        self.assertContains(self.post(self.poster, reason=""), "Choose a reason.")
        with self.assertRaises(InvalidTransition):
            reports.file_report(self.claim.pk, self.poster, "NONSENSE", NOTE)

    def test_a_registration_number_in_the_note_is_redacted(self):
        reports.file_report(self.claim.pk, self.poster, "OTHER", "Their card says 12345678, I saw it.")
        self.assertNotIn("12345678", PartyReport.objects.get().note)

    def test_five_an_hour_per_user(self):
        for _ in range(5):
            self.assertEqual(self.post(self.poster, note="short").status_code, 200)
        self.assertEqual(self.post(self.poster).status_code, 429)
        self.assertFalse(PartyReport.objects.exists())
        self.assertEqual(self.post(self.worker).status_code, 302)  # counted per person

    def test_csrf_is_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.poster)
        self.assertEqual(client.post(self.url(), {"reason": "OTHER", "note": NOTE}).status_code, 403)
        self.assertFalse(PartyReport.objects.exists())

    def test_the_reporter_is_told_and_the_other_person_is_not(self):
        before = Notification.objects.filter(recipient=self.worker).count()
        self.file(self.poster)
        mine = Notification.objects.get(recipient=self.poster, kind=NotificationKind.REPORT_RECEIVED)
        self.assertEqual(mine.message, "Your report on “Carry the boxes” was received. A moderator will review it.")
        self.assertEqual(Notification.objects.filter(recipient=self.worker).count(), before)


class FormOnThePagesTests(Base):
    def setUp(self):
        super().setUp()
        self.accept()

    def test_the_two_parties_see_it_on_the_task_page_and_me(self):
        for who, name in ((self.poster, "Dev Sharma"), (self.worker, "Meera Nair")):
            self.client.force_login(who)
            page = self.client.get(self.task.get_absolute_url())
            self.assertContains(page, f"Report a problem with {name}")
            self.assertContains(page, "We won’t tell them who reported, but with only two of you on the task, they may guess.")
            self.assertContains(page, "If you are in danger right now, contact campus security or the police.")
            self.assertContains(page, '<details class="card report-card" id="report-person">')
            self.assertContains(self.client.get(reverse("me")), f'href="{self.url()}" class="btn btn-sm">Report a problem with {name}')

    def test_nobody_else_sees_it(self):
        for who in (self.other, self.mod):
            self.client.force_login(who)
            self.assertNotContains(self.client.get(self.task.get_absolute_url()), "Report a problem with")
            self.assertNotContains(self.client.get(reverse("me")), "Report a problem with")

    def test_after_filing_the_page_says_so_without_an_outcome(self):
        report = self.file(self.poster)
        self.client.force_login(self.poster)
        self.assertContains(self.client.get(self.task.get_absolute_url()), "A moderator will review it.")
        reports.resolve_report(report.pk, self.mod.pk, "WARNED", "private-ruling")
        self.client.force_login(self.poster)
        html = self.client.get(self.task.get_absolute_url()).content.decode()
        self.assertIn("A moderator has looked at it.", html)
        self.assertNotIn("private-ruling", html)
        self.assertNotIn("Warned", html)


def seen_by(client, task):
    """What a person can read on their own pages, without the parts that differ between requests."""
    pages = []
    for url in (reverse("board"), task.get_absolute_url(), reverse("me"), reverse("accounts:contact_handle")):
        html = client.get(url).content.decode()
        html = re.sub(r"<input type=\"hidden\" name=\"csrfmiddlewaretoken\"[^>]*>|<script id=\"[^\"]*\"[^>]*>.*?</script>", "", html, flags=re.S)
        pages.append(html)
    return pages


class TheReportedPersonLearnsNothingTests(Base):
    def setUp(self):
        super().setUp()
        self.accept()

    def check_both_directions(self, reporter, reported):
        client = Client()
        client.force_login(reported)
        seen_by(client, self.task)  # settle the session's recently-viewed list
        before = seen_by(client, self.task)
        inbox = list(Notification.objects.filter(recipient=reported).values_list("pk", flat=True))
        report = self.file(reporter, "HARASSMENT")
        self.assertEqual(seen_by(client, self.task), before)
        reports.resolve_report(report.pk, self.mod.pk, "DISMISSED", "private-ruling")
        self.assertEqual(seen_by(client, self.task), before)
        self.assertEqual(list(Notification.objects.filter(recipient=reported).values_list("pk", flat=True)), inbox)

    def test_filing_and_dismissing_change_nothing_they_see(self):
        self.check_both_directions(self.poster, self.worker)

    def test_and_the_other_way_round(self):
        self.check_both_directions(self.worker, self.poster)

    def test_a_warning_does_not_mention_a_report_or_the_task(self):
        report = self.file(self.poster)
        reports.resolve_report(report.pk, self.mod.pk, "WARNED", "private-ruling")
        note = Notification.objects.get(recipient=self.worker, kind=NotificationKind.ACCOUNT_WARNING)
        self.assertEqual(note.message, "A moderator reviewed recent activity on your account. Please read the guidelines.")
        self.assertIsNone(note.bounty)
        self.assertEqual(note.email_status, "NONE")

    def test_revoking_says_nothing_of_a_report_to_either(self):
        report = self.file(self.poster)
        reports.resolve_report(report.pk, self.mod.pk, "REVOKED", "private-ruling")
        for user in (self.poster, self.worker):
            for n in Notification.objects.filter(recipient=user).exclude(
                    kind__in=[NotificationKind.REPORT_RECEIVED, NotificationKind.REPORT_REVIEWED]):
                self.assertNotRegex(n.message, "(?i)report|revoked|private-ruling|ZQX")
        notice = Notification.objects.get(recipient=self.poster, kind=NotificationKind.COUNTERPARTY_REVOKED)
        self.assertEqual(notice.message,
                         "The other person can no longer take part in “Carry the boxes”. You can cancel it from its page.")
        self.client.force_login(self.poster)
        page = self.client.get(self.task.get_absolute_url())
        self.assertContains(page, "The other person can no longer take part. You can cancel this task;")
        self.assertNotContains(page, "verification was revoked")


class ModerationTests(Base):
    def setUp(self):
        super().setUp()
        self.accept()
        self.report = self.file(self.poster)

    def resolve(self, outcome, who=None, note="private-ruling"):
        self.client.force_login(who or self.mod)
        return self.client.post(reverse("bounties:resolve_party_report", args=[self.report.pk]),
                                {"outcome": outcome, "note": note}, follow=True)

    def test_only_moderators_see_the_queue_or_decide(self):
        for user in (self.poster, self.worker, self.other):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("bounties:mod_queue")).status_code, 403)
            self.assertEqual(self.resolve("DISMISSED", who=user).status_code, 403)
            with self.assertRaises(NotPermitted):
                reports.resolve_report(self.report.pk, user.pk, "DISMISSED")
        self.assertEqual(PartyReport.objects.get().status, "OPEN")

    def test_the_queue_shows_the_task_both_people_the_note_and_history(self):
        services.mark_bounty_done(self.task.pk, self.poster)
        earlier_task = open_task(self.worker, "Earlier one")
        c = services.create_claim(earlier_task.pk, self.poster, "I can do this one this week.")
        services.accept_claim(c.pk, self.worker)
        reports.file_report(c.pk, self.worker, "NOT_PAID", "An earlier complaint about money.")
        self.client.force_login(self.mod)
        html = self.client.get(reverse("bounties:mod_queue")).content.decode()
        for text in ("Reports about people (2)", "Carry the boxes", "Meera Nair (@rposter)", "Dev Sharma (@rworker)",
                     "Didn&#x27;t show up", "ZQX-note", "Received", "Filed", "Didn&#x27;t pay"):
            self.assertIn(text, html)

    def test_a_moderator_never_sees_or_decides_their_own(self):
        self.worker.is_superuser = True
        self.worker.save(update_fields=["is_superuser"])
        self.client.force_login(self.worker)
        html = self.client.get(reverse("bounties:mod_queue")).content.decode()
        self.assertIn("Reports about people (0)", html)
        self.assertNotIn("ZQX-note", html)
        with self.assertRaisesMessage(NotPermitted, "another moderator"):
            reports.resolve_report(self.report.pk, self.worker.pk, "DISMISSED")
        self.assertEqual(PartyReport.objects.get().status, "OPEN")

    def test_their_own_report_is_not_in_anyones_history_either(self):
        # A report the moderator filed must not appear under the people in another report.
        t = open_task(self.mod, "Moderator's own task")
        c = services.create_claim(t.pk, self.worker, "I can do this one this week.")
        services.accept_claim(c.pk, self.mod)
        reports.file_report(c.pk, self.mod, "OTHER", "moderator-own-note")
        queue = reports.queue_for(self.mod)
        self.assertEqual([r.pk for r in queue], [self.report.pk])
        self.assertFalse([h for side in queue[0].sides for h in side["filed"] + side["received"]])

    def audit(self):
        return AuditEvent.objects.get(action="REPORT_RESOLVED")

    def test_every_outcome_writes_an_audit_row_without_any_text(self):
        for outcome in ("DISMISSED", "WARNED", "REVOKED"):
            with self.subTest(outcome=outcome), transaction.atomic():
                self.resolve(outcome)
                row = self.audit()
                self.assertEqual((row.actor, row.subject, row.reason, row.note),
                                 (self.mod, self.worker, outcome, f"report {self.report.pk}"))
                for event in AuditEvent.objects.all():
                    self.assertNotIn("private-ruling", event.note)
                    self.assertNotIn("ZQX", event.note)
                transaction.set_rollback(True)

    def test_the_reporter_hears_only_that_it_was_looked_at(self):
        for outcome in ("DISMISSED", "WARNED", "REVOKED"):
            with self.subTest(outcome=outcome), transaction.atomic():
                self.resolve(outcome)
                n = Notification.objects.get(recipient=self.poster, kind=NotificationKind.REPORT_REVIEWED)
                self.assertEqual(n.message, "A moderator has looked at your report on “Carry the boxes”.")
                transaction.set_rollback(True)

    def test_dismiss_changes_nothing_for_the_reported_person(self):
        self.assertContains(self.resolve("DISMISSED"), "Report dismissed.")
        report = PartyReport.objects.get()
        self.assertEqual((report.status, report.outcome, report.resolved_by, report.resolution_note),
                         ("RESOLVED", "DISMISSED", self.mod, "private-ruling"))
        self.assertTrue(CampusVerification.objects.filter(user=self.worker, revoked_at__isnull=True).exists())

    def test_warn_sends_exactly_one_warning(self):
        self.assertContains(self.resolve("WARNED"), "Warning sent.")
        self.assertEqual(Notification.objects.filter(kind=NotificationKind.ACCOUNT_WARNING).count(), 1)
        self.assertTrue(CampusVerification.objects.filter(user=self.worker, revoked_at__isnull=True).exists())

    def test_revoke_uses_the_existing_block(self):
        self.assertContains(self.resolve("REVOKED"), "Campus verification revoked.")
        v = CampusVerification.objects.get(user=self.worker)
        self.assertEqual((v.revoke_reason, v.revoke_note), ("POLICY_VIOLATION", f"report {self.report.pk}"))
        from apps.accounts import campus
        self.assertTrue(campus.is_blocked(self.worker))
        self.assertTrue(AuditEvent.objects.filter(action="REVOKED", subject=self.worker).exists())

    def test_revoke_with_nothing_to_revoke_leaves_the_report_open(self):
        CampusVerification.objects.filter(user=self.worker).delete()
        response = self.resolve("REVOKED")
        self.assertContains(response, "no verification that can be revoked")
        self.assertEqual(PartyReport.objects.get().status, "OPEN")
        self.assertFalse(AuditEvent.objects.filter(action="REPORT_RESOLVED").exists())

    def test_a_second_decision_is_refused(self):
        self.resolve("DISMISSED")
        self.assertContains(self.resolve("WARNED"), "This report was already resolved.")
        self.assertFalse(Notification.objects.filter(kind=NotificationKind.ACCOUNT_WARNING).exists())

    def test_an_unknown_outcome_is_refused(self):
        self.assertContains(self.resolve("BANISH"), "Choose what to do with this report.")


class InvariantTests(Base):
    def test_the_checker_accepts_real_reports_and_flags_a_forged_one(self):
        self.accept()
        report = self.file(self.poster)
        self.assertEqual([v for v in invariants.check(history=False) if v.invariant == "I10"], [])
        PartyReport.objects.filter(pk=report.pk).update(reported=self.other)
        self.assertEqual([v.invariant for v in invariants.check(history=False) if v.invariant == "I10"], ["I10"])
        PartyReport.objects.filter(pk=report.pk).update(reported=self.worker, claim=self.losing, reporter=self.poster)
        self.assertIn("I10", [v.invariant for v in invariants.check(history=False)])


class RetentionTests(Base):
    def setUp(self):
        super().setUp()
        self.accept()
        self.old = self.file(self.poster)
        self.still_open = self.file(self.worker)
        reports.resolve_report(self.old.pk, self.mod.pk, "DISMISSED", "private-ruling")

    def age(self, days):
        PartyReport.objects.filter(pk=self.old.pk).update(resolved_at=timezone.now() - timedelta(days=days))
        PartyReport.objects.filter(pk=self.still_open.pk).update(created_at=timezone.now() - timedelta(days=days))

    def test_resolved_ones_go_after_a_year_and_open_ones_never(self):
        self.age(364)
        self.assertEqual(reports.purge_resolved(), 0)
        self.age(366)
        self.assertEqual(reports.purge_resolved(), 1)
        self.assertEqual([r.pk for r in PartyReport.objects.all()], [self.still_open.pk])
        self.assertTrue(AuditEvent.objects.filter(action="REPORT_RESOLVED").exists())

    def test_the_tick_runs_it_once_a_day(self):
        self.age(366)
        with self.settings(TICK_SECRET="t" * 40):
            tick = lambda: self.client.post(reverse("tick"), headers={"X-Tick-Secret": "t" * 40}).json()
            self.assertEqual(tick()["reports_purged"], 1)
            self.assertNotIn("reports_purged", tick())


@requires_postgres("race tests need PostgreSQL row locks")
class ReportRaceTests(TransactionTestCase):
    def setUp(self):
        self.poster, self.worker = person("race_p"), person("race_w")
        self.mod_a, self.mod_b = moderator("race_ma"), moderator("race_mb")
        self.task = open_task(self.poster)
        self.claim = services.create_claim(self.task.pk, self.worker, "I can do this one this week.")
        services.accept_claim(self.claim.pk, self.poster)

    def race(self, *calls):
        from threading import Barrier, Thread

        barrier, outcomes = Barrier(len(calls), timeout=15), []

        def run(call):
            try:
                barrier.wait()
                call()
                outcomes.append("ok")
            except DomainError as e:
                outcomes.append(e.messages[0] if hasattr(e, "messages") else str(e))
            finally:
                connections.close_all()

        threads = [Thread(target=run, args=(c,)) for c in calls]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(len(outcomes), len(calls))
        return sorted(outcomes)

    def test_a_double_submit_makes_one_report_and_one_notice(self):
        file = lambda: reports.file_report(self.claim.pk, self.poster, "OTHER", NOTE)
        self.assertEqual(self.race(file, file), ["You have already reported this.", "ok"])
        self.assertEqual(PartyReport.objects.count(), 1)
        self.assertEqual(Notification.objects.filter(kind=NotificationKind.REPORT_RECEIVED).count(), 1)

    def test_two_moderators_deciding_at_once(self):
        report = reports.file_report(self.claim.pk, self.poster, "OTHER", NOTE)
        got = self.race(lambda: reports.resolve_report(report.pk, self.mod_a.pk, "WARNED"),
                        lambda: reports.resolve_report(report.pk, self.mod_b.pk, "WARNED"))
        self.assertEqual(got, ["This report was already resolved.", "ok"])
        self.assertEqual(Notification.objects.filter(kind=NotificationKind.ACCOUNT_WARNING).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="REPORT_RESOLVED").count(), 1)

    def test_filing_while_the_task_is_marked_done(self):
        self.race(lambda: reports.file_report(self.claim.pk, self.worker, "OTHER", NOTE),
                  lambda: services.mark_bounty_done(self.task.pk, self.poster))
        self.assertEqual(PartyReport.objects.count(), 1)


@requires_postgres("the migration is checked on the database production uses")
class ClosedAtBackfillTests(TransactionTestCase):
    """0014 gives tasks that were already closed their updated_at, and leaves the rest empty."""

    BEFORE = [("bounties", "0013_tickrun")]

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def test_backfill(self):
        leaf = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(self.migrate, leaf)
        poster = person("backfill_poster", campus=False)
        old = self.migrate(self.BEFORE)
        Old = old.get_model("bounties", "Bounty")
        worker = person("backfill_worker", campus=False)
        ClaimModel = old.get_model("bounties", "Claim")

        def row(status):
            return Old.objects.create(poster_id=poster.pk, title=f"{status} before", description="d" * 30,
                                      category="Tech", reward=100, deadline=timezone.now() + timedelta(days=1),
                                      status="OPEN" if status == "DONE" else status)

        for status in ("OPEN", "CANCELLED", "EXPIRED"):
            row(status)
        with transaction.atomic():  # DONE needs its accepted pitch by commit time (I2)
            done = row("DONE")
            claim = ClaimModel.objects.create(bounty=done, claimant_id=worker.pk, message="m" * 20, status="ACCEPTED")
            done.status, done.accepted_claim = "DONE", claim
            done.save()
        self.migrate(leaf)
        rows = {b.status: (b.closed_at, b.updated_at) for b in Bounty.objects.all()}
        for status in ("DONE", "CANCELLED"):
            self.assertEqual(rows[status][0], rows[status][1], status)
        self.assertIsNone(rows["OPEN"][0])
        self.assertIsNone(rows["EXPIRED"][0])
