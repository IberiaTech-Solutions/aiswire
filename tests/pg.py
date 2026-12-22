# SPDX-License-Identifier: AGPL-3.0-or-later
"""A real, throwaway Postgres for the tests, when one is reachable; otherwise the tests use tests/fake_db.py.

Where it comes from, in order:
1. AISWIRE_TEST_DATABASE_URL: a superuser URL to a scratch Postgres on a loopback address (CI sets one). Never a real
   project's database: each test creates its own database in it and drops it after.
2. Docker, if it is running and the image postgres:17-alpine is already present (never pulled from here): one
   container per test run, bound to 127.0.0.1 only, removed at exit.
Set AISWIRE_TEST_NO_POSTGRES=1 to use the in-process stand-in only. asyncpg must be installed for either.

Each fresh database gets what Supabase gives a new project and the migration expects: the roles anon, authenticated
and service_role, and Supabase's default privileges that grant every new table in public to them (so a migration that
forgets to take a grant back fails here too). Then supabase/migrations/*.sql, in order, and the aiswire_server role is
given LOGIN with a password made at runtime, so the server connects with exactly the grants the migration gives it.
"""
from __future__ import annotations

import atexit
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
IMAGE = "postgres:17-alpine"

SUPABASE_STAND_IN = """
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon nologin noinherit; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then
    create role authenticated nologin noinherit;
  end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then
    create role service_role nologin noinherit bypassrls;
  end if;
end;
$$;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant all on sequences to anon, authenticated, service_role;
alter default privileges in schema public grant all on functions to anon, authenticated, service_role;
"""

_state: dict = {"tried": False, "url": None, "source": "", "container": None}


def _asyncpg_ok() -> bool:
    try:
        import asyncpg  # noqa: F401
    except ImportError:
        return False
    return True


