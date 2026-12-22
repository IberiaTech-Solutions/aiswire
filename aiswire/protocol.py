# SPDX-License-Identifier: AGPL-3.0-or-later
"""AISStream's subscription protocol, as this server speaks it (docs/PROTOCOL.md).

A client connects to the websocket at /v0/stream and, within 3 seconds, sends one JSON subscription:

    {"APIKey": "...", "BoundingBoxes": [[[lat, lon], [lat, lon]], ...],
     "FiltersShipMMSI": ["368207620", ...], "FilterMessageTypes": ["PositionReport", ...]}

BoundingBoxes is required (two corners in any order); the two filters are optional, and an empty list means no
filter. A later subscription on the same socket replaces the filters. Anything wrong is answered with one
{"error": "..."} message and the socket is closed.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

STREAM_PATH = "/v0/stream"

SUBSCRIBE_TIMEOUT_S = 3.0      # AISStream: the subscription within 3 seconds of connecting, or the socket is closed
MAX_CLIENT_MESSAGE = 64 * 1024
MAX_BOXES = 100                # AISStream publishes no limit; this keeps one socket's filter cheap
MAX_MMSI = 50                  # AISStream's FiltersShipMMSI limit

# AISStream's message type names (its FilterMessageTypes vocabulary). The stream sends the types the decoder makes
# (aiswire/decoder.py); a filter naming any other AISStream type is valid and simply matches nothing yet.
AISSTREAM_TYPES = frozenset({
    "PositionReport", "UnknownMessage", "AddressedSafetyMessage", "AddressedBinaryMessage", "AidsToNavigationReport",
    "AssignedModeCommand", "BaseStationReport", "BinaryAcknowledge", "BinaryBroadcastMessage", "ChannelManagement",
    "CoordinatedUTCInquiry", "DataLinkManagementMessage", "DataLinkManagementMessageData",
    "ExtendedClassBPositionReport", "GroupAssignmentCommand", "GnssBroadcastBinaryMessage", "Interrogation",
    "LongRangeAisBroadcastMessage", "MultiSlotBinaryMessage", "SafetyBroadcastMessage", "ShipStaticData",
    "SingleSlotBinaryMessage", "StandardClassBPositionReport", "StandardSearchAndRescueAircraftReport",
    "StaticDataReport",
})

# The errors, sent as {"error": ...}. The invalid key's wording is AISStream's own; the rest are this server's.
ERR_KEY = "Api Key Is Not Valid"
ERR_KEY_UNVERIFIED = "Api Key could not be verified right now, try again shortly"
ERR_KEY_LAPSED = "Api Key's free period has ended: subscribe at aiswire.com/key to keep using it"
ERR_KEY_PLAN_ENDED = "Api Key's plan has ended: subscribe at aiswire.com/key to keep using it"
ERR_TIMEOUT = "Subscription message not received within 3 seconds of connecting"
ERR_TOO_MANY = "Too many connections for this Api Key"
ERR_TOO_MANY_IP = "Too many connections for this Api Key from this address"
ERR_KEY_CHANGED = "APIKey cannot change on an open connection"
ERR_TOO_MANY_CONNECTS = "Too many new connections for this Api Key from this address in the last hour; try again later"
ERR_TOO_MANY_BAD_KEYS = "Too many invalid Api Keys from this address; try again in a minute"


def err_session(seconds: int) -> str:
    return f"Session limit reached: connections with this Api Key last at most {seconds} seconds; reconnect to continue"


class SubscriptionError(ValueError):
    """A subscription that is refused; its text is the client's {"error": ...}."""


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


@dataclass(frozen=True)
class Subscription:
    api_key: str
    boxes: tuple[tuple[float, float, float, float], ...]   # (south, north, west, east)
    mmsis: frozenset[str] | None = None
    types: frozenset[str] | None = None

    def wants(self, envelope: dict, lat: float | None, lon: float | None) -> bool:
        """AISStream's filters: the message's position in any box (both corners included), and, when given, its MMSI
        among FiltersShipMMSI and its type among FilterMessageTypes. A message with no known position matches no box."""
        if self.types is not None and envelope.get("MessageType") not in self.types:
            return False
        if self.mmsis is not None and str((envelope.get("MetaData") or {}).get("MMSI")) not in self.mmsis:
            return False
        if lat is None or lon is None:
            return False
        return any(s <= lat <= n and w <= lon <= e for s, n, w, e in self.boxes)


def parse_subscription(text: str | bytes) -> Subscription:
    """AISStream's subscription message, checked; SubscriptionError says what is wrong."""
    try:
        doc = json.loads(text)
    except (TypeError, ValueError, UnicodeDecodeError):
        raise SubscriptionError("Subscription message is not valid JSON") from None
    if not isinstance(doc, dict):
        raise SubscriptionError("Subscription message must be a JSON object")
    key = doc.get("APIKey")
    if not isinstance(key, str) or not key.strip():
        raise SubscriptionError(ERR_KEY)
    raw_boxes = doc.get("BoundingBoxes")
    if not isinstance(raw_boxes, list) or not raw_boxes:
        raise SubscriptionError("BoundingBoxes is required: a list of boxes, each [[lat, lon], [lat, lon]]")
    if len(raw_boxes) > MAX_BOXES:
        raise SubscriptionError(f"BoundingBoxes: at most {MAX_BOXES} boxes")
    boxes = []
    for box in raw_boxes:
        if not (isinstance(box, list) and len(box) == 2 and all(isinstance(c, list) and len(c) == 2 for c in box)):
            raise SubscriptionError("Each bounding box must be two corners, [[lat, lon], [lat, lon]]")
        (lat1, lon1), (lat2, lon2) = box
        if not all(_number(v) for v in (lat1, lon1, lat2, lon2)):
            raise SubscriptionError("Bounding box corners must be numbers")
        if not (-90 <= lat1 <= 90 and -90 <= lat2 <= 90 and -180 <= lon1 <= 180 and -180 <= lon2 <= 180):
            raise SubscriptionError("Bounding box corners must be within latitude -90..90 and longitude -180..180")
        boxes.append((min(lat1, lat2), max(lat1, lat2), min(lon1, lon2), max(lon1, lon2)))
    mmsis = None
    if doc.get("FiltersShipMMSI") is not None:
        raw = doc["FiltersShipMMSI"]
        # ASCII digits only: "²".isdigit() is True, but int() can't read it.
        if not isinstance(raw, list) or not all(isinstance(m, str) and m.isascii() and m.isdigit() and len(m) <= 9
                                                for m in raw):
            raise SubscriptionError("FiltersShipMMSI must be a list of MMSI strings")
        if len(raw) > MAX_MMSI:
            raise SubscriptionError(f"FiltersShipMMSI: at most {MAX_MMSI} MMSIs")
        mmsis = frozenset(str(int(m)) for m in raw) if raw else None
    types = None
    if doc.get("FilterMessageTypes") is not None:
        raw = doc["FilterMessageTypes"]
        if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
            raise SubscriptionError("FilterMessageTypes must be a list of message type names")
        unknown = sorted(set(raw) - AISSTREAM_TYPES)
        if unknown:
            raise SubscriptionError(f"FilterMessageTypes: unknown message type {unknown[0]}")
        types = frozenset(raw) if raw else None
    return Subscription(api_key=key, boxes=tuple(boxes), mmsis=mmsis, types=types)
