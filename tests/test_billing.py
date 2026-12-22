# SPDX-License-Identifier: AGPL-3.0-or-later
"""Charging (aiswire/plans.py, aiswire/billing.py; BUILD.md, "Charging"): Stripe's signature, the webhook against the
in-process database (events in any order), a commercial key lapsing at the end of its free period unless a plan is in
force, a plan raising connections, /admin's screen (the use, the country, the OFAC tick) and the checkout links it
hands out, the checkout route (a trial ending on the key's free_until, so subscribing early never charges early), and
POST /v1/stripe and GET /v1/subscribe on the running server."""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import time
import unittest
from datetime import datetime, timedelta, timezone

import aiohttp

from aiswire import admin as adm
from aiswire import billing, plans
from aiswire import protocol as p
from aiswire import server as srv
from aiswire.db import NewKey
from aiswire.keys import Keys, key_hash
from tests.fake_db import MemoryDatabase
from tests.util import Browser, free_port, test_password, test_secret

SECRET = "whsec_" + "t" * 32       # a test signing secret, made here
NOW = 1_800_000_000


def commercial(email="buyer@example.org", free_days=30, now=None) -> NewKey:
    t = datetime.fromtimestamp(now or time.time(), timezone.utc)
    return NewKey(key_hash=key_hash(f"aw_test_{email}_{free_days}"), label="Buyer", email=email, max_connections=2,
                  per_ip_connections=None, max_session_seconds=None, connects_per_ip_per_hour=None, demo=False,
                  use_kind="commercial", free_until=t + timedelta(days=free_days), country="US", screened_at=t)


def event(etype: str, obj: dict, created: int) -> bytes:
    return json.dumps({"id": f"evt_{created}", "type": etype, "created": created, "data": {"object": obj}}).encode()


def subscription(sub="sub_A1", status="active", lookup="aiswire_coast_monthly", end=None, legacy=False) -> dict:
    end = end if end is not None else int(time.time()) + 30 * 86400
    item = {"price": {"lookup_key": lookup}, **({} if legacy else {"current_period_end": end})}
    return {"id": sub, "object": "subscription", "customer": "cus_B1", "status": status,
            **({"current_period_end": end} if legacy else {}), "items": {"data": [item]}}


class Signature(unittest.TestCase):
    def test_verify(self):
        body = b'{"type":"x"}'
        billing.verify(body, billing.sign(body, SECRET, NOW), SECRET, NOW + 10)
        for header, now in ((billing.sign(body, SECRET, NOW), NOW + 301),          # too old
                            (billing.sign(body, "whsec_other", NOW), NOW),          # another secret
                            (billing.sign(body + b" ", SECRET, NOW), NOW),          # another body
                            ("v1=abc", NOW), ("", NOW)):
            with self.assertRaises(billing.BadSignature):
                billing.verify(body, header, SECRET, now)
        # Stripe may send two v1 signatures while a secret rolls: either one is enough.
        two = billing.sign(body, SECRET, NOW) + ",v1=" + "0" * 64
        billing.verify(body, two, SECRET, NOW)

    def test_links(self):
        got = billing.Links(base="https://stream.example").for_key("2b3c")
        self.assertEqual(got, {"port": "https://stream.example/v1/subscribe/port?key=2b3c",
                               "coast": "https://stream.example/v1/subscribe/coast?key=2b3c"})
        self.assertEqual(billing.Links().for_key("2b3c"), {})
        self.assertEqual(billing.Links.from_env({}).for_key("2b3c"), {}, "no API key, no links")
        on = billing.Links.from_env({billing.ENV_API_KEY: "rk_test_x"})
        self.assertTrue(on.for_key("2b3c")["port"].startswith("https://stream.aiswire.com/v1/subscribe/port?key="))
        with self.assertRaises(ValueError):
            billing.Links.from_env({billing.ENV_API_KEY: "rk_test_x", billing.ENV_PUBLIC_URL: "http://insecure.example"})

    def test_free_until_never_before_february(self):
        utc = timezone.utc
        self.assertEqual(plans.free_until(datetime(2026, 12, 23, 15, tzinfo=utc)), plans.FIRST_CHARGE)
        self.assertEqual(plans.FIRST_CHARGE, datetime(2027, 2, 1, 12, tzinfo=utc))
        for hours in range(-11, 12):   # February 1 in every time zone a buyer's Checkout could show it in
            self.assertEqual((plans.FIRST_CHARGE + timedelta(hours=hours)).date().isoformat(), "2027-02-01", hours)
        self.assertEqual(plans.free_until(datetime(2027, 1, 10, 9, tzinfo=utc)), datetime(2027, 2, 9, 9, tzinfo=utc))

    def test_trial_end(self):
        now = NOW
        at = lambda s: datetime.fromtimestamp(now + s, timezone.utc)
        self.assertEqual(billing.trial_end(at(20 * 86400), now), now + 20 * 86400, "the free period's end")
        self.assertEqual(billing.trial_end(at(3600), now), now + billing.MIN_TRIAL_S, "never sooner than Stripe allows")
        self.assertIsNone(billing.trial_end(at(-60), now), "lapsed: charged at checkout")
        self.assertIsNone(billing.trial_end(None, now))


