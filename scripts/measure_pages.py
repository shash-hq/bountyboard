"""Weigh the landing page and the board, and measure how much they move while fonts load.

    DATABASE_URL=postgres://localhost/bountyboard python scripts/measure_pages.py

Per page, at 390 and 1280: requests, bytes by type (text gzipped, as a server would send it; fonts as
they are), layout shift with every font answering late, and how many interval callbacks run in five
seconds at the top of the page, scrolled to the bottom, and with the tab hidden. Local server, throwaway
database. The deployment also compresses with Brotli, so its transfer sizes are a little smaller.
"""
import gzip
import os
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.dev"
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")
os.environ.setdefault("LANDING_BOARD_MIN_OPEN", "1")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

settings.MIDDLEWARE = [m for m in settings.MIDDLEWARE if not m.startswith("debug_toolbar")]
settings.INSTALLED_APPS = [a for a in settings.INSTALLED_APPS if a != "debug_toolbar"]

from django.core.wsgi import get_wsgi_application  # noqa: E402
from django.db import connection, connections  # noqa: E402
from django.test import Client  # noqa: E402
from django.test.utils import setup_databases, setup_test_environment, teardown_databases, teardown_test_environment  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.accounts.testing import create_verified_user  # noqa: E402
from apps.bounties.models import Bounty  # noqa: E402

COUNT_TICKS = """window.__ticks = 0; const real = window.setInterval;
  window.setInterval = (fn, ms, ...a) => real(() => { window.__ticks++; fn(...a); }, ms);"""
SHIFTS = """window.__shift = 0; new PerformanceObserver(list => { for (const e of list.getEntries()) if (!e.hadRecentInput) window.__shift += e.value; })
  .observe({type: 'layout-shift', buffered: true});"""
HIDE = """() => { Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});
  document.dispatchEvent(new Event('visibilitychange')); }"""


class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def ticks_in(page, seconds=5):
    page.evaluate("() => { window.__ticks = 0 }")
    page.wait_for_timeout(seconds * 1000)
    return page.evaluate("() => window.__ticks")


def measure(browser, base, path, width, cookie):
    def context():
        ctx = browser.new_context(viewport={"width": width, "height": 844 if width == 390 else 900})
        if cookie:
            ctx.add_cookies([cookie])
        return ctx

    ctx = context()
    page = ctx.new_page()
    sizes, count = {}, []

    def record(response):
        kind = response.request.resource_type
        body = response.body()
        if kind != "font" and not response.url.endswith((".png", ".woff2")):
            body = gzip.compress(body, 6)
        sizes[kind] = sizes.get(kind, 0) + len(body)
        count.append(response.url)

    page.on("response", record)
    page.goto(base + path, wait_until="networkidle")
    page.wait_for_timeout(1000)
    ctx.close()

    # Layout shift: fonts held back, so the fallback paints first and the swap is visible.
    ctx = context()
    ctx.add_init_script(SHIFTS)
    page = ctx.new_page()

    def late(route):
        time.sleep(0.8)
        route.continue_()

    page.route("**/*.woff2", late)
    page.goto(base + path, wait_until="networkidle")
    page.wait_for_timeout(2000)
    shift = page.evaluate("() => window.__shift")
    ctx.close()

    ctx = context()
    ctx.add_init_script(COUNT_TICKS)
    page = ctx.new_page()
    page.goto(base + path, wait_until="networkidle")
    top = ticks_in(page)
    page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(500)
    bottom = ticks_in(page)
    page.evaluate(HIDE)
    page.wait_for_timeout(500)
    hidden = ticks_in(page)
    ctx.close()
    return {"requests": len(count), "html": sizes.get("document", 0), "css": sizes.get("stylesheet", 0),
            "js": sizes.get("script", 0), "fonts": sizes.get("font", 0), "total": sum(sizes.values()),
            "shift": round(shift, 4), "ticks": (top, bottom, hidden)}


def main():
    if connection.vendor != "postgresql":
        sys.exit("DATABASE_URL must point at PostgreSQL.")
    connection.settings_dict["CONN_MAX_AGE"] = 0
    setup_test_environment(debug=True)
    databases = setup_databases(verbosity=0, interactive=False)
    try:
        user = create_verified_user("measure_user", "measure@example.org", "pw-for-tests-123", campus=True)
        poster = create_verified_user("measure_poster", "poster@example.org", "pw-for-tests-123", campus=True)
        for i in range(12):
            Bounty(poster=poster, title=f"Print and bind a lab record {i}", description="Twenty characters of text here.",
                   category="Errands", reward=150 + i * 10, deadline=timezone.now() + timedelta(days=2 + i)).save()
        server = make_server("127.0.0.1", 0, get_wsgi_application(), server_class=Server, handler_class=Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        client = Client()
        client.force_login(user)
        cookie = {"name": settings.SESSION_COOKIE_NAME, "value": client.cookies[settings.SESSION_COOKIE_NAME].value, "url": base}
        from playwright.sync_api import sync_playwright

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                print("page     width  requests    html     css      js   fonts   total  shift   ticks in 5s: top/bottom/hidden")
                for name, path, who in (("landing", "/", None), ("board", "/board/", cookie)):
                    for width in (390, 1280):
                        r = measure(browser, base, path, width, who)
                        print(f"{name:8} {width:5}  {r['requests']:8} {r['html']:7} {r['css']:7} {r['js']:7} {r['fonts']:7} "
                              f"{r['total']:7}  {r['shift']:<6}  {r['ticks'][0]}/{r['ticks'][1]}/{r['ticks'][2]}")
                connections.close_all()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
    finally:
        teardown_databases(databases, verbosity=0)
        teardown_test_environment()


if __name__ == "__main__":
    main()
