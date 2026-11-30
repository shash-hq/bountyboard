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
        postgres_only = {test.id() for test in flatten(suite) if getattr(type(test), "postgres_only", None)}
        started = time.monotonic()
        result = super().run_suite(suite, **kwargs)
        skipped = [{"test": test.id(), "reason": reason} for test, reason in result.skipped]
        Path(os.environ["BB_TESTS_JSON"]).write_text(json.dumps({
            "tests": result.testsRun,
            "seconds": round(time.monotonic() - started, 1),
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": skipped,
            "postgres_only_tests": len(postgres_only),
            # a skipped class reports itself once, under its class name
            "postgres_only_skipped": sorted(
                s["test"] for s in skipped if any(p == s["test"] or p.startswith(s["test"] + ".") for p in postgres_only)
            ),
        }, indent=2) + "\n")
        return result
