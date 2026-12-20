# SPDX-License-Identifier: AGPL-3.0-or-later
"""The live AIS stream server: AISStream's websocket protocol, fed raw NMEA by receiving stations' intake.

Two listeners:

- PORT (8080), public behind the host's TLS proxy: the websocket at /v0/stream (docs/PROTOCOL.md), GET /status
  (one public line: stations connected, messages per hour, subscribers connected) and GET /health.
- INTERNAL_PORT (8081), private network only, never published: POST /internal/feed with the header
  X-Stream-Feed-Secret and the body {"messages": [{"station": "<public name>", "nmea": "<one raw !AIVDM sentence>",
  "rx": <epoch seconds>}]}. Each station's sentences go through its own decoder (aiswire/decoder.py), then the rules
  (aiswire/rules.py, docs/SUPPRESSION.md), then out to every subscriber whose filters want them.

Keys are checked, never issued, here (aiswire/keys.py, docs/KEYS.md). Configuration comes only from the environment:
STREAM_FEED_SECRET, STREAM_DB_URL, STREAM_DB_KEY (required; no defaults), PORT, INTERNAL_PORT, INTERNAL_HOST.

A slow subscriber loses messages rather than holding back anyone else, and one that stays behind is closed.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import signal
import sys
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable

from aiohttp import WSMsgType, web

from .decoder import NmeaDecoder
from .keys import REVALIDATE_S, KeyRecord, Keys, KeyStore, PostgrestKeys, key_hash
from .protocol import (ERR_KEY, ERR_KEY_CHANGED, ERR_TIMEOUT, ERR_TOO_MANY, ERR_TOO_MANY_IP, MAX_CLIENT_MESSAGE,
                       STREAM_PATH, SUBSCRIBE_TIMEOUT_S, Subscription, SubscriptionError, err_session,
                       parse_subscription)
from .rules import Cleaner

# -- configuration (env) -----------------------------------------------------------------------------------------------
ENV_PORT = "PORT"
ENV_HOST = "HOST"
ENV_INTERNAL_PORT = "INTERNAL_PORT"
ENV_INTERNAL_HOST = "INTERNAL_HOST"
ENV_FEED_SECRET = "STREAM_FEED_SECRET"
ENV_DB_URL = "STREAM_DB_URL"
ENV_DB_KEY = "STREAM_DB_KEY"
ENV_TRUST_CLIENT_IP = "TRUST_FLY_CLIENT_IP"   # "1" to read Fly-Client-IP; on by default on a Fly machine

FEED_PATH = "/internal/feed"
FEED_HEADER = "X-Stream-Feed-Secret"
CLIENT_IP_HEADER = "Fly-Client-IP"

# -- limits ------------------------------------------------------------------------------------------------------------
HEARTBEAT_S = 30.0             # websocket pings: a dead client is found and its slot freed
MAX_FEED_BODY = 4_000_000
MAX_BATCH = 5_000
MAX_SENTENCE = 512             # one NMEA sentence is at most 82 characters; a tag block in front adds some
MAX_STATION_NAME = 80
MAX_STATIONS = 1_000           # decoders kept, one per station, least recently heard dropped first
FEED_QUEUE = 20_000            # sentences waiting to be decoded and sent; beyond it the newest are dropped, counted
RX_PAST_S = 900.0              # a sentence's rx is its time_utc if within this of now (else the server's clock)
RX_FUTURE_S = 60.0
SEND_QUEUE = 2_000             # messages waiting for one subscriber's socket
SLOW_CLOSE_S = 30.0            # a subscriber dropping messages this long is closed
STATION_LIVE_S = 300.0         # /status: a station heard in the last 5 minutes is connected
RATE_WINDOW_S = 3600           # /status: messages sent in the last 60 minutes


def log(event: str, **fields) -> None:
    """One structured line per event (JSON). Never a key: a key is named by its row id."""
    try:
        print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields},
                         separators=(",", ":")), flush=True)
    except OSError:
        pass


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def feed_item_ok(item) -> bool:
    """A feed item's shape: {"station": str, "nmea": str, "rx": number (optional)}."""
    if not isinstance(item, dict):
        return False
    station, nmea = item.get("station"), item.get("nmea")
    if not isinstance(station, str) or not 1 <= len(station.strip()) <= MAX_STATION_NAME:
        return False
    if not isinstance(nmea, str) or not 1 <= len(nmea.strip()) <= MAX_SENTENCE:
        return False
    return item.get("rx") is None or _number(item["rx"])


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


