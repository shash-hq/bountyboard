"""Reports between the two people on a task (docs/adr/0009). The only writer of ``PartyReport``.

Nothing here tells the reported person that a report exists: no notice on filing, and a warning or a
revocation reads the same as one made for any other reason.
"""
import logging
from datetime import timedelta
from functools import partial

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts import moderation
from apps.accounts.identity import redact_reg_nos
from apps.accounts.models import AuditEvent, RevokeReason

from . import inbox
from .exceptions import InvalidTransition, NotPermitted
from .models import (
    Claim,
    NotificationKind,
    PartyReport,
    PartyReportOutcome,
    PartyReportReason,
    PartyReportStatus,
)
from .notifications import absolute_url
from .policies import can_moderate, moderators, report_target
from .services import _lock_bounty, _lock_claim

logger = logging.getLogger(__name__)

NOTE_MIN, NOTE_MAX = 10, 1000
ALREADY = "You have already reported this."
WARNING_MESSAGE = "A moderator reviewed recent activity on your account. Please read the guidelines."


def campus_check_removed_message():
    return ("A moderator removed your campus check after reviewing activity on your account. "
            f"To ask for a review, email {settings.SUPPORT_EMAIL}.")


class NotReportable(Exception):
    """This user may not report over this pitch. The view answers 404, as if it did not exist."""


def reportable(user, claim_id, now=None):
    """(claim, the person to be reported), or NotReportable. Unlocked: for showing the form."""
    claim = (Claim.objects.select_related("bounty__poster", "claimant").filter(pk=claim_id).first())
    target = claim and report_target(user, claim, now)
    if not target:
        raise NotReportable
    return claim, target


def reportable_for(user, claims, now=None):
    """{bounty_id: (claim, target)} for the pitches among ``claims`` that ``user`` may report over."""
    found = {}
    for claim in claims:
        target = report_target(user, claim, now)
        if target:
            found[claim.bounty_id] = (claim, target)
    return found


def file_report(claim_id, user, reason, note, now=None):
    note = redact_reg_nos((note or "").strip())
    if reason not in PartyReportReason.values:
        raise InvalidTransition("Choose a reason.")
    if not NOTE_MIN <= len(note) <= NOTE_MAX:
        raise InvalidTransition(f"Say what happened in {NOTE_MIN} to 1,000 characters.")
    bounty_id = Claim.objects.filter(pk=claim_id).values_list("bounty_id", flat=True).first()
    if bounty_id is None:
        raise NotReportable
    with transaction.atomic():
        # The usual order, bounty then claim: completion and cancellation cannot move under the check.
        bounty = _lock_bounty(bounty_id)
        claim = _lock_claim(claim_id)
        claim.bounty = bounty
        target = report_target(user, claim, now)
        if not target:
            raise NotReportable
        try:
            with transaction.atomic():  # the unique constraint is what stops a double submit
                report = PartyReport.objects.create(
                    claim=claim, reporter=user, reported=target, reason=reason, note=note,
                    created_at=now or timezone.now(),
                )
        except IntegrityError:
            raise InvalidTransition(ALREADY)
        inbox.notify(
            user, NotificationKind.REPORT_RECEIVED,
            f"Your report on “{bounty.title}” was received. A moderator will review it.",
            f"report-received:{report.pk}", bounty=bounty,
        )
        # After the commit, so a report that rolled back mails nobody, and a mail failure cannot undo it.
        transaction.on_commit(partial(email_moderators, report.pk, reason, user.pk, target.pk), robust=True)
    return report


def email_moderators(report_id, reason, reporter_id, reported_id):
    """Tell every moderator that a report is waiting. Only its category, its number and a link: never the
    note, a name or the task, since mail is stored and forwarded. A moderator who is one of the two is left
    out, so a person never hears that a report names them."""
    from django.urls import reverse

    recipients = list(moderators().exclude(pk__in=[reporter_id, reported_id]).values_list("email", flat=True))
    if not recipients:
        logger.warning("report %s was filed but no moderator can be told: none is active and confirmed", report_id)
        return
    category = PartyReportReason(reason).label
    subject = "[Bounty Board] " + ("Urgent: " if reason == PartyReportReason.HARASSMENT else "") + "new report about a person"
    body = (
        f"A new report about a person is waiting.\n\nReport {report_id}\nCategory: {category}\n\n"
        f"Open the moderation queue: {absolute_url(reverse('bounties:mod_queue'))}\n\n"
        "The details are only in the queue.\n\n— Bounty Board Campus Marketplace"
    )
    for address in recipients:  # one message each, so nobody sees the others' addresses
        try:
            send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [address], fail_silently=False)
        except Exception:  # noqa: BLE001 - one failing mailbox must not stop the rest
            logger.exception("report %s: could not email a moderator", report_id)