class FakeStripe:
    """Stripe's API as the checkout route uses it: the price by lookup key, and Checkout Sessions."""

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    async def __call__(self, method, path, params):
        self.calls.append((method, path, dict(params)))
        if self.fail:
            raise RuntimeError("stripe 500")
        if path == "/prices":
            return {"data": [{"id": f"price_{dict(params)['lookup_keys[]']}"}]}
        return {"url": f"https://checkout.stripe.com/c/pay/cs_test_{len(self.calls)}"}


class CheckoutRoute(unittest.TestCase):
    def setUp(self):
        self.db = MemoryDatabase()
        self.stripe = FakeStripe()
        self.links = billing.Links(base="https://stream.example", portal="https://billing.stripe.com/p/login/test_p")
        self.checkout = billing.Checkout(self.db, self.stripe, self.links, clock=lambda: NOW)
        self.key = asyncio.run(self.db.key_issue(commercial(now=NOW, free_days=30)))

    def go(self, plan, key_id):
        return asyncio.run(self.checkout.handle(plan, key_id))

    def test_session_starts_billing_at_free_until(self):
        status, url = self.go("coast", self.key)
        self.assertEqual((status, url), (303, "https://checkout.stripe.com/c/pay/cs_test_2"))
        method, path, sent = self.stripe.calls[-1]
        self.assertEqual((method, path), ("POST", "/checkout/sessions"))
        self.assertEqual(sent["subscription_data[trial_end]"], str(NOW + 30 * 86400), "first charge on free_until")
        self.assertEqual(sent["line_items[0][price]"], "price_aiswire_coast_monthly")
        self.assertEqual((sent["mode"], sent["managed_payments[enabled]"]), ("subscription", "true"))
        self.assertEqual((sent["client_reference_id"], sent["customer_email"]), (self.key, "buyer@example.org"))
        self.go("coast", self.key)
        self.assertEqual(sum(1 for c in self.stripe.calls if c[1] == "/prices"), 1, "the price is looked up once")

    def test_lapsed_key_pays_at_checkout(self):
        k = asyncio.run(self.db.key_issue(commercial(email="late@example.org", now=NOW - 40 * 86400)))
        self.assertEqual(self.go("port", k)[0], 303)
        self.assertNotIn("subscription_data[trial_end]", self.stripe.calls[-1][2])

    def test_refusals(self):
        personal = asyncio.run(self.db.key_issue(NewKey(
            key_hash=key_hash("aw_p"), label="P", email="p@example.org", max_connections=1, per_ip_connections=None,
            max_session_seconds=None, connects_per_ip_per_hour=None, demo=False, use_kind="personal",
            country="US", screened_at=datetime.now(timezone.utc))))
        for plan, key_id, why in (("gold", self.key, "no such plan"), ("port", "nope", "not a key id"),
                                  ("port", "00000000-0000-4000-8000-000000000000", "no such key"),
                                  ("port", personal, "a personal key has no plan to buy")):
            self.assertEqual(self.go(plan, key_id)[0], 404, why)
        asyncio.run(self.db.key_revoke(self.key))
        self.assertEqual(self.go("port", self.key)[0], 404, "revoked")
        self.assertFalse(self.stripe.calls, "Stripe never asked")

    def test_paid_key_goes_to_the_portal(self):
        asyncio.run(self.db.subscription_link("sub_P1", "cus_P1", "buyer@example.org", self.key))
        asyncio.run(self.db.subscription_status("sub_P1", "cus_P1", "port", "trialing",
                                                datetime.now(timezone.utc) + timedelta(days=30),
                                                datetime.now(timezone.utc)))
        self.assertEqual(self.go("coast", self.key), (303, self.links.portal))

    def test_stripe_down(self):
        self.checkout.stripe = FakeStripe(fail=True)
        self.assertEqual(self.go("port", self.key)[0], 503)

    def test_unknown_key_not_asked_again_for_a_minute(self):
        t = [NOW]
        self.checkout.clock = lambda: t[0]
        nobody = "00000000-0000-4000-8000-000000000001"
        asked = lambda: sum(1 for c in self.db.calls if c[0] == "key_checkout")
        before = asked()
        for _ in range(5):
            self.assertEqual(self.go("port", nobody)[0], 404)
        self.assertEqual(asked() - before, 1, "one database read for a minute of the same unknown link")
        t[0] += billing.UNKNOWN_S
        self.assertEqual(self.go("port", nobody)[0], 404)
        self.assertEqual(asked() - before, 2, "asked again a minute on")
        self.assertEqual(self.go("coast", self.key)[0], 303, "a real key is never held back")


