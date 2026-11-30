"""One run of the stress harness: seed a fresh database, release P worker processes and one sweeper
together, then check what they left behind.

Started by scripts/stress.py inside a (possibly lock-stripped) copy of the tree, with DATABASE_URL
naming a freshly created, migrated database. Takes the run's parameters as JSON in argv[1], writes the
operation log to the path they name and prints the run's result as JSON on its last line.
"""
import json
import logging
import multiprocessing
import os
import random
import sys
import tempfile
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

# Columns of one record of the operation log.
FIELDS = ("t_ms", "worker", "op", "outcome", "attempts", "latency_ms", "bounty", "claim", "detail")
START_TIMEOUT = 60


def setup_django():
    import django

    django.setup()


@contextmanager
def at_level(level):
    """Run the application's code with ``level`` for every statement, inside a transaction or not.

    Django's isolation_level option covers only transactions, and some services write in autocommit
    (hide_bounty); under SERIALIZABLE one such write at READ COMMITTED voids the guarantee (see
    docs/report/data/ssi_autocommit.json). The session default is raised only around application
    calls: the harness's own queries for choosing a target stay at READ COMMITTED, so they add no
    conflicts of their own.
    """
    from django.db import connection

    def default(value):
        with connection.cursor() as cursor:
            cursor.execute(f"SET default_transaction_isolation = '{value}'")

    default(level)
    try:
        yield
    finally:
        default("read committed")


def level_of(config):
    from scripts.harness import common

    return common.CONFIGS[config][0].replace("_", " ").lower()


# --- seeding ------------------------------------------------------------------------------------------

def seed(params):
    from django.utils import timezone

    from apps.accounts.testing import create_verified_user
    from apps.bounties import services

    users = params["users"]
    campus = [create_verified_user(f"c{i}", f"c{i}@example.org", campus=True) for i in range(users["campus"])]
    email = [create_verified_user(f"e{i}", f"e{i}@example.org") for i in range(users["email_only"])]
    for i in range(users["moderators"]):
        create_verified_user(f"mod{i}", f"mod{i}@example.org", is_superuser=True)
    everyone = campus + email
    rng = random.Random(params["seed"])
    for i in range(params["hot_bounties"]):
        poster = campus[i % len(campus)]
        bounty = services.create_bounty(
            poster, title="Stress harness bounty", description="x" * 30, reward=100,
            deadline=timezone.now() + timedelta(days=1),
        )
        others = [u for u in everyone if u.pk != poster.pk]
        for claimant in rng.sample(others, params["pending_claims_seeded_per_bounty"]):
            services.create_claim(bounty.pk, claimant, "I can do this task.")


# --- the workload -------------------------------------------------------------------------------------

