"""Run every scenario of the anomaly matrix under the configuration this process was started for.

Started by scripts/anomaly_matrix.py inside a (possibly lock-stripped) copy of the tree. Prints one
JSON document on its last line.

The interleaving is the same in every configuration and does not depend on any lock existing: the
first actor is paused just before its first write, so after all its reads; the second then runs until
it finishes or waits on a lock; then the first is released.
"""
import json
import os
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import django  # noqa: E402

django.setup()

from django.core.management import call_command  # noqa: E402
from django.db import IntegrityError, connection, connections, transaction  # noqa: E402
from django.test.utils import (  # noqa: E402
    setup_databases,
    setup_test_environment,
    teardown_databases,
    teardown_test_environment,
)
from django.utils import timezone  # noqa: E402

from apps.accounts import moderation  # noqa: E402
from apps.accounts.testing import create_verified_user  # noqa: E402
from apps.bounties import invariants, services  # noqa: E402
from apps.bounties.exceptions import DomainError  # noqa: E402
from scripts.harness import common  # noqa: E402

TIMEOUT = 20
WRITES = ("INSERT", "UPDATE", "DELETE")


# --- scenarios: each returns {actor name: zero-argument service call} on freshly created rows ----------

def _user(name, **kwargs):
    return create_verified_user(name, f"{name}@example.org", campus=True, **kwargs)


def _fields():
    return {"title": "Anomaly matrix bounty", "description": "x" * 30, "reward": 100,
            "category": "Tech", "deadline": timezone.now() + timedelta(days=2)}


def _claimed_setup():
    poster, worker = _user("poster"), _user("worker")
    bounty = services.create_bounty(poster, **_fields())
    claim = services.create_claim(bounty.pk, worker, "I can do this task.")
    return poster, worker, bounty, claim


def withdraw_vs_accept():
    poster, worker, _, claim = _claimed_setup()
    return {"withdraw": lambda: services.withdraw_claim(claim.pk, worker),
            "accept": lambda: services.accept_claim(claim.pk, poster)}


def cancel_vs_accept():
    poster, _, bounty, claim = _claimed_setup()
    return {"cancel": lambda: services.cancel_bounty(bounty.pk, poster),
            "accept": lambda: services.accept_claim(claim.pk, poster)}


def claim_vs_accept():
    poster, _, bounty, claim = _claimed_setup()
    late = _user("late")
    return {"claim": lambda: services.create_claim(bounty.pk, late, "I can do this task."),
            "accept": lambda: services.accept_claim(claim.pk, poster)}


def two_creates_at_cap():
    from django.conf import settings

    poster = _user("poster")
    for _ in range(settings.OPEN_BOUNTY_CAP_CAMPUS_VERIFIED - 1):
        services.create_bounty(poster, **_fields())
    return {"create": lambda: services.create_bounty(poster, **_fields()),
            "create_again": lambda: services.create_bounty(poster, **_fields())}


def double_submit():
    poster, late = _user("poster"), _user("late")
    bounty = services.create_bounty(poster, **_fields())
    submit = lambda: services.create_claim(bounty.pk, late, "I can do this task.")  # noqa: E731
    return {"submit": submit, "submit_again": submit}


def edit_vs_cancel():
    poster = _user("poster")
    bounty = services.create_bounty(poster, **_fields())
    return {"edit": lambda: services.update_bounty_details(bounty.pk, poster, reward=500),
            "cancel": lambda: services.cancel_bounty(bounty.pk, poster)}


def revoke_vs_accept():
    poster, worker, _, claim = _claimed_setup()
    moderator = _user("mod", is_superuser=True)
    return {"revoke": lambda: moderation.revoke_verification(moderator.pk, worker.pk, "POLICY_VIOLATION"),
            "accept": lambda: services.accept_claim(claim.pk, poster)}


# (scenario, the orders to run as (paused first, second))
SCENARIOS = [
    (withdraw_vs_accept, [("withdraw", "accept"), ("accept", "withdraw")]),
    (cancel_vs_accept, [("cancel", "accept"), ("accept", "cancel")]),
    (claim_vs_accept, [("claim", "accept"), ("accept", "claim")]),
    (two_creates_at_cap, [("create", "create_again")]),  # symmetric: one order
    (double_submit, [("submit", "submit_again")]),  # symmetric: one order
    (edit_vs_cancel, [("edit", "cancel"), ("cancel", "edit")]),
    (revoke_vs_accept, [("accept", "revoke"), ("revoke", "accept")]),
]


# --- the interleaving ---------------------------------------------------------------------------

