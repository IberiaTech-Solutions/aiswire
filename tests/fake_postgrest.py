# SPDX-License-Identifier: AGPL-3.0-or-later
"""A local stand-in for PostgREST answering the two key functions, on 127.0.0.1 only. Keys are generated at runtime;
nothing here is a real credential."""
from __future__ import annotations

import secrets
import socket

from aiohttp import web

from aiswire.keys import key_hash

DB_KEY = "test-db-key"          # what the fake accepts as its low-privilege key: obviously fake


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def new_key() -> str:
    return "test_" + secrets.token_urlsafe(24)


class FakePostgrest:
    def __init__(self):
        self.rows: dict[str, dict] = {}     # key hash -> stream_key_check's row
        self.calls: list[tuple[str, dict, dict]] = []   # (function, body, headers)
        self.down = False
        self._runner: web.AppRunner | None = None
        self.url = ""

    def add(self, key: str, *, max_connections: int = 2, per_ip_connections: int | None = None,
            max_session_seconds: int | None = None, revoked: bool = False) -> str:
        row_id = f"00000000-0000-4000-8000-{len(self.rows) + 1:012d}"
        self.rows[key_hash(key)] = {"id": row_id, "max_connections": max_connections,
                                    "per_ip_connections": per_ip_connections,
                                    "max_session_seconds": max_session_seconds, "revoked": revoked}
        return row_id

    def revoke(self, key: str) -> None:
        self.rows[key_hash(key)]["revoked"] = True

    def calls_to(self, fn: str) -> list[dict]:
        return [body for name, body, _ in self.calls if name == fn]

    async def _rpc(self, request: web.Request) -> web.Response:
        fn = request.match_info["fn"]
        body = await request.json()
        self.calls.append((fn, body, dict(request.headers)))
        if self.down:
            return web.json_response({"message": "unavailable"}, status=503)
        if request.headers.get("apikey") != DB_KEY or request.headers.get("Authorization") != f"Bearer {DB_KEY}":
            return web.json_response({"message": "Invalid API key"}, status=401)
        h = body.get("p_key_hash", "")
        if fn == "stream_key_check":
            row = self.rows.get(h)
            return web.json_response([row] if row else [])
        if fn == "stream_key_seen":
            return web.Response(status=204)
        return web.json_response({"message": "not found"}, status=404)

    async def start(self) -> str:
        app = web.Application()
        app.router.add_post("/rest/v1/rpc/{fn}", self._rpc)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        port = free_port()
        await web.TCPSite(self._runner, "127.0.0.1", port).start()
        self.url = f"http://127.0.0.1:{port}"
        return self.url

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