class Worker:
    def __init__(self, params, rng):
        from django.contrib.auth import get_user_model

        users = list(get_user_model().objects.order_by("pk"))
        self.params, self.rng = params, rng
        self.moderators = [u for u in users if u.is_superuser]
        self.users = {u.pk: u for u in users if not u.is_superuser}
        self.campus_ids = [pk for pk, u in self.users.items() if u.username.startswith("c")]

    def anyone(self):
        return self.users[self.rng.choice(list(self.users))]

    def hot(self):
        from apps.bounties.models import Bounty, BountyStatus

        return list(
            Bounty.objects.filter(status__in=[BountyStatus.OPEN, BountyStatus.CLAIMED])
            .order_by("pk").values("pk", "status", "poster_id", "is_hidden", "accepted_claim_id")
            [: self.params["hot_bounties"]]
        )

    def pick(self, rows, status=None):
        """Mostly a row in the wanted status, so that most operations can succeed; sometimes any."""
        if not rows:
            return None
        if status and self.rng.random() < 0.85:
            rows = [r for r in rows if r["status"] == status] or rows
        return self.rng.choice(rows)

    def claim_on(self, hot):
        from apps.bounties.models import Claim

        claims = list(
            Claim.objects.filter(bounty_id__in=[b["pk"] for b in hot])
            .values("pk", "status", "bounty_id", "claimant_id", "bounty__poster_id")
        )
        return self.pick(claims, "PENDING")

    def next_operation(self):
        """(name, bounty id, claim id, zero-argument call), or None if there is nothing to act on."""
        from django.db import transaction
        from django.utils import timezone

        from apps.accounts import campus, moderation
        from apps.accounts.testing import campus_verify
        from apps.bounties import services
        from apps.bounties.models import Bounty

        rng, weights = self.rng, self.params["weights"]
        hot = self.hot()
        if len(hot) < self.params["hot_bounties"]:
            name = "create"
        else:
            name = rng.choices(list(weights), weights=list(weights.values()))[0]

        if name == "create":
            poster = self.anyone()
            short = rng.random() < self.params["short_deadline_fraction"]
            # A short deadline falls inside the run, for the sweeper to find.
            life = timedelta(seconds=rng.uniform(1, self.params["duration_seconds"])) if short else timedelta(days=1)
            return name, None, None, lambda: services.create_bounty(
                poster, title="Stress harness bounty", description="x" * 30, reward=100,
                deadline=timezone.now() + life,
            )
        if name == "claim":
            bounty = self.pick(hot, "OPEN")
            claimant = self.anyone()
            return name, bounty["pk"], None, lambda: services.create_claim(bounty["pk"], claimant, "I can do this.")
        if name in ("withdraw", "accept", "reject"):
            claim = self.claim_on(hot)
            if claim is None:
                return None
            service = {"withdraw": services.withdraw_claim, "accept": services.accept_claim,
                       "reject": services.reject_claim}[name]
            actor = self.users[claim["claimant_id" if name == "withdraw" else "bounty__poster_id"]]
            return name, claim["bounty_id"], claim["pk"], lambda: service(claim["pk"], actor)
        if name in ("cancel", "done", "edit"):
            bounty = self.pick(hot, "CLAIMED" if name == "done" else "OPEN")
            poster = self.users[bounty["poster_id"]]
            if name == "cancel":
                call = lambda: services.cancel_bounty(bounty["pk"], poster)  # noqa: E731
            elif name == "done":
                call = lambda: services.mark_bounty_done(bounty["pk"], poster)  # noqa: E731
            else:
                reward = rng.choice([100, 120, 150, 200])
                call = lambda: services.update_bounty_details(bounty["pk"], poster, reward=reward)  # noqa: E731
            return name, bounty["pk"], None, call
        if name == "hide":
            bounty = rng.choice(hot)
            moderator = rng.choice(self.moderators)
            return name, bounty["pk"], None, lambda: services.hide_bounty(bounty["pk"], moderator, not bounty["is_hidden"])
        if name == "revoke":
            claim = self.claim_on(hot)
            if claim is None:
                return None
            subject = claim[rng.choice(["claimant_id", "bounty__poster_id"])]
            moderator = rng.choice(self.moderators)
            reason = rng.choice(["POLICY_VIOLATION", "VERIFICATION_INVALID"])
            return name, claim["bounty_id"], claim["pk"], lambda: moderation.revoke_verification(
                moderator.pk, subject, reason
            )
        if name == "reverify":
            verified = set(campus.active_verifications().values_list("user_id", flat=True))
            lapsed = [pk for pk in self.campus_ids if pk not in verified]
            if not lapsed:
                return None
            user = self.users[rng.choice(lapsed)]

            def reverify():
                # Not a service: it stands in for the desk. In a transaction, so it runs at the
                # configured isolation level like everything it can conflict with.
                with transaction.atomic():
                    campus_verify(user)

            return name, None, None, reverify
        # cancel_after_revocation: by whichever party is still verified
        claimed = [b for b in hot if b["status"] == "CLAIMED"]
        if not claimed:
            return None
        bounty = Bounty.objects.select_related("accepted_claim").get(pk=rng.choice(claimed)["pk"])
        if bounty.accepted_claim is None:
            return None
        parties = [bounty.poster_id, bounty.accepted_claim.claimant_id]
        verified = set(campus.active_verifications().filter(user_id__in=parties).values_list("user_id", flat=True))
        actor = self.users[next((pk for pk in parties if pk in verified), parties[0])]
        return name, bounty.pk, bounty.accepted_claim_id, lambda: services.cancel_after_counterparty_revocation(
            bounty.pk, actor
        )


