# SPDX-License-Identifier: AGPL-3.0-or-later
"""The whole path on localhost: the real server against a real throwaway Postgres when one is reachable (as the role
aiswire_server, with only the migration's grants; tests/pg.py), else against the in-process stand-in; stations posting
raw NMEA to /v1/station exactly as AIS-catcher does (gzip, Bearer token); and an AISStream-style client receiving the
PositionReport with MetaData.Station. Also every refusal, the limits (per key, per address, per session, per address
per hour), the demo key issued on /admin with its limits, revocation, an outage, updates, the rules on the wire,
/status, the usage counts written, and a 1001 stop. No network beyond 127.0.0.1; every key, token and password is made
at runtime."""
from __future__ import annotations

import asyncio
import contextlib
import gzip
import io
import json
import re
import time
import unittest
from unittest import mock

import aiohttp
import websockets
from websockets.exceptions import ConnectionClosed

from aiswire import admin as adm
from aiswire import intake as intake_mod
from aiswire import protocol as p
from aiswire import server as srv
from aiswire.db import NewKey, PgDatabase
from aiswire.decoder import POSITION_REPORT_FIELDS
from aiswire.keys import key_hash, new_key
from tests import pg
from tests.encoder import class_a, sentences
from tests.fake_db import FlakyDatabase, MemoryDatabase, accept
from tests.util import Browser, free_port, test_password, test_secret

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


def ais_catcher_body(*lines: str) -> bytes:
    """What AIS-catcher's HTTP output posts with `gzip on`: its JSON, one message per sentence, gzipped."""
    rx = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    msgs = [{"class": "AIS", "device": "AIS-catcher", "rxtime": rx, "nmea": [ln]} for ln in lines]
    return gzip.compress(json.dumps({"protocol": "jsonaiscatcher", "encodetime": rx, "stationid": "x",
                                     "msgs": msgs}).encode())


def nk(key: str, label: str, **kw) -> NewKey:
    args = dict(key_hash=key_hash(key), label=label, email=None, max_connections=2, per_ip_connections=None,
                max_session_seconds=None, connects_per_ip_per_hour=None, demo=False)
    args.update(kw)
    return NewKey(**args)


