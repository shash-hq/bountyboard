"""Browser checks for the app screens: the post form's steps, tabs on Me, confirmations, no JavaScript.

    DATABASE_URL=postgres://localhost/bountyboard python scripts/verify_app.py

Starts the app against a throwaway database. Needs the Playwright browser once:
`python -m playwright install chromium`. Exits non-zero if any check fails.
"""
import os
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.dev"
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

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

failures = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        failures.append(what)


def visible_steps(page):
    return page.evaluate("() => [...document.querySelectorAll('.step')].filter(s => getComputedStyle(s).display !== 'none').map(s => s.dataset.step)")


def post_form_with_js(browser, base, cookie):
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    ctx.add_cookies([cookie])
    page = ctx.new_page()
    page.goto(base + "/bounties/new/", wait_until="networkidle")
    check(visible_steps(page) == ["1"], "post form (JS): only step 1 shows at first")
    check(page.inner_text("[data-step-count]").strip() == "1 of 3", "post form (JS): the counter reads 1 of 3")
    check(page.evaluate("() => document.querySelectorAll('.step-bars i.on').length") == 1, "post form (JS): the progress bar fills one segment")
    check(page.is_hidden("[data-back]") and page.is_hidden("[data-submit]") and page.is_visible("[data-next]"), "post form (JS): step 1 has Next only")
    page.click("[data-next]")
    check(visible_steps(page) == ["1"] and page.is_visible(".step[data-step='1'] .field-error"), "post form (JS): Next with an empty title stays and shows the error inline")
    check(page.evaluate("() => document.querySelector('.field-error [class=sr], .field-error .sr') !== null"), "post form (JS): the error has the hidden 'Error:' prefix")
    page.fill("#id_title", "Clean up 12 slides for Friday")
    page.select_option("#id_category", "Design")
    page.click("[data-next]")
    check(visible_steps(page) == ["2"] and page.inner_text("[data-step-count]").strip() == "2 of 3", "post form (JS): a valid step 1 moves to step 2 of 3")
    page.fill("#id_description", "too short")
    page.click("[data-next]")
    check(visible_steps(page) == ["2"], "post form (JS): step 2 validates the description length")
    page.click("[data-back]")
    check(visible_steps(page) == ["1"] and page.input_value("#id_title") == "Clean up 12 slides for Friday", "post form (JS): Back keeps what was typed")
    page.click("[data-next]")
    page.fill("#id_description", "Twelve slides for my viva need cleaning up: spacing, fonts and one chart.")
    page.click("[data-next]")
    check(visible_steps(page) == ["3"] and page.is_visible("[data-submit]") and page.is_hidden("[data-next]"), "post form (JS): step 3 has the submit button and no Next")
    page.click('[data-amount="400"]')
    check(page.input_value("#id_reward") == "400" and "Post for" in page.inner_text("[data-submit]") and "400" in page.inner_text("[data-submit]"), "post form (JS): a quick amount fills the reward and the button")
    check(page.get_attribute('[data-amount="400"]', "aria-pressed") == "true", "post form (JS): the chosen amount is pressed")
    check(page.input_value("#id_deadline") != "" and page.get_attribute('[data-due="tomorrow"]', "aria-pressed") == "true", "post form (JS): Tomorrow is preselected and fills the deadline")
    check("Design" in page.inner_text("[data-preview-cat]") and "400" in page.inner_text("[data-preview-price]"), "post form (JS): the preview card follows the form")
    page.fill("#id_reward", "5")
    page.click("[data-submit]")
    check(visible_steps(page) == ["3"] and page.is_visible(".step[data-step='3'] .field-error"), "post form (JS): an out-of-range reward is caught on step 3")
    page.fill("#id_reward", "400")
    with page.expect_navigation():
        page.click("[data-submit]")
    check("/bounties/" in page.url and "/new/" not in page.url, "post form (JS): a valid form posts once and lands on the new task")
    ctx.close()


