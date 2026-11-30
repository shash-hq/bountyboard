"""Time a deployed instance from wherever this runs.

    MEASURE_USERNAME=... MEASURE_PASSWORD=... make measure URL=https://... LOCATION="city, country" NETWORK=broadband
    make measure URL=... LOCATION=... NETWORK=... COLD=1     # the first request after the instance slept

Every request uses a new connection, so each time includes DNS, TCP and TLS from this network. "ttfb" is
until the response headers arrive, "total" until the body is read. If the instance runs with
SERVER_TIMING=1, "server" is the time it reports having spent, which separates it from the network.

Credentials come from the environment and are never written. Output: docs/report/data/instance/<date>.json
(a cold measurement and a warm one on the same day share the file). Nothing here changes data except
logging the measurement account in. Unset SERVER_TIMING when done: it shows timings and uptime to anyone.
"""
import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.cookiejar import CookieJar
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.harness import common  # noqa: E402

OUT = common.ROOT / "docs" / "report" / "data" / "instance"
TIMEOUT = 180  # a sleeping free instance can take about a minute to answer
# A process younger than this when it answers was started by the request itself.
COLD_UPTIME_SECONDS = 120


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect is the response being measured


class Session:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.cookies = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies), NoRedirect())

    def request(self, path, data=None):
        """(status, ttfb ms, total ms, {server timings}, body)."""
        request = urllib.request.Request(
            self.base + path,
            data=urllib.parse.urlencode(data).encode() if data else None,
            # Django checks the Referer of a POST over https. The agent names the script, nothing personal.
            headers={"User-Agent": "bountyboard-measure", "Referer": self.base + path},
        )
        started = time.perf_counter()
        try:
            response = self.opener.open(request, timeout=TIMEOUT)
        except urllib.error.HTTPError as error:
            response = error
        first = (time.perf_counter() - started) * 1000
        body = response.read().decode("utf-8", "replace")
        total = (time.perf_counter() - started) * 1000
        return response.status if hasattr(response, "status") else response.code, first, total, server_timing(
            response.headers.get("Server-Timing", "")
        ), body

    def login(self, username, password):
        """Returns the timed POST. A wrong password or a throttled account stops the run."""
        path = "/accounts/login/"
        *_, body = self.request(path)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', body)
        if not token:
            sys.exit("no CSRF token on the login page")
        result = self.request(path, {"csrfmiddlewaretoken": token[1], "username_or_email": username, "password": password})
        if result[0] != 302:
            sys.exit(f"login did not succeed (HTTP {result[0]}): check the account, or wait if it was throttled")
        return result


def server_timing(header):
    """{"app": 12.3, ...} from a Server-Timing header."""
    return {name: float(value) for name, value in re.findall(r"([\w-]+);dur=([\d.]+)", header)}


def percentile(values, q):
    ordered = sorted(values)
    return round(ordered[max(math.ceil(len(ordered) * q) - 1, 0)], 1)


def summary(results):
    out = {"requests": len(results)}
    for name, values in (
        ("ttfb_ms", [r[1] for r in results]),
        ("total_ms", [r[2] for r in results]),
        ("server_ms", [r[3]["app"] for r in results if "app" in r[3]]),
    ):
        if values:
            out[name] = {"p50": percentile(values, 0.5), "p95": percentile(values, 0.95)}
    return out


def expect(result, status, what):
    if result[0] != status:
        sys.exit(f"{what}: expected HTTP {status}, got {result[0]}")
    return result


def cold(session):
    status, ttfb, total, timings, _ = session.request("/healthz")
    if status != 200:
        sys.exit(f"/healthz answered {status}")
    uptime = timings.get("uptime")
    return {
        "ttfb_ms": round(ttfb, 1), "total_ms": round(total, 1),
        "server_ms": timings.get("app"), "process_uptime_ms": uptime,
        # None when the instance does not report its uptime: then cold rests on the operator's wait.
        "was_cold": None if uptime is None else uptime < COLD_UPTIME_SECONDS * 1000,
    }


def warm(session, username, password, count, login_count, pause):
    for _ in range(2):  # not counted: make sure it is awake
        session.request("/healthz")
    paths = {"healthz": [expect(session.request("/healthz"), 200, "healthz") for _ in range(count)]}
    session.login(username, password)
    board = [expect(session.request("/board/"), 200, "board") for _ in range(count)]
    paths["board"] = board
    link = re.search(r'href="(/bounties/\d+/[\w-]+/)"', board[-1][4])
    if link:
        paths["detail"] = [expect(session.request(link[1]), 200, "detail") for _ in range(count)]
    else:
        print("No bounty on the board, so no detail page to time: post one with the measurement account and rerun.")
    logins = []
    for _ in range(login_count):
        logins.append(Session(session.base).login(username, password))  # a fresh session each time
        time.sleep(pause)
    paths["login_post"] = logins
    return {name: summary(results) for name, results in paths.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", required=True)
    parser.add_argument("--location", required=True, help='where this runs, no finer than a city, e.g. "Jalandhar, India"')
    parser.add_argument("--network", required=True, choices=["broadband", "campus-wifi", "mobile", "other"])
    parser.add_argument("--expect-cold", action="store_true", help="time only the first request after the instance slept")
    parser.add_argument("--requests", type=int, default=30)
    parser.add_argument("--logins", type=int, default=15)
    parser.add_argument("--pause", type=float, default=2.0, help="seconds between logins")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not args.location.strip():
        parser.error("--location must say where this runs")
    if args.requests < 1 or args.logins < 1 or args.pause < 0:
        parser.error("--requests and --logins must be at least 1, --pause not negative")
    if not args.url.startswith("https://") and urllib.parse.urlsplit(args.url).hostname not in ("localhost", "127.0.0.1"):
        sys.exit("The URL must be https: a password is sent to it.")
    session = Session(args.url)
    stamp = datetime.now(timezone.utc)
    out = args.out or OUT / f"{stamp:%Y-%m-%d}.json"
    report = json.loads(out.read_text()) if out.exists() else {}
    context = {
        "measured_at": stamp.isoformat(timespec="seconds"), **common.git_state(), "url": session.base,
        "client_location": args.location, "client_network": args.network,
    }
    if args.expect_cold:
        result = cold(session)
        if result["was_cold"] is False:
            # Writing it would replace a real cold measurement made earlier the same day.
            sys.exit("The process had been up for a while: not a cold start, nothing written. Wait longer.")
        report["cold"] = {**context, **result}
    else:
        username, password = os.environ.get("MEASURE_USERNAME"), os.environ.get("MEASURE_PASSWORD")
        if not (username and password):
            sys.exit("Set MEASURE_USERNAME and MEASURE_PASSWORD in the environment.")
        report["warm"] = {**context, "paths": warm(session, username, password, args.requests, args.logins, args.pause)}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["cold" if args.expect_cold else "warm"], indent=2))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
