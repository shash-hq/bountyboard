"""The invariant checker finds each kind of broken state, and nothing in a correct one.

Broken states are written with ``queryset.update()``, which skips the services; where PostgreSQL
would refuse the write, the constraint is dropped inside the test's transaction (rolled back after).
"""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from apps.accounts import moderation
from apps.accounts.models import CampusVerification, IdentitySource, StudentIdentity
from apps.accounts.testing import campus_verify, create_verified_user, requires_postgres
from scripts.mutation_check import DROP_BY_NAME

from . import invariants, services
from .models import Bounty, BountyStatus, Claim, ClaimStatus, Notification


def post(user, **fields):
    fields = {"title": "Invariant test bounty", "description": "x" * 30, "reward": 100,
              "deadline": timezone.now() + timedelta(days=2), **fields}
    return services.create_bounty(user, **fields)


def broken(**kwargs):
    return sorted({v.invariant for v in invariants.check(**kwargs)})


class CheckerTestCase(TestCase):
    def setUp(self):
        self.poster = create_verified_user("poster", "poster@example.org", campus=True)
        self.worker = create_verified_user("worker", "worker@example.org", campus=True)
        self.other = create_verified_user("other", "other@example.org", campus=True)
        self.bounty = post(self.poster)
        self.claim = services.create_claim(self.bounty.pk, self.worker, "I can do this task.")
        self.second = services.create_claim(self.bounty.pk, self.other, "I can do this task.")

    def accept(self):
        services.accept_claim(self.claim.pk, self.poster)

    def set_claim(self, claim, **fields):
        Claim.objects.filter(pk=claim.pk).update(**fields)

    def set_bounty(self, **fields):
        Bounty.objects.filter(pk=self.bounty.pk).update(**fields)


class CorrectStateTests(CheckerTestCase):
    def test_every_kind_of_move_leaves_a_clean_database(self):
        moderator = create_verified_user("mod", "mod@example.org", is_superuser=True)
        self.accept()
        services.mark_bounty_done(self.bounty.pk, self.poster)

        withdrawn = post(self.poster)
        claim = services.create_claim(withdrawn.pk, self.worker, "I can do this task.")
        services.withdraw_claim(claim.pk, self.worker)
        rejected = services.create_claim(withdrawn.pk, self.other, "I can do this task.")
        services.reject_claim(rejected.pk, self.poster)
        services.cancel_bounty(withdrawn.pk, self.poster)

        for end in ("cancel", "expire"):
            bounty = post(self.poster)
            services.create_claim(bounty.pk, self.worker, "I can do this task.")
            if end == "cancel":
                services.cancel_bounty(bounty.pk, self.poster)
            else:
                services.expire_bounty(bounty.pk, timezone.now() + timedelta(days=3))

        revoked = post(self.poster)
        claim = services.create_claim(revoked.pk, self.worker, "I can do this task.")
        services.accept_claim(claim.pk, self.poster)
        moderation.revoke_verification(moderator.pk, self.worker.pk, "POLICY_VIOLATION")
        services.cancel_after_counterparty_revocation(revoked.pk, self.poster)

        self.assertEqual(invariants.check(), [])

    def test_losing_verification_may_leave_a_user_above_the_lower_cap(self):
        for _ in range(2):
            post(self.poster)
        CampusVerification.objects.filter(user=self.poster).update(revoked_at=timezone.now(), revoke_reason="LEFT_CAMPUS")
        self.assertEqual(invariants.check(), [])


class StateViolationTests(CheckerTestCase):
    def test_i2_accepted_claim_the_bounty_does_not_point_at(self):
        self.set_claim(self.claim, status=ClaimStatus.ACCEPTED)
        self.assertEqual(broken(history=False), ["I2"])

    def test_i3_pending_claim_on_a_closed_bounty(self):
        self.set_bounty(status=BountyStatus.CANCELLED)
        self.assertEqual(broken(history=False), ["I3"])

    def test_i4_more_live_bounties_than_the_tier_allowed_when_posted(self):
        email_only = create_verified_user("email", "email@example.org")
        for _ in range(2):  # the second bypasses create_bounty
            Bounty.objects.create(poster=email_only, title="Over the cap", description="x" * 30,
                                  reward=100, deadline=timezone.now() + timedelta(days=2))
        campus_verify(email_only)  # verifying afterwards does not excuse it
        [violation] = invariants.check(history=False)
        self.assertEqual((violation.invariant, violation.rows["user"]), ("I4", email_only.pk))

    def test_i6_a_policy_that_discloses_too_much(self):
        with mock.patch.object(invariants, "can_view_contact", return_value=True):
            self.assertEqual(broken(history=False), ["I6"])

    def test_i6_a_policy_that_discloses_too_little(self):
        self.accept()
        with mock.patch.object(invariants, "can_view_contact", return_value=False):
            self.assertEqual(broken(history=False), ["I6"])

    def test_i8_self_claim(self):
        self.set_claim(self.claim, claimant=self.poster)
        self.assertEqual(broken(history=False), ["I8"])

    def test_i9_verification_bound_to_someone_elses_identity(self):
        identity = StudentIdentity.objects.create(
            user=self.other, reg_no_hmac="h" * 64, reg_no_last4="1234", source=IdentitySource.SELF_DECLARED
        )
        CampusVerification.objects.create(  # only in-person rows may carry an identity
            user=self.worker, method="IN_PERSON", verified_by=self.poster, identity=identity,
            revoked_at=timezone.now(), revoke_reason="SUPERSEDED",
        )
        self.assertEqual(broken(history=False), ["I9"])


