"""Revocations are dated under the lock, so the record agrees with the order things happened in."""
from django.db import transaction
from django.test import TransactionTestCase
from django.utils import timezone

from apps.accounts import moderation
from apps.accounts.models import CampusVerification, User
from apps.accounts.testing import create_verified_user, requires_postgres
from apps.bounties.tests_races import in_worker, wait_until_a_lock_request_is_waiting


@requires_postgres("race tests need PostgreSQL row locks")
class RevocationTimestampTests(TransactionTestCase):
    def test_a_revocation_that_waited_for_the_lock_is_dated_after_the_wait(self):
        """Otherwise an accept that committed while it waited looks like it released contact to an
        already revoked user, and the I9 history check reports a violation that never happened."""
        subject = create_verified_user("subject", "subject@example.org", campus=True)
        moderator = User.objects.create_superuser("mod", "mod@example.org", "pw-12345-abc")
        worker, outcome = in_worker(
            lambda: moderation.revoke_verification(moderator.pk, subject.pk, "POLICY_VIOLATION")
        )
        with transaction.atomic():
            User.objects.select_for_update(no_key=True).get(pk=subject.pk)
            worker.start()
            wait_until_a_lock_request_is_waiting()
            still_verified_at = timezone.now()
        worker.join(timeout=30)

        self.assertIn("ok", outcome, outcome)
        self.assertGreater(CampusVerification.objects.get(user=subject).revoked_at, still_verified_at)
