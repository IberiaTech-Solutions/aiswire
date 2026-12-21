# SPDX-License-Identifier: AGPL-3.0-or-later
"""GET /v1/key (aiswire/key_status.py): a key's status for its holder, over real HTTP against the in-process database.
The key is read only from the Authorization header, the answer never names who holds the key, a revoked key is refused
even inside the key cache's minute, only aiswire.com's pages may read the answer, and the key never reaches the log."""
from __future__ import annotations

import contextlib
import io
import unittest
from datetime import datetime, timedelta, timezone

import aiohttp

from aiswire import billing
from aiswire import key_status as ks
from aiswire import protocol as p
from aiswire import server as srv
from aiswire.db import NewKey
from aiswire.keys import key_hash, new_key
from tests.fake_db import FlakyDatabase, MemoryDatabase
from tests.util import free_port

PORTAL = "https://billing.stripe.com/p/login/test_portal"


def key_for(use_kind: str | None, *, free_days: float | None = None, email="holder@example.org", **kw):
    key = new_key()
    t = datetime.now(timezone.utc)
    args = dict(key_hash=key_hash(key), label="Operator's private note", email=email, name="Private Name",
                max_connections=2, per_ip_connections=None, max_session_seconds=None, connects_per_ip_per_hour=None,
                demo=False, use_kind=use_kind, terms_version="2")
    if use_kind is not None:
        args.update(country="US", screened_at=t)
    if use_kind == "commercial":
        args["free_until"] = t + timedelta(days=30 if free_days is None else free_days)
    args.update(kw)
    return key, NewKey(**args)


class Pure(unittest.TestCase):
    def test_bearer(self):
        self.assertEqual(ks.bearer("Bearer aw_abc"), "aw_abc")
        self.assertEqual(ks.bearer("bearer   aw_abc  "), "aw_abc")
        for bad in (None, "", "aw_abc", "Basic aw_abc", "Bearer", "Bearer a b", "Bearer " + "x" * 201):
            self.assertIsNone(ks.bearer(bad), bad)

    def test_cors(self):
        self.assertEqual(ks.cors("https://aiswire.com")["Access-Control-Allow-Origin"], "https://aiswire.com")
        self.assertEqual(ks.cors("https://www.aiswire.com")["Access-Control-Allow-Origin"], "https://www.aiswire.com")
        for other in (None, "https://evil.example", "http://aiswire.com", "https://aiswire.com.evil.example"):
            h = ks.cors(other, preflight=True)
            self.assertNotIn("Access-Control-Allow-Origin", h, other)
            self.assertNotIn("Access-Control-Allow-Headers", h, other)
        pre = ks.cors("https://aiswire.com", preflight=True)
        self.assertEqual(pre["Access-Control-Allow-Headers"], "Authorization")


