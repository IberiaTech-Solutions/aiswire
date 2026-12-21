# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stripe: the checkout links a key holder gets, and the webhook that tells the server which keys are paid
(Luis, Dec 21, 2026; BUILD.md, "Charging"; aiswire/plans.py). DRAFT until Luis approves terms version 2.

A commercial key's checkout link is the server's own, GET /v1/subscribe/<plan>?key=<the key's id> (never the key
itself). Each visit asks Stripe for a fresh Checkout Session (Managed Payments on) whose subscription's trial ends on
that key's free_until, so subscribing early never charges early: the first charge falls when the free period ends.
Stripe's Checkout wants a trial to end at least 48 hours ahead, so a key with less left than that gets those 48 hours
(a little more free time, never less); a lapsed key is charged at checkout. A key already on a plan is sent to the
customer portal instead. This needs STRIPE_API_KEY: a restricted key that may write Checkout Sessions and read Prices.

Stripe then posts events to POST /v1/stripe:

- checkout.session.completed: the subscription is tied to the key named by client_reference_id, and to the buyer's
  email. One that names no key waits, and the next key issued on /admin to the same email takes it.
- customer.subscription.created, .updated, .deleted: the subscription's plan (by its price's lookup key), status and
  paid period (during the free period Stripe calls it trialing, and the plan is in force: its connections apply).
  Events can arrive in any order: the latest by Stripe's own time wins, and the two kinds of event write different
  columns, so neither undoes the other.

Every post is checked against STRIPE_WEBHOOK_SECRET (Stripe's signature: HMAC-SHA256 of "timestamp.body", within
SIGNATURE_TOLERANCE_S). With no secret set the endpoint doesn't exist. The server never sees a card: Stripe keeps it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable
from urllib.parse import urlencode, urlsplit

from .plans import PLANS, plan_for

PATH = "/v1/stripe"
SUBSCRIBE_PATH = "/v1/subscribe/{plan}"
ENV_WEBHOOK_SECRET = "STRIPE_WEBHOOK_SECRET"
ENV_API_KEY = "STRIPE_API_KEY"                   # a restricted key: Checkout Sessions write, Prices read
ENV_PUBLIC_URL = "AISWIRE_PUBLIC_URL"            # where the checkout links point; https://stream.aiswire.com unset
ENV_BILLING_PORTAL = "AISWIRE_BILLING_PORTAL"    # Stripe's customer portal login link (cancel, card, invoices)
PUBLIC_URL = "https://stream.aiswire.com"
API = "https://api.stripe.com/v1"
API_VERSION = "2025-03-31.basil"                 # Managed Payments needs this version or later
MIN_TRIAL_S = 49 * 3600                          # Checkout's trial_end must be 48 hours away; an hour's margin
SUCCESS_URL = "https://aiswire.com/key#subscribed"
CANCEL_URL = "https://aiswire.com/key"
SIGNATURE_TOLERANCE_S = 300
MAX_BODY = 512 * 1024
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
UNKNOWN_S = 60.0          # a checkout link naming no key is not looked up again for a minute
UNKNOWN_MAX = 10_000
SUB = re.compile(r"^sub_[A-Za-z0-9]{1,250}$")
CUS = re.compile(r"^cus_[A-Za-z0-9]{1,250}$")


class BadSignature(ValueError):
    """A post that isn't from Stripe, or is too old."""


def verify(body: bytes, header: str, secret: str, now: float) -> None:
    """Raises BadSignature unless `header` (Stripe-Signature) signs `body` with `secret` within the tolerance."""
    parts: dict[str, list[str]] = {}
    for item in (header or "").split(","):
        k, _, v = item.strip().partition("=")
        parts.setdefault(k, []).append(v)
    try:
        t = int(parts["t"][0])
    except (KeyError, ValueError):
        raise BadSignature("no timestamp") from None
    if abs(now - t) > SIGNATURE_TOLERANCE_S:
        raise BadSignature("too old")
    expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, v) for v in parts.get("v1", [])):
        raise BadSignature("no matching signature")


def sign(body: bytes, secret: str, t: int) -> str:
    """A Stripe-Signature header for `body` (the tests', and the operator's, way to post a test event)."""
    return f"t={t},v1={hmac.new(secret.encode(), f'{t}.'.encode() + body, hashlib.sha256).hexdigest()}"


def _id(v, pattern: re.Pattern) -> str | None:
    if isinstance(v, dict):
        v = v.get("id")
    return v if isinstance(v, str) and pattern.match(v) else None


