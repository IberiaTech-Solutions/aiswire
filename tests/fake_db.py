# SPDX-License-Identifier: AGPL-3.0-or-later
"""The in-process stand-in for AISWire's database: the same interface as aiswire.db.PgDatabase, held in memory, with
the same rules the schema enforces that the server relies on (unique names and hashes, limits' ranges, revoke as an
update, usage added up). tests/test_db.py runs one set of checks against both, so the two cannot drift apart.

FlakyDatabase wraps either one: `down` makes every call fail as a lost connection would, and `session_override`
shortens a key's session limit for the end-to-end run (the schema allows 60 seconds at the least)."""
from __future__ import annotations

import dataclasses
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from aiswire.db import (Acceptance, DuplicateName, HostApplication, HostInvite, KeyCheckout, KeyInvite, KeyRevealed, KeyListing, KeyRow, KeyStatus, NewKey, NewRequest,
                        approved_key, PublicStation, ReminderDue, Revealed, StationListing, StationRow, Subscription, WaitlistRow, utc)
from aiswire.plans import PAID_GRACE_S, PAID_STATUSES, PLANS
from aiswire.station_page import StationPageData


def now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class _Key:
    id: str
    new: NewKey
    created_at: datetime
    revoked_at: datetime | None = None
    last_seen_at: datetime | None = None
    reminded_at: datetime | None = None


@dataclass
class _Station:
    id: str
    name: str
    area: str
    token_hash: str
    active: bool = True
    stream_on: bool = False
    created_at: datetime = field(default_factory=now)
    last_post_at: datetime | None = None
    lat: float | None = None
    lon: float | None = None
    tz: str = "America/New_York"
    acceptances: list[Acceptance] = field(default_factory=list)   # append only; the last counts

    @property
    def streams(self) -> bool:
        """The schema's STREAMS: switched on and the latest acceptance has the stream use ticked."""
        return self.stream_on and bool(self.acceptances) and self.acceptances[-1].stream_use

    @property
    def range_shown(self) -> bool:
        """The schema's RANGE: the latest acceptance has the range tick."""
        return bool(self.acceptances) and self.acceptances[-1].range_shown


async def accept(db, station_id: str, stream_use: bool = True, by: str = "A test host",
                 range_shown: bool = False) -> bool:
    """Record a host's acceptance of the licence for a station, as /admin does (either database)."""
    return await db.station_accept(station_id, accepted_at=now(), accepted_by=by, email=None, terms_version="2",
                                   stream_use=stream_use, range_shown=range_shown)


RANGES = {"max_connections": (1, 100), "per_ip_connections": (1, 100), "max_session_seconds": (60, 86400),
          "connects_per_ip_per_hour": (1, 3600)}


