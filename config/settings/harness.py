"""Settings for the experiment harnesses (scripts/anomaly_matrix.py and the stress harness) only.

The test settings, with DEBUG off, mail discarded and the transaction isolation level taken from
HARNESS_ISOLATION. Never used to serve requests: production runs at READ COMMITTED.
"""
import os

from psycopg import IsolationLevel

from .test import *  # noqa: F401,F403

DEBUG = False  # DEBUG keeps every query in memory
# Acceptance still renders and "sends" its email after commit, as in production, but into nothing.
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"

HARNESS_ISOLATION = os.environ.get("HARNESS_ISOLATION", "READ_COMMITTED")
DATABASES["default"].setdefault("OPTIONS", {})["isolation_level"] = IsolationLevel[HARNESS_ISOLATION]  # noqa: F405
