# SPDX-License-Identifier: AGPL-3.0-or-later
"""The docs say what the code does: docs/SUPPRESSION.md's rule table against aiswire/rules.py's constants,
docs/PROTOCOL.md's errors and limits against aiswire/protocol.py, docs/STATIONS.md's intake against
aiswire/intake.py, docs/KEYS.md's demo limits against aiswire/admin.py, and the server's docstring's variables against the
code that reads them."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from aiswire import admin, billing, intake, protocol, rules, server

DOCS = Path(__file__).resolve().parent.parent / "docs"


def table_row(text: str, label: str) -> list[str]:
    m = re.search(rf"^\| {re.escape(label)} \| (.+) \|$", text, re.M)
    if m is None:
        raise AssertionError(f"no row {label!r}")
    return re.findall(r"`([^`]+)`", m.group(1))


class DocsTests(unittest.TestCase):
    def test_suppression_doc_matches_code(self):
        text = (DOCS / "SUPPRESSION.md").read_text("utf-8")
        self.assertEqual(set(table_row(text, "Excluded MMSI prefixes (nine-digit MMSIs)")),
                         set(rules.EXCLUDED_MMSI_PREFIXES))
        self.assertEqual({int(v) for v in table_row(text, "Excluded ship types")}, set(rules.EXCLUDED_SHIP_TYPES))
        self.assertEqual({int(v) for v in table_row(text, "Excluded MMSIs (named government ships)")},
                         set(rules.EXCLUDED_MMSIS))
        for mmsi in rules.EXCLUDED_MMSIS:
            self.assertIn(f"`{mmsi}`:", text, "each named ship explained")
        self.assertEqual([float(v) for v in table_row(text, "Dedupe window")], [rules.DEDUPE_S])
        for prefix in rules.EXCLUDED_MMSI_PREFIXES:
            self.assertIn(f"`{prefix}`:", text, "each prefix explained")
        for t in rules.EXCLUDED_SHIP_TYPES:
            self.assertIn(f"`{t}`:", text, "each type explained")
        self.assertIn(f"within {int(rules.DEDUPE_S)} seconds", text)
        self.assertEqual([int(v) for v in table_row(text, "Country codes (MID) in use")],
                         [rules.MID_MIN, rules.MID_MAX])
        self.assertEqual([float(v) for v in table_row(text, "Impossible speed")], [rules.MAX_KNOTS])
        self.assertEqual([float(v) for v in table_row(text, "Smallest jump checked")], [rules.JUMP_MIN_KM])
        self.assertEqual([float(v) for v in table_row(text, "Last believed position forgotten after")],
                         [rules.JUMP_FORGET_S])
        self.assertEqual([int(v) for v in table_row(text, "Jumps in a row before the new position is believed")],
                         [rules.JUMP_STRIKES])

    def test_protocol_doc_matches_code(self):
        text = (DOCS / "PROTOCOL.md").read_text("utf-8")
        for err in (protocol.ERR_KEY, protocol.ERR_KEY_UNVERIFIED, protocol.ERR_KEY_LAPSED, protocol.ERR_TIMEOUT, protocol.ERR_TOO_MANY,
                    protocol.ERR_TOO_MANY_IP, protocol.ERR_KEY_CHANGED, protocol.ERR_TOO_MANY_CONNECTS,
                    protocol.ERR_TOO_MANY_BAD_KEYS, protocol.ERR_KEY_PLAN_ENDED,
                    protocol.err_session("<n>")):
            self.assertIn(f"`{err}`", text)
        self.assertIn(f"| Bounding boxes per subscription | {protocol.MAX_BOXES} |", text)
        self.assertIn(f"| MMSIs per subscription | {protocol.MAX_MMSI} |", text)
        self.assertIn(f"Within **{int(protocol.SUBSCRIBE_TIMEOUT_S)} seconds**", text)

    def test_stations_doc_matches_code(self):
        text = (DOCS / "STATIONS.md").read_text("utf-8")
        self.assertIn(f"-H https://<token>@<host>{intake.PATH} gzip on interval 15 response off", text)
        self.assertIn(f"POST {intake.PATH}", text)
        self.assertIn(f"| Body on the wire | {intake.MAX_BODY:,} bytes |", text)
        self.assertIn(f"| Body unzipped | {intake.MAX_UNZIPPED:,} bytes |", text)
        self.assertIn(f"| Sentences per post | {intake.MAX_LINES:,} |", text)
        self.assertIn(f"| Posts per station | one per {int(intake.MIN_GAP_S)} second |", text)

    def test_keys_doc_matches_code(self):
        text = (DOCS / "KEYS.md").read_text("utf-8")
        for name, value in admin.DEMO_LIMITS.items():
            self.assertIn(f"| `{name}` | {value} |", text)
        self.assertIn("`aw_`", text)

    def test_server_names_every_variable(self):
        # The deploy notes are the operator's own (kept off the repo, Dec 20, 2026); the server's docstring lists
        # every variable it reads.
        text = server.__doc__ or ""
        for name in (server.ENV_DATABASE_URL, admin.ENV_PASSWORD_HASH, admin.ENV_SESSION_SECRET, server.ENV_PORT,
                     server.ENV_TRUST_CLIENT_IP, billing.ENV_WEBHOOK_SECRET, billing.ENV_API_KEY,
                     billing.ENV_PUBLIC_URL, billing.ENV_BILLING_PORTAL):
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()


class PagesMatchTheRule(unittest.TestCase):
    """The pages promise exactly what the rule does (Dec 20, 2026, the operator's research sync): a sentence about
    government vessels on aiswire.com always says they are left out by the published rule, never as a flat promise."""

    def test_every_government_sentence_names_the_rule(self):
        import re
        site = DOCS.parent / "site"
        for page in sorted(site.rglob("*.html")):
            raw = page.read_text("utf-8")
            # The terms are a legal text, read paragraph by paragraph: section 6 names the rule once and then says
            # what it covers. Every other page is checked sentence by sentence.
            units = re.findall(r"<p>.*?</p>|<li>.*?</li>", raw, re.S) if page.parent.name == "terms" or page.name == "terms.html" else [raw]
            for unit in units:
                text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", unit))
                parts = [text] if page.parent.name == "terms" or page.name == "terms.html" else re.split(r"(?<=[.!?])\s", text)
                for sentence in parts:
                    if re.search(r"\b(government|navy)\b", sentence, re.I):
                        self.assertRegex(sentence, r"\brule\b", f"{page.name}: {sentence.strip()[:120]}")

    def test_status_page_reads_the_status_text(self):
        """/status: a browser is shown status-page.html (vercel.json, by its Accept header) and everything else gets the
        server's text. The browser rule comes before the proxy, no status.html shadows the address for everyone, and
        the page's script knows every label the server writes."""
        import inspect
        import json
        site = DOCS.parent / "site"
        rewrites = json.loads((site / "vercel.json").read_text("utf-8"))["rewrites"]
        status = [r for r in rewrites if r["source"] == "/status"]
        self.assertEqual(len(status), 2)
        browser, proxy = status
        self.assertEqual(browser["destination"], "/status-page")
        self.assertEqual([(h["type"], h["key"]) for h in browser["has"]], [("header", "accept")])
        self.assertTrue(re.fullmatch(browser["has"][0]["value"], "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"))
        self.assertFalse(re.fullmatch(browser["has"][0]["value"], "*/*"), "curl's default gets the text")
        self.assertEqual(proxy["destination"], "https://stream.aiswire.com/status")
        self.assertLess(rewrites.index(browser), rewrites.index(proxy))
        self.assertTrue((site / "status-page.html").is_file())
        self.assertFalse((site / "status.html").exists(), "a status.html would answer /status for curl too")
        script = (site / "status.js").read_text("utf-8")
        for label in re.findall(r'f"([a-z ,]+) \{st\[', inspect.getsource(server.StreamServer.handle_status)):
            self.assertIn(f'"{label}"', script, label)

    def test_host_terms_version_in_step(self):
        """The station host terms' version is one number in four places: aiswire/terms.py, the sign-up's function,
        the sign-up page (what it sends and what it says) and the terms page. (That the pages send hosts here, not
        to another project's terms, is test_repo's.)"""
        from aiswire import terms
        site = DOCS.parent / "site"
        v = terms.HOST_LICENCE_VERSION
        self.assertIn(f'const HOST_TERMS_VERSION = "{v}";', (site / "api" / "host.mjs").read_text("utf-8"))
        page = (site / "host.html").read_text("utf-8")
        self.assertIn(f'data-terms-version="{v}"', page)
        self.assertRegex(page, rf'href="/host/terms" target="_blank" rel="noopener">station host terms<.*?</a>, version {v},')
        self.assertIn(f"Version {v}, effective", (site / "host" / "terms.html").read_text("utf-8"))