class WebhookAndKeys(unittest.TestCase):
    def setUp(self):
        self.db = MemoryDatabase()
        self.t = [float(time.time())]
        self.changed: list[str] = []
        self.hook = billing.Webhook(self.db, SECRET, key_changed=self.changed.append, clock=lambda: self.t[0])

    def post(self, body: bytes) -> tuple[int, dict]:
        return asyncio.run(self.hook.handle(body, billing.sign(body, SECRET, int(self.t[0]))))

    def test_checkout_then_status_in_any_order(self):
        kid = asyncio.run(self.db.key_issue(commercial()))
        now = int(self.t[0])
        # The status arrives first, then the checkout that names the key.
        self.assertEqual(self.post(event("customer.subscription.created", subscription(), now))[0], 200)
        self.assertIsNone(asyncio.run(self.db.key_lookup(key_hash("aw_test_buyer@example.org_30"))).plan)
        session = {"object": "checkout.session", "mode": "subscription", "subscription": "sub_A1",
                   "customer": "cus_B1", "client_reference_id": kid,
                   "customer_details": {"email": "Buyer@Example.org"}}
        self.assertEqual(self.post(event("checkout.session.completed", session, now + 1)), (200, {"ok": True}))
        self.assertEqual(self.changed, [kid], "the key's cached answer is dropped")
        row = asyncio.run(self.db.key_lookup(key_hash("aw_test_buyer@example.org_30")))
        self.assertEqual(row.plan, "coast")
        # An older event never undoes a newer one; a newer one does.
        self.post(event("customer.subscription.updated", subscription(status="canceled"), now - 5))
        self.assertEqual(asyncio.run(self.db.key_lookup(key_hash("aw_test_buyer@example.org_30"))).plan,
                         "coast")
        self.post(event("customer.subscription.deleted", subscription(status="canceled"), now + 5))
        self.assertIsNone(asyncio.run(self.db.key_lookup(key_hash("aw_test_buyer@example.org_30"))).plan)

    def test_refused_and_ignored(self):
        body = event("customer.subscription.updated", subscription(), int(self.t[0]))
        self.assertEqual(asyncio.run(self.hook.handle(body, "t=1,v1=00"))[0], 400)
        self.assertEqual(self.post(event("invoice.paid", {"id": "in_1"}, int(self.t[0])))[1], {"ignored": "invoice.paid"})
        self.assertEqual(self.post(event("customer.subscription.updated", {"id": "nope", "status": "active"},
                                         int(self.t[0])))[1], {"ignored": "not a subscription"})
        # A client_reference_id that names no key: the subscription waits for one, keyed by email.
        session = {"mode": "subscription", "subscription": "sub_W1", "client_reference_id": "not-a-uuid",
                   "customer_details": {"email": "later@example.org"}}
        self.assertEqual(self.post(event("checkout.session.completed", session, int(self.t[0])))[0], 200)
        [waiting] = asyncio.run(self.db.subscriptions_unlinked())
        self.assertEqual((waiting.id, waiting.email), ("sub_W1", "later@example.org"))

    def test_legacy_period_end(self):
        self.assertIsNotNone(billing._period_end(subscription(legacy=True)))
        self.assertIsNotNone(billing._period_end(subscription()))
        self.assertIsNone(billing._period_end({"items": {"data": []}}))

    def test_lapse_and_plan_connections(self):
        wall = [time.time()]
        keys = Keys(self.db, wall=lambda: wall[0])
        asyncio.run(self.db.key_issue(commercial(email="c@example.org")))
        k = "aw_test_c@example.org_30"   # the key whose hash commercial() stored
        rec, err = asyncio.run(keys.check(k))
        self.assertIsNone(err)
        self.assertEqual((rec.max_connections, rec.plan), (2, None))
        wall[0] += 31 * 86400
        keys.forget(rec.id)
        self.assertEqual(asyncio.run(keys.check(k)), (None, p.ERR_KEY_LAPSED), "past its free period, unpaid")
        # Paid on Coast: back, with Coast's connections.
        now = int(time.time())
        asyncio.run(self.db.subscription_link("sub_C1", "cus_C1", "c@example.org", rec.id))
        asyncio.run(self.db.subscription_status("sub_C1", "cus_C1", "coast", "active",
                                                datetime.fromtimestamp(now + 30 * 86400, timezone.utc),
                                                datetime.fromtimestamp(now, timezone.utc)))
        keys.forget(rec.id)
        rec, err = asyncio.run(keys.check(k))
        self.assertIsNone(err)
        self.assertEqual((rec.max_connections, rec.plan), (plans.PLANS["coast"].max_connections, "coast"))
        # Cancelled, its free days long over: refused as a plan that ended, not as free days that did.
        asyncio.run(self.db.subscription_status("sub_C1", "cus_C1", "coast", "canceled",
                                                datetime.fromtimestamp(now + 30 * 86400, timezone.utc),
                                                datetime.fromtimestamp(now + 1, timezone.utc)))
        keys.forget(rec.id)
        self.assertEqual(asyncio.run(keys.check(k)), (None, p.ERR_KEY_PLAN_ENDED))

    def test_personal_and_old_keys_never_lapse(self):
        keys = Keys(self.db, wall=lambda: time.time() + 10 * 365 * 86400)
        t = datetime.now(timezone.utc)
        asyncio.run(self.db.key_issue(NewKey(key_hash=key_hash("aw_personal"), label="P", email=None,
                                             max_connections=1, per_ip_connections=None, max_session_seconds=None,
                                             connects_per_ip_per_hour=None, demo=False, use_kind="personal",
                                             country="US", screened_at=t)))
        asyncio.run(self.db.key_issue(NewKey(key_hash=key_hash("aw_old"), label="Old", email=None,
                                             max_connections=2, per_ip_connections=None, max_session_seconds=None,
                                             connects_per_ip_per_hour=None, demo=False)))
        for k in ("aw_personal", "aw_old"):
            self.assertIsNone(asyncio.run(keys.check(k))[1], k)


