# SPDX-License-Identifier: AGPL-3.0-or-later
"""Repository hygiene: the licence, SPDX headers, the private feed port never published, and secrets ignored."""
from __future__ import annotations

import re
import subprocess
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPDX = "# SPDX-License-Identifier: AGPL-3.0-or-later"


class RepoTests(unittest.TestCase):
    def test_licence(self):
        text = (ROOT / "LICENSE").read_text("utf-8")
        self.assertIn("GNU AFFERO GENERAL PUBLIC LICENSE", text)
        self.assertIn("Version 3, 19 November 2007", text)

    def test_spdx_headers(self):
        for path in sorted(ROOT.glob("aiswire/*.py")) + sorted(ROOT.glob("tests/*.py")) + sorted(
                ROOT.glob("scripts/*.py")):
            lines = path.read_text("utf-8").splitlines()[:2]
            self.assertIn(SPDX, lines, path.name)

    def test_fly_config(self):
        fly = tomllib.loads((ROOT / "fly.toml").read_text("utf-8"))
        self.assertEqual(fly["app"], "fiveblasts-stream")
        self.assertEqual(fly["primary_region"], "iad")
        self.assertEqual(fly["http_service"]["internal_port"], 8080)
        self.assertEqual(fly["env"]["INTERNAL_PORT"], "8081")
        self.assertNotIn("services", fly, "no [[services]] block: 8081 is never published")
        self.assertNotIn("8081", str(fly["http_service"]))
        self.assertEqual(fly["vm"][0]["memory"], "256mb")
        for name in ("STREAM_FEED_SECRET", "STREAM_DB_URL", "STREAM_DB_KEY"):
            self.assertNotIn(name, fly.get("env", {}), "secrets only as Fly secrets")

    def test_secrets_ignored(self):
        for name in (".env", ".env.production", "settings.local", ".venv/x", "aiswire/__pycache__/x.pyc", ".fly/x"):
            r = subprocess.run(["git", "check-ignore", "-q", "--no-index", name], cwd=ROOT)
            self.assertEqual(r.returncode, 0, f"{name} is not ignored")

    def test_no_defaults_for_secrets(self):
        src = (ROOT / "aiswire" / "server.py").read_text("utf-8")
        for env in ("ENV_FEED_SECRET", "ENV_DB_URL", "ENV_DB_KEY"):
            self.assertRegex(src, rf"os\.environ\.get\({env}, \"\"\)")
        self.assertIsNone(re.search(r"https://[a-z0-9.-]+\.(co|io|com|net|org)", src), "no service URL in code")


if __name__ == "__main__":
    unittest.main()
