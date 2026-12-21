# SPDX-License-Identifier: AGPL-3.0-or-later
"""The decoder (aiswire/decoder.py): raw NMEA -> AISStream's envelopes. Network-free.

Published sentences check it against known values and against every field of AISStream's five message bodies (names,
key order, nesting, types); an encoder written here (bit packing per ITU-R M.1371-5, independent of the decoder's
reads) builds the rest, including a two-part type 5.
"""
from __future__ import annotations

import json
import unittest

import time

from aiswire.decoder import (EXTENDED_CLASS_B_FIELDS, FRAGMENT_TTL_S, MAX_OPEN_MESSAGES, MAX_SHIPS,
                             POSITION_REPORT_FIELDS, SHIP_STATIC_DATA_FIELDS, STANDARD_CLASS_B_FIELDS,
                             STATIC_DATA_REPORT_FIELDS, NmeaDecoder, checksum_ok, is_ais)
from tests.encoder import (_sentence, _t, _t_raw, _u, class_a, class_b, class_b_ext, sentences, static_5, static_24a,
                           static_24b)


# Real, published sentences (ITU-R M.1371 examples widely used by AIS decoders' own tests), one of each type the
# decoder takes, with every field AISStream's envelope carries: its names, its key order, its nesting, its types.
FIELD_CASES = [
    (["!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"], "PositionReport", {
        "MessageID": 1, "RepeatIndicator": 0, "UserID": 366053209, "Valid": True, "NavigationalStatus": 3,
        "RateOfTurn": 0, "Sog": 0, "PositionAccuracy": False, "Longitude": -122.34161833333333,
        "Latitude": 37.80211833333333, "Cog": 219.3, "TrueHeading": 1, "Timestamp": 59,
        "SpecialManoeuvreIndicator": 0, "Spare": 0, "Raim": False, "CommunicationState": 2281}),
    (["!AIVDM,1,1,,B,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C"], "PositionReport", {
        "MessageID": 1, "RepeatIndicator": 0, "UserID": 477553000, "Valid": True, "NavigationalStatus": 5,
        "RateOfTurn": 0, "Sog": 0, "PositionAccuracy": False, "Longitude": -122.34583333333333,
        "Latitude": 47.58283333333333, "Cog": 51, "TrueHeading": 181, "Timestamp": 15,
        "SpecialManoeuvreIndicator": 0, "Spare": 0, "Raim": False, "CommunicationState": 149208}),
    (["!AIVDM,2,1,1,A,55?MbV02;H;s<HtKR20EHE:0@T4@Dn2222222216L961O5Gf0NSQEp6ClRp8,0*1C",
      "!AIVDM,2,2,1,A,88888888880,2*25"], "ShipStaticData", {
        "AisVersion": 0, "CallSign": "3FOF8  ", "Destination": "NEW YORK            ",
        "Dimension": {"A": 225, "B": 70, "C": 1, "D": 31}, "Dte": False,
        "Eta": {"Day": 15, "Hour": 14, "Minute": 0, "Month": 5}, "FixType": 1, "ImoNumber": 9134270,
        "MaximumStaticDraught": 12.2, "MessageID": 5, "Name": "EVER DIADEM         ", "RepeatIndicator": 0,
        "Spare": False, "Type": 70, "UserID": 351759000, "Valid": True}),
    (["!AIVDM,1,1,,A,B52K>;h00Fc>jpUlNV@ikwpUoP06,0*4C"], "StandardClassBPositionReport", {
        "AssignedMode": False, "ClassBBand": True, "ClassBDisplay": False, "ClassBDsc": True, "ClassBMsg22": True,
        "ClassBUnit": True, "Cog": 79.6, "CommunicationState": 393222, "CommunicationStateIsItdma": True,
        "Latitude": 40.68454, "Longitude": -74.07213166666666, "MessageID": 18, "PositionAccuracy": False,
        "Raim": True, "RepeatIndicator": 0, "Sog": 0.1, "Spare1": 0, "Spare2": 0, "Timestamp": 49,
        "TrueHeading": 511, "UserID": 338087471, "Valid": True}),
    (["!AIVDM,1,1,,B,C5N3SRgPEnJGEBT>NhWAwwo862PaLELTBJ:V00000000S0D:R220,0*0B"], "ExtendedClassBPositionReport", {
        "AssignedMode": False, "Cog": 335.9, "Dimension": {"A": 5, "B": 21, "C": 4, "D": 4}, "Dte": False,
        "FixType": 1, "Latitude": 29.543695, "Longitude": -88.81039166666666, "MessageID": 19,
        "Name": "CAPT.J.RIMES", "PositionAccuracy": False, "Raim": False, "RepeatIndicator": 0, "Sog": 8.7,
        "Spare1": 248, "Spare2": 4, "Spare3": 0, "Timestamp": 46, "TrueHeading": 511, "Type": 70,
        "UserID": 367059850, "Valid": True}),
    (["!AIVDM,1,1,,A,H42O55i18tMET00000000000000,2*6D"], "StaticDataReport", {
        "MessageID": 24, "PartNumber": False, "RepeatIndicator": 0, "ReportA": {"Name": "PROGUY", "Valid": True},
        "ReportB": {"CallSign": "", "Dimension": {"A": 0, "B": 0, "C": 0, "D": 0}, "FixType": 0, "ShipType": 0,
                    "Spare": 0, "Valid": False, "VenderIDModel": 0, "VenderIDSerial": 0, "VendorIDName": ""},
        "Reserved": 0, "UserID": 271041815, "Valid": True}),
    (["!AIVDM,1,1,,A,H42O55lti4hhhilD3nink000?050,0*40"], "StaticDataReport", {
        "MessageID": 24, "PartNumber": True, "RepeatIndicator": 0, "ReportA": {"Name": "", "Valid": False},
        "ReportB": {"CallSign": "TC6163", "Dimension": {"A": 0, "B": 15, "C": 0, "D": 5}, "FixType": 0,
                    "ShipType": 60, "Spare": 0, "Valid": True, "VenderIDModel": 12, "VenderIDSerial": 199796,
                    "VendorIDName": "1D0"},
        "Reserved": 0, "UserID": 271041815, "Valid": True}),
]