class EndToEnd(unittest.IsolatedAsyncioTestCase):
    async def test_full_run(self):
        pg.say_which("end to end")
        out = io.StringIO()
        self.secrets_used: list[str] = []
        with contextlib.redirect_stdout(out), mock.patch.object(intake_mod, "MIN_GAP_S", 0.0):
            if pg.admin_url():
                async with pg.ScratchDatabase() as scratch:
                    self.secrets_used.append(scratch._server_password)
                    inner = await PgDatabase(scratch.server_url).connect()
                    try:
                        await self.run_all(FlakyDatabase(inner), out)
                    finally:
                        await inner.close()
            else:
                await self.run_all(FlakyDatabase(MemoryDatabase()), out)
        logs = out.getvalue()
        for s in self.secrets_used:
            self.assertNotIn(s, logs, "a key, a token, a password or a secret is never logged")

    async def run_all(self, db: FlakyDatabase, out: io.StringIO) -> None:
        global STREAM_URL, TEST_API_KEY
        good, one, revoked, short = new_key(), new_key(), new_key(), new_key()
        good_id = await db.key_issue(nk(good, "Good", max_connections=3))
        one_id = await db.key_issue(nk(one, "One socket", max_connections=1))
        await db.key_revoke(await db.key_issue(nk(revoked, "Revoked")))
        short_id = await db.key_issue(nk(short, "Short", max_session_seconds=60))
        db.session_override[short_id] = 1   # the schema allows 60 s at the least; the timer is what is tested here
        tokens = {name: "st_test_" + new_key()[3:] for name in ("Station One", "Station Two", "Quiet")}
        station_ids = {}
        for name, token in tokens.items():
            station_ids[name] = await db.station_add(name, "Charleston Harbor", intake_mod.token_hash(token))
        await db.station_set(station_ids["Station One"], stream_on=True)
        await db.station_set(station_ids["Station Two"], stream_on=True)   # Quiet stays off: counted, not streamed
        for name in ("Station One", "Station Two", "Quiet"):
            await accept(db, station_ids[name])   # Quiet: accepted, but its stream stays switched off
        password, session_secret = test_password(), test_secret()
        self.secrets_used += [good, one, revoked, short, password, session_secret, *tokens.values()]

        server = srv.StreamServer(db, admin=srv.AdminConfig(adm.hash_password(password, n=2 ** 14), session_secret),
                                  trust_client_ip_header=True)
        port = free_port()
        await server.start(port, host="127.0.0.1")
        self.assertEqual(len(server.intake.by_hash), 3, "the station list read at start")
        base = f"http://127.0.0.1:{port}"
        url = f"ws://127.0.0.1:{port}{p.STREAM_PATH}"
        station_url = f"{base}{intake_mod.PATH}"
        ws = None

        try:
            async with aiohttp.ClientSession() as http:
                async def post(name: str | None, body: bytes, gz_header: bool = True):
                    headers = {"Content-Type": "application/json"}
                    if name is not None:
                        headers["Authorization"] = f"Bearer {tokens.get(name, name)}"
                    if gz_header:
                        headers["Content-Encoding"] = "gzip"
                    async with http.post(station_url, data=body, headers=headers) as r:
                        return r.status, await r.json()

                async def get(path):
                    async with http.get(f"{base}{path}") as r:
                        return r.status, await r.text()

                # The intake: only with a station's token; the old private feed does not exist.
                self.assertEqual((await post(None, ais_catcher_body(SF_SENTENCE)))[0], 401)
                self.assertEqual((await post("not-a-token", ais_catcher_body(SF_SENTENCE)))[0], 401)
                async with http.post(f"{base}/internal/feed", json={"messages": []}) as r:
                    self.assertIn(r.status, (404, 405), "no private feed: stations post to /v1/station only")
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

                # The AISStream-style client, and beside it an observer reading the whole envelope (Charleston's box,
                # every type).
                STREAM_URL, TEST_API_KEY = url, good
                client = asyncio.create_task(connect_ais_stream())
                async with websockets.connect(url) as observer:
                    await observer.send(json.dumps({"APIKey": good, "BoundingBoxes": [CHS_BOX]}))
                    await wait_for(lambda: len(server.hub.subscribers) == 2)

                    # Station One posts as AIS-catcher does: gzip on, JSON, its token as a Bearer header.
                    status, ack = await post("Station One", ais_catcher_body(SF_SENTENCE, CHS_SENTENCE,
                                                                             FEDERAL_SENTENCE))
                    self.assertEqual((status, ack), (200, {"ok": True, "messages": 3}))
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

                    # Station Two's copy of the same sentence (plain NMEA, gzipped, no Content-Encoding): nothing
                    # more (one transmission, sent once).
                    status, ack = await post("Station Two", gzip.compress((CHS_SENTENCE + "\r\n").encode()),
                                             gz_header=False)
                    self.assertEqual((status, ack["messages"]), (200, 1))
                    await nothing_more(observer)
                    self.assertEqual(server.cleaner.counts["duplicate"], 1)

                    # A station with its stream off: counted, never streamed.
                    status, ack = await post("Quiet", ais_catcher_body(SEATTLE_SENTENCE))
                    self.assertEqual((status, ack["messages"]), (200, 1))

                    # A new subscription message replaces the filters: Seattle now, by MMSI.
                    await observer.send(json.dumps({"APIKey": good, "BoundingBoxes": [[[47, -123], [48, -122]]],
                                                    "FiltersShipMMSI": ["477553000"]}))
                    await asyncio.sleep(0.1)
                    await post("Station Two", ais_catcher_body(SF_SENTENCE, SEATTLE_SENTENCE))
                    got = await recv_json(observer)
                    self.assertEqual((got["MetaData"]["MMSI"], got["MetaData"]["Station"]),
                                     (477553000, "Station Two"))

                    _, text = await get("/health")
                    self.assertIn("subscribers 2", text)
                    self.assertIn("stations_last_hour Station One, Station Two", text)
                    _, text = await get("/status")
                    lines = text.splitlines()
                    self.assertEqual(lines[0], "stations connected 2")
                    self.assertRegex(lines[1], r"^sentences heard from stations, last hour \d+$")
                    self.assertEqual(lines[2:4], ["messages sent on the stream, last hour 3", "subscribers connected 2"])
                    self.assertRegex(lines[4], r"^counted since the server started at \d\d:\d\d UTC, under an hour ago$")
                    self.assertGreaterEqual(int(lines[1].rsplit(" ", 1)[1]), 3)
                client.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await client
                await wait_for(lambda: not server.hub.subscribers)

                # The counts written: the key's usage and every station's minutes, the quiet one's too.
                await server.flush()
                usage = {k.id: k for k in await db.keys_list()}[good_id]
                self.assertGreaterEqual(usage.connections_24h, 2)
                self.assertGreaterEqual(usage.messages_24h, 3, "the client's and the observer's messages")
                self.assertIsNotNone(usage.last_seen_at)
                heard = {s.name: s for s in await db.stations_list()}
                self.assertEqual({n: heard[n].messages_24h for n in tokens},
                                 {"Station One": 3, "Station Two": 3, "Quiet": 1})
                self.assertTrue(all(heard[n].last_post_at is not None for n in tokens))

                # The connection limit: a key for one socket gets one.
                async with websockets.connect(url) as first:
                    await first.send(json.dumps({"APIKey": one, "BoundingBoxes": [SF_BOX]}))
                    await wait_for(lambda: len(server.hub.subscribers) == 1)
                    async with websockets.connect(url) as second:
                        await second.send(json.dumps({"APIKey": one, "BoundingBoxes": [SF_BOX]}))
                        self.assertEqual(await closed_after_error(second), {"error": p.ERR_TOO_MANY})

                    # Revoked while connected (in the database, by anyone): the next re-check closes its socket.
                    await db.key_revoke(one_id)
                    await server.revalidate()
                    self.assertEqual(await closed_after_error(first), {"error": p.ERR_KEY})
                    self.assertEqual(server.counts["revoked_closed"], 1)
                await wait_for(lambda: not server.hub.subscribers)

                # The demo key, issued on /admin with its limits left blank: one socket per address, a few new
                # connections per address per hour, a bounded session.
                browser = Browser(base, {"Fly-Client-IP": "198.51.100.200"})
                try:
                    self.assertEqual(await browser.login(password), 303)
                    _, page, _ = await browser.get("/admin/keys")
                    _, page, _ = await browser.post("/admin/keys", {"csrf": browser.csrf(page),
                                                                    "label": "Public demo", "demo": "1"})
                    demo = re.search(r"aw_[A-Za-z0-9_-]{43}", page).group(0)
                    self.secrets_used += [demo, browser.cookies[adm.SESSION_COOKIE]]
                finally:
                    await browser.close()
                async with websockets.connect(url) as a1:
                    await a1.send(json.dumps({"APIKey": demo, "BoundingBoxes": [SF_BOX]}))
                    await wait_for(lambda: len(server.hub.subscribers) == 1)
                    rec = next(iter(server.hub.subscribers)).key
                    self.assertEqual((rec.demo, rec.max_connections, rec.per_ip_connections, rec.max_session_seconds,
                                      rec.connects_per_ip_per_hour),
                                     (True, *(adm.DEMO_LIMITS[k] for k in ("max_connections", "per_ip_connections",
                                                                           "max_session_seconds",
                                                                           "connects_per_ip_per_hour"))))
                    async with websockets.connect(url) as a2:
                        await a2.send(json.dumps({"APIKey": demo, "BoundingBoxes": [SF_BOX]}))
                        self.assertEqual(await closed_after_error(a2), {"error": p.ERR_TOO_MANY_IP})
                    async with websockets.connect(url, additional_headers={"Fly-Client-IP": "203.0.113.9"}) as b1:
                        await b1.send(json.dumps({"APIKey": demo, "BoundingBoxes": [SF_BOX]}))
                        await wait_for(lambda: len(server.hub.subscribers) == 2)
                        self.assertEqual({s.peer for s in server.hub.subscribers}, {"127.0.0.1", "203.0.113.9"})
                await wait_for(lambda: not server.hub.subscribers)
                hourly = adm.DEMO_LIMITS["connects_per_ip_per_hour"]
                elsewhere = {"Fly-Client-IP": "198.51.100.33"}
                for _ in range(hourly):
                    async with websockets.connect(url, additional_headers=elsewhere) as c:
                        await c.send(json.dumps({"APIKey": demo, "BoundingBoxes": [SF_BOX]}))
                        await wait_for(lambda: len(server.hub.subscribers) == 1)
                    await wait_for(lambda: not server.hub.subscribers)
                async with websockets.connect(url, additional_headers=elsewhere) as c:
                    await c.send(json.dumps({"APIKey": demo, "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(c), {"error": p.ERR_TOO_MANY_CONNECTS})

                # The session limit: the socket is closed with a clear error when it is reached.
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": short, "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(ws, 4.0), {"error": p.err_session(1)})
                self.assertEqual(server.counts["session_closed"], 1)

                # The database down: a key already known keeps its answer, an unknown key is asked to retry, and a
                # station's post is still taken (its minutes kept for later).
                db.down = True
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": new_key(), "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(ws), {"error": p.ERR_KEY_UNVERIFIED})
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({"APIKey": good, "BoundingBoxes": [SF_BOX]}))
                    await wait_for(lambda: len(server.hub.subscribers) == 1)
                    await server.revalidate()   # a failed re-check keeps the socket
                    self.assertEqual(len(server.hub.subscribers), 1)
                    self.assertEqual((await post("Station One", ais_catcher_body(SEATTLE_SENTENCE)))[0], 200)
                    await server.flush()
                    self.assertTrue(server.intake.pending, "minutes kept through the outage")
                    # An update changing the key is refused.
                    await ws.send(json.dumps({"APIKey": one, "BoundingBoxes": [SF_BOX]}))
                    self.assertEqual(await closed_after_error(ws), {"error": p.ERR_KEY_CHANGED})
                db.down = False
                await server.flush()
                self.assertFalse(server.intake.pending, "written once the database is back")

                # Graceful stop: a connected client sees a 1001 close.
                ws = await websockets.connect(url)
                await ws.send(json.dumps({"APIKey": good, "BoundingBoxes": [SF_BOX]}))
                await wait_for(lambda: len(server.hub.subscribers) == 1)
                self.assertEqual(good_id, next(iter(server.hub.subscribers)).key.id)
        finally:
            await server.stop()
        try:
            await asyncio.wait_for(ws.recv(), 3.0)
            raise AssertionError("open after stop")
        except ConnectionClosed as exc:
            self.assertIsNotNone(exc.rcvd)
            self.assertEqual(exc.rcvd.code, 1001)


if __name__ == "__main__":
    unittest.main()
