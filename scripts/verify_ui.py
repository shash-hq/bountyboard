"""Browser checks for the landing page and the four app screens, at 375px and 1280px.

    DATABASE_URL=postgres://localhost/bountyboard python scripts/verify_ui.py

Checks: no console errors, no sideways scroll, nothing moves on its own under reduced motion, every
link and form works with JavaScript off, the keyboard reaches every control with visible focus,
Enter and Space toggle the FAQ, and every text colour pair on those pages, the styleguide and a form
error meets WCAG AA (the pairs are printed). Runs against a throwaway database (never the one DATABASE_URL names). Needs the
Playwright browser once: `python -m playwright install chromium`. Exits non-zero if a check fails.
"""
import os
import sys
import threading
from datetime import timedelta
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.dev"
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")  # rows are read while a browser runs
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
from apps.bounties.models import Bounty, BountyStatus, ClaimStatus  # noqa: E402

PW = "pw-for-tests-123"
SIZES = {375: 812, 1280: 900}
failures = []
pairs = {}  # (text colour, background) -> (ratio, needed, an example)


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        failures.append(what)


class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def task(poster, title, reward=300, days=3):
    b = Bounty(poster=poster, title=title, description="Twelve slides need cleaning up: spacing, fonts and a chart.",
               category="Design", reward=reward, deadline=timezone.now() + timedelta(days=days))
    b.save()
    return b


FOCUSABLE = """() => [...document.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, summary, [tabindex]')]
  .filter(e => e.tabIndex >= 0 && !e.disabled && !e.closest('[inert]') && e.checkVisibility({visibilityProperty: true}))"""
# What a focus style may change: the element itself or the two boxes around it (:focus-within).
LOOK = """e => [e, e.parentElement, e.parentElement && e.parentElement.parentElement].filter(Boolean).map(n => {
  const s = getComputedStyle(n);
  return [s.outlineStyle, s.outlineWidth, s.boxShadow, s.borderColor, s.backgroundColor, s.backgroundSize, s.color].join();
}).join('|')"""

CONTRAST = """() => {
  const rgb = c => (c.match(/[\\d.]+/g) || []).map(Number);
  const lum = ([r, g, b]) => [r, g, b].map(v => v / 255).map(v => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
    .reduce((a, v, i) => a + v * [.2126, .7152, .0722][i], 0);
  const hex = c => '#' + c.slice(0, 3).map(v => v.toString(16).padStart(2, '0')).join('').toUpperCase();
  const out = [];
  for (const el of document.querySelectorAll('body *')) {
    if (el.closest('svg, .sr, [inert], [aria-hidden=true], option')) continue;
    const text = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join(' ').trim();
    if (!/[\\p{L}\\p{N}]/u.test(text) || !el.getClientRects().length) continue;
    const style = getComputedStyle(el);
    if (style.visibility === 'hidden') continue;
    let bg = null;
    for (let n = el; n && !bg; n = n.parentElement) {
      const c = rgb(getComputedStyle(n).backgroundColor);
      if (c.length === 3 || (c.length === 4 && c[3] > .5)) bg = c;
    }
    bg = bg || [250, 250, 247];
    const fg = rgb(style.color), a = lum(fg), b = lum(bg);
    const large = parseFloat(style.fontSize) >= 24 || (parseFloat(style.fontSize) >= 18.66 && +style.fontWeight >= 700);
    out.push([hex(fg), hex(bg), (Math.max(a, b) + .05) / (Math.min(a, b) + .05), large ? 3 : 4.5, text.slice(0, 40)]);
  }
  return out;
}"""


def open_page(browser, base, path, width, cookie=None, **context_options):
    ctx = browser.new_context(viewport={"width": width, "height": SIZES.get(width, 812)}, **context_options)
    if cookie:
        ctx.add_cookies([cookie])
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + path, wait_until="networkidle")
    return ctx, page, errors


def load_checks(browser, base, screens):
    for name, path, cookie in screens:
        for width in SIZES:
            ctx, page, errors = open_page(browser, base, path, width, cookie)
            page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(800)
            check(not errors, f"{name} {width}px: no console errors {errors[:2]}")
            check(not page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth"),
                  f"{name} {width}px: no sideways scroll")
            for fg, bg, ratio, need, text in page.evaluate(CONTRAST):
                pairs.setdefault((fg, bg, need), (ratio, text, name))
            ctx.close()


