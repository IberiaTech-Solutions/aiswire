# SPDX-License-Identifier: AGPL-3.0-or-later
"""API keys, checked (docs/KEYS.md).

A key is issued on the server's own /admin page (aiswire/admin.py) and shown once; the database holds only its
SHA-256 (public.stream_keys). A commercial key lapses at the end of its free period unless a paid plan is in force (aiswire/plans.py); a paid plan
raises its connections to the plan's. Here a presented key is hashed and looked up through the Database interface
(aiswire/db.py). Answers are cached KEY_CACHE_S; during a database outage a key already known keeps its last answer
and an unknown key is asked to retry.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from .plans import PLANS
from .protocol import ERR_KEY, ERR_KEY_LAPSED, ERR_KEY_PLAN_ENDED, ERR_KEY_UNVERIFIED

KEY_PREFIX = "aw_"
KEY_CACHE_S = 60.0             # a key's answer, re-asked at most once a minute per key
KEY_CACHE_MAX = 10_000         # unknown keys are cached too (a key-guessing loop never reaches the database each time)
REVALIDATE_S = 30.0            # live keys re-asked: a revoked key's sockets close within about a minute
TOUCH_S = 60.0                 # last_seen_at, at most once a minute per key
SAY_EVERY_S = 60.0             # a failing database step is logged at most once a minute
DEFAULT_MAX_CONNECTIONS = 2


def key_hash(key: str) -> str:
    """The SHA-256 (hex) of a key as the client sends it: the only form the database holds."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def new_key() -> str:
    """A new key: "aw_" and 32 random bytes, base64url without padding. Shown once, never stored."""
    return KEY_PREFIX + base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")


@dataclass(frozen=True)
class KeyRecord:
    id: str
    max_connections: int = DEFAULT_MAX_CONNECTIONS
    per_ip_connections: int | None = None         # connections per client address; None = no per-address limit
    max_session_seconds: int | None = None        # longest a connection lasts; None = no limit
    revoked: bool = False
    connects_per_ip_per_hour: int | None = None   # new connections per client address in any hour; None = no limit
    demo: bool = False
    lapses_at: float | None = None                # a commercial key with no paid plan: its free period's end (epoch)
    plan: str | None = None                       # the paid plan in force, if any
    had_plan: bool = False                        # a plan was recorded for it once (lapsed: that plan has ended)

    def lapsed(self, now: float) -> bool:
        return self.lapses_at is not None and now >= self.lapses_at

    @property
    def lapsed_error(self) -> str:
        """What a lapsed key is told: its plan ended (cancelled or unpaid), or its free days did."""
        return ERR_KEY_PLAN_ENDED if self.had_plan else ERR_KEY_LAPSED


class KeyStore(Protocol):
    async def key_lookup(self, key_hash: str): ...
    async def key_seen(self, key_id: str) -> None: ...


def _positive_int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def record_from_row(row) -> KeyRecord:
    """A KeyRecord from the database's row (aiswire.db.KeyRow, or any object with the same attributes)."""
    plan = PLANS.get(getattr(row, "plan", None) or "")
    conns = _positive_int(row.max_connections) or DEFAULT_MAX_CONNECTIONS
    lapses_at = None
    if getattr(row, "use_kind", None) == "commercial" and plan is None:
        free_until = getattr(row, "free_until", None)
        lapses_at = free_until.timestamp() if free_until is not None else 0.0   # no period recorded: lapsed
    return KeyRecord(id=str(row.id),
                     max_connections=max(conns, plan.max_connections) if plan else conns,
                     per_ip_connections=_positive_int(row.per_ip_connections),
                     max_session_seconds=_positive_int(row.max_session_seconds),
                     revoked=bool(row.revoked),
                     connects_per_ip_per_hour=_positive_int(row.connects_per_ip_per_hour),
                     demo=bool(row.demo), lapses_at=lapses_at, plan=plan.slug if plan else None,
                     had_plan=bool(getattr(row, "had_plan", False)))


class Keys:
    """The key check, cached KEY_CACHE_S per key. A database outage keeps the last answer for a key already known, so
    a live stream never drops its subscribers for a hiccup; an unknown key during one is asked to retry."""

    def __init__(self, store: KeyStore, clock: Callable[[], float] = time.monotonic,
                 log: Callable[..., None] = lambda event, **fields: None, wall: Callable[[], float] = time.time):
        self.store = store
        self.clock = clock
        self.wall = wall          # the calendar time, for a free period's end (clock is for the cache only)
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
            row = await self.store.key_lookup(h)
        except Exception as exc:
            self._say_once("key_lookup", exc)
            return (cached[0], True) if cached is not None else (None, False)
        rec = record_from_row(row) if row is not None else None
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
        if rec.lapsed(self.wall()):
            return None, rec.lapsed_error
        return rec, None

    def forget(self, key_id: str) -> None:
        """Drop every cached answer for one key (revoked on /admin: its next connection asks the database)."""
        self._cache = {h: v for h, v in self._cache.items() if v[0] is None or v[0].id != key_id}

    def touch_due(self, key_id: str) -> bool:
        now = self.clock()
        if now - self._touched.get(key_id, -1e9) < TOUCH_S:
            return False
        self._touched[key_id] = now
        return True

    async def touch(self, key_id: str) -> None:
        try:
            await self.store.key_seen(key_id)
        except Exception as exc:
            self._say_once("key_seen", exc)
