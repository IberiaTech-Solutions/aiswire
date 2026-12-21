# SPDX-License-Identifier: AGPL-3.0-or-later
"""Raw AIS NMEA sentences (`!AIVDM` / `!AIVDO`) -> the JSON envelopes AISStream sends.

Standard library only. One NmeaDecoder per receiving station: it holds multi-sentence messages until complete and
the last position and name per MMSI, so a static message carries MetaData latitude/longitude the way AISStream's
do. Decodes:

  1, 2, 3  Class A position          -> PositionReport
  5        Class A static and voyage -> ShipStaticData (two sentences)
  18       Class B position          -> StandardClassBPositionReport
  19       Class B extended position -> ExtendedClassBPositionReport
  24       Class B static, part A/B  -> StaticDataReport

Anything else is counted and dropped. Field layout: ITU-R M.1371-5.

Each body carries every field AISStream's does, with its names, nesting, key order and types (the *_FIELDS tuples
below), so a client reading any AISStream field reads it here too. The remaining differences are listed in
docs/PROTOCOL.md.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass

# Sentence talkers a receiver emits: AIVDM (heard), AIVDO (own ship), and the
# BS/AB/SA variants some base stations and receivers use.
_TALKERS = ("AIVDM", "AIVDO", "BSVDM", "ABVDM", "ANVDM", "SAVDM")
# A multi-part message whose parts haven't all arrived within this many
# seconds is dropped (type 5 parts are sent back to back).
FRAGMENT_TTL_S = 10.0
# The bounds a station's lines can't push past (aiswire/intake.py hands every station's lines here):
MAX_FRAGMENTS = 9          # NMEA 0183's fragment count is one digit; AIS needs at most 5
MAX_OPEN_MESSAGES = 1_000  # multi-part messages waiting for their parts; beyond it the oldest is dropped
PRUNE_EVERY_S = 1.0        # expired fragments are swept at most once a second, not on every line
MAX_SHIPS = 20_000         # ships whose last position and name are remembered; the least recently heard go first


def checksum_ok(line: str) -> bool:
    """True if the NMEA line's *hh checksum matches (XOR of the characters
    between the leading '!' or '$' and the '*')."""
    line = line.strip()
    if len(line) < 4 or line[0] not in "!$" or "*" not in line:
        return False
    body, _, given = line[1:].rpartition("*")
    calc = 0
    for ch in body:
        calc ^= ord(ch)
    try:
        return calc == int(given[:2], 16)
    except ValueError:
        return False


def is_ais(line: str) -> bool:
    """A whole AIS sentence with a good checksum (any message type), a tag block allowed in front: buoys and shore
    stations included."""
    line = line.strip()
    if line.startswith("\\"):
        end = line.find("\\", 1)
        line = line[end + 1:] if end > 0 else line
    return checksum_ok(line) and line[1:].split(",", 1)[0] in _TALKERS


def _bits(payload: str, fill: int) -> str:
    """The payload's 6-bit armoring -> a string of '0'/'1'."""
    out = []
    for ch in payload:
        v = ord(ch) - 48
        if v > 40:
            v -= 8
        if not 0 <= v < 64:
            raise ValueError(f"bad payload character {ch!r}")
        out.append(format(v, "06b"))
    bits = "".join(out)
    return bits[: len(bits) - fill] if fill else bits


def _u(bits: str, start: int, length: int) -> int | None:
    chunk = bits[start:start + length]
    if len(chunk) < length:
        return None
    return int(chunk, 2)


def _i(bits: str, start: int, length: int) -> int | None:
    v = _u(bits, start, length)
    if v is None:
        return None
    return v - (1 << length) if v >= 1 << (length - 1) else v


def _text(bits: str, start: int, length: int) -> str:
    """AIS 6-bit text, as AISStream gives it: cut at the first '@' (the standard's "not available" and padding),
    any spaces the transmitter sent kept, "" for an empty field. Read from AISStream's own envelopes: no '@' ever
    appears, shorter-than-field names appear unpadded, and trailing spaces appear where a transmitter sent them."""
    chars = []
    for pos in range(start, start + length, 6):
        v = _u(bits, pos, 6)
        if v is None:
            break
        chars.append(chr(v + 64 if v < 32 else v))
    return "".join(chars).split("@", 1)[0]


