# SPDX-License-Identifier: AGPL-3.0-or-later
"""The hub and the server's parts without sockets: connection limits per key and per address, new connections per
address per hour, a slow subscriber never holding back a fast one, the decoders per station, /status's counts, and the
usage counts per key and hour."""
from __future__ import annotations

import asyncio
import unittest

from aiswire import server as srv
from aiswire.keys import KeyRecord
from aiswire.protocol import ERR_TOO_MANY, ERR_TOO_MANY_IP, Subscription
from tests.encoder import class_a, sentences, static_5
from tests.fake_db import MemoryDatabase, accept

WORLD = ((-90, 90, -180, 180),)


def position(mmsi: int) -> dict:
    return {"MessageType": "PositionReport", "MetaData": {"MMSI": mmsi, "latitude": 32.78, "longitude": -79.92},
            "Message": {"PositionReport": {"UserID": mmsi}}}


class FakeWS:
    def __init__(self, stall: bool = False):
        self.got: list[str] = []
        self.stall = stall
        self._never = asyncio.Event()

    async def send_str(self, text):
        if self.stall:
            await self._never.wait()
        self.got.append(text)


class HubTests(unittest.IsolatedAsyncioTestCase):
    def sub(self, key: KeyRecord, peer: str, ws=None) -> srv.Subscriber:
        return srv.Subscriber(ws=ws, sub=Subscription("k", WORLD), key=key, key_hash="h", peer=peer)

    async def test_limits_per_key_and_per_address(self):
        hub = srv.Hub()
        one = KeyRecord("one", max_connections=1)
        s1, s2 = self.sub(one, "198.51.100.1"), self.sub(one, "198.51.100.2")
        self.assertIsNone(hub.admit(s1))
        self.assertEqual(hub.admit(s2), ERR_TOO_MANY)
        hub.remove(s1)
        self.assertIsNone(hub.admit(s2))
        self.assertEqual(hub.by_key["one"], {s2})

        demo = KeyRecord("demo", max_connections=3, per_ip_connections=1)
        a1, a2, b1 = self.sub(demo, "198.51.100.1"), self.sub(demo, "198.51.100.1"), self.sub(demo, "198.51.100.2")
        self.assertIsNone(hub.admit(a1))
        self.assertEqual(hub.admit(a2), ERR_TOO_MANY_IP, "one connection per address")
        self.assertIsNone(hub.admit(b1), "another address has its own slot")
        hub.remove(a1)
        self.assertIsNone(hub.admit(a2))
        hub.remove(a2)
        hub.remove(b1)
        hub.remove(s2)
        self.assertFalse(hub.by_key or hub.by_key_ip or hub.subscribers, "nothing left behind")

    def test_no_client_address_in_the_logs(self):
        """The privacy page: a connection's address is held in memory only, never written to the logs."""
        import inspect, re
        src = inspect.getsource(srv)
        calls = re.findall(r"\blog\((?:[^()]|\([^()]*\))*\)", src)
        self.assertTrue(any('"connected"' in c for c in calls), "the scan sees the stream's log lines")
        clients = [c for c in calls if not c.startswith('log("listening"')]   # that one is the server's own address
        self.assertEqual([c for c in clients if re.search(r"\b(peer|ip|addr|remote)\w*=", c)], [])

    async def test_slow_subscriber(self):
        hub = srv.Hub()
        key = KeyRecord("k", 5)
        fast, slow = self.sub(key, "a", FakeWS()), self.sub(key, "b", FakeWS(stall=True))
        hub.admit(fast)
        hub.admit(slow)
        tasks = [asyncio.create_task(fast.pump()), asyncio.create_task(slow.pump())]
        total = srv.SEND_QUEUE * 2
        t0 = 100.0
        for i in range(total):
            hub.publish(position(366000000 + i), 32.78, -79.92, t0)
            if i % 100 == 99:
                await asyncio.sleep(0)
        await asyncio.sleep(0.05)
        self.assertEqual(len(fast.ws.got), total, "the fast subscriber got every message")
        self.assertEqual(slow.dropped, total - srv.SEND_QUEUE - 1)
        self.assertFalse(hub.slow, "not closed yet: behind for less than SLOW_CLOSE_S")
        hub.publish(position(366999999), 32.78, -79.92, t0 + srv.SLOW_CLOSE_S + 1)
        self.assertEqual(hub.slow, [slow], "persistently behind: marked to close")
        self.assertIsNone(fast.behind_since)
        self.assertEqual(fast.dropped, 0)
        for t in tasks:
            t.cancel()


