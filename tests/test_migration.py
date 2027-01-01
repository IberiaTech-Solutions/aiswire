# SPDX-License-Identifier: AGPL-3.0-or-later
"""The schema's grants (supabase/migrations): the public (anon) role may only insert into the waitlist and the host
applications (the two public forms), authenticated
may do nothing, and aiswire_server may touch only the eight tables and delete nothing. Checked in the SQL itself, and
against a real Postgres with Supabase's default grants in place when one is reachable (tests/pg.py)."""
from __future__ import annotations

import re
import unittest

from tests import pg

TABLES = {"public.stations", "public.station_minutes", "public.stream_keys", "public.key_usage", "public.waitlist",
          "public.station_hours", "public.station_days", "public.station_acceptances", "public.stripe_subscriptions",
          "public.host_applications", "public.host_invites", "public.key_invites"}
ANON_COLUMNS = {"email", "port", "plan", "can_host", "name", "project", "country"}
# The host sign-up (aiswire.com/host): everything but its id and its time, which the database sets.
HOST_COLUMNS = {"name", "email", "station_name", "harbor", "town", "location", "equipment", "terms_version",
                "stream_use", "range_shown"}
ANON = {"waitlist": ANON_COLUMNS, "host_applications": HOST_COLUMNS}


def statements() -> list[str]:
    text = "\n".join(p.read_text("utf-8") for p in pg.MIGRATIONS)
    text = re.sub(r"--[^\n]*", "", text)
    text = re.sub(r"\$\$.*?\$\$", "$$", text, flags=re.S)
    return [" ".join(s.split()).lower() for s in text.split(";") if s.strip()]


class StaticGrants(unittest.TestCase):
    def test_there_is_a_migration(self):
        self.assertTrue(pg.MIGRATIONS)

    def test_anon_and_authenticated(self):
        grants = [s for s in statements() if s.startswith("grant ")]
        to_anon = [s for s in grants if re.search(r"\bto\b.*\banon\b", s)]
        columns: dict[str, set] = {}
        for s in to_anon:
            m = re.fullmatch(r"grant insert \(([a-z_, ]+)\) on public\.(waitlist|host_applications) to anon", s)
            self.assertIsNotNone(m, f"anon: inserts into the two forms' columns, nothing else: {s}")
            columns.setdefault(m.group(2), set()).update(c.strip() for c in m.group(1).split(","))
        self.assertEqual(columns, ANON, "anon: the two public forms' columns, nothing else")
        self.assertFalse([s for s in grants if "authenticated" in s], "authenticated: nothing")
        self.assertFalse([s for s in grants if re.search(r"\bto\b.*\bpublic\b", s)], "nothing to PUBLIC")
        policies = [s for s in statements() if s.startswith("create policy")]
        anon_policies = [s for s in policies if re.search(r"\bto anon\b", s)]
        self.assertEqual(len(anon_policies), 2)
        self.assertEqual({re.search(r"on (public\.[a-z_]+) for insert to anon with check \(true\)$", s).group(1)
                          for s in anon_policies}, {"public.waitlist", "public.host_applications"})

    def test_server_role(self):
        grants = [s for s in statements() if s.startswith("grant ") and "aiswire_server" in s]
        self.assertTrue(grants)
        for s in grants:
            if s == "grant usage on schema public to aiswire_server":
                continue
            m = re.match(r"grant (.+) on (public\.[a-z_]+) to aiswire_server$", s)
            self.assertIsNotNone(m, s)
            self.assertIn(m.group(2), TABLES, s)
            privileges = re.sub(r"\([^)]*\)", "", m.group(1))
            for p in re.split(r"\s*,\s*", privileges.strip()):
                self.assertIn(p.strip(), {"select", "insert", "update"}, f"{s}: no delete, truncate or all")
        for s in statements():
            self.assertNotIn("alter default privileges", s)
            self.assertNotIn("on all tables", s)
            self.assertNotIn("security definer", s)
            self.assertFalse(s.startswith("create function") or s.startswith("create or replace function"), s)
        code = re.sub(r"--[^\n]*", "", "\n".join(p.read_text("utf-8") for p in pg.MIGRATIONS).lower())
        raw = " ".join(code.split())
        self.assertIn("create role aiswire_server nologin", raw, "created NOLOGIN; LOGIN and its password by hand")
        self.assertNotRegex(raw, r"\bpassword\b", "no password in a migration")
        self.assertNotRegex(raw, r"alter role aiswire_server[^;]*\blogin\b")

    def test_every_table_has_rls(self):
        created = set(re.findall(r"create table if not exists (public\.[a-z_]+)", " ".join(statements())))
        self.assertEqual(created, TABLES)
        for t in TABLES:
            self.assertIn(f"alter table {t} enable row level security", statements())
        revoked = set()
        for s in statements():
            m = re.fullmatch(r"revoke all on (.+) from public, anon, authenticated", s)
            if m:
                revoked |= {t.strip() for t in m.group(1).split(",")}
        self.assertEqual(revoked & TABLES, TABLES, "Supabase's default grants taken back from every table")


