# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every page on aiswire.com carries the same footer and the same header links (the footer audit, Dec 21, 2026).

The pages are static HTML, each with its own copy of the header and footer; this keeps the copies from drifting apart.
Only two differences are allowed: aria-current on the link to the page itself, and the home page's map credits."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
PAGES = sorted(SITE.rglob("*.html"))


def footer(page: Path) -> str:
    found = re.findall(r"<footer>.*?</footer>", page.read_text(), re.S)
    assert len(found) == 1, f"{page}: {len(found)} footers"
    out = re.sub(r' aria-current="page"', "", found[0])
    return re.sub(r'\n  <p class="credits">.*?</p>', "", out, flags=re.S)


class TestFooter(unittest.TestCase):
    def test_pages_found(self):
        self.assertGreaterEqual(len(PAGES), 14)

    def test_one_footer_everywhere(self):
        first = footer(PAGES[0])
        for page in PAGES[1:]:
            with self.subTest(page=str(page.relative_to(SITE))):
                self.assertEqual(footer(page), first)

    def test_what_it_links(self):
        f = footer(SITE / "index.html")
        for href in ("/key", "/key-status", "/host", "/host/setup", "/#coverage", "/status", "/terms", "/privacy",
                     "mailto:support@aiswire.com", "docs/PROTOCOL.md", "/LICENSE"):
            with self.subTest(href=href):
                self.assertIn(href + '"', f)
        self.assertIn("Not for navigation", f)
        self.assertNotIn("luisloart", f)

    def test_current_page_marked(self):
        for name, href in (("key.html", "/key"), ("host.html", "/host"), ("terms.html", "/terms")):
            with self.subTest(page=name):
                text = re.search(r"<footer>.*?</footer>", (SITE / name).read_text(), re.S).group(0)
                self.assertIn(f'href="{href}" aria-current="page"', text)

    def test_header_links_to_host(self):
        for page in PAGES:
            with self.subTest(page=str(page.relative_to(SITE))):
                nav = re.search(r'<nav aria-label="Main">(.*?)</nav>', page.read_text(), re.S).group(1)
                self.assertIn('href="/host"', nav)
                self.assertIn('href="/key"', nav)


if __name__ == "__main__":
    unittest.main()