def shape(value):
    """A value's JSON shape: key order and types all the way down (bool before int, as JSON keeps them apart)."""
    if isinstance(value, dict):
        return [(k, shape(v)) for k, v in value.items()]
    return "bool" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else type(value).__name__


class DecoderTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1_765_000_000.0]

    def test_published_sentences(self):
        dec = NmeaDecoder(station="test", clock=lambda: self.clock[0])
        env = dec.feed("!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C")
        body = env["Message"]["PositionReport"]
        self.assertEqual((env["MessageType"], body["UserID"]), ("PositionReport", 366053209))
        self.assertAlmostEqual(body["Latitude"], 37.802118, places=5)
        self.assertAlmostEqual(body["Longitude"], -122.341618, places=5)
        self.assertEqual((body["NavigationalStatus"], body["Cog"], body["TrueHeading"]), (3, 219.3, 1))
        self.assertEqual(env["MetaData"]["time_utc"], "2025-12-06 05:46:40.000000000 +0000 UTC")
        body = dec.feed("!AIVDM,1,1,,B,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C")["Message"]["PositionReport"]
        self.assertEqual((body["UserID"], body["NavigationalStatus"]), (477553000, 5))
        self.assertAlmostEqual(body["Latitude"], 47.582833, places=5)
        self.assertAlmostEqual(body["Longitude"], -122.345833, places=5)

    def test_bad_lines_counted_never_decoded(self):
        dec = NmeaDecoder()
        good = "!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"
        self.assertTrue(checksum_ok(good) and is_ais(good))
        self.assertFalse(checksum_ok(good[:-1] + "D"))
        self.assertIsNone(dec.feed(good[:-1] + "D"))
        self.assertEqual(dec.stats.bad_checksum, 1)
        self.assertIsNone(dec.feed("$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"))
        self.assertEqual(dec.stats.not_ais, 1)
        self.assertIsNone(dec.feed("   "))
        # A leading tag block is skipped.
        self.assertTrue(is_ais("\\s:station,c:1765000000*00\\" + good))
        self.assertIsNotNone(dec.feed("\\s:station,c:1765000000*00\\" + good))

    def test_class_a_and_two_part_static(self):
        dec = NmeaDecoder(station="charleston", clock=lambda: self.clock[0])
        mmsi = 367001234
        [line] = sentences(class_a(mmsi, 32.7500, -79.8600, 54, 1720, 170, 0))
        env = dec.feed(line)
        body = env["Message"]["PositionReport"]
        self.assertAlmostEqual(env["MetaData"]["latitude"], 32.75, places=5)
        self.assertAlmostEqual(env["MetaData"]["longitude"], -79.86, places=5)
        self.assertEqual((body["Sog"], body["Cog"], body["TrueHeading"], body["NavigationalStatus"]),
                         (5.4, 172, 170, 0))
        self.assertEqual(env["MetaData"]["MMSI"], mmsi)
        self.assertEqual(env["MetaData"]["Station"], "charleston")

        parts = sentences(static_5(mmsi, 9876543, "WDF1234", "HARBOR STAR", 70, 150, 50, 16, 16, "US CHS"))
        self.assertEqual(len(parts), 2)
        self.assertIsNone(dec.feed(parts[0]), "waiting for part 2")
        env = dec.feed(parts[1])
        self.assertEqual(env["MessageType"], "ShipStaticData")
        # The static message carries the last position, as AISStream's do, and the name in MetaData.ShipName.
        self.assertAlmostEqual(env["MetaData"]["latitude"], 32.75, places=5)
        self.assertEqual(env["MetaData"]["ShipName"], "HARBOR STAR")
        s = env["Message"]["ShipStaticData"]
        self.assertEqual((s["Name"], s["CallSign"], s["Destination"], s["Type"], s["ImoNumber"]),
                         ("HARBOR STAR", "WDF1234", "US CHS", 70, 9876543))
        self.assertEqual(s["Dimension"], {"A": 150, "B": 50, "C": 16, "D": 16})

        # Not available: SOG 1023 -> 102.3, COG 3600 -> 360, heading 511, as AISStream sends them.
        [line] = sentences(class_a(mmsi, 32.7510, -79.8610, 1023, 3600, 511, 1, mtype=3))
        body = dec.feed(line)["Message"]["PositionReport"]
        self.assertEqual((body["Sog"], body["Cog"], body["TrueHeading"], body["NavigationalStatus"]),
                         (102.3, 360, 511, 1))

        # A position of 91/181 (not available) is dropped, not placed at the last position.
        before = dec.stats.messages
        [line] = sentences(class_a(mmsi, 91.0, 181.0, 0, 0, 0, 0))
        self.assertIsNone(dec.feed(line))
        self.assertEqual(dec.stats.messages, before)

    def test_class_b(self):
        dec = NmeaDecoder(clock=lambda: self.clock[0])
        boat = 338123456
        [line] = sentences(class_b(boat, 32.7700, -79.9100, 61, 2450, 511))
        env = dec.feed(line)
        self.assertEqual(env["MessageType"], "StandardClassBPositionReport")
        self.assertEqual(env["Message"]["StandardClassBPositionReport"]["Sog"], 6.1)
        envs = [dec.feed(x) for x in sentences(static_24a(boat, "SEA DOG")) + sentences(
            static_24b(boat, 37, "WXY9876", 8, 4, 2, 2))]
        self.assertEqual([e["MessageType"] for e in envs], ["StaticDataReport"] * 2)
        self.assertEqual(envs[0]["Message"]["StaticDataReport"]["ReportA"]["Name"], "SEA DOG")
        b = envs[1]["Message"]["StaticDataReport"]["ReportB"]
        self.assertEqual((b["ShipType"], b["CallSign"], b["Valid"]), (37, "WXY9876", True))
        self.assertEqual(envs[1]["MetaData"]["ShipName"], "SEA DOG")

        ext = 338654321
        for line in sentences(class_b_ext(ext, 32.7800, -79.9200, "BLUE HERON", 36, 6, 4, 2, 1)):
            env = dec.feed(line)
        self.assertEqual(env["MessageType"], "ExtendedClassBPositionReport")
        e = env["Message"]["ExtendedClassBPositionReport"]
        self.assertEqual((e["Name"], e["Type"], e["Sog"]), ("BLUE HERON", 36, 5.2))

    def test_fragments(self):
        dec = NmeaDecoder(clock=lambda: self.clock[0])
        parts = sentences(static_5(367001234, 1, "A", "LATE", 70, 1, 1, 1, 1, "X"), seq="7")
        self.assertIsNone(dec.feed(parts[1]), "an orphan part 2 waits for nothing")
        dec2 = NmeaDecoder(clock=lambda: self.clock[0])
        self.assertIsNone(dec2.feed(parts[0]))
        self.clock[0] += FRAGMENT_TTL_S + 1
        self.assertIsNone(dec2.feed(parts[1]), "an expired part 1 is dropped")
        self.assertFalse(dec2.stats.messages)
        # Two interleaved type 5s on different sequence ids both complete.
        a = sentences(static_5(111111111, 1, "AAA", "ALPHA", 70, 1, 1, 1, 1, "X"), seq="1")
        b = sentences(static_5(222222222, 1, "BBB", "BRAVO", 70, 1, 1, 1, 1, "Y"), seq="2")
        got = [dec2.feed(x) for x in (a[0], b[0], b[1], a[1])]
        self.assertEqual([g["Message"]["ShipStaticData"]["Name"] for g in got if g], ["BRAVO", "ALPHA"])

    def test_unsupported_types_counted(self):
        dec = NmeaDecoder()
        [line] = sentences(_u(21, 6) + _u(0, 2) + _u(993672000, 30) + "0" * 234)
        self.assertIsNone(dec.feed(line))
        self.assertEqual(dec.stats.other_types, 1)
        self.assertFalse(dec.stats.vessels)

    def test_field_parity_with_aisstream(self):
        """Every field of AISStream's five message bodies, so an AISStream client reading any field keeps working."""
        dec = NmeaDecoder(station="test", clock=lambda: 1_765_000_000.0)
        for lines, mtype, want in FIELD_CASES:
            with self.subTest(mtype=mtype, mmsi=want["UserID"]):
                got = [dec.feed(line) for line in lines]
                self.assertEqual(got[:-1], [None] * (len(lines) - 1))
                env = got[-1]
                self.assertEqual((env["MessageType"], list(env["Message"])), (mtype, [mtype]))
                body = env["Message"][mtype]
                self.assertEqual(list(body), list(want), "every name, in AISStream's order")
                self.assertEqual(shape(body), shape(want), "nesting and types")
                for k, v in want.items():
                    if isinstance(v, float):
                        self.assertAlmostEqual(body[k], v, places=9, msg=k)
                    else:
                        self.assertEqual(body[k], v, k)
                self.assertLessEqual(set(env["MetaData"]),
                                     {"MMSI", "ShipName", "time_utc", "Station", "latitude", "longitude"})
                self.assertEqual(env["MetaData"]["ShipName"], env["MetaData"]["ShipName"].strip())
                # Whole numbers written as AISStream's JSON writes them (Sog 0, Cog 51), never 0.0.
                text = json.dumps(env)
                self.assertNotIn('"Sog": 0.0', text)
                self.assertNotIn('"Cog": 51.0', text)
        self.assertEqual((dec.stats.messages, dec.stats.other_types, dec.stats.bad_checksum), (7, 0, 0))

    def test_field_tuples_match_bodies(self):
        expected = {"PositionReport": POSITION_REPORT_FIELDS, "ShipStaticData": SHIP_STATIC_DATA_FIELDS,
                    "StandardClassBPositionReport": STANDARD_CLASS_B_FIELDS,
                    "ExtendedClassBPositionReport": EXTENDED_CLASS_B_FIELDS, "StaticDataReport": STATIC_DATA_REPORT_FIELDS}
        for _, mtype, want in FIELD_CASES:
            self.assertEqual(tuple(want), expected[mtype], mtype)

    def test_every_class_a_field_from_its_bits(self):
        # A rate of turn of -128 (not available) raw, as AISStream gives it, a repeat, the flags, the radio state.
        [line] = sentences(class_a(367001234, 32.75, -79.86, 54, 1720, 170, 0, mtype=3, repeat=1, rot=-128,
                                   accuracy=1, second=33, manoeuvre=2, raim=1, radio=114815))
        body = NmeaDecoder().feed(line)["Message"]["PositionReport"]
        self.assertEqual((body["MessageID"], body["RepeatIndicator"], body["RateOfTurn"]), (3, 1, -128))
        self.assertIs(body["PositionAccuracy"], True)
        self.assertIs(body["Raim"], True)
        self.assertEqual((body["Timestamp"], body["SpecialManoeuvreIndicator"], body["CommunicationState"]),
                         (33, 2, 114815))
        self.assertIs(body["Valid"], True)
        [line] = sentences(class_a(367001234, 32.75, -79.86, 54, 1720, 170, 0, rot=127))
        self.assertEqual(NmeaDecoder().feed(line)["Message"]["PositionReport"]["RateOfTurn"], 127)

    def test_text_as_aisstream_gives_it(self):
        # '@' padding cut, a transmitter's own spaces kept, an empty field "".
        for name in ("SEA DOG", ""):
            env = NmeaDecoder().feed(sentences(static_24a(338123456, name))[0])
            self.assertEqual(env["Message"]["StaticDataReport"]["ReportA"]["Name"], name)
        bits = _u(24, 6) + _u(0, 2) + _u(338123456, 30) + _u(0, 2) + _t_raw("SEA DOG".ljust(20)) + _u(0, 8)
        env = NmeaDecoder().feed(sentences(bits)[0])
        self.assertEqual(env["Message"]["StaticDataReport"]["ReportA"]["Name"], "SEA DOG             ")
        self.assertEqual(env["MetaData"]["ShipName"], "SEA DOG", "MetaData.ShipName trimmed")
        env = NmeaDecoder().feed(sentences(static_24b(338123456, 37, "", 8, 4, 2, 2))[0])
        self.assertEqual(env["Message"]["StaticDataReport"]["ReportB"]["CallSign"], "")
        # The space-padded type 5 keeps its padding in the body, trimmed in MetaData.ShipName.
        dec = NmeaDecoder()
        dec.feed(FIELD_CASES[2][0][0])
        env = dec.feed(FIELD_CASES[2][0][1])
        self.assertEqual(env["Message"]["ShipStaticData"]["Name"], "EVER DIADEM         ")
        self.assertEqual(env["MetaData"]["ShipName"], "EVER DIADEM")

    def test_short_type_5_carries_nulls(self):
        # A type 5 sent short (some transmitters cut it): read as far as it goes, the fields it lacks null.
        full = static_5(367001234, 9876543, "WDF1234", "HARBOR STAR", 70, 150, 50, 16, 16, "US CHS")
        dec = NmeaDecoder()
        env = None
        for line in sentences(full[:300]):
            env = dec.feed(line)
        body = env["Message"]["ShipStaticData"]
        self.assertEqual(list(body), list(FIELD_CASES[2][2]))
        self.assertEqual((body["Name"], body["Destination"]), ("HARBOR STAR", ""))
        self.assertIsNone(body["Dte"])
        self.assertIsNone(body["Spare"])
        self.assertIs(body["Valid"], True)



