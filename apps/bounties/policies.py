"""Who may do and see what. The single source of truth for authorization (invariant I6).

Views compute these and pass booleans to templates; templates must not re-implement them.

Roles: a moderator is anyone holding ``bounties.moderate`` (via the Moderators group, or a
superuser). ``is_staff`` only means "may open /admin/" and grants NO moderation power.

Rule (decision 3): nothing is revealed before acceptance. After a claim is ACCEPTED, the
poster and that claimant may see each other's contact (profile email + contact handle). Nobody
else, including moderators: moderator access to contact will be a separate, audited action.
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.accounts import campus

from .models import BountyStatus, ClaimStatus


def is_campus_verified(user, now=None) -> bool:
    """Does ``user`` hold an active campus verification (not revoked AND within the TTL)?

    Time-based, never sweeper-based: a missed tick cannot extend anyone's access. A lapsed user gets
    exactly what a user who left campus gets: no accepting or being accepted, the lower bounty cap,
    and existing CLAIMED bounties untouched.
    """
    return bool(getattr(user, "is_authenticated", False)) and campus.is_campus_verified(user, now)


def open_bounty_cap(user, now=None) -> int:
    """How many live OPEN bounties ``user`` may have: the campus cap if campus-verified, else the
    email-verified cap. Read it under the user row lock (see services.create_bounty)."""
    if is_campus_verified(user, now):
        return settings.OPEN_BOUNTY_CAP_CAMPUS_VERIFIED
    return settings.OPEN_BOUNTY_CAP_EMAIL_VERIFIED


def can_view_contact(viewer, subject, bounty) -> bool:
    """May ``viewer`` see ``subject``'s contact (email, and the profile's contact handle)?

    True only when the bounty has an ACCEPTED claim and ``viewer`` and ``subject`` are its two
    different parties: the poster and the accepted claimant, in either direction. Nobody else,
    including moderators (moderator access to contact is a separate, audited action), and nobody
    before acceptance. Contact is the person's *profile*, not something typed at pitch time.

    Not re-checked against current verification: contact already exchanged stays visible after a
    later revocation, matching "existing CLAIMED bounties and contact already shown are left alone".
    """
    if not getattr(viewer, "is_authenticated", False) or viewer.id == subject.id:
        return False
    accepted = bounty.accepted_claim
    if accepted is None or accepted.status != ClaimStatus.ACCEPTED:
        return False
    parties = {bounty.poster_id, accepted.claimant_id}
    return viewer.id in parties and subject.id in parties


def can_moderate(user) -> bool:
    """May ``user`` moderate listings and reports?

    ``has_perm`` is True for active superusers and for members of a group holding
    ``bounties.moderate`` (the Moderators group); False for anonymous and inactive users.
    Deliberately does not look at ``is_staff``: that flag is for admin-site access only.
    """
    return bool(getattr(user, "is_authenticated", False)) and user.has_perm("bounties.moderate")


def moderators():
    """Every active, email-confirmed account that ``can_moderate`` would accept: superusers, and holders of
    ``bounties.moderate`` directly or through a group."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from django.db.models import Q

    perm = Permission.objects.filter(content_type__app_label="bounties", codename="moderate").first()
    holders = Q(is_superuser=True)
    if perm is not None:
        holders |= Q(user_permissions=perm) | Q(groups__permissions=perm)
    return get_user_model().objects.filter(holders, is_active=True, email_verified_at__isnull=False).distinct()


def can_verify_students(user) -> bool:
    """May ``user`` use the verifier desk?

    Holding ``accounts.verify_student`` (the Verifiers group, or a superuser) and nothing else:
    this grants no moderation power and no access to anyone's contact details.
    """
    return bool(getattr(user, "is_authenticated", False)) and user.has_perm("accounts.verify_student")