def attempt(name, call, retry):
    """Run one operation. Returns (outcome, attempts, detail)."""
    from django.db import IntegrityError

    from apps.bounties.exceptions import DomainError
    from scripts.harness import common

    codes = []
    try:
        _, attempts = common.with_retry(call, retry, codes.append)
        return "ok", attempts, ",".join(codes)
    except DomainError as exc:
        return "refused", exc.attempts, ",".join(codes)
    except IntegrityError as exc:
        if name == "reverify":  # two workers re-verifying one user: the harness's own collision
            return "refused", exc.attempts, ",".join(codes)
        return "caught_by_db", exc.attempts, common.constraint_name(exc)
    except Exception as exc:  # noqa: BLE001 - classified and reported
        code = common.sqlstate(exc)
        detail = ",".join(codes)
        if code in common.RETRY_SQLSTATES:
            if retry:
                return "gave_up", exc.attempts, detail
            return ("deadlock" if code == "40P01" else "serialization_failure"), exc.attempts, detail
        return "error", getattr(exc, "attempts", 1), f"{type(exc).__name__}: {exc}"[:200]


def work(index, params, barrier, path):
    setup_django()
    from django.db import connection, connections

    from scripts.harness import common

    rng = random.Random(params["seed"] * 1000 + index)
    worker = Worker(params, rng)
    connection.ensure_connection()
    retry = common.CONFIGS[params["config"]][2]
    level = level_of(params["config"])
    with at_level(level), connection.cursor() as cursor:
        cursor.execute("SHOW transaction_isolation")  # an autocommit statement, as hide_bounty's save is
        if (seen := cursor.fetchone()[0]) != level:
            sys.exit(f"autocommit statements run at {seen}, not {level}")
    records, skipped = [], 0
    barrier.wait(START_TIMEOUT)
    start = time.monotonic()
    while (now := time.monotonic()) - start < params["duration_seconds"]:
        try:
            operation = worker.next_operation()
        except Exception as exc:  # noqa: BLE001 - choosing a target must never end the run silently
            records.append((round((now - start) * 1000), index, "choose", "error", 1, 0, None, None, repr(exc)[:200]))
            continue
        if operation is None:
            skipped += 1
            continue
        name, bounty, claim, call = operation
        with at_level(level):
            began = time.monotonic()
            outcome, attempts, detail = attempt(name, call, retry)
            latency = round((time.monotonic() - began) * 1000, 2)
        records.append((round((began - start) * 1000), index, name, outcome, attempts, latency, bounty, claim, detail))
    connections.close_all()
    Path(path).write_text(json.dumps({"records": records, "skipped": skipped}))


class _SweepFailures(logging.Handler):
    """sweep_expired logs and skips a bounty that fails; collect what it logged."""

    def __init__(self):
        super().__init__()
        self.failures = []

    def emit(self, record):
        if record.exc_info:
            self.failures.append(record.exc_info[1])


def sweep_once(handler):
    """One sweep as the tick does it. Returns (bounties closed, [exception, ...]).

    sweep_expired catches a failure per bounty and logs it; its listing query can fail too (a
    serialization failure under SERIALIZABLE), which the tick catches around the whole call."""
    from apps.bounties import services

    closed, raised = 0, []
    try:
        closed = services.sweep_expired()
    except Exception as exc:  # noqa: BLE001 - recorded; the next sweep tries again, like the next tick
        raised.append(exc)
    failures = [*handler.failures, *raised]
    handler.failures.clear()
    return closed, failures