def _period_end(sub: dict) -> datetime | None:
    """The paid period's end: on the subscription in older API versions, on its items since 2025-03-31."""
    v = sub.get("current_period_end")
    if not isinstance(v, int):
        ends = [i.get("current_period_end") for i in ((sub.get("items") or {}).get("data") or [])
                if isinstance(i, dict) and isinstance(i.get("current_period_end"), int)]
        v = max(ends) if ends else None
    return datetime.fromtimestamp(v, timezone.utc) if isinstance(v, int) else None


def _lookup_key(sub: dict) -> str | None:
    for item in ((sub.get("items") or {}).get("data") or []):
        price = (item or {}).get("price") or {}
        if isinstance(price.get("lookup_key"), str):
            return price["lookup_key"]
    return None


@dataclass(frozen=True)
class Links:
    """Where a key's checkout links point (the server's own /v1/subscribe) and the portal; blank when not set."""
    base: str = ""
    portal: str = ""

    @staticmethod
    def _url(v: str) -> str:
        v = (v or "").strip().rstrip("/")
        parts = urlsplit(v)
        if v and (parts.scheme != "https" or not parts.hostname):
            raise ValueError("a checkout or portal link must be an https:// URL")
        return v

    @classmethod
    def from_env(cls, env) -> "Links":
        """Checkout links only with STRIPE_API_KEY set, since the server makes each Checkout Session itself."""
        on = bool(env.get(ENV_API_KEY, "").strip())
        return cls(base=cls._url(env.get(ENV_PUBLIC_URL, "") or PUBLIC_URL) if on else "",
                   portal=cls._url(env.get(ENV_BILLING_PORTAL, "")))

    def for_key(self, key_id: str) -> dict[str, str]:
        """Each plan's checkout link for one key: its id (not the key) in the query."""
        if not self.base:
            return {}
        return {slug: f"{self.base}{SUBSCRIBE_PATH.format(plan=slug)}?{urlencode({'key': key_id})}" for slug in PLANS}


StripeCall = Callable[[str, str, list], Awaitable[dict]]   # (method, path under /v1, form or query pairs) -> JSON


def stripe_api(api_key: str, *, timeout_s: float = 15) -> StripeCall:
    """Stripe's REST API with one key, at API_VERSION. Raises on any answer but 2xx."""
    import aiohttp

    async def call(method: str, path: str, params: list) -> dict:
        headers = {"Authorization": f"Bearer {api_key}", "Stripe-Version": API_VERSION}
        kw = {"params": params} if method == "GET" else {"data": params}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as s:
            async with s.request(method, API + path, headers=headers, **kw) as r:
                body = await r.json(content_type=None)
                if r.status // 100 != 2:
                    raise RuntimeError(f"stripe {r.status}: {((body or {}).get('error') or {}).get('code')}")
                return body
    return call


def trial_end(free_until: datetime | None, now: float) -> int | None:
    """When a key's subscription should first charge: its free period's end, at least MIN_TRIAL_S ahead; None (charge
    at checkout) once the free period is over."""
    if free_until is None or free_until.timestamp() <= now:
        return None
    return int(max(free_until.timestamp(), now + MIN_TRIAL_S))


