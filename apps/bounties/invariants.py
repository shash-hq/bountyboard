"""Check the invariants of docs/design.md against the rows in a database.

Read-only. Used by `manage.py check_invariants` (CI, restored backups, the live database), by the
stateful test and by the stress harness. It deliberately does not call the services: a check that
shared their code would share their mistakes. The one exception is I6, which is about what the policy
function answers.

State checks look at the rows as they are now. History checks (I5, I7, I9) read the notification rows,
which are written in the same transaction as the move they report and are never deleted, so they are
the record of what happened. They only mean something for data written through the services.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.accounts.models import CampusVerification, StudentIdentity

from .models import Bounty, BountyStatus, Claim, ClaimStatus, Notification, PartyReport
from .policies import can_view_contact

HELD = (BountyStatus.CLAIMED, BountyStatus.DONE)


@dataclass(frozen=True)
class Violation:
    invariant: str  # "I1" ... "I10"
    message: str
    rows: dict = field(default_factory=dict)  # {"bounty": 3, "claim": [4, 5]}

    def __str__(self):
        where = ", ".join(f"{name}={value}" for name, value in self.rows.items())
        return f"{self.invariant}: {self.message} ({where})"


class _Data:
    """One read of everything the checks need."""

    def __init__(self, history):
        self.now = timezone.now()
        self.bounties = {b.pk: b for b in Bounty.objects.select_related("accepted_claim", "poster")}
        self.claims = {c.pk: c for c in Claim.objects.select_related("claimant")}
        self.claims_of = defaultdict(list)
        for claim in self.claims.values():
            self.claims_of[claim.bounty_id].append(claim)
        self.events = dict(Notification.objects.values_list("idempotency_key", "created_at")) if history else {}
        self.verifications = defaultdict(list)
        for user, since, revoked in CampusVerification.objects.values_list("user_id", "verified_at", "revoked_at"):
            self.verifications[user].append((since, revoked))

    def campus_verified(self, user_id, at):
        """Did the user hold an active campus verification at ``at``? (Uses today's TTL setting.)"""
        ttl = timedelta(days=settings.VERIFICATION_TTL_DAYS)
        return any(
            since <= at < since + ttl and (revoked is None or at < revoked)
            for since, revoked in self.verifications[user_id]
        )


def _i1(data):
    for bounty_id, claims in data.claims_of.items():
        accepted = sorted(c.pk for c in claims if c.status == ClaimStatus.ACCEPTED)
        if len(accepted) > 1:
            yield Violation("I1", "more than one ACCEPTED claim", {"bounty": bounty_id, "claim": accepted})


def _i2(data):
    for bounty in data.bounties.values():
        claim, rows = bounty.accepted_claim, {"bounty": bounty.pk, "claim": bounty.accepted_claim_id}
        if (bounty.status in HELD) != (claim is not None):
            yield Violation("I2", f"{bounty.status} bounty {'without' if claim is None else 'with'} an accepted_claim", rows)
        if claim is not None and (claim.status != ClaimStatus.ACCEPTED or claim.bounty_id != bounty.pk):
            yield Violation("I2", f"accepted_claim is {claim.status} on bounty {claim.bounty_id}", rows)
        for other in data.claims_of[bounty.pk]:
            if other.status == ClaimStatus.ACCEPTED and other.pk != bounty.accepted_claim_id:
                yield Violation("I2", "ACCEPTED claim the bounty does not point at", {"bounty": bounty.pk, "claim": other.pk})


def _i3(data):
    for claim in data.claims.values():
        bounty = data.bounties[claim.bounty_id]
        if claim.status == ClaimStatus.PENDING and bounty.status != BountyStatus.OPEN:
            yield Violation("I3", f"PENDING claim on a {bounty.status} bounty", {"bounty": bounty.pk, "claim": claim.pk})


def _i4(data):
    """Sound, not complete. A bounty never returns to OPEN and an expired one cannot be revived, so
    every bounty that is live now was live when any newer one of the same poster was created. The count
    of those must therefore be within the cap that applied at that moment. An excess whose bounties
    have since closed leaves no trace in the state and is not seen."""
    live = defaultdict(list)
    for bounty in data.bounties.values():
        if bounty.status == BountyStatus.OPEN and bounty.deadline > data.now:
            live[bounty.poster_id].append(bounty)
    for poster_id, bounties in live.items():
        bounties.sort(key=lambda b: (b.created_at, b.pk))
        for count, newest in enumerate(bounties, start=1):
            verified = data.campus_verified(poster_id, newest.created_at)
            cap = settings.OPEN_BOUNTY_CAP_CAMPUS_VERIFIED if verified else settings.OPEN_BOUNTY_CAP_EMAIL_VERIFIED
            if count > cap:
                yield Violation(
                    "I4", f"{count} live OPEN bounties when the newest was posted, cap {cap}",
                    {"user": poster_id, "bounty": [b.pk for b in bounties[:count]]},
                )
                break


def _i6(data, viewers):
    """The policy must answer yes for exactly the accepted pair, judged from the claim rows."""
    privileged = get_user_model().objects.filter(
        Q(is_superuser=True) | Q(groups__permissions__codename="moderate")
    ).distinct()
    outsiders = [*privileged, *viewers]
    for bounty in data.bounties.values():
        claims = data.claims_of[bounty.pk]
        accepted = [c for c in claims if c.pk == bounty.accepted_claim_id and c.status == ClaimStatus.ACCEPTED]
        pair = {bounty.poster_id, accepted[0].claimant_id} if accepted else set()
        people = {u.pk: u for u in [bounty.poster, *(c.claimant for c in claims), *outsiders]}
        for viewer in people.values():
            for subject in people.values():
                expected = viewer.pk != subject.pk and {viewer.pk, subject.pk} == pair
                if can_view_contact(viewer, subject, bounty) != expected:
                    yield Violation(
                        "I6", f"contact {'hidden from' if expected else 'visible to'} a user it should not be",
                        {"bounty": bounty.pk, "viewer": viewer.pk, "subject": subject.pk},
                    )


def _claim_events(claim):
    """The notification keys that can record each move of a claim."""
    b, c = claim.bounty_id, claim.pk
    return {
        "received": [f"claim-received:{c}"],
        "accepted": [f"claim-accepted:{c}"],
        "rejected": [f"claim-rejected:{c}", f"bounty-cancelled:{b}:{c}", f"bounty-expired:{b}:{c}"],
        "withdrawn": [f"claim-withdrawn:{c}"],
        "cancelled": [f"cancel-after-revocation:{b}:{c}"],
    }


# The moves each claim status implies: one path through the transition table.
CLAIM_PATH = {
    ClaimStatus.PENDING: {"received"},
    ClaimStatus.ACCEPTED: {"received", "accepted"},
    ClaimStatus.REJECTED: {"received", "rejected"},
    ClaimStatus.WITHDRAWN: {"received", "withdrawn"},
    ClaimStatus.CANCELLED: {"received", "accepted", "cancelled"},
}


def _i5_i7(data):
    """A move recorded that the current status rules out is an I5 violation (an illegal or lost move);
    a status with no record of the move that produced it is an I7 violation."""
    for claim in data.claims.values():
        rows = {"bounty": claim.bounty_id, "claim": claim.pk}
        found = {move: [k for k in keys if k in data.events] for move, keys in _claim_events(claim).items()}
        happened = {move for move, keys in found.items() if keys}
        path = CLAIM_PATH[claim.status]
        for move in sorted(happened - path):
            yield Violation("I5", f"{claim.status} claim also has a record of being {move}", rows)
        for move in sorted(path - happened):
            yield Violation("I7", f"{claim.status} claim has no record of being {move}", rows)
        if len(found["rejected"]) > 1:
            yield Violation("I7", "claim has more than one rejection record", rows)
        bounty = data.bounties[claim.bounty_id]
        for key, status in (
            (f"bounty-cancelled:{bounty.pk}:{claim.pk}", BountyStatus.CANCELLED),
            (f"bounty-expired:{bounty.pk}:{claim.pk}", BountyStatus.EXPIRED),
        ):
            if key in data.events and bounty.status != status:
                yield Violation("I5", f"{bounty.status} bounty has a record of being {status}", rows)
    for bounty in data.bounties.values():
        rows = {"bounty": bounty.pk}
        for key, status in ((f"bounty-done:{bounty.pk}", BountyStatus.DONE), (f"bounty-expired:{bounty.pk}", BountyStatus.EXPIRED)):
            if bounty.status == status and key not in data.events:
                yield Violation("I7", f"{status} bounty has no record of the move", rows)
            if bounty.status != status and key in data.events:
                yield Violation("I5", f"{bounty.status} bounty has a record of being {status}", rows)


def _i8(data):
    seen = defaultdict(list)
    for claim in data.claims.values():
        seen[claim.bounty_id, claim.claimant_id].append(claim.pk)
        if claim.claimant_id == data.bounties[claim.bounty_id].poster_id:
            yield Violation("I8", "self-claim", {"bounty": claim.bounty_id, "claim": claim.pk})
    for (bounty_id, user_id), claims in seen.items():
        if len(claims) > 1:
            yield Violation("I8", "more than one claim by one person", {"bounty": bounty_id, "user": user_id, "claim": claims})


def _i9_bindings(data):
    for row in StudentIdentity.objects.values("reg_no_hmac").annotate(n=Count("pk")).filter(n__gt=1):
        users = list(StudentIdentity.objects.filter(reg_no_hmac=row["reg_no_hmac"]).values_list("user_id", flat=True))
        yield Violation("I9", "one registration number bound to several accounts", {"user": users})
    bound = CampusVerification.objects.filter(identity__isnull=False).values_list("pk", "user_id", "identity__user_id")
    for pk, user_id, owner_id in bound:
        if user_id != owner_id:
            yield Violation("I9", "verification bound to another user's identity", {"verification": pk, "user": user_id})


def _i9_acceptances(data):
    """Both parties campus-verified when the acceptance was recorded (under their row locks)."""
    for claim in data.claims.values():
        at = data.events.get(f"claim-accepted:{claim.pk}")
        if at is None:
            continue
        for user_id in (data.bounties[claim.bounty_id].poster_id, claim.claimant_id):
            if not data.campus_verified(user_id, at):
                yield Violation(
                    "I9", "accepted while a party was not campus-verified",
                    {"bounty": claim.bounty_id, "claim": claim.pk, "user": user_id},
                )


def _i10(data):
    """Every report is between the poster and the pitcher of a pitch that was accepted."""
    for pk, claim_id, reporter_id, reported_id in PartyReport.objects.values_list("pk", "claim_id", "reporter_id", "reported_id"):
        claim = data.claims[claim_id]
        parties = {data.bounties[claim.bounty_id].poster_id, claim.claimant_id}
        # The reporter's link is removed when their account is deleted.
        if reported_id not in parties or (reporter_id is not None and {reporter_id, reported_id} != parties):
            yield Violation("I10", "report not between the two parties", {"report": pk, "claim": claim_id})
        elif claim.status not in (ClaimStatus.ACCEPTED, ClaimStatus.CANCELLED):
            yield Violation("I10", "report over a pitch that was never accepted", {"report": pk, "claim": claim_id})


def _run(history, viewers):
    data = _Data(history)
    checks = [_i1(data), _i2(data), _i3(data), _i4(data), _i6(data, viewers), _i8(data), _i9_bindings(data), _i10(data)]
    if history:
        checks += [_i5_i7(data), _i9_acceptances(data)]
    return [violation for check_ in checks for violation in check_]


def check(history=True, viewers=()) -> list:
    """Every violation found, in a single consistent snapshot of the database.

    ``history=False`` runs only the state checks, for data that was not written through the services
    (the demo seed, hand-built fixtures). ``viewers`` are extra users whose contact access I6 tries,
    besides each bounty's poster and claimants and every moderator.

    Called inside a transaction (as tests do), it reads under that transaction's isolation level: the
    caller is then responsible for nothing else writing in the meantime.
    """
    if connection.in_atomic_block or connection.vendor != "postgresql":
        return _run(history, viewers)
    with transaction.atomic():
        # Several queries must see the same moment, or a live database shows violations mid-write.
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return _run(history, viewers)