class MemoryDatabase:
    def __init__(self):
        self.keys: dict[str, _Key] = {}
        self.stations_: dict[str, _Station] = {}
        self.key_invites: list[dict] = []
        self.minutes: dict[tuple[str, datetime], int] = {}
        # (station, hour) -> (ships, placed, sectors, dists, checked, bad_mmsi, jumps)
        self.ship_hours: dict[tuple[str, datetime], tuple] = {}
        self.ship_days: dict[tuple[str, object], int] = {}
        self.usage: dict[tuple[str, datetime], list[int]] = {}
        self.waitlist_: list[WaitlistRow] = []
        self.hosts_: list[HostApplication] = []
        self.approved: dict[int, str] = {}   # application id -> the station approved from it
        self.invites: list[dict] = []        # public.host_invites rows
        self.subs: dict[str, dict] = {}     # sub id -> its stripe_subscriptions row
        self.calls: list[tuple[str, tuple]] = []
        self.closed = False

    def _call(self, name: str, *args) -> None:
        self.calls.append((name, args))

    # -- keys ----------------------------------------------------------------------------------------------------------
    async def key_lookup(self, key_hash: str) -> KeyRow | None:
        self._call("key_lookup", key_hash)
        for k in self.keys.values():
            if k.new.key_hash == key_hash:
                n = k.new
                return KeyRow(id=k.id, max_connections=n.max_connections, per_ip_connections=n.per_ip_connections,
                              max_session_seconds=n.max_session_seconds,
                              connects_per_ip_per_hour=n.connects_per_ip_per_hour, demo=n.demo,
                              revoked=k.revoked_at is not None, use_kind=n.use_kind, free_until=n.free_until,
                              plan=self._paid_plan(k.id),
                              had_plan=any(s["key_id"] == k.id for s in self.subs.values()))
        return None

    async def key_checkout(self, key_id: str) -> KeyCheckout | None:
        self._call("key_checkout", key_id)
        k = self.keys.get(key_id)
        if k is None:
            return None
        return KeyCheckout(id=k.id, email=k.new.email, use_kind=k.new.use_kind, free_until=k.new.free_until,
                           revoked=k.revoked_at is not None, plan=self._paid_plan(k.id))

    def _paid_plan(self, key_id: str) -> str | None:
        """The schema's _PAID_PLAN."""
        floor = now() - timedelta(seconds=PAID_GRACE_S)
        paid = [s for s in self.subs.values() if s["key_id"] == key_id and s["plan"] and s["status"] in PAID_STATUSES
                and s["period_end"] is not None and s["period_end"] > floor]
        return max(paid, key=lambda s: (PLANS[s["plan"]].max_connections, s["period_end"]))["plan"] if paid else None

    async def key_seen(self, key_id: str) -> None:
        self._call("key_seen", key_id)
        k = self.keys.get(key_id)
        t = now()
        if k is not None and k.revoked_at is None and (k.last_seen_at is None
                                                        or k.last_seen_at < t - timedelta(minutes=1)):
            k.last_seen_at = t

    async def key_usage_add(self, rows) -> None:
        self._call("key_usage_add", rows)
        for key_id, hour, c, m in rows:
            if key_id not in self.keys:
                raise ValueError("foreign key: no such key")
            if utc(hour).timestamp() % 3600:
                raise ValueError("hour not on the hour")
            cell = self.usage.setdefault((key_id, utc(hour)), [0, 0])
            cell[0] += c
            cell[1] += m

    # -- stations ------------------------------------------------------------------------------------------------------
    async def stations(self) -> list[StationRow]:
        self._call("stations")
        return [StationRow(id=s.id, name=s.name, area=s.area, token_hash=s.token_hash, active=s.active,
                           stream_on=s.streams, lat=s.lat, lon=s.lon, tz=s.tz)
                for s in sorted(self.stations_.values(), key=lambda s: s.created_at)]

    async def station_minutes_add(self, rows, last_posts) -> None:
        self._call("station_minutes_add", rows, last_posts)
        for sid, minute, n in rows:
            if sid not in self.stations_:
                raise ValueError("foreign key: no such station")
            if utc(minute).timestamp() % 60:
                raise ValueError("minute not on the minute")
            key = (sid, utc(minute))
            self.minutes[key] = self.minutes.get(key, 0) + n
        for sid, t in last_posts.items():
            s = self.stations_.get(sid)
            if s is not None:
                s.last_post_at = max(s.last_post_at or utc(t), utc(t))

    async def station_counts_add(self, hours, days) -> None:
        self._call("station_counts_add", hours, days)
        for sid, hour, ships, placed, sectors, dists, checked, bad, jumps in hours:
            if sid not in self.stations_:
                raise ValueError("foreign key: no such station")
            if utc(hour).timestamp() % 3600:
                raise ValueError("hour not on the hour")
            if min(checked, bad, jumps) < 0 or bad + jumps > checked:
                raise ValueError("check: station_hours_checks_within")
            old =self.ship_hours.get((sid, utc(hour)))
            new = (ships, placed, list(sectors), list(dists), checked, bad, jumps)
            if old is not None:
                new = (new[:4] if ships >= old[0] else old[:4]) + (new[4:] if checked >= old[4] else old[4:])
            self.ship_hours[(sid, utc(hour))] = new
        for sid, day, ships in days:
            if sid not in self.stations_:
                raise ValueError("foreign key: no such station")
            self.ship_days[(sid, day)] = max(self.ship_days.get((sid, day), 0), ships)

    async def station_page(self, name: str):
        self._call("station_page", name)
        s = next((s for s in self.stations_.values() if s.name == name and s.active and s.streams), None)
        if s is None:
            return None
        t = now()
        mine = {m: n for (sid, m), n in self.minutes.items() if sid == s.id}
        good = sorted(m for m, n in mine.items() if n > 0)
        hourly: dict[datetime, list[int]] = {}
        for m, n in mine.items():
            if m >= t - timedelta(days=31):
                cell = hourly.setdefault(m.replace(minute=0, second=0, microsecond=0), [0, 0])
                cell[0] += 1 if n > 0 else 0
                cell[1] += n
        ships = sorted((h, *v) for (sid, h), v in self.ship_hours.items()
                       if sid == s.id and h >= t - timedelta(days=31))
        days = sorted((d, n) for (sid, d), n in self.ship_days.items() if sid == s.id)
        return StationPageData(name=s.name, area=s.area, tz=s.tz, created_at=s.created_at,
                               last_post_at=s.last_post_at, lat=s.lat if s.range_shown else None,
                               lon=s.lon if s.range_shown else None,
                               first_minute=good[0] if good else None, minutes_all=len(good),
                               hourly=[(h, c[0], c[1]) for h, c in sorted(hourly.items())],
                               ship_hours=[r[:5] for r in ships], ship_days=days,
                               check_hours=[(r[0], *r[5:]) for r in ships])

    # -- /admin --------------------------------------------------------------------------------------------------------
    async def key_issue(self, new: NewKey) -> str:
        self._call("key_issue", new)
        if any(k.new.key_hash == new.key_hash for k in self.keys.values()):
            raise ValueError("unique: key_hash")
        for name, (lo, hi) in RANGES.items():
            v = getattr(new, name)
            if v is not None and not lo <= v <= hi:
                raise ValueError(f"check: {name}")
        if new.use_kind is not None and new.use_kind not in ("personal", "host", "commercial"):
            raise ValueError("check: use_kind")
        if (new.use_kind == "commercial") != (new.free_until is not None):
            raise ValueError("check: stream_keys_free_period")
        if new.use_kind is not None and (new.screened_at is None or new.country is None):
            raise ValueError("check: stream_keys_screened")
        key_id = str(uuid.uuid4())
        self.keys[key_id] = _Key(id=key_id, new=new, created_at=now())
        return key_id

    async def key_revoke(self, key_id: str) -> bool:
        self._call("key_revoke", key_id)
        k = self.keys.get(key_id)
        if k is None or k.revoked_at is not None:
            return False
        k.revoked_at = now()
        return True

    async def keys_list(self) -> list[KeyListing]:
        self._call("keys_list")
        since = now().replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
        since7 = since - timedelta(hours=144)
        out = []
        for k in sorted(self.keys.values(), key=lambda k: (k.revoked_at is not None, -k.created_at.timestamp())):
            cells = [v for (kid, h), v in self.usage.items() if kid == k.id and h >= since]
            n = k.new
            out.append(KeyListing(id=k.id, label=n.label, email=n.email, name=n.name, port=n.port,
                                  max_connections=n.max_connections,
                                  per_ip_connections=n.per_ip_connections, max_session_seconds=n.max_session_seconds,
                                  connects_per_ip_per_hour=n.connects_per_ip_per_hour, demo=n.demo,
                                  created_at=k.created_at, revoked_at=k.revoked_at, last_seen_at=k.last_seen_at,
                                  connections_24h=sum(c for c, _ in cells), messages_24h=sum(m for _, m in cells),
                                  terms_version=n.terms_version, use_kind=n.use_kind, free_until=n.free_until,
                                  country=n.country, screened_at=n.screened_at, plan=self._paid_plan(k.id),
                                  sub_status=next((s["status"] for s in sorted(
                                      self.subs.values(), key=lambda s: s["updated_at"], reverse=True)
                                      if s["key_id"] == k.id), None),
                                  active_hours_7d=sum(1 for (kid, h), (_c, m) in self.usage.items()
                                                      if kid == k.id and h >= since7 and m > 0)))
        return out

    async def reminders_due(self, after, before) -> list[ReminderDue]:
        self._call("reminders_due")
        return [ReminderDue(k.id, k.new.email, k.new.name, k.new.free_until)
                for k in sorted(self.keys.values(), key=lambda k: (k.new.free_until or now(), k.created_at, k.id))
                if k.new.use_kind == "commercial" and not k.new.demo and k.revoked_at is None and k.reminded_at is None
                and k.new.email and after < k.new.free_until <= before
                and not any(s["key_id"] == k.id for s in self.subs.values())]

    async def reminded_since(self, since) -> int:
        self._call("reminded_since")
        return sum(1 for k in self.keys.values() if k.reminded_at is not None and k.reminded_at > since)

    async def key_reminded(self, key_id: str, at) -> None:
        self._call("key_reminded", key_id)
        self.keys[key_id].reminded_at = utc(at)

    async def key_status(self, key_id: str) -> KeyStatus | None:
        self._call("key_status", key_id)
        k = self.keys.get(key_id)
        if k is None:
            return None
        since = now().replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
        since7 = since - timedelta(hours=144)
        cells = [v for (kid, h), v in self.usage.items() if kid == k.id and h >= since]
        latest = next((x for x in sorted(self.subs.values(), key=lambda x: x["updated_at"], reverse=True)
                       if x["key_id"] == k.id), None) or {}
        n = k.new
        return KeyStatus(id=k.id, created_at=k.created_at, revoked=k.revoked_at is not None, use_kind=n.use_kind,
                         free_until=n.free_until, terms_version=n.terms_version, max_connections=n.max_connections,
                         per_ip_connections=n.per_ip_connections, max_session_seconds=n.max_session_seconds,
                         connects_per_ip_per_hour=n.connects_per_ip_per_hour, plan=self._paid_plan(k.id),
                         sub_plan=latest.get("plan"), sub_status=latest.get("status"),
                         sub_period_end=latest.get("period_end"),
                         connections_24h=sum(c for c, _ in cells), messages_24h=sum(m for _, m in cells),
                         active_hours_7d=sum(1 for (kid, h), (_c, m) in self.usage.items()
                                             if kid == k.id and h >= since7 and m > 0))

    # -- Stripe --------------------------------------------------------------------------------------------------------
    def _sub(self, sub_id: str) -> dict:
        if sub_id not in self.subs:
            self.subs[sub_id] = {"id": sub_id, "customer": None, "email": None, "key_id": None, "plan": None,
                                 "status": None, "period_end": None, "status_at": None, "updated_at": now()}
        return self.subs[sub_id]

    async def subscription_link(self, sub_id, customer, email, key_id):
        self._call("subscription_link", sub_id, customer, email, key_id)
        s = self._sub(sub_id)
        s["customer"] = customer or s["customer"]
        s["email"] = email or s["email"]
        if s["key_id"] is None and key_id in self.keys:
            s["key_id"] = key_id
        s["updated_at"] = now()
        return s["key_id"]

    async def subscription_status(self, sub_id, customer, plan, status, period_end, at):
        self._call("subscription_status", sub_id, customer, plan, status, period_end, at)
        s = self._sub(sub_id)
        if s["status_at"] is None or at >= s["status_at"]:
            s.update(customer=customer or s["customer"], plan=plan, status=status, period_end=period_end,
                     status_at=at, updated_at=now())
        return s["key_id"]

    async def subscriptions_link_email(self, key_id, email):
        self._call("subscriptions_link_email", key_id, email)
        took = [s for s in self.subs.values() if s["key_id"] is None and s["email"] == email.lower()]
        for s in took:
            s["key_id"] = key_id
            s["updated_at"] = now()
        return len(took)

    async def subscriptions_unlinked(self):
        self._call("subscriptions_unlinked")
        return [Subscription(id=s["id"], email=s["email"], key_id=None, plan=s["plan"], status=s["status"],
                             period_end=s["period_end"]) for s in self.subs.values() if s["key_id"] is None]

    async def station_add(self, name: str, area: str, token_hash: str) -> str:
        self._call("station_add", name, area, token_hash)
        if any(s.name == name for s in self.stations_.values()):
            raise DuplicateName(name)
        if any(s.token_hash == token_hash for s in self.stations_.values()):
            raise ValueError("unique: token_hash")
        sid = str(uuid.uuid4())
        self.stations_[sid] = _Station(id=sid, name=name, area=area, token_hash=token_hash)
        return sid

    async def station_set(self, station_id: str, *, active=None, stream_on=None) -> bool:
        self._call("station_set", station_id, active, stream_on)
        s = self.stations_.get(station_id)
        if s is None:
            return False
        if active is not None:
            s.active = active
        if stream_on is not None:
            s.stream_on = stream_on
        return True

    async def station_point(self, station_id: str, lat, lon) -> bool:
        self._call("station_point", station_id, lat, lon)
        s = self.stations_.get(station_id)
        if s is None:
            return False
        if (lat is None) != (lon is None) or (lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180)):
            raise ValueError("check: point")
        s.lat, s.lon = lat, lon
        return True

    async def station_accept(self, station_id: str, *, accepted_at, accepted_by: str, email, terms_version: str,
                             stream_use: bool, range_shown: bool = False, application_id: int | None = None) -> bool:
        self._call("station_accept", station_id, accepted_at, accepted_by, email, terms_version, stream_use)
        s = self.stations_.get(station_id)
        if s is None:
            return False
        if application_id is not None:
            if not any(h.id == application_id for h in self.hosts_):
                return False   # a foreign key violation, read as the station's is (aiswire/db.py)
            self.approved[application_id] = self.approved.get(application_id, s.name)
        if not (1 <= len(accepted_by) <= 120 and accepted_by == accepted_by.strip()):
            raise ValueError("check: accepted_by")
        if not (1 <= len(terms_version) <= 20):
            raise ValueError("check: terms_version")
        s.acceptances.append(Acceptance(accepted_at=utc(accepted_at), accepted_by=accepted_by, email=email,
                                        terms_version=terms_version, stream_use=stream_use, recorded_at=now(),
                                        range_shown=range_shown))
        return True

    async def stations_list(self) -> list[StationListing]:
        self._call("stations_list")
        since = now() - timedelta(hours=24)
        out = []
        for s in sorted(self.stations_.values(), key=lambda s: s.created_at):
            cells = [n for (sid, m), n in self.minutes.items() if sid == s.id and m >= since]
            out.append(StationListing(id=s.id, name=s.name, area=s.area, active=s.active, stream_on=s.stream_on,
                                      created_at=s.created_at, last_post_at=s.last_post_at, minutes_24h=len(cells),
                                      messages_24h=sum(cells), lat=s.lat, lon=s.lon,
                                      accepted=s.acceptances[-1] if s.acceptances else None))
        return out

    async def waitlist(self) -> list[WaitlistRow]:
        self._call("waitlist")
        out = []
        for r in sorted(self.waitlist_, key=lambda r: r.created_at, reverse=True):
            i = max((i for i in self.key_invites if i["waitlist_id"] == r.id), key=lambda i: i["id"], default=None)
            out.append(dataclasses.replace(r, invite=KeyInvite(**{k: i[k] for k in (
                "id", "use_kind", "country", "screened_at", "screen_note", "created_at", "expires_at", "used_at")})
                if i else None))
        return out

    async def waitlist_note(self, waitlist_id: str, note: str | None, at) -> None:
        self._call("waitlist_note", waitlist_id)
        if note is not None and not 1 <= len(note) <= 1000:
            raise ValueError("check: note")
        self.waitlist_ = [dataclasses.replace(r, note=note, noted_at=None if note is None else utc(at))
                          if r.id == waitlist_id else r for r in self.waitlist_]

    async def key_invite_add(self, waitlist_id: str, token_hash: str, *, use_kind: str, country: str, screened_at,
                             screen_note: str, expires_at) -> int:
        self._call("key_invite_add", waitlist_id, token_hash)
        if not any(r.id == waitlist_id for r in self.waitlist_):
            raise ValueError("foreign key")
        if use_kind not in ("personal", "commercial") or not 1 <= len(screen_note) <= 300:
            raise ValueError("check")
        t = now()
        for i in self.key_invites:
            if i["waitlist_id"] == waitlist_id and i["used_at"] is None:
                i["expires_at"] = min(i["expires_at"], t)
        self.key_invites.append(dict(id=len(self.key_invites) + 1, waitlist_id=waitlist_id, token_hash=token_hash,
                                     use_kind=use_kind, country=country, screened_at=utc(screened_at),
                                     screen_note=screen_note, created_at=t, expires_at=utc(expires_at), used_at=None,
                                     key_id=None))
        return len(self.key_invites)

    async def key_invite_use(self, token_hash: str, *, key_hash: str, terms_version: str, at) -> KeyRevealed:
        self._call("key_invite_use", token_hash)
        i = next((i for i in self.key_invites if i["token_hash"] == token_hash), None)
        if i is None:
            return KeyRevealed("unknown")
        if i["used_at"] is not None:
            return KeyRevealed("used", at=i["used_at"])
        if i["expires_at"] <= at:
            return KeyRevealed("expired", at=i["expires_at"])
        w = next(r for r in self.waitlist_ if r.id == i["waitlist_id"])
        new = approved_key(key_hash, i["use_kind"], email=w.email, name=w.name, port=w.port, country=i["country"],
                           screened_at=i["screened_at"], terms_version=terms_version, at=utc(at))
        i["key_id"] = await self.key_issue(new)
        i["used_at"] = utc(at)
        return KeyRevealed("ok", at=at, key_id=i["key_id"], use_kind=new.use_kind, email=new.email,
                           max_connections=new.max_connections, free_until=new.free_until)

    async def requests_since(self, since: datetime) -> list[NewRequest]:
        self._call("requests_since")
        out = [NewRequest("key", r.created_at, r.port, use=r.plan, can_host=r.can_host) for r in self.waitlist_]
        out += [NewRequest("station", h.created_at, h.harbor, town=h.town) for h in self.hosts_]
        return sorted((r for r in out if r.created_at >= since), key=lambda r: r.created_at)

    async def stations_public(self) -> list[PublicStation]:
        self._call("stations_public")
        t = now()
        out = []
        for s in sorted(self.stations_.values(), key=lambda s: s.created_at):
            if not (s.active and s.streams):
                continue
            n7 = sum(1 for (sid, m), n in self.minutes.items() if sid == s.id and n > 0 and m >= t - timedelta(days=7))
            m24 = sum(n for (sid, m), n in self.minutes.items() if sid == s.id and m >= t - timedelta(hours=24))
            first = min((m for (sid, m), n in self.minutes.items() if sid == s.id and n > 0), default=None)
            out.append(PublicStation(name=s.name, area=s.area, created_at=s.created_at, last_post_at=s.last_post_at,
                                     minutes_7d=n7, messages_24h=m24, first_minute=first))
        return out

    async def host_applications(self) -> list[HostApplication]:
        self._call("host_applications")
        out = []
        for h in sorted(self.hosts_, key=lambda h: (h.created_at, h.id), reverse=True):
            name = self.approved.get(h.id)
            sid = next((s.id for s in self.stations_.values() if s.name == name), None) if name else None
            i = max((i for i in self.invites if i["application_id"] == h.id), key=lambda i: i["id"], default=None)
            out.append(dataclasses.replace(h, station=name, station_id=sid, invite=HostInvite(
                id=i["id"], station_id=i["station_id"], country=i["country"], screened_at=i["screened_at"],
                created_at=i["created_at"], expires_at=i["expires_at"], used_at=i["used_at"]) if i else None))
        return out

    async def host_invite_add(self, application_id: int, station_id: str, token_hash: str, *, country: str,
                              screened_at, expires_at) -> int:
        self._call("host_invite_add", application_id, station_id, token_hash)
        if not any(h.id == application_id for h in self.hosts_) or station_id not in self.stations_:
            raise ValueError("foreign key")
        if any(i["token_hash"] == token_hash for i in self.invites):
            raise ValueError("unique: token_hash")
        t = now()
        for i in self.invites:
            if i["application_id"] == application_id and i["used_at"] is None:
                i["expires_at"] = min(i["expires_at"], t)
        iid = len(self.invites) + 1
        self.invites.append(dict(id=iid, application_id=application_id, station_id=station_id, token_hash=token_hash,
                                 country=country, screened_at=utc(screened_at), created_at=t,
                                 expires_at=utc(expires_at), used_at=None, key_id=None))
        return iid

    async def host_invite_use(self, token_hash: str, *, station_token_hash: str, key: NewKey, at) -> Revealed:
        self._call("host_invite_use", token_hash)
        i = next((i for i in self.invites if i["token_hash"] == token_hash), None)
        if i is None:
            return Revealed("unknown")
        if i["used_at"] is not None:
            return Revealed("used", at=i["used_at"])
        if i["expires_at"] <= at:
            return Revealed("expired", at=i["expires_at"])
        h = next(h for h in self.hosts_ if h.id == i["application_id"])
        st = self.stations_[i["station_id"]]
        if any(s.token_hash == station_token_hash for s in self.stations_.values()):
            raise ValueError("unique: token_hash")
        key_id = await self.key_issue(dataclasses.replace(key, email=h.email, name=h.name, country=i["country"],
                                                          screened_at=i["screened_at"]))
        st.token_hash = station_token_hash
        i["used_at"], i["key_id"] = utc(at), key_id
        return Revealed("ok", at=at, station=st.name, area=st.area, key_id=key_id, station_id=st.id)

    async def host_apply(self, *, name: str, email: str, harbor: str, town: str, terms_version: str = "1",
                         stream_use: bool = True, range_shown: bool = False, station_name: str | None = None,
                         location: str | None = None, equipment: str | None = None) -> int:
        """The public sign-up's insert (anon), for the tests, with the migration's checks."""
        if not stream_use:
            raise ValueError("check: stream_use")
        if email != email.strip().lower() or "@" not in email:
            raise ValueError("check: email")
        hid = len(self.hosts_) + 1
        self.hosts_.append(HostApplication(id=hid, created_at=now(), name=name, email=email, station_name=station_name,
                                           harbor=harbor, town=town, location=location, equipment=equipment,
                                           terms_version=terms_version, stream_use=stream_use,
                                           range_shown=range_shown))
        return hid

    async def hosts_offered(self) -> int:
        self._call("hosts_offered")
        return sum(1 for r in self.waitlist_ if r.can_host)

    async def close(self) -> None:
        self.closed = True

    # -- the public form's insert (anon), for the tests ----------------------------------------------------------------
    async def waitlist_insert(self, email: str, port: str, plan: str, can_host: bool, name: str | None = None,
                              project: str | None = None, country: str | None = None) -> bool:
        """False when the address is already on the list (the API's 409)."""
        if any(r.email == email for r in self.waitlist_):
            return False
        if project is not None and not (project == project.strip() and 1 <= len(project) <= 200):
            raise ValueError("check: project")
        self.waitlist_.append(WaitlistRow(email=email, name=name, port=port, plan=plan, can_host=can_host, created_at=now(),
                                          project=project, id=str(uuid.uuid4()), country=country))
        return True


class FlakyDatabase:
    """Any Database, with a switch that makes every call fail, and a session limit shortened for chosen keys."""

    def __init__(self, inner):
        self.inner = inner
        self.down = False
        self.session_override: dict[str, int] = {}

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if not callable(attr) or name == "close":
            return attr

        async def call(*args, **kwargs):
            if self.down:
                raise ConnectionError("database unreachable (test)")
            result = await attr(*args, **kwargs)
            if name == "key_lookup" and result is not None and result.id in self.session_override:
                from dataclasses import replace
                result = replace(result, max_session_seconds=self.session_override[result.id])
            return result
        return call