def sweep(index, params, barrier, path):
    setup_django()
    from django.db import IntegrityError, connection, connections

    from apps.bounties import services
    from scripts.harness import common

    handler = _SweepFailures()
    services.logger.addHandler(handler)
    services.logger.propagate = False
    connection.ensure_connection()
    records = []
    level = level_of(params["config"])
    barrier.wait(START_TIMEOUT)
    start = time.monotonic()
    while (now := time.monotonic()) - start < params["duration_seconds"]:
        with at_level(level):  # its listing query runs outside a transaction too
            closed, failures = sweep_once(handler)
        latency = round((time.monotonic() - now) * 1000, 2)
        if closed:
            records.append((round((now - start) * 1000), index, "sweep", "ok", 1, latency, None, None, str(closed)))
        for exc in failures:
            code = common.sqlstate(exc)
            outcome = ("caught_by_db" if isinstance(exc, IntegrityError) else
                       "deadlock" if code == "40P01" else
                       "serialization_failure" if code == "40001" else "error")
            detail = common.constraint_name(exc) if outcome == "caught_by_db" else (code or repr(exc)[:200])
            records.append((round((now - start) * 1000), index, "sweep", outcome, 1, latency, None, None, detail))
        time.sleep(params["sweeper_interval_seconds"])
    connections.close_all()
    Path(path).write_text(json.dumps({"records": records, "skipped": 0}))


# --- after the run ------------------------------------------------------------------------------------

def log_violations(records):
    """Pairs of successful operations that exclude each other, seen in the operation log alone. A lost
    update can leave rows that look fine; two callers were still both told they succeeded."""
    claims, bounties = defaultdict(Counter), defaultdict(Counter)
    for record in records:
        row = dict(zip(FIELDS, record))
        if row["outcome"] != "ok":
            continue
        if row["op"] in ("accept", "reject", "withdraw"):
            claims[row["claim"]][row["op"]] += 1
        if row["op"] in ("accept", "cancel", "done", "cancel_after_revocation"):
            bounties[row["bounty"]][row["op"]] += 1
    found = [f"claim {pk}: {dict(ops)}" for pk, ops in claims.items() if sum(ops.values()) > 1]
    for pk, ops in bounties.items():
        # done and cancel_after_revocation both start from CLAIMED, so only one of them can win.
        if ops["accept"] + ops["cancel"] > 1 or ops["done"] + ops["cancel_after_revocation"] > 1:
            found.append(f"bounty {pk}: {dict(ops)}")
    return found


def main():
    params = json.loads(sys.argv[1])
    setup_django()
    from django.db import connection, connections, transaction

    from apps.bounties import invariants
    from scripts.harness import common

    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SHOW transaction_isolation")
        isolation = cursor.fetchone()[0]
    wanted = level_of(params["config"])
    if isolation != wanted:
        sys.exit(f"{params['config']} should run at {wanted}, but transactions are {isolation}")
    seed(params)
    if baseline := invariants.check():
        sys.exit(f"the seeded data already violates: {baseline[:5]}")
    connections.close_all()

    context = multiprocessing.get_context("spawn")
    count = params["processes"]
    barrier = context.Barrier(count + 1)
    with tempfile.TemporaryDirectory() as tmp:
        paths = [Path(tmp) / f"{i}.json" for i in range(count + 1)]
        processes = [context.Process(target=work, args=(i, params, barrier, paths[i])) for i in range(count)]
        processes.append(context.Process(target=sweep, args=(count, params, barrier, paths[count])))
        for process in processes:
            process.start()
        for process in processes:
            process.join(params["duration_seconds"] + START_TIMEOUT + 60)
        if any(process.exitcode != 0 for process in processes):
            for process in processes:
                process.kill()
            sys.exit(f"a worker did not finish cleanly: {[p.exitcode for p in processes]}")
        parts = [json.loads(path.read_text()) for path in paths]

    records = sorted((tuple(r) for part in parts for r in part["records"]), key=lambda r: (r[0], r[1]))
    violations = invariants.check()
    with open(params["log_path"], "w") as log:
        log.writelines(json.dumps(record, separators=(",", ":")) + "\n" for record in records)
    from_log = log_violations(records)
    print(json.dumps({
        "isolation": isolation,
        "violations": dict(Counter(v.invariant for v in violations)),
        "violation_examples": [str(v) for v in violations[:5]],
        "log_violations": len(from_log),
        "log_violation_examples": from_log[:5],
        "skipped": sum(part["skipped"] for part in parts),
    }))


if __name__ == "__main__":
    main()
