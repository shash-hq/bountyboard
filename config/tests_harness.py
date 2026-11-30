"""The experiment harness removes what it says it removes, and retries what it says it retries."""
import json
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.db import connection
from django.test import SimpleTestCase, TestCase

from apps.accounts.testing import requires_postgres
from scripts import stress
from scripts.anomaly_matrix import EXPECTED, parse_expected
from scripts.harness import common, matrix_child, stress_run


class StripLocksTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.tree = Path(cls.tmp.name)
        shutil.copytree(common.ROOT / "apps", cls.tree / "apps", ignore=shutil.ignore_patterns("__pycache__"))
        cls.removed = common.strip_locks(cls.tree)

    def remaining(self):
        return [
            (str(path.relative_to(self.tree)), match["args"])
            for path in (self.tree / "apps").rglob("*.py")
            if not path.name.startswith("test") and "migrations" not in path.parts
            for match in common.SELECT_FOR_UPDATE.finditer(path.read_text())
        ]

    def test_only_the_skip_locked_queue_locks_remain(self):
        self.assertEqual(
            sorted(name for name, args in self.remaining() if "skip_locked" in args),
            ["apps/accounts/services.py", "apps/bounties/outbox.py"],
        )
        self.assertEqual([item for item in self.remaining() if "skip_locked" not in item[1]], [])

    def test_the_stripped_code_still_compiles(self):
        for name in self.removed:
            compile((self.tree / name).read_text(), name, "exec")

    def test_it_refuses_the_working_tree(self):
        with self.assertRaises(ValueError):
            common.strip_locks(common.ROOT)


class Serialization(Exception):
    sqlstate = "40001"


class RetryTests(SimpleTestCase):
    def failing(self, times):
        calls = []

        def call():
            calls.append(1)
            if len(calls) <= times:
                raise Serialization()
            return "done"

        return call

    def test_retries_until_it_succeeds_and_counts_attempts(self):
        with mock.patch.object(common.time, "sleep"):
            self.assertEqual(common.with_retry(self.failing(2), retry=True), ("done", 3))

    def test_gives_up_after_the_limit(self):
        with mock.patch.object(common.time, "sleep"), self.assertRaises(Serialization) as raised:
            common.with_retry(self.failing(99), retry=True)
        self.assertEqual(raised.exception.attempts, common.MAX_ATTEMPTS)

    def test_does_not_retry_unless_asked(self):
        with self.assertRaises(Serialization) as raised:
            common.with_retry(self.failing(1), retry=False)
        self.assertEqual(raised.exception.attempts, 1)


class ExpectedTableTests(SimpleTestCase):
    def test_every_cell_that_runs_has_a_prediction(self):
        cells = {
            (scenario.__name__, first, config)
            for scenario, orders in matrix_child.SCENARIOS
            for first, _ in orders
            for config in common.CONFIGS
        }
        self.assertEqual(set(parse_expected(EXPECTED.read_text())), cells)


def record(op, outcome="ok", *, t=0, latency=1.0, attempts=1, bounty=None, claim=None, detail=""):
    return (t, 0, op, outcome, attempts, latency, bounty, claim, detail)