def other_states(browser, base):
    """Colours the five pages may not be showing: every stamp and component, and a form error."""
    for name, path in (("styleguide", "/styleguide/"), ("login error", "/accounts/login/")):
        ctx, page, _ = open_page(browser, base, path, 375)
        if name == "login error":
            page.fill("#id_username_or_email", "nobody")
            page.fill("#id_password", "wrong-password")
            with page.expect_navigation():
                page.click("main button[type=submit]")
        for fg, bg, ratio, need, text in page.evaluate(CONTRAST):
            pairs.setdefault((fg, bg, need), (ratio, text, name))
        ctx.close()


def reduced_motion(browser, base, screens):
    count_ticks = """window.__ticks = 0; const real = window.setInterval;
      window.setInterval = (fn, ms, ...a) => real(() => { window.__ticks++; fn(...a); }, ms);"""
    for name, path, cookie in screens:
        for width in SIZES:
            ctx = browser.new_context(viewport={"width": width, "height": SIZES[width]}, reduced_motion="reduce")
            if cookie:
                ctx.add_cookies([cookie])
            ctx.add_init_script(count_ticks)
            page = ctx.new_page()
            page.goto(base + path, wait_until="networkidle")
            height = page.evaluate("() => document.body.scrollHeight")
            for y in range(0, height, SIZES[width]):  # bring every section into view
                page.evaluate(f"() => window.scrollTo(0, {y})")
                page.wait_for_timeout(150)
            page.wait_for_timeout(4000)
            ticks = page.evaluate("() => window.__ticks")
            moving = page.evaluate("() => document.getAnimations().filter(a => a.playState === 'running').length")
            check(ticks == 0 and moving == 0, f"{name} {width}px reduced motion: nothing autoplays ({ticks} ticks, {moving} animations)")
            ctx.close()


def links_without_js(browser, base, screens):
    for name, path, cookie in screens:
        for width in SIZES:
            ctx, page, _ = open_page(browser, base, path, width, cookie, java_script_enabled=False)
            check(page.locator("h1").first.is_visible() or name == "me", f"{name} {width}px no JS: the heading shows")
            hrefs = set(page.evaluate("() => [...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))"))
            bad = []
            for href in sorted(hrefs):
                if href.startswith("#"):
                    if len(href) > 1 and not page.locator(f"[id='{href[1:]}']").count():
                        bad.append(href)
                elif href.startswith(("/", "?")):
                    target = base + (href if href.startswith("/") else path.split("?")[0] + href)
                    status = ctx.request.get(target).status
                    if status >= 400:
                        bad.append(f"{href} {status}")
                elif not href.startswith(("mailto:", "http")):
                    bad.append(href)
            check(not bad, f"{name} {width}px no JS: all {len(hrefs)} links go somewhere {bad[:4]}")
            ctx.close()


