# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stream's rules, applied once to every message before any subscriber sees it (docs/SUPPRESSION.md).

1. Government and Navy vessels are left out:
   - any MMSI starting 3669 (the US federal government block) or 111 (search and rescue aircraft), nine digits;
   - any MMSI on the named list of government ships outside that block (EXCLUDED_MMSIS);
   - any MMSI whose last declared ship type is 35 (military operations) or 55 (law enforcement), as declared in its
     static messages (ShipStaticData.Type, StaticDataReport part B's ShipType, ExtendedClassBPositionReport.Type),
     heard by any station. Before a ship's type is known her messages are sent; once a static message declares 35
     or 55 nothing more of hers is sent, until a later static message declares another type.
2. Lines that can't be right are left out:
   - an MMSI no ITU-R M.585 format allows: 0, more than nine digits, a leading digit or prefix with no use (1 other
     than 111, 9 other than 970, 972, 974, 98 and 99), or a country code (MID) outside 201 to 775;
   - a position that implies a ship moved faster than MAX_KNOTS since her last believed position, when the two are
     at least JUMP_MIN_KM apart (her own position reports only, by receive time). The last believed position is
     forgotten after JUMP_FORGET_S, and after JUMP_STRIKES such jumps in a row the new position is believed.
3. One transmission heard by two stations is sent once (same MMSI, message type and message body within DEDUPE_S).
4. Every message sent carries MetaData.Station, the public name of the station that heard it.

docs/SUPPRESSION.md states the same rule in words; tests/test_docs.py checks the two agree.
"""
from __future__ import annotations

import json
import math
from collections import OrderedDict

# Government and Navy vessels (ITU-R M.1371 ship types; MMSI blocks per ITU-R M.585 and the US assignment).
EXCLUDED_MMSI_PREFIXES = ("3669", "111")         # US federal government block; SAR aircraft
EXCLUDED_SHIP_TYPES = frozenset({35, 55})        # 35 military operations, 55 law enforcement
# Government ships whose MMSI is outside the 3669 block and that don't declare type 35 or 55, named one by one as they
# are found (docs/SUPPRESSION.md lists each with its name). First found Dec 20, 2026 in NOAA's Charleston record.
EXCLUDED_MMSIS = frozenset({
    366698000,   # CAPE DECISION, MARAD Ready Reserve Force
    366235000,   # CAPE DOMINGO, MARAD Ready Reserve Force
    366670000,   # CAPE DOUGLAS, MARAD Ready Reserve Force
    366206000,   # CAPE EDMONT, MARAD Ready Reserve Force
    367862000,   # JOSHUA HUMPHREYS, Navy fleet oiler (Military Sealift Command)
    369958000,   # THOMAS JEFFERSON, NOAA survey ship
})

# Lines that can't be right (ITU-R M.585 for the MMSI formats).
MID_MIN, MID_MAX = 201, 775    # the country codes (Maritime Identification Digits) in use
MAX_KNOTS = 100.0              # faster than any ship; above it a position is a jump
JUMP_MIN_KM = 1.0              # closer than this is never a jump (batching moves receive times by up to ~16 s)
JUMP_FORGET_S = 600.0          # a believed position older than this is forgotten: the next one starts afresh
JUMP_STRIKES = 3               # this many jumps in a row and the new position is believed (the old one was wrong)
TRACK_MAX = 200_000
# The message types that carry their own position in the body (not the last one the decoder copied in).
OWN_POSITION_TYPES = frozenset({"PositionReport", "StandardClassBPositionReport", "ExtendedClassBPositionReport",
                                "BaseStationReport", "AidsToNavigationReport",
                                "StandardSearchAndRescueAircraftReport", "LongRangeAisBroadcastMessage"})
REASONS = ("duplicate", "excluded", "bad_mmsi", "jump")

DEDUPE_S = 30.0                # stations post in batches (AIS-catcher: every 15 s), so copies arrive up to ~16 s apart
DEDUPE_MAX = 200_000
STATIC_MAX = 200_000           # ship types learned from static data, per MMSI
POSITION_MAX = 200_000         # last positions, for placing a static message that carries none in a box


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def static_type(envelope: dict) -> int | None:
    """The ship type a message declares, if it declares one: ShipStaticData.Type, StaticDataReport part B's ShipType,
    ExtendedClassBPositionReport.Type."""
    mtype = envelope.get("MessageType")
    body = (envelope.get("Message") or {}).get(mtype) or {}
    if mtype in ("ShipStaticData", "ExtendedClassBPositionReport"):
        v = body.get("Type")
    elif mtype == "StaticDataReport":
        b = body.get("ReportB") or {}
        v = b.get("ShipType") if b.get("Valid") else None
    else:
        return None
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def valid_mmsi(mmsi) -> bool:
    """True for an MMSI some ITU-R M.585 format allows; False for one no transmitter should send."""
    if not isinstance(mmsi, int) or isinstance(mmsi, bool) or not 0 < mmsi <= 999_999_999:
        return False
    s = str(mmsi).zfill(9)
    if s.startswith("111"):                     # search and rescue aircraft (left out by the government rule)
        return True
    if s[:3] in ("970", "972", "974"):          # AIS-SART, man overboard, EPIRB-AIS: no country code
        return True
    if s.startswith("00"):                      # coast stations: 00 MID xxxx
        mid = s[2:5]
    elif s.startswith("0"):                     # group calls: 0 MID xxxxx
        mid = s[1:4]
    elif s[0] in "234567":                      # ships: MID xxxxxx
        mid = s[:3]
    elif s[0] == "8":                           # handheld VHF with DSC and AIS: 8 MID xxxxx
        mid = s[1:4]
    elif s[:2] in ("98", "99"):                 # craft with a parent ship, aids to navigation: 98/99 MID xxxx
        mid = s[2:5]
    else:                                       # 1 (other than 111) and 9 (other than the above): no use
        return False
    return MID_MIN <= int(mid) <= MID_MAX


def _usable(lat, lon) -> bool:
    return (_number(lat) and _number(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0
            and not (lat == 0 and lon == 0))


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0088 * math.asin(min(1.0, math.sqrt(a)))


def excluded_mmsi(mmsi: int) -> bool:
    s = str(mmsi)
    return (len(s) == 9 and s.startswith(EXCLUDED_MMSI_PREFIXES)) or mmsi in EXCLUDED_MMSIS


class Cleaner:
    """The rules, with the little state they need.

    Dedupe: the key is the MMSI, the message type and the message's own content, over DEDUPE_S. A single station is
    never deduplicated against itself: a moored ship can send the very same report every ten seconds, and each is a
    real transmission. So per key we count how many copies each station heard and send a copy only when one station
    has heard more than have been sent: two stations hearing the same three reports send three, not six, and not one.
    """

    def __init__(self, dedupe_s: float = DEDUPE_S):
        self.dedupe_s = dedupe_s
        self._seen: OrderedDict[tuple, list] = OrderedDict()   # key -> [last_at, sent, {station: heard}]
        self._statics: OrderedDict[int, int] = OrderedDict()   # mmsi -> ship type
        self._positions: OrderedDict[int, tuple[float, float]] = OrderedDict()
        self._tracks: OrderedDict[int, list] = OrderedDict()     # mmsi -> [lat, lon, at, jumps in a row]
        self._pruned_at = 0.0
        self.counts = {"in": 0, "out": 0, **{r: 0 for r in REASONS}}
        self.by_station: dict[str, dict[str, int]] = {}         # each station's own counts, for its host
        self.reason: str | None = None                           # why the last message was left out, if it was

    @staticmethod
    def _remember(cache: OrderedDict, key, value, cap: int) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > cap:
            cache.popitem(last=False)

    def excluded(self, mmsi) -> bool:
        """True for a vessel the rules leave out (by MMSI block or by a declared ship type learned so far)."""
        return excluded_mmsi(mmsi) or self._statics.get(mmsi) in EXCLUDED_SHIP_TYPES

    def position(self, envelope: dict) -> tuple[float | None, float | None]:
        """Where a message is, for the box filters: its MetaData position, else the last one heard for its MMSI."""
        meta = envelope.get("MetaData") or {}
        lat, lon = meta.get("latitude"), meta.get("longitude")
        if _number(lat) and _number(lon):
            return float(lat), float(lon)
        return self._positions.get(meta.get("MMSI"), (None, None))

    def _count(self, station: str, key: str) -> None:
        self.counts[key] += 1
        mine = self.by_station.get(station)
        if mine is None:
            mine = self.by_station[station] = {"in": 0, "out": 0, **{r: 0 for r in REASONS}}
        mine[key] += 1

    def _drop(self, station: str, reason: str) -> None:
        self.reason = reason
        self._count(station, reason)

    def take(self, station: str, envelope: dict, now: float, at: float | None = None) -> dict | None:
        """The envelope to send, with MetaData.Station; None when a rule leaves it out (self.reason says which).
        `at` is the receive time, for the jump check; `now` the server's clock. Never changes its input."""
        self.reason = None
        self._count(station, "in")
        meta = envelope["MetaData"]
        mmsi = meta["MMSI"]
        mtype = envelope["MessageType"]
        if not valid_mmsi(mmsi):
            self._drop(station, "bad_mmsi")
            return None
        # Learned before any rule, from every station, so a ship declared military by one station is left out of
        # every station's copies.
        st = static_type(envelope)
        if st is not None:
            self._remember(self._statics, mmsi, st, STATIC_MAX)
        if excluded_mmsi(mmsi) or self._statics.get(mmsi) in EXCLUDED_SHIP_TYPES:
            self._drop(station, "excluded")
            return None
        if mtype in OWN_POSITION_TYPES:
            body = (envelope.get("Message") or {}).get(mtype) or {}
            blat, blon = body.get("Latitude"), body.get("Longitude")
            if _usable(blat, blon) and self._jumped(mmsi, float(blat), float(blon), now if at is None else at):
                self._drop(station, "jump")
                return None
        lat, lon = meta.get("latitude"), meta.get("longitude")
        if _number(lat) and _number(lon):
            self._remember(self._positions, mmsi, (float(lat), float(lon)), POSITION_MAX)
        if not self._first_copy((mmsi, mtype, json.dumps(envelope["Message"], sort_keys=True)), station, now):
            self._drop(station, "duplicate")
            return None
        self._count(station, "out")
        out = dict(envelope)
        out_meta = dict(meta)
        # AISStream's MetaData carries MMSI_String (a number, as AISStream sends it); the decoder doesn't make it.
        out_meta.setdefault("MMSI_String", mmsi)
        out_meta["Station"] = station
        out["MetaData"] = out_meta
        return out

    def _jumped(self, mmsi: int, lat: float, lon: float, at: float) -> bool:
        """True when this position can't follow her last believed one (faster than MAX_KNOTS over JUMP_MIN_KM)."""
        prev = self._tracks.get(mmsi)
        if prev is None or abs(at - prev[2]) > JUMP_FORGET_S:
            self._remember(self._tracks, mmsi, [lat, lon, at, 0], TRACK_MAX)
            return False
        km = km_between(prev[0], prev[1], lat, lon)
        hours = abs(at - prev[2]) / 3600.0
        if km >= JUMP_MIN_KM and (hours == 0 or km / 1.852 / hours > MAX_KNOTS):
            prev[3] += 1
            if prev[3] < JUMP_STRIKES:
                return True
            # Jump after jump: her believed position was the wrong one. Believe this one from now on.
            self._remember(self._tracks, mmsi, [lat, lon, at, 0], TRACK_MAX)
            return False
        if at >= prev[2]:                         # a late copy of an older report never moves her back in time
            prev[0], prev[1], prev[2] = lat, lon, at
        prev[3] = 0
        self._tracks.move_to_end(mmsi)
        return False

    def _first_copy(self, key: tuple, station: str, now: float) -> bool:
        if now - self._pruned_at >= 5.0:
            self._prune(now)
        entry = self._seen.get(key)
        if entry is None or now - entry[0] > self.dedupe_s:
            entry = [now, 0, {}]
        entry[0] = now
        heard = entry[2][station] = entry[2].get(station, 0) + 1
        send = heard > entry[1]
        if send:
            entry[1] = heard
        self._remember(self._seen, key, entry, DEDUPE_MAX)
        return send

    def _prune(self, now: float) -> None:
        self._pruned_at = now
        while self._seen:
            key, entry = next(iter(self._seen.items()))
            if now - entry[0] <= self.dedupe_s:
                break
            del self._seen[key]
