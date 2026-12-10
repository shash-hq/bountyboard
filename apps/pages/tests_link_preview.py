"""Link previews (WhatsApp, X) need absolute URLs, built from SITE_URL."""
import re
import struct

from django.conf import settings
from django.test import TestCase, override_settings


def tags(html):
    return dict(re.findall(r'<meta (?:property|name)="((?:og|twitter):[^"]+)" content="([^"]*)">', html))


@override_settings(SITE_URL="https://bountys.example/")
class LinkPreviewTests(TestCase):
    def test_images_and_page_url_are_absolute_https(self):
        for path in ("/", "/about/", "/accounts/login/"):
            meta = tags(self.client.get(path).content.decode())
            self.assertEqual(meta["og:url"], "https://bountys.example" + path)
            for key in ("og:image", "twitter:image"):
                self.assertRegex(meta[key], r"^https://bountys\.example/static/img/og-card[\w.]*\.png$", key)
            self.assertEqual(meta["og:site_name"], "Bounty Board")

    def test_the_stated_size_is_the_files_size(self):
        meta = tags(self.client.get("/").content.decode())
        header = (settings.BASE_DIR / "static/img/og-card.png").read_bytes()[:24]
        self.assertEqual((int(meta["og:image:width"]), int(meta["og:image:height"])), struct.unpack(">II", header[16:24]))

    def test_the_host_header_does_not_choose_the_address(self):
        meta = tags(self.client.get("/about/", HTTP_HOST="testserver").content.decode())
        self.assertNotIn("testserver", meta["og:url"] + meta["og:image"])