class Running(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.password = test_password()
        self.db = MemoryDatabase()
        links = billing.Links(base="https://stream.example", portal="https://billing.stripe.com/p/login/test_portal")
        self.stripe = FakeStripe()
        self.server = srv.StreamServer(self.db, admin=srv.AdminConfig(adm.hash_password(self.password, n=2 ** 14),
                                                                      test_secret()),
                                       trust_client_ip_header=True, stripe_secret=SECRET, stripe=self.stripe,
                                       links=links)
        self.port = free_port()
        self._out = contextlib.redirect_stdout(io.StringIO())
        self._out.__enter__()
        await self.server.start(self.port, host="127.0.0.1")
        self.base = f"http://127.0.0.1:{self.port}"

    async def asyncTearDown(self):
        await self.server.stop()
        self._out.__exit__(None, None, None)

    async def test_webhook_route(self):
        body = event("invoice.paid", {"id": "in_1"}, int(time.time()))
        async with aiohttp.ClientSession() as s:
            async with s.post(f"{self.base}{billing.PATH}", data=body,
                              headers={"Stripe-Signature": billing.sign(body, SECRET, int(time.time()))}) as r:
                self.assertEqual(r.status, 200)
            async with s.post(f"{self.base}{billing.PATH}", data=body, headers={"Stripe-Signature": "t=1"}) as r:
                self.assertEqual(r.status, 400)

    async def test_webhook_body_read_to_the_end(self):
        """A body that arrives in pieces is read whole (one read() returns only what has arrived), and one larger
        than any Stripe event is refused as it comes in."""
        body = event("invoice.paid", {"id": "in_2", "pad": "x" * 200_000}, int(time.time()))

        async def pieces(data, size=16_384):
            for i in range(0, len(data), size):
                yield data[i:i + size]
                await asyncio.sleep(0.005)

        async with aiohttp.ClientSession() as s:
            async with s.post(f"{self.base}{billing.PATH}", data=pieces(body),
                              headers={"Stripe-Signature": billing.sign(body, SECRET, int(time.time()))}) as r:
                self.assertEqual(r.status, 200)
            big = b"x" * (srv.STRIPE_MAX_BODY + 1)
            async with s.post(f"{self.base}{billing.PATH}", data=pieces(big, 65_536),
                              headers={"Stripe-Signature": billing.sign(big, SECRET, int(time.time()))}) as r:
                self.assertEqual(r.status, 413)

    async def test_subscribe_limited_per_address(self):
        async with aiohttp.ClientSession() as s:
            async def go(addr):
                async with s.get(f"{self.base}/v1/subscribe/port", params={"key": "x"}, allow_redirects=False,
                                 headers={"Fly-Client-IP": addr}) as r:
                    return r.status, r.headers.get("Retry-After")
            for i in range(srv.SUBSCRIBE_PER_MINUTE):
                self.assertEqual((await go(f"2001:db8:5:5::{i + 1:x}"))[0], 404)
            self.assertEqual(await go("2001:db8:5:5::abcd"), (429, "60"), "the same /64")
            self.assertEqual((await go("198.51.100.77"))[0], 404, "another address")

    async def test_subscribe_route(self):
        k = await self.db.key_issue(commercial())
        async with aiohttp.ClientSession() as s:
            async with s.get(f"{self.base}/v1/subscribe/port", params={"key": k}, allow_redirects=False) as r:
                self.assertEqual(r.status, 303)
                self.assertTrue(r.headers["Location"].startswith("https://checkout.stripe.com/"))
            async with s.get(f"{self.base}/v1/subscribe/port", params={"key": "x"}, allow_redirects=False) as r:
                self.assertEqual(r.status, 404)

    async def test_no_secret_no_route(self):
        bare = srv.StreamServer(MemoryDatabase())
        port = free_port()
        await bare.start(port, host="127.0.0.1")
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(f"http://127.0.0.1:{port}{billing.PATH}", data=b"{}") as r:
                    self.assertIn(r.status, (404, 405))
                async with s.get(f"http://127.0.0.1:{port}/v1/subscribe/port?key=x", allow_redirects=False) as r:
                    self.assertEqual(r.status, 404, "no API key, no checkout route")
        finally:
            await bare.stop()

    async def test_admin_screen_and_links(self):
        b = Browser(self.base, {"Fly-Client-IP": "198.51.100.9"})
        try:
            self.assertEqual(await b.login(self.password), 303)
            _, page, _ = await b.get("/admin/keys")
            self.assertIn("Sanctions List Search", page)
            base = {"label": "Shipco", "email": "ops@shipco.example", "name": "Ops", "port": "Charleston",
                    "use_kind": "commercial", "country": "US", "screened": "1"}
            for change, why in (({"country": "RU"}, "a refused country"), ({"country": "HK"}, "Hong Kong"),
                                ({"screened": ""}, "no OFAC search"), ({"use_kind": ""}, "no use"),
                                ({"country": "U"}, "not a country code")):
                status, page, _ = await b.post("/admin/keys", {"csrf": b.csrf(page), **base, **change})
                self.assertEqual(status, 400, why)
            self.assertFalse(self.db.keys, "nothing issued")
            # A subscription bought on aiswire.com/key with the same email, before the key existed.
            await self.db.subscription_link("sub_E1", "cus_E1", "ops@shipco.example", None)
            await self.db.subscription_status("sub_E1", "cus_E1", "port", "active",
                                              datetime.now(timezone.utc) + timedelta(days=30),
                                              datetime.now(timezone.utc))
            status, page, _ = await b.post("/admin/keys", {"csrf": b.csrf(page), **base})
            self.assertEqual(status, 200)
            [k] = self.db.keys.values()
            self.assertEqual((k.new.use_kind, k.new.country), ("commercial", "US"))
            self.assertEqual(k.new.free_until, plans.free_until(k.new.screened_at))
            self.assertGreaterEqual(k.new.free_until, plans.FIRST_CHARGE, "nobody pays before February 1, 2027")
            self.assertIn(f"subscribe/port?key={k.id}", page, "checkout links carry the key's id")
            self.assertIn("billing.stripe.com/p/login/test_portal", page)
            self.assertIn("it is paid now", page)
            self.assertEqual((await self.db.key_lookup(k.new.key_hash)).plan, "port")
            self.assertFalse(await self.db.subscriptions_unlinked())
            # The demo key needs no use and no screen.
            _, page, _ = await b.get("/admin/keys")
            status, _, _ = await b.post("/admin/keys", {"csrf": b.csrf(page), "label": "Demo", "demo": "1"})
            self.assertEqual(status, 200)
            # An unpaid commercial key keeps its checkout links on the keys list; a paid one shows its plan.
            _, page, _ = await b.get("/admin/keys")
            status, _, _ = await b.post("/admin/keys", {"csrf": b.csrf(page), **base, "label": "Tugco",
                                                        "email": "ops@tugco.example"})
            self.assertEqual(status, 200)
            [unpaid] = [x for x in self.db.keys.values() if x.new.email == "ops@tugco.example"]
            _, page, _ = await b.get("/admin/keys")
            self.assertIn(f"subscribe/coast?key={unpaid.id}", page)
            self.assertNotIn(f"key={k.id}", page, "the paid key has no links to show")
        finally:
            await b.close()


if __name__ == "__main__":
    unittest.main()