class ServerTests(unittest.TestCase):
    def test_decoders_per_station_and_status(self):
        t = [1_800_000_000.0]
        s = srv.StreamServer(MemoryDatabase(), clock=lambda: t[0])
        mmsi = 367001234
        parts = sentences(static_5(mmsi, 9876543, "WDF1234", "HARBOR STAR", 70, 150, 50, 16, 16, "US CHS"))
        # Part 1 from station A and part 2 from station B never make a message: one decoder per station.
        s.take("A", parts[0], None, t[0])
        s.take("B", parts[1], None, t[0])
        self.assertEqual(s.cleaner.counts["in"], 0)
        s.take("A", parts[1], None, t[0])
        self.assertEqual(s.cleaner.counts["out"], 1)
        # time_utc is the sentence's own receive time when plausible, the server's clock otherwise.
        [line] = sentences(class_a(mmsi, 32.75, -79.86, 54, 1720, 170, 0))
        got = []
        s.hub.publish = lambda envelope, lat, lon, now: got.append(envelope)
        s.take("A", line, t[0] - 10, t[0])
        self.assertEqual(got[-1]["MetaData"]["time_utc"], "2027-01-15 07:59:50.000000000 +0000 UTC")
        [line] = sentences(class_a(mmsi, 32.751, -79.86, 54, 1720, 170, 0))   # 110 m on: no jump (rules.py)
        s.take("A", line, t[0] - 99_999, t[0])
        self.assertEqual(got[-1]["MetaData"]["time_utc"], "2027-01-15 08:00:00.000000000 +0000 UTC")
        st = s.status()
        self.assertEqual((st["stations_connected"], st["messages_per_hour"], st["subscribers_connected"]), (2, 3, 0))
        self.assertGreaterEqual(st["messages_heard_per_hour"], st["messages_per_hour"],
                                "every sentence heard is counted, the ones the stream never sends too")
        self.assertIsNotNone(st["counting_since"], "the server started under an hour ago: /status says since when")
        self.assertIsNotNone(s.ships_counted_since(t[0]), "ship counts too say since when, in the first hour")
        t[0] += srv.STATION_LIVE_S + 1
        self.assertEqual(s.status()["stations_connected"], 0, "silent five minutes: not connected")
        self.assertEqual(s.status()["messages_per_hour"], 3)
        t[0] += 3600
        self.assertEqual(s.status()["messages_per_hour"], 0, "an hour on")
        self.assertIsNone(s.status()["counting_since"], "a full hour counted: no note")
        self.assertIsNone(s.ships_counted_since(t[0]))

    def test_public_stations(self):
        t = [1_800_000_000.0]
        db = MemoryDatabase()
        s = srv.StreamServer(db, clock=lambda: t[0])
        from datetime import datetime, timedelta, timezone
        from aiswire.keys import key_hash

        async def setup():
            a = await db.station_add("Harbor One", "Charleston Harbor", key_hash("st_a"))
            b = await db.station_add("Harbor Two", "Savannah", key_hash("st_b"))
            await db.station_add("Quiet", "", key_hash("st_c"))   # stream off: never listed
            await db.station_set(a, stream_on=True)
            await db.station_set(b, stream_on=True)
            await accept(db, a)
            await accept(db, b)
            db.stations_[a].created_at = datetime.fromtimestamp(t[0], timezone.utc) - timedelta(days=30)
            db.stations_[a].last_post_at = datetime.fromtimestamp(t[0] - 60, timezone.utc)
            await db.waitlist_insert("host@example.org", "Savannah", "personal", True)
            await db.waitlist_insert("user@example.org", "Savannah", "personal", False)
        asyncio.run(setup())
        for mmsi in (367000001, 367000002):
            [line] = sentences(class_a(mmsi, 32.75, -79.86, 54, 1720, 170, 0))
            s.take("Harbor One", line, None, t[0])
        [line] = sentences(class_a(367000002, 32.75, -79.86, 54, 1720, 170, 0))
        s.take("Harbor Two", line, None, t[0])
        [line] = sentences(class_a(366900001, 32.75, -79.86, 54, 1720, 170, 0))   # US federal block: left out
        s.take("Harbor One", line, None, t[0])
        got = asyncio.run(s.public_stations())
        self.assertEqual(got["hosts_offered"], 1)
        one, two = got["stations"]
        self.assertEqual((one["name"], one["state"], one["ships_last_hour"], one["only_here_last_hour"]),
                         ("Harbor One", "online", 2, 1), "a government vessel is never counted")
        self.assertEqual(one["uptime_7d"], 0.0, "no minutes recorded yet")
        # Uptime counts from the first good minute, as the station page's does: a station whose row is 30 days old
        # but that has sent every minute of its first hour is at 100%, not at 0.2%.
        aid = next(k for k, st in db.stations_.items() if st.name == "Harbor One")
        for k in range(60):
            m = datetime.fromtimestamp(t[0] - 3600 + 60 * k, timezone.utc)
            db.minutes[(aid, m)] = 5
        s._public = None
        self.assertEqual(asyncio.run(s.public_stations())["stations"][0]["uptime_7d"], 100.0)
        self.assertEqual((two["state"], two["uptime_7d"], two["last_heard"]), ("not_connected", None, None))
        self.assertEqual(len(got["stations"]), 2, "a station with its stream off is not listed")
        t[0] += srv.SHIPS_WINDOW_S + 1
        self.assertEqual(s.ships(t[0]), {"Harbor One": (0, 0), "Harbor Two": (0, 0)}, "an hour on, forgotten")
        t[0] += srv.DEAD_S
        self.assertEqual(asyncio.run(s.public_stations())["stations"][0]["state"], "dead")

    def test_connects_per_address_per_hour(self):
        c = srv.ConnectLimiter()
        t = 1_000.0
        for _ in range(3):
            self.assertTrue(c.allow("k", "198.51.100.1", 3, t))
        self.assertFalse(c.allow("k", "198.51.100.1", 3, t + 10), "the fourth in the hour is refused")
        self.assertTrue(c.allow("k", "198.51.100.2", 3, t + 10), "another address has its own count")
        self.assertTrue(c.allow("other", "198.51.100.1", 3, t + 10), "and another key")
        self.assertTrue(c.allow("k", "198.51.100.1", None, t + 10), "no limit, never refused")
        self.assertTrue(c.allow("k", "198.51.100.1", 3, t + srv.CONNECTS_WINDOW_S + 1), "an hour on")

    def test_usage(self):
        u = srv.Usage()
        h = 1_800_000_000 - 1_800_000_000 % 3600
        u.add("k", h + 5, connections=1)
        u.add("k", h + 50, messages=3)
        u.add("k", h + 3600, messages=1)
        rows = u.take()
        self.assertEqual(sorted((k, d.timestamp(), c, m) for k, d, c, m in rows),
                         [("k", h, 1, 3), ("k", h + 3600, 0, 1)])
        self.assertEqual(u.take(), [])
        u.put_back(rows)
        self.assertEqual(len(u.take()), 2, "a failed write comes back whole")

    def test_rate_meter(self):
        m = srv.RateMeter()
        for i in range(120):
            m.add(i * 60.0)
        self.assertEqual(m.total(119 * 60.0), 60)


if __name__ == "__main__":
    unittest.main()
