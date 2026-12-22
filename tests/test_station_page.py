# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station page (aiswire/station_page.py): the address from a name, the neighborhood that hides the point, the
range maths, the ship counts the server keeps, the page's figures, and GET /stations/<slug>.json end to end against
the in-process database. The station's point must never appear in what the page serves."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import unittest
from datetime import datetime, timedelta, timezone

from aiswire import server as srv
from aiswire import station_page as sp
from aiswire.keys import key_hash
from tests.encoder import class_a, sentences
from tests.fake_db import MemoryDatabase, accept

POINT = (32.7765, -79.9311)


class Pure(unittest.TestCase):
    def test_slug(self):
        self.assertEqual(sp.slug("Charleston 1"), "charleston-1")
        self.assertEqual(sp.slug("  Gijón / El Musel "), "gijon-el-musel")
        self.assertEqual(sp.slug("***"), "station")

    def test_distance_and_bearing(self):
        km, b = sp.distance_bearing(32.0, -79.0, 33.0, -79.0)
        self.assertAlmostEqual(km, 111.2, delta=0.3)
        self.assertAlmostEqual(b, 0.0, delta=0.01)
        km, b = sp.distance_bearing(0.0, 0.0, 0.0, 1.0)
        self.assertAlmostEqual(b, 90.0, delta=0.01)
        self.assertEqual([sp.sector(x) for x in (0, 11, 12, 90, 180, 350)], [0, 0, 1, 4, 8, 0])

    def test_neighborhood_hides_the_point(self):
        c = sp.neighborhood(*POINT)
        self.assertEqual(c, sp.neighborhood(*POINT), "the same point, the same circle")
        self.assertEqual(c, sp.neighborhood(POINT[0] + 0.0005, POINT[1] - 0.0005), "a step away, the same circle")
        km, _ = sp.distance_bearing(*POINT, *c)
        self.assertGreater(km, 0.01)
        self.assertLess(km, sp.NEIGHBORHOOD_KM * 0.75, "the station lies well inside the circle")

    def test_watch(self):
        w = sp.Watch()
        t = 1_800_000_000.0
        north = (POINT[0] + 0.09, POINT[1])          # about 10 km north
        w.add("s1", "America/New_York", 1, t, *north, point=POINT)
        w.add("s1", "America/New_York", 1, t + 5, POINT[0] + 0.045, POINT[1], point=POINT)   # nearer: not farther
        w.add("s1", "America/New_York", 2, t, 40.0, -79.9, point=POINT)                      # 800 km: a bad report
        w.add("s1", "America/New_York", 3, t, None, None, point=POINT)                       # no position
        w.add("s2", "America/New_York", 4, t, *north, point=None)                            # no point: no range
        for reason in (None, None, "duplicate", "bad_mmsi", "jump", "excluded"):
            w.check("s1", t, reason)
        hours, days = w.rows()
        by = {r[0]: r for r in hours}
        _, hour, ships, placed, sectors, dists, checked, bad, jumps = by["s1"]
        self.assertEqual((checked, bad, jumps), (5, 1, 1), "a government vessel's message is not among those checked")
        self.assertEqual(by["s2"][6:], (0, 0, 0))
        self.assertEqual((ships, placed, len(dists)), (3, 1, 1))
        self.assertAlmostEqual(dists[0], 10.0, delta=0.1)
        self.assertAlmostEqual(sectors[0], 10.0, delta=0.1)
        self.assertEqual(sum(1 for k in sectors if k), 1)
        self.assertEqual(by["s2"][2:4], (1, 0))
        self.assertEqual(hour.timestamp() % 3600, 0)
        self.assertEqual(sorted((d[0], d[2]) for d in days), [("s1", 3), ("s2", 1)])
        w.written(t + 60)
        self.assertEqual(len(w.hours), 2, "the hour under way is kept")
        w.written(t + 2 * 86400)
        self.assertFalse(w.hours)
        self.assertFalse(w.days)


