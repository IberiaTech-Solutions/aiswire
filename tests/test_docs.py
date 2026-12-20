# SPDX-License-Identifier: AGPL-3.0-or-later
"""The docs say what the code does: docs/SUPPRESSION.md's rule table against aiswire/rules.py's constants, and
docs/PROTOCOL.md's errors and limits against aiswire/protocol.py."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from aiswire import protocol, rules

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
        self.assertEqual([float(v) for v in table_row(text, "Dedupe window")], [rules.DEDUPE_S])
        for prefix in rules.EXCLUDED_MMSI_PREFIXES:
            self.assertIn(f"`{prefix}`:", text, "each prefix explained")
        for t in rules.EXCLUDED_SHIP_TYPES:
            self.assertIn(f"`{t}`:", text, "each type explained")
        self.assertIn(f"within {int(rules.DEDUPE_S)} seconds", text)

    def test_protocol_doc_matches_code(self):
        text = (DOCS / "PROTOCOL.md").read_text("utf-8")
        for err in (protocol.ERR_KEY, protocol.ERR_KEY_UNVERIFIED, protocol.ERR_TIMEOUT, protocol.ERR_TOO_MANY,
                    protocol.ERR_TOO_MANY_IP, protocol.ERR_KEY_CHANGED, protocol.err_session("<n>")):
            self.assertIn(f"`{err}`", text)
        self.assertIn(f"| Bounding boxes per subscription | {protocol.MAX_BOXES} |", text)
        self.assertIn(f"| MMSIs per subscription | {protocol.MAX_MMSI} |", text)
        self.assertIn(f"Within **{int(protocol.SUBSCRIBE_TIMEOUT_S)} seconds**", text)


if __name__ == "__main__":
    unittest.main()
