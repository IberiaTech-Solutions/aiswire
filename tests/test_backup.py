# SPDX-License-Identifier: AGPL-3.0-or-later
"""The backup scripts (scripts/backup_db.sh, scripts/backup_nightly.sh): their shell syntax, and a whole dump run
against stand-ins for the Supabase CLI and pg_dump (no network, no project, no Keychain): encrypted with gpg in a
scratch keyring, the manifest's row counts and sha256, every table asked for, the retention, and the passphrase never
printed. The passphrase is made at runtime."""
from __future__ import annotations

import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
# Every table the migrations make: a table added later is backed up, or this test fails.
TABLES = sorted({m for f in (ROOT / "supabase" / "migrations").glob("*.sql")
                 for m in re.findall(r"create table if not exists (public\.[a-z_]+)", f.read_text("utf-8"))})
ROWS = {t: i % 4 for i, t in enumerate(TABLES)}


def executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class Syntax(unittest.TestCase):
    def test_bash_syntax(self):
        for name in ("backup_db.sh", "backup_nightly.sh"):
            r = subprocess.run(["bash", "-n", str(SCRIPTS / name)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.access(SCRIPTS / name, os.X_OK), f"{name} is executable")

    def test_names_are_aiswires_own(self):
        nightly = (SCRIPTS / "backup_nightly.sh").read_text("utf-8")
        dump = (SCRIPTS / "backup_db.sh").read_text("utf-8")
        self.assertIn('LABEL="com.aiswire.backup"', nightly)
        self.assertIn("HOUR=23\nMINUTE=45", nightly)
        self.assertIn("aiswire-backup", dump)
        self.assertIn("AISWire backups", nightly)
        self.assertIn("supabase db dump --linked", dump)
        self.assertEqual(len(TABLES), 11)
        listed = re.search(r"\nTABLES=\(\n(.*?)\n\)", dump, re.S).group(1).split()
        self.assertEqual(sorted(listed), TABLES, "the backup takes every table the migrations make, and only those")


@unittest.skipUnless(shutil.which("gpg") and shutil.which("bash") and shutil.which("shasum"),
                     "gpg, bash or shasum missing")
class DryRun(unittest.TestCase):
    def setUp(self):
        # A short path: gpg-agent's socket lives in GNUPGHOME, and a socket path has a length limit (about 100).
        short = "/tmp" if os.access("/tmp", os.W_OK) else None
        self.tmp = Path(tempfile.mkdtemp(prefix="awb.", dir=short))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.dest = self.tmp / "dest"
        self.gnupg = self.tmp / "g"
        self.gnupg.mkdir(mode=0o700)
        self.passphrase = secrets.token_urlsafe(24)
        self.fake_login = "test-" + secrets.token_hex(8)
        log = self.tmp / "calls.log"
        self.log = log
        # The Supabase CLI's stand-in: the dry-run dump script it prints, with a made-up login role.
        executable(self.bin / "supabase", f"""#!/bin/bash
echo "supabase $*" >> "{log}"
[ "$*" = "db dump --linked --data-only --dry-run" ] || exit 9
echo "#!/usr/bin/env bash"
echo "export PGHOST=127.0.0.1"
echo "export PGPORT=6543"
echo "export PGUSER=cli_login_postgres"
echo "export PGPASSWORD={self.fake_login}"
echo "export PGDATABASE=postgres"
echo "pg_dump --data-only"
""")
        copy = "".join(
            f'echo \'COPY "public"."{t.split(".")[1]}" ("id") FROM stdin;\'\n'
            + "".join(f"echo 'row{i}'\n" for i in range(n)) + "echo '\\.'\n"
            for t, n in ROWS.items())
        executable(self.bin / "pg_dump", f"""#!/bin/bash
echo "pg_dump $* PGPASSWORD=${{PGPASSWORD:+set}}" >> "{log}"
{copy}""")

    def tearDown(self):
        subprocess.run(["gpgconf", "--kill", "gpg-agent"], env={**os.environ, "GNUPGHOME": str(self.gnupg)},
                       capture_output=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, *args, extra=None):
        env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "PG_BIN": str(self.bin),
               "GNUPGHOME": str(self.gnupg), "AISWIRE_BACKUP_DIR": str(self.dest),
               "AISWIRE_BACKUP_KEEP_NIGHTLY": "3", "AISWIRE_BACKUP_KEEP_MONTHLY": "2",
               "AISWIRE_BACKUP_PASSPHRASE_CMD": f"printf %s '{self.passphrase}'", "AISWIRE_BACKUP_RETRY_S": "0",
               **(extra or {})}
        return subprocess.run(["bash", str(SCRIPTS / "backup_db.sh"), *args], env=env, capture_output=True,
                              text=True, timeout=120)

    def test_dump_manifest_and_retention(self):
        # Older dumps already there: retention keeps the newest 3 plus the first of each of the newest 2 months.
        self.dest.mkdir(mode=0o700)
        old = ["20260901T044500Z", "20261001T044500Z", "20261015T044500Z", "20261201T044500Z", "20261218T044500Z",
               "20261219T044500Z"]
        for s in old + ["20261219T044500Z-other"]:
            (self.dest / f"aiswire-{s}.sql.gz.gpg").write_bytes(b"x")
            (self.dest / f"aiswire-{s}.manifest").write_text("x")
        (self.dest / "unrelated.txt").write_text("kept")

        r = self.run_script("dump")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        self.assertNotIn(self.passphrase, out, "the passphrase is never printed")
        self.assertNotIn(self.fake_login, out, "nor the CLI's login role")
        dumps = sorted(p.name for p in self.dest.glob("aiswire-*.sql.gz.gpg"))
        new = [d for d in dumps if d[8:24] not in old and "other" not in d]
        self.assertEqual(len(new), 1)
        base = self.dest / new[0].removesuffix(".sql.gz.gpg")
        manifest = (self.dest / f"{base.name}.manifest").read_text()
        for t, n in ROWS.items():
            self.assertIn(f"  {t}: {n}\n", manifest)
        sha = subprocess.run(["shasum", "-a", "256", str(base) + ".sql.gz.gpg"], capture_output=True,
                             text=True).stdout.split()[0]
        self.assertIn(f"sha256: {sha}", manifest)
        self.assertEqual(oct((self.dest / new[0]).stat().st_mode & 0o777), "0o600")

        plain = subprocess.run(
            ["gpg", "--batch", "--quiet", "--decrypt", "--pinentry-mode", "loopback", "--passphrase-fd", "0",
             str(base) + ".sql.gz.gpg"], input=self.passphrase.encode(), capture_output=True,
            env={**os.environ, "GNUPGHOME": str(self.gnupg)})
        self.assertEqual(plain.returncode, 0, plain.stderr)
        text = subprocess.run(["gunzip"], input=plain.stdout, capture_output=True).stdout.decode()
        self.assertTrue(text.startswith("SET session_replication_role = replica;"))
        self.assertIn('COPY "public"."waitlist"', text)
        wrong = subprocess.run(
            ["gpg", "--batch", "--quiet", "--decrypt", "--pinentry-mode", "loopback", "--passphrase-fd", "0",
             str(base) + ".sql.gz.gpg"], input=b"not-the-passphrase-at-all", capture_output=True,
            env={**os.environ, "GNUPGHOME": str(self.tmp / "other-gnupg")})
        self.assertNotEqual(wrong.returncode, 0, "encrypted: unreadable without the passphrase")

        calls = self.log.read_text()
        self.assertIn("supabase db dump --linked --data-only --dry-run", calls)
        pg_dump = [ln for ln in calls.splitlines() if ln.startswith("pg_dump")][0]
        for t in TABLES:
            self.assertIn(f"--table {t}", pg_dump)
        self.assertIn("--data-only", pg_dump)
        self.assertIn("PGPASSWORD=set", pg_dump, "the CLI's short-lived login role, through the environment")

        kept = {p.name[8:24] for p in self.dest.glob("aiswire-*.sql.gz.gpg")}
        self.assertEqual(kept - {new[0][8:24]},
                         {"20261219T044500Z", "20261218T044500Z", "20261201T044500Z", "20261001T044500Z"},
                         "the newest three (today's among them), plus the first of each of the two newest months "
                         "(December, October); September and October's second go")
        self.assertTrue((self.dest / "aiswire-20261219T044500Z-other.sql.gz.gpg").exists(), "not its own file")
        self.assertTrue((self.dest / "unrelated.txt").exists())
        self.assertFalse((self.dest / "aiswire-20260901T044500Z.manifest").exists(), "a dump goes with its manifest")

    def test_refusals(self):
        r = self.run_script("dump", extra={"AISWIRE_BACKUP_PASSPHRASE_CMD": "printf %s short"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("passphrase shorter than 20 characters", r.stderr)
        r = self.run_script("dump", extra={"AISWIRE_BACKUP_PASSPHRASE_CMD": "false"})
        self.assertIn("aiswire-backup", r.stderr)
        self.assertFalse(list(self.dest.glob("*.gpg")), "nothing written without a passphrase")
        executable(self.bin / "supabase", "#!/bin/bash\necho 'Cannot find project ref' >&2\nexit 1\n")
        r = self.run_script("dump")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("linked to the AISWire project", r.stderr)
        r = self.run_script("dump", extra={"AISWIRE_BACKUP_KEEP_NIGHTLY": "x"})
        self.assertIn("whole numbers", r.stderr)
        r = subprocess.run(["bash", str(SCRIPTS / "backup_db.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("restore-test", r.stdout)


if __name__ == "__main__":
    unittest.main()
