# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stations' intake: receiving stations post what they hear here, directly (docs/STATIONS.md).

A station's AIS-catcher posts with its built-in HTTP output, one line in its configuration:

    -H https://<token>@<host>/v1/station gzip on interval 15 response off

AIS-catcher sends a token before the @ as an `Authorization: Bearer` header (and `user:password@` or `userpwd` as
Basic; either works here, the token being the password). The host's proxy ends TLS and passes plain HTTP to the
server's public port. A post is AIS-catcher's JSON (`msgs[].nmea`, `msgs[].rxtime`) or plain NMEA lines, gzipped or
not, with or without `Content-Encoding: gzip`.

Each post's good AIS sentences are:

- counted: per station and UTC minute, written to public.station_minutes once a minute, with the station's
  last_post_at (the station's usage);
- handed to the stream, sentence by sentence, only when the station's stream_on is true (the server's feed queue,
  then the station's own decoder, the rules and the subscribers).

Only the SHA-256 of a token is stored (public.stations.token_hash); a token is shown once, when the station is added
on /admin. The station list is re-read every RELOAD_S, and at once (at most once a minute) when an unknown token
arrives. Unknown token: 401. A station turned off (active false): 403. Nothing here may stop the server: a bad post
is answered 4xx and forgotten.
"""
from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import json
import time
import zlib
from datetime import datetime, timezone
from typing import Callable

from aiohttp import web

from .decoder import is_ais

PATH = "/v1/station"

MAX_BODY = 2_000_000          # bytes on the wire; a 15 s post from a busy harbor is tens of KB
MAX_UNZIPPED = 8_000_000      # bytes after gunzip: a small zip bomb stops here
MAX_LINES = 20_000            # sentences in one post
MIN_GAP_S = 1.0               # a station posting faster than this is told to wait (429)
RELOAD_S = 300.0              # the station list re-read from the database
UNKNOWN_RELOAD_S = 60.0       # an unknown token re-reads the list, at most this often
FLUSH_S = 60.0                # minutes written
RXTIME_PAST_S = 900.0         # a sentence's own receive time is used if within this of now
RXTIME_FUTURE_S = 60.0
PENDING_MAX = 200_000         # minutes kept through a long database outage (the newest)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_of(authorization: str | None) -> str | None:
    """The token from `Bearer <token>`, or Basic's password (its user when the password is empty)."""
    if not authorization:
        return None
    scheme, _, value = authorization.strip().partition(" ")
    value = value.strip()
    if scheme.lower() == "bearer":
        return value or None
    if scheme.lower() == "basic":
        try:
            user, _, password = base64.b64decode(value, validate=True).decode("utf-8").partition(":")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return None
        return password or user or None
    return None


def _gunzip(body: bytes) -> bytes:
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(body, MAX_UNZIPPED + 1)
    if len(out) > MAX_UNZIPPED or d.unconsumed_tail:
        raise ValueError("too large unzipped")
    return out


def sentences(body: bytes) -> list[tuple[str, str | None]]:
    """(sentence, rxtime or None) from a post: AIS-catcher's JSON (`msgs[].nmea`, `msgs[].rxtime`), or plain NMEA
    lines (its NMEA protocol). Raises ValueError for anything else."""
    if body[:2] == b"\x1f\x8b":
        body = _gunzip(body)
    text = body.decode("utf-8", "replace").strip()
    out: list[tuple[str, str | None]] = []
    if text.startswith("{"):
        doc = json.loads(text)
        msgs = doc.get("msgs") if isinstance(doc, dict) else None
        if not isinstance(msgs, list):
            raise ValueError("no msgs list")
        for m in msgs:
            if not isinstance(m, dict):
                continue
            nmea = m.get("nmea")
            rx = m.get("rxtime") if isinstance(m.get("rxtime"), str) else None
            for line in nmea if isinstance(nmea, list) else []:
                if isinstance(line, str):
                    out.append((line.strip(), rx))
    else:
        out = [(ln.strip(), None) for ln in text.splitlines() if ln.strip().startswith(("!", "\\"))]
        if not out and text:
            raise ValueError("not NMEA")
    if len(out) > MAX_LINES:
        raise ValueError("too many sentences")
    return out


def rx_epoch(rxtime: str | None, now: float) -> float | None:
    """A sentence's own receive time (AIS-catcher's rxtime, YYYYMMDDHHMMSS, UTC) in epoch seconds, when believable."""
    if not rxtime:
        return None
    try:
        t = datetime.strptime(rxtime[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None
    return t if now - RXTIME_PAST_S <= t <= now + RXTIME_FUTURE_S else None


def minute_of(rxtime: str | None, now: float) -> float:
    """The UTC minute (epoch seconds) a sentence counts for: its own receive time when believable, else the post's
    arrival."""
    t = rx_epoch(rxtime, now)
    t = now if t is None else t
    return t - t % 60


class Station:
    def __init__(self, row):
        self.id: str = row.id
        self.update(row)
        self.last_post = 0.0
        self.posts = 0
        self.good = 0

    def update(self, row) -> None:
        self.name: str = row.name
        self.area: str = row.area
        self.active: bool = row.active
        self.stream_on: bool = row.stream_on


class Intake:
    """The stations, their minutes, and the hand-off to the stream.

    `stations_source()` returns the station rows (aiswire.db.StationRow); `to_stream(name, sentence, rx)` takes one
    good AIS sentence of a stream-on station (rx: its receive time in epoch seconds, or None)."""

    def __init__(self, stations_source: Callable, to_stream: Callable[[str, str, float | None], None],
                 clock: Callable[[], float] = time.time, log: Callable[..., None] = lambda event, **fields: None):
        self.stations_source = stations_source
        self.to_stream = to_stream
        self.clock = clock
        self.log = log
        self.by_hash: dict[str, Station] = {}
        self.loaded = False
        self.loaded_at = 0.0
        self.unknown_reload_at = -1e9
        self.pending: dict[tuple[str, float], int] = {}   # (station id, minute) -> good sentences
        self.last_posts: dict[str, float] = {}            # station id -> last post, not yet written
        self.refused = {"401": 0, "403": 0, "400": 0, "413": 0, "429": 0}

    # -- the station list -----------------------------------------------------------------------------------------------
    def load(self, rows) -> None:
        """Keep each known station's counters; add new ones; drop the ones no longer listed."""
        known = {s.id: s for s in self.by_hash.values()}
        fresh: dict[str, Station] = {}
        for row in rows:
            if not row.token_hash or not row.id:
                continue
            st = known.get(row.id)
            if st is None:
                st = Station(row)
            else:
                st.update(row)
            fresh[row.token_hash] = st
        self.by_hash = fresh
        self.loaded = True

    async def reload(self) -> None:
        self.load(await self.stations_source())
        self.loaded_at = self.clock()

    async def station_for(self, authorization: str | None) -> Station | None:
        token = token_of(authorization)
        if not token:
            return None
        h = token_hash(token)
        st = self.by_hash.get(h)
        now = self.clock()
        if st is None and now - self.unknown_reload_at >= UNKNOWN_RELOAD_S:
            # A station added a moment ago on another machine, or the list not read yet: read it now, once a minute.
            self.unknown_reload_at = now
            try:
                await self.reload()
            except Exception as exc:
                self.log("db_failed", step="stations", error=type(exc).__name__)
            st = self.by_hash.get(h)
        return st

    # -- one post -------------------------------------------------------------------------------------------------------
    def take(self, st: Station, body: bytes) -> int:
        """Count one post's good AIS sentences and, stream on, hand each to the stream; the number counted."""
        now = self.clock()
        good = 0
        for line, rx in sentences(body):
            if not is_ais(line):
                continue
            good += 1
            key = (st.id, minute_of(rx, now))
            self.pending[key] = self.pending.get(key, 0) + 1
            if st.stream_on:
                try:
                    self.to_stream(st.name, line, rx_epoch(rx, now))
                except Exception as exc:
                    self.log("intake_stream_failed", station=st.name, error=type(exc).__name__)
        st.posts += 1
        st.good += good
        st.last_post = now
        self.last_posts[st.id] = now
        return good

    async def handle(self, request: web.Request) -> web.Response:
        st = await self.station_for(request.headers.get("Authorization"))
        if st is None:
            self.refused["401"] += 1
            return web.json_response({"ok": False, "error": "unknown station"}, status=401,
                                     headers={"WWW-Authenticate": 'Bearer realm="aiswire"'})
        if not st.active:
            self.refused["403"] += 1
            return web.json_response({"ok": False, "error": "station turned off"}, status=403)
        now = self.clock()
        if now - st.last_post < MIN_GAP_S:
            self.refused["429"] += 1
            return web.json_response({"ok": False, "error": "too often"}, status=429, headers={"Retry-After": "5"})
        if request.content_length is not None and request.content_length > MAX_BODY:
            self.refused["413"] += 1
            return web.json_response({"ok": False, "error": "too large"}, status=413)
        # With `Content-Encoding: gzip` aiohttp unzips as it reads, and client_max_size (MAX_BODY) holds for the
        # unzipped bytes; a gzip body sent without the header is unzipped in sentences(), up to MAX_UNZIPPED.
        try:
            body = await request.read()
        except web.HTTPRequestEntityTooLarge:
            self.refused["413"] += 1
            return web.json_response({"ok": False, "error": "too large"}, status=413)
        except Exception:
            self.refused["400"] += 1
            return web.json_response({"ok": False, "error": "unreadable body"}, status=400)
        try:
            good = self.take(st, body)
        except (ValueError, UnicodeDecodeError, zlib.error, EOFError, gzip.BadGzipFile):
            self.refused["400"] += 1
            return web.json_response({"ok": False, "error": "not AIS-catcher JSON or NMEA"}, status=400)
        return web.json_response({"ok": True, "messages": good})

    # -- writing the minutes --------------------------------------------------------------------------------------------
    def take_pending(self) -> tuple[list[tuple[str, datetime, int]], dict[str, datetime]]:
        rows = [(sid, datetime.fromtimestamp(m, tz=timezone.utc), n) for (sid, m), n in self.pending.items()]
        last = {sid: datetime.fromtimestamp(t, tz=timezone.utc) for sid, t in self.last_posts.items()}
        self.pending, self.last_posts = {}, {}
        return rows, last

    def put_back(self, rows: list[tuple[str, datetime, int]], last: dict[str, datetime]) -> None:
        """A failed write's rows, kept for the next try (the database adds them up, so nothing counts twice)."""
        for sid, minute, n in rows:
            key = (sid, minute.timestamp())
            self.pending[key] = self.pending.get(key, 0) + n
        for sid, t in last.items():
            self.last_posts[sid] = max(self.last_posts.get(sid, 0.0), t.timestamp())
        if len(self.pending) > PENDING_MAX:   # a long outage: keep the newest minutes
            for key in sorted(self.pending, key=lambda k: k[1])[: len(self.pending) - PENDING_MAX]:
                del self.pending[key]

    async def flush(self, db) -> None:
        rows, last = self.take_pending()
        if not rows and not last:
            return
        try:
            await db.station_minutes_add(rows, last)
        except Exception:
            self.put_back(rows, last)
            raise

    def summary(self) -> dict:
        return {"stations": {s.name: {"posts": s.posts, "good": s.good} for s in self.by_hash.values()},
                "refused": {k: v for k, v in self.refused.items() if v}}
