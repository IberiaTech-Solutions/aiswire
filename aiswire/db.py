# SPDX-License-Identifier: AGPL-3.0-or-later
"""The server's database: AISWire's own Postgres, reached directly with asyncpg as the role aiswire_server
(supabase/migrations).

Everything the server reads or writes goes through the small interface below (Database), so the tests run the same
checks against a real Postgres when one is reachable and against an in-process stand-in when not
(tests/fake_db.py). The connection string comes from STREAM_DATABASE_URL only; it is never logged or repr'd.

Only hashes are ever sent: a key's or a token's SHA-256. The key or token itself never leaves the server.
"""
from __future__ import annotations

import dataclasses
import ipaddress
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .plans import PAID_GRACE_S, PAID_STATUSES, PLANS, USE_CONNECTIONS, free_until
from .station_page import StationPageData

DB_TIMEOUT_S = 10.0
POOL_MIN = 1
POOL_MAX = 4


@dataclass(frozen=True)
class KeyRow:
    id: str
    max_connections: int
    per_ip_connections: int | None
    max_session_seconds: int | None
    connects_per_ip_per_hour: int | None
    demo: bool
    revoked: bool
    use_kind: str | None = None          # personal, host or commercial; none for keys issued before plans
    free_until: datetime | None = None   # a commercial key's free period's end
    plan: str | None = None              # the paid plan in force (port or coast), from its Stripe subscription
    had_plan: bool = False               # a Stripe subscription on record for it (lapsed: its plan ended, not its free days)


@dataclass(frozen=True)
class KeyCheckout:
    """What a key's checkout link needs: whose it is, its use, its free period's end and any plan in force."""
    id: str
    email: str | None
    use_kind: str | None
    free_until: datetime | None
    revoked: bool
    plan: str | None


@dataclass(frozen=True)
class KeyStatus:
    """What a key's holder may see about it (GET /v1/key, aiswire/key_status.py): never its label, email or name."""
    id: str
    created_at: datetime
    revoked: bool
    use_kind: str | None
    free_until: datetime | None
    terms_version: str | None
    max_connections: int
    per_ip_connections: int | None
    max_session_seconds: int | None
    connects_per_ip_per_hour: int | None
    plan: str | None                 # the paid plan in force, if any
    sub_plan: str | None             # its latest subscription, in force or not
    sub_status: str | None
    sub_period_end: datetime | None
    connections_24h: int
    messages_24h: int
    active_hours_7d: int


@dataclass(frozen=True)
class StationRow:
    id: str
    name: str
    area: str
    token_hash: str
    active: bool
    stream_on: bool
    lat: float | None = None     # the station's own point (private; /admin sets it), for its page's range
    lon: float | None = None
    tz: str = "America/New_York"


@dataclass(frozen=True)
class KeyListing:
    id: str
    label: str
    email: str | None
    name: str | None
    port: str | None
    max_connections: int
    per_ip_connections: int | None
    max_session_seconds: int | None
    connects_per_ip_per_hour: int | None
    demo: bool
    created_at: datetime
    revoked_at: datetime | None
    last_seen_at: datetime | None
    connections_24h: int
    messages_24h: int
    terms_version: str | None = None     # the AISWire terms version it was issued under; none before Dec 20, 2026
    use_kind: str | None = None
    free_until: datetime | None = None
    country: str | None = None
    screened_at: datetime | None = None
    plan: str | None = None              # the paid plan in force, if any
    sub_status: str | None = None        # its latest Stripe subscription's status, if it has one
    active_hours_7d: int = 0             # of the last 168 UTC hours, those in which it was sent at least one message


@dataclass(frozen=True)
class Acceptance:
    """A station's latest acceptance of the host licence (public.station_acceptances; the latest row counts)."""
    accepted_at: datetime
    accepted_by: str
    email: str | None
    terms_version: str
    stream_use: bool
    recorded_at: datetime
    range_shown: bool = False   # the range tick: the station page shows how far it hears only when ticked


@dataclass(frozen=True)
class StationListing:
    id: str
    name: str
    area: str
    active: bool
    stream_on: bool
    created_at: datetime
    last_post_at: datetime | None
    minutes_24h: int
    messages_24h: int
    lat: float | None = None
    lon: float | None = None
    accepted: Acceptance | None = None   # the latest acceptance; the stream flows only when it has the stream use

    @property
    def streaming(self) -> bool:
        return self.active and self.stream_on and self.accepted is not None and self.accepted.stream_use


@dataclass(frozen=True)
class PublicStation:
    """A station on the public list (aiswire.com): active with its stream on, so its name is already public."""
    name: str
    area: str
    created_at: datetime
    last_post_at: datetime | None
    minutes_7d: int       # minutes in the last 7 days with at least one good sentence
    messages_24h: int
    first_minute: datetime | None = None   # its first minute with a good sentence: uptime counts from here, as the
                                           # station page's does (Luis's Dec 23 list: one definition per number)


@dataclass(frozen=True)
class WaitlistRow:
    email: str
    name: str | None
    port: str
    plan: str
    can_host: bool
    created_at: datetime
    project: str | None = None           # their website or project, if they gave one
    id: str = ""
    country: str | None = None           # two letters; requests from before Dec 22, 2026 have none
    invite: "KeyInvite | None" = None    # the latest link sent for it, once it is approved
    note: str | None = None              # the operator's own note, from /admin
    noted_at: datetime | None = None


@dataclass(frozen=True)
class KeyInvite:
    """A link sent for an approved key request (public.key_invites): it shows the key once, until it expires. Only the
    link's SHA-256 is stored; the key is made when it is used."""
    id: int
    use_kind: str
    country: str
    screened_at: datetime
    screen_note: str
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None


@dataclass(frozen=True)
class ReminderDue:
    """A commercial key whose free period is ending and whose holder has never subscribed (aiswire/reminders.py)."""
    id: str
    email: str
    name: str | None
    free_until: datetime


