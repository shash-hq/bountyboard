"""Server-Timing is off unless asked for, and the measurement script reads what it sends."""
import json
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import LiveServerTestCase, SimpleTestCase, override_settings

from apps.accounts.testing import create_verified_user
from scripts import measure_instance

MIDDLEWARE = "config.middleware.ServerTimingMiddleware"
PASSWORD = "pw-12345-abc"


class ServerTimingTests(SimpleTestCase):
    def test_it_is_not_installed_by_default(self):
        self.assertNotIn(MIDDLEWARE, settings.MIDDLEWARE)
        self.assertNotIn("Server-Timing", self.client.get("/healthz").headers)

    def test_when_installed_it_reports_app_time_and_uptime(self):
        with override_settings(MIDDLEWARE=[MIDDLEWARE, *settings.MIDDLEWARE]):
            header = self.client.get("/healthz").headers["Server-Timing"]
        self.assertEqual(set(measure_instance.server_timing(header)), {"app", "uptime"})

    def test_percentiles_are_nearest_rank(self):
        self.assertEqual((measure_instance.percentile(range(1, 21), 0.5), measure_instance.percentile(range(1, 21), 0.95)), (10, 19))


@override_settings(MIDDLEWARE=[MIDDLEWARE, *settings.MIDDLEWARE])
class MeasureAgainstALiveServerTests(LiveServerTestCase):
    def run_script(self, *args):
        argv = ["measure_instance", "--url", self.live_server_url, "--location", "test", "--network", "other", *args]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run.json"
            env = {"MEASURE_USERNAME": "meter", "MEASURE_PASSWORD": PASSWORD}
            with mock.patch("sys.argv", [*argv, "--out", str(out)]), mock.patch.dict("os.environ", env), mock.patch("builtins.print"):
                measure_instance.main()
            return out.read_text()

    def test_a_warm_run_times_every_page_and_never_writes_the_password(self):
        user = create_verified_user("meter", "meter@example.org", PASSWORD)
        from apps.bounties import services
        from django.utils import timezone
        from datetime import timedelta

        services.create_bounty(user, title="A bounty to open", description="d" * 30, reward=100,
                               deadline=timezone.now() + timedelta(days=2))
        text = self.run_script("--requests", "2", "--logins", "2", "--pause", "0")
        self.assertNotIn(PASSWORD, text)
        paths = json.loads(text)["warm"]["paths"]
        self.assertEqual(set(paths), {"healthz", "board", "detail", "login_post"})
        for name, numbers in paths.items():
            with self.subTest(path=name):
                self.assertEqual(numbers["requests"], 2)
                self.assertEqual(set(numbers), {"requests", "ttfb_ms", "total_ms", "server_ms"})

    def test_a_cold_run_on_a_new_process_is_written(self):
        with mock.patch.object(measure_instance, "COLD_UPTIME_SECONDS", 10**9):
            report = json.loads(self.run_script("--expect-cold"))["cold"]
        self.assertIs(report["was_cold"], True)
        self.assertIn("ttfb_ms", report)

    def test_a_run_on_a_warm_process_writes_nothing(self):
        with mock.patch.object(measure_instance, "COLD_UPTIME_SECONDS", 0), self.assertRaisesRegex(SystemExit, "nothing written"):
            self.run_script("--expect-cold")

    def test_nonsense_arguments_are_refused(self):
        create_verified_user("meter", "meter@example.org", PASSWORD)  # so only the validation can stop it
        for bad in (["--requests", "0"], ["--logins", "0"], ["--pause", "-1"], ["--location", " "]):
            with self.subTest(args=bad), mock.patch("sys.stderr"), self.assertRaises(SystemExit) as raised:
                self.run_script(*bad)
            self.assertEqual(raised.exception.code, 2)  # argparse's refusal, not a failure further on

    def test_a_wrong_password_stops_the_run(self):
        create_verified_user("meter", "meter@example.org", "a different password 123")
        with self.assertRaisesRegex(SystemExit, "login did not succeed"):
            self.run_script("--requests", "1", "--logins", "1", "--pause", "0")