def _b(bits: str, at: int) -> bool | None:
    v = _u(bits, at, 1)
    return None if v is None else bool(v)


def _n(x: float | None) -> float | int | None:
    """A float as AISStream's JSON writes it: a whole number without its '.0' (Go's encoding), e.g. Sog 0, Cog 346."""
    if x is None:
        return None
    return int(x) if float(x).is_integer() else x


def _latlon(bits: str, lon_at: int, lat_at: int) -> tuple[float | None, float | None]:
    lon = _i(bits, lon_at, 28)
    lat = _i(bits, lat_at, 27)
    if lon is None or lat is None:
        return None, None
    lon_d, lat_d = lon / 600000.0, lat / 600000.0
    # 181 / 91 degrees mean "not available".
    if not (-180.0 <= lon_d <= 180.0 and -90.0 <= lat_d <= 90.0):
        return None, None
    return _n(lat_d), _n(lon_d)


def _dimension(bits: str, at: int) -> dict:
    return {"A": _u(bits, at, 9), "B": _u(bits, at + 9, 9), "C": _u(bits, at + 18, 6), "D": _u(bits, at + 24, 6)}


def _speed(raw: int | None) -> float | None:
    # 1023 = not available, sent as 102.3 as AISStream does.
    return None if raw is None else _n(raw / 10.0)


def _cog(raw: int | None) -> float:
    # 3600 = not available, sent as 360 as AISStream does.
    return _n((raw or 0) / 10.0)


# Every field of each message, with AISStream's names, types, nesting and key order (read from AISStream's own
# envelopes: PositionReport in the standard's order, the others alphabetical). Field layout: ITU-R M.1371-5.
# Valid is true: only checksum-good, whole messages are decoded. A message shorter than the standard (some
# transmitters cut type 5 short) carries null for the fields it lacks.
POSITION_REPORT_FIELDS = (
    "MessageID", "RepeatIndicator", "UserID", "Valid", "NavigationalStatus", "RateOfTurn", "Sog", "PositionAccuracy",
    "Longitude", "Latitude", "Cog", "TrueHeading", "Timestamp", "SpecialManoeuvreIndicator", "Spare", "Raim",
    "CommunicationState")
SHIP_STATIC_DATA_FIELDS = (
    "AisVersion", "CallSign", "Destination", "Dimension", "Dte", "Eta", "FixType", "ImoNumber", "MaximumStaticDraught",
    "MessageID", "Name", "RepeatIndicator", "Spare", "Type", "UserID", "Valid")
STANDARD_CLASS_B_FIELDS = (
    "AssignedMode", "ClassBBand", "ClassBDisplay", "ClassBDsc", "ClassBMsg22", "ClassBUnit", "Cog",
    "CommunicationState", "CommunicationStateIsItdma", "Latitude", "Longitude", "MessageID", "PositionAccuracy", "Raim",
    "RepeatIndicator", "Sog", "Spare1", "Spare2", "Timestamp", "TrueHeading", "UserID", "Valid")
EXTENDED_CLASS_B_FIELDS = (
    "AssignedMode", "Cog", "Dimension", "Dte", "FixType", "Latitude", "Longitude", "MessageID", "Name",
    "PositionAccuracy", "Raim", "RepeatIndicator", "Sog", "Spare1", "Spare2", "Spare3", "Timestamp", "TrueHeading",
    "Type", "UserID", "Valid")
STATIC_DATA_REPORT_FIELDS = ("MessageID", "PartNumber", "RepeatIndicator", "ReportA", "ReportB", "Reserved", "UserID",
                             "Valid")
STATIC_REPORT_A_FIELDS = ("Name", "Valid")
STATIC_REPORT_B_FIELDS = ("CallSign", "Dimension", "FixType", "ShipType", "Spare", "Valid", "VenderIDModel",
                          "VenderIDSerial", "VendorIDName")