@dataclass(frozen=True)
class KeyRevealed:
    """What using a key link did: "ok" (the key is issued), or "unknown", "used" or "expired" (at: when)."""
    state: str
    at: datetime | None = None
    key_id: str | None = None
    use_kind: str | None = None
    email: str | None = None
    max_connections: int = 0
    free_until: datetime | None = None


@dataclass(frozen=True)
class NewRequest:
    """A key request or a station application, as the operator's alert needs it: never who sent it."""
    kind: str                            # "key" or "station"
    created_at: datetime
    place: str                           # the port or area asked for, or the station's harbor
    use: str | None = None               # a key's use
    can_host: bool = False
    town: str | None = None              # a station's town


@dataclass(frozen=True)
class HostApplication:
    """An application to host a station, from aiswire.com/host (public.host_applications, insert only)."""
    id: int
    created_at: datetime
    name: str
    email: str
    station_name: str | None
    harbor: str
    town: str
    location: str | None                 # where the antenna is: private, for the station's point
    equipment: str | None
    terms_version: str
    stream_use: bool                     # always ticked: the sign-up requires it
    range_shown: bool
    station: str | None = None           # the station approved from it, by name, once it is
    station_id: str | None = None
    invite: "HostInvite | None" = None   # the latest welcome link sent for it, if any


@dataclass(frozen=True)
class HostInvite:
    """A welcome link sent to an approved host (public.host_invites): it reveals the station's line and the Host key
    once, until it expires. Only the link's SHA-256 is stored; the token and the key are made when it is used."""
    id: int
    station_id: str
    country: str
    screened_at: datetime
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None


@dataclass(frozen=True)
class Revealed:
    """What using a welcome link did: "ok" (the station has its new token and the key is issued), or why not:
    "unknown", "used" (at: when) or "expired" (at: when)."""
    state: str
    at: datetime | None = None
    station: str | None = None
    area: str | None = None
    key_id: str | None = None
    station_id: str | None = None


@dataclass(frozen=True)
class NewKey:
    key_hash: str
    label: str
    email: str | None
    max_connections: int
    per_ip_connections: int | None
    max_session_seconds: int | None
    connects_per_ip_per_hour: int | None
    demo: bool
    name: str | None = None      # the key holder's name; none for the demo key
    port: str | None = None      # the port or area the key is for
    terms_version: str | None = None   # the AISWire terms version shown at issue (aiswire/terms.py)
    use_kind: str | None = None        # personal, host or commercial (aiswire/plans.py); none for the demo key
    free_until: datetime | None = None # commercial only: issue + plans.FREE_DAYS
    country: str | None = None         # the holder's country (ISO 3166-1 alpha-2), screened at issue
    screened_at: datetime | None = None   # when the operator searched OFAC's list for the name and company


@dataclass(frozen=True)
class Subscription:
    """A Stripe subscription as the webhook last recorded it (public.stripe_subscriptions)."""
    id: str
    email: str | None
    key_id: str | None
    plan: str | None
    status: str | None
    period_end: datetime | None


class Database(Protocol):
    """What the server needs, and nothing more."""

    # The stream: keys.
    async def key_lookup(self, key_hash: str) -> KeyRow | None: ...
    async def key_seen(self, key_id: str) -> None: ...
    async def key_checkout(self, key_id: str) -> KeyCheckout | None: ...   # a key's checkout link (aiswire/billing.py)
    async def key_usage_add(self, rows: list[tuple[str, datetime, int, int]]) -> None: ...   # key, hour, conns, msgs
    async def key_status(self, key_id: str) -> KeyStatus | None: ...   # what its holder may see (GET /v1/key)
    # The intake: stations.
    async def stations(self) -> list[StationRow]: ...
    async def station_minutes_add(self, rows: list[tuple[str, datetime, int]],
                                  last_posts: dict[str, datetime]) -> None: ...
    # The station page: ships per hour (with range) and per local day, written whole; the page's read.
    async def station_counts_add(self, hours: list[tuple], days: list[tuple]) -> None: ...
    async def station_page(self, name: str) -> "StationPageData | None": ...
    # /admin.
    async def key_issue(self, new: NewKey) -> str: ...
    async def key_revoke(self, key_id: str) -> bool: ...
    async def keys_list(self) -> list[KeyListing]: ...
    # Stripe (the webhook, and /admin linking a subscription bought before its key by the same email).
    async def subscription_link(self, sub_id: str, customer: str | None, email: str | None,
                                key_id: str | None) -> str | None: ...
    async def subscription_status(self, sub_id: str, customer: str | None, plan: str | None, status: str,
                                  period_end: datetime | None, at: datetime) -> str | None: ...
    async def subscriptions_link_email(self, key_id: str, email: str) -> int: ...
    async def subscriptions_unlinked(self) -> list[Subscription]: ...
    async def station_add(self, name: str, area: str, token_hash: str) -> str: ...
    async def station_set(self, station_id: str, *, active: bool | None = None, stream_on: bool | None = None) -> bool: ...
    async def station_point(self, station_id: str, lat: float | None, lon: float | None) -> bool: ...
    async def station_accept(self, station_id: str, *, accepted_at: datetime, accepted_by: str, email: str | None,
                             terms_version: str, stream_use: bool, range_shown: bool = False,
                             application_id: int | None = None) -> bool: ...
    async def stations_list(self) -> list[StationListing]: ...
    # The one email before a commercial key's free period ends (aiswire/reminders.py).
    async def reminders_due(self, after: datetime, before: datetime) -> list[ReminderDue]: ...   # the soonest first
    async def reminded_since(self, since: datetime) -> int: ...
    async def key_reminded(self, key_id: str, at: datetime) -> None: ...
    async def waitlist(self) -> list[WaitlistRow]: ...           # newest first, each with its latest key link
    async def waitlist_note(self, waitlist_id: str, note: str | None, at: datetime) -> None: ...   # None clears it
    # The link that shows an approved request's key (aiswire/key_invites.py): sent from /admin, used once.
    async def key_invite_add(self, waitlist_id: str, token_hash: str, *, use_kind: str, country: str,
                             screened_at: datetime, screen_note: str, expires_at: datetime) -> int: ...
    async def key_invite_use(self, token_hash: str, *, key_hash: str, terms_version: str,
                             at: datetime) -> KeyRevealed: ...
    async def requests_since(self, since: datetime) -> list[NewRequest]: ...   # both forms', oldest first (alerts.py)
    async def host_applications(self) -> list[HostApplication]: ...   # newest first, each with its station if approved
    # The host's welcome link (aiswire/hosts.py): sent from /admin, used once from aiswire.com/host/welcome.
    async def host_invite_add(self, application_id: int, station_id: str, token_hash: str, *, country: str,
                              screened_at: datetime, expires_at: datetime) -> int: ...   # ends earlier unused links
    async def host_invite_use(self, token_hash: str, *, station_token_hash: str, key: NewKey,
                              at: datetime) -> Revealed: ...
    # The public list.
    async def stations_public(self) -> list[PublicStation]: ...
    async def hosts_offered(self) -> int: ...   # waitlist answers that said they could host a station
    async def close(self) -> None: ...


