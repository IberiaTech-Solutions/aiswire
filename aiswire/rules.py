# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stream's rules, applied once to every message before any subscriber sees it (docs/SUPPRESSION.md).

1. Government and Navy vessels are left out:
   - any MMSI starting 3669 (the US federal government block) or 111 (search and rescue aircraft), nine digits;
   - any MMSI on the named list of government ships outside that block (EXCLUDED_MMSIS);
   - any MMSI whose last declared ship type is 35 (military operations) or 55 (law enforcement), as declared in its
     static messages (ShipStaticData.Type, StaticDataReport part B's ShipType, ExtendedClassBPositionReport.Type),
     heard by any station. Before a ship's type is known her messages are sent; once a static message declares 35
     or 55 nothing more of hers is sent, until a later static message declares another type.
2. One transmission heard by two stations is sent once (same MMSI, message type and message body within DEDUPE_S).
3. Every message sent carries MetaData.Station, the public name of the station that heard it.

docs/SUPPRESSION.md states the same rule in words; tests/test_docs.py checks the two agree.
"""
from __future__ import annotations

import json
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
        self._pruned_at = 0.0
        self.counts = {"in": 0, "out": 0, "duplicate": 0, "excluded": 0}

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

    def take(self, station: str, envelope: dict, now: float) -> dict | None:
        """The envelope to send, with MetaData.Station; None when a rule leaves it out. Never changes its input."""
        self.counts["in"] += 1
        meta = envelope["MetaData"]
        mmsi = meta["MMSI"]
        mtype = envelope["MessageType"]
        # Learned before any rule, from every station, so a ship declared military by one station is left out of
        # every station's copies.
        st = static_type(envelope)
        if st is not None:
            self._remember(self._statics, mmsi, st, STATIC_MAX)
        lat, lon = meta.get("latitude"), meta.get("longitude")
        if _number(lat) and _number(lon):
            self._remember(self._positions, mmsi, (float(lat), float(lon)), POSITION_MAX)
        if excluded_mmsi(mmsi) or self._statics.get(mmsi) in EXCLUDED_SHIP_TYPES:
            self.counts["excluded"] += 1
            return None
        if not self._first_copy((mmsi, mtype, json.dumps(envelope["Message"], sort_keys=True)), station, now):
            self.counts["duplicate"] += 1
            return None
        self.counts["out"] += 1
        out = dict(envelope)
        out_meta = dict(meta)
        # AISStream's MetaData carries MMSI_String (a number, as AISStream sends it); the decoder doesn't make it.
        out_meta.setdefault("MMSI_String", mmsi)
        out_meta["Station"] = station
        out["MetaData"] = out_meta
        return out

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
