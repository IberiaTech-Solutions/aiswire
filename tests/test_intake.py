# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stations' intake (aiswire/intake.py) on a local port, posted to the way AIS-catcher's HTTP output does (Bearer
from a token before the @, Basic from userpwd, gzip on with and without Content-Encoding, JSON with msgs[].nmea, plain
NMEA), the refusals, a station turned off, the stream switch, the minutes, and the station list re-read."""
from __future__ import annotations

import asyncio
import base64
import gzip
import io
import json
import secrets
import time
import unittest
from unittest import mock

import aiohttp
from aiohttp import web

from aiswire import intake as si
from aiswire.db import StationRow
from tests.fake_db import MemoryDatabase
from tests.util import free_port

GOOD_A = "!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"
GOOD_B = "!AIVDM,1,1,,B,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C"
BAD_SUM = "!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*00"


def post_body(lines, rxtime=None) -> bytes:
    msgs = [{"class": "AIS", "nmea": [ln], **({"rxtime": rxtime} if rxtime else {})} for ln in lines]
    return json.dumps({"protocol": "jsonaiscatcher", "stationid": "x", "msgs": msgs}).encode()


class Rows:
    """The station list the intake reads, changeable between reads."""

    def __init__(self, rows):
        self.rows = list(rows)
        self.reads = 0
        self.fail = False

    async def __call__(self):
        self.reads += 1
        if self.fail:
            raise ConnectionError("down")
        return list(self.rows)


class Parsing(unittest.TestCase):
    def test_token_of(self):
        self.assertEqual(si.token_of("Bearer abc"), "abc")
        self.assertEqual(si.token_of("Basic " + base64.b64encode(b"Station:pw").decode()), "pw")
        self.assertEqual(si.token_of("Basic " + base64.b64encode(b"onlyuser:").decode()), "onlyuser")
        for bad in ("Basic !!!", None, "Digest x", "Bearer ", ""):
            self.assertIsNone(si.token_of(bad), bad)

    def test_minutes_and_rxtime(self):
        now = 1_765_465_000.0
        self.assertEqual(si.minute_of(None, now), now - now % 60)
        ts = time.strftime("%Y%m%d%H%M%S", time.gmtime(now - 125))
        self.assertEqual(si.minute_of(ts, now), (now - 125) - (now - 125) % 60, "a believable rxtime: its minute")
        self.assertEqual(si.minute_of("19990101000000", now), now - now % 60, "unbelievable: the arrival")
        self.assertEqual(si.rx_epoch(ts, now), float(int(now - 125)))
        self.assertIsNone(si.rx_epoch("19990101000000", now))
        self.assertIsNone(si.rx_epoch("garbage", now))

    def test_sentences(self):
        self.assertEqual(si.sentences(post_body([GOOD_A], "20261220150000")), [(GOOD_A, "20261220150000")])
        self.assertEqual(si.sentences((GOOD_A + "\r\n" + GOOD_B + "\r\n").encode()), [(GOOD_A, None), (GOOD_B, None)])
        self.assertEqual(si.sentences(gzip.compress(post_body([GOOD_B]))), [(GOOD_B, None)])
        self.assertEqual(si.sentences(b""), [])
        for bad in (b"hello", b'{"nope": 1}', b"[1]"):
            with self.assertRaises(ValueError):
                si.sentences(bad)
        with self.assertRaises(ValueError):
            si.sentences(("\n".join([GOOD_A] * (si.MAX_LINES + 1))).encode())


class Serving(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.token = "st_test_" + secrets.token_urlsafe(12)
        self.row = StationRow(id="11111111-1111-4111-8111-111111111111", name="West Ashley", area="Charleston Harbor",
                              token_hash=si.token_hash(self.token), active=True, stream_on=False)
        self.rows = Rows([self.row])
        self.streamed: list[tuple] = []
        self.intake = si.Intake(self.rows, lambda *a: self.streamed.append(a))
        await self.intake.reload()
        app = web.Application(client_max_size=si.MAX_BODY)
        app.router.add_post(si.PATH, self.intake.handle)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        port = free_port()
        await web.TCPSite(self.runner, "127.0.0.1", port).start()
        self.url = f"http://127.0.0.1:{port}{si.PATH}"
        self.http = aiohttp.ClientSession()

    async def asyncTearDown(self):
        await self.http.close()
        await self.runner.cleanup()

    async def post(self, body: bytes, headers=None, gap: bool = True):
        if gap:
            await asyncio.sleep(si.MIN_GAP_S + 0.05)
        data = io.BytesIO(body) if len(body) > 1_000_000 else body   # aiohttp warns on large raw bytes
        async with self.http.post(self.url, data=data, headers=headers or {}) as r:
            return r.status, await r.json()

    def bearer(self, **extra):
        return {"Authorization": f"Bearer {self.token}", **extra}

    async def test_posts_and_refusals(self):
        self.assertEqual((await self.post(post_body([GOOD_A]), {"Authorization": "Bearer nope"}, gap=False))[0], 401)
        self.assertEqual((await self.post(post_body([GOOD_A]), gap=False))[0], 401, "no credentials, no entry")

        # AIS-catcher's way: gzip on, JSON, a token before the @ (Bearer). A bad checksum is not counted.
        body = gzip.compress(post_body([GOOD_A, GOOD_B, BAD_SUM]))
        status, doc = await self.post(body, self.bearer(**{"Content-Encoding": "gzip"}), gap=False)
        self.assertEqual((status, doc), (200, {"ok": True, "messages": 2}))
        # Too soon after the last post: wait.
        self.assertEqual((await self.post(post_body([GOOD_A]), self.bearer(), gap=False))[0], 429)
        # userpwd (Basic), plain NMEA lines (its NMEA protocol).
        basic = "Basic " + base64.b64encode(f"Station:{self.token}".encode()).decode()
        status, doc = await self.post((GOOD_A + "\r\n" + GOOD_B + "\r\n").encode(), {"Authorization": basic})
        self.assertEqual((status, doc["messages"]), (200, 2))
        # gzip without the header: unzipped here.
        status, doc = await self.post(gzip.compress(post_body([GOOD_B])), self.bearer())
        self.assertEqual((status, doc["messages"]), (200, 1))
        # Not AIS at all; a broken gzip.
        self.assertEqual((await self.post(b"hello", self.bearer()))[0], 400)
        self.assertEqual((await self.post(b"\x1f\x8bnot gzip", self.bearer()))[0], 400)
        # A zip bomb stops at the unzipped limit, with or without the header.
        bomb = gzip.compress(b"!" + b"A" * (si.MAX_UNZIPPED + 10))
        self.assertEqual((await self.post(bomb, self.bearer()))[0], 400)
        self.assertIn((await self.post(bomb, self.bearer(**{"Content-Encoding": "gzip"})))[0], (400, 413))
        # Too large on the wire.
        self.assertEqual((await self.post(b"x" * (si.MAX_BODY + 1), self.bearer()))[0], 413)

        self.assertEqual(self.streamed, [], "stream off: nothing handed to the stream")
        rows, last = self.intake.take_pending()
        self.assertEqual(sum(n for _, _, n in rows), 5, "every good sentence counted, stream on or off")
        self.assertEqual({sid for sid, _, _ in rows}, {self.row.id})
        self.assertEqual(set(last), {self.row.id})
        self.assertEqual(self.intake.take_pending(), ([], {}))
        self.intake.put_back(rows, last)
        again, _ = self.intake.take_pending()
        self.assertEqual(sum(n for _, _, n in again), 5, "a failed write's minutes come back whole")
        self.assertEqual(self.intake.refused["401"], 2)
        self.assertEqual(self.intake.refused["429"], 1)
        self.assertGreaterEqual(self.intake.refused["413"], 1)

    async def test_stream_switch_and_station_off(self):
        self.rows.rows = [StationRow(**{**self.row.__dict__, "stream_on": True})]
        await self.intake.reload()
        rx = time.strftime("%Y%m%d%H%M%S", time.gmtime(time.time() - 3))
        status, _ = await self.post(gzip.compress(post_body([GOOD_A, BAD_SUM, GOOD_B], rx)),
                                    self.bearer(**{"Content-Encoding": "gzip"}), gap=False)
        self.assertEqual(status, 200)
        self.assertEqual([(n, s) for n, s, _ in self.streamed], [("West Ashley", GOOD_A), ("West Ashley", GOOD_B)],
                         "stream on: each good sentence, under the station's public name")
        self.assertTrue(all(isinstance(t, float) for _, _, t in self.streamed), "its own receive time")

        # Turned off on /admin: 403, nothing counted, nothing streamed.
        self.rows.rows = [StationRow(**{**self.row.__dict__, "active": False, "stream_on": True})]
        await self.intake.reload()
        self.intake.take_pending()
        self.streamed.clear()
        status, doc = await self.post(post_body([GOOD_A]), self.bearer())
        self.assertEqual((status, doc["error"]), (403, "station turned off"))
        self.assertEqual((self.streamed, self.intake.take_pending()), ([], ([], {})))

        # A failing hand-off never refuses the post.
        self.intake.to_stream = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
        self.rows.rows = [StationRow(**{**self.row.__dict__, "stream_on": True})]
        await self.intake.reload()
        self.assertEqual((await self.post(post_body([GOOD_B]), self.bearer()))[0], 200)

    async def test_unknown_token_rereads_the_list_once_a_minute(self):
        later = "st_test_" + secrets.token_urlsafe(12)
        new_row = StationRow(id="22222222-2222-4222-8222-222222222222", name="Mount Pleasant", area="",
                             token_hash=si.token_hash(later), active=True, stream_on=False)
        t = [1_000_000.0]
        self.intake.clock = lambda: t[0]
        reads = self.rows.reads
        self.rows.rows.append(new_row)          # added on /admin after the last read
        status, _ = await self.post(post_body([GOOD_A]), {"Authorization": f"Bearer {later}"}, gap=False)
        self.assertEqual(status, 200, "an unknown token re-reads the list, and is found")
        self.assertEqual(self.rows.reads, reads + 1)
        for _ in range(3):
            status, _ = await self.post(post_body([GOOD_A]), {"Authorization": "Bearer still-unknown"}, gap=False)
            self.assertEqual(status, 401)
        self.assertEqual(self.rows.reads, reads + 1, "at most once a minute")
        t[0] += si.UNKNOWN_RELOAD_S
        await self.post(post_body([GOOD_A]), {"Authorization": "Bearer still-unknown"}, gap=False)
        self.assertEqual(self.rows.reads, reads + 2)
        self.rows.fail = True
        t[0] += si.UNKNOWN_RELOAD_S
        status, _ = await self.post(post_body([GOOD_A]), {"Authorization": "Bearer still-unknown"}, gap=False)
        self.assertEqual(status, 401, "the database away: still a clean 401")
        self.assertIn(si.token_hash(later), self.intake.by_hash, "a failed read keeps the list it had")

    async def test_flush_keeps_minutes_on_failure(self):
        db = MemoryDatabase()
        sid = await db.station_add("West Ashley", "", self.row.token_hash)
        self.rows.rows = [StationRow(**{**self.row.__dict__, "id": sid})]
        await self.intake.reload()
        self.intake.take(self.intake.by_hash[self.row.token_hash], post_body([GOOD_A, GOOD_B]))
        with mock.patch.object(db, "station_minutes_add", side_effect=ConnectionError("down")):
            with self.assertRaises(ConnectionError):
                await self.intake.flush(db)
        self.assertTrue(self.intake.pending, "kept for the next try")
        await self.intake.flush(db)
        self.assertEqual(sum(db.minutes.values()), 2)
        self.assertIsNotNone(db.stations_[sid].last_post_at)
        self.assertEqual(self.intake.pending, {})


if __name__ == "__main__":
    unittest.main()