class DuplicateName(ValueError):
    """A station name already taken (names are unique: MetaData.Station names one station)."""


def approved_key(key_hash: str, use_kind: str, *, email: str, name: str | None, port: str, country: str,
                 screened_at: datetime, terms_version: str, at: datetime) -> NewKey:
    """The key an approved request gets when its link is used."""
    return NewKey(key_hash=key_hash, label=(name or email)[:80], email=email, name=name, port=port,
                  max_connections=USE_CONNECTIONS[use_kind], per_ip_connections=None, max_session_seconds=None,
                  connects_per_ip_per_hour=None, demo=False, terms_version=terms_version, use_kind=use_kind,
                  free_until=free_until(at) if use_kind == "commercial" else None, country=country,
                  screened_at=screened_at)


def utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


SUPABASE_CA = Path(__file__).with_name("certs") / "supabase-root-2021.crt"   # Supabase's own root, pinned Dec 21, 2026
SUPABASE_HOSTS = (".supabase.co", ".supabase.com")


def _verifying(cafile: str | None, hostname: bool) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=cafile)   # CERT_REQUIRED; the system's CAs when cafile is None
    ctx.check_hostname = hostname
    return ctx


def check_database_url(url: str) -> tuple[str, object]:
    """(dsn without sslmode or sslrootcert, the ssl argument for asyncpg). postgres:// or postgresql:// only. TLS is
    required except on a loopback address (the tests' throwaway Postgres). The server's certificate is verified:

    - a Supabase host (*.supabase.co, *.supabase.com) against Supabase's own root, bundled in aiswire/certs, whatever
      the sslmode (unset, require, verify-ca or verify-full; verify-ca skips the hostname). Supabase's certificates
      don't chain to a public CA, and require alone would let anyone in the path pose as the database (Dec 21, 2026
      security audit);
    - any other host against sslrootcert when the URL names one, else the system's CAs: verify-full when sslmode is
      unset, and require (encrypted, unverified) only when the URL asks for it.

    The URL's text is never put in an error."""
    parts = urlsplit(url)
    if parts.scheme not in ("postgres", "postgresql") or not parts.hostname:
        raise ValueError("STREAM_DATABASE_URL must be a postgres:// URL")
    query = dict(parse_qsl(parts.query))
    mode = query.pop("sslmode", "")
    rootcert = query.pop("sslrootcert", None)
    rest = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
    if _loopback(parts.hostname) and mode in ("", "disable"):
        return rest, False
    if mode not in ("", "require", "verify-ca", "verify-full"):
        raise ValueError("STREAM_DATABASE_URL: sslmode must be require, verify-ca or verify-full")
    if parts.hostname.endswith(SUPABASE_HOSTS):
        return rest, _verifying(rootcert or str(SUPABASE_CA), hostname=mode != "verify-ca")
    if mode == "require" and rootcert is None:
        return rest, "require"
    return rest, _verifying(rootcert, hostname=mode != "verify-ca")


# A station's messages go to the stream only when its stream is switched on AND its latest recorded acceptance of the
# host licence has the stream use ticked (supabase/migrations/20261221030000_terms.sql). Every read that decides what
# streams, or what is public, uses this one expression.
STREAMS = ("(s.stream_on and coalesce((select a.stream_use from public.station_acceptances a where a.station_id = s.id "
           "order by a.recorded_at desc, a.id desc limit 1), false))")

# The range tick (the host licence, "What is shown publicly"): the latest acceptance has it, or no range is shown,
# even with the station's point set. The page is handed no point without it.
RANGE = ("coalesce((select a.range_shown from public.station_acceptances a where a.station_id = s.id "
         "order by a.recorded_at desc, a.id desc limit 1), false)")

_KEY_COLS = "id, max_connections, per_ip_connections, max_session_seconds, connects_per_ip_per_hour, demo"


def _paid_plan(statuses: int, grace: int) -> str:
    """The paid plan in force for key k: its subscription that Stripe calls active, trialing or past_due, up to its
    period's end plus the grace (parameters $statuses: the statuses, $grace: the grace in seconds; aiswire/plans.py).
    With two in force, the bigger plan (more connections) counts."""
    rank = " ".join(f"when '{p.slug}' then {p.max_connections}" for p in PLANS.values())
    return ("(select s.plan from public.stripe_subscriptions s where s.key_id = k.id and s.plan is not null "
            f"and s.status = any(${statuses}::text[]) and s.period_end > now() - make_interval(secs => ${grace}) "
            f"order by case s.plan {rank} else 0 end desc, s.period_end desc limit 1)")