def can_view_hidden_bounty(user, bounty) -> bool:
    """A hidden bounty is visible to its poster, to moderators, and to a claimant who was accepted on it
    (still ACCEPTED, or CANCELLED after acceptance): they have notifications linking to it and may need
    to cancel it there. Seeing the page does not include the claim list."""
    if not getattr(user, "is_authenticated", False):
        return False
    if user.id == bounty.poster_id or can_moderate(user):
        return True
    return bounty.claims.filter(claimant=user, status__in=[ClaimStatus.ACCEPTED, ClaimStatus.CANCELLED]).exists()


def can_view_claims(user, bounty) -> bool:
    """The full claim list is for the poster and moderators; other users see none.

    Seeing the list is not seeing contact: that stays behind ``can_view_contact``.
    """
    if not getattr(user, "is_authenticated", False):
        return False
    return user.id == bounty.poster_id or can_moderate(user)


# Revocation reasons after which the *other* party may walk away from an accepted bounty. LEFT_CAMPUS
# is deliberately absent: leaving campus isn't a reason to cancel someone else's task.
CANCELLABLE_REVOKE_REASONS = ("VERIFICATION_INVALID", "POLICY_VIOLATION")


def counterparty_of(user, bounty):
    """The other party of an accepted bounty, or None if ``user`` isn't one of its two parties."""
    accepted = bounty.accepted_claim
    if accepted is None or accepted.status != ClaimStatus.ACCEPTED:
        return None
    if user.id == bounty.poster_id:
        return accepted.claimant
    if user.id == accepted.claimant_id:
        return bounty.poster
    return None


def can_cancel_after_counterparty_revocation(user, bounty, now=None) -> bool:
    """May ``user`` cancel this CLAIMED bounty because the *other* party's verification was revoked?

    True only when the bounty is CLAIMED, ``user`` is one party, and the other party (a) holds no
    active campus verification and (b) their most recent verification row was revoked for an
    invalid verification or a policy violation. An expired or superseded row doesn't qualify, and a
    party who has since re-verified is active again. Nothing is recorded against ``user``.
    """
    from apps.accounts.models import CampusVerification

    if not getattr(user, "is_authenticated", False) or bounty.status != BountyStatus.CLAIMED:
        return False
    other = counterparty_of(user, bounty)
    if other is None or is_campus_verified(other, now):
        return False
    latest = CampusVerification.objects.filter(user=other).order_by("-verified_at", "-pk").first()
    return latest is not None and latest.revoke_reason in CANCELLABLE_REVOKE_REASONS


def has_staff_badge(user, now=None) -> bool:
    """Show the "Staff" badge for ``user``? They hold the staff role AND are campus-verified now.

    Both, because the role alone is a moderator's note about a person while the badge tells other
    students "this is a real, checked member of campus". A lapsed or revoked verification hides it
    without touching the role.
    """
    return getattr(user, "staff_source", None) is not None and is_campus_verified(user, now)


def report_target(user, claim, now=None):
    """Whom ``user`` may report over ``claim``, or None (docs/adr/0009).

    Only the poster and the accepted pitcher, about each other: while the task is CLAIMED, and for
    ``REPORT_WINDOW_DAYS`` after it closed as DONE, or as CANCELLED after the pitch had been accepted
    (such a pitch is itself CANCELLED). A pitch that was never accepted gives nobody anything.
    """
    if not getattr(user, "is_authenticated", False):
        return None
    bounty = claim.bounty
    if user.id not in (bounty.poster_id, claim.claimant_id) or bounty.poster_id == claim.claimant_id:
        return None
    if claim.status == ClaimStatus.ACCEPTED and bounty.status == BountyStatus.CLAIMED:
        allowed = True
    elif (claim.status, bounty.status) in ((ClaimStatus.ACCEPTED, BountyStatus.DONE),
                                           (ClaimStatus.CANCELLED, BountyStatus.CANCELLED)):
        # closed_at is empty only if an older build closed the task (a rollback); updated_at is close.
        closed = bounty.closed_at or bounty.updated_at
        allowed = (now or timezone.now()) - closed <= timedelta(days=settings.REPORT_WINDOW_DAYS)
    else:
        allowed = False
    if not allowed:
        return None
    return claim.claimant if user.id == bounty.poster_id else bounty.poster