def forms_without_js(browser, base, poster_cookie, claimant_cookie, poster, claimant):
    """Each action of the four screens, as a plain form with scripts off, checked in the database."""
    def visit(path, cookie, width=375):
        return open_page(browser, base, path, width, cookie, java_script_enabled=False)[:2]

    def submit(page, selector):
        with page.expect_navigation():
            page.click(selector)

    def confirm(page, label, yes):
        page.locator("details.confirm summary", has_text=label).first.click()
        submit(page, f"button:has-text('{yes}')")

    ctx, page = visit("/board/", claimant_cookie)
    page.fill("#search-input", "slides")
    with page.expect_navigation():
        page.press("#search-input", "Enter")
    check("q=slides" in page.url, "no JS: board search submits with Enter")
    ctx.close()
    ctx, page = visit("/board/", claimant_cookie, 1280)
    submit(page, "button[value=list]")
    check(page.locator(".bounty-list").count() == 1, "no JS: the grid/list switch works")
    ctx.close()

    ctx, page = visit("/bounties/new/", poster_cookie)
    page.fill("#id_title", "Posted with scripts off")
    page.fill("#id_description", "Plain form, plain POST, no JavaScript anywhere on this page.")
    page.fill("#id_reward", "250")
    page.fill("#id_deadline", "2099-01-01T10:00")
    submit(page, "[data-submit]")
    posted = Bounty.objects.filter(title="Posted with scripts off").first()
    check(posted is not None, "no JS: posting a task")
    ctx.close()

    ctx, page = visit(f"/bounties/{posted.pk}/edit/", poster_cookie)
    page.fill("#id_title", "Edited with scripts off")
    submit(page, "[data-submit]")
    posted.refresh_from_db()
    check(posted.title == "Edited with scripts off", "no JS: editing a task")
    ctx.close()

    def pitch():
        ctx, page = visit(posted.get_absolute_url(), claimant_cookie)
        page.fill("#id_message", "I can do this one this evening.")
        submit(page, "form[data-pitch-form] button[type=submit]")
        ctx.close()
        return posted.claims.filter(claimant=claimant).first()

    claim = pitch()
    check(claim is not None, "no JS: sending a pitch")
    ctx, page = visit(posted.get_absolute_url(), claimant_cookie)
    page.click("details.report-card summary")
    page.fill("#id_note", "Checking the report form.")
    submit(page, "button:has-text('Report to moderators')")
    check(posted.reports.count() == 1, "no JS: reporting a task")
    ctx.close()
    ctx, page = visit(posted.get_absolute_url(), claimant_cookie)
    confirm(page, "Withdraw my pitch", "Yes, withdraw")
    claim.refresh_from_db()
    check(claim.status == ClaimStatus.WITHDRAWN, "no JS: withdrawing a pitch")
    ctx.close()

    other = task(poster, "One to reject and one to finish")
    for message, yes, wanted in (("Reject", "Yes, reject", ClaimStatus.REJECTED), ("Accept this pitch", "Yes, accept", ClaimStatus.ACCEPTED)):
        if message == "Accept this pitch":
            other = task(poster, "One to accept and finish")
        c = services.create_claim(other.pk, claimant, "I can do this one this week.")
        ctx, page = visit(other.get_absolute_url(), poster_cookie)
        confirm(page, message, yes)
        c.refresh_from_db()
        check(c.status == wanted, f"no JS: {message.lower().split()[0]}ing a pitch")
        ctx.close()
    ctx, page = visit(other.get_absolute_url(), poster_cookie)
    confirm(page, "Mark as done", "Yes, it is done")
    other.refresh_from_db()
    check(other.status == BountyStatus.DONE, "no JS: marking a task done")
    ctx.close()
    cancel = task(poster, "One to cancel")
    ctx, page = visit(cancel.get_absolute_url(), poster_cookie)
    confirm(page, "Cancel task", "Yes, cancel it")
    cancel.refresh_from_db()
    check(cancel.status == BountyStatus.CANCELLED, "no JS: cancelling a task")
    ctx.close()

    ctx, page = visit("/me/", poster_cookie)
    submit(page, "button:has-text('Mark all as read')")
    check(not poster.notifications.filter(read_at__isnull=True).exists(), "no JS: marking the inbox read")
    submit(page, "button:has-text('Log out')")
    check("/me/" not in page.url, "no JS: logging out from Me")
    ctx.close()


def keyboard(browser, base, screens):
    for name, path, cookie in screens:
        for width in SIZES:
            ctx, page, _ = open_page(browser, base, path, width, cookie)
            page.wait_for_timeout(500)
            total = page.evaluate(f"""() => {{ const look = {LOOK}; const els = ({FOCUSABLE})();
                els.forEach((e, i) => {{ e.dataset.kb = i; e.dataset.rest = look(e); }}); return els.length; }}""")
            reached, unseen = set(), []
            for _ in range(total * 2 + 10):
                page.keyboard.press("Tab")
                page.wait_for_timeout(20)
                state = page.evaluate(f"""() => {{ const e = document.activeElement, look = {LOOK};
                    if (!e || e.dataset.kb === undefined) return null;
                    const s = getComputedStyle(e), ring = s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0;
                    return [e.dataset.kb, ring || look(e) !== e.dataset.rest, e.outerHTML.slice(0, 80)]; }}""")
                if state:
                    if state[0] not in reached and not state[1]:
                        unseen.append(state[2])
                    reached.add(state[0])
            missed = page.evaluate("""reached => [...document.querySelectorAll('[data-kb]')].filter(e => !reached.includes(e.dataset.kb)
                && e.checkVisibility({visibilityProperty: true}) && !e.closest('[inert]') && e.tabIndex >= 0).map(e => e.outerHTML.slice(0, 80))""", sorted(reached))
            check(not missed, f"{name} {width}px keyboard: reaches all {total} controls {missed[:3]}")
            check(not unseen, f"{name} {width}px keyboard: every control shows focus {unseen[:3]}")
            ctx.close()