def _report_a(bits: str | None) -> dict:
    if bits is None:
        return {"Name": "", "Valid": False}
    return {"Name": _text(bits, 40, 120), "Valid": True}


def _report_b(bits: str | None) -> dict:
    if bits is None:
        return {"CallSign": "", "Dimension": {"A": 0, "B": 0, "C": 0, "D": 0}, "FixType": 0, "ShipType": 0, "Spare": 0,
                "Valid": False, "VenderIDModel": 0, "VenderIDSerial": 0, "VendorIDName": ""}
    # Vendor ID (M.1371-4 on): 3 characters of maker, 4 bits of model, 20 bits of serial.
    return {"CallSign": _text(bits, 90, 42), "Dimension": _dimension(bits, 132), "FixType": _u(bits, 162, 4),
            "ShipType": _u(bits, 40, 8), "Spare": _u(bits, 166, 2), "Valid": True,
            "VenderIDModel": _u(bits, 66, 4), "VenderIDSerial": _u(bits, 70, 20), "VendorIDName": _text(bits, 48, 18)}


def decode(bits: str) -> tuple[str, dict] | None:
    """One assembled message's bits -> (AISStream MessageType, its body), or
    None for a type we don't take or a message too short to read."""
    mtype = _u(bits, 0, 6)
    mmsi = _u(bits, 8, 30)
    if mtype is None or mmsi is None:
        return None
    repeat = _u(bits, 6, 2)
    if mtype in (1, 2, 3):
        if len(bits) < 137:
            return None
        lat, lon = _latlon(bits, 61, 89)
        return "PositionReport", {
            "MessageID": mtype, "RepeatIndicator": repeat, "UserID": mmsi, "Valid": True,
            "NavigationalStatus": _u(bits, 38, 4), "RateOfTurn": _i(bits, 42, 8), "Sog": _speed(_u(bits, 50, 10)),
            "PositionAccuracy": _b(bits, 60), "Longitude": lon, "Latitude": lat, "Cog": _cog(_u(bits, 116, 12)),
            "TrueHeading": _u(bits, 128, 9), "Timestamp": _u(bits, 137, 6),
            "SpecialManoeuvreIndicator": _u(bits, 143, 2), "Spare": _u(bits, 145, 3), "Raim": _b(bits, 148),
            "CommunicationState": _u(bits, 149, 19),
        }
    if mtype == 18:
        if len(bits) < 133:
            return None
        lat, lon = _latlon(bits, 57, 85)
        return "StandardClassBPositionReport", {
            "AssignedMode": _b(bits, 146), "ClassBBand": _b(bits, 144), "ClassBDisplay": _b(bits, 142),
            "ClassBDsc": _b(bits, 143), "ClassBMsg22": _b(bits, 145), "ClassBUnit": _b(bits, 141),
            "Cog": _cog(_u(bits, 112, 12)), "CommunicationState": _u(bits, 149, 19),
            "CommunicationStateIsItdma": _b(bits, 148), "Latitude": lat, "Longitude": lon, "MessageID": mtype,
            "PositionAccuracy": _b(bits, 56), "Raim": _b(bits, 147), "RepeatIndicator": repeat,
            "Sog": _speed(_u(bits, 46, 10)), "Spare1": _u(bits, 38, 8), "Spare2": _u(bits, 139, 2),
            "Timestamp": _u(bits, 133, 6), "TrueHeading": _u(bits, 124, 9), "UserID": mmsi, "Valid": True,
        }
    if mtype == 19:
        if len(bits) < 301:
            return None
        lat, lon = _latlon(bits, 57, 85)
        return "ExtendedClassBPositionReport", {
            "AssignedMode": _b(bits, 307), "Cog": _cog(_u(bits, 112, 12)), "Dimension": _dimension(bits, 271),
            "Dte": _b(bits, 306), "FixType": _u(bits, 301, 4), "Latitude": lat, "Longitude": lon, "MessageID": mtype,
            "Name": _text(bits, 143, 120), "PositionAccuracy": _b(bits, 56), "Raim": _b(bits, 305),
            "RepeatIndicator": repeat, "Sog": _speed(_u(bits, 46, 10)), "Spare1": _u(bits, 38, 8),
            "Spare2": _u(bits, 139, 4), "Spare3": _u(bits, 308, 4), "Timestamp": _u(bits, 133, 6),
            "TrueHeading": _u(bits, 124, 9), "Type": _u(bits, 263, 8), "UserID": mmsi, "Valid": True,
        }
    if mtype == 5:
        # 424 bits by the standard; some transmitters send a few short, so
        # read what's there (a cut destination reads shorter, never wrong).
        if len(bits) < 270:
            return None
        return "ShipStaticData", {
            "AisVersion": _u(bits, 38, 2), "CallSign": _text(bits, 70, 42), "Destination": _text(bits, 302, 120),
            "Dimension": _dimension(bits, 240), "Dte": _b(bits, 422),
            "Eta": {"Day": _u(bits, 278, 5), "Hour": _u(bits, 283, 5), "Minute": _u(bits, 288, 6),
                    "Month": _u(bits, 274, 4)},
            "FixType": _u(bits, 270, 4), "ImoNumber": _u(bits, 40, 30),
            "MaximumStaticDraught": _n((_u(bits, 294, 8) or 0) / 10.0), "MessageID": mtype,
            "Name": _text(bits, 112, 120), "RepeatIndicator": repeat, "Spare": _b(bits, 423),
            "Type": _u(bits, 232, 8), "UserID": mmsi, "Valid": True,
        }
    if mtype == 24:
        # The 2-bit part number: its high bit AISStream's Reserved, its low bit PartNumber (false = A, true = B).
        part = _u(bits, 38, 2)
        if part == 0 and len(bits) >= 160:
            report_a, report_b = _report_a(bits), _report_b(None)
        elif part == 1 and len(bits) >= 162:
            report_a, report_b = _report_a(None), _report_b(bits)
        else:
            return None
        return "StaticDataReport", {
            "MessageID": mtype, "PartNumber": part == 1, "RepeatIndicator": repeat, "ReportA": report_a,
            "ReportB": report_b, "Reserved": _u(bits, 38, 1), "UserID": mmsi, "Valid": True,
        }
    return None