@unittest.skipUnless(pg.admin_url(), "no Postgres reachable: the static checks ran alone")
class LiveGrants(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        pg.say_which("migration")
        self.scratch = await pg.ScratchDatabase().__aenter__()
        await self.scratch.apply_migrations_again()   # safe to run twice
        self.con = await self.scratch.admin()

    async def asyncTearDown(self):
        await self.con.close()
        await self.scratch.__aexit__(None, None, None)

    async def test_grants_in_the_database(self):
        rows = await self.con.fetch(
            "select grantee, table_name, privilege_type from information_schema.table_privileges "
            "where table_schema = 'public' and grantee in ('anon', 'authenticated', 'aiswire_server', 'PUBLIC')")
        table_level = {(r["grantee"], r["table_name"], r["privilege_type"]) for r in rows}
        self.assertEqual({g for g in table_level if g[0] != "aiswire_server"}, set(),
                         "no table-wide privilege for anon, authenticated or PUBLIC")
        self.assertEqual({(t, p) for g, t, p in table_level if g == "aiswire_server"},
                         {("stations", "SELECT"), ("station_minutes", "SELECT"), ("stream_keys", "SELECT"),
                          ("key_usage", "SELECT"), ("waitlist", "SELECT"), ("station_hours", "SELECT"),
                          ("station_days", "SELECT"), ("station_acceptances", "SELECT"),
                          ("stripe_subscriptions", "SELECT"), ("host_applications", "SELECT"),
                          ("host_invites", "SELECT"), ("key_invites", "SELECT")})
        cols = await self.con.fetch(
            "select grantee, table_name, column_name, privilege_type from information_schema.column_privileges "
            "where table_schema = 'public' and grantee in ('anon', 'authenticated', 'aiswire_server') "
            "and privilege_type <> 'SELECT'")
        anon = {(r["table_name"], r["column_name"], r["privilege_type"]) for r in cols if r["grantee"] == "anon"}
        self.assertEqual(anon, {(t, c, "INSERT") for t, cs in ANON.items() for c in cs})
        self.assertFalse([r for r in cols if r["grantee"] == "authenticated"])
        server = {(r["table_name"], r["column_name"], r["privilege_type"]) for r in cols
                  if r["grantee"] == "aiswire_server"}
        self.assertIn(("stream_keys", "revoked_at", "UPDATE"), server)
        self.assertEqual({c for t, c, p in server if (t, p) == ("stream_keys", "UPDATE")},
                         {"revoked_at", "last_seen_at", "reminded_at"}, "a key's hash and limits never change")
        self.assertFalse({t for t, _, _ in server} - {"stations", "station_minutes", "stream_keys", "key_usage",
                                                     "station_hours", "station_days", "station_acceptances",
                                                     "stripe_subscriptions", "host_invites", "key_invites", "waitlist"})
        self.assertEqual({(c, pv) for tb, c, pv in server if tb == "waitlist"},
                         {("note", "UPDATE"), ("noted_at", "UPDATE")}, "the server writes only its note on a request")
        self.assertNotIn(("stripe_subscriptions", "id", "UPDATE"), server, "a subscription's id never changes")
        for c in ("use_kind", "free_until", "country", "screened_at"):
            self.assertIn(("stream_keys", c, "INSERT"), server)
            self.assertNotIn(("stream_keys", c, "UPDATE"), server, f"a key's {c} is set at issue only")
        self.assertIn(("stations", "lat", "UPDATE"), server)
        self.assertFalse({c for tb, c, pv in server if tb == "station_acceptances" and pv == "UPDATE"},
                         "an acceptance is never changed")
        self.assertFalse({c for tb, c, pv in server if tb == "host_applications"}, "the server only reads applications")
        self.assertIn(("station_acceptances", "application_id", "INSERT"), server)
        self.assertIn(("stream_keys", "terms_version", "INSERT"), server)
        self.assertIn(("stations", "token_hash", "UPDATE"), server, "a host's welcome link sets the station's token")
        self.assertEqual({(c, pv) for tb, c, pv in server if tb == "host_invites"},
                         {*((c, "INSERT") for c in ("application_id", "station_id", "token_hash", "country",
                                                    "screened_at", "expires_at")),
                          *((c, "UPDATE") for c in ("expires_at", "used_at", "key_id"))},
                         "a link's hash, station and screening never change")
        self.assertEqual({(c, pv) for tb, c, pv in server if tb == "key_invites"},
                         {*((c, "INSERT") for c in ("waitlist_id", "token_hash", "use_kind", "country", "screened_at",
                                                    "screen_note", "expires_at")),
                          *((c, "UPDATE") for c in ("expires_at", "used_at", "key_id"))},
                         "a key link's hash, use and screening never change")
        for role in ("anon", "authenticated", "aiswire_server"):
            for table in TABLES:
                for priv in ("DELETE", "TRUNCATE"):
                    self.assertFalse(await self.con.fetchval("select has_table_privilege($1, $2, $3)",
                                                             role, table, priv), (role, table, priv))
        rls = await self.con.fetch("select relname, relrowsecurity from pg_class "
                                   "where relnamespace = 'public'::regnamespace and relkind = 'r'")
        self.assertTrue(all(r["relrowsecurity"] for r in rls))
        login = await self.con.fetchval("select rolcanlogin from pg_roles where rolname = 'aiswire_server'")
        self.assertTrue(login, "the test gave it LOGIN, as the operator does by hand")

    async def test_anon_in_practice(self):
        import asyncpg
        async with self.con.transaction():
            await self.con.execute("set local role anon")
            await self.con.execute("insert into public.waitlist (email, port, plan, can_host) "
                                   "values ('someone@example.org', 'Charleston', 'personal', false)")
        async with self.con.transaction():
            await self.con.execute("set local role anon")
            await self.con.execute("insert into public.host_applications (name, email, harbor, town, terms_version, "
                                   "stream_use, range_shown) values ('Ana', 'ana@example.org', 'Shem Creek', "
                                   "'Mount Pleasant, SC', '1', true, false)")
        for bad in ("stream_use, range_shown) values ('Ana', 'ana@example.org', 'x', 'y', '1', false, false)",
                    "stream_use, range_shown) values ('Ana', 'ANA@example.org', 'x', 'y', '1', true, false)"):
            with self.subTest(bad=bad), self.assertRaises(asyncpg.CheckViolationError):
                async with self.con.transaction():
                    await self.con.execute("set local role anon")
                    await self.con.execute("insert into public.host_applications (name, email, harbor, town, "
                                           "terms_version, " + bad)
        for sql in ("select count(*) from public.host_applications", "update public.host_applications set town = 'x'",
                    "select count(*) from public.waitlist", "select count(*) from public.stream_keys",
                    "insert into public.stations (name, token_hash) values ('x', repeat('a', 64))",
                    "update public.waitlist set port = 'x'", "delete from public.waitlist"):
            with self.subTest(sql=sql):
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    async with self.con.transaction():
                        await self.con.execute("set local role anon")
                        await self.con.execute(sql)
        with self.assertRaises(asyncpg.InsufficientPrivilegeError):
            async with self.con.transaction():
                await self.con.execute("set local role anon")
                await self.con.execute("insert into public.waitlist (email, port, plan, can_host, created_at) "
                                       "values ('other@example.org', 'x', 'personal', false, now())")
        with self.assertRaises(asyncpg.CheckViolationError):
            async with self.con.transaction():
                await self.con.execute("set local role anon")
                await self.con.execute("insert into public.waitlist (email, port, plan, can_host) "
                                       "values ('UPPER@example.org', 'x', 'personal', false)")

    async def test_server_role_in_practice(self):
        import asyncpg
        await self.con.execute("insert into public.stream_keys (key_hash, label) values (repeat('b', 64), 'k')")
        for sql in ("delete from public.stream_keys", "delete from public.waitlist",
                    "update public.waitlist set email = 'x'", "update public.host_applications set town = 'x'", "delete from public.host_applications",
                    "update public.stream_keys set key_hash = repeat('c', 64)", "truncate public.key_usage",
                    "select count(*) from pg_catalog.pg_authid"):
            with self.subTest(sql=sql):
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    async with self.con.transaction():
                        await self.con.execute("set local role aiswire_server")
                        await self.con.execute(sql)
        async with self.con.transaction():
            await self.con.execute("set local role aiswire_server")
            await self.con.execute("update public.stream_keys set revoked_at = now() where label = 'k'")


if __name__ == "__main__":
    unittest.main()