def server_errors_open_their_step(browser, base, cookie):
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    ctx.add_cookies([cookie])
    page = ctx.new_page()
    page.goto(base + "/bounties/new/", wait_until="networkidle")
    page.evaluate("() => { const f = document.querySelector('[data-form]'); f.replaceWith(f.cloneNode(true)); }")  # drop the client checks
    with page.expect_navigation():
        page.evaluate("() => { document.querySelector('#id_title').value = 'A fine title for a task'; document.querySelector('#id_description').value = 'x'.repeat(19); document.querySelector('#id_reward').value = '300'; document.querySelector('#id_deadline').value = '2099-01-01T10:00'; document.querySelector('[data-submit]').hidden = false; document.querySelector('[data-submit]').click(); }")
    page.wait_for_load_state("networkidle")
    check(visible_steps(page) == ["2"], f"post form (JS): a server error opens the step that holds it (step {visible_steps(page)})")
    check(page.is_visible(".step[data-step='2'] .field-error"), "post form (JS): and shows the server's message there")
    ctx.close()


def post_form_without_js(browser, base, cookie):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, java_script_enabled=False)
    ctx.add_cookies([cookie])
    page = ctx.new_page()
    page.goto(base + "/bounties/new/", wait_until="networkidle")
    check(visible_steps(page) == ["1", "2", "3"], "post form (no JS): all three steps show on one page")
    check(page.is_hidden("[data-next]") and page.is_hidden("[data-back]") and page.is_visible("[data-submit]"), "post form (no JS): no Next or Back, one submit button")
    check(page.is_hidden(".step-bars") and page.is_hidden("[data-amount]") and page.is_hidden("[data-due]") and page.is_hidden(".preview"),
          "post form (no JS): the progress bar, quick chips and preview (JavaScript-only) are hidden")
    page.fill("#id_title", "A task posted without scripts")
    page.fill("#id_description", "Plain form, plain POST, no JavaScript anywhere on this page.")
    page.fill("#id_reward", "250")
    page.fill("#id_deadline", "2099-01-01T10:00")
    with page.expect_navigation():
        page.click("[data-submit]")
    check("/new/" not in page.url, "post form (no JS): it submits and lands on the task")
    ctx.close()


def me_tabs_and_confirm(browser, base, cookie):
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    ctx.add_cookies([cookie])
    page = ctx.new_page()
    page.goto(base + "/me/", wait_until="networkidle")
    check(page.get_attribute("#tab-work", "aria-selected") == "true", "me (JS): Work done is the first tab")
    page.goto(base + "/me/#tasks", wait_until="networkidle")
    check(page.get_attribute("#tab-posted", "aria-selected") == "true", "me (JS): the My tasks link opens the Posted tab")
    page.focus("#tab-posted")
    page.keyboard.press("ArrowRight")
    check(page.get_attribute("#tab-pitches", "aria-selected") == "true", "me (JS): arrow keys move between tabs")
    page.click("#tab-posted")
    summary = page.locator("details.confirm summary").first
    summary.click()
    check(page.locator("details.confirm[open] button[type=submit]").first.is_visible(), "confirm (JS): the summary reveals the real button")
    ctx.close()
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, java_script_enabled=False)
    ctx.add_cookies([cookie])
    page = ctx.new_page()
    page.goto(base + "/me/", wait_until="networkidle")
    check(page.locator(".tabpanel").evaluate_all("els => els.every(e => getComputedStyle(e).display !== 'none')"), "me (no JS): all three sections show stacked")
    page.locator("details.confirm summary").first.click()
    check(page.locator("details.confirm[open] button[type=submit]").first.is_visible(), "confirm (no JS): the details element reveals the real button")
    ctx.close()


def sticky_pitch_bar(browser, base, cookie, path):
    for js in (True, False):
        ctx = browser.new_context(viewport={"width": 390, "height": 440}, java_script_enabled=js)
        ctx.add_cookies([cookie])
        page = ctx.new_page()
        page.goto(base + path, wait_until="networkidle")
        mode = "JS" if js else "no JS"
        check(page.is_visible("[data-pitch-bar]"), f"pitch bar ({mode}): shows while the form is off screen")
        page.click("[data-focus-pitch]")
        page.wait_for_timeout(400)
        if js:
            check(page.evaluate("() => document.activeElement.id") == "id_message", "pitch bar (JS): a tap focuses the pitch box")
            check(page.is_hidden("[data-pitch-bar]"), "pitch bar (JS): hidden while the pitch form is in view")
            page.evaluate("() => window.scrollTo(0, 0)")
            page.wait_for_timeout(400)
            check(page.is_visible("[data-pitch-bar]"), "pitch bar (JS): back once the form leaves the screen")
        else:
            check(page.url.endswith("#pitch"), "pitch bar (no JS): it is a plain anchor to the form")
        ctx.close()


