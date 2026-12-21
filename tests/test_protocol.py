# SPDX-License-Identifier: AGPL-3.0-or-later
"""AISStream's subscription and filters (aiswire/protocol.py)."""
from __future__ import annotations

import json
import unittest

from aiswire import protocol as p

SF_BOX = [[37.5, -122.6], [38.0, -122.1]]


def position(mmsi: int, lat: float = 32.78, lon: float = -79.92) -> dict:
    return {"MessageType": "PositionReport", "MetaData": {"MMSI": mmsi, "latitude": lat, "longitude": lon},
            "Message": {"PositionReport": {"UserID": mmsi, "Latitude": lat, "Longitude": lon}}}


class SubscriptionTests(unittest.TestCase):
    def refused(self, doc) -> str:
        with self.assertRaises(p.SubscriptionError) as ctx:
            p.parse_subscription(doc if isinstance(doc, str) else json.dumps(doc))
        return str(ctx.exception)

    def test_shape(self):
        sub = p.parse_subscription(json.dumps({"APIKey": "k", "BoundingBoxes": [[[38.0, -122.1], [37.5, -122.6]]]}))
        self.assertEqual(sub.boxes, ((37.5, 38.0, -122.6, -122.1),), "two corners in any order")
        self.assertIsNone(sub.mmsis)
        self.assertIsNone(sub.types)
        sub = p.parse_subscription(json.dumps({"APIKey": "k", "BoundingBoxes": [SF_BOX],
                                               "FiltersShipMMSI": ["366053209"],
                                               "FilterMessageTypes": ["PositionReport", "AidsToNavigationReport"]}))
        self.assertEqual(sub.mmsis, {"366053209"})
        self.assertEqual(sub.types, {"PositionReport", "AidsToNavigationReport"})
        # Empty optional lists mean no filter, as AISStream reads them.
        sub = p.parse_subscription(json.dumps({"APIKey": "k", "BoundingBoxes": [SF_BOX], "FiltersShipMMSI": [],
                                               "FilterMessageTypes": []}))
        self.assertIsNone(sub.mmsis)
        self.assertIsNone(sub.types)

    def test_refusals(self):
        self.assertIn("JSON", self.refused("{not json"))
        self.assertIn("object", self.refused([1, 2]))
        self.assertEqual(self.refused({"BoundingBoxes": [SF_BOX]}), p.ERR_KEY)
        self.assertEqual(self.refused({"APIKey": "", "BoundingBoxes": [SF_BOX]}), p.ERR_KEY)
        self.assertIn("BoundingBoxes", self.refused({"APIKey": "k"}))
        self.assertIn("BoundingBoxes", self.refused({"APIKey": "k", "BoundingBoxes": []}))
        self.assertIn("two corners", self.refused({"APIKey": "k", "BoundingBoxes": [[37.5, -122.6, 38.0, -122.1]]}))
        self.assertIn("two corners", self.refused({"APIKey": "k", "BoundingBoxes": [[[37.5, -122.6]]]}))
        self.assertIn("numbers", self.refused({"APIKey": "k", "BoundingBoxes": [[["37.5", -122.6], [38, -122]]]}))
        self.assertIn("numbers", self.refused({"APIKey": "k", "BoundingBoxes": [[[True, -122.6], [38, -122]]]}))
        self.assertIn("within", self.refused({"APIKey": "k", "BoundingBoxes": [[[95, -122.6], [38, -122]]]}))
        self.assertIn("within", self.refused({"APIKey": "k", "BoundingBoxes": [[[37, -190], [38, -122]]]}))
        self.assertIn("MMSI strings", self.refused({"APIKey": "k", "BoundingBoxes": [SF_BOX],
                                                    "FiltersShipMMSI": [366053209]}))
        self.assertIn("MMSI strings", self.refused({"APIKey": "k", "BoundingBoxes": [SF_BOX],
                                                    "FiltersShipMMSI": "366053209"}))
        self.assertIn("MMSI strings", self.refused({"APIKey": "k", "BoundingBoxes": [SF_BOX],
                                                    "FiltersShipMMSI": ["36605320\u00b2"]}),
                      "a superscript digit is refused, not a crash")
        self.assertIn("at most 50", self.refused({"APIKey": "k", "BoundingBoxes": [SF_BOX],
                                                  "FiltersShipMMSI": [str(366000000 + i) for i in range(51)]}))
        self.assertIn("unknown message type Bogus", self.refused({"APIKey": "k", "BoundingBoxes": [SF_BOX],
                                                                  "FilterMessageTypes": ["PositionReport", "Bogus"]}))
        self.assertIn("at most", self.refused({"APIKey": "k", "BoundingBoxes": [SF_BOX] * (p.MAX_BOXES + 1)}))


class FilterTests(unittest.TestCase):
    def test_filters(self):
        sub = p.parse_subscription(json.dumps({"APIKey": "k", "BoundingBoxes": [[[33.0, -79.5], [32.5, -80.2]],
                                                                                SF_BOX]}))
        msg = position(366000001)
        self.assertTrue(sub.wants(msg, 32.78, -79.92), "inside the first box")
        self.assertTrue(sub.wants(msg, 37.8, -122.34), "inside the second box")
        self.assertTrue(sub.wants(msg, 33.0, -79.5), "a corner itself is inside")
        self.assertFalse(sub.wants(msg, 40.0, -74.0), "outside every box")
        self.assertFalse(sub.wants(msg, None, None), "no known position, no box")
        by_mmsi = p.Subscription("k", sub.boxes, mmsis=frozenset({"366000001"}))
        self.assertTrue(by_mmsi.wants(msg, 32.78, -79.92))
        self.assertFalse(by_mmsi.wants(position(366000002), 32.78, -79.92))
        by_type = p.Subscription("k", sub.boxes, types=frozenset({"ShipStaticData"}))
        self.assertFalse(by_type.wants(msg, 32.78, -79.92))
        static = {"MessageType": "ShipStaticData", "MetaData": {"MMSI": 366000001}, "Message": {"ShipStaticData": {}}}
        self.assertTrue(by_type.wants(static, 32.78, -79.92))


if __name__ == "__main__":
    unittest.main()
