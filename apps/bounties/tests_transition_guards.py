"""Each transition checks where it starts from, even when another invariant should have made the
situation impossible (I5)."""
from datetime import timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.testing import create_verified_user

from . import services
from .exceptions import InvalidTransition
from .models import Bounty, BountyStatus, Claim, ClaimStatus


class AcceptOnAClosedBountyTests(TestCase):
    def test_a_stray_pending_claim_cannot_reopen_a_cancelled_bounty(self):
        """No service leaves a PENDING claim on a closed bounty (I3). If one existed anyway (a data
        fix, a future bug), accepting it must not move the bounty from CANCELLED to CLAIMED."""
        poster = create_verified_user("poster", "poster@example.org", campus=True)
        claimant = create_verified_user("claimant", "claimant@example.org", campus=True)
        bounty = services.create_bounty(poster, title="Closed bounty", description="d" * 30, reward=100,
                                        deadline=timezone.now() + timedelta(days=2))
        claim = services.create_claim(bounty.pk, claimant, "m" * 12)
        Bounty.objects.filter(pk=bounty.pk).update(status=BountyStatus.CANCELLED)  # claim left PENDING

        with self.assertRaisesMessage(InvalidTransition, "Cannot accept claims on a bounty"):
            services.accept_claim(claim.pk, poster)

        bounty.refresh_from_db()
        claim.refresh_from_db()
        self.assertEqual((bounty.status, claim.status), (BountyStatus.CANCELLED, ClaimStatus.PENDING))
        self.assertFalse(Claim.objects.filter(status=ClaimStatus.ACCEPTED).exists())


class DeadlinePassesDuringAClaimTests(TestCase):
    """create_claim checks the deadline, then save() validates and checks it again. Found by the stress
    harness: a deadline falling between the two raised ValidationError out of a service."""

    def setUp(self):
        poster = create_verified_user("poster", "poster@example.org", campus=True)
        self.claimant = create_verified_user("claimant", "claimant@example.org", campus=True)
        self.bounty = services.create_bounty(poster, title="Closing now", description="d" * 30, reward=100,
                                             deadline=timezone.now() + timedelta(days=2))

    def test_it_is_refused_as_a_domain_error(self):
        # Open at the service's check, expired at the model's.
        with mock.patch.object(Bounty, "is_expired", new_callable=mock.PropertyMock, side_effect=[False, True, True]):
            with self.assertRaisesMessage(InvalidTransition, "no longer accepting claims"):
                services.create_claim(self.bounty.pk, self.claimant, "m" * 12)
        self.assertFalse(Claim.objects.exists())

    def test_other_validation_errors_are_not_relabelled(self):
        with self.assertRaises(ValidationError):
            services.create_claim(self.bounty.pk, self.claimant, "short")
