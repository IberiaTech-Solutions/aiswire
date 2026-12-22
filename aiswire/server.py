# SPDX-License-Identifier: AGPL-3.0-or-later
"""The live AIS stream server: AISStream's websocket protocol, fed raw NMEA by receiving stations that post to it.

One listener, PORT (8080), behind the host's TLS proxy:

- GET /v0/stream: the websocket (docs/PROTOCOL.md). Keys are checked against AISWire's own database (aiswire/keys.py,
  docs/KEYS.md).
- POST /v1/station: the stations' intake (aiswire/intake.py, docs/STATIONS.md). Each stream-on station's sentences go
  through its own decoder (aiswire/decoder.py), then the rules (aiswire/rules.py, docs/SUPPRESSION.md), then out to
  every subscriber whose filters want them.
- GET /status (public, one figure a line: stations connected, messages heard from stations and messages sent on the
  stream in the last hour, subscribers connected) and GET /health.
- GET /stations.json (the public list) and GET /stations/<slug>.json (one station's page; aiswire/station_page.py).
- /admin: keys, stations and the waitlist (aiswire/admin.py), only when ADMIN_PASSWORD_HASH is set.
- POST /v1/stripe: Stripe's webhook (aiswire/billing.py), only when STRIPE_WEBHOOK_SECRET is set.
- GET /v1/subscribe/<plan>?key=<id>: a key's checkout link (aiswire/billing.py), only when STRIPE_API_KEY is set.
- GET /v1/key: the status of the key in the Authorization header, for its holder (aiswire/key_status.py).
- POST /v1/key/reveal: an approved request's link, used once: the key (aiswire/key_invites.py).
- POST /v1/host/reveal: a host's welcome link, used once: the station's line and the Host key (aiswire/hosts.py).

Configuration comes only from the environment: STREAM_DATABASE_URL (required; no default), ADMIN_PASSWORD_HASH and
ADMIN_SESSION_SECRET (both or neither), PORT, HOST, TRUST_FLY_CLIENT_IP, STRIPE_WEBHOOK_SECRET, STRIPE_API_KEY, and
the links /admin hands out: AISWIRE_PUBLIC_URL (where checkout links point) and AISWIRE_BILLING_PORTAL (https:// URLs,
or unset), and the host's welcome email, the key emails and the operator's alerts: RESEND_API_KEY and AISWIRE_MAIL_FROM (aiswire/hosts.py,
aiswire/alerts.py).

A slow subscriber loses messages rather than holding back anyone else, and one that stays behind is closed.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import secrets
import signal
import sys
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable

from aiohttp import WSMsgType, web

from . import hosts, key_invites
from . import key_status as ks
from .alerts import Alerts
from .reminders import Reminders
from .admin import (ENV_PASSWORD_HASH, ENV_SESSION_SECRET, STATION_TOKEN_PREFIX, Admin, AdminHooks, Signer,
                    parse_password_hash)
from .billing import (ENV_API_KEY, ENV_WEBHOOK_SECRET, MAX_BODY as STRIPE_MAX_BODY, PATH as STRIPE_PATH,
                      SUBSCRIBE_PATH, Checkout, Links, StripeCall, Webhook, stripe_api)
from .db import Database, NewKey, PgDatabase
from .decoder import NmeaDecoder
from .intake import FLUSH_S, MAX_BODY, PATH as STATION_PATH, RELOAD_S, Intake, token_hash
from .keys import REVALIDATE_S, KeyRecord, Keys, key_hash, new_key
from .plans import USE_CONNECTIONS
from .terms import INTERIM_NOTICE, TERMS_VERSION
from .protocol import (ERR_KEY, ERR_KEY_CHANGED, ERR_KEY_LAPSED, ERR_KEY_UNVERIFIED, ERR_TIMEOUT, ERR_TOO_MANY,
                       ERR_TOO_MANY_BAD_KEYS, ERR_TOO_MANY_CONNECTS,
                       ERR_TOO_MANY_IP, MAX_CLIENT_MESSAGE, STREAM_PATH, SUBSCRIBE_TIMEOUT_S, Subscription, SubscriptionError,
                       err_session, parse_subscription)
from .rules import Cleaner
from .screening import Screener
from .station_page import Watch, neighborhood, page as station_page_json, slug

# -- configuration (env) -----------------------------------------------------------------------------------------------
ENV_PORT = "PORT"
ENV_HOST = "HOST"
ENV_DATABASE_URL = "STREAM_DATABASE_URL"
ENV_TRUST_CLIENT_IP = "TRUST_FLY_CLIENT_IP"   # "1" to read Fly-Client-IP; on by default on a Fly machine

CLIENT_IP_HEADER = "Fly-Client-IP"
# Every answer tells browsers to use HTTPS only (Fly redirects http:// already; this stops the first plain request).
HSTS = "max-age=63072000"

# -- limits ------------------------------------------------------------------------------------------------------------
HEARTBEAT_S = 30.0             # websocket pings: a dead client is found and its slot freed
MAX_STATIONS = 1_000           # decoders kept, one per station, least recently heard dropped first
FEED_QUEUE = 20_000            # sentences waiting to be decoded and sent; beyond it the newest are dropped, counted
RX_PAST_S = 900.0              # a sentence's rx is its time_utc if within this of now (else the server's clock)
RX_FUTURE_S = 60.0
SEND_QUEUE = 2_000             # messages waiting for one subscriber's socket
SLOW_CLOSE_S = 30.0            # a subscriber dropping messages this long is closed
STATION_LIVE_S = 300.0         # /status: a station heard in the last 5 minutes is connected
RATE_WINDOW_S = 3600           # /status: messages sent in the last 60 minutes
CONNECTS_WINDOW_S = 3600.0     # connects_per_ip_per_hour's window
PUBLIC_CACHE_S = 60.0          # /stations.json: read from the database at most once a minute
SHIPS_WINDOW_S = 3600.0        # /stations.json: ships heard per station in the last hour (held in memory only)
SHIPS_MAX = 20_000             # ships remembered per station
ONLINE_S = 600                 # /stations.json: posted in the last 10 minutes = online
OFFLINE_S = 86_400             # offline up to 24 hours; then offline for days; dead after 7 days
DEAD_S = 7 * 86_400
BAD_KEYS_PER_MINUTE = 20      # invalid keys one client address may send on the stream in a minute, then refused unasked
SUBSCRIBE_PER_MINUTE = 10     # checkout links one client address may open in a minute (each may call Stripe)
USAGE_MAX = 100_000            # key-hours kept through a long database outage (the newest)


def log(event: str, **fields) -> None:
    """One structured line per event (JSON). Never a key, a token, a password or a cookie: a key is named by its row
    id, a station by its id or public name. Never a stream client's address either: it is held in memory for the
    per-address limits only, as the privacy page says (the peer field was dropped on Dec 21, 2026)."""
    try:
        print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields},
                         separators=(",", ":")), flush=True)
    except OSError:
        pass


def station_state(last_post_at: datetime | None, now: float) -> str:
    """online (posted in the last 10 minutes), offline (in the last day), offline_days, dead (7 days), or
    not_connected (never posted)."""
    if last_post_at is None:
        return "not_connected"
    ago = now - last_post_at.timestamp()
    return "online" if ago < ONLINE_S else "offline" if ago < OFFLINE_S else "offline_days" if ago < DEAD_S else "dead"


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


class RateMeter:
    """Events per minute over the last hour (for /status)."""

    def __init__(self, window_s: int = RATE_WINDOW_S):
        self.minutes = window_s // 60
        self._buckets: deque[list] = deque()   # [minute, count]

    def add(self, now: float, n: int = 1) -> None:
        m = int(now // 60)
        if self._buckets and self._buckets[-1][0] == m:
            self._buckets[-1][1] += n
        else:
            self._buckets.append([m, n])
        self._trim(m)

    def _trim(self, m: int) -> None:
        while self._buckets and self._buckets[0][0] <= m - self.minutes:
            self._buckets.popleft()

    def total(self, now: float) -> int:
        self._trim(int(now // 60))
        return sum(c for _, c in self._buckets)


def address_bucket(addr: str) -> str:
    """The address the per-address limits count by: an IPv4 address as it is, an IPv6 address by its /64 (one
    customer line or host usually holds a whole /64, and rotating within it must not reset a limit)."""
    try:
        ip = ipaddress.ip_address(addr.strip())
    except ValueError:
        return addr
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


class Failures:
    """Failures per client address over the last minute: blocked() once an address reaches its limit."""

    def __init__(self, limit: int, window_s: float = 60.0, max_addresses: int = 100_000):
        self.limit = limit
        self.window_s = window_s
        self.max_addresses = max_addresses
        self._seen: OrderedDict[str, deque[float]] = OrderedDict()

    def _recent(self, peer: str, now: float) -> deque[float] | None:
        q = self._seen.get(peer)
        while q and q[0] <= now - self.window_s:
            q.popleft()
        if q is not None and not q:
            del self._seen[peer]
            return None
        return q

    def blocked(self, peer: str, now: float) -> bool:
        q = self._recent(peer, now)
        return q is not None and len(q) >= self.limit

    def add(self, peer: str, now: float) -> None:
        q = self._recent(peer, now)
        if q is None:
            q = self._seen[peer] = deque()
            while len(self._seen) > self.max_addresses:
                self._seen.popitem(last=False)
        q.append(now)
        self._seen.move_to_end(peer)


class ConnectLimiter:
    """New connections per key and client address over the last hour (a key's connects_per_ip_per_hour)."""

    def __init__(self, window_s: float = CONNECTS_WINDOW_S):
        self.window_s = window_s
        self._seen: dict[tuple[str, str], deque[float]] = {}
        self._pruned_at = 0.0

    def allow(self, key_id: str, peer: str, limit: int | None, now: float) -> bool:
        """True (and counted) when another connection is allowed; always True with no limit."""
        if now - self._pruned_at >= 300:
            self._pruned_at = now
            for k in [k for k, q in self._seen.items() if not q or q[-1] <= now - self.window_s]:
                del self._seen[k]
        if limit is None:
            return True
        q = self._seen.setdefault((key_id, peer), deque())
        while q and q[0] <= now - self.window_s:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


class Usage:
    """Each key's connections and messages per UTC hour, written once a minute (public.key_usage)."""

    def __init__(self):
        self.pending: dict[tuple[str, int], list[int]] = {}   # (key id, hour epoch) -> [connections, messages]

    def add(self, key_id: str, now: float, connections: int = 0, messages: int = 0) -> None:
        cell = self.pending.setdefault((key_id, int(now // 3600) * 3600), [0, 0])
        cell[0] += connections
        cell[1] += messages

    def take(self) -> list[tuple[str, datetime, int, int]]:
        rows = [(k, datetime.fromtimestamp(h, tz=timezone.utc), c, m) for (k, h), (c, m) in self.pending.items()]
        self.pending = {}
        return rows

    def put_back(self, rows: list[tuple[str, datetime, int, int]]) -> None:
        for k, hour, c, m in rows:
            self.add(k, hour.timestamp(), c, m)
        if len(self.pending) > USAGE_MAX:
            for key in sorted(self.pending, key=lambda k: k[1])[: len(self.pending) - USAGE_MAX]:
                del self.pending[key]


# -- subscribers -------------------------------------------------------------------------------------------------------
@dataclass(eq=False)
class Subscriber:
    """One socket: its filters, its key, its own bounded queue and the task that drains it. Messages beyond the queue
    are dropped for this subscriber only; one that stays behind SLOW_CLOSE_S is closed."""
    ws: web.WebSocketResponse | None
    sub: Subscription
    key: KeyRecord
    key_hash: str
    peer: str = ""
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(SEND_QUEUE))
    sent: int = 0
    dropped: int = 0
    behind_since: float | None = None
    closing: bool = False
    on_sent: Callable[["Subscriber"], None] | None = None
    opened: float = 0.0

    def offer(self, text: str, now: float) -> bool:
        """Queue one message; False when this subscriber has been behind too long and should be closed."""
        try:
            self.queue.put_nowait(text)
        except asyncio.QueueFull:
            self.dropped += 1
            if self.behind_since is None:
                self.behind_since = now
            return now - self.behind_since < SLOW_CLOSE_S
        if self.behind_since is not None and self.queue.qsize() < self.queue.maxsize // 2:
            self.behind_since = None
        return True

    async def pump(self) -> None:
        while True:
            text = await self.queue.get()
            await self.ws.send_str(text)
            self.sent += 1
            if self.on_sent is not None:
                self.on_sent(self)


class Hub:
    """Every subscriber, each key's live sockets, and each key's sockets per client address. publish() serializes a
    message once and offers it to every subscriber whose filters want it; it never awaits, so no socket can hold back
    another or the intake."""

    def __init__(self):
        self.subscribers: set[Subscriber] = set()
        self.by_key: dict[str, set[Subscriber]] = {}
        self.by_key_ip: dict[tuple[str, str], set[Subscriber]] = {}
        self.slow: list[Subscriber] = []

    def refusal(self, s: Subscriber) -> str | None:
        """The error to send if the key has no free slot, overall or for this address; None if it has one."""
        if len(self.by_key.get(s.key.id, ())) >= s.key.max_connections:
            return ERR_TOO_MANY
        if (s.key.per_ip_connections is not None
                and len(self.by_key_ip.get((s.key.id, s.peer), ())) >= s.key.per_ip_connections):
            return ERR_TOO_MANY_IP
        return None

    def add(self, s: Subscriber) -> None:
        self.by_key.setdefault(s.key.id, set()).add(s)
        self.by_key_ip.setdefault((s.key.id, s.peer), set()).add(s)
        self.subscribers.add(s)

    def admit(self, s: Subscriber) -> str | None:
        """Add a subscriber if its key has a free slot (checked and taken with no await between); else the error."""
        refusal = self.refusal(s)
        if refusal is None:
            self.add(s)
        return refusal

    def remove(self, s: Subscriber) -> None:
        self.subscribers.discard(s)
        for index, k in ((self.by_key, s.key.id), (self.by_key_ip, (s.key.id, s.peer))):
            live = index.get(k)
            if live is not None:
                live.discard(s)
                if not live:
                    del index[k]

    def publish(self, envelope: dict, lat: float | None, lon: float | None, now: float) -> int:
        text = None
        offered = 0
        for s in self.subscribers:
            if s.closing or not s.sub.wants(envelope, lat, lon):
                continue
            if text is None:
                text = json.dumps(envelope, separators=(",", ":"))
            offered += 1
            if not s.offer(text, now):
                self.slow.append(s)
        return offered


# -- the server --------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class AdminConfig:
    password_hash: str
    session_secret: str

    def __repr__(self) -> str:
        return "AdminConfig(****)"


class StreamServer:
    """The listener, the intake, the feed's queue, the decoders, the rules, the admin page and the chores."""

    def __init__(self, db: Database, *, admin: AdminConfig | None = None, clock: Callable[[], float] = time.time,
                 keys_clock: Callable[[], float] = time.monotonic, trust_client_ip_header: bool = False,
                 stripe_secret: str | None = None, stripe: StripeCall | None = None, links: Links = Links(),
                 mailer: "hosts.Send | None" = None, screener: Screener | None = None):
        self.db = db
        self.screener = screener
        self.keys = Keys(db, clock=keys_clock, log=log, wall=clock)
        self.links = links
        self.webhook = (Webhook(db, stripe_secret, key_changed=self.keys.forget, clock=clock, log=log)
                        if stripe_secret else None)
        self.checkout = Checkout(db, stripe, links, clock=clock, log=log) if stripe is not None else None
        self.clock = clock
        self.trust_client_ip_header = trust_client_ip_header
        self.hub = Hub()
        self.cleaner = Cleaner()
        self.decoders: OrderedDict[str, NmeaDecoder] = OrderedDict()
        self._decode_time = 0.0
        self.feed: asyncio.Queue | None = None
        self.places: dict = {}                      # public name -> its station row (its id, point and time zone)
        self.watch = Watch()                         # ships per hour and per day, for the station pages
        self._pages: dict[str, tuple[float, bytes]] = {}   # slug -> a station page's cached body
        self.intake = Intake(self._stations_source, self.enqueue, clock=clock, log=log)
        self.connects = ConnectLimiter()
        self.status_checks = ConnectLimiter(window_s=60.0)   # GET /v1/key, per client address
        self.subscribes = ConnectLimiter(window_s=60.0)      # GET /v1/subscribe, per client address
        self.reveals = ConnectLimiter(window_s=60.0)         # POST /v1/host/reveal, per client address
        self.bad_keys = Failures(BAD_KEYS_PER_MINUTE)         # invalid keys on the stream, per client address
        self.usage = Usage()
        self.reminders = Reminders(db, mailer, links, clock=clock, log=log) if mailer is not None else None
        self.alerts = Alerts(db, mailer, clock=clock, log=log) if mailer is not None else None   # the operator's
        self.admin = None
        if admin is not None:
            self.admin = Admin(db, admin.password_hash, admin.session_secret,
                               AdminHooks(client_address=self.client_address, key_revoked=self.key_revoked,
                                          stations_changed=self.stations_changed, key_changed=self.keys.forget),
                               clock=clock, log=log, links=links, mailer=mailer, screener=screener)
        self.counts = {"feed_dropped": 0, "undecoded": 0, "connections": 0, "refused": 0, "slow_closed": 0,
                       "revoked_closed": 0, "lapsed_closed": 0, "session_closed": 0,
                       "over_limit_closed": 0}
        self.stations: dict[str, float] = {}       # public name -> last sentence into the stream
        self.heard: dict[str, OrderedDict[int, float]] = {}   # public name -> MMSI -> last heard (the last hour)
        self._public: tuple[float, bytes] | None = None       # /stations.json's cached body
        self.rate = RateMeter()                      # messages sent on the stream (decoded, cleaned, deduplicated)
        self.heard_rate = RateMeter()                # sentences heard from stream-on stations, before decoding
        self.started = clock()                       # both meters are in memory: they start again at every restart
        self._runner: web.AppRunner | None = None
        self._tasks: list[asyncio.Task] = []
        self._closing: set[asyncio.Task] = set()

    # -- the websocket ---------------------------------------------------------------------------------------------
    def client_address(self, request: web.Request) -> str:
        """The address the per-address limits count by (address_bucket). Fly's proxy sets Fly-Client-IP itself,
        replacing any the client sends (checked live, Dec 21, 2026)."""
        addr = request.remote or ""
        if self.trust_client_ip_header:
            addr = request.headers.get(CLIENT_IP_HEADER, "").strip() or addr
        return address_bucket(addr)

    async def _refuse(self, ws: web.WebSocketResponse, message: str, peer: str) -> web.WebSocketResponse:
        self.counts["refused"] += 1
        log("refused", reason=message)
        try:
            await ws.send_str(json.dumps({"error": message}))
            await ws.close(code=1008, message=b"")
        except Exception:
            pass
        return ws

    def _sent(self, s: Subscriber) -> None:
        self.usage.add(s.key.id, self.clock(), messages=1)

    async def handle_stream(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_S, max_msg_size=MAX_CLIENT_MESSAGE)
        await ws.prepare(request)
        peer = self.client_address(request)
        try:
            msg = await asyncio.wait_for(ws.receive(), SUBSCRIBE_TIMEOUT_S)
        except asyncio.TimeoutError:
            return await self._refuse(ws, ERR_TIMEOUT, peer)
        if msg.type not in (WSMsgType.TEXT, WSMsgType.BINARY):
            await ws.close()
            return ws
        try:
            sub = parse_subscription(msg.data)
        except SubscriptionError as exc:
            return await self._refuse(ws, str(exc), peer)
        if self.bad_keys.blocked(peer, self.clock()):
            return await self._refuse(ws, ERR_TOO_MANY_BAD_KEYS, peer)
        rec, err = await self.keys.check(sub.api_key)
        if rec is None:
            if err in (None, ERR_KEY):
                self.bad_keys.add(peer, self.clock())
            return await self._refuse(ws, err or ERR_KEY, peer)
        s = Subscriber(ws=ws, sub=sub, key=rec, key_hash=key_hash(sub.api_key), peer=peer, on_sent=self._sent,
                       opened=self.clock())
        # The slot checks, the hourly count and the add, with no await between them.
        refusal = self.hub.refusal(s)
        if refusal is None and not self.connects.allow(rec.id, peer, rec.connects_per_ip_per_hour, self.clock()):
            refusal = ERR_TOO_MANY_CONNECTS
        if refusal is not None:
            return await self._refuse(ws, refusal, peer)
        self.hub.add(s)
        self.counts["connections"] += 1
        self.usage.add(rec.id, self.clock(), connections=1)
        log("connected", key=rec.id, boxes=len(sub.boxes), live=len(self.hub.subscribers))
        if self.keys.touch_due(rec.id):
            self._spawn(self.keys.touch(rec.id))
        sender = asyncio.create_task(s.pump())

        def sender_done(t: asyncio.Task) -> None:
            # A send that failed (the peer gone mid-write): close the socket so its read loop ends too.
            if not t.cancelled() and t.exception() is not None:
                self._spawn(self.close(s, None, code=1011))

        sender.add_done_callback(sender_done)
        timer = None
        if rec.max_session_seconds:
            timer = asyncio.get_running_loop().call_later(rec.max_session_seconds, self._session_over, s)
        try:
            async for msg in ws:
                if msg.type not in (WSMsgType.TEXT, WSMsgType.BINARY):
                    continue
                # A new subscription message replaces the filters (AISStream allows updating a subscription).
                try:
                    update = parse_subscription(msg.data)
                except SubscriptionError as exc:
                    await self.close(s, str(exc))
                    break
                if update.api_key != sub.api_key:
                    await self.close(s, ERR_KEY_CHANGED)
                    break
                s.sub = sub = update
                log("updated", key=rec.id, boxes=len(sub.boxes))
        finally:
            if timer is not None:
                timer.cancel()
            self.hub.remove(s)
            sender.cancel()
            log("disconnected", key=rec.id, sent=s.sent, dropped=s.dropped,
                live=len(self.hub.subscribers))
        return ws

    def _session_over(self, s: Subscriber) -> None:
        if s.closing:
            return
        self.counts["session_closed"] += 1
        log("session_closed", key=s.key.id, seconds=s.key.max_session_seconds)
        self._spawn(self.close(s, err_session(s.key.max_session_seconds)))

    async def close(self, s: Subscriber, error: str | None, code: int = 1008) -> None:
        """Close one subscriber from outside its own loop: AISStream's {"error": ...} first when there is one."""
        if s.closing:
            return
        s.closing = True
        self.hub.remove(s)
        try:
            if error is not None:
                await asyncio.wait_for(s.ws.send_str(json.dumps({"error": error})), 2.0)
        except Exception:
            pass
        try:
            await asyncio.wait_for(s.ws.close(code=code, message=b""), 5.0)
        except Exception:
            pass

    def _spawn(self, coro: Awaitable) -> None:
        task = asyncio.ensure_future(coro)
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    # -- admin hooks -----------------------------------------------------------------------------------------------
    async def key_revoked(self, key_id: str) -> None:
        """Revoked on /admin: the key's cached answer dropped and its open sockets closed now."""
        self.keys.forget(key_id)
        for s in list(self.hub.by_key.get(key_id, ())):
            self.counts["revoked_closed"] += 1
            log("revoked_closed", key=key_id)
            await self.close(s, ERR_KEY)

    async def handle_stripe(self, request: web.Request) -> web.Response:
        """POST /v1/stripe: one Stripe event (aiswire/billing.py)."""
        # Read to the end: one read() returns only what has arrived so far, and a signature over part of a body
        # fails. Stop as soon as it is larger than any Stripe event.
        if (request.content_length or 0) > STRIPE_MAX_BODY:
            return web.json_response({"error": "too large"}, status=413)
        body = bytearray()
        while chunk := await request.content.read(65_536):
            body += chunk
            if len(body) > STRIPE_MAX_BODY:
                return web.json_response({"error": "too large"}, status=413)
        body = bytes(body)
        status, answer = await self.webhook.handle(body, request.headers.get("Stripe-Signature", ""))
        return web.json_response(answer, status=status)

    async def handle_subscribe(self, request: web.Request) -> web.Response:
        """GET /v1/subscribe/<plan>?key=<id>: off to Stripe's checkout for that key, or a sentence why not."""
        if not self.subscribes.allow("subscribe", self.client_address(request), SUBSCRIBE_PER_MINUTE, self.clock()):
            return web.Response(text="Too many checkout links opened from this address. Try again in a minute.\n",
                                status=429, headers={"Cache-Control": "no-store", "Retry-After": "60"})
        status, answer = await self.checkout.handle(request.match_info["plan"], request.query.get("key", ""))
        if status == 303:
            raise web.HTTPSeeOther(answer, headers={"Cache-Control": "no-store"})
        return web.Response(text=answer + "\n", status=status, headers={"Cache-Control": "no-store"})

    async def stations_changed(self) -> None:
        # A recorded acceptance or switch takes effect at once: the cached pages (range, the public list) are dropped.
        self._pages.clear()
        self._public = None
        try:
            await self.intake.reload()
        except Exception as exc:
            log("db_failed", step="stations", error=type(exc).__name__)

    async def _stations_source(self):
        """The intake's station list, kept by name as well, for the pages' counts."""
        rows = await self.db.stations()
        self.places = {r.name: r for r in rows}
        return rows

    # -- the feed (from the intake) --------------------------------------------------------------------------------
    def enqueue(self, station: str, nmea: str, rx: float | None) -> None:
        """One good sentence of a stream-on station, from the intake: queued, never awaited."""
        if self.feed is None:
            return
        try:
            self.feed.put_nowait((station, nmea, rx))
        except asyncio.QueueFull:
            self.counts["feed_dropped"] += 1

    def decoder_for(self, station: str) -> NmeaDecoder:
        dec = self.decoders.get(station)
        if dec is None:
            dec = self.decoders[station] = NmeaDecoder(station=station, clock=lambda: self._decode_time)
            while len(self.decoders) > MAX_STATIONS:
                self.decoders.popitem(last=False)
        self.decoders.move_to_end(station)
        return dec

    def take(self, station: str, nmea: str, rx, now: float) -> None:
        """One sentence through its station's decoder, the rules, and out to the subscribers."""
        self.stations[station] = now
        self.heard_rate.add(now)
        self._decode_time = rx if _number(rx) and now - RX_PAST_S <= rx <= now + RX_FUTURE_S else now
        envelope = self.decoder_for(station).feed(nmea)
        if envelope is None:
            self.counts["undecoded"] += 1   # a fragment awaiting its next part, a bad line, or a type not decoded
            return
        out = self.cleaner.take(station, envelope, now, at=self._decode_time)
        mmsi = envelope["MetaData"].get("MMSI")
        place = self.places.get(station)
        if place is not None:
            self.watch.check(place.id, now, self.cleaner.reason)   # the station page's checks
        # Ships heard count every vessel the rules allow, duplicates included; never an impossible MMSI, a government
        # vessel, or (for range) a position that jumped.
        if mmsi is not None and self.cleaner.reason not in ("excluded", "bad_mmsi"):
            ships = self.heard.setdefault(station, OrderedDict())
            ships[mmsi] = now
            ships.move_to_end(mmsi)
            while len(ships) > SHIPS_MAX:
                ships.popitem(last=False)
            if place is not None:
                meta = envelope["MetaData"]
                # Range is measured from the public cell's centre, never the point: a distance measured from the
                # point, set against the ships' positions on the stream, would give the point away.
                point = neighborhood(place.lat, place.lon) if place.lat is not None and place.lon is not None else None
                jumped = self.cleaner.reason == "jump"
                self.watch.add(place.id, place.tz, mmsi, now, None if jumped else meta.get("latitude"),
                               None if jumped else meta.get("longitude"), point)
        if out is None:
            return
        self.rate.add(now)
        lat, lon = self.cleaner.position(out)
        self.hub.publish(out, lat, lon, now)
        while self.hub.slow:
            s = self.hub.slow.pop()
            if not s.closing:
                self.counts["slow_closed"] += 1
                log("slow_closed", key=s.key.id, dropped=s.dropped)
                self._spawn(self.close(s, None, code=1013))

    async def _drain_feed(self) -> None:
        while True:
            station, nmea, rx = await self.feed.get()
            try:
                self.take(station, nmea, rx, self.clock())
            except Exception as exc:   # one odd message never stops the stream
                log("message_failed", error=type(exc).__name__)

    # -- chores ----------------------------------------------------------------------------------------------------
    async def revalidate(self) -> None:
        """Every live key re-asked: a revoked or deleted key's sockets closed, and a lapsed one's (a commercial key
        past its free period with no paid plan); a key now allowed fewer connections (a plan cancelled or downgraded,
        a limit lowered on /admin) has its newest sockets beyond the limit closed; last_seen_at at most once a
        minute."""
        for kid, live in list(self.hub.by_key.items()):
            if not live:
                continue
            h = next(iter(live)).key_hash
            rec, known = await self.keys.fetch(h, fresh=True)
            lapsed = known and rec is not None and not rec.revoked and rec.lapsed(self.clock())
            if known and (rec is None or rec.revoked or lapsed):
                for s in list(live):
                    self.counts["lapsed_closed" if lapsed else "revoked_closed"] += 1
                    log("lapsed_closed" if lapsed else "revoked_closed", key=kid)
                    await self.close(s, rec.lapsed_error if lapsed else ERR_KEY)
                continue
            if known and rec is not None:
                for s in live:
                    s.key = rec          # the key's limits as they stand now
                extra = sorted((s for s in live if not s.closing), key=lambda s: s.opened)[rec.max_connections:]
                for s in extra:
                    self.counts["over_limit_closed"] += 1
                    log("over_limit_closed", key=kid, allowed=rec.max_connections)
                    await self.close(s, ERR_TOO_MANY)
            if self.keys.touch_due(kid):
                await self.keys.touch(kid)

    async def flush(self) -> None:
        """The counts written: each key's usage and each station's minutes. A failed write keeps them for the next."""
        rows = self.usage.take()
        if rows:
            try:
                await self.db.key_usage_add(rows)
            except Exception as exc:
                self.usage.put_back(rows)
                log("db_failed", step="key_usage", error=type(exc).__name__)
        try:
            await self.intake.flush(self.db)
        except Exception as exc:
            log("db_failed", step="station_minutes", error=type(exc).__name__)
        hours, days = self.watch.rows()
        if hours or days:
            try:
                await self.db.station_counts_add(hours, days)
            except Exception as exc:
                log("db_failed", step="station_counts", error=type(exc).__name__)
            else:
                self.watch.written(self.clock())

    async def _chores(self) -> None:
        reported = flushed = self.clock()
        while True:
            await asyncio.sleep(REVALIDATE_S)
            now = self.clock()
            steps = [self.revalidate]
            if now - flushed >= FLUSH_S:
                flushed = now
                steps.append(self.flush)
            if now - self.intake.loaded_at >= RELOAD_S:
                steps.append(self.stations_changed)
            for step in steps:
                try:
                    await step()
                except Exception as exc:
                    log("chore_failed", error=type(exc).__name__)
            if now - reported >= 3600:
                reported = now
                log("summary", **self.health_counts(), intake=self.intake.summary())

    # -- /status and /health ---------------------------------------------------------------------------------------
    def status(self) -> dict:
        now = self.clock()
        return {"stations_connected": sum(1 for t in self.stations.values() if now - t < STATION_LIVE_S),
                "messages_heard_per_hour": self.heard_rate.total(now),
                "messages_per_hour": self.rate.total(now),
                "subscribers_connected": len(self.hub.subscribers),
                "counting_since": self.started if now - self.started < RATE_WINDOW_S else None}

    async def handle_status(self, _request: web.Request) -> web.Response:
        # Two counts, labelled, so they read against the station pages (Luis's Dec 23 list): a station page counts
        # every sentence its station sent; the stream sends only the decoded types, once, after the rules.
        st = self.status()
        lines = [f"stations connected {st['stations_connected']}",
                 f"sentences heard from stations, last hour {st['messages_heard_per_hour']}",
                 f"messages sent on the stream, last hour {st['messages_per_hour']}",
                 f"subscribers connected {st['subscribers_connected']}"]
        if st["counting_since"] is not None:
            since = datetime.fromtimestamp(st["counting_since"], timezone.utc).strftime("%H:%M UTC")
            lines.append(f"counted since the server started at {since}, under an hour ago")
        return web.Response(text="\n".join(lines) + "\n")

    def ships(self, now: float) -> dict[str, tuple[int, int]]:
        """Per station: ships heard in the last hour, and how many of them no other station heard."""
        for ships in self.heard.values():
            while ships and now - next(iter(ships.values())) > SHIPS_WINDOW_S:
                ships.popitem(last=False)
        seen_by: dict[int, int] = {}
        for ships in self.heard.values():
            for m in ships:
                seen_by[m] = seen_by.get(m, 0) + 1
        return {name: (len(ships), sum(1 for m in ships if seen_by[m] == 1)) for name, ships in self.heard.items()}

    async def public_stations(self) -> dict:
        """The public list: every station with its stream on, its state, 7-day uptime and the last hour's ships."""
        now = self.clock()
        stations, offered = await asyncio.gather(self.db.stations_public(), self.db.hosts_offered())
        ships = self.ships(now)
        out = []
        for st in stations:
            state, uptime = station_state(st.last_post_at, now), None
            if st.last_post_at is not None:
                # Uptime counts from the station's first good minute, as its own page does, not from when its row
                # was made: the hours before a new station first sends are not downtime.
                since = (st.first_minute or st.created_at).timestamp()
                window = max(1.0, min(7 * 1440.0, (now - since) / 60))
                uptime = round(min(100.0, 100 * st.minutes_7d / window), 1)
            heard, only = ships.get(st.name, (0, 0))
            out.append({"name": st.name, "slug": slug(st.name), "area": st.area, "state": state,
                        "last_heard": st.last_post_at.astimezone(timezone.utc).isoformat() if st.last_post_at else None,
                        "uptime_7d": uptime, "messages_24h": st.messages_24h,
                        "ships_last_hour": heard, "only_here_last_hour": only})
        return {"stations": out, "hosts_offered": offered,
                "as_of": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
                "ships_counted_since": self.ships_counted_since(now)}

    def ships_counted_since(self, now: float) -> str | None:
        """Ships heard are counted in memory: after a restart the last hour is short, and the pages say since when."""
        if now - self.started >= SHIPS_WINDOW_S:
            return None
        return datetime.fromtimestamp(self.started, timezone.utc).isoformat(timespec="seconds")

    async def handle_stations_json(self, _request: web.Request) -> web.Response:
        now = self.clock()
        if self._public is None or now - self._public[0] >= PUBLIC_CACHE_S:
            try:
                body = json.dumps(await self.public_stations(), separators=(",", ":")).encode()
            except Exception as exc:
                log("db_failed", step="stations_public", error=type(exc).__name__)
                if self._public is None:
                    return web.json_response({"error": "unavailable"}, status=503)
            else:
                self._public = (now, body)
        return web.Response(body=self._public[1], content_type="application/json",
                            headers={"Cache-Control": "public, max-age=60", "Access-Control-Allow-Origin": "*"})

    async def handle_station_page(self, request: web.Request) -> web.Response:
        """GET /stations/<slug>.json: one stream-on station's page, read at most once a minute."""
        f = request.match_info["file"]
        wanted = f[:-5] if f.endswith(".json") else ""
        name = next((r.name for r in self.places.values() if r.active and r.stream_on and slug(r.name) == wanted), None)
        headers = {"Cache-Control": "public, max-age=60", "Access-Control-Allow-Origin": "*"}
        if name is None:
            return web.json_response({"error": "no such station"}, status=404, headers=headers)
        now = self.clock()
        cached = self._pages.get(wanted)
        if cached is None or now - cached[0] >= PUBLIC_CACHE_S:
            try:
                data = await self.db.station_page(name)
            except Exception as exc:
                log("db_failed", step="station_page", error=type(exc).__name__)
                data = None
                if cached is None:
                    return web.json_response({"error": "unavailable"}, status=503, headers=headers)
            else:
                if data is None:
                    return web.json_response({"error": "no such station"}, status=404, headers=headers)
                heard, only = self.ships(now).get(name, (0, 0))
                page = station_page_json(data, now, station_state(data.last_post_at, now), heard, only)
                page["ships_counted_since"] = self.ships_counted_since(now)
                body = json.dumps(page, separators=(",", ":")).encode()
                cached = self._pages[wanted] = (now, body)
                for k in [k for k in self._pages if k not in {slug(n) for n in self.places}]:
                    del self._pages[k]
        return web.Response(body=cached[1], content_type="application/json", headers=headers)

    def health_counts(self) -> dict:
        now = self.clock()
        return {"subscribers": len(self.hub.subscribers), "keys": len(self.hub.by_key),
                "queued": self.feed.qsize() if self.feed is not None else 0,
                "stations_last_hour": sorted(n for n, t in self.stations.items() if now - t < 3600),
                "stations_known": len(self.intake.by_hash),
                **{f"intake_{k}": v for k, v in self.intake.refused.items()},
                **self.cleaner.counts, **self.counts}

    async def handle_health(self, _request: web.Request) -> web.Response:
        c = self.health_counts()
        lines = ["ok"] + [f"{k} {', '.join(v) if isinstance(v, list) else v}" for k, v in c.items()]
        return web.Response(text="\n".join(lines) + "\n")

    # -- start and stop --------------------------------------------------------------------------------------------
    async def handle_key_status(self, request: web.Request) -> web.Response:
        """GET /v1/key: the status of the key in the Authorization header, for its holder (aiswire/key_status.py)."""
        origin = request.headers.get("Origin")
        if request.method == "OPTIONS":
            return web.Response(status=204, headers=ks.cors(origin, preflight=True))
        headers = ks.cors(origin)
        if not self.status_checks.allow("key-status", self.client_address(request), ks.PER_MINUTE, self.clock()):
            return web.json_response({"error": ks.ERR_TOO_OFTEN}, status=429, headers={**headers, "Retry-After": "60"})
        key = ks.bearer(request.headers.get("Authorization"))
        if key is None:
            return web.json_response({"error": ks.ERR_NO_KEY}, status=401,
                                     headers={**headers, "WWW-Authenticate": "Bearer"})
        rec, known = await self.keys.fetch(key_hash(key))
        if not known:
            return web.json_response({"error": ERR_KEY_UNVERIFIED}, status=503, headers=headers)
        if rec is None or rec.revoked:
            return web.json_response({"error": ERR_KEY}, status=401, headers={**headers, "WWW-Authenticate": "Bearer"})
        try:
            st = await self.db.key_status(rec.id)
        except Exception as exc:
            log("db_failed", step="key_status", error=type(exc).__name__)
            return web.json_response({"error": ERR_KEY_UNVERIFIED}, status=503, headers=headers)
        if st is None or st.revoked:   # revoked within the key cache's minute: the database has the last word
            return web.json_response({"error": ERR_KEY}, status=401, headers={**headers, "WWW-Authenticate": "Bearer"})
        log("key_status", key=rec.id)
        answer = ks.view(st, in_use=len(self.hub.by_key.get(rec.id, ())),
                         now=datetime.fromtimestamp(self.clock(), timezone.utc), links=self.links)
        return web.json_response(answer, headers=headers)

    async def handle_reveal(self, request: web.Request) -> web.Response:
        """POST /v1/host/reveal: a host's welcome link, used once (aiswire/hosts.py). The answer holds the station's
        AIS-catcher line and the Host key, made now; nothing of either is kept but their hashes."""
        origin = request.headers.get("Origin")
        if request.method == "OPTIONS":
            return web.Response(status=204, headers=hosts.cors(origin, preflight=True))
        headers = hosts.cors(origin)

        def no(status: int, error: str) -> web.Response:
            return web.json_response({"error": error}, status=status, headers=headers)
        if not self.reveals.allow("reveal", self.client_address(request), hosts.PER_MINUTE, self.clock()):
            return web.json_response({"error": "Too many tries from this address; wait a minute."}, status=429,
                                     headers={**headers, "Retry-After": "60"})
        try:
            body = await request.json()
            token = body.get("token") if isinstance(body, dict) else None
        except Exception:
            token = None
        if not isinstance(token, str) or not hosts.LINK_RE.match(token):
            return no(400, "This isn't a whole welcome link. Open the button in your email again.")
        station_token = STATION_TOKEN_PREFIX + secrets.token_urlsafe(32)
        key = new_key()
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        try:
            got = await self.db.host_invite_use(
                hosts.link_hash(token), station_token_hash=token_hash(station_token), at=now,
                key=NewKey(key_hash=key_hash(key), label="Host key", email=None,
                           max_connections=USE_CONNECTIONS["host"], per_ip_connections=None,
                           max_session_seconds=None, connects_per_ip_per_hour=None, demo=False,
                           terms_version=TERMS_VERSION, use_kind="host"))
        except Exception as exc:
            log("db_failed", step="host_reveal", error=type(exc).__name__)
            return no(503, "We couldn't reach our database. Nothing was used: try again in a minute.")
        if got.state == "unknown":
            return no(404, "This link isn't one we sent. Check you opened the whole link from the email.")
        if got.state == "used":
            return no(410, f"This link was already used, on {hosts.day(got.at)}. If that wasn't you, write to "
                           f"{hosts.SUPPORT} and we'll turn that line and key off and send you a new link.")
        if got.state == "expired":
            return no(410, f"This link ran out on {hosts.day(got.at)}. Reply to the welcome email, or write to "
                           f"{hosts.SUPPORT}, and we'll send a new one.")
        log("host_revealed", station=got.station_id, key=got.key_id)
        await self.stations_changed()
        line = f"-H https://{station_token}@{request.host}{STATION_PATH} gzip on interval 15 response off"
        return web.json_response({"station": got.station, "area": got.area, "line": line, "key": key,
                                  "stream": f"wss://{request.host}{STREAM_PATH}", "notice": INTERIM_NOTICE},
                                 headers=headers)

    async def handle_key_reveal(self, request: web.Request) -> web.Response:
        """POST /v1/key/reveal: an approved request's link, used once (aiswire/key_invites.py). The answer holds the key,
        made now; only its hash is kept."""
        origin = request.headers.get("Origin")
        if request.method == "OPTIONS":
            return web.Response(status=204, headers=hosts.cors(origin, preflight=True))
        headers = hosts.cors(origin)

        def no(status: int, error: str) -> web.Response:
            return web.json_response({"error": error}, status=status, headers=headers)
        if not self.reveals.allow("reveal", self.client_address(request), hosts.PER_MINUTE, self.clock()):
            return web.json_response({"error": "Too many tries from this address; wait a minute."}, status=429,
                                     headers={**headers, "Retry-After": "60"})
        try:
            body = await request.json()
            token = body.get("token") if isinstance(body, dict) else None
        except Exception:
            token = None
        if not isinstance(token, str) or not key_invites.LINK_RE.match(token):
            return no(400, "This isn't a whole link. Open the button in your email again.")
        key = new_key()
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        try:
            got = await self.db.key_invite_use(hosts.link_hash(token), key_hash=key_hash(key),
                                               terms_version=TERMS_VERSION, at=now)
        except Exception as exc:
            log("db_failed", step="key_reveal", error=type(exc).__name__)
            return no(503, "We couldn't reach our database. Nothing was used: try again in a minute.")
        if got.state == "unknown":
            return no(404, "This link isn't one we sent. Check you opened the whole link from the email.")
        if got.state == "used":
            return no(410, f"This link was already used, on {hosts.day(got.at)}. If that wasn't you, write to "
                           f"{hosts.SUPPORT} and we'll turn that key off and send you a new link.")
        if got.state == "expired":
            return no(410, f"This link ran out on {hosts.day(got.at)}. Reply to the email, or write to {hosts.SUPPORT}, "
                           "and we'll send a new one.")
        log("key_revealed", key=got.key_id, use=got.use_kind)
        if got.use_kind == "commercial" and got.email:   # a plan bought before the key existed, as /admin's issue does
            try:
                if await self.db.subscriptions_link_email(got.key_id, got.email):
                    self.keys.forget(got.key_id)
            except Exception as exc:                     # the key is made and must be shown; the operator links the plan
                log("db_failed", step="key_reveal_plan", key=got.key_id, error=type(exc).__name__)
        return web.json_response({
            "key": key, "use": got.use_kind, "connections": got.max_connections,
            "free_until": hosts.day(got.free_until) if got.free_until else None,
            "subscribe": self.links.for_key(got.key_id) if got.use_kind == "commercial" else {},
            "stream": f"wss://{request.host}{STREAM_PATH}", "notice": INTERIM_NOTICE}, headers=headers)

    def app(self) -> web.Application:
        # client_max_size bounds a request body (the intake's posts); a websocket message has its own limit.
        a = web.Application(client_max_size=MAX_BODY)

        async def hsts(_request: web.Request, response: web.StreamResponse) -> None:
            response.headers.setdefault("Strict-Transport-Security", HSTS)
        a.on_response_prepare.append(hsts)
        a.router.add_get(STREAM_PATH, self.handle_stream)
        a.router.add_post(STATION_PATH, self.intake.handle)
        a.router.add_get("/status", self.handle_status)
        a.router.add_get("/stations.json", self.handle_stations_json)
        a.router.add_get("/stations/{file}", self.handle_station_page)
        a.router.add_get("/health", self.handle_health)
        a.router.add_get(ks.KEY_STATUS_PATH, self.handle_key_status)
        a.router.add_route("OPTIONS", ks.KEY_STATUS_PATH, self.handle_key_status)
        a.router.add_post(hosts.REVEAL_PATH, self.handle_reveal)
        a.router.add_route("OPTIONS", hosts.REVEAL_PATH, self.handle_reveal)
        a.router.add_post(key_invites.REVEAL_PATH, self.handle_key_reveal)
        a.router.add_route("OPTIONS", key_invites.REVEAL_PATH, self.handle_key_reveal)
        if self.webhook is not None:
            a.router.add_post(STRIPE_PATH, self.handle_stripe)
        if self.checkout is not None:
            a.router.add_get(SUBSCRIBE_PATH, self.handle_subscribe)
        if self.admin is not None:
            a.add_routes(self.admin.routes())
        return a

    async def start(self, port: int, host: str = "0.0.0.0") -> None:
        self.feed = asyncio.Queue(FEED_QUEUE)
        try:
            await self.intake.reload()
        except Exception as exc:   # the database away at start: the chores and the first post try again
            log("db_failed", step="stations", error=type(exc).__name__)
        runner = web.AppRunner(self.app(), access_log=None, handle_signals=False)
        await runner.setup()
        await web.TCPSite(runner, host, port).start()
        self._runner = runner
        self._tasks = [asyncio.create_task(self._drain_feed()), asyncio.create_task(self._chores())]
        if self.alerts is not None:
            self._tasks.append(asyncio.create_task(self.alerts.run()))   # its own task: a slow send holds nothing up
        if self.reminders is not None:
            self._tasks.append(asyncio.create_task(self.reminders.run()))
        if self.screener is not None:
            self._tasks.append(asyncio.create_task(self.screener.run()))
        log("listening", address=f"{host}:{port}", stream=STREAM_PATH, intake=STATION_PATH,
            admin="on" if self.admin is not None else "off", stations=len(self.intake.by_hash))

    async def stop(self) -> None:
        """Every subscriber told the server is going (1001), the counts written, then the listener closed."""
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*(self.close(s, None, code=1001) for s in list(self.hub.subscribers)),
                             return_exceptions=True)
        try:
            await asyncio.wait_for(self.flush(), 10.0)
        except Exception as exc:
            log("db_failed", step="final_flush", error=type(exc).__name__)
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        for t in list(self._closing):
            t.cancel()
        log("stopped")


async def serve_forever(server: StreamServer, host: str, port: int) -> None:
    task = asyncio.current_task()
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    except (NotImplementedError, RuntimeError):
        pass
    await server.start(port, host=host)
    try:
        await asyncio.Event().wait()
    finally:
        await server.stop()
        await server.db.close()


def admin_from_env() -> AdminConfig | None:
    """Both admin variables, or neither (no /admin). Raises ValueError when only one is set or either is malformed."""
    pw = os.environ.get(ENV_PASSWORD_HASH, "").strip()
    secret = os.environ.get(ENV_SESSION_SECRET, "").strip()
    if not pw and not secret:
        return None
    if not pw or not secret:
        raise ValueError(f"set both {ENV_PASSWORD_HASH} and {ENV_SESSION_SECRET}, or neither (no /admin)")
    parse_password_hash(pw)
    Signer(secret)
    return AdminConfig(password_hash=pw, session_secret=secret)


async def _run(url: str, admin: AdminConfig | None, trust: bool, host: str, port: int, stripe_secret: str | None,
               stripe_key: str | None, links: Links, mailer: "hosts.Send | None" = None) -> None:
    db = await PgDatabase(url).connect()
    await serve_forever(StreamServer(db, admin=admin, trust_client_ip_header=trust, stripe_secret=stripe_secret,
                                     stripe=stripe_api(stripe_key) if stripe_key else None, links=links,
                                     mailer=mailer,
                                     screener=Screener(clock=time.time, log=log) if admin is not None else None), host, port)


def main() -> int:
    url = os.environ.get(ENV_DATABASE_URL, "").strip()
    if not url:
        print(f"aiswire: missing {ENV_DATABASE_URL} (set it as an environment variable)",
              file=sys.stderr)
        return 2
    try:
        PgDatabase(url)   # checks the URL's shape and TLS mode; connects nothing
        admin = admin_from_env()
        links = Links.from_env(os.environ)
        mailer = hosts.mailer_from_env(os.environ)
        stripe_secret = os.environ.get(ENV_WEBHOOK_SECRET, "").strip() or None
        if stripe_secret is not None and not stripe_secret.startswith("whsec_"):
            raise ValueError(f"{ENV_WEBHOOK_SECRET} must be the endpoint's signing secret (whsec_...)")
        stripe_key = os.environ.get(ENV_API_KEY, "").strip() or None
        if stripe_key is not None and not stripe_key.startswith(("rk_", "sk_")):
            raise ValueError(f"{ENV_API_KEY} must be a Stripe API key (rk_... restricted, best)")
    except ValueError as exc:
        print(f"aiswire: {exc}", file=sys.stderr)
        return 2
    if admin is None:
        print(f"aiswire: {ENV_PASSWORD_HASH} unset: no /admin", file=sys.stderr)
    trust = os.environ.get(ENV_TRUST_CLIENT_IP, "1" if os.environ.get("FLY_APP_NAME") else "0").strip() == "1"
    try:
        asyncio.run(_run(url, admin, trust, os.environ.get(ENV_HOST, "0.0.0.0").strip() or "0.0.0.0",
                         int(os.environ.get(ENV_PORT, "8080")), stripe_secret, stripe_key, links, mailer))
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    except Exception as exc:
        print(f"aiswire: could not start ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0
