# SPDX-License-Identifier: AGPL-3.0-or-later
"""Small helpers for the tests. Every key, token and password here is made at runtime; nothing is a real credential."""
from __future__ import annotations

import secrets
import socket


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_key() -> str:
    """A key in the server's own shape, never issued anywhere."""
    from aiswire.keys import new_key
    return new_key()


def test_password() -> str:
    return "test-" + secrets.token_urlsafe(18)


def test_secret() -> str:
    return secrets.token_urlsafe(48)


class Browser:
    """A minimal browser for /admin: keeps cookies itself (the session cookie is Secure, and the tests speak plain
    HTTP to 127.0.0.1, where a cookie jar would hold it back), follows nothing, and records every Set-Cookie."""

    def __init__(self, base: str, headers: dict | None = None):
        import aiohttp
        self.base = base
        self.headers = dict(headers or {})
        self.cookies: dict[str, str] = {}
        self.set_cookies: list[str] = []
        self.http = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())

    async def close(self) -> None:
        await self.http.close()

    def _headers(self, extra: dict | None) -> dict:
        h = {**self.headers, **(extra or {})}
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        return h

    def _keep(self, r) -> None:
        self.set_cookies += r.headers.getall("Set-Cookie", [])
        for name, morsel in r.cookies.items():
            if morsel.value == "" or morsel["max-age"] == "0":
                self.cookies.pop(name, None)
            else:
                self.cookies[name] = morsel.value

    async def get(self, path: str, headers: dict | None = None):
        async with self.http.get(self.base + path, headers=self._headers(headers), allow_redirects=False) as r:
            self._keep(r)
            return r.status, await r.text(), r.headers

    async def post(self, path: str, form: dict, headers: dict | None = None):
        async with self.http.post(self.base + path, data=form, headers=self._headers(headers),
                                  allow_redirects=False) as r:
            self._keep(r)
            return r.status, await r.text(), r.headers

    @staticmethod
    def csrf(page: str) -> str:
        import re
        m = re.search(r'name="csrf" value="([^"]+)"', page)
        if m is None:
            raise AssertionError("no csrf field on the page")
        return m.group(1)

    async def login(self, password: str) -> int:
        _, page, _ = await self.get("/admin/login")
        status, _, _ = await self.post("/admin/login", {"csrf": self.csrf(page), "password": password})
        return status