class HistoryViolationTests(CheckerTestCase):
    def test_i5_a_record_of_a_move_the_bounty_did_not_make(self):
        Notification.objects.create(recipient=self.poster, kind="BOUNTY_EXPIRED", message="m",
                                    idempotency_key=f"bounty-expired:{self.bounty.pk}")
        self.assertEqual(broken(), ["I5"])

    def test_i7_a_move_with_no_record(self):
        self.accept()
        Notification.objects.filter(idempotency_key=f"claim-rejected:{self.second.pk}").delete()
        self.assertEqual(broken(), ["I7"])
        self.assertEqual(broken(history=False), [])

    def test_i7_a_status_written_around_the_services(self):
        Claim.objects.filter(bounty=self.bounty).update(status=ClaimStatus.REJECTED)
        self.set_bounty(status=BountyStatus.EXPIRED)
        self.assertEqual(broken(), ["I7"])

    def test_i9_acceptance_dated_after_a_partys_revocation(self):
        self.accept()
        CampusVerification.objects.filter(user=self.worker).update(
            revoked_at=timezone.now() - timedelta(hours=1), revoke_reason="POLICY_VIOLATION"
        )
        self.assertEqual(broken(), ["I9"])
        self.assertEqual(broken(history=False), [])


@requires_postgres("drops constraints and triggers")
class ConstraintBypassedTests(CheckerTestCase):
    def ddl(self, sql):
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # no pending trigger events during the DDL
            cursor.execute(sql)
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")

    def drop(self, name):
        self.ddl(DROP_BY_NAME.format(name))

    def drop_claim_trigger(self):
        self.ddl("DROP TRIGGER accepted_claim_still_matches ON bounties_claim")

    def test_i2_pointer_at_a_claim_that_is_no_longer_accepted(self):
        self.accept()
        self.drop_claim_trigger()
        self.set_claim(self.claim, status=ClaimStatus.REJECTED)
        self.assertIn("I2", broken(history=False))

    def test_i5_a_withdrawal_that_overwrote_an_acceptance(self):
        self.accept()
        self.drop_claim_trigger()
        self.set_claim(self.claim, status=ClaimStatus.WITHDRAWN)  # the audit's lost update
        messages = [str(v) for v in invariants.check() if v.invariant == "I5"]
        self.assertTrue(any("being accepted" in m for m in messages), messages)

    def test_i1_two_accepted_claims(self):
        self.accept()
        self.drop("one_accepted_claim_per_bounty")
        self.set_claim(self.second, status=ClaimStatus.ACCEPTED)
        self.assertIn("I1", broken(history=False))

    def test_i8_two_claims_by_one_person(self):
        self.drop("unique_bounty_claimant")
        self.set_claim(self.second, claimant=self.worker)
        self.assertEqual(broken(history=False), ["I8"])


class CommandTests(CheckerTestCase):
    def run_command(self, *args):
        out = StringIO()
        call_command("check_invariants", *args, stdout=out)
        return out.getvalue()

    def test_a_clean_database_passes(self):
        self.assertIn("No invariant violations (state and history)", self.run_command())

    def test_a_violation_fails_the_command_and_names_the_rows(self):
        self.set_bounty(status=BountyStatus.CANCELLED)
        out = StringIO()
        with self.assertRaisesMessage(CommandError, "2 invariant violation(s)"):
            call_command("check_invariants", stdout=out)
        for claim in (self.claim, self.second):
            self.assertIn(f"I3: PENDING claim on a CANCELLED bounty (bounty={self.bounty.pk}, claim={claim.pk})", out.getvalue())

    def test_state_only_skips_the_history_checks(self):
        Notification.objects.all().delete()
        with self.assertRaises(CommandError):
            self.run_command()
        self.assertIn("(state)", self.run_command("--state-only"))
