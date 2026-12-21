# SPDX-License-Identifier: AGPL-3.0-or-later
"""Each station's public page (aiswire.com/stations/<slug>), served as GET /stations/<slug>.json.

Everything on it is measured by this server, never typed in:

- uptime, hours on watch, messages and the busiest hours come from station_minutes (good sentences per minute);
- ships per hour and per day, and how far they were, come from Watch below: the server counts every ship it hears,
  per station, and writes the counts once a minute (station_hours, station_days);
- the checks: how many of the station's messages the rules looked at each hour, and how many they left out as lines
  that can't be right (an impossible MMSI, a position that jumped), counted by Watch too and written with the ships;
- range needs the station's point, which only the operator sets on /admin. The point never leaves the server: the
  page gets a neighborhood, the centre of a 2 km grid cell (the station lies within about 1.4 km of it), and
  distances measured from that centre, never from the point (the server passes Watch the centre): the ships'
  positions are on the stream, and distances from the point would give it away.

A ship the rules leave out as government or Navy (docs/SUPPRESSION.md) is never counted, as on the public list, and
her messages are not among those checked either, so nothing on the page moves with them. A restart loses the counts
held in memory for the hour and day under way; the page then shows the larger of the two.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from statistics import median
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SECTORS = 16                 # compass sectors for range, 22.5 degrees each
MAX_RANGE_KM = 150.0         # a position farther than this from the station is taken as a bad report, not range
NEIGHBORHOOD_KM = 2.0        # the published circle: a 2 km grid cell's centre, 2 km radius
DAYS = 30                    # the page's window
GOOD_DAY = 90.0              # a day at or above this uptime counts toward the streak
DEFAULT_TZ = "America/New_York"
COMPASS = ("north", "north-northeast", "northeast", "east-northeast", "east", "east-southeast", "southeast",
           "south-southeast", "south", "south-southwest", "southwest", "west-southwest", "west", "west-northwest",
           "northwest", "north-northwest")
EARTH_KM = 6371.0088
KM_PER_DEGREE = 111.32


def slug(name: str) -> str:
    """The page's address from the station's public name: "Charleston 1" -> "charleston-1"."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-") or "station"


@lru_cache(maxsize=64)
def zone(tz: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TZ)


def distance_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    """Great-circle distance (km) and initial bearing (degrees from north) from point 1 to point 2."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    km = 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(a)))
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return km, (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def sector(bearing: float) -> int:
    return int(((bearing + 360.0 / SECTORS / 2) % 360.0) // (360.0 / SECTORS))


def neighborhood(lat: float, lon: float, km: float = NEIGHBORHOOD_KM) -> tuple[float, float]:
    """The centre of the km-wide grid cell the point lies in. The same point always gives the same centre, so the
    circle never wanders, and the point can't be worked out from it."""
    step_lat = km / KM_PER_DEGREE
    clat = (math.floor(lat / step_lat) + 0.5) * step_lat
    step_lon = km / (KM_PER_DEGREE * max(0.01, math.cos(math.radians(clat))))
    clon = (math.floor(lon / step_lon) + 0.5) * step_lon
    return round(clat, 4), round(clon, 4)


def usable(lat, lon) -> bool:
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lat, lon))
    return ok and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and not (lat == 0 and lon == 0)


# -- counting, in the server -------------------------------------------------------------------------------------------
@dataclass
class _Hour:
    ships: set = field(default_factory=set)
    far: dict = field(default_factory=dict)                     # MMSI -> farthest km this hour
    sectors: list = field(default_factory=lambda: [0.0] * SECTORS)
    checked: int = 0                                           # messages the rules looked at (government ones aside)
    bad_mmsi: int = 0                                          # of those, left out for an MMSI no format allows
    jumps: int = 0                                             # of those, left out for a position that jumped


