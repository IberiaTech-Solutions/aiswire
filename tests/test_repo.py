# SPDX-License-Identifier: AGPL-3.0-or-later
"""Repository hygiene: the licence, SPDX headers, one public port and no secret in fly.toml, secrets ignored, and
nothing that reaches into another project: no import of, call to or address of another codebase, database or private
network."""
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
        self.assertEqual(fly["app"], "aiswire")
        self.assertEqual(fly["primary_region"], "iad")
        self.assertEqual(fly["http_service"]["internal_port"], 8080)
        self.assertNotIn("services", fly, "one public service: the http_service on 8080")
        self.assertEqual(fly["vm"][0]["memory"], "256mb")
        env = fly.get("env", {})
        for name in ("STREAM_DATABASE_URL", "ADMIN_PASSWORD_HASH", "ADMIN_SESSION_SECRET"):
            self.assertNotIn(name, env, "secrets only as Fly secrets")
        self.assertFalse({k for k in env if k.startswith("INTERNAL")}, "no private-network listener")
        self.assertNotIn("8081", (ROOT / "fly.toml").read_text("utf-8") + (ROOT / "Dockerfile").read_text("utf-8"))

    def test_secrets_ignored(self):
        for name in (".env", ".env.production", "settings.local", ".venv/x", "aiswire/__pycache__/x.pyc", ".fly/x",
                     "supabase/.temp/project-ref", "supabase/.branches/x", "backups/aiswire-x.sql.gz.gpg"):
            r = subprocess.run(["git", "check-ignore", "-q", "--no-index", name], cwd=ROOT)
            self.assertEqual(r.returncode, 0, f"{name} is not ignored")

    def test_no_defaults_for_secrets(self):
        server = (ROOT / "aiswire" / "server.py").read_text("utf-8")
        admin = (ROOT / "aiswire" / "admin.py").read_text("utf-8")
        self.assertRegex(server, r"os\.environ\.get\(ENV_DATABASE_URL, \"\"\)")
        self.assertRegex(server, r"os\.environ\.get\(ENV_PASSWORD_HASH, \"\"\)")
        self.assertRegex(server, r"os\.environ\.get\(ENV_SESSION_SECRET, \"\"\)")
        for name in ("STREAM_FEED_SECRET", "STREAM_DB_URL", "STREAM_DB_KEY", "INTERNAL_PORT"):
            for path in self.code_files():
                self.assertNotIn(name, path.read_text("utf-8"), f"{name} is gone ({path.name})")
        for src in (server, admin):
            self.assertIsNone(re.search(r"https://[a-z0-9.-]+\.(co|io|com|net|org|dev)", src), "no service URL in code")

    def test_no_outside_feed(self):
        """docs/SOURCES.md, rules 2 to 4: the stream's only input is stations posting to the intake. The server opens no
        connection to AISHub, aisstream.io, the Coast Guard's NAIS or any other feed, and never names one as an address."""
        feeds = re.compile(r"aishub\.net|aisstream\.io|navcen|nais\.uscg|uscg\.mil|wss://(?!\{)", re.I)
        for path in self.code_files():
            if path.suffix != ".py" or path.parent != ROOT / "aiswire":
                continue
            src = path.read_text("utf-8")
            self.assertIsNone(feeds.search(src), f"{path.name}: no outside AIS feed")
            self.assertNotIn("websockets.connect(", src, f"{path.name}: the server connects out to no websocket")

    @staticmethod
    def code_files() -> list:
        return (sorted(ROOT.glob("aiswire/*.py")) + sorted(p for p in ROOT.glob("scripts/*") if p.is_file())
                + [ROOT / "fly.toml", ROOT / "Dockerfile"]
                + sorted(ROOT.glob("supabase/migrations/*.sql")))

    def test_hosts_sign_up_here(self):
        """Since Dec 21, 2026 AISWire's hosts apply at aiswire.com/host under its own terms: the pages send them there,
        never to Five Blasts' host terms, which no longer cover AISWire. /terms keeps version 2's hosting section as
        published, under the dated notice that says so."""
        site = ROOT / "site"
        for name in ("index.html", "key.html", "terms.html", "privacy.html"):
            text = (site / name).read_text("utf-8")
            self.assertTrue('href="/host' in text, f"{name}: hosts are sent to aiswire.com/host")
            old = text.find("fiveblasts.com/stations/terms")
            if name == "terms.html":
                self.assertTrue(0 < text.find('id="hosting-notice"') < old, "the notice comes before the old text")
            else:
                self.assertTrue(old == -1, f"{name}: hosts aren't sent to Five Blasts' terms")

    def test_separate_from_any_other_project(self):
        """The server is its own: it imports, calls and reads nothing of another project's code, database or private
        network. Only its own package, the standard library and its declared dependencies."""
        import ast
        import sys
        allowed = {"aiohttp", "asyncpg", "aiswire"} | set(sys.stdlib_module_names)
        for path in sorted(ROOT.glob("aiswire/*.py")):
            tree = ast.parse(path.read_text("utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                else:
                    continue
                for n in names:
                    self.assertIn(n.split(".")[0], allowed, f"{path.name} imports {n}")
        pattern = re.compile(r"five_?blasts|fiveblasts|\.internal\b|\.flycast\b|station_nmea|station_intake", re.I)
        for path in self.code_files() + sorted(ROOT.glob("tests/*.py")) + sorted(ROOT.glob("docs/*.md")):
            if path == Path(__file__) or path.name == "BUILD.md":
                continue
            for n, line in enumerate(path.read_text("utf-8").splitlines(), 1):
                # Hosting for the Five Blasts app has its own public page, which a doc may name for people to visit
                # (Dec 21, 2026: the programs split); nothing here ever calls or reads it.
                if path.suffix == ".md":
                    line = line.replace("fiveblasts.com/stations", "")
                self.assertIsNone(pattern.search(line), f"{path.relative_to(ROOT)}:{n} names another project")
        # Three dependencies of its own; below them, what aiohttp itself needs. Every one pinned exactly.
        deps = (ROOT / "requirements.txt").read_text("utf-8")
        own, _, aiohttps = deps.partition("# What aiohttp itself needs:")
        self.assertEqual(sorted(re.findall(r"^([a-z0-9_-]+)", own, re.M)), ["aiohttp", "asyncpg", "tzdata"])
        self.assertTrue(aiohttps, "aiohttp's own dependencies listed under their heading")
        for line in deps.splitlines():
            if line and not line.startswith("#"):
                self.assertRegex(line, r"^[a-z0-9_-]+==[0-9][0-9.]*$", "pinned to one version")


if __name__ == "__main__":
    unittest.main()