def _docker(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def _from_docker() -> str | None:
    if not shutil.which("docker"):
        return None
    try:
        if _docker("info", timeout=15).returncode != 0 or _docker("image", "inspect", IMAGE).returncode != 0:
            return None
        r = _docker("run", "-d", "--rm", "--pull", "never", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                    "-p", "127.0.0.1::5432", IMAGE, "-c", "fsync=off", "-c", "full_page_writes=off")
        if r.returncode != 0:
            return None
        container = r.stdout.strip()
        _state["container"] = container
        atexit.register(lambda: _docker("rm", "-f", container, timeout=30))
        port = _docker("port", container, "5432/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
    except (OSError, subprocess.SubprocessError, IndexError):
        return None
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        ready = _docker("exec", _state["container"], "pg_isready", "-U", "postgres", "-h", "127.0.0.1")
        if ready.returncode == 0:
            time.sleep(0.5)
            return f"postgresql://postgres@127.0.0.1:{port}/postgres"
        time.sleep(0.5)
    return None


def admin_url() -> str | None:
    """The superuser URL of the throwaway Postgres, or None (the tests then use the in-process stand-in)."""
    if _state["tried"]:
        return _state["url"]
    _state["tried"] = True
    if os.environ.get("AISWIRE_TEST_NO_POSTGRES") == "1" or not _asyncpg_ok():
        return None
    given = os.environ.get("AISWIRE_TEST_DATABASE_URL", "").strip()
    if given:
        host = urlsplit(given).hostname or ""
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError("AISWIRE_TEST_DATABASE_URL must point at a loopback address (a scratch Postgres)")
        _state["url"], _state["source"] = given, "AISWIRE_TEST_DATABASE_URL"
    else:
        url = _from_docker()
        if url:
            _state["url"], _state["source"] = url, f"docker {IMAGE}"
    return _state["url"]


def source() -> str:
    return _state["source"] if _state["url"] else "the in-process stand-in (tests/fake_db.py)"


def _with_db(url: str, db: str, user: str | None = None, password: str | None = None) -> str:
    p = urlsplit(url)
    netloc = p.hostname if ":" not in (p.hostname or "") else f"[{p.hostname}]"
    if p.port:
        netloc = f"{netloc}:{p.port}"
    u = user if user is not None else (p.username or "postgres")
    auth = u if password is None else f"{u}:{password}"
    if user is None and password is None and p.password:
        auth = f"{u}:{p.password}"
    return urlunsplit((p.scheme, f"{auth}@{netloc}", f"/{db}", p.query, ""))


def _connect_error() -> str:
    return (f"the throwaway Postgres ({_state['source']}) stopped answering during the run: was Docker quit? This says "
            "nothing about the code; start it and run the tests again")


async def _connect(url: str):
    """A superuser connection. A Postgres that answered at the start of the run and is gone now fails with a message
    that says so (Dec 21, 2026: Docker Desktop was quit mid-run, and three bare errors looked like a flaky test)."""
    import asyncpg
    try:
        return await asyncpg.connect(url)
    except (OSError, asyncpg.PostgresConnectionError, asyncpg.CannotConnectNowError) as e:
        raise RuntimeError(_connect_error()) from e


class ScratchDatabase:
    """One fresh database with the migrations applied. `server_url` connects as aiswire_server."""

    def __init__(self):
        self.root = admin_url()
        if self.root is None:
            raise RuntimeError("no Postgres reachable")
        self.name = "aiswire_test_" + secrets.token_hex(6)
        self.admin_url = _with_db(self.root, self.name)
        self._server_password = secrets.token_urlsafe(18)
        self.server_url = _with_db(self.root, self.name, "aiswire_server", self._server_password)

    async def __aenter__(self) -> "ScratchDatabase":
        con = await _connect(self.root)
        try:
            await con.execute(f'create database "{self.name}"')
        finally:
            await con.close()
        con = await _connect(self.admin_url)
        try:
            await con.execute(SUPABASE_STAND_IN)
            for path in MIGRATIONS:
                await con.execute(path.read_text("utf-8"))
            # The operator's step by hand, here with a password made for this run.
            await con.execute(f"alter role aiswire_server with login password '{self._server_password}'")
        finally:
            await con.close()
        return self

    async def apply_migrations_again(self) -> None:
        con = await _connect(self.admin_url)
        try:
            for path in MIGRATIONS:
                await con.execute(path.read_text("utf-8"))
        finally:
            await con.close()

    async def admin(self):
        return await _connect(self.admin_url)

    async def waitlist_insert(self, email: str, port: str, plan: str, can_host: bool, name: str | None = None,
                              project: str | None = None, country: str | None = None) -> bool:
        """The public form's insert, as the anon role. False when the address is already there (the API's 409)."""
        import asyncpg
        con = await self.admin()
        try:
            async with con.transaction():
                await con.execute("set local role anon")
                try:
                    await con.execute("insert into public.waitlist (email, name, port, plan, can_host, project, country) "
                                      "values ($1, $2, $3, $4, $5, $6, $7)", email, name, port, plan, can_host, project,
                                      country)
                except asyncpg.UniqueViolationError:
                    return False
        finally:
            await con.close()
        return True

    async def host_apply(self, *, name: str, email: str, harbor: str, town: str, terms_version: str = "1",
                         stream_use: bool = True, range_shown: bool = False, station_name: str | None = None,
                         location: str | None = None, equipment: str | None = None) -> int:
        """The host sign-up's insert, as the anon role, which reads nothing back: the new row's id is read as the
        superuser after."""
        con = await self.admin()
        try:
            async with con.transaction():
                await con.execute("set local role anon")
                await con.execute(
                    "insert into public.host_applications (name, email, station_name, harbor, town, location, "
                    "equipment, terms_version, stream_use, range_shown) values ($1, $2, $3, $4, $5, $6, $7, $8, $9, "
                    "$10)", name, email, station_name, harbor, town, location, equipment, terms_version, stream_use,
                    range_shown)
            return await con.fetchval("select max(id) from public.host_applications")
        finally:
            await con.close()

    async def __aexit__(self, *exc) -> None:
        con = await _connect(self.root)
        try:
            await con.execute(f'drop database if exists "{self.name}" with (force)')
        finally:
            await con.close()


def say_which(test: str) -> None:
    admin_url()
    print(f"\n[{test}] database: {source()}", file=sys.stderr)
