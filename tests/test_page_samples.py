# SPDX-License-Identifier: AGPL-3.0-or-later
"""The code samples on aiswire.com work as printed. Each sample is read out of site/index.html, only the address and
the key swapped (the address for the local server's, YOUR_KEY for a key made at runtime), run as its own process
(Python with this interpreter, JavaScript with Node's built-in WebSocket), and has to print "PositionReport" and the
station's name after a station posts a Charleston position. The Go sample needs Go and a module download, so it is
checked only for the same address and subscription. No network beyond 127.0.0.1."""
from __future__ import annotations

import asyncio
import gzip
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import aiohttp

from aiswire import intake as intake_mod
from aiswire import protocol as p
from aiswire import server as srv
from aiswire.db import NewKey
from aiswire.keys import key_hash, new_key
from tests.encoder import class_a, sentences
from tests.fake_db import MemoryDatabase, accept
from tests.util import free_port

PAGE = Path(__file__).resolve().parent.parent / "site" / "index.html"
LIVE_URL = "wss://stream.aiswire.com/v0/stream"
STATION = "Harbor Sample"
# 368207621: a ship placed in Charleston harbor for the test, inside the samples' box.
[CHS_SENTENCE] = sentences(class_a(368207621, 32.7800, -79.9200, 54, 1720, 170, 0))


def sample(panel: str) -> str:
    m = re.search(rf'<pre[^>]*id="{panel}"[^>]*><code>(.*?)</code></pre>', PAGE.read_text("utf-8"), re.S)
    if not m:
        raise AssertionError(f"no {panel} sample on the page")
    return html.unescape(re.sub(r"<[^>]+>", "", m.group(1)))


def localized(code: str, url: str, key: str) -> str:
    assert code.count(LIVE_URL) == 1, "the sample names the live address once"
    assert code.count("YOUR_KEY") == 1, "the sample has one key placeholder"
    return code.replace(LIVE_URL, url).replace("YOUR_KEY", key)


class PageSamples(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = MemoryDatabase()
        self.key = new_key()
        await self.db.key_issue(NewKey(key_hash=key_hash(self.key), label="Samples", email=None, max_connections=2,
                                       per_ip_connections=None, max_session_seconds=None,
                                       connects_per_ip_per_hour=None, demo=False))
        self.token = "st_test_" + new_key()[3:]
        sid = await self.db.station_add(STATION, "Charleston Harbor", intake_mod.token_hash(self.token))
        await self.db.station_set(sid, stream_on=True)
        await accept(self.db, sid)
        self.server = srv.StreamServer(self.db)
        port = free_port()
        await self.server.start(port, host="127.0.0.1")
        self.base = f"http://127.0.0.1:{port}"
        self.url = f"ws://127.0.0.1:{port}{p.STREAM_PATH}"

    async def asyncTearDown(self):
        await self.server.stop()

    async def run_sample(self, argv: list[str], cwd: str) -> str:
        proc = await asyncio.create_subprocess_exec(*argv, cwd=cwd, stdout=subprocess.PIPE,
                                                    stderr=subprocess.STDOUT)
        out = b""
        try:
            deadline = time.monotonic() + 10
            while not self.server.hub.subscribers:
                if time.monotonic() > deadline or proc.returncode is not None:
                    raise AssertionError("the sample never subscribed")
                await asyncio.sleep(0.05)
            body = gzip.compress((CHS_SENTENCE + "\r\n").encode())
            async with aiohttp.ClientSession() as http:
                async with http.post(f"{self.base}{intake_mod.PATH}", data=body,
                                     headers={"Authorization": f"Bearer {self.token}"}) as r:
                    self.assertEqual(r.status, 200)
            while b"\n" not in out:
                line = await asyncio.wait_for(proc.stdout.readline(), 10)
                if not line:
                    break
                out += line
        finally:
            if proc.returncode is None:
                proc.kill()
            rest, _ = await proc.communicate()
            out += rest or b""
        return out.decode("utf-8", "replace")

    async def test_python(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "sample.py").write_text(localized(sample("p-py"), self.url, self.key), "utf-8")
            out = await self.run_sample([sys.executable, "-u", "sample.py"], d)
        self.assertIn(f"PositionReport {STATION}", out)
        self.assertNotIn(self.key, out)

    async def test_javascript(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is not installed")
        version = subprocess.run([node, "-e", "process.stdout.write(String(typeof WebSocket))"],
                                 capture_output=True, text=True).stdout
        if version != "function":
            self.skipTest("this Node has no built-in WebSocket (Node 22 and later do)")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "sample.mjs").write_text(localized(sample("p-js"), self.url, self.key), "utf-8")
            out = await self.run_sample([node, "sample.mjs"], d)
        self.assertIn(f"PositionReport {STATION}", out)
        self.assertNotIn(self.key, out)

    def test_go_says_the_same(self):
        code = sample("p-go")
        self.assertEqual(code.count(LIVE_URL), 1)
        self.assertIn('"APIKey":        "YOUR_KEY"', code)
        self.assertIn("{{{32.5, -80.2}, {33.0, -79.5}}}", code, "the same box as the other samples")
        py = sample("p-py")
        self.assertIn("[[[32.5, -80.2], [33.0, -79.5]]]", py)


if __name__ == "__main__":
    unittest.main()
