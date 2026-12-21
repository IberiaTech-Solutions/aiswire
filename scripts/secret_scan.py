#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The secret scan. Exit 0 = clean; 1 = a finding (stop: do not commit or push, and look); 2 = the scan couldn't run.

    python scripts/secret_scan.py               # built-in scan, then gitleaks if installed
    python scripts/secret_scan.py --require-gitleaks

1. A built-in scan of every file git would commit (tracked, plus untracked files not ignored) for common key
   shapes: Supabase secret, publishable and access tokens, JWTs, AWS, GitHub, Slack, Stripe, private key blocks,
   Fly tokens, Postgres URLs with a password, this server's own key, token and admin hash shapes; any Supabase
   project URL; and one known private project reference, matched by its SHA-256 so the reference itself never
   appears here.
2. gitleaks, with .gitleaks.toml, over the whole git history and over the working tree, when installed.

Findings are printed redacted: the file, the line and the rule, never the value.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PATTERNS = {
    "supabase-secret-key": r"sb_secret_[A-Za-z0-9_-]{16,}",
    "supabase-publishable-key": r"sb_publishable_[A-Za-z0-9_-]{16,}",
    "supabase-access-token": r"\bsbp_[A-Za-z0-9]{40}\b",
    "supabase-url": r"(?i)\b[a-z0-9-]+\.supabase\.(co|in|com)\b",
    "jwt": r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
    "aws-access-key": r"\b(AKIA|ASIA)[0-9A-Z]{16}\b",
    "github-token": r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b",
    "slack-token": r"\bxox[abposr]-[A-Za-z0-9-]{10,}",
    "stripe-key": r"\b(sk|rk)_(live|test)_[A-Za-z0-9]{16,}",
    "stripe-webhook-secret": r"\bwhsec_[A-Za-z0-9]{24,}",
    "private-key-block": r"-----BEGIN [A-Z ]*PRIVATE KEY( BLOCK)?-----",
    "fly-token": r"(FlyV1 fm[12]_[A-Za-z0-9+/=_,-]{20,}|\bfo1_[A-Za-z0-9_-]{20,})",
    # A Postgres URL with a password in it; a placeholder (<password>), a variable ({...}, $...) is not one.
    "postgres-url-password": r"postgres(?:ql)?://[^\s:/@]+:(?![<{$])[^\s@/]{6,}@",
    # A stream key or a station token in this server's own shapes (aw_ / st_ and 32 random bytes, base64url).
    "aiswire-key": r"\b(?:aw|st)_[A-Za-z0-9_-]{43}\b",
    # An admin password hash: not a password, but it belongs in Fly secrets only.
    "aiswire-admin-hash": r"\bscrypt:\d+:\d+:\d+:[A-Za-z0-9_-]{16,}:[A-Za-z0-9_-]{32,}",
}

# SHA-256 of private Supabase project references (20 lowercase letters) that must never appear in this repo.
FORBIDDEN_REF_SHA256 = {"9795964f7788bce325b83503d9fefe64cef8b3982ebee63396fb9645618fba28"}
REF_SHAPE = re.compile(r"(?<![a-z])[a-z]{20}(?![a-z])")

SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".gz", ".zip"}


def files_to_scan() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, check=True).stdout.decode("utf-8")
    return [ROOT / f for f in out.split("\0") if f and (ROOT / f).is_file()]


def scan_text(name: str, text: str) -> list[str]:
    findings = []
    compiled = {rule: re.compile(rx) for rule, rx in PATTERNS.items()}
    for n, line in enumerate(text.splitlines(), 1):
        for rule, rx in compiled.items():
            if rx.search(line):
                findings.append(f"{name}:{n}: {rule}")
        for token in REF_SHAPE.findall(line):
            if hashlib.sha256(token.encode()).hexdigest() in FORBIDDEN_REF_SHA256:
                findings.append(f"{name}:{n}: forbidden-project-ref")
    return findings


def builtin_scan() -> list[str]:
    findings = []
    for path in files_to_scan():
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            text = path.read_text("utf-8")
        except UnicodeDecodeError:
            continue
        findings += scan_text(str(path.relative_to(ROOT)), text)
    return findings


def gitleaks_scan() -> list[str]:
    exe = shutil.which("gitleaks")
    findings = []
    for label, args in (("git history", ["git"]), ("working tree", ["dir"])):
        r = subprocess.run([exe, *args, "--config", ".gitleaks.toml", "--redact", "--no-banner", "."], cwd=ROOT,
                           capture_output=True, text=True)
        print(f"== gitleaks: {label}: exit {r.returncode}")
        if r.returncode != 0:
            findings.append(f"gitleaks {label}:\n{r.stdout}{r.stderr}")
    return findings


def main(argv: list[str]) -> int:
    require = "--require-gitleaks" in argv
    try:
        findings = builtin_scan()
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"secret scan could not run: {exc}", file=sys.stderr)
        return 2
    print(f"== built-in scan: {len(files_to_scan())} files, {len(findings)} findings")
    if shutil.which("gitleaks"):
        findings += gitleaks_scan()
    elif require:
        print("gitleaks is not installed", file=sys.stderr)
        return 2
    else:
        print("== gitleaks: not installed; the built-in scan ran alone")
    for f in findings:
        print(f"FINDING {f}")
    if findings:
        print("Secret scan FAILED: stop, do not commit or push, and look.")
        return 1
    print("Secret scan clean.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