def _time_utc(ts: float) -> str:
    """AISStream's MetaData time format, e.g. '2026-10-20 22:45:00.000000000 +0000 UTC'."""
    whole = int(ts)
    nanos = int(round((ts - whole) * 1e9))
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(whole)) + f".{nanos:09d} +0000 UTC"


@dataclass
class StationStats:
    """What a decoder has counted."""
    lines: int = 0
    bad_checksum: int = 0
    not_ais: int = 0
    messages: int = 0
    other_types: int = 0
    vessels: int = 0          # distinct ships remembered (at most MAX_SHIPS)


class NmeaDecoder:
    """Feeds raw lines; returns AISStream-shaped envelopes.

    Holds multi-part fragments until complete, and the last position and name
    per MMSI so a static message carries MetaData latitude/longitude the way
    AISStream's do.
    """

    def __init__(self, station: str = "station", clock=time.time):
        self.station = station
        self.clock = clock
        self.stats = StationStats()
        self._parts: dict[tuple[str, str, int], tuple[float, list[str | None], int]] = {}
        self._pruned_at = float("-inf")
        self._last_pos: OrderedDict[int, tuple[float, float]] = OrderedDict()
        self._last_name: OrderedDict[int, str] = OrderedDict()
        self._ships: OrderedDict[int, None] = OrderedDict()

    def feed(self, line: str) -> dict | None:
        """One NMEA line -> an envelope, or None (a fragment, a bad line, a
        type we don't take)."""
        line = line.strip()
        if not line:
            return None
        self.stats.lines += 1
        # A tag block (\\s:...,c:...*hh\\) may lead the sentence; skip it.
        if line.startswith("\\"):
            end = line.find("\\", 1)
            line = line[end + 1:] if end > 0 else line
        if not checksum_ok(line):
            self.stats.bad_checksum += 1
            return None
        fields = line[1:line.rindex("*")].split(",")
        if len(fields) < 7 or fields[0] not in _TALKERS:
            self.stats.not_ais += 1
            return None
        try:
            count, number = int(fields[1]), int(fields[2])
            fill = int(fields[6] or 0)
        except ValueError:
            self.stats.not_ais += 1
            return None
        if not (1 <= count <= MAX_FRAGMENTS and 1 <= number <= count):
            self.stats.not_ais += 1
            return None
        seq, channel, payload = fields[3], fields[4], fields[5]
        now = self.clock()
        if count == 1:
            assembled, fill_bits = payload, fill
        else:
            assembled, fill_bits = self._assemble(seq, channel, count, number, payload, fill, now)
            if assembled is None:
                return None
        try:
            bits = _bits(assembled, fill_bits)
        except ValueError:
            self.stats.not_ais += 1
            return None
        return self._envelope(bits, now)

    def _assemble(self, seq, channel, count, number, payload, fill, now):
        if now - self._pruned_at >= PRUNE_EVERY_S:
            self._pruned_at = now
            for key in [k for k, (t0, _, _) in self._parts.items() if now - t0 > FRAGMENT_TTL_S]:
                del self._parts[key]
        key = (seq, channel, count)
        if number == 1 or key not in self._parts:
            self._parts.pop(key, None)
            while len(self._parts) >= MAX_OPEN_MESSAGES:
                del self._parts[next(iter(self._parts))]   # the oldest waiting message
            self._parts[key] = (now, [None] * count, 0)
        t0, parts, last_fill = self._parts[key]
        if now - t0 > FRAGMENT_TTL_S:   # expired since the last sweep: start again from this part
            del self._parts[key]
            if number != 1:
                return None, 0
            return self._assemble(seq, channel, count, number, payload, fill, now)
        parts[number - 1] = payload
        if number == count:
            last_fill = fill
        self._parts[key] = (t0, parts, last_fill)
        if any(p is None for p in parts):
            return None, 0
        del self._parts[key]
        return "".join(parts), last_fill

    @staticmethod
    def _remember(memory: OrderedDict, mmsi: int, value) -> None:
        """Set a ship's entry as the most recent; past MAX_SHIPS the least recently heard ship is forgotten."""
        memory[mmsi] = value
        memory.move_to_end(mmsi)
        if len(memory) > MAX_SHIPS:
            memory.popitem(last=False)

    def _envelope(self, bits: str, now: float) -> dict | None:
        decoded = decode(bits)
        if decoded is None:
            self.stats.other_types += 1
            return None
        mtype, body = decoded
        mmsi = int(body["UserID"])
        is_position = mtype in ("PositionReport", "StandardClassBPositionReport", "ExtendedClassBPositionReport")
        if is_position and (body.get("Latitude") is None or body.get("Longitude") is None):
            # A position report without a usable position (91/181): nothing to place.
            self.stats.other_types += 1
            return None
        self.stats.messages += 1
        self._remember(self._ships, mmsi, None)
        self.stats.vessels = len(self._ships)
        if body.get("Latitude") is not None and body.get("Longitude") is not None:
            self._remember(self._last_pos, mmsi, (body["Latitude"], body["Longitude"]))
        # MetaData.ShipName as before: the name trimmed (the body keeps AISStream's text as sent).
        name = (body.get("Name") or (body.get("ReportA") or {}).get("Name") or "").strip()
        if name:
            self._remember(self._last_name, mmsi, name)
        meta = {"MMSI": mmsi, "ShipName": self._last_name.get(mmsi, ""), "time_utc": _time_utc(now),
                "Station": self.station}
        pos = self._last_pos.get(mmsi)
        if pos is not None:
            meta["latitude"], meta["longitude"] = pos
        return {"MessageType": mtype, "MetaData": meta, "Message": {mtype: body}}
