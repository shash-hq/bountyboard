"""The guards that stop a run on the wrong database from looking like a pass."""
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from django.db import connection
from django.test import SimpleTestCase

from apps.accounts.testing import requires_postgres
from scripts.require_postgres import check

ROOT = Path(__file__).resolve().parent.parent
GUARDED_TARGETS = ("test", "coverage", "mutation", "stress", "bench", "anomaly-matrix", "repro-before", "report-data")


class RequirePostgresScriptTests(SimpleTestCase):
    def test_postgres_urls_pass(self):
        for url in ("postgres://localhost/x", "postgresql://u:p@db:5432/x", "POSTGRES://localhost/x"):
            self.assertEqual(check({"DATABASE_URL": url}), (0, ""))

    def test_unset_or_sqlite_is_refused(self):
        for environ in ({}, {"DATABASE_URL": ""}, {"DATABASE_URL": "sqlite:///db.sqlite3"}):
            code, message = check(environ)
            self.assertEqual(code, 1)
            self.assertIn("PostgreSQL", message)

    def test_allow_sqlite_overrides_with_a_warning(self):
        code, message = check({"ALLOW_SQLITE": "1"})
        self.assertEqual(code, 0)
        self.assertIn("race tests will not run", message)


@unittest.skipUnless(shutil.which("make"), "make is not installed")
class MakefileGuardTests(SimpleTestCase):
    def make(self, *args):
        # No database settings, and nothing inherited from an outer `make test`.
        inherited = ("DATABASE_URL", "ALLOW_SQLITE", "MAKEFLAGS", "MFLAGS", "MAKELEVEL")
        env = {name: value for name, value in os.environ.items() if name not in inherited}
        return subprocess.run(
            ["make", f"PYTHON={sys.executable}", *args], cwd=ROOT, capture_output=True, text=True,
            env=env,
        )

    def test_every_target_that_needs_postgres_checks_first(self):
        # -n prints the recipe without running it, so a missing guard cannot start a run from here.
        for target in GUARDED_TARGETS:
            with self.subTest(target=target):
                result = self.make("-n", target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("scripts/require_postgres.py", result.stdout.splitlines()[0])

    def test_the_check_fails_make_without_postgres(self):
        result = self.make("require-postgres")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DATABASE_URL must be a PostgreSQL URL", result.stderr)


class RequiresPostgresDecoratorTests(SimpleTestCase):
    def decorate(self, vendor, environ):
        class Race(unittest.TestCase):
            def test_race(self):
                pass

        with mock.patch.object(connection, "vendor", vendor), mock.patch.dict("os.environ", environ, clear=True):
            decorated = requires_postgres("needs row locks")(Race)
            result = unittest.TestResult()
            unittest.defaultTestLoader.loadTestsFromTestCase(decorated).run(result)
        return result

    def test_runs_on_postgres(self):
        result = self.decorate("postgresql", {})
        self.assertEqual((result.testsRun, result.skipped, result.errors, result.failures), (1, [], [], []))

    def test_skips_elsewhere(self):
        result = self.decorate("sqlite", {})
        self.assertEqual([reason for _, reason in result.skipped], ["needs row locks"])
        self.assertTrue(result.wasSuccessful())

    def test_fails_elsewhere_when_required(self):
        result = self.decorate("sqlite", {"REQUIRE_POSTGRES": "1"})
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(result.skipped, [])
        self.assertIn("REQUIRE_POSTGRES=1", result.errors[0][1])

    def test_refuses_to_decorate_a_method(self):
        # On a function the REQUIRE_POSTGRES branch would set an unused attribute and the test would pass.
        with mock.patch.object(connection, "vendor", "sqlite"), self.assertRaises(TypeError):
            requires_postgres("needs row locks")(lambda self: None)

    def test_no_test_module_skips_on_vendor_by_hand(self):
        by_hand = re.compile(r"skip(Unless|If)\(\s*connection\.vendor")
        offenders = [
            str(path.relative_to(ROOT))
            for folder in ("apps", "config")
            for path in (ROOT / folder).rglob("tests*.py")
            if path.name != Path(__file__).name and by_hand.search(path.read_text())
        ]
        self.assertEqual(offenders, [], "use apps.accounts.testing.requires_postgres")


class RateLimitClockTests(SimpleTestCase):
    def test_every_module_that_expects_429_holds_the_limiter_clock_still(self):
        offenders = [
            str(path.relative_to(ROOT))
            for path in (ROOT / "apps").rglob("tests*.py")
            if re.search(r"\b429\b", source := path.read_text()) and "freeze_rate_limit_window(self)" not in source
        ]
        self.assertEqual(offenders, [], "use apps.accounts.testing.freeze_rate_limit_window")

    def test_without_a_frozen_clock_a_boundary_resets_the_count(self):
        """The flake this guards against: the same requests, with the window changing part way."""
        from django_ratelimit import core

        clock = [1_000_000_000]
        with mock.patch.object(core, "time", mock.Mock(time=lambda: clock[0])):
            first = core._get_window("key", 60)
            clock[0] = first + 1
            self.assertNotEqual(core._get_window("key", 60), first)