class StressSummaryTests(SimpleTestCase):
    PARAMS = {"config": "ser_nolocks", "processes": 2, "hot_bounties": 1, "repetition": 0, "seed": 1,
              "duration_seconds": 2}
    RESULT = {"violations": {}, "violation_examples": [], "log_violations": 0, "skipped": 0}

    def test_counts_outcomes_failures_and_rates_over_the_real_elapsed_time(self):
        run = stress.summarise(self.PARAMS, self.RESULT, [
            record("accept", detail="40001,40P01", attempts=3, latency=3000, t=1000),  # ends at 4 s
            record("claim", "refused"),
            record("claim", "gave_up", attempts=10, detail=",".join(["40001"] * 10)),
            record("reverify"),
            record("sweep", detail="2"),
            record("sweep", "deadlock", detail="40P01"),
            record("edit", "caught_by_db", detail="unique_x"),
        ])
        self.assertEqual((run["elapsed_seconds"], run["committed_per_second"]), (4.0, 0.2))  # reverify excluded
        self.assertEqual((run["operations"], run["ok"], run["refused"], run["gave_up"]), (4, 1, 1, 1))
        self.assertEqual((run["serialization_failures"], run["deadlocks"], run["retried_operations"]), (11, 1, 2))
        self.assertEqual((run["expired_by_sweeper"], run["sweeper_failures"]), (2, 1))
        self.assertEqual(run["caught_by_db"], {"unique_x": 1})

    def test_the_log_shows_two_successes_that_exclude_each_other(self):
        found = stress_run.log_violations([
            record("accept", claim=1, bounty=1), record("withdraw", claim=1, bounty=1),
            record("accept", claim=2, bounty=2), record("cancel", bounty=2),
            record("accept", claim=3, bounty=3), record("done", bounty=3),
            record("withdraw", "refused", claim=3, bounty=3),
            record("done", bounty=4), record("cancel_after_revocation", claim=4, bounty=4),
            record("accept", claim=5, bounty=5), record("cancel_after_revocation", claim=5, bounty=5),  # allowed
        ])
        self.assertEqual([line.split(":")[0] for line in found], ["claim 1", "bounty 2", "bounty 4"])

    def run_of(self, config, violations=0, caught=None, errors=0):
        return {"config": config, "violations": {"I3": violations} if violations else {}, "log_violations": 0,
                "violation_examples": [], "caught_by_db": caught or {}, "errors": errors, "error_examples": []}

    def test_the_controls(self):
        healthy = [self.run_of("rc_locks"), self.run_of("ser_nolocks"), self.run_of("rc_nolocks", caught={"x": 1}),
                   self.run_of("rr_nolocks", violations=3)]
        self.assertEqual(stress.check_controls(healthy), [])
        for broken in (
            [self.run_of("rc_locks", violations=1), self.run_of("rc_nolocks", violations=1)],
            [self.run_of("ser_nolocks", violations=1), self.run_of("rc_nolocks", violations=1)],
            [self.run_of("rc_locks"), self.run_of("rc_nolocks")],  # the negative control found nothing
            [self.run_of("rc_locks", errors=1), self.run_of("rc_nolocks", violations=1)],
        ):
            self.assertEqual(len(stress.check_controls(broken)), 1, broken)

    def test_the_plan_covers_the_grid_with_one_seed_per_cell(self):
        grid = json.loads(stress.GRID.read_text())
        runs = list(stress.plan(grid))
        cells = {(r["config"], r["processes"], r["hot_bounties"], r["repetition"]) for r in runs}
        expected = len(common.CONFIGS) * len(grid["processes"]) * len(grid["hot_bounties"]) * grid["repetitions"]
        self.assertEqual((len(runs), len(cells)), (expected, expected))
        seeds = {}
        for run in runs:
            seeds.setdefault((run["processes"], run["hot_bounties"], run["repetition"]), set()).add(run["seed"])
        self.assertTrue(all(len(seen) == 1 for seen in seeds.values()))
        self.assertGreaterEqual(grid["repetitions"], 5)


@requires_postgres("reads a PostgreSQL setting")
class AtLevelTests(TestCase):
    def default_level(self):
        with connection.cursor() as cursor:
            cursor.execute("SHOW default_transaction_isolation")
            return cursor.fetchone()[0]

    def test_application_calls_get_the_level_and_the_harness_gets_read_committed_back(self):
        with self.assertRaises(RuntimeError), stress_run.at_level("serializable"):
            self.assertEqual(self.default_level(), "serializable")
            raise RuntimeError("a failing call must not leave the level raised")
        self.assertEqual(self.default_level(), "read committed")


class SweepOnceTests(SimpleTestCase):
    def test_a_failing_listing_query_is_recorded_not_fatal(self):
        handler = stress_run._SweepFailures()
        handler.failures.append(ValueError("one bounty"))
        with mock.patch("apps.bounties.services.sweep_expired", side_effect=Serialization()):
            closed, failures = stress_run.sweep_once(handler)
        self.assertEqual((closed, [type(exc) for exc in failures]), (0, [ValueError, Serialization]))
        self.assertEqual(handler.failures, [])