def tab_bar_covers_nothing(browser, base, cookie, paths):
    """Scrolled to the end, the last thing on the page sits above the tab bar, with and without an inset."""
    for inset in (0, 34):
        ctx = browser.new_context(viewport={"width": 390, "height": 664})
        ctx.add_cookies([cookie])
        page = ctx.new_page()
        ctx.new_cdp_session(page).send("Emulation.setSafeAreaInsetsOverride", {"insets": {"bottom": inset}})
        for path in paths:
            page.goto(base + path, wait_until="networkidle")
            page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
            bar_top, bar_height, end = page.evaluate("""() => {
                const bar = document.querySelector('.tabbar').getBoundingClientRect();
                const kids = [...document.querySelectorAll('.app-wrap *')].filter(e => e.getClientRects().length);
                return [bar.top, bar.height, Math.max(...kids.map(e => e.getBoundingClientRect().bottom))];
            }""")
            check(bar_height == 84 + inset and end <= bar_top,
                  f"tab bar (inset {inset}px) on {path}: height {bar_height}, content ends {end:.0f}, bar starts {bar_top:.0f}")
        ctx.close()


def login_pending(browser, base):
    """A slow login says so and posts once; with scripts off it is a plain form."""
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    posts = []

    def swallow(route):
        if route.request.method == "POST":
            posts.append(route)
            route.fulfill(status=204)  # no new page, so the one that sent it can be looked at
        else:
            route.continue_()

    def fill():
        page.goto(base + "/accounts/login/", wait_until="networkidle")
        page.fill("#id_username_or_email", "verify_user")
        page.fill("#id_password", "pw-for-tests-123")

    page.route("**/accounts/login/**", swallow)
    fill()
    page.click("main button[type=submit]", no_wait_after=True)
    page.wait_for_timeout(300)
    button = page.locator("main form[data-pending] button[type=submit]")
    check(button.is_disabled() and button.inner_text().strip() == "Logging in…", "login (JS): the button says it is working and is disabled")
    page.press("#id_password", "Enter", no_wait_after=True)
    page.wait_for_timeout(300)
    check(len(posts) == 1, f"login (JS): a second press sends nothing ({len(posts)} posts)")
    page.unroute("**/accounts/login/**")
    fill()
    page.click("main button[type=submit]")
    page.wait_for_url("**/board/**")
    check("/board/" in page.url, "login (JS): a real submit logs in")
    ctx.close()
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, java_script_enabled=False)
    page = ctx.new_page()
    page.goto(base + "/accounts/login/", wait_until="networkidle")
    page.fill("#id_username_or_email", "verify.user@example.org")
    page.fill("#id_password", "pw-for-tests-123")
    with page.expect_navigation():
        page.click("main button[type=submit]")
    check("/board/" in page.url, "login (no JS): the plain form logs in")
    ctx.close()


def reports_without_js(browser, base, claimant_cookie, poster_cookie, claim):
    """Both people file a report and a moderator decides one, as plain forms with scripts off."""
    def visit(cookie, path):
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, java_script_enabled=False)
        ctx.add_cookies([cookie])
        page = ctx.new_page()
        page.goto(base + path, wait_until="networkidle")
        return ctx, page

    for who, cookie in (("pitcher", claimant_cookie), ("poster", poster_cookie)):
        ctx, page = visit(cookie, claim.bounty.get_absolute_url())
        page.click("#report-person summary")
        page.select_option("#id_reason", "NO_SHOW")
        page.fill("#id_note", "Nobody came to the library at the agreed time.")
        with page.expect_navigation():
            page.click("#report-person button[type=submit]")
        check("A moderator will review it." in page.inner_text("#report-person"), f"report (no JS): the {who} sends one from the task page")
        ctx.close()
    check(claim.party_reports.count() == 2, "report (no JS): both are stored")