class Actor(threading.Thread):
    def __init__(self, call, retry, pause_before_write=False):
        super().__init__(daemon=True)
        self.call, self.retry = call, retry
        self.pause = pause_before_write
        self.paused, self.resume, self.connected = threading.Event(), threading.Event(), threading.Event()
        self.backend_pid = None
        self.finished_at = None
        self.result = {"status": "hung", "attempts": 0, "sqlstates": []}

    def hook(self, execute, sql, params, many, context):
        if self.pause and sql.lstrip().upper().startswith(WRITES):
            self.pause = False  # only the first write of the first attempt
            self.paused.set()
            self.resume.wait(TIMEOUT)
        return execute(sql, params, many, context)

    def run(self):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                self.backend_pid = cursor.fetchone()[0]
            self.connected.set()
            with connection.execute_wrapper(self.hook):
                _, attempts = common.with_retry(self.call, self.retry, self.result["sqlstates"].append)
            self.result.update(status="committed", attempts=attempts)
        except DomainError as exc:
            self.result.update(status="refused", attempts=exc.attempts, detail=type(exc).__name__)
        except IntegrityError as exc:
            self.result.update(status="caught_by_db", attempts=exc.attempts, detail=common.constraint_name(exc))
        except Exception as exc:  # noqa: BLE001 - recorded, and makes the cell an error
            self.result.update(status="error", attempts=getattr(exc, "attempts", 1),
                               detail=f"{type(exc).__name__}: {exc}"[:200])
        finally:
            self.finished_at = time.monotonic()
            connections.close_all()


def waiting_on_a_lock(pid):
    with connection.cursor() as cursor:
        cursor.execute("SELECT cardinality(pg_blocking_pids(%s))", [pid])
        return cursor.fetchone()[0] > 0


def interleave(calls, first, second, retry):
    a = Actor(calls[first], retry, pause_before_write=True)
    b = Actor(calls[second], retry)
    a.start()
    deadline = time.monotonic() + TIMEOUT
    while not a.paused.wait(0.01):
        if not a.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(f"{first} never reached a write: {a.result}")
    b.start()
    b.connected.wait(TIMEOUT)
    blocked = False
    while b.is_alive() and time.monotonic() < deadline:
        if waiting_on_a_lock(b.backend_pid):
            blocked = True
            break
        time.sleep(0.01)
    a.resume.set()
    a.join(TIMEOUT)
    b.join(TIMEOUT)
    if a.is_alive() or b.is_alive():
        # A live actor still holds its connection and could write into the next cell's rows.
        raise RuntimeError(f"an actor did not finish: {first}={a.result}, {second}={b.result}")
    order = [name for _, name in sorted(
        (actor.finished_at or float("inf"), name) for actor, name in ((a, first), (b, second))
    )]
    return blocked, {first: a.result, second: b.result}, order


def classify(blocked, actors, violations):
    """The one-word outcome of a cell. The details are kept beside it."""
    statuses = [r["status"] for r in actors.values()]
    if "error" in statuses or "hung" in statuses:
        return "error"
    if violations:
        return "anomaly"
    if "caught_by_db" in statuses:
        return "caught_by_db"
    if any(r["attempts"] > 1 for r in actors.values()):
        return "aborted_then_retried_ok"
    if blocked:
        return "blocked_then_ok"
    if "refused" in statuses:
        return "refused"
    return "both_committed_no_violation"


def main():
    config = os.environ["HARNESS_CONFIG"]
    retry = common.CONFIGS[config][2]
    setup_test_environment()
    databases = setup_databases(verbosity=0, interactive=False)
    try:
        # Inside a transaction: the level applies to transactions, not to autocommit statements.
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SHOW transaction_isolation")
            isolation = cursor.fetchone()[0]
            wanted = common.CONFIGS[config][0].replace("_", " ").lower()
            if isolation != wanted:
                raise RuntimeError(f"{config} should run at {wanted}, but transactions are {isolation}")
        with connection.cursor() as cursor:
            cursor.execute("SHOW server_version")
            server_version = cursor.fetchone()[0]
        cells = []
        for scenario, orders in SCENARIOS:
            for first, second in orders:
                call_command("flush", interactive=False, verbosity=0)
                calls = scenario()
                baseline = invariants.check()
                if baseline:
                    raise RuntimeError(f"{scenario.__name__}: the setup itself violates {baseline}")
                blocked, actors, order = interleave(calls, first, second, retry)
                violations = invariants.check()
                cells.append({
                    "scenario": scenario.__name__,
                    "paused_first": first,
                    "outcome": classify(blocked, actors, violations),
                    "second_waited_on_a_lock": blocked,
                    "actors": actors,
                    "finish_order": order,
                    "violations": [str(v) for v in violations],
                })
    finally:
        teardown_databases(databases, verbosity=0)
        teardown_test_environment()
    print(json.dumps({"isolation": isolation, "server_version": server_version, "cells": cells}))


if __name__ == "__main__":
    main()
