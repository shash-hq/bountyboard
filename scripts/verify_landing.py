"""Browser checks for the landing page: FAQ focus, header wrapping, reduced motion, board fit.

    DATABASE_URL=postgres://localhost/bountyboard python scripts/verify_landing.py

Starts the app against a throwaway database (never the one DATABASE_URL names). Needs the Playwright
browser once: `python -m playwright install chromium`. Exits non-zero on the first failed check.
"""
import os
import sys
import threading
import time
from pathlib import Path
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.dev"
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")  # the board check seeds rows while a browser runs
os.environ.setdefault("LANDING_BOARD_MIN_OPEN", "1")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

settings.MIDDLEWARE = [m for m in settings.MIDDLEWARE if not m.startswith("debug_toolbar")]
settings.INSTALLED_APPS = [a for a in settings.INSTALLED_APPS if a != "debug_toolbar"]

from datetime import timedelta  # noqa: E402

from django.core.wsgi import get_wsgi_application  # noqa: E402
from django.db import connection  # noqa: E402
from django.test.utils import setup_databases, setup_test_environment, teardown_databases, teardown_test_environment  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.accounts.testing import create_verified_user  # noqa: E402
from apps.bounties.models import Bounty  # noqa: E402

failures = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        failures.append(what)


def faq_focus(page):
    page.goto(page.url.split("#")[0], wait_until="networkidle")
    closed = page.evaluate("""() => [...document.querySelectorAll('.fq')].map(d => {
        const p = d.querySelector('.fqp'); return {on: d.classList.contains('on'), inert: p.hasAttribute('inert'), hidden: p.getAttribute('aria-hidden')}})""")
    check([c["inert"] for c in closed] == [False, True, True, True], "FAQ: only the open answer is not inert")
    check([c["hidden"] for c in closed] == [None, "true", "true", "true"], "FAQ: closed answers are aria-hidden")
    focused = page.evaluate("() => { const a = document.querySelector('.fq:nth-child(3) .fqp a'); a.focus(); return document.activeElement === a; }")
    check(not focused, "FAQ: the guidelines link in a closed answer cannot take focus")
    page.click(".fq:nth-child(3) summary")
    time.sleep(0.6)
    state = page.evaluate("""() => { const p = document.querySelector('.fq:nth-child(3) .fqp'); const a = p.querySelector('a'); a.focus();
        return {inert: p.hasAttribute('inert'), hidden: p.hasAttribute('aria-hidden'), focused: document.activeElement === a,
                expanded: document.querySelector('.fq:nth-child(3) summary').getAttribute('aria-expanded'),
                other: document.querySelector('.fq:nth-child(1) .fqp').hasAttribute('inert')}}""")
    check(not state["inert"] and not state["hidden"] and state["focused"], "FAQ: opening an answer removes inert and aria-hidden")
    check(state["expanded"] == "true" and state["other"], "FAQ: aria-expanded follows, and the previous answer closes (inert again)")
    page.keyboard.press("Shift+Tab")  # back onto the summary, then Enter closes it
    page.focus(".fq:nth-child(3) summary")
    page.keyboard.press("Enter")
    time.sleep(0.6)
    check(page.evaluate("() => document.querySelector('.fq:nth-child(3) .fqp').hasAttribute('inert')"), "FAQ: Enter on the question closes it and makes it inert again")


def header_wrapping(browser, base):
    bad = []
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    for w in (360, 375, 390, 700, 710, 770, 800, 801, 1024, 1100, 1280, 1440):
        page.set_viewport_size({"width": w, "height": 900})
        r = page.evaluate("""() => { const h = document.querySelector('.ld-head');
            const kids = [...h.children].filter(e => getComputedStyle(e).display !== 'none');
            const tops = kids.map(k => Math.round(k.getBoundingClientRect().top));
            return {spread: Math.max(...tops) - Math.min(...tops),
                    wrapped: [...h.querySelectorAll('a,button')].filter(e => e.offsetParent && e.getBoundingClientRect().height > 60).length,
                    right: h.querySelector('.ld-actions').getBoundingClientRect().right,
                    over: document.documentElement.scrollWidth > document.documentElement.clientWidth}}""")
        if r["spread"] > 40 or r["wrapped"] or r["right"] > w or r["over"]:
            bad.append((w, r))
    ctx.close()
    check(not bad, f"header: one row, no wrapping, no sideways scroll at 360-1440px {bad[:2]}")


def reduced_motion(browser, base):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
    ctx.add_init_script("localStorage.setItem('bb.motion','on')")  # the saved choice must not matter
    page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    time.sleep(13)
    r = page.evaluate("""() => ({motionOn: BB.motionOn(), running: document.getAnimations().filter(a => a.playState === 'running').length,
        pulses: document.querySelectorAll('.ld-pulse.go-a,.ld-pulse.go-b,.note.go-a,.note.go-b').length})""")
    ctx.close()
    check(r["motionOn"] is False and r["running"] == 0 and r["pulses"] == 0, f"reduced motion: no timers, no running animation {r}")


def board_fit(browser, base):
    bad = []
    for w in (1920, 1440, 1300, 1280, 1279, 1100, 820, 700, 600, 390, 360):
        ctx = browser.new_context(viewport={"width": w, "height": 900})
        ctx.add_init_script("localStorage.setItem('bb.motion','off')")
        page = ctx.new_page()
        page.goto(base + "/", wait_until="networkidle")
        r = page.evaluate("""() => { const s = document.querySelector('[data-city]').getBoundingClientRect(); let L = 1e9, R = -1e9, T = 1e9, B = -1e9;
            document.querySelectorAll('[data-city] .cf, [data-city] .cell').forEach(e => { const r = e.getBoundingClientRect(); if (!r.width) return;
              L = Math.min(L, r.left); R = Math.max(R, r.right); T = Math.min(T, r.top); B = Math.max(B, r.bottom) });
            return [L - s.left, s.right - R, T - s.top, s.bottom - B] }""")
        if min(r) < 0:
            bad.append((w, [round(x) for x in r]))
        ctx.close()
    check(not bad, f"board: every block fully inside its stage at rest {bad}")


def main():
    if connection.vendor != "postgresql":
        sys.exit("DATABASE_URL must point at PostgreSQL.")
    connection.settings_dict["CONN_MAX_AGE"] = 0
    setup_test_environment(debug=True)
    databases = setup_databases(verbosity=0, interactive=False)
    try:
        poster = create_verified_user("verify_poster", "verify.poster@example.org", "pw-for-tests-123", campus=True)
        categories = ["Tech", "Design", "Writing", "Academics", "Errands", "Other"]
        for i in range(60):
            Bounty(poster=poster, title=f"Sample task {i:02d}", description="Twenty characters of text here.",
                   category=categories[i % 6], reward=[60, 150, 600, 2000, 10000][i % 5],
                   deadline=timezone.now() + timedelta(hours=5 + i)).save()
        server = make_server("127.0.0.1", 0, get_wsgi_application())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(base + "/", wait_until="networkidle")
            faq_focus(page)
            page.close()
            header_wrapping(browser, base)
            reduced_motion(browser, base)
            board_fit(browser, base)
            browser.close()
        server.shutdown()
    finally:
        teardown_databases(databases, verbosity=0)
        teardown_test_environment()
    if failures:
        sys.exit(f"{len(failures)} check(s) failed")
    print("landing verified")


if __name__ == "__main__":
    main()