def moderate_without_js(browser, base, cookie, claim):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, java_script_enabled=False)
    ctx.add_cookies([cookie])
    page = ctx.new_page()
    page.goto(base + "/bounties/mod/", wait_until="networkidle")
    page.locator("section[aria-labelledby=people-h] details.confirm summary").first.click()
    with page.expect_navigation():
        page.locator("section[aria-labelledby=people-h] details[open] button[value=DISMISSED]").click()
    check(claim.party_reports.filter(outcome="DISMISSED").count() == 1, "report (no JS): a moderator dismisses one from the queue")
    ctx.close()


def no_sideways_scroll(browser, base, cookie, paths):
    bad = []
    for w in (360, 390, 768, 900, 1280):
        ctx = browser.new_context(viewport={"width": w, "height": 844})
        ctx.add_cookies([cookie])
        page = ctx.new_page()
        for path in paths:
            page.goto(base + path, wait_until="networkidle")
            if page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                bad.append((w, path))
        ctx.close()
    check(not bad, f"no sideways scroll on the four screens from 360 to 1280px {bad[:3]}")


def main():
    if connection.vendor != "postgresql":
        sys.exit("DATABASE_URL must point at PostgreSQL.")
    connection.settings_dict["CONN_MAX_AGE"] = 0
    setup_test_environment(debug=True)
    databases = setup_databases(verbosity=0, interactive=False)
    try:
        user = create_verified_user("verify_user", "verify.user@example.org", "pw-for-tests-123", campus=True)
        other = create_verified_user("verify_other", "verify.other@example.org", "pw-for-tests-123", campus=True)
        t = Bounty(poster=other, title="A task to look at", description="Twenty characters of text here.", category="Tech", reward=300,
                   deadline=timezone.now() + timedelta(days=2))
        t.save()
        mine = Bounty(poster=user, title="One of my own tasks", description="Twenty characters of text here.", category="Design", reward=200,
                      deadline=timezone.now() + timedelta(days=3))
        mine.save()
        c = Client()
        c.force_login(user)
        cookie = {"name": settings.SESSION_COOKIE_NAME, "value": c.cookies[settings.SESSION_COOKIE_NAME].value, "url": "http://127.0.0.1"}
        from apps.bounties import services

        held = Bounty(poster=user, title="A task with a picked pitch", description="Twenty characters of text here.",
                      category="Errands", reward=150, deadline=timezone.now() + timedelta(days=2))
        held.save()
        claim = services.create_claim(held.pk, other, "I can do this one this week.")
        services.accept_claim(claim.pk, user)
        claim.refresh_from_db()
        boss = create_verified_user("verify_mod", "verify.mod@example.org", "pw-for-tests-123", campus=True)
        boss.is_superuser = True
        boss.save()

        def cookie_of(who):
            client = Client()
            client.force_login(who)
            return {"name": settings.SESSION_COOKIE_NAME, "value": client.cookies[settings.SESSION_COOKIE_NAME].value}

        server = make_server("127.0.0.1", 0, get_wsgi_application())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        cookie["url"] = base
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            post_form_with_js(browser, base, cookie)
            server_errors_open_their_step(browser, base, cookie)
            post_form_without_js(browser, base, cookie)
            me_tabs_and_confirm(browser, base, cookie)
            sticky_pitch_bar(browser, base, cookie, t.get_absolute_url())
            tab_bar_covers_nothing(browser, base, cookie, ["/board/", "/me/"])
            login_pending(browser, base)
            reports_without_js(browser, base, {**cookie_of(other), "url": base}, cookie, claim)
            moderate_without_js(browser, base, {**cookie_of(boss), "url": base}, claim)
            no_sideways_scroll(browser, base, cookie, ["/board/", t.get_absolute_url(), "/bounties/new/", "/me/", held.get_absolute_url(), f"/claims/{claim.pk}/report/"])
            # ORM reads made inside Playwright's event loop have their own connection; close it here,
            # or the throwaway database cannot be dropped.
            connections.close_all()
            browser.close()
        server.shutdown()
    finally:
        teardown_databases(databases, verbosity=0)
        teardown_test_environment()
    if failures:
        sys.exit(f"{len(failures)} check(s) failed")
    print("app screens verified")


if __name__ == "__main__":
    main()