class Running(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = FlakyDatabase(MemoryDatabase())
        self.server = srv.StreamServer(self.db, trust_client_ip_header=True,
                                       links=billing.Links(base="https://stream.example", portal=PORTAL))
        self.port = free_port()
        self.out = io.StringIO()
        self._out = contextlib.redirect_stdout(self.out)
        self._out.__enter__()
        await self.server.start(self.port, host="127.0.0.1")
        self.url = f"http://127.0.0.1:{self.port}{ks.KEY_STATUS_PATH}"
        self.http = aiohttp.ClientSession()
        self.n = 0

    async def asyncTearDown(self):
        await self.http.close()
        await self.server.stop()
        self._out.__exit__(None, None, None)

    async def ask(self, key: str | None = None, *, origin: str | None = None, address: str | None = None,
                  params: dict | None = None, raw_auth: str | None = None):
        self.n += 1
        headers = {"Fly-Client-IP": address or f"198.51.100.{self.n % 250}"}
        if key is not None:
            headers["Authorization"] = f"Bearer {key}"
        if raw_auth is not None:
            headers["Authorization"] = raw_auth
        if origin is not None:
            headers["Origin"] = origin
        async with self.http.get(self.url, headers=headers, params=params) as r:
            return r.status, await r.json(), r.headers

    async def test_personal_key(self):
        key, nk = key_for("personal")
        kid = await self.db.key_issue(nk)
        hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        await self.db.key_usage_add([(kid, hour, 2, 30)])
        self.server.hub.by_key[kid] = {object()}   # one connection open now
        status, body, headers = await self.ask(key)
        self.assertEqual(status, 200)
        self.assertEqual((body["state"], body["use"], body["plan"], body["free_until"], body["terms_version"]),
                         ("active", "personal", None, None, "2"))
        self.assertEqual(body["connections"]["allowed"], 2)
        self.assertEqual(body["connections"]["open_now"], 1)
        self.assertEqual((body["usage"]["connections_24h"], body["usage"]["messages_24h"]), (2, 30))
        self.assertEqual(body["links"], {}, "nothing to subscribe to, no subscription to manage")
        text = str(body)
        for private in ("holder@example.org", "Private Name", "private note", key):
            self.assertNotIn(private, text, "never who holds it, and never the key")
        self.assertEqual(headers["Cache-Control"], "no-store")

    async def test_commercial_free_lapsed_and_subscribed(self):
        key, nk = key_for("commercial")
        kid = await self.db.key_issue(nk)
        status, body, _ = await self.ask(key)
        self.assertEqual((status, body["state"], body["use"]), (200, "active", "commercial"))
        self.assertIsNotNone(body["free_until"])
        self.assertEqual(set(body["links"]["subscribe"]), {"port", "coast"})
        self.assertIn(kid, body["links"]["subscribe"]["port"], "the link names the key's id")
        self.assertNotIn(key, str(body), "never the key")
        # Lapsed: the stream refuses it, but its holder can still see why, and where to subscribe.
        lapsed_key, lapsed = key_for("commercial", free_days=-1, email="late@example.org")
        await self.db.key_issue(lapsed)
        status, body, _ = await self.ask(lapsed_key)
        self.assertEqual((status, body["state"]), (200, "lapsed"))
        self.assertIn("subscribe", body["links"])
        # A trial started at checkout: the plan is in force, its connections apply, the portal replaces checkout.
        end = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=41)
        await self.db.subscription_link("sub_T1", "cus_T1", "holder@example.org", kid)
        await self.db.subscription_status("sub_T1", "cus_T1", "coast", "trialing", end, datetime.now(timezone.utc))
        status, body, _ = await self.ask(key)
        self.assertEqual(status, 200)
        self.assertEqual(body["plan"], {"name": "coast", "status": "trialing", "in_force": True,
                                        "period_end": end.isoformat().replace("+00:00", "Z")})
        self.assertEqual(body["connections"]["allowed"], 10)
        self.assertEqual(body["links"], {"manage": PORTAL})

    async def test_refusals(self):
        status, body, headers = await self.ask()
        self.assertEqual((status, body["error"]), (401, ks.ERR_NO_KEY))
        self.assertEqual(headers["WWW-Authenticate"], "Bearer")
        key, nk = key_for("personal")
        kid = await self.db.key_issue(nk)
        status, body, _ = await self.ask(params={"key": key})
        self.assertEqual(status, 401, "a key in the URL is never read")
        for auth in (key, f"Basic {key}", "Bearer "):
            self.assertEqual((await self.ask(raw_auth=auth))[0], 401, auth)
        status, body, _ = await self.ask(new_key())
        self.assertEqual((status, body["error"]), (401, p.ERR_KEY))
        self.assertEqual((await self.ask(key))[0], 200)   # now cached as a good key
        await self.db.key_revoke(kid)
        status, body, _ = await self.ask(key)
        self.assertEqual((status, body["error"]), (401, p.ERR_KEY), "revoked, though the cache still has it")
        # The database away: a key never seen can't be checked; a key seen can't be read either.
        other_key, other = key_for("personal", email="other@example.org")
        await self.db.key_issue(other)
        self.assertEqual((await self.ask(other_key))[0], 200)
        self.db.down = True
        for k in (new_key(), other_key):
            status, body, _ = await self.ask(k)
            self.assertEqual((status, body["error"]), (503, p.ERR_KEY_UNVERIFIED))
        self.db.down = False

    async def test_origins(self):
        key, nk = key_for("personal")
        await self.db.key_issue(nk)
        _, _, headers = await self.ask(key, origin="https://aiswire.com")
        self.assertEqual(headers["Access-Control-Allow-Origin"], "https://aiswire.com")
        _, _, headers = await self.ask(key, origin="https://evil.example")
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        async with self.http.options(self.url, headers={"Origin": "https://aiswire.com",
                                                        "Access-Control-Request-Method": "GET",
                                                        "Access-Control-Request-Headers": "authorization"}) as r:
            self.assertEqual(r.status, 204)
            self.assertEqual(r.headers["Access-Control-Allow-Headers"], "Authorization")
            self.assertEqual(r.headers["Access-Control-Allow-Origin"], "https://aiswire.com")
        _, _, headers = await self.ask(origin="https://aiswire.com")   # a refusal is readable by the page too
        self.assertEqual(headers["Access-Control-Allow-Origin"], "https://aiswire.com")

    async def test_per_address_limit_and_log(self):
        key, nk = key_for("personal")
        kid = await self.db.key_issue(nk)
        for _ in range(ks.PER_MINUTE):
            self.assertEqual((await self.ask(key, address="203.0.113.9"))[0], 200)
        status, body, headers = await self.ask(key, address="203.0.113.9")
        self.assertEqual((status, body["error"], headers["Retry-After"]), (429, ks.ERR_TOO_OFTEN, "60"))
        self.assertEqual((await self.ask(key, address="203.0.113.10"))[0], 200, "another address is not held back")
        logged = self.out.getvalue()
        self.assertIn(f'"event":"key_status","key":"{kid}"', logged)
        self.assertNotIn(key, logged, "the key never reaches the log")
        self.assertNotIn("203.0.113.9", logged, "nor the client's address")


if __name__ == "__main__":
    unittest.main()
