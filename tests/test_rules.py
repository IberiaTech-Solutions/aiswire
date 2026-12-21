# SPDX-License-Identifier: AGPL-3.0-or-later
"""The rules (aiswire/rules.py): one transmission from two stations sent once, government and Navy vessels left out,
MetaData.Station added and AISStream's fields untouched."""
from __future__ import annotations

import copy
import unittest

from aiswire import rules
from aiswire.decoder import NmeaDecoder

SF_SENTENCE = "!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"


def env(mtype: str, mmsi: int, body: dict, lat: float | None = 32.78, lon: float | None = -79.92) -> dict:
    meta = {"MMSI": mmsi, "ShipName": "TEST", "time_utc": "2026-12-20 15:00:00.000000000 +0000 UTC",
            "Station": "decoder name"}
    if lat is not None:
        meta["latitude"], meta["longitude"] = lat, lon
    return {"MessageType": mtype, "MetaData": meta, "Message": {mtype: {"UserID": mmsi, **body}}}


def position(mmsi: int, lat: float = 32.78, lon: float = -79.92, sog: float = 5.0) -> dict:
    return env("PositionReport", mmsi, {"Latitude": lat, "Longitude": lon, "Sog": sog, "Cog": 90.0,
                                        "TrueHeading": 90, "NavigationalStatus": 0}, lat, lon)


class RuleTests(unittest.TestCase):
    now = 1_000.0

    def test_two_stations_sent_once_fields_untouched(self):
        c = rules.Cleaner()
        a, b = NmeaDecoder(station="A"), NmeaDecoder(station="B")
        ea, eb = a.feed(SF_SENTENCE), b.feed(SF_SENTENCE)
        original = copy.deepcopy(ea)
        out = c.take("Station One", ea, self.now)
        self.assertIsNotNone(out)
        self.assertIsNone(c.take("Station Two", eb, self.now + 12), "the second station's copy is dropped")
        self.assertEqual(ea, original, "the incoming envelope is never changed")
        self.assertEqual(out["Message"], original["Message"], "AISStream's Message untouched")
        self.assertEqual(out["MessageType"], original["MessageType"])
        for k, v in original["MetaData"].items():
            if k != "Station":
                self.assertEqual(out["MetaData"][k], v, k)
        self.assertEqual(out["MetaData"]["Station"], "Station One", "the station's public name")
        self.assertEqual(out["MetaData"]["MMSI_String"], original["MetaData"]["MMSI"], "AISStream's MMSI_String")

    def test_a_station_never_deduplicated_against_itself(self):
        # A moored ship's identical reports are each real; two stations hearing the same three reports send three.
        c = rules.Cleaner()
        p = position(366000010, sog=0.0)
        sent = [c.take(st, p, self.now + t) is not None
                for t, st in [(0, "A"), (1, "B"), (10, "A"), (11, "B"), (20, "A"), (21, "B")]]
        self.assertEqual(sent, [True, False, True, False, True, False])
        c2 = rules.Cleaner()
        sent = [c2.take(st, p, self.now + t) is not None
                for t, st in [(0, "A"), (10, "A"), (14, "B"), (20, "B"), (25, "B")]]
        self.assertEqual(sent, [True, True, False, False, True], "B's third copy is a third transmission")
        # After the window the same content is new again; different content is never a duplicate.
        self.assertIsNotNone(c.take("B", p, self.now + 21 + rules.DEDUPE_S + 1))
        self.assertIsNotNone(c.take("B", position(366000010, sog=0.1), self.now + 22))

    def test_government_and_navy_left_out(self):
        c = rules.Cleaner()
        now = self.now
        self.assertIsNone(c.take("A", position(366912345), now), "3669xxxxx: US federal")
        self.assertIsNone(c.take("A", position(111366123), now), "111xxxxxx: SAR aircraft")
        self.assertIsNotNone(c.take("A", position(366012345), now), "366 but not 3669 stays")
        self.assertIsNotNone(c.take("A", position(36691234), now), "eight digits: not the nine-digit block")
        for mmsi in rules.EXCLUDED_MMSIS:
            self.assertIsNone(c.take("A", position(mmsi), now), f"{mmsi}: a named government ship")
        self.assertIsNotNone(c.take("A", position(366698001), now), "a neighbour of a named ship stays")
        self.assertIsNotNone(c.take("A", position(338000035), now), "before her static data she is unknown")
        self.assertIsNone(c.take("B", env("ShipStaticData", 338000035, {"Type": 35, "Name": "WARSHIP"}), now + 1))
        self.assertIsNone(c.take("A", position(338000035, sog=6.0), now + 2), "military, learned from B's static")
        self.assertIsNone(c.take("A", env("StaticDataReport", 338000055,
                                          {"ReportA": {"Valid": False}, "ReportB": {"Valid": True, "ShipType": 55}}),
                                 now))
        self.assertIsNone(c.take("A", position(338000055), now + 1), "law enforcement from a Class B part B")
        self.assertIsNone(c.take("A", env("ExtendedClassBPositionReport", 338000036, {"Type": 35}), now))
        self.assertIsNone(c.take("A", position(338000036), now))
        # A later static saying otherwise wins (a wrongly typed ship corrected by her crew).
        self.assertIsNotNone(c.take("A", env("ShipStaticData", 338000035, {"Type": 70, "Name": "CARGO"}), now + 3))
        self.assertIsNotNone(c.take("A", position(338000035, sog=7.0), now + 4))
        self.assertEqual(c.counts["excluded"], 8 + len(rules.EXCLUDED_MMSIS), c.counts)
        # A static message with no position is placed in a box by the last position heard for her.
        s = env("ShipStaticData", 366012345, {"Type": 70}, lat=None)
        self.assertEqual(c.position(c.take("A", s, now + 5)), (32.78, -79.92))

    def test_part_b_not_valid_declares_nothing(self):
        c = rules.Cleaner()
        e = env("StaticDataReport", 338000099, {"ReportA": {"Valid": True, "Name": "X"},
                                               "ReportB": {"Valid": False, "ShipType": 35}})
        self.assertIsNotNone(c.take("A", e, self.now))
        self.assertIsNotNone(c.take("A", position(338000099), self.now))


if __name__ == "__main__":
    unittest.main()
