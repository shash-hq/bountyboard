"""Accessibility checks: axe-core, a keyboard pass and screen-reader names, at 390px and 1280px.

    DATABASE_URL=postgres://localhost/bountyboard python scripts/verify_a11y.py

Fails on any serious or critical axe violation (moderate and minor ones are printed), on a control the
keyboard cannot reach or leave, and on decoration that a screen reader would read. Runs against a
throwaway database. Needs the Playwright browser once: `python -m playwright install chromium`.
axe-core (Deque, MPL-2.0) is not part of the project: the pinned release is downloaded once and its
SHA-256 checked. Set AXE_PATH to use a copy you already have.
"""
import hashlib
import os
import sys
import tempfile
import threading
import urllib.request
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
from apps.bounties import services  # noqa: E402
from apps.bounties.models import Bounty  # noqa: E402

AXE_VERSION = "4.14.1"
AXE_SHA256 = "29348999450cdf2849a8e70b7912fc2da85a849da39c0d0d5394f51d4a9ed95c"
AXE_URL = f"https://cdn.jsdelivr.net/npm/axe-core@{AXE_VERSION}/axe.min.js"
WIDTHS = {390: 844, 1280: 900}
failures = []
lesser = {}  # (rule, impact) -> [where]


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        failures.append(what)


def axe_source() -> str:
    path = Path(os.environ.get("AXE_PATH") or Path(tempfile.gettempdir()) / f"axe-{AXE_VERSION}.min.js")
    if not path.exists():
        with urllib.request.urlopen(AXE_URL, timeout=60) as response:
            path.write_bytes(response.read())
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != AXE_SHA256:
        sys.exit(f"{path}: not the pinned axe-core {AXE_VERSION} (checksum differs)")
    return data.decode()


class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def audit(page, axe, where):
    page.wait_for_timeout(700)  # entrance animations would otherwise be judged half-faded
    page.add_script_tag(content=axe)
    found = page.evaluate("""async () => (await axe.run(document, {resultTypes: ['violations']})).violations.map(
        v => ({id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.slice(0, 3).map(n => n.target.join(' '))}))""")
    bad = [v for v in found if v["impact"] in ("serious", "critical")]
    for v in found:
        if v not in bad:
            lesser.setdefault((v["id"], v["impact"], v["help"]), []).append(where)
    check(not bad, f"{where}: no serious or critical axe violation " + "; ".join(f"{v['id']} {v['nodes']}" for v in bad))


def pages_audit(browser, base, axe, screens):
    for width, height in WIDTHS.items():
        for name, path, cookie, prepare in screens:
            ctx = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce")
            if cookie:
                ctx.add_cookies([cookie])
            page = ctx.new_page()
            response = page.goto(base + path, wait_until="networkidle")
            check(response.status == 200, f"{name} {width}px loads")
            if prepare:
                prepare(page)
            audit(page, axe, f"{name} {width}px")
            ctx.close()


def step(number):
    def prepare(page):
        if number >= 2:
            page.fill("#id_title", "Clean up 12 slides for Friday")
            page.click("[data-next]")
        if number >= 3:
            page.fill("#id_description", "Twelve slides need cleaning up: spacing, fonts and a chart.")
            page.click("[data-next]")
    return prepare


def open_all(selector):
    return lambda page: page.evaluate("s => document.querySelectorAll(s).forEach(d => d.open = true)", selector)


FOCUS_KEY = "() => { const e = document.activeElement; return e === document.body ? '' : e.outerHTML.slice(0, 120); }"