class Hub:
    """Every subscriber, each key's live sockets, and each key's sockets per client address. publish() serializes a
    message once and offers it to every subscriber whose filters want it; it never awaits, so no socket can hold back
    another or the feed."""

    def __init__(self):
        self.subscribers: set[Subscriber] = set()
        self.by_key: dict[str, set[Subscriber]] = {}
        self.by_key_ip: dict[tuple[str, str], set[Subscriber]] = {}
        self.slow: list[Subscriber] = []

    def admit(self, s: Subscriber) -> str | None:
        """Add a subscriber if its key has a free slot, overall and for its address (checked and taken with no await
        between); otherwise the error to send."""
        live = self.by_key.get(s.key.id, set())
        if len(live) >= s.key.max_connections:
            return ERR_TOO_MANY
        at_ip = self.by_key_ip.get((s.key.id, s.peer), set())
        if s.key.per_ip_connections is not None and len(at_ip) >= s.key.per_ip_connections:
            return ERR_TOO_MANY_IP
        self.by_key.setdefault(s.key.id, set()).add(s)
        self.by_key_ip.setdefault((s.key.id, s.peer), set()).add(s)
        self.subscribers.add(s)
        return None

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
class StreamServer:
    """The two listeners, the feed's queue, the decoders, the rules and the chores."""

    def __init__(self, store: KeyStore, feed_secret: str, *, clock: Callable[[], float] = time.time,
                 keys_clock: Callable[[], float] = time.monotonic, trust_client_ip_header: bool = False):
        if not feed_secret:
            raise ValueError("a feed secret is required")
        self.keys = Keys(store, clock=keys_clock, log=log)
        self.feed_secret = feed_secret.encode("utf-8")
        self.clock = clock
        self.trust_client_ip_header = trust_client_ip_header
        self.hub = Hub()
        self.cleaner = Cleaner()
        self.decoders: OrderedDict[str, NmeaDecoder] = OrderedDict()
        self._decode_time = 0.0
        self.feed: asyncio.Queue | None = None
        self.counts = {"feed_posts": 0, "feed_refused": 0, "feed_bad": 0, "feed_dropped": 0, "undecoded": 0,
                       "connections": 0, "refused": 0, "slow_closed": 0, "revoked_closed": 0, "session_closed": 0}
        self.stations: dict[str, float] = {}       # public name -> last sentence
        self.rate = RateMeter()
        self._runners: list[web.AppRunner] = []
        self._tasks: list[asyncio.Task] = []
        self._closing: set[asyncio.Task] = set()

    # -- the websocket ---------------------------------------------------------------------------------------------
    def client_address(self, request: web.Request) -> str:
        if self.trust_client_ip_header:
            given = request.headers.get(CLIENT_IP_HEADER, "").strip()
            if given:
                return given
        return request.remote or ""

    async def _refuse(self, ws: web.WebSocketResponse, message: str, peer: str) -> web.WebSocketResponse:
        self.counts["refused"] += 1
        log("refused", peer=peer, reason=message)
        try:
            await ws.send_str(json.dumps({"error": message}))
            await ws.close(code=1008, message=b"")
        except Exception:
            pass
        return ws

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
        rec, err = await self.keys.check(sub.api_key)
        if rec is None:
            return await self._refuse(ws, err or ERR_KEY, peer)
        h = key_hash(sub.api_key)
        s = Subscriber(ws=ws, sub=sub, key=rec, key_hash=h, peer=peer)
        refusal = self.hub.admit(s)
        if refusal is not None:
            return await self._refuse(ws, refusal, peer)
        self.counts["connections"] += 1
        log("connected", key=rec.id, peer=peer, boxes=len(sub.boxes), live=len(self.hub.subscribers))
        if self.keys.touch_due(rec.id):
            self._spawn(self.keys.touch(h))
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
                log("updated", key=rec.id, peer=peer, boxes=len(sub.boxes))
        finally:
            if timer is not None:
                timer.cancel()
            self.hub.remove(s)
            sender.cancel()
            log("disconnected", key=rec.id, peer=peer, sent=s.sent, dropped=s.dropped,
                live=len(self.hub.subscribers))
        return ws

    def _session_over(self, s: Subscriber) -> None:
        if s.closing:
            return
        self.counts["session_closed"] += 1
        log("session_closed", key=s.key.id, peer=s.peer, seconds=s.key.max_session_seconds)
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

    # -- the feed --------------------------------------------------------------------------------------------------
    async def handle_feed(self, request: web.Request) -> web.Response:
        given = request.headers.get(FEED_HEADER, "").encode("utf-8")
        if not hmac.compare_digest(given, self.feed_secret):
            self.counts["feed_refused"] += 1
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        if request.content_length is not None and request.content_length > MAX_FEED_BODY:
            return web.json_response({"ok": False, "error": "too large"}, status=413)
        try:
            doc = json.loads(await request.read())
            items = doc["messages"]
            if not isinstance(items, list):
                raise ValueError
        except web.HTTPRequestEntityTooLarge:
            return web.json_response({"ok": False, "error": "too large"}, status=413)
        except Exception:
            return web.json_response({"ok": False, "error": "expected {\"messages\": [...]}"}, status=400)
        self.counts["feed_posts"] += 1
        queued = dropped = bad = 0
        for item in items[:MAX_BATCH]:
            if not feed_item_ok(item):
                bad += 1
                continue
            try:
                self.feed.put_nowait((item["station"].strip(), item["nmea"].strip(), item.get("rx")))
                queued += 1
            except asyncio.QueueFull:
                dropped += 1
        bad += max(0, len(items) - MAX_BATCH)
        self.counts["feed_bad"] += bad
        self.counts["feed_dropped"] += dropped
        return web.json_response({"ok": True, "queued": queued, "dropped": dropped, "bad": bad}, status=202)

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
        self._decode_time = rx if _number(rx) and now - RX_PAST_S <= rx <= now + RX_FUTURE_S else now
        envelope = self.decoder_for(station).feed(nmea)
        if envelope is None:
            self.counts["undecoded"] += 1   # a fragment awaiting its next part, a bad line, or a type not decoded
            return
        out = self.cleaner.take(station, envelope, now)
        if out is None:
            return
        self.rate.add(now)
        lat, lon = self.cleaner.position(out)
        self.hub.publish(out, lat, lon, now)
        while self.hub.slow:
            s = self.hub.slow.pop()
            if not s.closing:
                self.counts["slow_closed"] += 1
                log("slow_closed", key=s.key.id, peer=s.peer, dropped=s.dropped)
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
        """Every live key re-asked: a revoked or deleted key's sockets closed; stream_key_seen at most once a minute."""
        for kid, live in list(self.hub.by_key.items()):
            if not live:
                continue
            h = next(iter(live)).key_hash
            rec, known = await self.keys.fetch(h, fresh=True)
            if known and (rec is None or rec.revoked):
                for s in list(live):
                    self.counts["revoked_closed"] += 1
                    log("revoked_closed", key=kid, peer=s.peer)
                    await self.close(s, ERR_KEY)
                continue
            if self.keys.touch_due(kid):
                await self.keys.touch(h)

    async def _chores(self) -> None:
        reported = self.clock()
        while True:
            await asyncio.sleep(REVALIDATE_S)
            try:
                await self.revalidate()
            except Exception as exc:
                log("chore_failed", error=type(exc).__name__)
            if self.clock() - reported >= 3600:
                reported = self.clock()
                log("summary", **self.health_counts())

    # -- /status and /health ---------------------------------------------------------------------------------------
    def status(self) -> dict:
        now = self.clock()
        return {"stations_connected": sum(1 for t in self.stations.values() if now - t < STATION_LIVE_S),
                "messages_per_hour": self.rate.total(now),
                "subscribers_connected": len(self.hub.subscribers)}

    async def handle_status(self, _request: web.Request) -> web.Response:
        st = self.status()
        return web.Response(text=f"stations connected {st['stations_connected']}, "
                                 f"messages per hour {st['messages_per_hour']}, "
                                 f"subscribers connected {st['subscribers_connected']}\n")

    def health_counts(self) -> dict:
        now = self.clock()
        return {"subscribers": len(self.hub.subscribers), "keys": len(self.hub.by_key),
                "queued": self.feed.qsize() if self.feed is not None else 0,
                "stations_last_hour": sorted(n for n, t in self.stations.items() if now - t < 3600),
                **self.cleaner.counts, **self.counts}

    async def handle_health(self, _request: web.Request) -> web.Response:
        c = self.health_counts()
        lines = ["ok"] + [f"{k} {', '.join(v) if isinstance(v, list) else v}" for k, v in c.items()]
        return web.Response(text="\n".join(lines) + "\n")

    # -- start and stop --------------------------------------------------------------------------------------------
    def public_app(self) -> web.Application:
        a = web.Application(client_max_size=MAX_CLIENT_MESSAGE)
        a.router.add_get(STREAM_PATH, self.handle_stream)
        a.router.add_get("/status", self.handle_status)
        a.router.add_get("/health", self.handle_health)
        return a

    def internal_app(self) -> web.Application:
        a = web.Application(client_max_size=MAX_FEED_BODY)
        a.router.add_post(FEED_PATH, self.handle_feed)
        a.router.add_get("/health", self.handle_health)
        return a

    async def start(self, port: int, internal_port: int, host: str = "0.0.0.0", internal_host: str = "::") -> None:
        """The public listener on host:port and the feed on internal_host:internal_port (the private network)."""
        self.feed = asyncio.Queue(FEED_QUEUE)
        for application, h, p in ((self.public_app(), host, port), (self.internal_app(), internal_host, internal_port)):
            runner = web.AppRunner(application, access_log=None, handle_signals=False)
            await runner.setup()
            await web.TCPSite(runner, h, p).start()
            self._runners.append(runner)
        self._tasks = [asyncio.create_task(self._drain_feed()), asyncio.create_task(self._chores())]
        log("listening", stream=f"{host}:{port}{STREAM_PATH}", feed=f"[{internal_host}]:{internal_port}{FEED_PATH}")

    async def stop(self) -> None:
        """Every subscriber told the server is going (1001), then the listeners closed."""
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*(self.close(s, None, code=1001) for s in list(self.hub.subscribers)),
                             return_exceptions=True)
        for runner in self._runners:
            await runner.cleanup()
        self._runners = []
        for t in list(self._closing):
            t.cancel()
        log("stopped")


