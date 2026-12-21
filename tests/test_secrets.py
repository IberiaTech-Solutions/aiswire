# SPDX-License-Identifier: AGPL-3.0-or-later
"""The secret scan is part of the suite: any finding fails the build (scripts/secret_scan.py). The scanner's own
patterns are checked against key shapes built at runtime, so no key-shaped string is ever written in this repo."""
from __future__ import annotations

import hashlib
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("secret_scan", ROOT / "scripts" / "secret_scan.py")
secret_scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(secret_scan)


class SecretScanTests(unittest.TestCase):
    def test_repo_is_clean(self):
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "secret_scan.py")], cwd=ROOT, capture_output=True,
                           text=True)
        print(r.stdout.strip(), file=sys.stderr)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_scanner_catches_key_shapes(self):
        filler = "Ab1" * 16
        shapes = {
            "supabase-secret-key": "sb_" + "secret_" + filler,
            "supabase-publishable-key": "sb_" + "publishable_" + filler,
            "supabase-access-token": "sb" + "p_" + "a1" * 20,
            "supabase-url": "https://" + "abcdefghij" * 2 + ".supa" + "base.co",
            "jwt": "ey" + "J" + filler + ".ey" + "J" + filler + "." + filler,
            "aws-access-key": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
            "github-token": "gh" + "p_" + "a" * 36,
            "private-key-block": "-----BEGIN " + "RSA PRIVATE KEY-----",
            "stripe-key": "r" + "k_live_" + filler,
            "stripe-webhook-secret": "wh" + "sec_" + filler,
            "fly-token": "Fly" + "V1 fm2_" + filler,
            "postgres-url-password": "postgres" + "ql://aiswire_server:" + filler + "@db.example.org:5432/postgres",
            "aiswire-key": "a" + "w_" + "A" * 43,
            "aiswire-admin-hash": "scr" + "ypt:32768:8:1:" + "s" * 22 + ":" + "h" * 43,
        }
        for rule, value in shapes.items():
            with self.subTest(rule=rule):
                self.assertIn(f"f:1: {rule}", secret_scan.scan_text("f", f"x = '{value}'"))
        for harmless in ("STREAM_DATABASE_URL = os.environ['STREAM_DATABASE_URL']",
                         "postgres" + "ql://aiswire_server:<password>@<host>:5432/postgres?sslmode=require",
                         "postgres" + "ql://aiswire_server:{password}@127.0.0.1/x",
                         "postgres" + "ql://postgres@127.0.0.1:5432/postgres"):
            self.assertEqual(secret_scan.scan_text("f", harmless), [], harmless)

    def test_forbidden_project_ref_matched_by_hash(self):
        fake_ref = "zyxwvutsrqponmlkjihg"
        with mock.patch.object(secret_scan, "FORBIDDEN_REF_SHA256", {hashlib.sha256(fake_ref.encode()).hexdigest()}):
            self.assertEqual(secret_scan.scan_text("f", f"url = '{fake_ref}'"), ["f:1: forbidden-project-ref"])
            self.assertEqual(secret_scan.scan_text("f", f"url = 'a{fake_ref}'"), [], "only the whole token")


if __name__ == "__main__":
    unittest.main()
