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

    def test_impossible_mmsi_left_out(self):
        good = [366012345,   # a US ship
                224123456,   # a Spanish ship
                3669123,     # a US coast station (00 3669 xxx: seven digits as a number)
                36691234,    # a group call (0 366 91234)
                993669123,   # a US aid to navigation
                983669123,   # a craft with a parent ship
                836612345,   # a handheld
                970123456, 972123456, 974123456]   # SART, man overboard, EPIRB
        bad = [0, 123456789,   # MID 123: no country
               1193046,        # 00 119: no country
               200123456, 776123456, 999999999, 912345678, 100000000, 1_000_000_000, -5]
        for mmsi in good:
            self.assertTrue(rules.valid_mmsi(mmsi), mmsi)
        for mmsi in bad:
            self.assertFalse(rules.valid_mmsi(mmsi), mmsi)
        self.assertFalse(rules.valid_mmsi(True))
        c = rules.Cleaner()
        self.assertIsNone(c.take("A", position(123456789), self.now))
        self.assertEqual(c.reason, "bad_mmsi")
        self.assertIsNotNone(c.take("A", position(366012345), self.now))
        self.assertIsNone(c.reason)
        self.assertEqual(c.counts["bad_mmsi"], 1)
        self.assertEqual(c.by_station["A"], {"in": 2, "out": 1, "duplicate": 0, "excluded": 0, "bad_mmsi": 1, "jump": 0})

    def test_impossible_jump_left_out(self):
        c = rules.Cleaner()
        t0 = self.now
        self.assertIsNotNone(c.take("A", position(366000020, 32.78, -79.92), t0, at=t0))
        # 0.5 km in a second: under JUMP_MIN_KM, never a jump (receive times shift with batching).
        self.assertIsNotNone(c.take("B", position(366000020, 32.7845, -79.92, sog=5.1), t0 + 1, at=t0 + 1))
        # 15 km in 10 s: thousands of knots. Left out, and counted for the station that sent it.
        self.assertIsNone(c.take("B", position(366000020, 32.92, -79.92, sog=5.2), t0 + 11, at=t0 + 11))
        self.assertEqual(c.reason, "jump")
        self.assertEqual(c.by_station["B"]["jump"], 1)
        # 20 knots for five minutes (about 3 km) from her last believed position is fine.
        self.assertIsNotNone(c.take("A", position(366000020, 32.812, -79.92, sog=20.0), t0 + 301, at=t0 + 301))
        # A late copy of an older report doesn't move her back in time, and isn't a jump.
        self.assertIsNotNone(c.take("B", position(366000020, 32.7846, -79.92, sog=5.3), t0 + 302, at=t0 + 2))
        self.assertIsNotNone(c.take("A", position(366000020, 32.8121, -79.92, sog=20.1), t0 + 303, at=t0 + 303))
        # A static message carries the decoder's last position for her, never checked as a jump.
        s = env("ShipStaticData", 366000020, {"Type": 70}, lat=10.0, lon=10.0)
        self.assertIsNotNone(c.take("C", s, t0 + 304, at=t0 + 304))
        # Jump after jump: her believed position was wrong; the JUMP_STRIKES-th is believed from then on.
        far = [c.take("D", position(366000020, 33.5, -79.0, sog=s_), t0 + 310 + i, at=t0 + 310 + i) is not None
               for i, s_ in enumerate([1.0, 1.1, 1.2, 1.3])]
        self.assertEqual(far, [False] * (rules.JUMP_STRIKES - 1) + [True] * (5 - rules.JUMP_STRIKES))
        # A position older than JUMP_FORGET_S is forgotten: the next one starts afresh.
        self.assertIsNotNone(c.take("A", position(366000020, 32.0, -80.5, sog=1.4), t0 + 2000, at=t0 + 2000))
        # Unavailable (91/181) or 0/0 positions are never checked.
        self.assertIsNotNone(c.take("A", position(366000020, 91.0, 181.0, sog=1.5), t0 + 2001, at=t0 + 2001))

    def test_part_b_not_valid_declares_nothing(self):
        c = rules.Cleaner()
        e = env("StaticDataReport", 338000099, {"ReportA": {"Valid": True, "Name": "X"},
                                               "ReportB": {"Valid": False, "ShipType": 35}})
        self.assertIsNotNone(c.take("A", e, self.now))
        self.assertIsNotNone(c.take("A", position(338000099), self.now))


if __name__ == "__main__":
    unittest.main()