def faq_keys(browser, base):
    for js in (True, False):
        ctx, page, _ = open_page(browser, base, "/", 1280, java_script_enabled=js)
        summary = page.locator("details summary").first
        summary.focus()
        is_open = "() => document.querySelector('details summary').getAttribute('aria-expanded') === 'true' || document.querySelector('details').classList.contains('on')" \
            if js else "() => document.querySelector('details').open"
        mode = "JS" if js else "no JS"
        for key in ("Enter", "Space"):
            before = page.evaluate(is_open)
            page.keyboard.press(key)
            page.wait_for_timeout(600)
            check(page.evaluate(is_open) != before, f"FAQ ({mode}): {key} toggles it")
        ctx.close()


def main():
    if connection.vendor != "postgresql":
        sys.exit("DATABASE_URL must point at PostgreSQL.")
    connection.settings_dict["CONN_MAX_AGE"] = 0  # or server threads keep the database from being dropped
    setup_test_environment(debug=True)
    databases = setup_databases(verbosity=0, interactive=False)
    try:
        poster = create_verified_user("ui_poster", "ui.poster@example.org", PW, campus=True)
        claimant = create_verified_user("ui_claimant", "ui.claimant@example.org", PW, campus=True)
        theirs = task(poster, "Clean up 12 slides for Friday", 400, 1)
        for i in range(3):  # four open in all, so the cap of five leaves room for the post check
            task(poster, f"Another open task number {i}", 150 + i * 50, 4 + i)
        mine = task(claimant, "A task of my own")
        services.create_claim(mine.pk, poster, "I pass the print shop at five.")

        def cookie_for(user, base):
            c = Client()
            c.force_login(user)
            return {"name": settings.SESSION_COOKIE_NAME, "value": c.cookies[settings.SESSION_COOKIE_NAME].value, "url": base}

        server = make_server("127.0.0.1", 0, get_wsgi_application(), server_class=Server, handler_class=Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        as_claimant, as_poster = cookie_for(claimant, base), cookie_for(poster, base)
        screens = [
            ("landing", "/", None),
            ("board", "/board/", as_claimant),
            ("task", theirs.get_absolute_url(), as_claimant),
            ("post", "/bounties/new/", as_claimant),
            ("me", "/me/", as_claimant),
        ]
        from playwright.sync_api import sync_playwright

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                load_checks(browser, base, screens)
                other_states(browser, base)
                reduced_motion(browser, base, screens)
                links_without_js(browser, base, screens)
                keyboard(browser, base, screens)
                faq_keys(browser, base)
                forms_without_js(browser, base, as_poster, as_claimant, poster, claimant)  # last: it logs out
                browser.close()
                # ORM reads made inside Playwright's event loop have their own connection; close it
                # here, or the throwaway database cannot be dropped.
                connections.close_all()
        finally:
            server.shutdown()
            server.server_close()
    finally:
        teardown_databases(databases, verbosity=0)
        teardown_test_environment()

    print("\nText colour pairs (ratio, minimum, example):")
    for (fg, bg, need), (ratio, text, name) in sorted(pairs.items(), key=lambda kv: kv[1][0]):
        print(f"  {fg} on {bg}  {ratio:5.2f}  {need}  {name}: {text}")
    low = [f"{fg} on {bg} ({ratio:.2f})" for (fg, bg, need), (ratio, _, _) in pairs.items() if ratio < need]
    check(not low, f"every text colour pair meets WCAG AA {low}")
    if failures:
        sys.exit(f"{len(failures)} check(s) failed")
    print("ui verified")


if __name__ == "__main__":
    main()