class PgDatabase:
    """asyncpg against AISWire's Postgres. No prepared-statement cache, so either Supabase's direct connection or its
    pooler (session or transaction mode) works."""

    def __init__(self, url: str, *, timeout_s: float = DB_TIMEOUT_S):
        self._dsn, self._ssl = check_database_url(url)
        self._timeout = timeout_s
        self._pool = None

    def __repr__(self) -> str:
        return "<PgDatabase url=****>"

    async def connect(self) -> "PgDatabase":
        import asyncpg   # imported here: the tests' in-process path runs without it
        self._pool = await asyncpg.create_pool(self._dsn, ssl=self._ssl, min_size=POOL_MIN, max_size=POOL_MAX,
                                               statement_cache_size=0, command_timeout=self._timeout,
                                               timeout=self._timeout,
                                               server_settings={"application_name": "aiswire"})
        return self

    def _p(self):
        if self._pool is None:
            raise RuntimeError("database not connected")
        return self._pool

    # -- keys ----------------------------------------------------------------------------------------------------------
    async def key_lookup(self, key_hash: str) -> KeyRow | None:
        r = await self._p().fetchrow(
            f"select {_KEY_COLS}, revoked_at is not null as revoked, use_kind, free_until, {_paid_plan(2, 3)} as plan, "
            "exists (select 1 from public.stripe_subscriptions s where s.key_id = k.id) as had_plan "
            "from public.stream_keys k where key_hash = $1", key_hash, list(PAID_STATUSES), PAID_GRACE_S)
        if r is None:
            return None
        return KeyRow(id=str(r["id"]), max_connections=r["max_connections"],
                      per_ip_connections=r["per_ip_connections"], max_session_seconds=r["max_session_seconds"],
                      connects_per_ip_per_hour=r["connects_per_ip_per_hour"], demo=r["demo"], revoked=r["revoked"],
                      use_kind=r["use_kind"], free_until=r["free_until"], plan=r["plan"], had_plan=r["had_plan"])

    async def key_checkout(self, key_id: str) -> KeyCheckout | None:
        r = await self._p().fetchrow(
            f"select id, email, use_kind, free_until, revoked_at is not null as revoked, {_paid_plan(2, 3)} as plan "
            "from public.stream_keys k where id = $1::uuid", key_id, list(PAID_STATUSES), PAID_GRACE_S)
        if r is None:
            return None
        return KeyCheckout(id=str(r["id"]), email=r["email"], use_kind=r["use_kind"], free_until=r["free_until"],
                           revoked=r["revoked"], plan=r["plan"])

    async def key_seen(self, key_id: str) -> None:
        await self._p().execute(
            "update public.stream_keys set last_seen_at = now() where id = $1 and revoked_at is null "
            "and (last_seen_at is null or last_seen_at < now() - interval '1 minute')", key_id)

    async def key_usage_add(self, rows: list[tuple[str, datetime, int, int]]) -> None:
        if not rows:
            return
        await self._p().executemany(
            "insert into public.key_usage as u (key_id, hour, connections, messages) values ($1, $2, $3, $4) "
            "on conflict (key_id, hour) do update set connections = u.connections + excluded.connections, "
            "messages = u.messages + excluded.messages",
            [(k, utc(h), c, m) for k, h, c, m in rows])

    async def key_status(self, key_id: str) -> KeyStatus | None:
        r = await self._p().fetchrow(
            "select k.id, k.created_at, k.revoked_at is not null as revoked, k.use_kind, k.free_until, k.terms_version, "
            "k.max_connections, k.per_ip_connections, k.max_session_seconds, k.connects_per_ip_per_hour, "
            f"{_paid_plan(2, 3)} as plan, s.plan as sub_plan, s.status as sub_status, s.period_end as sub_period_end, "
            "(select coalesce(sum(u.connections), 0) from public.key_usage u where u.key_id = k.id "
            "and u.hour >= date_trunc('hour', now()) - interval '23 hours')::bigint as c24, "
            "(select coalesce(sum(u.messages), 0) from public.key_usage u where u.key_id = k.id "
            "and u.hour >= date_trunc('hour', now()) - interval '23 hours')::bigint as m24, "
            "(select count(*) from public.key_usage u7 where u7.key_id = k.id and u7.messages > 0 "
            "and u7.hour >= date_trunc('hour', now()) - interval '167 hours')::int as h7 "
            "from public.stream_keys k left join lateral (select plan, status, period_end "
            "from public.stripe_subscriptions where key_id = k.id order by updated_at desc limit 1) s on true "
            "where k.id = $1::uuid", key_id, list(PAID_STATUSES), PAID_GRACE_S)
        if r is None:
            return None
        return KeyStatus(id=str(r["id"]), created_at=r["created_at"], revoked=r["revoked"], use_kind=r["use_kind"],
                         free_until=r["free_until"], terms_version=r["terms_version"],
                         max_connections=r["max_connections"], per_ip_connections=r["per_ip_connections"],
                         max_session_seconds=r["max_session_seconds"],
                         connects_per_ip_per_hour=r["connects_per_ip_per_hour"], plan=r["plan"],
                         sub_plan=r["sub_plan"], sub_status=r["sub_status"], sub_period_end=r["sub_period_end"],
                         connections_24h=int(r["c24"]), messages_24h=int(r["m24"]), active_hours_7d=r["h7"])

    # -- stations ------------------------------------------------------------------------------------------------------
    async def stations(self) -> list[StationRow]:
        rows = await self._p().fetch(
            f"select s.id, s.name, s.area, s.token_hash, s.active, {STREAMS} as stream_on, s.lat, s.lon, s.tz "
            "from public.stations s order by s.created_at")
        return [StationRow(id=str(r["id"]), name=r["name"], area=r["area"], token_hash=r["token_hash"],
                           active=r["active"], stream_on=r["stream_on"], lat=r["lat"], lon=r["lon"], tz=r["tz"])
                for r in rows]

    async def station_minutes_add(self, rows: list[tuple[str, datetime, int]],
                                  last_posts: dict[str, datetime]) -> None:
        async with self._p().acquire() as con:
            async with con.transaction():
                if rows:
                    await con.executemany(
                        "insert into public.station_minutes as m (station_id, minute, messages) values ($1, $2, $3) "
                        "on conflict (station_id, minute) do update set messages = m.messages + excluded.messages",
                        [(s, utc(t), n) for s, t, n in rows])
                if last_posts:
                    await con.executemany(
                        "update public.stations set last_post_at = greatest(coalesce(last_post_at, $2), $2) "
                        "where id = $1", [(s, utc(t)) for s, t in last_posts.items()])

    async def station_counts_add(self, hours: list[tuple], days: list[tuple]) -> None:
        """An hour or a day is written whole; a smaller count (a restart part way through) never replaces a larger.
        In an hour the ships (with how far) and the checks are each kept whole: the larger ship count's, the larger
        checked count's."""
        import json
        async with self._p().acquire() as con:
            async with con.transaction():
                if hours:
                    await con.executemany(
                        "insert into public.station_hours as h (station_id, hour, ships, placed, sectors, distances, "
                        "checked, bad_mmsi, jumps) values ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7, $8, $9) "
                        "on conflict (station_id, hour) do update set "
                        "ships = greatest(h.ships, excluded.ships), "
                        "placed = case when excluded.ships >= h.ships then excluded.placed else h.placed end, "
                        "sectors = case when excluded.ships >= h.ships then excluded.sectors else h.sectors end, "
                        "distances = case when excluded.ships >= h.ships then excluded.distances else h.distances end, "
                        "checked = greatest(h.checked, excluded.checked), "
                        "bad_mmsi = case when excluded.checked >= h.checked then excluded.bad_mmsi else h.bad_mmsi end, "
                        "jumps = case when excluded.checked >= h.checked then excluded.jumps else h.jumps end",
                        [(s, utc(t), n, p, json.dumps(sec), json.dumps(dist), c, b, j)
                         for s, t, n, p, sec, dist, c, b, j in hours])
                if days:
                    await con.executemany(
                        "insert into public.station_days as d (station_id, day, ships) values ($1, $2, $3) "
                        "on conflict (station_id, day) do update set ships = greatest(d.ships, excluded.ships)",
                        list(days))

    async def station_page(self, name: str) -> StationPageData | None:
        import json
        p = self._p()
        st = await p.fetchrow(
            f"select s.id, s.name, s.area, s.tz, s.created_at, s.last_post_at, case when {RANGE} then s.lat end as lat, "
            f"case when {RANGE} then s.lon end as lon from public.stations s "
            f"where s.name = $1 and s.active and {STREAMS}", name)
        if st is None:
            return None
        totals = await p.fetchrow(
            "select min(minute) as first, count(*)::bigint as n from public.station_minutes "
            "where station_id = $1 and messages > 0", st["id"])
        hourly = await p.fetch(
            "select date_trunc('hour', minute) as h, count(*) filter (where messages > 0)::bigint as n, "
            "coalesce(sum(messages), 0)::bigint as m from public.station_minutes "
            "where station_id = $1 and minute >= now() - interval '31 days' group by 1 order by 1", st["id"])
        ships = await p.fetch(
            "select hour, ships, placed, sectors, distances, checked, bad_mmsi, jumps from public.station_hours "
            "where station_id = $1 and hour >= now() - interval '31 days' order by hour", st["id"])
        days = await p.fetch(
            "select day, ships from public.station_days where station_id = $1 "
            "and day >= (now() - interval '32 days')::date order by day", st["id"])

        def arr(v):
            return json.loads(v) if isinstance(v, str) else list(v or [])
        return StationPageData(
            name=st["name"], area=st["area"], tz=st["tz"], created_at=st["created_at"],
            last_post_at=st["last_post_at"], lat=st["lat"], lon=st["lon"],
            first_minute=totals["first"], minutes_all=int(totals["n"]),
            hourly=[(utc(r["h"]), int(r["n"]), int(r["m"])) for r in hourly],
            ship_hours=[(utc(r["hour"]), r["ships"], r["placed"], arr(r["sectors"]), arr(r["distances"]))
                        for r in ships],
            ship_days=[(r["day"], r["ships"]) for r in days],
            check_hours=[(utc(r["hour"]), r["checked"], r["bad_mmsi"], r["jumps"]) for r in ships])

    # -- /admin --------------------------------------------------------------------------------------------------------
    async def key_issue(self, new: NewKey) -> str:
        return await self._key_insert(self._p(), new)

    @staticmethod
    async def _key_insert(con, new: NewKey) -> str:
        r = await con.fetchval(
            "insert into public.stream_keys (key_hash, label, email, name, port, max_connections, per_ip_connections, "
            "max_session_seconds, connects_per_ip_per_hour, demo, terms_version, terms_accepted_at, use_kind, "
            "free_until, country, screened_at) "
            "values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, case when $11::text is null then null else now() end, "
            "$12, $13, $14, $15) returning id",
            new.key_hash, new.label, new.email, new.name, new.port, new.max_connections, new.per_ip_connections,
            new.max_session_seconds, new.connects_per_ip_per_hour, new.demo, new.terms_version, new.use_kind,
            new.free_until, new.country, new.screened_at)
        return str(r)

    async def key_revoke(self, key_id: str) -> bool:
        status = await self._p().execute(
            "update public.stream_keys set revoked_at = now() where id = $1 and revoked_at is null", key_id)
        return status.endswith(" 1")

    async def keys_list(self) -> list[KeyListing]:
        rows = await self._p().fetch(
            "select k.id, k.label, k.email, k.name, k.port, k.max_connections, k.per_ip_connections, k.max_session_seconds, "
            "k.connects_per_ip_per_hour, k.demo, k.created_at, k.revoked_at, k.last_seen_at, k.terms_version, "
            "k.use_kind, k.free_until, k.country, k.screened_at, "
            f"{_paid_plan(1, 2)} as plan, (select s.status from public.stripe_subscriptions s where s.key_id = k.id "
            "order by s.updated_at desc limit 1) as sub_status, "
            "coalesce(sum(u.connections), 0)::bigint as c24, coalesce(sum(u.messages), 0)::bigint as m24, "
            "(select count(*) from public.key_usage u7 where u7.key_id = k.id and u7.messages > 0 "
            "and u7.hour >= date_trunc('hour', now()) - interval '167 hours')::int as h7 "
            "from public.stream_keys k left join public.key_usage u "
            "on u.key_id = k.id and u.hour >= date_trunc('hour', now()) - interval '23 hours' "
            "group by k.id order by k.revoked_at is not null, k.created_at desc", list(PAID_STATUSES), PAID_GRACE_S)
        return [KeyListing(id=str(r["id"]), label=r["label"], email=r["email"], name=r["name"], port=r["port"],
                           max_connections=r["max_connections"],
                           per_ip_connections=r["per_ip_connections"], max_session_seconds=r["max_session_seconds"],
                           connects_per_ip_per_hour=r["connects_per_ip_per_hour"], demo=r["demo"],
                           created_at=r["created_at"], revoked_at=r["revoked_at"], last_seen_at=r["last_seen_at"],
                           connections_24h=int(r["c24"]), messages_24h=int(r["m24"]),
                           terms_version=r["terms_version"], use_kind=r["use_kind"], free_until=r["free_until"],
                           country=r["country"], screened_at=r["screened_at"], plan=r["plan"],
                           sub_status=r["sub_status"], active_hours_7d=r["h7"]) for r in rows]

    # -- Stripe --------------------------------------------------------------------------------------------------------
    async def subscription_link(self, sub_id: str, customer: str | None, email: str | None,
                                key_id: str | None) -> str | None:
        """A checkout finished: the subscription, who bought it and (from the checkout's client_reference_id) the key
        it pays for, when that names a key. A key once linked is never moved. Returns the linked key, if any."""
        r = await self._p().fetchval(
            "insert into public.stripe_subscriptions as s (id, customer, email, key_id) values ($1, $2, $3, "
            "(select k.id from public.stream_keys k where k.id::text = $4)) on conflict (id) do update set "
            "customer = coalesce(excluded.customer, s.customer), email = coalesce(excluded.email, s.email), "
            "key_id = coalesce(s.key_id, excluded.key_id), updated_at = now() returning key_id",
            sub_id, customer, email, key_id)
        return str(r) if r is not None else None

    async def subscription_status(self, sub_id: str, customer: str | None, plan: str | None, status: str,
                                  period_end: datetime | None, at: datetime) -> str | None:
        """A subscription's plan, status and paid period, from a Stripe event created at `at`; an older event than
        the one already recorded changes nothing. Returns the key it pays for, if linked."""
        r = await self._p().fetchrow(
            "insert into public.stripe_subscriptions as s (id, customer, plan, status, period_end, status_at) "
            "values ($1, $2, $3, $4, $5, $6) on conflict (id) do update set "
            "customer = coalesce(excluded.customer, s.customer), plan = excluded.plan, status = excluded.status, "
            "period_end = excluded.period_end, status_at = excluded.status_at, updated_at = now() "
            "where s.status_at is null or excluded.status_at >= s.status_at returning key_id",
            sub_id, customer, plan, status, period_end, at)
        if r is None:
            r = await self._p().fetchrow("select key_id from public.stripe_subscriptions where id = $1", sub_id)
        return str(r["key_id"]) if r is not None and r["key_id"] is not None else None

    async def subscriptions_link_email(self, key_id: str, email: str) -> int:
        """A key just issued takes any subscription bought with the same email that no key has yet."""
        rows = await self._p().fetch(
            "update public.stripe_subscriptions set key_id = $1, updated_at = now() "
            "where key_id is null and email = $2 returning id", key_id, email.lower())
        return len(rows)

    async def subscriptions_unlinked(self) -> list[Subscription]:
        rows = await self._p().fetch(
            "select id, email, key_id, plan, status, period_end from public.stripe_subscriptions "
            "where key_id is null order by created_at desc")
        return [Subscription(id=r["id"], email=r["email"], key_id=None, plan=r["plan"], status=r["status"],
                             period_end=r["period_end"]) for r in rows]

    async def station_add(self, name: str, area: str, token_hash: str) -> str:
        import asyncpg
        try:
            r = await self._p().fetchval(
                "insert into public.stations (name, area, token_hash) values ($1, $2, $3) returning id",
                name, area, token_hash)
        except asyncpg.UniqueViolationError as exc:
            if "name" in (exc.constraint_name or ""):
                raise DuplicateName(name) from None
            raise
        return str(r)

    async def station_set(self, station_id: str, *, active: bool | None = None, stream_on: bool | None = None) -> bool:
        status = await self._p().execute(
            "update public.stations set active = coalesce($2, active), stream_on = coalesce($3, stream_on) "
            "where id = $1", station_id, active, stream_on)
        return status.endswith(" 1")

    async def station_point(self, station_id: str, lat: float | None, lon: float | None) -> bool:
        status = await self._p().execute(
            "update public.stations set lat = $2, lon = $3 where id = $1", station_id, lat, lon)
        return status.endswith(" 1")

    async def station_accept(self, station_id: str, *, accepted_at: datetime, accepted_by: str, email: str | None,
                             terms_version: str, stream_use: bool, range_shown: bool = False,
                             application_id: int | None = None) -> bool:
        import asyncpg
        try:
            await self._p().execute(
                "insert into public.station_acceptances (station_id, accepted_at, accepted_by, email, terms_version, "
                "stream_use, range_shown, application_id) values ($1, $2, $3, $4, $5, $6, $7, $8)",
                station_id, utc(accepted_at), accepted_by, email, terms_version, stream_use, range_shown,
                application_id)
        except asyncpg.ForeignKeyViolationError:
            return False
        return True

    async def stations_list(self) -> list[StationListing]:
        rows = await self._p().fetch(
            "select s.id, s.name, s.area, s.active, s.stream_on, s.created_at, s.last_post_at, s.lat, s.lon, "
            "count(m.minute)::bigint as n24, coalesce(sum(m.messages), 0)::bigint as m24, "
            "a.accepted_at, a.accepted_by, a.email as a_email, a.terms_version, a.stream_use, a.recorded_at, "
            "a.range_shown "
            "from public.stations s left join public.station_minutes m "
            "on m.station_id = s.id and m.minute >= now() - interval '24 hours' "
            "left join lateral (select * from public.station_acceptances x where x.station_id = s.id "
            "order by x.recorded_at desc, x.id desc limit 1) a on true "
            "group by s.id, a.accepted_at, a.accepted_by, a.email, a.terms_version, a.stream_use, a.recorded_at, "
            "a.range_shown "
            "order by s.created_at")
        return [StationListing(id=str(r["id"]), name=r["name"], area=r["area"], active=r["active"],
                               stream_on=r["stream_on"], created_at=r["created_at"], last_post_at=r["last_post_at"],
                               minutes_24h=int(r["n24"]), messages_24h=int(r["m24"]), lat=r["lat"], lon=r["lon"],
                               accepted=None if r["recorded_at"] is None else Acceptance(
                                   accepted_at=r["accepted_at"], accepted_by=r["accepted_by"], email=r["a_email"],
                                   terms_version=r["terms_version"], stream_use=r["stream_use"],
                                   recorded_at=r["recorded_at"], range_shown=r["range_shown"]))
                for r in rows]

    async def waitlist(self) -> list[WaitlistRow]:
        rows = await self._p().fetch(
            "select w.id, w.email, w.name, w.port, w.plan, w.can_host, w.created_at, w.project, w.country, w.note, w.noted_at, "
            "i.id as i_id, i.use_kind as i_use, i.country as i_country, i.screened_at as i_screened, "
            "i.screen_note as i_note, i.created_at as i_created, i.expires_at as i_expires, i.used_at as i_used "
            "from public.waitlist w left join lateral (select * from public.key_invites x where x.waitlist_id = w.id "
            "order by x.id desc limit 1) i on true order by w.created_at desc")
        return [WaitlistRow(id=str(r["id"]), email=r["email"], name=r["name"], port=r["port"], plan=r["plan"],
                            can_host=r["can_host"], created_at=r["created_at"], project=r["project"],
                            country=r["country"], note=r["note"], noted_at=r["noted_at"],
                            invite=None if r["i_id"] is None else KeyInvite(
                                id=r["i_id"], use_kind=r["i_use"], country=r["i_country"],
                                screened_at=r["i_screened"], screen_note=r["i_note"], created_at=r["i_created"],
                                expires_at=r["i_expires"], used_at=r["i_used"])) for r in rows]

    async def waitlist_note(self, waitlist_id: str, note: str | None, at: datetime) -> None:
        await self._p().execute("update public.waitlist set note = $2, noted_at = $3 where id = $1",
                                waitlist_id, note, None if note is None else utc(at))

    async def key_invite_add(self, waitlist_id: str, token_hash: str, *, use_kind: str, country: str,
                             screened_at: datetime, screen_note: str, expires_at: datetime) -> int:
        async with self._p().acquire() as con:
            async with con.transaction():
                await con.execute("update public.key_invites set expires_at = least(expires_at, now()) "
                                  "where waitlist_id = $1 and used_at is null", waitlist_id)
                return int(await con.fetchval(
                    "insert into public.key_invites (waitlist_id, token_hash, use_kind, country, screened_at, "
                    "screen_note, expires_at) values ($1, $2, $3, $4, $5, $6, $7) returning id",
                    waitlist_id, token_hash, use_kind, country, utc(screened_at), screen_note, utc(expires_at)))

    async def key_invite_use(self, token_hash: str, *, key_hash: str, terms_version: str,
                             at: datetime) -> KeyRevealed:
        """One transaction: the link (locked), the key, and the link marked used. Everything about the key but its
        hash comes from the request and the approval; its free period starts now."""
        async with self._p().acquire() as con:
            async with con.transaction():
                r = await con.fetchrow(
                    "select i.id, i.use_kind, i.country, i.screened_at, i.expires_at, i.used_at, w.email, w.name, w.port "
                    "from public.key_invites i join public.waitlist w on w.id = i.waitlist_id "
                    "where i.token_hash = $1 for update of i", token_hash)
                if r is None:
                    return KeyRevealed("unknown")
                if r["used_at"] is not None:
                    return KeyRevealed("used", at=r["used_at"])
                if r["expires_at"] <= at:
                    return KeyRevealed("expired", at=r["expires_at"])
                new = approved_key(key_hash, r["use_kind"], email=r["email"], name=r["name"], port=r["port"],
                                   country=r["country"], screened_at=r["screened_at"], terms_version=terms_version,
                                   at=utc(at))
                key_id = await self._key_insert(con, new)
                await con.execute("update public.key_invites set used_at = $2, key_id = $3 where id = $1",
                                  r["id"], utc(at), key_id)
                return KeyRevealed("ok", at=at, key_id=key_id, use_kind=new.use_kind, email=new.email,
                                   max_connections=new.max_connections, free_until=new.free_until)

    async def reminders_due(self, after: datetime, before: datetime) -> list[ReminderDue]:
        rows = await self._p().fetch(
            "select k.id, k.email, k.name, k.free_until from public.stream_keys k where k.use_kind = 'commercial' "
            "and not k.demo and k.revoked_at is null and k.reminded_at is null and k.email is not null "
            "and k.free_until > $1 and k.free_until <= $2 "
            "and not exists (select 1 from public.stripe_subscriptions s where s.key_id = k.id) "
            "order by k.free_until, k.created_at, k.id", after, before)
        return [ReminderDue(id=str(r["id"]), email=r["email"], name=r["name"], free_until=r["free_until"]) for r in rows]

    async def reminded_since(self, since: datetime) -> int:
        return int(await self._p().fetchval("select count(*) from public.stream_keys where reminded_at > $1", since))

    async def key_reminded(self, key_id: str, at: datetime) -> None:
        await self._p().execute("update public.stream_keys set reminded_at = $2 where id = $1", key_id, utc(at))

    async def requests_since(self, since: datetime) -> list[NewRequest]:
        rows = await self._p().fetch(
            "select 'key' as kind, created_at, port as place, plan as use, can_host, null as town "
            "from public.waitlist where created_at >= $1 union all "
            "select 'station', created_at, harbor, null, false, town "
            "from public.host_applications where created_at >= $1 order by created_at", since)
        return [NewRequest(kind=r["kind"], created_at=r["created_at"], place=r["place"], use=r["use"],
                           can_host=r["can_host"], town=r["town"]) for r in rows]

    async def stations_public(self) -> list[PublicStation]:
        rows = await self._p().fetch(
            "select s.name, s.area, s.created_at, s.last_post_at, "
            "count(m.minute) filter (where m.messages > 0 and m.minute >= now() - interval '7 days')::bigint as n7, "
            "coalesce(sum(m.messages) filter (where m.minute >= now() - interval '24 hours'), 0)::bigint as m24, "
            "(select min(f.minute) from public.station_minutes f where f.station_id = s.id and f.messages > 0) as first "
            "from public.stations s left join public.station_minutes m "
            "on m.station_id = s.id and m.minute >= now() - interval '7 days' "
            f"where s.active and {STREAMS} group by s.id order by s.created_at")
        return [PublicStation(name=r["name"], area=r["area"], created_at=r["created_at"],
                              last_post_at=r["last_post_at"], minutes_7d=int(r["n7"]), messages_24h=int(r["m24"]),
                              first_minute=r["first"])
                for r in rows]

    async def host_applications(self) -> list[HostApplication]:
        rows = await self._p().fetch(
            "select h.*, st.id as station_id, st.name as station, i.id as i_id, i.station_id as i_station, "
            "i.country as i_country, i.screened_at as i_screened, i.created_at as i_created, "
            "i.expires_at as i_expires, i.used_at as i_used "
            "from public.host_applications h "
            "left join lateral (select s.id, s.name from public.station_acceptances a join public.stations s "
            "on s.id = a.station_id where a.application_id = h.id order by a.id limit 1) st on true "
            "left join lateral (select * from public.host_invites x where x.application_id = h.id "
            "order by x.id desc limit 1) i on true "
            "order by h.created_at desc, h.id desc")
        return [HostApplication(id=r["id"], created_at=r["created_at"], name=r["name"], email=r["email"],
                                station_name=r["station_name"], harbor=r["harbor"], town=r["town"],
                                location=r["location"], equipment=r["equipment"], terms_version=r["terms_version"],
                                stream_use=r["stream_use"], range_shown=r["range_shown"], station=r["station"],
                                station_id=str(r["station_id"]) if r["station_id"] else None,
                                invite=HostInvite(id=r["i_id"], station_id=str(r["i_station"]), country=r["i_country"],
                                                  screened_at=r["i_screened"], created_at=r["i_created"],
                                                  expires_at=r["i_expires"], used_at=r["i_used"])
                                if r["i_id"] is not None else None)
                for r in rows]

    async def host_invite_add(self, application_id: int, station_id: str, token_hash: str, *, country: str,
                              screened_at: datetime, expires_at: datetime) -> int:
        async with self._p().acquire() as con:
            async with con.transaction():
                await con.execute(
                    "update public.host_invites set expires_at = least(expires_at, now()) "
                    "where application_id = $1 and used_at is null", application_id)
                return int(await con.fetchval(
                    "insert into public.host_invites (application_id, station_id, token_hash, country, screened_at, "
                    "expires_at) values ($1, $2, $3, $4, $5, $6) returning id",
                    application_id, station_id, token_hash, country, utc(screened_at), utc(expires_at)))

    async def host_invite_use(self, token_hash: str, *, station_token_hash: str, key: NewKey,
                              at: datetime) -> Revealed:
        """One transaction: the link (locked), then the station's new token, the Host key, and the link marked used.
        The key's email, name, country and screening come from the application and the link, not from the caller."""
        async with self._p().acquire() as con:
            async with con.transaction():
                r = await con.fetchrow(
                    "select i.id, i.station_id, i.country, i.screened_at, i.expires_at, i.used_at, h.email, h.name, "
                    "s.name as station, s.area from public.host_invites i "
                    "join public.host_applications h on h.id = i.application_id "
                    "join public.stations s on s.id = i.station_id where i.token_hash = $1 for update of i",
                    token_hash)
                if r is None:
                    return Revealed("unknown")
                if r["used_at"] is not None:
                    return Revealed("used", at=r["used_at"])
                if r["expires_at"] <= at:
                    return Revealed("expired", at=r["expires_at"])
                await con.execute("update public.stations set token_hash = $2 where id = $1",
                                  r["station_id"], station_token_hash)
                key_id = await self._key_insert(con, dataclasses.replace(
                    key, email=r["email"], name=r["name"], country=r["country"], screened_at=r["screened_at"]))
                await con.execute("update public.host_invites set used_at = $2, key_id = $3 where id = $1",
                                  r["id"], utc(at), key_id)
                return Revealed("ok", at=at, station=r["station"], area=r["area"], key_id=key_id,
                                station_id=str(r["station_id"]))

    async def hosts_offered(self) -> int:
        return int(await self._p().fetchval("select count(*) from public.waitlist where can_host"))

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
