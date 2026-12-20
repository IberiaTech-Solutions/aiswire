# SPDX-License-Identifier: AGPL-3.0-or-later
"""The whole path on localhost: the real server, a fake PostgREST answering the two key functions, raw NMEA posted to
the feed, and AISStream's own documented Python client, unmodified but for the URL and the key, receiving the
PositionReport. Also every refusal, the limits (per key, per address, per session), revocation, an outage, updates,
the rules on the wire, /status, and a 1001 stop. No network beyond 127.0.0.1; keys are generated at runtime."""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import time
import unittest

import aiohttp
import websockets
from websockets.exceptions import ConnectionClosed

from aiswire import protocol as p
from aiswire import server as srv
from aiswire.decoder import POSITION_REPORT_FIELDS
from aiswire.keys import PostgrestKeys, key_hash
from tests.encoder import class_a, sentences
from tests.fake_postgrest import DB_KEY, FakePostgrest, free_port, new_key

FEED_SECRET = "test-feed-secret"
SF_SENTENCE = "!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"          # 366053209, San Francisco Bay
SEATTLE_SENTENCE = "!AIVDM,1,1,,B,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C"     # 477553000, Seattle
SF_BOX = [[37.5, -122.6], [38.0, -122.1]]
CHS_BOX = [[32.5, -80.2], [33.0, -79.5]]
# 368207620: a ship placed in Charleston harbor for the test.
[CHS_SENTENCE] = sentences(class_a(368207620, 32.7800, -79.9200, 54, 1720, 170, 0))
[FEDERAL_SENTENCE] = sentences(class_a(366912345, 32.7900, -79.9300, 80, 900, 90, 0))

STREAM_URL = ""     # set per run
TEST_API_KEY = ""   # set per run


# A client that connects the way AISStream clients do, written for this project (not a copy of anyone's example):
# a websocket with permessage-deflate compression, which AISStream's own documentation asks clients to enable, the
# subscription as the first message (APIKey, BoundingBoxes, optional FiltersShipMMSI and FilterMessageTypes), then a
# loop that reads each JSON message and takes Message[MessageType]. Only the address and the key differ from what it
# would send to AISStream.
async def connect_ais_stream():
    async with websockets.connect(STREAM_URL, compression="deflate") as ws:
        await ws.send(json.dumps({
            "APIKey": TEST_API_KEY,
            "BoundingBoxes": [[[-90, -180], [90, 180]]],
            "FiltersShipMMSI": ["368207620"],
            "FilterMessageTypes": ["PositionReport"],
        }))
        async for raw in ws:
            msg = json.loads(raw)
            if msg["MessageType"] == "PositionReport":
                report = msg["Message"]["PositionReport"]
                print(f"ShipId: {report['UserID']} Latitude: {report['Latitude']} Longitude: {report['Longitude']}")