class Page(unittest.TestCase):
    def test_figures(self):
        tz = sp.zone("America/New_York")
        now_local = datetime(2026, 12, 20, 15, 30, tzinfo=tz)
        now = now_local.timestamp()
        first = datetime(2026, 12, 18, 0, 0, tzinfo=tz).astimezone(timezone.utc)
        this_hour = now_local.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        hourly = []
        h = first
        while h <= this_hour:
            minutes = 30 if h.astimezone(tz).date() == datetime(2026, 12, 19).date() else 60
            hourly.append((h, minutes if h < this_hour else 30, 100))
            h += timedelta(hours=1)
        ship_hours = [(this_hour - timedelta(hours=1), 12, 3, [0.0] * 4 + [25.0] + [0.0] * 11, [2.0, 6.0, 25.0]),
                      (this_hour, 5, 2, [8.0] + [0.0] * 15, [4.0, 8.0])]
        d = sp.StationPageData(name="Charleston 1", area="Charleston Harbor", tz="America/New_York",
                               created_at=first, last_post_at=datetime.fromtimestamp(now - 30, timezone.utc),
                               lat=POINT[0], lon=POINT[1], first_minute=first,
                               minutes_all=sum(m for _, m, _ in hourly), hourly=hourly, ship_hours=ship_hours,
                               ship_days=[(datetime(2026, 12, 20).date(), 40)],
                               check_hours=[(this_hour - timedelta(days=40), 900, 9, 0),     # before the 30 days
                                            (this_hour - timedelta(hours=1), 1000, 3, 2), (this_hour, 0, 0, 0),
                                            (this_hour, 600, 1, 4)])
        got = sp.page(d, now, "online", 9, 2)
        self.assertEqual(got["checks"], {"since": None, "checked": 1600, "bad_mmsi": 4, "jump": 6, "kept_pct": 99.4},
                         "the last 30 days only; counting began before them")
        recent = sp.page(dataclasses.replace(d, check_hours=d.check_hours[1:]), now, "online", 9, 2)["checks"]
        self.assertEqual(recent["since"], (this_hour - timedelta(hours=1)).isoformat(), "when counting began")
        self.assertEqual([x["day"] for x in got["days"]], ["2026-12-18", "2026-12-19", "2026-12-20"],
                         "days from the first one only")
        self.assertEqual([x["uptime"] for x in got["days"]], [100.0, 50.0, 100.0])
        self.assertEqual(got["days"][2]["ships"], 40)
        self.assertIsNone(got["days"][0]["ships"], "no count stored is none, never a zero")
        self.assertEqual(got["streak_days"], 1, "today and the day before the gap")
        self.assertEqual(got["hours_on_watch"], got["hours_on_watch"] // 1)
        self.assertEqual(len(got["last_24h"]), 24)
        self.assertEqual(got["last_24h"][-1]["ships"], 5)
        self.assertEqual(sum(got["busiest_hours"]), 100 * len(hourly))
        self.assertEqual([x["messages"] for x in got["days"]], [2400, 2400, 1600],
                         "a day's messages are the sum of its own local hours")
        self.assertEqual(sum(x["messages"] for x in got["days"]), sum(got["busiest_hours"]))
        r = got["range"]
        self.assertEqual((r["typical_km"], r["p90_km"], r["farthest_km"], r["farthest_toward"], r["placed"]),
                         (6.0, 25.0, 25.0, "east", 5))
        self.assertEqual(r["radius_km"], sp.NEIGHBORHOOD_KM)
        body = json.dumps(got)
        self.assertNotIn(str(POINT[0]), body, "the point is never served")
        self.assertNotIn(str(POINT[1]), body)

    def test_no_point_no_range_and_a_new_station(self):
        now = 1_800_000_000.0
        d = sp.StationPageData(name="New", area="", tz="Nowhere/Invalid", created_at=datetime.now(timezone.utc),
                               last_post_at=None, lat=None, lon=None, first_minute=None, minutes_all=0,
                               hourly=[], ship_hours=[], ship_days=[])
        got = sp.page(d, now, "not_connected", 0, 0)
        self.assertIsNone(got["range"])
        self.assertIsNone(got["checks"], "nothing checked yet: no figures, never zeros")
        self.assertEqual((got["days"], got["last_24h"], got["uptime_30d"], got["streak_days"]), ([], [], None, 0))


class FakeRequest:
    def __init__(self, file: str):
        self.match_info = {"file": file}


class Endpoint(unittest.TestCase):
    def test_end_to_end(self):
        t = [1_800_000_000.0]
        db = MemoryDatabase()
        s = srv.StreamServer(db, clock=lambda: t[0])

        async def setup():
            a = await db.station_add("Charleston 1", "Charleston Harbor", key_hash("st_a"))
            await db.station_add("Quiet", "", key_hash("st_b"))           # stream off: no page
            await db.station_set(a, stream_on=True)
            await accept(db, a, range_shown=True)
            await db.station_point(a, *POINT)
            db.stations_[a].last_post_at = datetime.fromtimestamp(t[0] - 20, timezone.utc)
            await s.intake.reload()
            return a
        sid = asyncio.run(setup())
        for mmsi, lat in ((367000001, 32.70), (367000002, 32.85)):
            [line] = sentences(class_a(mmsi, lat, -79.93, 54, 1720, 170, 0))
            s.take("Charleston 1", line, None, t[0])
        [line] = sentences(class_a(366900001, 32.75, -79.86, 54, 1720, 170, 0))   # US federal block: never counted
        s.take("Charleston 1", line, None, t[0])
        [line] = sentences(class_a(123456789, 32.75, -79.86, 54, 1720, 170, 0))   # no such MMSI: left out, checked
        s.take("Charleston 1", line, None, t[0])
        minute = datetime.fromtimestamp(t[0] // 60 * 60, timezone.utc)
        asyncio.run(db.station_minutes_add([(sid, minute, 3)], {}))
        asyncio.run(s.flush())
        [(_, hour), (ships, placed, sectors, dists, checked, bad, jumps)] = [k for k in db.ship_hours.items()][0]
        self.assertEqual((ships, placed), (2, 2), "a government vessel is never counted")
        self.assertEqual((checked, bad, jumps), (3, 1, 0), "the impossible MMSI checked and left out; not the government one")

        resp = asyncio.run(s.handle_station_page(FakeRequest("charleston-1.json")))
        self.assertEqual(resp.status, 200)
        got = json.loads(resp.body)
        self.assertEqual((got["name"], got["state"], got["ships_last_hour"]), ("Charleston 1", "online", 2))
        self.assertEqual(got["range"]["placed"], 2)
        # Every distance is from the public centre, never the point (the point could be worked back from them).
        centre = sp.neighborhood(*POINT)
        from_centre = [round(sp.distance_bearing(centre[0], centre[1], la, -79.93)[0], 1) for la in (32.70, 32.85)]
        from_point = [round(sp.distance_bearing(POINT[0], POINT[1], la, -79.93)[0], 1) for la in (32.70, 32.85)]
        self.assertNotEqual(from_centre, from_point)
        self.assertEqual(max(got["range"]["sectors_km"]), max(from_centre))
        self.assertEqual(got["range"]["farthest_km"], max(from_centre))
        self.assertEqual(got["checks"], {"since": hour.isoformat(), "checked": 3, "bad_mmsi": 1, "jump": 0,
                                         "kept_pct": 66.7})
        self.assertNotIn("32.7765", resp.body.decode())
        self.assertNotIn("-79.9311", resp.body.decode())
        self.assertEqual(resp.headers["Access-Control-Allow-Origin"], "*")
        # The range tick switched off (recorded): no range on the page, though the point stays set.
        asyncio.run(accept(db, sid, range_shown=False))
        asyncio.run(s.stations_changed())   # /admin calls it after recording
        unticked = json.loads(asyncio.run(s.handle_station_page(FakeRequest("charleston-1.json"))).body)
        self.assertIsNone(unticked["range"], "no range tick recorded, no range shown")
        asyncio.run(accept(db, sid, range_shown=True))
        asyncio.run(s.stations_changed())
        for missing in ("quiet.json", "nobody.json", "charleston-1"):
            self.assertEqual(asyncio.run(s.handle_station_page(FakeRequest(missing))).status, 404, missing)
        listed = asyncio.run(s.public_stations())["stations"]
        self.assertEqual([x["slug"] for x in listed], ["charleston-1"])

        db.down = True   # a cached page is still served when the database is away
        t[0] += srv.PUBLIC_CACHE_S + 1
        flaky = srv.StreamServer(db, clock=lambda: t[0])
        self.assertEqual(asyncio.run(s.handle_station_page(FakeRequest("charleston-1.json"))).status, 200)
        del flaky


if __name__ == "__main__":
    unittest.main()
