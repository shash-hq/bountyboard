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


def login_line(browser, base):
    for w, shown in ((390, True), (800, True), (801, False)):
        ctx = browser.new_context(viewport={"width": w, "height": 900})
        page = ctx.new_page()
        page.goto(base + "/", wait_until="networkidle")
        vis = page.evaluate("() => { const a = document.querySelector('.ld-have a'); return !!a && !!a.offsetParent }")
        header_login = page.evaluate("() => { const a = document.querySelector('.ld-login'); return !!a && !!a.offsetParent }")
        check(vis is shown and header_login is (not shown), f"Log in line: {w}px shows {'the line under the hero buttons' if shown else 'Log in in the header'}")
        if shown:
            href = page.get_attribute(".ld-have a", "href")
            check(href == "/accounts/login/", "Log in line: links to the login page")
            reached = False
            for _ in range(20):
                page.keyboard.press("Tab")
                if page.evaluate("() => document.activeElement && document.activeElement.matches('.ld-have a')"):
                    reached = True
                    break
            check(reached, "Log in line: reachable with the Tab key")
        ctx.close()


def stamp_position(browser, base):
    bad = []
    for w in (360, 390, 600, 699, 700, 768, 1024, 1440):
        ctx = browser.new_context(viewport={"width": w, "height": 900})
        page = ctx.new_page()
        page.goto(base + "/", wait_until="networkidle")
        page.evaluate("() => document.querySelector('[data-claim]').classList.add('on')")
        time.sleep(0.8)   # let the slam animation settle
        r = page.evaluate("""() => { const hc = document.querySelector('[data-claim]');
            const stamp = document.querySelector('.hstamp').getBoundingClientRect(), word = document.querySelector('.hct').getBoundingClientRect();
            const h1 = document.querySelector('.hero-h1').getBoundingClientRect();
            return {stampLeft: stamp.left, wordRight: word.right, stampRight: stamp.right, vw: document.documentElement.clientWidth,
                    midDelta: Math.abs((stamp.top + stamp.bottom) / 2 - (word.top + word.bottom) / 2),
                    over: document.documentElement.scrollWidth > document.documentElement.clientWidth}}""")
        if r["over"] or r["stampRight"] > r["vw"] + 1:
            bad.append((w, "overflow", r))
        if w < 700 and (r["stampLeft"] < r["wordRight"] - 1 or r["midDelta"] > 30):
            bad.append((w, "stamp over the letters or off the line", r))
        ctx.close()
    check(not bad, f"CLAIMED stamp: after the period below 700px, no overflow from 360px up {bad[:2]}")


def hero_rest_state(browser, base):
    on = "() => document.querySelectorAll('.hp.on,.hc.on').length"
    # Resting state: plain headline, with motion off and with reduced motion
    for label, kw, init in (("motion paused", {}, "localStorage.setItem('bb.motion','off')"),
                            ("reduced motion", {"reduced_motion": "reduce"}, None)):
        ctx = browser.new_context(viewport={"width": 1280, "height": 900}, **kw)
        if init:
            ctx.add_init_script(init)
        page = ctx.new_page()
        page.goto(base + "/", wait_until="networkidle")
        time.sleep(2)
        check(page.evaluate(on) == 0, f"hero: plain headline at rest with {label}")
        page.hover("[data-post]")
        check(page.evaluate("() => document.querySelector('.hp').classList.contains('on')"), f"hero ({label}): hovering Post it shows the card")
        page.hover("[data-claim]")
        check(page.evaluate("() => document.querySelector('.hc').classList.contains('on') && !document.querySelector('.hp').classList.contains('on')"), f"hero ({label}): hovering Claim it shows the stamp, and Post it clears")
        page.mouse.move(2, 2)
        check(page.evaluate(on) == 0, f"hero ({label}): moving away clears both")
        page.focus(".hero-btns a:nth-child(1)")
        page.keyboard.press("Tab")
        page.keyboard.press("Shift+Tab")
        check(page.evaluate("() => document.querySelector('.hp').classList.contains('on')"), f"hero ({label}): keyboard focus on Post a task shows the card")
        page.keyboard.press("Tab")
        check(page.evaluate("() => document.querySelector('.hc').classList.contains('on') && !document.querySelector('.hp').classList.contains('on')"), f"hero ({label}): focus moving to Find work shows the stamp only")
        page.keyboard.press("Tab")
        check(page.evaluate(on) == 0, f"hero ({label}): focus leaving clears it")
        ctx.close()
    # Pausing motion in the middle of the sequence clears the card and the stamp
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    ctx.add_init_script("localStorage.setItem('bb.motion','on')")
    page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    page.wait_for_function("() => document.querySelectorAll('.hp.on,.hc.on').length === 2", timeout=6000)
    page.click("[data-motion-toggle]")
    page.mouse.move(2, 2)
    time.sleep(0.3)
    check(page.evaluate(on) == 0, "hero: pausing motion mid-sequence clears the card and the stamp")
    time.sleep(4)
    check(page.evaluate(on) == 0, "hero: and the sequence does not restart while paused")
    ctx.close()
    # A tap shows the beat and clears it after 1.8 s
    ctx = browser.new_context(viewport={"width": 390, "height": 800}, has_touch=True, reduced_motion="reduce")
    page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    page.tap("[data-post]")
    check(page.evaluate("() => document.querySelector('.hp').classList.contains('on')"), "hero: a tap shows the card")
    time.sleep(2.3)
    check(page.evaluate(on) == 0, "hero: the tap clears after 1.8 s")
    ctx.close()


