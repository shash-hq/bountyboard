"""No third-party fonts or stylesheets: assets are self-hosted and the production build resolves them."""
import re
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

ROOT = Path(__file__).resolve().parent.parent
FOREIGN = re.compile(r"googleapis\.com|gstatic\.com|@import\s+url\(\s*['\"]?https?:", re.I)


class SelfHostedAssetsTests(SimpleTestCase):
    def test_no_css_or_template_references_a_third_party_font_host(self):
        offenders = []
        for pattern in ("static/css/*.css", "templates/**/*.html"):
            for path in ROOT.glob(pattern):
                if FOREIGN.search(path.read_text(encoding="utf-8", errors="ignore")):
                    offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_every_font_face_url_points_at_a_file_that_exists(self):
        css_path = ROOT / "static/css/tokens.css"
        urls = re.findall(r"url\(['\"]?([^)'\"]+)['\"]?\)", css_path.read_text())
        font_urls = [u for u in urls if u.endswith(".woff2")]
        self.assertGreaterEqual(len(font_urls), 10)  # Eczar 2 weights, Anek Latin 3, each latin + latin-ext
        for u in font_urls:
            with self.subTest(url=u):
                self.assertTrue((css_path.parent / u).resolve().is_file())

    def test_production_static_build_resolves_the_fonts(self):
        """collectstatic with the production manifest storage fails if a url() in the CSS is missing."""
        with tempfile.TemporaryDirectory() as out:
            storages = {
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
            }
            with override_settings(STATIC_ROOT=out, STORAGES=storages):
                call_command("collectstatic", interactive=False, verbosity=0)
            built = "".join(p.read_text() for p in Path(out, "css").glob("tokens.*.css"))
            self.assertRegex(built, r"eczar-latin-800\.[0-9a-f]{12}\.woff2")  # hashed, i.e. resolved


class DesignSystemAssetTests(SimpleTestCase):
    """The old look is gone: its fonts are deleted and nothing references them or the ticker."""

    def test_old_fonts_are_gone_and_unreferenced(self):
        self.assertFalse(list((ROOT / "static/fonts").glob("archivo*")))
        self.assertFalse(list((ROOT / "static/fonts").glob("bricolage*")))
        for pattern in ("static/css/*.css", "templates/**/*.html"):
            for path in ROOT.glob(pattern):
                text = path.read_text(encoding="utf-8", errors="ignore").lower()
                self.assertNotIn("bricolage", text, path)
                self.assertNotIn("archivo", text, path)
                self.assertIsNone(re.search(r"(?<![a-z])ticker-", text), path)  # not "sticker-reward"

    def test_every_weight_has_a_latin_ext_file_so_the_rupee_sign_renders(self):
        css = (ROOT / "static/css/tokens.css").read_text()
        for family, weight in [("Eczar", 700), ("Eczar", 800), ("Anek Latin", 400), ("Anek Latin", 500), ("Anek Latin", 600)]:
            faces = re.findall(r"@font-face \{[^}]*\}", css)
            mine = [f for f in faces if f"font-family: '{family}'" in f and f"font-weight: {weight};" in f]
            self.assertEqual(len(mine), 2, (family, weight))
            self.assertTrue(any("U+20B9" in f or "U+20AD-20C0" in f for f in mine), (family, weight))
            self.assertTrue(all("font-display: swap" in f for f in mine))

    def test_base_template_preloads_the_two_critical_fonts(self):
        base = (ROOT / "templates/base.html").read_text()
        self.assertIn("eczar-latin-800.woff2", base)
        self.assertIn("anek-latin-latin-400.woff2", base)



class NoTemporaryAliasesTests(SimpleTestCase):
    """The old token names were temporary aliases while the pages were restyled. They are gone; so are the
    neo-brutalist class and the inline confirm dialogs."""

    OLD_TOKENS = re.compile(r"--(?:cream|bg-cream|white|yellow|mint|pink|muted-ink|border-thick|shadow-hard|shadow-subtle|shadow-hover)(?![\w-])")

    def files(self, *patterns):
        for pattern in patterns:
            yield from ROOT.glob(pattern)

    def test_no_old_token_name_appears_in_static_or_templates(self):
        offenders = []
        for path in self.files("static/**/*.css", "static/**/*.js", "templates/**/*.html"):
            for match in self.OLD_TOKENS.finditer(path.read_text(encoding="utf-8", errors="ignore")):
                offenders.append(f"{path.relative_to(ROOT)}: {match.group(0)}")
        self.assertEqual(offenders, [])

    def test_the_neo_brutalist_card_class_is_gone(self):
        offenders = [str(p.relative_to(ROOT)) for p in self.files("static/**/*.css", "templates/**/*.html")
                     if "brutal" in p.read_text(encoding="utf-8", errors="ignore")]
        self.assertEqual(offenders, [])

    def test_confirmations_are_not_native_dialogs(self):
        offenders = [str(p.relative_to(ROOT)) for p in self.files("templates/**/*.html")
                     if re.search(r"\bon(?:click|submit)\s*=", p.read_text(encoding="utf-8", errors="ignore"))]
        self.assertEqual(offenders, [])
