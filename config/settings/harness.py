"""Settings for the experiment harnesses (scripts/anomaly_matrix.py and the stress harness) only.

Identical to the test settings except that the transaction isolation level comes from
HARNESS_ISOLATION. Never used to serve requests: production runs at READ COMMITTED.
"""
import os

from psycopg import IsolationLevel

from .test import *  # noqa: F401,F403

HARNESS_ISOLATION = os.environ.get("HARNESS_ISOLATION", "READ_COMMITTED")
DATABASES["default"].setdefault("OPTIONS", {})["isolation_level"] = IsolationLevel[HARNESS_ISOLATION]  # noqa: F405
