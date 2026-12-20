# SPDX-License-Identifier: AGPL-3.0-or-later
"""API keys, checked with least privilege (docs/KEYS.md).

The server never issues, stores or revokes keys, and holds no database admin credential. It knows only two Postgres
functions, called over PostgREST with a low-privilege key (STREAM_DB_KEY):

    POST {STREAM_DB_URL}/rest/v1/rpc/stream_key_check  {"p_key_hash": "<sha256 hex>"}
         -> [] or [{"id", "max_connections", "per_ip_connections", "max_session_seconds", "revoked"}]
    POST {STREAM_DB_URL}/rest/v1/rpc/stream_key_seen   {"p_key_hash": "<sha256 hex>"}   (last seen, once a minute)

Each answers only for the exact SHA-256 of a key a client presented. Answers are cached KEY_CACHE_S; during a
database outage a key already known keeps its last answer and an unknown key is asked to retry.
"""
from __future__ import annotations

import hashlib
import ipaddress
import time
from dataclasses import dataclass
from typing import Callable, Protocol
from urllib.parse import urlsplit

import aiohttp

from .protocol import ERR_KEY, ERR_KEY_UNVERIFIED

KEY_CACHE_S = 60.0             # a key's answer, re-asked at most once a minute per key
KEY_CACHE_MAX = 10_000         # unknown keys are cached too (a key-guessing loop never reaches the database each time)
REVALIDATE_S = 30.0            # live keys re-asked: a revoked key's sockets close within about a minute
TOUCH_S = 60.0                 # stream_key_seen, at most once a minute per key
SAY_EVERY_S = 60.0             # a failing database step is logged at most once a minute
DB_TIMEOUT_S = 10.0
DEFAULT_MAX_CONNECTIONS = 2


def key_hash(key: str) -> str:
    """The SHA-256 (hex) of a key as the client sends it: the only form the database holds."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class KeyRecord:
    id: str
    max_connections: int = DEFAULT_MAX_CONNECTIONS
    per_ip_connections: int | None = None     # connections per client address; None = no per-address limit
    max_session_seconds: int | None = None    # longest a connection lasts; None = no limit
    revoked: bool = False


class KeyStore(Protocol):
    async def lookup(self, key_hash: str) -> KeyRecord | None: ...
    async def seen(self, key_hash: str) -> None: ...


def _positive_int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def record_from_row(row: dict) -> KeyRecord:
    return KeyRecord(id=str(row["id"]),
                     max_connections=_positive_int(row.get("max_connections")) or DEFAULT_MAX_CONNECTIONS,
                     per_ip_connections=_positive_int(row.get("per_ip_connections")),
                     max_session_seconds=_positive_int(row.get("max_session_seconds")),
                     revoked=bool(row.get("revoked")))


def check_db_url(url: str) -> str:
    """https only, except a loopback address (the tests' fake PostgREST)."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme == "https" and host:
        return url.rstrip("/")
    if parts.scheme == "http":
        try:
            if host == "localhost" or ipaddress.ip_address(host).is_loopback:
                return url.rstrip("/")
        except ValueError:
            pass
    raise ValueError("STREAM_DB_URL must be an https:// URL")


class PostgrestKeys:
    """The two functions over PostgREST. Never the key or the URL in an error or a repr."""

    def __init__(self, url: str, db_key: str, timeout_s: float = DB_TIMEOUT_S):
        self._base = check_db_url(url) + "/rest/v1/rpc"
        self._headers = {"apikey": db_key, "Authorization": f"Bearer {db_key}", "Content-Type": "application/json"}
        self._timeout = aiohttp.ClientTimeout(total=timeout_s)
        self._session: aiohttp.ClientSession | None = None

    def __repr__(self) -> str:
        return "<PostgrestKeys key=****>"

    def _client(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers=self._headers, timeout=self._timeout)
        return self._session

    async def lookup(self, key_hash: str) -> KeyRecord | None:
        async with self._client().post(f"{self._base}/stream_key_check", json={"p_key_hash": key_hash}) as r:
            if r.status >= 300:
                raise RuntimeError(f"stream_key_check failed: HTTP {r.status}")
            rows = await r.json(content_type=None)
        if not isinstance(rows, list):
            raise RuntimeError("stream_key_check: unexpected answer")
        return record_from_row(rows[0]) if rows else None

    async def seen(self, key_hash: str) -> None:
        async with self._client().post(f"{self._base}/stream_key_seen", json={"p_key_hash": key_hash}) as r:
            if r.status >= 300:
                raise RuntimeError(f"stream_key_seen failed: HTTP {r.status}")

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()


class Keys:
    """The key check, cached KEY_CACHE_S per key. A database outage keeps the last answer for a key already known, so
    a live stream never drops its subscribers for a hiccup; an unknown key during one is asked to retry."""

    def __init__(self, store: KeyStore, clock: Callable[[], float] = time.monotonic,
                 log: Callable[..., None] = lambda event, **fields: None):
        self.store = store
        self.clock = clock
        self.log = log
        self._cache: dict[str, tuple[KeyRecord | None, float]] = {}
        self._touched: dict[str, float] = {}
        self._said: dict[str, float] = {}

    def _say_once(self, what: str, exc: Exception) -> None:
        now = self.clock()
        if now - self._said.get(what, -1e9) >= SAY_EVERY_S:
            self._said[what] = now
            self.log("db_failed", step=what, error=type(exc).__name__)

    async def fetch(self, h: str, fresh: bool = False) -> tuple[KeyRecord | None, bool]:
        """(record or None, known): known is False when the database couldn't answer and nothing was cached."""
        now = self.clock()
        cached = self._cache.get(h)
        if cached is not None and not fresh and now - cached[1] < KEY_CACHE_S:
            return cached[0], True
        try:
            rec = await self.store.lookup(h)
        except Exception as exc:
            self._say_once("stream_key_check", exc)
            return (cached[0], True) if cached is not None else (None, False)
        if len(self._cache) >= KEY_CACHE_MAX:
            self._cache = {k: v for k, v in self._cache.items() if now - v[1] < KEY_CACHE_S}
            if len(self._cache) >= KEY_CACHE_MAX:
                self._cache.clear()
        self._cache[h] = (rec, now)
        return rec, True

    async def check(self, key: str) -> tuple[KeyRecord | None, str | None]:
        rec, known = await self.fetch(key_hash(key))
        if not known:
            return None, ERR_KEY_UNVERIFIED
        if rec is None or rec.revoked:
            return None, ERR_KEY
        return rec, None

    def touch_due(self, key_id: str) -> bool:
        now = self.clock()
        if now - self._touched.get(key_id, -1e9) < TOUCH_S:
            return False
        self._touched[key_id] = now
        return True

    async def touch(self, h: str) -> None:
        try:
            await self.store.seen(h)
        except Exception as exc:
            self._say_once("stream_key_seen", exc)