def tab_until(page, selector, limit=200):
    """Press Tab until the focused element matches, or give up."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        if page.evaluate("s => !!document.activeElement && document.activeElement.matches(s)", selector):
            return True
    return False


def keyboard(browser, base, as_claimant, task_path):
    def open_page(path, cookie=None, width=1280):
        ctx = browser.new_context(viewport={"width": width, "height": WIDTHS.get(width, 844)})
        if cookie:
            ctx.add_cookies([cookie])
        page = ctx.new_page()
        page.goto(base + path, wait_until="networkidle")
        return ctx, page

    for width in WIDTHS:
        # The landing page: sound and motion toggles, FAQ, category tabs, and no trap.
        ctx, page = open_page("/", width=width)
        for attr, label in (("data-sound-toggle", "sound"), ("data-motion-toggle", "motion")):
            page.goto(base + "/", wait_until="networkidle")
            reached = tab_until(page, f"[{attr}]")
            before = page.get_attribute(f"[{attr}]", "aria-pressed")
            page.keyboard.press("Enter")
            middle = page.get_attribute(f"[{attr}]", "aria-pressed")
            page.keyboard.press("Space")
            after = page.get_attribute(f"[{attr}]", "aria-pressed")
            check(reached and before != middle and after == before,
                  f"keyboard {width}px: the {label} toggle is reached and works with Enter and Space ({before} {middle} {after})")
        page.goto(base + "/", wait_until="networkidle")
        tabs = page.locator("[role=tablist] [role=tab]")
        count = tabs.count()
        tabs.first.focus()
        page.keyboard.press("ArrowRight")
        second = page.evaluate("() => document.activeElement.getAttribute('aria-selected')")
        moved = page.evaluate("() => [...document.querySelectorAll('[role=tablist] [role=tab]')].indexOf(document.activeElement)")
        check(count == 6 and moved == 1 and second == "true", f"keyboard {width}px: arrow keys move between the category tabs")
        page.keyboard.press("Tab")
        check(page.evaluate("() => document.activeElement.getAttribute('role') !== 'tab'"), f"keyboard {width}px: Tab leaves the tabs")
        summary = page.locator("details summary").first
        summary.focus()
        opened = lambda: summary.get_attribute("aria-expanded")
        was = opened()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        check(opened() != was, f"keyboard {width}px: Enter opens a FAQ answer")
        page.keyboard.press("Space")
        page.wait_for_timeout(500)
        check(opened() == was, f"keyboard {width}px: Space closes it")
        page.goto(base + "/", wait_until="networkidle")
        seen = []
        for _ in range(300):
            page.keyboard.press("Tab")
            seen.append(page.evaluate(FOCUS_KEY))
            if len(seen) > 5 and seen[-1] and seen[-1] == seen[0]:
                break
        check(seen[-1] == seen[0], f"keyboard {width}px: Tab goes all round the landing page, so nothing traps it")
        ctx.close()

        # The post form, three steps by keyboard only.
        ctx, page = open_page("/bounties/new/", as_claimant, width)
        page.focus("#id_title")
        page.keyboard.type("Clean up 12 slides for Friday")
        ok = tab_until(page, "[data-next]")
        page.keyboard.press("Enter")
        check(ok and page.is_visible("#id_description"), f"keyboard {width}px: post step 1 to 2")
        page.focus("#id_description")
        page.keyboard.type("Twelve slides need cleaning up: spacing, fonts and a chart.")
        ok = tab_until(page, "[data-next]")
        page.keyboard.press("Enter")
        check(ok and page.is_visible("#id_reward"), f"keyboard {width}px: post step 2 to 3")
        check(tab_until(page, "[data-submit]"), f"keyboard {width}px: the post button is reached")
        ctx.close()

        # The report form on a task.
        ctx, page = open_page(task_path, as_claimant, width)
        ok = tab_until(page, "details.report-card summary")
        page.keyboard.press("Enter")
        fields = tab_until(page, "#id_reason") and tab_until(page, "#id_note") and tab_until(page, "details.report-card button[type=submit]")
        check(ok and fields, f"keyboard {width}px: the report form opens and every field is reached")
        page.keyboard.press("Tab")
        check(page.evaluate("() => !document.activeElement.closest('details.report-card form')"), f"keyboard {width}px: Tab leaves the report form")
        ctx.close()


def screen_reader(browser, base, as_claimant, task_path):
    unnamed = """() => [...document.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, summary')]
      .filter(e => e.checkVisibility({visibilityProperty: true}) && !e.closest('[aria-hidden=true], [inert]'))
      .filter(e => !(e.getAttribute('aria-label') || e.getAttribute('aria-labelledby') || e.textContent.trim() || e.title
                     || (e.labels && e.labels.length) || e.getAttribute('placeholder') || e.value))
      .map(e => e.outerHTML.slice(0, 100))"""
    # Pictures made of elements: the 3D drawer and block board, the radar, the drawings and the effects.
    decoration = """() => [...document.querySelectorAll(
        '.ld-bg, .notes, .trk, .pt-vis, .rdr-art, .city-stage, .drawer-stage, .dlist, .tt, svg')]
      .filter(e => e.checkVisibility() && !e.closest('[aria-hidden=true]') && !e.getAttribute('aria-label')
                   && !e.getAttribute('role'))
      .map(e => e.tagName.toLowerCase() + '.' + (e.getAttribute('class') || '') + ' ' + e.textContent.trim().slice(0, 40))"""
    for path, cookie, name in (("/", None, "landing"), ("/board/", as_claimant, "board"), (task_path, as_claimant, "task"),
                               ("/bounties/new/", as_claimant, "post"), ("/me/", as_claimant, "me")):
        for width, height in WIDTHS.items():
            ctx = browser.new_context(viewport={"width": width, "height": height})
            if cookie:
                ctx.add_cookies([cookie])
            page = ctx.new_page()
            page.goto(base + path, wait_until="networkidle")
            found = page.evaluate(unnamed)
            check(not found, f"{name} {width}px: every control has a name {found[:3]}")
            found = page.evaluate(decoration)
            check(not found, f"{name} {width}px: decoration is hidden from screen readers {found[:4]}")
            ctx.close()


def main():
    if connection.vendor != "postgresql":
        sys.exit("DATABASE_URL must point at PostgreSQL.")
    axe = axe_source()
    connection.settings_dict["CONN_MAX_AGE"] = 0
    setup_test_environment(debug=True)
    databases = setup_databases(verbosity=0, interactive=False)
    try:
        def person(name, **extra):
            return create_verified_user(name, f"{name}@example.org", "pw-for-tests-123", campus=True, **extra)

        poster, claimant = person("a11y_poster", first_name="Meera", last_name="Nair"), person("a11y_claimant")
        boss = person("a11y_mod")
        boss.is_superuser = True
        boss.save()

        def task(owner, title, days=2):
            b = Bounty(poster=owner, title=title, description="Twelve slides need cleaning up: spacing, fonts and a chart.",
                       category="Design", reward=300, deadline=timezone.now() + timedelta(days=days))
            b.save()
            return b

        theirs = task(poster, "Clean up 12 slides for Friday", 1)
        task(poster, "Another open task", 4)
        mine = task(claimant, "A task of my own")
        services.create_claim(mine.pk, poster, "I pass the print shop at five.")
        services.create_claim(task(poster, "One more to pitch for").pk, claimant, "I can do this one this week.")
        services.create_claim(theirs.pk, person("a11y_other"), "I have done decks like this before.")
        theirs.reports.create(reporter=claimant, reason="SCAM", note="This reads like an advert.")

        server = make_server("127.0.0.1", 0, get_wsgi_application(), server_class=Server, handler_class=Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        def cookie(user):
            client = Client()
            client.force_login(user)
            return {"name": settings.SESSION_COOKIE_NAME, "value": client.cookies[settings.SESSION_COOKIE_NAME].value, "url": base}

        as_claimant, as_poster, as_mod = cookie(claimant), cookie(poster), cookie(boss)
        # A task the claimant has not pitched for or reported, so the pitch and report forms show.
        fresh = task(poster, "A fresh one to look at", 3)
        screens = [
            ("landing", "/", None, None),
            ("landing, FAQ open", "/", None, open_all("details")),
            ("board", "/board/", as_claimant, None),
            ("task, pitcher", fresh.get_absolute_url(), as_claimant, None),
            ("task, report form open", fresh.get_absolute_url(), as_claimant, open_all("details.report-card")),
            ("task, poster", theirs.get_absolute_url(), as_poster, None),
            ("task, poster confirming", theirs.get_absolute_url(), as_poster, open_all("details.confirm")),
            ("post step 1", "/bounties/new/", as_claimant, step(1)),
            ("post step 2", "/bounties/new/", as_claimant, step(2)),
            ("post step 3", "/bounties/new/", as_claimant, step(3)),
            ("me", "/me/", as_claimant, None),
            ("settings", "/accounts/profile/contact/", as_claimant, None),
            ("moderation queue", "/bounties/mod/", as_mod, None),
        ]
        from playwright.sync_api import sync_playwright

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                pages_audit(browser, base, axe, screens)
                keyboard(browser, base, as_claimant, fresh.get_absolute_url())
                screen_reader(browser, base, as_claimant, fresh.get_absolute_url())
                connections.close_all()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
    finally:
        teardown_databases(databases, verbosity=0)
        teardown_test_environment()

    print("\nModerate and minor findings (not failing):")
    for (rule, impact, text), where in sorted(lesser.items()):
        print(f"  {impact:8} {rule}: {text} [{len(where)} views, e.g. {where[0]}]")
    if failures:
        sys.exit(f"{len(failures)} check(s) failed")
    print("accessibility verified")


if __name__ == "__main__":
    main()
