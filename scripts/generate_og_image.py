"""Draw static/img/og-card.png, the 1200x630 link preview, in the site's own tokens and fonts.

    python scripts/generate_og_image.py

Needs the Playwright browser once: `python -m playwright install chromium`. The fonts are the
self-hosted files, embedded as data URIs, so no request leaves the machine.
"""
import base64
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "static" / "fonts"
OUTPUT = ROOT / "static" / "img" / "og-card.png"


def face(family, weight, name):
    data = base64.b64encode((FONTS / name).read_bytes()).decode()
    return f"@font-face{{font-family:'{family}';font-weight:{weight};src:url(data:font/woff2;base64,{data}) format('woff2')}}"


def html():
    faces = "".join(
        face(family, weight, f"{stem}-{subset}-{weight}.woff2")
        for family, stem, weight in (("Eczar", "eczar", 800), ("Anek", "anek-latin", 500))
        for subset in ("latin", "latin-ext")  # the rupee sign is in latin-ext
    )
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><style>{faces}
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ width: 1200px; height: 630px; padding: 64px 72px; color: #0B0B0C; display: flex; flex-direction: column;
         justify-content: space-between; font: 500 30px Anek, sans-serif;
         background: #FAFAF7 radial-gradient(#DCDAD3 1.4px, transparent 1.5px) 0 0 / 24px 24px; }}
  .mark {{ font: 800 40px/0.86 Eczar, serif; }}
  h1 {{ font: 800 96px/1.14 Eczar, serif; letter-spacing: -0.02em; }}
  .post {{ display: inline-block; background: #fff; border: 2px solid #0B0B0C; border-radius: 16px; box-shadow: 10px 10px 0 #0B0B0C;
          padding: 0 22px; transform: rotate(-2deg); }}
  .claim {{ position: relative; display: inline-block; }}
  .stamp {{ position: absolute; right: -196px; top: 2px; font: 800 34px Eczar, serif; text-transform: uppercase; background: #C6F432;
           border: 2px solid #0B0B0C; border-radius: 8px; padding: 2px 16px; transform: rotate(-8deg); }}
  p {{ color: #2A2A2A; }}
</style></head><body>
  <div class="mark">bounty<br>board</div>
  <h1>Got a task? <span class="post">Post it.</span><br>Got skills? <span class="claim">Claim it.<span class="stamp">Claimed</span></span></h1>
  <p>Tasks from ₹10 to ₹10,000. You pay in cash or UPI, and we take nothing.</p>
</body></html>"""


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1200, "height": 630})
        page.set_content(html())
        page.evaluate("() => document.fonts.ready")
        page.screenshot(path=str(OUTPUT))
        browser.close()
    print(f"wrote {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
