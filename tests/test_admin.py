# SPDX-License-Identifier: AGPL-3.0-or-later
"""The admin page (aiswire/admin.py) on the real server, over HTTP on 127.0.0.1: off without a password hash, login,
the session cookie's flags, CSRF and Origin checks, the login rate limit, a key shown once and stored only as its hash,
revoke closing live sockets, a station's token and AIS-catcher line shown once, the switches, the waitlist, logout,
and nothing secret in the logs. Every password, secret, key and token is made at runtime."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import html
import json
import os
import re
import unittest
from unittest import mock

import aiohttp
import websockets
from websockets.exceptions import ConnectionClosed

from datetime import datetime, timedelta, timezone

from aiswire import admin as adm
from aiswire import hosts
from aiswire import protocol as p
from aiswire import server as srv
from tests.fake_db import MemoryDatabase
from tests.util import Browser, free_port, test_password, test_secret


class PasswordHash(unittest.TestCase):
    def test_hash_and_verify(self):
        pw = test_password()
        h = adm.hash_password(pw, n=2 ** 14)
        self.assertRegex(h, r"^scrypt:16384:8:1:[A-Za-z0-9_-]{22}:[A-Za-z0-9_-]{43}$")
        self.assertNotIn(pw, h)
        self.assertTrue(adm.verify_password(pw, h))
        self.assertFalse(adm.verify_password(pw + "x", h))
        self.assertNotEqual(h, adm.hash_password(pw, n=2 ** 14), "salted")
        for bad in ("", "plain", "scrypt:1024:8:1:aa:bb", "bcrypt:16384:8:1:x:y", h.replace(":8:", ":x:")):
            with self.assertRaises(ValueError):
                adm.parse_password_hash(bad)

    def test_cli(self):
        pw = test_password()
        out = io.StringIO()
        with mock.patch("getpass.getpass", side_effect=[pw, pw]), contextlib.redirect_stdout(out):
            self.assertEqual(adm.hash_password_cli(), 0)
        printed = out.getvalue().strip()
        self.assertTrue(adm.verify_password(pw, printed))
        self.assertNotIn(pw, printed)
        with mock.patch("getpass.getpass", side_effect=[pw, pw + "x"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(adm.hash_password_cli(), 1)
        with mock.patch("getpass.getpass", side_effect=["short"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(adm.hash_password_cli(), 1)

    def test_env_both_or_neither(self):
        h = adm.hash_password(test_password(), n=2 ** 14)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(srv.admin_from_env())
        with mock.patch.dict(os.environ, {"ADMIN_PASSWORD_HASH": h}, clear=True):
            with self.assertRaises(ValueError):
                srv.admin_from_env()
        with mock.patch.dict(os.environ, {"ADMIN_PASSWORD_HASH": h, "ADMIN_SESSION_SECRET": "short"}, clear=True):
            with self.assertRaises(ValueError):
                srv.admin_from_env()
        secret = test_secret()
        with mock.patch.dict(os.environ, {"ADMIN_PASSWORD_HASH": h, "ADMIN_SESSION_SECRET": secret}, clear=True):
            cfg = srv.admin_from_env()
            self.assertNotIn(secret, repr(cfg))
            self.assertNotIn(h, repr(cfg))


class AdminOff(unittest.IsolatedAsyncioTestCase):
    async def test_no_hash_no_admin(self):
        server = srv.StreamServer(MemoryDatabase())
        port = free_port()
        with contextlib.redirect_stdout(io.StringIO()):
            await server.start(port, host="127.0.0.1")
            b = Browser(f"http://127.0.0.1:{port}")
            try:
                for path in ("/admin", "/admin/login", "/admin/keys"):
                    self.assertEqual((await b.get(path))[0], 404, path)
                self.assertEqual((await b.post("/admin/login", {"password": "x"}))[0], 404)
            finally:
                await b.close()
                await server.stop()


class AdminOn(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.password = test_password()
        self.secret = test_secret()
        self.db = MemoryDatabase()
        self.server = srv.StreamServer(self.db, admin=srv.AdminConfig(adm.hash_password(self.password, n=2 ** 14),
                                                                      self.secret),
                                       trust_client_ip_header=True)
        self.port = free_port()
        self.out = io.StringIO()
        self._redirect = contextlib.redirect_stdout(self.out)
        self._redirect.__enter__()
        await self.server.start(self.port, host="127.0.0.1")
        self.base = f"http://127.0.0.1:{self.port}"
        self.browsers: list[Browser] = []

    def browser(self, ip: str = "198.51.100.7") -> Browser:
        b = Browser(self.base, {"Fly-Client-IP": ip})
        self.browsers.append(b)
        return b

    async def asyncTearDown(self):
        for b in self.browsers:
            await b.close()
        await self.server.stop()
        self._redirect.__exit__(None, None, None)
        logs = self.out.getvalue()
        for secret in [self.password, self.secret, *getattr(self, "secrets_seen", [])]:
            self.assertNotIn(secret, logs, "never logged")

    async def test_login_session_and_csrf(self):
        b = self.browser()
        status, _, headers = await b.get("/admin/keys")
        self.assertEqual((status, headers["Location"]), (303, "/admin/login"), "no session: to the login page")
        status, page, headers = await b.get("/admin/login")
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("<script", page.lower())

        self.assertEqual((await b.post("/admin/login", {"password": self.password}))[0], 403, "no CSRF token")
        _, page, _ = await b.get("/admin/login")
        status, _, _ = await b.post("/admin/login", {"csrf": b.csrf(page), "password": self.password},
                                    headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403, "another site's Origin")
        self.assertNotEqual(adm.SECURITY_HEADERS["Referrer-Policy"], "no-referrer",
                            "no-referrer makes browsers send Origin: null on form posts, which the check refuses")
        self.assertEqual(await b.login(self.password + "x"), 401)
        self.assertEqual(await b.login(self.password), 303)
        cookie = [c for c in b.set_cookies if c.startswith(adm.SESSION_COOKIE + "=")][-1]
        for flag in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/admin"):
            self.assertIn(flag.lower(), cookie.lower(), flag)
        self.secrets_seen = [b.cookies[adm.SESSION_COOKIE]]

        status, page, _ = await b.get("/admin/keys")
        self.assertEqual(status, 200)
        token = b.csrf(page)
        self.assertEqual((await b.post("/admin/keys", {"label": "No token"}))[0], 403)
        self.assertEqual((await b.post("/admin/keys", {"label": "Wrong", "csrf": "0" * 64}))[0], 403)
        self.assertEqual((await b.post("/admin/keys", {"label": "Cross", "csrf": token},
                                       headers={"Origin": "https://evil.example"}))[0], 403)
        self.assertEqual(self.db.keys, {}, "nothing issued by a refused form")

        # A forged or stale cookie is no session.
        forged = self.browser()
        issued, nonce, sig = b.cookies[adm.SESSION_COOKIE].split(".")
        forged.cookies[adm.SESSION_COOKIE] = f"{issued}.{nonce}.{'0' * 64}"
        self.assertEqual((await forged.get("/admin/keys"))[0], 303)
        self.server.admin.clock = lambda: float(issued) + adm.SESSION_S + 1
        self.assertEqual((await b.get("/admin/keys"))[0], 303, "expired")
        self.server.admin.clock = lambda: float(issued) + 10

        # Logout ends the session on this server, even if the cookie is replayed.
        saved = dict(b.cookies)
        status, _, _ = await b.post("/admin/logout", {"csrf": token})
        self.assertEqual(status, 303)
        self.assertNotIn(adm.SESSION_COOKIE, b.cookies)
        b.cookies = saved
        self.assertEqual((await b.get("/admin/keys"))[0], 303, "a logged-out cookie no longer works")

    async def test_login_rate_limit(self):
        b = self.browser("203.0.113.5")
        for _ in range(adm.LOGIN_MAX_FAILS):
            self.assertEqual(await b.login("wrong-" + test_password()), 401)
        self.assertEqual(await b.login(self.password), 429, "limited: even the right password waits")
        other = self.browser("203.0.113.6")
        self.assertEqual(await other.login(self.password), 303, "another address is not held back")
        self.server.admin.limiter.clock = lambda: 10 ** 12
        self.assertEqual(await b.login(self.password), 303, "after the window")

    async def test_known_browser_never_locked_out(self):
        """Failed logins from many addresses together lock out new browsers for the window, never one that has
        logged in here before (its signed device cookie); its own address's limit still holds. No address is
        logged (Dec 21, 2026 security audit)."""
        mine = self.browser("192.0.2.10")
        self.assertEqual(await mine.login(self.password), 303)
        self.assertIn(adm.DEVICE_COOKIE, mine.cookies)
        _, page, _ = await mine.get("/admin/keys")
        await mine.post("/admin/logout", {"csrf": mine.csrf(page)})
        self.assertIn(adm.DEVICE_COOKIE, mine.cookies, "kept after logging out")

        lim = self.server.admin.limiter
        for i in range(adm.LOGIN_MAX_FAILS_ALL):
            lim.failed(f"203.0.113.{i}")
        stranger = self.browser("198.51.100.200")
        self.assertEqual(await stranger.login(self.password), 429, "a new browser waits out the window")
        self.assertEqual(await mine.login(self.password), 303, "the operator's browser still gets in")

        forged = self.browser("198.51.100.201")
        forged.cookies[adm.DEVICE_COOKIE] = mine.cookies[adm.DEVICE_COOKIE][:-2] + "xx"
        self.assertEqual(await forged.login(self.password), 429, "a forged device cookie counts for nothing")

        _, page, _ = await mine.get("/admin/keys")
        await mine.post("/admin/logout", {"csrf": mine.csrf(page)})
        for _ in range(adm.LOGIN_MAX_FAILS):
            self.assertEqual(await mine.login("wrong-" + test_password()), 401)
        self.assertEqual(await mine.login(self.password), 429, "its own address's limit still holds")

        logs = self.out.getvalue()
        self.assertIn("admin_login", logs)
        for addr in ("192.0.2.10", "198.51.100.200", "198.51.100.201", "203.0.113."):
            self.assertNotIn(addr, logs, "no client address in the logs")

    async def test_limits_take_ascii_digits_only(self):
        b = self.browser()
        await b.login(self.password)
        _, page, _ = await b.get("/admin/keys")
        status, page, _ = await b.post("/admin/keys", {"csrf": b.csrf(page), "label": "Odd", "max_connections": "\u00b2"})
        self.assertEqual(status, 400, "a superscript two is a digit to str.isdigit, not to int()")
        self.assertIn("a whole number", page)
        self.assertEqual(self.db.keys, {})

    async def test_key_shown_once_hash_stored_and_revoke_closes_sockets(self):
        b = self.browser()
        self.assertEqual(await b.login(self.password), 303)
        _, page, _ = await b.get("/admin/keys")
        status, page, _ = await b.post("/admin/keys", {"csrf": b.csrf(page), "label": "Ana's app",
                                                       "email": "Ana@Example.org", "name": "  Ana   Example ",
                                                       "port": "Charleston Harbor", "max_connections": "1",
                                                       "use_kind": "personal", "country": "us", "screened": "1"})
        self.assertEqual(status, 200)
        keys = re.findall(r"aw_[A-Za-z0-9_-]{43}", page)
        self.assertEqual(len(set(keys)), 1, "the key is on the page that made it")
        key = keys[0]
        self.secrets_seen = [key]
        [stored] = self.db.keys.values()
        self.assertEqual(stored.new.key_hash, hashlib.sha256(key.encode()).hexdigest(), "only the hash is stored")
        self.assertNotIn(key, repr(self.db.keys) + repr(self.db.calls), "never the key itself")
        self.assertEqual((stored.new.label, stored.new.email, stored.new.max_connections), ("Ana's app",
                                                                                             "ana@example.org", 1))
        self.assertEqual((stored.new.name, stored.new.port), ("Ana Example", "Charleston Harbor"))
        self.assertEqual((stored.new.use_kind, stored.new.country, stored.new.free_until), ("personal", "US", None))
        self.assertIsNotNone(stored.new.screened_at, "the OFAC search is recorded with the key")
        _, listing, _ = await b.get("/admin/keys")
        self.assertNotIn(key, listing, "never shown again")
        self.assertIn("data in 0 of the last 168 hours", listing)
        self.assertNotIn("Looks like a service", listing, "a quiet personal key isn't flagged")
        from datetime import datetime, timedelta, timezone
        h = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        await self.db.key_usage_add([(stored.id, h - timedelta(hours=i), 1, 50) for i in range(140)])
        _, listing, _ = await b.get("/admin/keys")
        self.assertIn("Looks like a service: a personal key with data in 140 of 168 hours", listing,
                      "a personal key that runs around the clock is flagged for the operator to ask")
        self.assertIn("Ana&#x27;s app", listing, "escaped")

        # A bad limit is refused, nothing issued.
        status, page, _ = await b.post("/admin/keys", {"csrf": b.csrf(listing), "label": "x",
                                                       "max_session_seconds": "5"})
        self.assertEqual(status, 400)
        self.assertEqual(len(self.db.keys), 1)

        # The key works; revoked on /admin, its open socket closes at once with AISStream's error.
        url = f"ws://127.0.0.1:{self.port}{p.STREAM_PATH}"
        async with websockets.connect(url) as ws:
            await ws.send(json.dumps({"APIKey": key, "BoundingBoxes": [[[32.5, -80.2], [33.0, -79.5]]]}))
            for _ in range(100):
                if self.server.hub.subscribers:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(len(self.server.hub.subscribers), 1)
            kid = stored.id
            status, confirm, _ = await b.get(f"/admin/keys/{kid}/revoke")
            self.assertEqual(status, 200)
            self.assertIn("cannot be undone", confirm)
            status, _, _ = await b.post(f"/admin/keys/{kid}/revoke", {"csrf": b.csrf(confirm)})
            self.assertEqual(status, 303, "no confirm field: back to the confirm page")
            self.assertIsNone(stored.revoked_at)
            status, _, _ = await b.post(f"/admin/keys/{kid}/revoke", {"csrf": b.csrf(confirm), "confirm": "yes"})
            self.assertEqual(status, 303)
            self.assertIsNotNone(stored.revoked_at, "revoked by an update; the row stays")
            self.assertEqual(json.loads(await asyncio.wait_for(ws.recv(), 3)), {"error": p.ERR_KEY})
            with self.assertRaises(ConnectionClosed):
                await asyncio.wait_for(ws.recv(), 3)
        async with websockets.connect(url) as ws:
            await ws.send(json.dumps({"APIKey": key, "BoundingBoxes": [[[32.5, -80.2], [33.0, -79.5]]]}))
            self.assertEqual(json.loads(await asyncio.wait_for(ws.recv(), 3)), {"error": p.ERR_KEY},
                             "and it never connects again (no stale cache)")
        self.assertEqual((await b.get("/admin/keys/not-a-uuid/revoke"))[0], 404)

    async def test_demo_key_limits(self):
        b = self.browser()
        await b.login(self.password)
        _, page, _ = await b.get("/admin/keys")
        status, page, _ = await b.post("/admin/keys", {"csrf": b.csrf(page), "label": "Public demo", "demo": "1",
                                                       "max_session_seconds": "300"})
        self.assertEqual(status, 200)
        self.secrets_seen = re.findall(r"aw_[A-Za-z0-9_-]{43}", page)
        [stored] = self.db.keys.values()
        n = stored.new
        self.assertEqual((n.demo, n.max_connections, n.per_ip_connections, n.max_session_seconds,
                          n.connects_per_ip_per_hour),
                         (True, adm.DEMO_LIMITS["max_connections"], adm.DEMO_LIMITS["per_ip_connections"], 300,
                          adm.DEMO_LIMITS["connects_per_ip_per_hour"]), "blank limits take the demo's; given ones stay")
        from aiswire.terms import INTERIM_NOTICE, TERMS_VERSION
        self.assertEqual(n.terms_version, TERMS_VERSION, "the key's record stores the terms version shown at issue")
        self.assertIn(html.escape(INTERIM_NOTICE, quote=True), page, "the notice to send, shown at issue")
        self.assertIn("aiswire.com/terms", INTERIM_NOTICE)
        _, listing, _ = await b.get("/admin/keys")
        self.assertIn(f"version {TERMS_VERSION}", listing)

    async def test_stations_and_waitlist(self):
        b = self.browser()
        await b.login(self.password)
        _, page, _ = await b.get("/admin/stations")
        status, page, _ = await b.post("/admin/stations", {"csrf": b.csrf(page), "name": "Charleston One",
                                                           "area": "Charleston Harbor"},
                                       headers={"Host": "aiswire.example"})
        self.assertEqual(status, 200)
        m = re.search(r"-H https://(st_[A-Za-z0-9_-]{43})@aiswire\.example/v1/station gzip on interval 15 "
                      r"response off", page)
        self.assertIsNotNone(m, "the exact AIS-catcher line, with the token")
        token = m.group(1)
        self.secrets_seen = [token]
        [st] = self.db.stations_.values()
        self.assertEqual(st.token_hash, hashlib.sha256(token.encode()).hexdigest())
        self.assertFalse(st.stream_on, "a new station starts with the stream off")
        self.assertIn(st.token_hash, self.server.intake.by_hash, "the intake knows it at once")
        _, listing, _ = await b.get("/admin/stations")
        self.assertNotIn(token, listing)
        csrf = b.csrf(listing)
        status, _, _ = await b.post("/admin/stations", {"csrf": csrf, "name": "Charleston One"})
        self.assertEqual(status, 400, "names are unique")
        status, _, _ = await b.post(f"/admin/stations/{st.id}", {"csrf": csrf, "stream_on": "on"})
        self.assertEqual(status, 400, "stream on only once an acceptance with the stream use is recorded")
        self.assertFalse(st.stream_on)
        accepted = {"csrf": csrf, "station": st.id, "accepted_by": "A Host", "email": "Host@Example.org",
                    "accepted_at": "2026-12-20T21:15", "terms_version": "2", "stream_use": "no",
                    "range_shown": "no"}
        for bad in ({"station": "nope"}, {"accepted_by": ""}, {"email": "not-an-address"}, {"terms_version": ""},
                    {"stream_use": ""}, {"range_shown": ""}, {"accepted_at": "yesterday"}, {"accepted_at": "2099-01-01T00:00"},
                    {"accepted_at": "0001-01-01T00:00"}):
            status, _, _ = await b.post("/admin/acceptances", {**accepted, **bad})
            self.assertEqual(status, 400, bad)
        self.assertEqual(st.acceptances, [])
        status, _, _ = await b.post("/admin/acceptances", accepted)
        self.assertEqual(status, 303)
        self.assertEqual((st.acceptances[-1].stream_use, st.acceptances[-1].email,
                          st.acceptances[-1].accepted_at.timestamp()), (False, "host@example.org", 1797819300.0),
                         "read as Eastern time")
        self.assertFalse(st.acceptances[-1].range_shown, "the range tick is recorded on its own")
        status, _, _ = await b.post(f"/admin/stations/{st.id}", {"csrf": csrf, "stream_on": "on"})
        self.assertEqual(status, 400, "an acceptance without the stream use is not enough")
        await b.post("/admin/acceptances", {**accepted, "stream_use": "yes"})
        status, _, _ = await b.post(f"/admin/stations/{st.id}", {"csrf": csrf, "stream_on": "on"})
        self.assertEqual(status, 303)
        self.assertTrue(st.stream_on)
        self.assertTrue(self.server.intake.by_hash[st.token_hash].stream_on, "the intake follows at once")
        await b.post("/admin/acceptances", {**accepted, "stream_use": "no"})
        self.assertFalse(self.server.intake.by_hash[st.token_hash].stream_on,
                         "a switch off, recorded, stops the stream at once though the switch stays on")
        self.assertEqual(len(st.acceptances), 3, "every record is kept")
        await b.post("/admin/acceptances", {**accepted, "stream_use": "yes"})
        await b.post(f"/admin/stations/{st.id}", {"csrf": csrf, "active": "off"})
        self.assertFalse(self.server.intake.by_hash[st.token_hash].active)

        # The station's point: private, both numbers or neither, the server's copy follows at once.
        for bad in ({"lat": "32.77", "lon": ""}, {"lat": "north", "lon": "-79.93"}, {"lat": "95", "lon": "-79.93"}):
            status, _, _ = await b.post(f"/admin/stations/{st.id}/point", {"csrf": csrf, **bad})
            self.assertEqual(status, 400, bad)
        self.assertIsNone(st.lat)
        status, _, _ = await b.post(f"/admin/stations/{st.id}/point", {"csrf": csrf, "lat": "32.7765",
                                                                         "lon": "-79.9311"})
        self.assertEqual(status, 303)
        self.assertEqual((st.lat, st.lon), (32.7765, -79.9311))
        self.assertEqual(self.server.places["Charleston One"].lat, 32.7765, "the server follows at once")
        await b.post(f"/admin/stations/{st.id}/point", {"csrf": csrf, "lat": "", "lon": ""})
        self.assertIsNone(st.lat, "both boxes empty clears it")

        await self.db.waitlist_insert("first@example.org", "Charleston", "personal", True, "<i>Ana</i>")
        await self.db.waitlist_insert("second@example.org", "<b>Savannah</b>", "commercial", False, None,
                                      "<b>shipco</b>.example")
        status, page, _ = await b.get("/admin/waitlist")
        self.assertEqual(status, 200)
        self.assertIn("<dt>Requests</dt><dd>2</dd>", page)
        self.assertIn("<dt>Willing to host</dt><dd>1</dd>", page)
        self.assertLess(page.index("second@example.org"), page.index("first@example.org"), "newest first")
        self.assertIn("&lt;b&gt;Savannah&lt;/b&gt;", page, "escaped")
        self.assertIn("&lt;i&gt;Ana&lt;/i&gt;", page, "the name, escaped")
        self.assertIn("&lt;b&gt;shipco&lt;/b&gt;.example", page, "the website or project, escaped")
        self.assertEqual(page.count('class="approve"'), 1, "no name, no approval")

        rid = next(r.id for r in self.db.waitlist_ if r.email == "first@example.org")
        csrf, path = b.csrf(page), f"/admin/waitlist/{rid}/note"
        row = lambda: next(r for r in self.db.waitlist_ if r.id == rid)
        self.assertEqual((await b.post(path, {"note": "x"}))[0], 403, "no CSRF token")
        self.assertEqual((await b.post(path, {"csrf": csrf, "note": "x" * 1001}))[0], 400)
        self.assertIsNone(row().note)
        self.assertEqual((await b.post(path, {"csrf": csrf, "note": " Wrote <b>first</b>\r\nPorto "}))[0], 303)
        self.assertEqual(row().note, "Wrote <b>first</b>\nPorto")
        _, page, _ = await b.get("/admin/waitlist")
        self.assertIn("Wrote &lt;b&gt;first&lt;/b&gt;", page, "the note, escaped")
        self.assertIn("Saved 20", page)
        self.assertEqual(page.count('class="approve"'), 1, "a note doesn't change what waits")
        self.assertEqual((await b.post(path, {"csrf": csrf, "note": " "}))[0], 303)
        self.assertEqual((row().note, row().noted_at), (None, None), "empty removes it")

    async def test_hosts_approve_from_the_application(self):
        """aiswire.com/host's applications on /admin → Hosts: Approve adds the station and records the acceptance from
        the application itself (its time, version and ticks, and its id), screens the host as any key holder, and
        sends a welcome link, never a secret: without Resend the link is shown once to send by hand. Once only."""
        b = self.browser()
        await b.login(self.password)
        first = await self.db.host_apply(name="Ana <b>Host</b>", email="ana@example.org", harbor="Shem Creek",
                                         town="Mount Pleasant, SC", location="<i>12 Pier Rd</i>", range_shown=True)
        second = await self.db.host_apply(name="Ben", email="ben@example.org", harbor="Cooper River",
                                          town="Charleston, SC", station_name="Cooper 1")
        status, page, _ = await b.get("/admin/hosts")
        self.assertEqual(status, 200)
        self.assertIn("Ana &lt;b&gt;Host&lt;/b&gt;", page, "escaped")
        self.assertIn("&lt;i&gt;12 Pier Rd&lt;/i&gt;", page, "the antenna's place, escaped, on /admin only")
        self.assertLess(page.index("ben@example.org"), page.index("ana@example.org"), "newest first")
        self.assertIn('value="Cooper 1"', page, "the name the host gave is the suggestion")
        self.assertIn("RESEND_API_KEY is unset", page)
        csrf = b.csrf(page)
        ok = {"csrf": csrf, "name": "Shem Creek 1", "area": "Shem Creek", "country": "us", "screened": "1"}
        self.assertEqual((await b.post(f"/admin/hosts/{first}", {**ok, "name": ""}))[0], 400)
        self.assertEqual((await b.post("/admin/hosts/999", ok))[0], 404)
        status, page, _ = await b.post(f"/admin/hosts/{first}", {**ok, "screened": ""})
        self.assertEqual(status, 400, "the OFAC search, as for any key")
        status, page, _ = await b.post(f"/admin/hosts/{first}", {**ok, "country": "IR"})
        self.assertEqual(status, 400, "a refused country")
        self.assertEqual(self.db.stations_, {})
        status, page, _ = await b.post(f"/admin/hosts/{first}", ok, headers={"Host": "aiswire.example"})
        self.assertEqual(status, 200)
        self.assertNotIn("st_", page, "no station line: the host's link makes it")
        self.assertIn("No email sent: RESEND_API_KEY is unset.", page)
        m = re.search(r"https://aiswire\.com/host/welcome#(hw_[A-Za-z0-9_-]{43})", page)
        self.assertIsNotNone(m, "the link, once, to send by hand")
        self.secrets_seen = [m.group(1)]
        [st] = self.db.stations_.values()
        self.assertEqual((st.name, st.area, st.stream_on), ("Shem Creek 1", "Shem Creek", False))
        [a] = st.acceptances
        [h] = [h for h in await self.db.host_applications() if h.id == first]
        self.assertEqual((a.accepted_by, a.email, a.terms_version, a.stream_use, a.range_shown, a.accepted_at),
                         (h.name, h.email, "1", True, True, h.created_at), "copied from the application, not typed")
        self.assertEqual((h.station, h.invite.country, h.invite.used_at), ("Shem Creek 1", "US", None))
        [inv] = self.db.invites
        self.assertEqual(inv["token_hash"], hashlib.sha256(m.group(1).encode()).hexdigest(), "only its hash")
        self.assertEqual(self.db.keys, {}, "no key until the link is used")
        status, page, _ = await b.post(f"/admin/hosts/{first}", {**ok, "name": "Shem Creek 2"})
        self.assertEqual(status, 400, "approved once")
        self.assertIn("Already approved, as Shem Creek 1.", page)
        self.assertEqual(len(self.db.stations_), 1)
        status, page, _ = await b.post(f"/admin/hosts/{second}", ok)
        self.assertEqual(status, 400, "names are unique")
        _, page, _ = await b.get("/admin/hosts")
        self.assertIn("Approved: <strong>Shem Creek 1</strong>. Welcome link sent", page)
        self.assertNotIn(m.group(1), page, "the link is never shown again")

    async def test_host_welcome_link(self):
        """The welcome email holds a link and nothing secret; the link, used once from aiswire.com, gives the station
        its token and issues the Host key; used, run out or unknown, it gives nothing; a new link ends the old."""
        sent = []

        async def mailer(email, idem):
            sent.append((email, idem))
            return "em_1"
        self.server.admin.mailer = mailer
        b = self.browser()
        await b.login(self.password)
        app = await self.db.host_apply(name="Ana Host", email="ana@example.org", harbor="Shem Creek",
                                       town="Mount Pleasant, SC", station_name="Shem 1")
        _, page, _ = await b.get("/admin/hosts")
        csrf = b.csrf(page)
        status, page, _ = await b.post(f"/admin/hosts/{app}", {"csrf": csrf, "name": "Shem 1", "area": "Shem Creek",
                                                               "country": "US", "screened": "1"})
        self.assertEqual(status, 200)
        self.assertIn("Welcome email sent to <strong>ana@example.org</strong>", page)
        self.assertNotIn("hw_", page, "the link went by email: not shown")
        [(email, idem)] = sent
        self.assertEqual((email.to, email.subject, idem), ("ana@example.org", "Your AISWire station is approved",
                                                           "host-invite-1"))
        token = re.search(r"https://aiswire\.com/host/welcome#(hw_[A-Za-z0-9_-]{43})", email.text).group(1)
        self.assertIn(f'href="https://aiswire.com/host/welcome#{token}"', email.html)
        self.assertIn("https://aiswire.com/email/logo.png", email.html)
        self.assertIn("Hi Ana,", email.text)
        for part in (email.html, email.text):
            self.assertNotIn("st_", part, "no station token in the email")
            self.assertNotIn("aw_", part, "no key in the email")

        session = aiohttp.ClientSession()
        try:
            async def reveal(tok, origin="https://aiswire.com", ip="203.0.113.9"):
                async with session.post(f"{self.base}/v1/host/reveal", json={"token": tok},
                                        headers={"Origin": origin, "Fly-Client-IP": ip}) as r:
                    return r.status, await r.json(), r.headers
            async with session.options(f"{self.base}/v1/host/reveal",
                                       headers={"Origin": "https://aiswire.com"}) as r:
                self.assertEqual(r.status, 204)
                self.assertEqual(r.headers["Access-Control-Allow-Origin"], "https://aiswire.com")
            self.assertEqual((await reveal("hw_short"))[0], 400)
            self.assertEqual((await reveal("hw_" + "A" * 43))[0], 404)
            status, body, headers = await reveal(token)
            self.assertEqual(status, 200, body)
            self.assertEqual(headers["Access-Control-Allow-Origin"], "https://aiswire.com")
            self.assertEqual(headers["Cache-Control"], "no-store")
            st_token = re.fullmatch(rf"-H https://(st_[A-Za-z0-9_-]{{43}})@127\.0\.0\.1:{self.port}/v1/station "
                                    r"gzip on interval 15 response off", body["line"]).group(1)
            key = body["key"]
            self.secrets_seen = [token, st_token, key]
            self.assertEqual((body["station"], body["area"]), ("Shem 1", "Shem Creek"))
            [st] = self.db.stations_.values()
            self.assertEqual(st.token_hash, hashlib.sha256(st_token.encode()).hexdigest(), "the station's new token")
            self.assertIn(st.token_hash, self.server.intake.by_hash, "the intake knows it at once")
            [k] = self.db.keys.values()
            n = k.new
            self.assertEqual(n.key_hash, hashlib.sha256(key.encode()).hexdigest())
            self.assertEqual((n.use_kind, n.max_connections, n.email, n.name, n.country, n.terms_version),
                             ("host", 2, "ana@example.org", "Ana Host", "US", adm.TERMS_VERSION))
            self.assertIsNotNone(n.screened_at)
            status, body, _ = await reveal(token)
            self.assertEqual(status, 410, "once")
            self.assertIn("already used", body["error"])
            self.assertNotIn("key", body)
            self.assertEqual(len(self.db.keys), 1)
            _, page, _ = await b.get("/admin/hosts")
            self.assertIn("Line and key revealed", page)
            self.assertEqual((await b.post(f"/admin/hosts/{app}/link", {"csrf": csrf}))[0], 400,
                             "no new link once the line and key are out")

            # A second host: the link runs out; a new link ends the old one and works.
            app2 = await self.db.host_apply(name="Ben", email="ben@example.org", harbor="Cooper River",
                                            town="Charleston, SC")
            await b.post(f"/admin/hosts/{app2}", {"csrf": csrf, "name": "Cooper 1", "area": "", "country": "US",
                                                  "screened": "1"})
            old = re.search(r"#(hw_[A-Za-z0-9_-]{43})", sent[-1][0].text).group(1)
            self.db.invites[-1]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
            status, body, _ = await reveal(old)
            self.assertEqual(status, 410)
            self.assertIn("ran out", body["error"])
            status, page, _ = await b.post(f"/admin/hosts/{app2}/link", {"csrf": csrf})
            self.assertEqual(status, 200)
            self.assertIn("the earlier one no longer works", page)
            new = re.search(r"#(hw_[A-Za-z0-9_-]{43})", sent[-1][0].text).group(1)
            self.assertNotEqual(new, old)
            self.assertEqual(sent[-1][1], "host-invite-3")
            status, body, headers = await reveal(new, origin="https://evil.example")
            self.assertEqual(status, 200, "a script can call it, but no other site's page can read the answer")
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.secrets_seen += [old, new, body["key"], body["line"]]
            for _ in range(12):
                status, _, _ = await reveal("hw_" + "B" * 43, ip="203.0.113.50")
            self.assertEqual(status, 429, "a limit per address")
        finally:
            await session.close()

    async def test_host_link_mail_fails(self):
        """Resend refusing the email: the link is shown once to send by hand, with Resend's reason."""
        async def mailer(email, idem):
            raise hosts.MailError("Resend answered 403: The aiswire.com domain is not verified")
        self.server.admin.mailer = mailer
        b = self.browser()
        await b.login(self.password)
        app = await self.db.host_apply(name="Ana", email="ana@example.org", harbor="H", town="T")
        _, page, _ = await b.get("/admin/hosts")
        status, page, _ = await b.post(f"/admin/hosts/{app}", {"csrf": b.csrf(page), "name": "H 1", "area": "H",
                                                               "country": "US", "screened": "1"})
        self.assertEqual(status, 200)
        self.assertIn("No email sent: Resend answered 403: The aiswire.com domain is not verified.", page)
        self.secrets_seen = re.findall(r"hw_[A-Za-z0-9_-]{43}", page)
        self.assertEqual(len(self.secrets_seen), 1)

if __name__ == "__main__":
    unittest.main()