def resolve_report(report_id, moderator_id, outcome, note="", now=None):
    """Dismiss, warn, or revoke the reported person's campus verification.

    Locks the moderator and both people in ascending id, then re-reads the report under its own lock,
    so two moderators deciding at once serialize and the second sees it decided.
    """
    if outcome not in PartyReportOutcome.values:
        raise InvalidTransition("Choose what to do with this report.")
    note = moderation._clean_note(note)
    User = get_user_model()
    with transaction.atomic():
        peek = PartyReport.objects.filter(pk=report_id).values_list("reporter_id", "reported_id").first()
        if peek is None:
            raise InvalidTransition("That report does not exist.")
        users = {u.pk: u for u in User.objects.select_for_update(no_key=True)
                 .filter(pk__in={moderator_id, *(i for i in peek if i is not None)}).order_by("pk")}
        moderator = users.get(moderator_id)
        if moderator is None or not can_moderate(moderator):
            raise NotPermitted("You are not allowed to moderate.")
        if moderator_id in peek:
            raise NotPermitted("You are part of this report, so another moderator has to decide it.")
        report = (PartyReport.objects.select_for_update(of=("self",)).select_related("claim__bounty")
                  .get(pk=report_id))
        if report.status != PartyReportStatus.OPEN:
            raise InvalidTransition("This report was already resolved.")
        now = now or timezone.now()  # under the locks, as revocation does
        reporter, reported = users.get(report.reporter_id), users[report.reported_id]  # no reporter once they deleted their account

        if outcome == PartyReportOutcome.REVOKED:
            # The note stays on the report; the revocation and its audit row hold only the id.
            # Raises if there is nothing to revoke, and then the report stays open.
            moderation._revoke_locked(moderator, reported, RevokeReason.POLICY_VIOLATION, f"report {report.pk}", now)
            # They are told what happened and whom to ask, in words that say nothing of a report.
            inbox.notify(reported, NotificationKind.CAMPUS_CHECK_REMOVED, campus_check_removed_message(),
                         f"report-revoked:{report.pk}")
        elif outcome == PartyReportOutcome.WARNED:
            inbox.notify(reported, NotificationKind.ACCOUNT_WARNING, WARNING_MESSAGE, f"report-warning:{report.pk}")

        report.status, report.outcome = PartyReportStatus.RESOLVED, outcome
        report.resolved_by, report.resolved_at, report.resolution_note = moderator, now, note
        report.save(update_fields=["status", "outcome", "resolved_by", "resolved_at", "resolution_note"])
        # Action, ids, outcome and time only: this row outlives the report.
        AuditEvent.objects.create(
            actor=moderator, subject=reported, action="REPORT_RESOLVED", reason=outcome,
            note=f"report {report.pk}", created_at=now,
        )
        bounty = report.claim.bounty
        if reporter is not None:
            inbox.notify(
                reporter, NotificationKind.REPORT_REVIEWED,
                f"A moderator has looked at your report on “{bounty.title}”.",
                f"report-reviewed:{report.pk}", bounty=bounty,
            )
    return report


def queue_for(moderator):
    """Open reports a moderator may decide, oldest first, each with both people's other reports.
    A report the moderator is part of is not shown, in the queue or in anyone's history."""
    mine = Q(reporter=moderator) | Q(reported=moderator)
    visible = PartyReport.objects.exclude(mine).select_related("claim__bounty", "reporter", "reported")
    queue = list(visible.filter(status=PartyReportStatus.OPEN).order_by("created_at", "id"))
    people = ({r.reporter_id for r in queue} | {r.reported_id for r in queue}) - {None}
    history = list(visible.filter(Q(reporter__in=people) | Q(reported__in=people)).order_by("-created_at"))
    for report in queue:
        report.sides = [
            {
                "user": user, "role": role,
                "filed": [h for h in history if h.reporter_id == user.pk and h.pk != report.pk],
                "received": [h for h in history if h.reported_id == user.pk and h.pk != report.pk],
            }
            for user, role in ((report.reporter, "Reported by"), (report.reported, "About"))
            if user is not None
        ]
    return queue


def purge_resolved(now=None, limit=100) -> int:
    """Delete resolved reports older than the retention period. Never an open one. Audit rows stay."""
    cutoff = (now or timezone.now()) - timedelta(days=settings.REPORT_RETENTION_DAYS)
    ids = list(PartyReport.objects.filter(status=PartyReportStatus.RESOLVED, resolved_at__lt=cutoff)
               .values_list("pk", flat=True)[:limit])
    PartyReport.objects.filter(pk__in=ids, status=PartyReportStatus.RESOLVED).delete()
    return len(ids)
