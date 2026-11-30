"""LOG_PROXY_CHAIN: for reading the real proxy chain off a deployment, and silent otherwise."""
import itertools
from unittest import mock

from django.test import TestCase, override_settings

from apps.pages import views

LOGGER = "apps.pages.views"
# documentation addresses (RFC 5737), never real ones
HEADERS = {"REMOTE_ADDR": "192.0.2.10", "HTTP_X_FORWARDED_FOR": "203.0.113.7, 198.51.100.2"}
EXTRA = {"HTTP_COOKIE": "sessionid=secret", "HTTP_USER_AGENT": "agent-string", "HTTP_AUTHORIZATION": "Bearer t"}


class ProxyChainLogTests(TestCase):
    def setUp(self):
        patcher = mock.patch.object(views, "_proxy_lines", itertools.count())
        patcher.start()
        self.addCleanup(patcher.stop)

    @override_settings(LOG_PROXY_CHAIN=True)
    def test_the_number_of_lines_is_bounded(self):
        with mock.patch.object(views, "PROXY_LOG_LIMIT", 2), self.assertLogs(LOGGER) as logs:
            for _ in range(5):
                self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(len(logs.output), 2)

    def test_off_by_default(self):
        with self.assertNoLogs(LOGGER):
            self.client.get("/healthz", **HEADERS)

    @override_settings(LOG_PROXY_CHAIN=True)
    def test_on_it_logs_the_two_values_and_nothing_else(self):
        for path in ("/healthz", "/healthz/"):
            with self.subTest(path=path), self.assertLogs(LOGGER) as logs, self.assertNumQueries(0):
                self.client.get(path + "?token=abc", **HEADERS, **EXTRA)
            self.assertEqual(logs.output, [
                "WARNING:apps.pages.views:proxy chain: remote_addr='192.0.2.10' "
                "x_forwarded_for='203.0.113.7, 198.51.100.2'"
            ])

    @override_settings(LOG_PROXY_CHAIN=True)
    def test_only_healthz_requests_are_logged(self):
        with self.assertNoLogs(LOGGER):
            self.client.get("/", **HEADERS)

    @override_settings(LOG_PROXY_CHAIN=True)
    def test_a_crafted_header_cannot_forge_a_second_line_or_flood_the_log(self):
        with self.assertLogs(LOGGER) as logs:
            self.client.get("/healthz", HTTP_X_FORWARDED_FOR="1.2.3.4\nERROR forged " + "x" * 2000)
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("\n", logs.output[0])
        self.assertLess(len(logs.output[0]), 700)