class HostileStation(unittest.TestCase):
    """A station token's holder sends whatever lines they like: none may run the server out of memory or time."""

    def test_fragment_counts_bounded(self):
        dec = NmeaDecoder()
        for count, number in ((20_000_000, 1), (10, 1), (0, 1), (2, 3), (2, 0)):
            line = _sentence("13u?etPv2;0n:dDPwUM1U1Cb069D", 0, count=count, number=number, seq="1")
            self.assertTrue(checksum_ok(line))
            self.assertIsNone(dec.feed(line), (count, number))
        self.assertEqual(dec.stats.not_ais, 5, "refused before anything is set aside for its parts")
        self.assertEqual(dec._parts, {})

    def test_open_messages_bounded_and_fast(self):
        dec = NmeaDecoder(clock=lambda: 1_800_000_000.0)
        lines = [_sentence("13u?etPv2;0n:dDPwUM1U1Cb069D", 0, count=2, number=1, seq=str(i % 10),
                           channel=f"C{i}") for i in range(20_000)]
        t0 = time.perf_counter()
        for line in lines:
            dec.feed(line)
        took = time.perf_counter() - t0
        self.assertLessEqual(len(dec._parts), MAX_OPEN_MESSAGES)
        self.assertLess(took, 1.0, f"20,000 first parts took {took:.2f} s")
        # A real two-part message still completes amid the flood.
        a = sentences(static_5(111111111, 1, "AAA", "ALPHA", 70, 1, 1, 1, 1, "X"), seq="7")
        got = [dec.feed(x) for x in a]
        self.assertEqual(got[-1]["Message"]["ShipStaticData"]["Name"], "ALPHA")

    def test_ship_memory_bounded(self):
        dec = NmeaDecoder()
        for i in range(MAX_SHIPS + 500):
            [line] = sentences(class_a(200_000_000 + i, 32.7, -79.9, 54, 1720, 170, 0))
            dec.feed(line)
        self.assertEqual((len(dec._last_pos), len(dec._ships), dec.stats.vessels), (MAX_SHIPS,) * 3)
        self.assertNotIn(200_000_000, dec._last_pos, "the least recently heard ship is forgotten first")
        self.assertIn(200_000_000 + MAX_SHIPS + 499, dec._last_pos)


if __name__ == "__main__":
    unittest.main()