SPY = """(() => { const C = window.AudioContext; window.__ticks = 0;
  window.AudioContext = function () { const c = new C(); const o = c.createBufferSource.bind(c);
    c.createBufferSource = () => { window.__ticks++; return o(); }; return c; };
  window.AudioContext.prototype = C.prototype; })()"""


def sound_default(browser, base):
    for w in (1280, 390):
        ctx = browser.new_context(viewport={"width": w, "height": 900})
        ctx.add_init_script(SPY)          # a fresh profile: nothing in localStorage
        page = ctx.new_page()
        page.goto(base + "/", wait_until="networkidle")
        r = page.evaluate("""() => { const b = document.querySelector('[data-sound-toggle]');
            const vis = s => { const e = b.querySelector(s); return getComputedStyle(e).display !== 'none' };
            return {stored: localStorage.getItem('bb.sound'), pressed: b.getAttribute('aria-pressed'), title: b.title, waves: vis('.i-on'), cross: vis('.i-off'), on: BB.soundOn()} }""")
        check(r["stored"] is None and r["pressed"] == "true" and r["waves"] and not r["cross"] and r["on"] and r["title"].startswith("Sound on"),
              f"sound: a fresh profile at {w}px starts ON with the waves icon {r}")
        page.mouse.click(300, 700)         # first gesture unlocks audio; empty space makes no tick of its own
        before = page.evaluate("() => window.__ticks")
        page.hover(".hero-btns a:nth-child(2)")
        time.sleep(0.4)
        after = page.evaluate("() => window.__ticks")
        check(after > before, f"sound: the hover tick plays after the first click at {w}px ({before} -> {after})")
        ctx.close()


def nothing_runs_unseen(browser, base):
    """No interval exists while the tab is hidden, and endless animations stop once they are off screen."""
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    ctx.add_init_script("""window.__live = new Set(); const set = window.setInterval, clear = window.clearInterval;
      window.setInterval = (...a) => { const id = set(...a); window.__live.add(id); return id; };
      window.clearInterval = id => { window.__live.delete(id); clear(id); };""")
    page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    time.sleep(1)
    check(page.evaluate("() => window.__live.size") > 0, "motion: intervals run while the page is looked at")
    offscreen = """() => document.getAnimations().filter(a => a.playState === 'running' && a.effect.getTiming().iterations === Infinity
        && (() => { const r = a.effect.target.closest('.drawer, .rdr').getBoundingClientRect(); return r.bottom <= 0 || r.top >= innerHeight; })())
        .map(a => a.effect.target.getAttribute('class'))"""
    check(page.evaluate(offscreen) == [], "motion: no endless animation runs off screen at the top")
    page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
    time.sleep(1)
    check(page.evaluate(offscreen) == [], "motion: no endless animation runs off screen at the bottom")
    hide = """v => { Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => v});
        document.dispatchEvent(new Event('visibilitychange')); }"""
    page.evaluate(hide, "hidden")
    check(page.evaluate("() => window.__live.size") == 0, "motion: a hidden tab has no interval at all")
    page.evaluate(hide, "visible")
    time.sleep(0.5)
    check(page.evaluate("() => window.__live.size") > 0, "motion: they start again when the tab is back")
    page.evaluate("() => document.querySelector('[data-motion-toggle]').click()")
    check(page.evaluate("() => window.__live.size") == 0, "motion: pausing removes every interval")
    ctx.close()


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
            login_line(browser, base)
            stamp_position(browser, base)
            hero_rest_state(browser, base)
            sound_default(browser, base)
            board_fit(browser, base)
            nothing_runs_unseen(browser, base)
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
