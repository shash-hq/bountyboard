"""A test runner that also writes what it ran, for `make report-data`.

    BB_TESTS_JSON=tests.json python manage.py test --testrunner=config.report_runner.ReportRunner
"""
import json
import os
import time
import unittest
from pathlib import Path

from django.test.runner import DiscoverRunner


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


class ReportRunner(DiscoverRunner):
    def run_suite(self, suite, **kwargs):
        target = Path(os.environ["BB_TESTS_JSON"])  # fail before the run, not after it
        postgres_only = {test.id() for test in flatten(suite) if getattr(type(test), "postgres_only", None)}
        started = time.monotonic()
        result = super().run_suite(suite, **kwargs)
        skipped = [{"test": test.id(), "reason": reason} for test, reason in result.skipped]
        target.write_text(json.dumps({
            "tests": result.testsRun,
            "seconds": round(time.monotonic() - started, 1),
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": skipped,
            "postgres_only_tests": len(postgres_only),
            # a class skipped as a whole reports once: "module.Class", or "setUpClass (module.Class)"
            "postgres_only_skipped": sorted(
                s["test"] for s in skipped
                if any(p == (name := s["test"].removeprefix("setUpClass (").removesuffix(")")) or p.startswith(name + ".")
                       for p in postgres_only)
            ),
        }, indent=2) + "\n")
        return result
