"""The experiment harness removes what it says it removes, and retries what it says it retries."""
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from scripts.anomaly_matrix import EXPECTED, parse_expected
from scripts.harness import common, matrix_child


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
