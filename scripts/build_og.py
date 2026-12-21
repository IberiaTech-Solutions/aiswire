# SPDX-License-Identifier: AGPL-3.0-or-later
"""Render site/og.png, the 1200 x 630 link preview, with the site's own fonts and logo through headless Chrome.

    python3 scripts/build_og.py

The words below are the page's own headline; change them together.
"""
from __future__ import annotations

import base64
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def font(name: str) -> str:
    return "data:font/woff2;base64," + base64.b64encode((SITE / "fonts" / name).read_bytes()).decode()


def main() -> None:
    logo = (SITE / "logo.svg").read_text("utf-8")
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
@font-face {{ font-family: "Archivo"; src: url({font("archivo.woff2")}) format("woff2"); font-weight: 400 800; }}
@font-face {{ font-family: "Martian Mono"; src: url({font("martian-mono.woff2")}) format("woff2"); font-weight: 400 600; }}
html, body {{ margin: 0; }}
body {{ width: 1200px; height: 630px; background: oklch(0.175 0.028 250); color: oklch(0.96 0.012 85);
  font-family: "Archivo", sans-serif; display: flex; flex-direction: column; justify-content: center; padding: 0 96px;
  box-sizing: border-box; gap: 30px; }}
.brand {{ display: flex; align-items: center; gap: 20px; font-family: "Martian Mono", monospace; font-weight: 600;
  font-size: 34px; }}
.brand svg {{ width: 64px; height: 64px; }}
h1 {{ margin: 0; font-size: 68px; line-height: 1.04; font-weight: 750; letter-spacing: -0.015em; max-width: 960px; }}
p {{ margin: 0; font-family: "Martian Mono", monospace; font-size: 23px; white-space: nowrap; color: oklch(0.76 0.02 240); }}
p b {{ color: oklch(0.83 0.12 165); font-weight: 500; }}
</style></head><body>
<div class="brand">{logo}<span>AISWire</span></div>
<h1>Live AIS from real stations, over one websocket.</h1>
<p>Works with your AISStream code: <b>change the URL and the key.</b></p>
</body></html>"""
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "og.html"
        page.write_text(html, "utf-8")
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--window-size=1200,630",
                        "--virtual-time-budget=4000", f"--screenshot={SITE / 'og.png'}", page.as_uri()],
                       check=True, capture_output=True)
    print(SITE / "og.png")


if __name__ == "__main__":
    main()