class Watch:
    """Ships heard per station: per UTC hour (with how far and the checks) and per local day. Held until written; a
    cell whose hour or day is over is dropped once it has been written."""

    def __init__(self):
        self.hours: dict[tuple[str, int], _Hour] = {}
        self.days: dict[tuple[str, date], set] = {}

    def _hour(self, station_id: str, now: float) -> _Hour:
        return self.hours.setdefault((station_id, int(now // 3600) * 3600), _Hour())

    def check(self, station_id: str, now: float, reason: str | None) -> None:
        """One message the rules looked at, with why it was left out (aiswire.rules.Cleaner.reason), if it was.
        A government or Navy vessel's message is not counted at all."""
        if reason == "excluded":
            return
        h = self._hour(station_id, now)
        h.checked += 1
        if reason == "bad_mmsi":
            h.bad_mmsi += 1
        elif reason == "jump":
            h.jumps += 1

    def add(self, station_id: str, tz: str, mmsi: int, now: float, lat=None, lon=None,
            point: tuple[float, float] | None = None) -> None:
        h = self._hour(station_id, now)
        h.ships.add(mmsi)
        self.days.setdefault((station_id, datetime.fromtimestamp(now, zone(tz)).date()), set()).add(mmsi)
        if point is None or not usable(lat, lon):
            return
        km, bearing = distance_bearing(point[0], point[1], float(lat), float(lon))
        if km > MAX_RANGE_KM:
            return
        if km > h.far.get(mmsi, -1.0):
            h.far[mmsi] = km
        s = sector(bearing)
        if km > h.sectors[s]:
            h.sectors[s] = km

    def rows(self) -> tuple[list[tuple], list[tuple]]:
        """(hours, days) to write: (station_id, hour, ships, placed, sectors, distances, checked, bad_mmsi, jumps) and
        (station_id, day, ships)."""
        hours = [(sid, datetime.fromtimestamp(t, timezone.utc), len(c.ships), len(c.far),
                  [round(k, 2) for k in c.sectors], sorted(round(k, 2) for k in c.far.values()),
                  c.checked, c.bad_mmsi, c.jumps)
                 for (sid, t), c in self.hours.items()]
        days = [(sid, d, len(s)) for (sid, d), s in self.days.items()]
        return hours, days

    def written(self, now: float) -> None:
        """After a write that succeeded: the hours and days that are over are let go."""
        this_hour = int(now // 3600) * 3600
        for k in [k for k in self.hours if k[1] < this_hour]:
            del self.hours[k]
        yesterday = datetime.fromtimestamp(now, timezone.utc).date() - timedelta(days=1)
        for k in [k for k in self.days if k[1] < yesterday]:
            del self.days[k]


# -- the page --------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class StationPageData:
    """What the database holds for one station's page (aiswire.db.Database.station_page)."""
    name: str
    area: str
    tz: str
    created_at: datetime
    last_post_at: datetime | None
    lat: float | None
    lon: float | None
    first_minute: datetime | None          # its first minute with a good sentence
    minutes_all: int                       # minutes with a good sentence, ever
    hourly: list                           # (UTC hour, minutes with a sentence, messages), the last 31 days
    ship_hours: list                       # (UTC hour, ships, placed, sectors, distances), the last 31 days
    ship_days: list                        # (local day, ships), the last 31 days
    check_hours: list = field(default_factory=list)   # (UTC hour, checked, bad_mmsi, jumps), the last 31 days


def _pct(part: float, whole: float) -> float | None:
    return round(min(100.0, 100.0 * part / whole), 1) if whole > 0 else None


def _percentile(sorted_values: list[float], p: float) -> float:
    i = min(len(sorted_values) - 1, max(0, math.ceil(p * len(sorted_values)) - 1))
    return sorted_values[i]


def page(d: StationPageData, now: float, state: str, ships_last_hour: int, only_here_last_hour: int) -> dict:
    """The station page's JSON, worked out from the stored counts. Every figure is a count or a ratio of counts."""
    tz = zone(d.tz)
    now_dt = datetime.fromtimestamp(now, timezone.utc)
    first = d.first_minute
    local_today = now_dt.astimezone(tz).date()

    # Per local day: minutes with a sentence, messages; per local hour of day: messages (the last 30 days).
    day_minutes: dict[date, int] = {}
    day_messages: dict[date, int] = {}
    by_hour = [0] * 24
    window_start = now_dt - timedelta(days=DAYS)
    for hour, minutes, messages in d.hourly:
        local = hour.astimezone(tz)
        day_minutes[local.date()] = day_minutes.get(local.date(), 0) + minutes
        day_messages[local.date()] = day_messages.get(local.date(), 0) + messages
        if hour >= window_start:
            by_hour[local.hour] += messages
    ships_by_day = {day: ships for day, ships in d.ship_days}

    days = []
    if first is not None:
        first_local = first.astimezone(tz).date()
        for back in range(DAYS - 1, -1, -1):
            day = local_today - timedelta(days=back)
            if day < first_local:
                continue
            start = datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(timezone.utc)
            nxt = day + timedelta(days=1)
            end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz).astimezone(timezone.utc)
            span = (min(end, now_dt) - max(start, first)).total_seconds() / 60
            days.append({"day": day.isoformat(), "uptime": _pct(day_minutes.get(day, 0), span),
                         "messages": day_messages.get(day, 0), "ships": ships_by_day.get(day)})

    uptime_30d = None
    if first is not None:
        since = max(first, window_start.replace(minute=0, second=0, microsecond=0))
        since_hour = since.replace(minute=0, second=0, microsecond=0)
        minutes_30d = sum(m for h, m, _ in d.hourly if h >= since_hour)
        uptime_30d = _pct(minutes_30d, (now_dt - since).total_seconds() / 60)

    streak = 0
    for i, row in enumerate(reversed(days)):
        good = row["uptime"] is not None and row["uptime"] >= GOOD_DAY
        if not good:
            if i == 0:
                continue          # today, still under way, doesn't break a streak
            break
        streak += 1

    # The last 24 hours, hour by hour (UTC hours; the page shows them in the station's time).
    this_hour = now_dt.replace(minute=0, second=0, microsecond=0)
    msgs_by_hour = {h: m for h, _, m in d.hourly}
    ships_by_hour = {h: s for h, s, _, _, _ in d.ship_hours}
    last_24h = []
    for back in range(23, -1, -1):
        h = this_hour - timedelta(hours=back)
        if first is None or h + timedelta(hours=1) <= first:
            continue
        last_24h.append({"hour": h.isoformat(), "messages": msgs_by_hour.get(h, 0), "ships": ships_by_hour.get(h)})

    # Range over the last 30 days, from the hours that placed ships.
    rng = None
    if d.lat is not None and d.lon is not None:
        sectors = [0.0] * SECTORS
        distances: list[float] = []
        for h, _, _, secs, dists in d.ship_hours:
            if h < window_start:
                continue
            for i, km in enumerate(list(secs)[:SECTORS]):
                sectors[i] = max(sectors[i], float(km))
            distances.extend(float(k) for k in dists)
        centre = neighborhood(d.lat, d.lon)
        rng = {"centre": list(centre), "radius_km": NEIGHBORHOOD_KM, "placed": len(distances),
               "sectors_km": [round(k, 1) for k in sectors]}
        if distances:
            distances.sort()
            far = max(range(SECTORS), key=lambda i: sectors[i])
            rng.update({"typical_km": round(median(distances), 1), "p90_km": round(_percentile(distances, 0.9), 1),
                        "farthest_km": round(sectors[far], 1), "farthest_toward": COMPASS[far]})

    # The checks over the last 30 days: lines that can't be right, left out (docs/SUPPRESSION.md, rule 2).
    checks = None
    counted = [r for r in d.check_hours if r[1] > 0]
    if counted:
        recent = [r for r in counted if r[0] >= window_start.replace(minute=0, second=0, microsecond=0)]
        began = min(r[0] for r in counted)
        checked = sum(r[1] for r in recent)
        bad, jumps = sum(r[2] for r in recent), sum(r[3] for r in recent)
        # since: when the checks began counting, while that is inside the 30 days; null once they cover all 30.
        checks = {"since": began.astimezone(timezone.utc).isoformat() if began > window_start else None,
                  "checked": checked, "bad_mmsi": bad, "jump": jumps,
                  "kept_pct": _pct(checked - bad - jumps, checked)}

    return {
        "name": d.name, "slug": slug(d.name), "area": d.area, "tz": d.tz, "state": state,
        "last_heard": d.last_post_at.astimezone(timezone.utc).isoformat() if d.last_post_at else None,
        "on_stream_since": first.astimezone(timezone.utc).isoformat() if first else None,
        "uptime_30d": uptime_30d, "hours_on_watch": d.minutes_all // 60, "streak_days": streak,
        "ships_last_hour": ships_last_hour, "only_here_last_hour": only_here_last_hour,
        "days": days, "busiest_hours": by_hour, "last_24h": last_24h, "range": rng, "checks": checks,
        "as_of": now_dt.isoformat(timespec="seconds"),
    }
