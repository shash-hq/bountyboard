"""Every authenticated tick leaves a TickRun row, and tick_cadence summarises them."""
import json
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib import admin
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import TickRun

SECRET = "s" * 40
URL = "/internal/tick/"


@override_settings(TICK_SECRET=SECRET)
class TickRunTests(TestCase):
    def setUp(self):
        cache.clear()

    def tick(self, secret=SECRET, **headers):
        return self.client.post(URL, HTTP_X_TICK_SECRET=secret, **headers)

    def test_a_run_records_its_source_counts_duration_and_commit(self):
        with mock.patch.dict("os.environ", {"RENDER_GIT_COMMIT": "a" * 40}):
            response = self.tick(HTTP_X_TICK_SOURCE="pg_cron")
        run = TickRun.objects.get()
        self.assertEqual((run.source, run.commit, run.errors), ("pg_cron", "a" * 40, []))
        self.assertEqual(run.counts, response.json())
        self.assertGreaterEqual(run.duration_ms, 0)

    def test_a_missing_or_odd_source_is_recorded_as_unknown(self):
        for value in (None, "", "a b", "x" * 33, "<script>"):
            self.tick(**({} if value is None else {"HTTP_X_TICK_SOURCE": value}))
        self.assertEqual({run.source for run in TickRun.objects.all()}, {"unknown"})

    def test_a_failed_task_is_named_in_the_run(self):
        with mock.patch("apps.bounties.tick.services.sweep_expired", side_effect=RuntimeError("boom")):
            self.assertEqual(self.tick().status_code, 500)
        run = TickRun.objects.get()
        self.assertEqual(run.errors, ["expired"])
        self.assertNotIn("expired_error", run.counts)

    def test_a_refused_call_records_nothing(self):
        self.assertEqual(self.tick(secret="wrong").status_code, 403)
        self.assertFalse(TickRun.objects.exists())

    def test_a_failure_to_record_does_not_fail_the_tick(self):
        with mock.patch.object(TickRun.objects, "create", side_effect=RuntimeError("full")):
            self.assertEqual(self.tick().status_code, 200)

    def test_runs_older_than_thirty_days_are_pruned(self):
        for days in (31, 29):
            TickRun.objects.create(started_at=timezone.now() - timedelta(days=days), duration_ms=1, source="old")
        self.tick()
        ages = sorted((timezone.now() - run.started_at).days for run in TickRun.objects.all())
        self.assertEqual(ages, [0, 29])

    def test_the_admin_is_read_only(self):
        model_admin = admin.site._registry[TickRun]
        self.assertFalse(model_admin.has_add_permission(None))
        self.assertFalse(model_admin.has_change_permission(None))
        self.assertFalse(model_admin.has_delete_permission(None))

    def test_both_schedulers_name_themselves(self):
        sql = (settings.BASE_DIR / "docs" / "ops" / "tick-scheduler.sql").read_text()
        workflow = (settings.BASE_DIR / ".github" / "workflows" / "tick.yml").read_text()
        self.assertIn("'X-Tick-Source', 'pg_cron'", sql)
        self.assertIn('-H "X-Tick-Source: github-actions"', workflow)


class TickCadenceTests(TestCase):
    def run_command(self, *args):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "cadence.json"
            call_command("tick_cadence", *args, "--out", str(out), stdout=StringIO())
            return json.loads(out.read_text())

    def add(self, minutes_ago, source="pg_cron", duration=100, errors=()):
        TickRun.objects.create(started_at=timezone.now() - timedelta(minutes=minutes_ago), duration_ms=duration,
                               source=source, errors=list(errors), commit="abc")

    def test_gaps_and_durations_per_source(self):
        for minutes, duration in ((40, 100), (30, 300), (20, 200), (5, 900)):
            self.add(minutes, duration=duration)
        self.add(25, source="github-actions", errors=["outbox"])
        report = self.run_command()

        cron = report["by_source"]["pg_cron"]
        self.assertEqual((cron["runs"], cron["runs_with_errors"]), (4, 0))
        self.assertEqual({k: round(v / 60) for k, v in cron["gap_seconds"].items()}, {"p50": 10, "p95": 15, "max": 15})
        self.assertEqual(cron["duration_ms"], {"p50": 200, "p95": 900, "max": 900})
        self.assertIsNone(report["by_source"]["github-actions"]["gap_seconds"])
        self.assertEqual((report["all_sources"]["runs"], report["all_sources"]["runs_with_errors"]), (5, 1))
        self.assertEqual(report["deployed_commits"], ["abc"])
        self.assertIn("git_sha", report)

    def test_runs_outside_the_window_are_ignored(self):
        self.add(10)
        self.add(60 * 24 * 5)
        self.assertEqual(self.run_command("--days", "3")["all_sources"]["runs"], 1)

    def test_it_refuses_a_window_longer_than_the_retention(self):
        self.add(10)
        with self.assertRaisesMessage(CommandError, "between 1 and 30"):
            self.run_command("--days", "31")

    def test_it_fails_when_there_is_nothing_to_summarise(self):
        with self.assertRaisesMessage(CommandError, "No tick has been recorded"):
            self.run_command()