async def serve_forever(server: StreamServer, host: str, port: int, internal_host: str, internal_port: int) -> None:
    task = asyncio.current_task()
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    except (NotImplementedError, RuntimeError):
        pass
    await server.start(port, internal_port, host=host, internal_host=internal_host)
    try:
        await asyncio.Event().wait()
    finally:
        await server.stop()
        store = server.keys.store
        if hasattr(store, "close"):
            await store.close()


def main() -> int:
    feed_secret = os.environ.get(ENV_FEED_SECRET, "").strip()
    db_url = os.environ.get(ENV_DB_URL, "").strip()
    db_key = os.environ.get(ENV_DB_KEY, "").strip()
    missing = [n for n, v in ((ENV_FEED_SECRET, feed_secret), (ENV_DB_URL, db_url), (ENV_DB_KEY, db_key)) if not v]
    if missing:
        print(f"aiswire: missing {', '.join(missing)} (set them as environment variables; docs/DEPLOY.md)",
              file=sys.stderr)
        return 2
    try:
        store = PostgrestKeys(db_url, db_key)
    except ValueError as exc:
        print(f"aiswire: {exc}", file=sys.stderr)
        return 2
    trust = os.environ.get(ENV_TRUST_CLIENT_IP, "1" if os.environ.get("FLY_APP_NAME") else "0").strip() == "1"
    server = StreamServer(store, feed_secret, trust_client_ip_header=trust)
    try:
        asyncio.run(serve_forever(server, os.environ.get(ENV_HOST, "0.0.0.0").strip() or "0.0.0.0",
                                  int(os.environ.get(ENV_PORT, "8080")),
                                  os.environ.get(ENV_INTERNAL_HOST, "::").strip() or "::",
                                  int(os.environ.get(ENV_INTERNAL_PORT, "8081"))))
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    return 0