class Checkout:
    """GET /v1/subscribe/<plan>?key=<id>: a fresh Stripe Checkout Session for that key, or a short page why not."""

    def __init__(self, db, stripe: StripeCall, links: Links, *, clock: Callable[[], float] = time.time,
                 log: Callable[..., None] = lambda event, **fields: None):
        self.db = db
        self.stripe = stripe
        self.links = links
        self.clock = clock
        self.log = log
        self._prices: dict[str, str] = {}
        self._unknown: dict[str, float] = {}   # key ids that named no key: not asked again for UNKNOWN_S

    def _known_unknown(self, key_id: str, now: float) -> bool:
        t = self._unknown.get(key_id)
        return t is not None and now - t < UNKNOWN_S

    def _remember_unknown(self, key_id: str, now: float) -> None:
        if len(self._unknown) >= UNKNOWN_MAX:
            self._unknown = {k: t for k, t in self._unknown.items() if now - t < UNKNOWN_S}
            if len(self._unknown) >= UNKNOWN_MAX:
                self._unknown.clear()
        self._unknown[key_id] = now

    async def price(self, slug: str) -> str:
        if slug not in self._prices:
            got = await self.stripe("GET", "/prices", [("lookup_keys[]", PLANS[slug].lookup_key), ("active", "true")])
            [p] = got["data"]
            self._prices[slug] = p["id"]
        return self._prices[slug]

    def params(self, slug: str, price_id: str, key) -> list[tuple[str, str]]:
        out = [("mode", "subscription"), ("line_items[0][price]", price_id), ("line_items[0][quantity]", "1"),
               ("managed_payments[enabled]", "true"), ("client_reference_id", key.id),
               ("success_url", SUCCESS_URL), ("cancel_url", CANCEL_URL)]
        if key.email:
            out.append(("customer_email", key.email))
        end = trial_end(key.free_until, self.clock())
        if end is not None:
            out.append(("subscription_data[trial_end]", str(end)))
        return out

    async def handle(self, slug: str, key_id: str) -> tuple[int, str]:
        """(303, Stripe's checkout URL) or (status, a sentence for the holder)."""
        key = None
        now = self.clock()
        if slug in PLANS and UUID.match(key_id or "") and not self._known_unknown(key_id, now):
            try:
                key = await self.db.key_checkout(key_id)
            except Exception as exc:
                self.log("db_failed", step="checkout", error=type(exc).__name__)
                return 503, "AISWire couldn't look up this key just now. Try again in a minute."
            if key is None:
                self._remember_unknown(key_id, now)
        if key is None or key.revoked or key.use_kind != "commercial":
            return 404, "This checkout link isn't valid. Write to support@aiswire.com with the email your key came to."
        if key.plan:
            if self.links.portal:
                return 303, self.links.portal
            return 409, f"This key is already on {PLANS[key.plan].name}. Manage it from your Stripe receipt."
        try:
            params = self.params(slug, await self.price(slug), key)
            url = (await self.stripe("POST", "/checkout/sessions", params))["url"]
        except Exception as exc:
            self.log("checkout_failed", plan=slug, error=str(exc)[:80])
            return 503, "Stripe didn't answer just now. Try the link again in a minute."
        self.log("checkout", plan=slug, key=key.id)
        return 303, url


class Webhook:
    """POST /v1/stripe, against the database (aiswire.db.Database's Stripe methods)."""

    def __init__(self, db, secret: str, *, key_changed: Callable[[str], None], clock: Callable[[], float] = time.time,
                 log: Callable[..., None] = lambda event, **fields: None):
        self.db = db
        self._secret = secret
        self.key_changed = key_changed
        self.clock = clock
        self.log = log

    def __repr__(self) -> str:
        return "Webhook(****)"

    async def handle(self, body: bytes, signature: str) -> tuple[int, dict]:
        """(status, json): 200 for an event taken or ignored, 400 for one that isn't Stripe's, 503 when the database
        failed (Stripe retries)."""
        try:
            verify(body, signature, self._secret, self.clock())
            event = json.loads(body)
        except (BadSignature, ValueError) as exc:
            self.log("stripe_refused", reason=type(exc).__name__)
            return 400, {"error": "bad signature"}
        etype = event.get("type") if isinstance(event, dict) else None
        obj = ((event.get("data") or {}).get("object") or {}) if isinstance(event, dict) else {}
        created = event.get("created") if isinstance(event, dict) else None
        at = datetime.fromtimestamp(created if isinstance(created, int) else self.clock(), timezone.utc)
        try:
            key_id = None
            if etype == "checkout.session.completed" and obj.get("mode") == "subscription":
                sub = _id(obj.get("subscription"), SUB)
                if sub is None:
                    return 200, {"ignored": "no subscription"}
                ref = obj.get("client_reference_id")
                email = ((obj.get("customer_details") or {}).get("email") or obj.get("customer_email") or None)
                key_id = await self.db.subscription_link(
                    sub, _id(obj.get("customer"), CUS), email.strip().lower() if isinstance(email, str) else None,
                    ref if isinstance(ref, str) and UUID.match(ref) else None)
            elif etype in ("customer.subscription.created", "customer.subscription.updated",
                           "customer.subscription.deleted"):
                sub = _id(obj.get("id"), SUB)
                status = obj.get("status")
                if sub is None or not isinstance(status, str) or not re.match(r"^[a-z_]{1,40}$", status):
                    return 200, {"ignored": "not a subscription"}
                plan = plan_for(_lookup_key(obj))
                key_id = await self.db.subscription_status(sub, _id(obj.get("customer"), CUS),
                                                           plan.slug if plan else None, status, _period_end(obj), at)
            else:
                return 200, {"ignored": etype or "no type"}
        except Exception as exc:
            self.log("db_failed", step="stripe", error=type(exc).__name__)
            return 503, {"error": "try again"}
        self.log("stripe_event", type=etype, key=key_id)
        if key_id is not None:
            self.key_changed(key_id)
        return 200, {"ok": True}