async def wait_for(cond, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting")
        await asyncio.sleep(0.02)


async def recv_json(ws, timeout: float = 3.0) -> dict:
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def nothing_more(ws, timeout: float = 0.4) -> None:
    try:
        extra = await recv_json(ws, timeout)
    except asyncio.TimeoutError:
        return
    raise AssertionError(f"unexpected {extra}")


async def closed_after_error(ws, timeout: float = 3.0) -> dict:
    """AISStream's way: one {"error": ...} message, then the socket closes."""
    doc = await recv_json(ws, timeout)
    try:
        await asyncio.wait_for(ws.recv(), 3.0)
        raise AssertionError("still open after the error")
    except ConnectionClosed:
        pass
    return doc


class EndToEnd(unittest.IsolatedAsyncioTestCase):
    async def test_full_run(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            await self.run_all(out)
        logs = out.getvalue()
        for k in self.keys_used:
            self.assertNotIn(k, logs, "a key is never logged")
        self.assertNotIn(FEED_SECRET, logs)
        self.assertNotIn(DB_KEY, logs)

    async def run_all(self, out: io.StringIO) -> None:
        global STREAM_URL, TEST_API_KEY
        fake = FakePostgrest()
        db_url = await fake.start()
        good, one, revoked, demo, short = new_key(), new_key(), new_key(), new_key(), new_key()
        self.keys_used = [good, one, revoked, demo, short]
        good_id = fake.add(good, max_connections=3)
        fake.add(one, max_connections=1)
        fake.add(revoked, revoked=True)
        fake.add(demo, max_connections=5, per_ip_connections=1)
        fake.add(short, max_connections=2, max_session_seconds=1)

        server = srv.StreamServer(PostgrestKeys(db_url, DB_KEY), FEED_SECRET, trust_client_ip_header=True)
        port, iport = free_port(), free_port()
        await server.start(port, iport, host="127.0.0.1", internal_host="127.0.0.1")
        url = f"ws://127.0.0.1:{port}{p.STREAM_PATH}"
        feed = f"http://127.0.0.1:{iport}{srv.FEED_PATH}"
        auth = {srv.FEED_HEADER: FEED_SECRET}

        def batch(*lines, station="Station One"):
            return {"messages": [{"station": station, "nmea": s, "rx": time.time()} for s in lines]}

        try:
            async with aiohttp.ClientSession() as http:
                async def post(body, headers=auth):
                    async with http.post(feed, json=body, headers=headers) as r:
                        return r.status, await r.json()

                async def get(path):
                    async with http.get(f"http://127.0.0.1:{port}{path}") as r:
                        return r.status, await r.text()

                # The feed: only with the secret; the public port has no feed at all.
                self.assertEqual((await post(batch(SF_SENTENCE), headers={}))[0], 401)
                self.assertEqual((await post(batch(SF_SENTENCE), headers={srv.FEED_HEADER: "wrong"}))[0], 401)
                async with http.post(feed, data=b"nope", headers=auth) as r:
                    self.assertEqual(r.status, 400)
                async with http.post(f"http://127.0.0.1:{port}{srv.FEED_PATH}", json=batch(SF_SENTENCE),
                                     headers=auth) as r:
                    self.assertIn(r.status, (404, 405), "the feed is never on the public port")
                status, text = await get("/health")
                self.assertEqual(status, 200)
                self.assertTrue(text.startswith("ok\n") and "subscribers 0" in text, text)

                # Refusals, each AISStream's {"error": ...} and a close.
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": new_key(), "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(ws), {"error": p.ERR_KEY})
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": revoked, "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(ws), {"error": p.ERR_KEY})
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": good, "BoundingBoxes": []}))
                    self.assertIn("BoundingBoxes", (await closed_after_error(ws))["error"])
                async with websockets.connect(url) as ws:
                    self.assertEqual(await closed_after_error(ws, 5.0), {"error": p.ERR_TIMEOUT})
                self.assertFalse(any(k in json.dumps(fake.calls) for k in self.keys_used),
                                 "only hashes reach the database")

                # AISStream's own client, unmodified but for URL and key, and beside it an observer reading the
                # whole envelope (Charleston's box, every type).
                STREAM_URL, TEST_API_KEY = url, good
                client = asyncio.create_task(connect_ais_stream())
                async with websockets.connect(url) as observer:
                    await observer.send(json.dumps({"APIKey": good, "BoundingBoxes": [CHS_BOX]}))
                    await wait_for(lambda: len(server.hub.subscribers) == 2)
                    self.assertEqual(fake.calls_to("stream_key_seen"), [{"p_key_hash": key_hash(good)}],
                                     "stream_key_seen once, on the first connection, with the hash")

                    status, ack = await post(batch(SF_SENTENCE, CHS_SENTENCE, FEDERAL_SENTENCE))
                    self.assertEqual((status, ack), (202, {"ok": True, "queued": 3, "dropped": 0, "bad": 0}))
                    await wait_for(lambda: "ShipId: 368207620" in out.getvalue())
                    printed = [ln for ln in out.getvalue().splitlines() if "ShipId:" in ln]
                    self.assertEqual(len(printed), 1, printed)
                    self.assertIn("Latitude: 32.78 Longitude: -79.92", printed[0])

                    got = await recv_json(observer)
                    self.assertEqual(got["MessageType"], "PositionReport")
                    self.assertEqual(got["MetaData"]["MMSI"], 368207620)
                    self.assertEqual(got["MetaData"]["MMSI_String"], 368207620)
                    self.assertEqual(got["MetaData"]["Station"], "Station One", "the station that heard it")
                    body = got["Message"]["PositionReport"]
                    self.assertEqual(tuple(body), POSITION_REPORT_FIELDS, "the full field set, in AISStream's order")
                    self.assertEqual((body["UserID"], body["Sog"], body["Cog"], body["TrueHeading"]),
                                     (368207620, 5.4, 172, 170))
                    self.assertAlmostEqual(got["MetaData"]["latitude"], 32.78, places=6)
                    # SF is outside the box; the federal vessel (3669xxxxx) is never sent.
                    await nothing_more(observer)
                    self.assertEqual(server.cleaner.counts["excluded"], 1)

                    # A second station's copy of the same sentence: nothing more (one transmission, sent once).
                    status, ack = await post(batch(CHS_SENTENCE, station="Station Two"))
                    self.assertEqual(ack["queued"], 1)
                    await nothing_more(observer)
                    self.assertEqual(server.cleaner.counts["duplicate"], 1)

                    # A new subscription message replaces the filters: Seattle now, by MMSI.
                    await observer.send(json.dumps({"APIKey": good, "BoundingBoxes": [[[47, -123], [48, -122]]],
                                                    "FiltersShipMMSI": ["477553000"]}))
                    await asyncio.sleep(0.1)
                    await post(batch(SF_SENTENCE, SEATTLE_SENTENCE, station="Station Two"))
                    got = await recv_json(observer)
                    self.assertEqual((got["MetaData"]["MMSI"], got["MetaData"]["Station"]), (477553000, "Station Two"))

                    # A bad batch item is counted, never fatal; an undecodable sentence is counted after.
                    status, ack = await post({"messages": [{"station": "", "nmea": "x"}, 7,
                                                           {"station": "A", "nmea": "!AIVDM,garbage*00"}]})
                    self.assertEqual((status, ack["queued"], ack["bad"]), (202, 1, 2))
                    _, text = await get("/health")
                    self.assertIn("subscribers 2", text)
                    self.assertIn("stations_last_hour A, Station One, Station Two", text)
                    _, text = await get("/status")
                    self.assertEqual(text, "stations connected 3, messages per hour 3, subscribers connected 2\n")
                client.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await client
                await wait_for(lambda: not server.hub.subscribers)

                # The connection limit: a key for one socket gets one.
                async with websockets.connect(url) as first:
                    await first.send(json.dumps({"APIKey": one, "BoundingBoxes": [SF_BOX]}))
                    await wait_for(lambda: len(server.hub.subscribers) == 1)
                    async with websockets.connect(url) as second:
                        await second.send(json.dumps({"APIKey": one, "BoundingBoxes": [SF_BOX]}))
                        self.assertEqual(await closed_after_error(second), {"error": p.ERR_TOO_MANY})

                    # Revoked while connected: the next re-check closes its socket with the key's error.
                    fake.revoke(one)
                    await server.revalidate()
                    self.assertEqual(await closed_after_error(first), {"error": p.ERR_KEY})
                    self.assertEqual(server.counts["revoked_closed"], 1)
                await wait_for(lambda: not server.hub.subscribers)

                # Per address: one socket per client address (Fly-Client-IP, else the peer).
                async with websockets.connect(url) as a1:
                    await a1.send(json.dumps({"APIKey": demo, "BoundingBoxes": [SF_BOX]}))
                    await wait_for(lambda: len(server.hub.subscribers) == 1)
                    async with websockets.connect(url) as a2:
                        await a2.send(json.dumps({"APIKey": demo, "BoundingBoxes": [SF_BOX]}))
                        self.assertEqual(await closed_after_error(a2), {"error": p.ERR_TOO_MANY_IP})
                    async with websockets.connect(url, additional_headers={"Fly-Client-IP": "203.0.113.9"}) as b1:
                        await b1.send(json.dumps({"APIKey": demo, "BoundingBoxes": [SF_BOX]}))
                        await wait_for(lambda: len(server.hub.subscribers) == 2)
                        self.assertEqual({s.peer for s in server.hub.subscribers}, {"127.0.0.1", "203.0.113.9"})
                await wait_for(lambda: not server.hub.subscribers)

                # The session limit: the socket is closed with a clear error when it is reached.
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": short, "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(ws, 4.0), {"error": p.err_session(1)})
                self.assertEqual(server.counts["session_closed"], 1)

                # The database down: a key already known keeps its answer, an unknown key is asked to retry.
                fake.down = True
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": new_key(), "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(ws), {"error": p.ERR_KEY_UNVERIFIED})
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": good, "BoundingBoxes": [SF_BOX]}))
                    await wait_for(lambda: len(server.hub.subscribers) == 1)
                    await server.revalidate()   # a failed re-check keeps the socket
                    self.assertEqual(len(server.hub.subscribers), 1)
                    # An update changing the key is refused.
                    await ws.send(json.dumps({"APIKey": one, "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(ws), {"error": p.ERR_KEY_CHANGED})
                fake.down = False

                # Graceful stop: a connected client sees a 1001 close.
                ws = await websockets.connect(url)
                await ws.send(json.dumps({"APIKey": good, "BoundingBoxes": [SF_BOX]}))
                await wait_for(lambda: len(server.hub.subscribers) == 1)
                self.assertEqual(good_id, next(iter(server.hub.subscribers)).key.id)
        finally:
            await server.stop()
            await server.keys.store.close()
            await fake.stop()
        try:
            await asyncio.wait_for(ws.recv(), 3.0)
            raise AssertionError("open after stop")
        except ConnectionClosed as exc:
            self.assertIsNotNone(exc.rcvd)
            self.assertEqual(exc.rcvd.code, 1001)


if __name__ == "__main__":
    unittest.main()
