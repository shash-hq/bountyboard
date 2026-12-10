"""Take the screenshots in docs/screenshots/ and docs/screenshots/demo/: seeded demo data, no debug toolbar.

    DATABASE_URL=postgres://localhost/bountyboard python scripts/capture_screenshots.py

Creates a throwaway database (never touches the one DATABASE_URL names) and drops it afterwards.
Needs the Playwright browser once: `python -m playwright install chromium`.
"""
import os
import sys
import threading
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.dev"
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")  # a pitch is accepted while a browser runs

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

# The toolbar covers the page on a narrow screen, and no visitor of a deployment sees it.
settings.MIDDLEWARE = [m for m in settings.MIDDLEWARE if not m.startswith("debug_toolbar")]
settings.INSTALLED_APPS = [a for a in settings.INSTALLED_APPS if a != "debug_toolbar"]

from django.contrib.auth import get_user_model  # noqa: E402
from django.contrib.auth.models import Group  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.core.wsgi import get_wsgi_application  # noqa: E402
from django.db import connection, connections  # noqa: E402
from django.test import Client  # noqa: E402
from django.test.utils import (  # noqa: E402
    setup_databases,
    setup_test_environment,
    teardown_databases,
    teardown_test_environment,
)
from django.urls import reverse  # noqa: E402

from apps.bounties import services  # noqa: E402
from apps.bounties.models import Bounty, ClaimStatus  # noqa: E402

VIEWER = "meera_biotech"
DETAIL_TITLE = "Debug ESP32 Bluetooth communication failure"  # another user's, so the pitch form shows
DESKTOP = {"width": 1280, "height": 900}
MOBILE = {"width": 375, "height": 812}


class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def shoot(base, session, detail_path, directory):
    from playwright.sync_api import sync_playwright

    board = reverse("board") + "?status=OPEN"  # newest first would lead with the closed demo bounties
    shots = (
        ("board-desktop.png", DESKTOP, board),
        ("mobile-board.png", MOBILE, board),
        ("bounty-detail.png", DESKTOP, detail_path),
        ("styleguide.png", DESKTOP, "/styleguide/"),
        ("landing-desktop.png", DESKTOP, "/"),
        ("landing-mobile.png", MOBILE, "/"),
        ("mobile-task.png", MOBILE, detail_path),
        ("mobile-post.png", MOBILE, reverse("bounties:create")),
        ("mobile-me.png", MOBILE, reverse("me")),
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for name, viewport, path in shots:
            context = browser.new_context(viewport=viewport)
            if path != "/":  # the landing page is what a visitor without a session sees
                context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": session, "url": base}])
            page = context.new_page()
            response = page.goto(base + path, wait_until="networkidle")
            # A redirect to the login page would otherwise be saved as the screenshot.
            if response.status != 200 or page.url != base + path:
                sys.exit(f"{path}: got {response.status} at {page.url}")
            page.wait_for_timeout(4500)  # the landing hero plays once on load; wait until it rests
            page.screenshot(path=str(directory / name))
            print(f"captured {name}")
            context.close()
        browser.close()


def demo(base, directory, detail):
    """The walkthrough in docs/screenshots/demo/: one page per step, full height at 1280px.

    Runs after the README shots because it accepts a pitch and files a report.
    """
    from playwright.sync_api import sync_playwright

    settings.DEBUG = False  # as a visitor sees it: no Styleguide link (static files are already set up)
    User = get_user_model()
    users = {u.username: u for u in User.objects.all()}
    moderator, poster = users["campus_mod"], detail.poster
    moderator.groups.add(Group.objects.get(name="Verifiers"))
    pitch = detail.claims.filter(status=ClaimStatus.PENDING).first()
    reported = Bounty.objects.exclude(pk=detail.pk).filter(status="OPEN").first()
    reported.reports.create(reporter=users[VIEWER], reason="COMMERCIAL_SPAM", note="This reads like an advert, not a task.")

    def cookie(user):
        client = Client()
        client.force_login(user)
        return {"name": settings.SESSION_COOKIE_NAME, "value": client.cookies[settings.SESSION_COOKIE_NAME].value, "url": base}

    cookies = {None: None, "viewer": cookie(users[VIEWER]), "poster": cookie(poster), "moderator": cookie(moderator)}
    path = detail.get_absolute_url()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        def shot(name, who, url, viewport=DESKTOP):
            context = browser.new_context(viewport=viewport)
            if who:
                context.add_cookies([cookies[who]])
            page = context.new_page()
            response = page.goto(base + url, wait_until="networkidle")
            if response.status != 200 or page.url != base + url:
                sys.exit(f"{url}: got {response.status} at {page.url}")
            page.wait_for_timeout(4500 if url == "/" else 500)
            page.screenshot(path=str(directory / name), full_page=url != "/" and viewport == DESKTOP)
            print(f"captured demo/{name}")
            context.close()

        shot("01-landing.png", None, "/")
        shot("02-signup.png", None, reverse("accounts:signup"))
        shot("03-board.png", "viewer", reverse("board"))
        shot("04-post-a-bounty.png", "viewer", reverse("bounties:create"))
        shot("05-poster-sees-pitches.png", "poster", path)
        services.accept_claim(pitch.pk, poster)
        shot("06-contact-after-acceptance.png", "poster", path)
        shot("07-my-dashboard.png", "poster", reverse("me"))
        shot("08-verification-desk.png", "moderator", reverse("accounts:desk"))
        shot("09-moderator-tools.png", "moderator", reverse("accounts:mod_index"))
        shot("10-report-queue.png", "moderator", reverse("bounties:mod_queue"))
        shot("11-board-mobile.png", "viewer", reverse("board"), MOBILE)
        # ORM calls made inside Playwright's event loop have their own connection; close it here,
        # or the throwaway database cannot be dropped.
        connections.close_all()
        browser.close()


def main():
    if connection.vendor != "postgresql":
        sys.exit("DATABASE_URL must point at PostgreSQL.")
    connection.settings_dict["CONN_MAX_AGE"] = 0  # or server threads keep the database from being dropped
    setup_test_environment(debug=True)  # seed_demo refuses to run with DEBUG off
    databases = setup_databases(verbosity=0, interactive=False)
    try:
        call_command("seed_demo", stdout=open(os.devnull, "w"))
        client = Client()
        client.force_login(get_user_model().objects.get(username=VIEWER))
        session = client.cookies[settings.SESSION_COOKIE_NAME].value
        detail = Bounty.objects.select_related("poster").get(title=DETAIL_TITLE)
        detail_path = detail.get_absolute_url()

        server = make_server("127.0.0.1", 0, get_wsgi_application(), server_class=Server, handler_class=QuietHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        directory = ROOT / "docs" / "screenshots"
        directory.mkdir(parents=True, exist_ok=True)
        try:
            shoot(f"http://127.0.0.1:{server.server_port}", session, detail_path, directory)
            (directory / "demo").mkdir(exist_ok=True)
            demo(f"http://127.0.0.1:{server.server_port}", directory / "demo", detail)
        finally:
            server.shutdown()
            server.server_close()
    finally:
        teardown_databases(databases, verbosity=0)
        teardown_test_environment()


if __name__ == "__main__":
    main()
