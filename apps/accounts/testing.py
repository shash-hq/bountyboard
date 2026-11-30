"""Test helpers. Production code never imports this module."""
import os
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone


def requires_postgres(reason):
    """Class decorator for tests that mean nothing without PostgreSQL (row locks, triggers).

    On another database they are skipped, unless REQUIRE_POSTGRES=1 (set in CI and in compose), when
    they fail: a skipped race test and a passing one look the same in a green run.
    """

    def decorate(cls):
        if not isinstance(cls, type):
            raise TypeError("requires_postgres decorates test classes, not methods")
        cls.postgres_only = reason  # lets the report count these tests and any that were skipped
        if connection.vendor == "postgresql":
            return cls
        if os.environ.get("REQUIRE_POSTGRES") != "1":
            return unittest.skip(reason)(cls)

        def refuse(klass):
            raise AssertionError(f"REQUIRE_POSTGRES=1 but the database is {connection.vendor}: {reason}")

        cls.setUpClass = classmethod(refuse)
        return cls

    return decorate


def freeze_rate_limit_window(testcase):
    """Hold the rate limiter's clock still for one test.

    django-ratelimit counts in fixed windows aligned to the wall clock, so a test that happens to
    cross a boundary starts counting again and sees its last requests allowed.
    """
    now = time.time()
    patcher = mock.patch("django_ratelimit.core.time", SimpleNamespace(time=lambda: now))
    patcher.start()
    testcase.addCleanup(patcher.stop)


def create_verified_user(*args, campus=False, **kwargs):
    """``User.objects.create_user`` with a confirmed email (and, with ``campus=True``, an active campus
    verification via ``campus_verify``).

    Plain ``create_user`` yields an UNVERIFIED account (that is the point: signup is fail-closed),
    which can neither log in nor stay logged in. Tests that are about something else use this.
    """
    kwargs.setdefault("email_verified_at", timezone.now())
    user = get_user_model().objects.create_user(*args, **kwargs)
    return campus_verify(user) if campus else user


def campus_verify(user, **kwargs):
    """Give ``user`` an active CAMPUS_EMAIL verification, without going through email confirmation.

    For tests about something else (caps, accepting claims) that need a campus-verified user. Tests
    of verification itself use the real paths (confirm_email, verify_in_person).
    """
    from apps.accounts.models import CampusVerification

    kwargs.setdefault("verified_email", f"{user.username}@lpu.co.in")
    kwargs.setdefault("verified_at", timezone.now())
    CampusVerification.objects.create(user=user, method="CAMPUS_EMAIL", **kwargs)
    return user
