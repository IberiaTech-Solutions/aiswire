# SPDX-License-Identifier: AGPL-3.0-or-later
"""The admin page, on the stream server itself, at /admin (docs/KEYS.md, docs/STATIONS.md).

Keys are issued and revoked here, stations added and switched, the waitlist read. Plain server-rendered HTML, no
JavaScript.

- Off unless ADMIN_PASSWORD_HASH is set: with it unset, /admin is a 404. Its format is
  `scrypt:<N>:<r>:<p>:<salt>:<hash>` (salt and hash base64url), made by `python -m aiswire hash-password`, which
  reads the password without echoing it. The password itself is never in a file or an environment variable.
- A session is a signed cookie (HMAC-SHA256 with ADMIN_SESSION_SECRET, at least 32 characters): HttpOnly, Secure,
  SameSite=Strict, Path=/admin, SESSION_S long. Logging out ends it on this server.
- Every POST carries a CSRF token tied to the session (the login form's, to a short-lived cookie of its own), and a
  POST whose Origin header names another host is refused.
- Failed logins are limited per client address (LOGIN_MAX_FAILS in LOGIN_WINDOW_S) and overall (LOGIN_MAX_FAILS_ALL);
  the password and every token are compared in constant time.
- A new key or a new station's token is shown once, on the page that made it, and never stored: the database keeps
  its SHA-256. Nothing here logs a key, a token, a password or a cookie.
"""
from __future__ import annotations

import asyncio
import base64
import getpass
import hashlib
import hmac
import html
import re
import secrets
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable
from urllib.parse import urlsplit

from aiohttp import web

from .db import Database, DuplicateName, NewKey
from .intake import PATH as STATION_PATH, token_hash
from .keys import DEFAULT_MAX_CONNECTIONS, key_hash, new_key

ENV_PASSWORD_HASH = "ADMIN_PASSWORD_HASH"
ENV_SESSION_SECRET = "ADMIN_SESSION_SECRET"

SESSION_COOKIE = "aiswire_admin"
LOGIN_COOKIE = "aiswire_login"
SESSION_S = 8 * 3600
LOGIN_COOKIE_S = 1800
LOGIN_WINDOW_S = 900
LOGIN_MAX_FAILS = 5            # per client address in LOGIN_WINDOW_S
LOGIN_MAX_FAILS_ALL = 50       # from every address together in LOGIN_WINDOW_S
MIN_SECRET = 32

SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_LEN = 2 ** 15, 8, 1, 32
SCRYPT_MAXMEM = 64 * 1024 * 1024
MIN_PASSWORD = 12

STATION_TOKEN_PREFIX = "st_"
MAX_LABEL = 80
MAX_NAME = 80
MAX_PERSON = 120               # a key holder's name, and the port a key is for (the migration's checks)
MAX_AREA = 120
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

# The public demo key's limits when the form leaves them blank (docs/KEYS.md): tight, and revocable like any key.
DEMO_LIMITS = {"max_connections": 20, "per_ip_connections": 1, "max_session_seconds": 600,
               "connects_per_ip_per_hour": 6}
LIMIT_RANGES = {"max_connections": (1, 100), "per_ip_connections": (1, 100), "max_session_seconds": (60, 86400),
                "connects_per_ip_per_hour": (1, 3600)}


# -- the password hash --------------------------------------------------------------------------------------------------
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str, *, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=SCRYPT_LEN, maxmem=SCRYPT_MAXMEM)
    return f"scrypt:{n}:{r}:{p}:{_b64(salt)}:{_b64(dk)}"


def parse_password_hash(stored: str) -> tuple[int, int, int, bytes, bytes]:
    parts = stored.strip().split(":")
    if len(parts) != 6 or parts[0] != "scrypt":
        raise ValueError(f"{ENV_PASSWORD_HASH} must look like scrypt:<N>:<r>:<p>:<salt>:<hash>")
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt, dk = _unb64(parts[4]), _unb64(parts[5])
    except (ValueError, TypeError):
        raise ValueError(f"{ENV_PASSWORD_HASH} is not a valid scrypt hash") from None
    if n < 2 ** 14 or n & (n - 1) or not 1 <= r <= 32 or not 1 <= p <= 16 or len(salt) < 16 or len(dk) < 32:
        raise ValueError(f"{ENV_PASSWORD_HASH}: parameters too weak or malformed")
    return n, r, p, salt, dk


def verify_password(password: str, stored: str) -> bool:
    n, r, p, salt, dk = parse_password_hash(stored)
    got = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(dk), maxmem=SCRYPT_MAXMEM)
    return hmac.compare_digest(got, dk)


def hash_password_cli() -> int:
    """`python -m aiswire hash-password`: the password typed twice, never echoed; the hash printed for Fly secrets."""
    first = getpass.getpass("Admin password (at least 12 characters): ")
    if len(first) < MIN_PASSWORD:
        print("Too short: at least 12 characters.")
        return 1
    if getpass.getpass("Again: ") != first:
        print("The two did not match.")
        return 1
    print(hash_password(first))
    return 0


# -- sessions -----------------------------------------------------------------------------------------------------------
class Signer:
    def __init__(self, secret: str):
        if len(secret) < MIN_SECRET:
            raise ValueError(f"{ENV_SESSION_SECRET} must be at least {MIN_SECRET} characters")
        self._key = secret.encode("utf-8")

    def sign(self, purpose: str, value: str) -> str:
        return hmac.new(self._key, f"{purpose}|{value}".encode("utf-8"), hashlib.sha256).hexdigest()

    def same(self, purpose: str, value: str, given: str) -> bool:
        return hmac.compare_digest(self.sign(purpose, value).encode("ascii"), given.encode("utf-8", "replace"))

    def __repr__(self) -> str:
        return "<Signer ****>"


class LoginLimiter:
    """Failed logins per address and overall, in a sliding window."""

    def __init__(self, clock: Callable[[], float]):
        self.clock = clock
        self.by_ip: dict[str, deque[float]] = {}
        self.all: deque[float] = deque()

    def _trim(self, q: deque[float], now: float) -> None:
        while q and q[0] <= now - LOGIN_WINDOW_S:
            q.popleft()

    def blocked(self, ip: str) -> bool:
        now = self.clock()
        self._trim(self.all, now)
        q = self.by_ip.get(ip)
        if q is not None:
            self._trim(q, now)
            if not q:
                del self.by_ip[ip]
                q = None
        return len(self.all) >= LOGIN_MAX_FAILS_ALL or (q is not None and len(q) >= LOGIN_MAX_FAILS)

    def failed(self, ip: str) -> None:
        now = self.clock()
        self.by_ip.setdefault(ip, deque()).append(now)
        self.all.append(now)
        if len(self.by_ip) > 10_000:
            for k in [k for k, q in self.by_ip.items() if not q or q[-1] <= now - LOGIN_WINDOW_S]:
                del self.by_ip[k]


# -- the page -----------------------------------------------------------------------------------------------------------
CSS = """
body{font:15px/1.45 -apple-system,system-ui,sans-serif;margin:0;color:#0f1c2b;background:#f6f7f9}
header{background:#0f1c2b;color:#fff;padding:12px 24px;display:flex;gap:20px;align-items:center}
header a{color:#fff}header form{margin-left:auto}main{padding:20px 24px;max-width:1200px}
table{border-collapse:collapse;width:100%;background:#fff;margin:12px 0 28px}
th,td{border-bottom:1px solid #dde2e8;padding:6px 8px;text-align:left;vertical-align:top;font-size:14px}
th{font-weight:600;background:#eef1f4}fieldset{border:1px solid #cfd6de;background:#fff;margin:12px 0;padding:12px}
label{display:inline-block;margin:4px 14px 4px 0}input[type=text],input[type=email],input[type=number],
input[type=password]{padding:4px 6px;border:1px solid #9aa6b2;border-radius:3px}
button{padding:4px 10px;border:1px solid #0f1c2b;background:#fff;border-radius:3px;cursor:pointer}
code.once{display:block;background:#fff8d6;border:1px solid #d9b500;padding:10px;font-size:15px;word-break:break-all}
.off{color:#8a94a0}.note{color:#4a5866}.err{color:#a40000}
"""

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    # same-origin, never no-referrer: under no-referrer a browser sends "Origin: null" with every form post, and
    # the Origin check below would refuse them all (it did, Dec 20, 2026).
    "Referrer-Policy": "same-origin",
}


def redirect(location: str) -> web.Response:
    return web.Response(status=303, headers={**SECURITY_HEADERS, "Location": location})


def esc(v) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def when(dt: datetime | None) -> str:
    if dt is None:
        return "never"
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def limit(v: int | None) -> str:
    return "none" if v is None else str(v)


@dataclass
class AdminHooks:
    """What the admin page asks of the server: the client's address, and what to do after a change."""
    client_address: Callable[[web.Request], str]
    key_revoked: Callable[[str], Awaitable[None]]
    stations_changed: Callable[[], Awaitable[None]]


class FormError(ValueError):
    pass


class Admin:
    def __init__(self, db: Database, password_hash: str, session_secret: str, hooks: AdminHooks, *,
                 clock: Callable[[], float] = time.time, log: Callable[..., None] = lambda event, **fields: None):
        parse_password_hash(password_hash)   # refuse a malformed hash at start
        self.db = db
        self._password_hash = password_hash
        self.signer = Signer(session_secret)
        self.hooks = hooks
        self.clock = clock
        self.log = log
        self.limiter = LoginLimiter(clock)
        self._ended: dict[str, float] = {}   # logged-out session nonces -> their expiry
        self._verifying = asyncio.Semaphore(1)

    def __repr__(self) -> str:
        return "<Admin ****>"

    # -- routes ---------------------------------------------------------------------------------------------------------
    def routes(self) -> list[web.RouteDef]:
        return [
            web.get("/admin", self.index), web.get("/admin/", self.index),
            web.get("/admin/login", self.login_page), web.post("/admin/login", self.login),
            web.post("/admin/logout", self.logout),
            web.get("/admin/keys", self.keys_page), web.post("/admin/keys", self.key_issue),
            web.get("/admin/keys/{id}/revoke", self.revoke_page), web.post("/admin/keys/{id}/revoke", self.revoke),
            web.get("/admin/stations", self.stations_page), web.post("/admin/stations", self.station_add),
            web.post("/admin/stations/{id}", self.station_set),
            web.post("/admin/stations/{id}/point", self.station_point),
            web.get("/admin/waitlist", self.waitlist_page),
        ]

    # -- sessions -------------------------------------------------------------------------------------------------------
    def _session(self, request: web.Request) -> str | None:
        """The session's nonce when the cookie is valid, unexpired and not logged out."""
        raw = request.cookies.get(SESSION_COOKIE, "")
        parts = raw.split(".")
        if len(parts) != 3 or not parts[0].isdigit():
            return None
        issued, nonce, sig = parts
        if not self.signer.same("session", f"{issued}.{nonce}", sig):
            return None
        now = self.clock()
        if not 0 <= now - int(issued) < SESSION_S:
            return None
        self._ended = {n: exp for n, exp in self._ended.items() if exp > now}
        return None if nonce in self._ended else nonce

    def _csrf(self, nonce: str) -> str:
        return self.signer.sign("csrf", nonce)

    def _origin_ok(self, request: web.Request) -> bool:
        origin = request.headers.get("Origin")
        if not origin or origin == "null":
            return origin is None
        return urlsplit(origin).netloc == request.host

    def _page(self, title: str, body: str, nonce: str | None = None, status: int = 200) -> web.Response:
        nav = ""
        if nonce is not None:
            nav = (f'<a href="/admin/keys">Keys</a><a href="/admin/stations">Stations</a>'
                   f'<a href="/admin/waitlist">Waitlist</a>'
                   f'<form method="post" action="/admin/logout"><input type="hidden" name="csrf" '
                   f'value="{esc(self._csrf(nonce))}"><button>Log out</button></form>')
        doc = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
               f'content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
               f'<title>{esc(title)} · AISWire admin</title><style>{CSS}</style></head><body>'
               f'<header><strong>AISWire admin</strong>{nav}</header><main><h1>{esc(title)}</h1>{body}</main>'
               f'</body></html>')
        return web.Response(text=doc, content_type="text/html", status=status, headers=SECURITY_HEADERS)

    def _set_cookie(self, resp: web.StreamResponse, name: str, value: str, max_age: int) -> None:
        resp.set_cookie(name, value, max_age=max_age, path="/admin", secure=True, httponly=True, samesite="Strict")

    async def _guard(self, request: web.Request, *, post: bool) -> tuple[str, dict]:
        """The session's nonce and the form (POST: CSRF and Origin checked); raises a redirect or a 403."""
        nonce = self._session(request)
        if nonce is None:
            if post:
                raise web.HTTPForbidden(text="Session expired: log in again.", headers=SECURITY_HEADERS)
            raise web.HTTPSeeOther("/admin/login", headers=SECURITY_HEADERS)
        form: dict = {}
        if post:
            if not self._origin_ok(request):
                raise web.HTTPForbidden(text="Cross-site request refused.", headers=SECURITY_HEADERS)
            form = dict(await request.post())
            if not self.signer.same("csrf", nonce, str(form.get("csrf", ""))):
                raise web.HTTPForbidden(text="The form's token is missing or stale: reload the page.",
                                        headers=SECURITY_HEADERS)
        return nonce, form

    # -- login ----------------------------------------------------------------------------------------------------------
    async def index(self, request: web.Request) -> web.Response:
        return redirect("/admin/keys" if self._session(request) else "/admin/login")

    def _login_form(self, error: str = "", status: int = 200) -> web.Response:
        pre = secrets.token_urlsafe(24)
        body = (f'{f"<p class=err>{esc(error)}</p>" if error else ""}'
                f'<form method="post" action="/admin/login"><input type="hidden" name="csrf" '
                f'value="{esc(self.signer.sign("login", pre))}"><label>Password '
                f'<input type="password" name="password" autocomplete="current-password" required autofocus></label>'
                f'<button>Log in</button></form>')
        resp = self._page("Log in", body, status=status)
        self._set_cookie(resp, LOGIN_COOKIE, pre, LOGIN_COOKIE_S)
        return resp

    async def login_page(self, request: web.Request) -> web.Response:
        if self._session(request):
            return redirect("/admin/keys")
        return self._login_form()

    async def login(self, request: web.Request) -> web.Response:
        ip = self.hooks.client_address(request)
        if not self._origin_ok(request):
            raise web.HTTPForbidden(text="Cross-site request refused.", headers=SECURITY_HEADERS)
        if self.limiter.blocked(ip):
            self.log("admin_login_limited", peer=ip)
            return self._login_form("Too many failed attempts. Try again in 15 minutes.", status=429)
        form = await request.post()
        pre = request.cookies.get(LOGIN_COOKIE, "")
        if not pre or not self.signer.same("login", pre, str(form.get("csrf", ""))):
            return self._login_form("The form expired: try again.", status=403)
        password = str(form.get("password", ""))
        # One check at a time, off the event loop: scrypt takes about 32 MB and a tenth of a second, so a burst of
        # logins can neither exhaust the machine's memory nor stall the stream.
        async with self._verifying:
            if self.limiter.blocked(ip):
                return self._login_form("Too many failed attempts. Try again in 15 minutes.", status=429)
            ok = bool(password) and await asyncio.get_running_loop().run_in_executor(
                None, verify_password, password, self._password_hash)
        if not ok:
            self.limiter.failed(ip)
            self.log("admin_login_failed", peer=ip)
            return self._login_form("Wrong password.", status=401)
        self.log("admin_login", peer=ip)
        issued = str(int(self.clock()))
        nonce = secrets.token_urlsafe(24)
        value = f"{issued}.{nonce}"
        resp = redirect("/admin/keys")
        self._set_cookie(resp, SESSION_COOKIE, f"{value}.{self.signer.sign('session', value)}", SESSION_S)
        resp.del_cookie(LOGIN_COOKIE, path="/admin")
        return resp

    async def logout(self, request: web.Request) -> web.Response:
        nonce, _ = await self._guard(request, post=True)
        self._ended[nonce] = self.clock() + SESSION_S
        self.log("admin_logout", peer=self.hooks.client_address(request))
        resp = redirect("/admin/login")
        resp.del_cookie(SESSION_COOKIE, path="/admin")
        return resp

    # -- keys -----------------------------------------------------------------------------------------------------------
    async def keys_page(self, request: web.Request) -> web.Response:
        nonce, _ = await self._guard(request, post=False)
        return await self._keys(nonce)

    async def _keys(self, nonce: str, error: str = "", status: int = 200) -> web.Response:
        keys = await self.db.keys_list()
        rows = "".join(
            f'<tr class="{"off" if k.revoked_at else ""}"><td>{esc(k.label)}{" (demo)" if k.demo else ""}</td>'
            f'<td>{esc(k.name or "")}</td><td>{esc(k.email or "")}</td><td>{esc(k.port or "")}</td>'
            f'<td>{k.max_connections}</td><td>{limit(k.per_ip_connections)}</td>'
            f'<td>{limit(k.max_session_seconds)}</td><td>{limit(k.connects_per_ip_per_hour)}</td>'
            f'<td>{when(k.created_at)}</td><td>{when(k.last_seen_at)}</td>'
            f'<td>{k.connections_24h} connections, {k.messages_24h} messages</td>'
            f'<td>{self._revoke_cell(k)}</td></tr>' for k in keys)
        demo = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in DEMO_LIMITS.items())
        body = (f'{f"<p class=err>{esc(error)}</p>" if error else ""}'
                f'<form method="post" action="/admin/keys"><fieldset><legend>Issue a key</legend>'
                f'<input type="hidden" name="csrf" value="{esc(self._csrf(nonce))}">'
                f'<label>Label <input type="text" name="label" maxlength="{MAX_LABEL}" required></label>'
                f'<label>Name <input type="text" name="name" maxlength="{MAX_PERSON}"></label>'
                f'<label>Email <input type="email" name="email" maxlength="254"></label>'
                f'<label>Port <input type="text" name="port" maxlength="{MAX_PERSON}" '
                f'placeholder="Charleston Harbor"></label><br>'
                f'<label>Connections <input type="number" name="max_connections" min="1" max="100" '
                f'placeholder="{DEFAULT_MAX_CONNECTIONS}"></label>'
                f'<label>Per address <input type="number" name="per_ip_connections" min="1" max="100"></label>'
                f'<label>Session seconds <input type="number" name="max_session_seconds" min="60" max="86400"></label>'
                f'<label>New connections per address per hour <input type="number" name="connects_per_ip_per_hour" '
                f'min="1" max="3600"></label><br>'
                f'<label><input type="checkbox" name="demo" value="1"> The public demo key (blank limits become: '
                f'{esc(demo)})</label><br><button>Issue</button>'
                f'<p class="note">The key is shown once, on the next page. Only its SHA-256 is stored. A key for a '
                f'person carries their name, email and port (from the waitlist); the demo key carries none.</p>'
                f'</fieldset></form>'
                f'<p>{sum(1 for k in keys if not k.revoked_at)} live, {sum(1 for k in keys if k.revoked_at)} revoked. '
                f'Blank limits mean none (connections: {DEFAULT_MAX_CONNECTIONS}).</p>'
                f'<table><tr><th>Label</th><th>Name</th><th>Email</th><th>Port</th><th>Connections</th><th>Per address</th>'
                f'<th>Session seconds</th><th>New per address per hour</th><th>Issued</th><th>Last seen</th>'
                f'<th>Last 24 h</th><th></th></tr>{rows}</table>')
        return self._page("Keys", body, nonce, status)

    @staticmethod
    def _revoke_cell(k) -> str:
        if k.revoked_at:
            return f"revoked {when(k.revoked_at)}"
        return f'<a href="/admin/keys/{esc(k.id)}/revoke">Revoke</a>'

    @staticmethod
    def _int(form: dict, name: str) -> int | None:
        raw = str(form.get(name, "")).strip()
        if not raw:
            return None
        lo, hi = LIMIT_RANGES[name]
        if not raw.isdigit() or not lo <= int(raw) <= hi:
            raise FormError(f"{name.replace('_', ' ')}: a whole number from {lo} to {hi}, or blank")
        return int(raw)

    def _new_key_from(self, form: dict) -> tuple[str, NewKey]:
        label = " ".join(str(form.get("label", "")).split())
        if not 1 <= len(label) <= MAX_LABEL:
            raise FormError(f"Label: 1 to {MAX_LABEL} characters")
        email = str(form.get("email", "")).strip().lower() or None
        if email is not None and (len(email) > 254 or not EMAIL.match(email)):
            raise FormError("Email: not an address (or leave it blank)")
        name = " ".join(str(form.get("name", "")).split()) or None
        if name is not None and len(name) > MAX_PERSON:
            raise FormError(f"Name: up to {MAX_PERSON} characters (or leave it blank)")
        port = " ".join(str(form.get("port", "")).split()) or None
        if port is not None and len(port) > MAX_PERSON:
            raise FormError(f"Port: up to {MAX_PERSON} characters (or leave it blank)")
        demo = str(form.get("demo", "")) == "1"
        limits = {name: self._int(form, name) for name in LIMIT_RANGES}
        if demo:
            limits = {k: (v if v is not None else DEMO_LIMITS[k]) for k, v in limits.items()}
        key = new_key()
        return key, NewKey(key_hash=key_hash(key), label=label, email=email, name=name, port=port,
                           max_connections=limits["max_connections"] or DEFAULT_MAX_CONNECTIONS,
                           per_ip_connections=limits["per_ip_connections"],
                           max_session_seconds=limits["max_session_seconds"],
                           connects_per_ip_per_hour=limits["connects_per_ip_per_hour"], demo=demo)

    async def key_issue(self, request: web.Request) -> web.Response:
        nonce, form = await self._guard(request, post=True)
        try:
            key, new = self._new_key_from(form)
        except FormError as exc:
            return await self._keys(nonce, str(exc), status=400)
        key_id = await self.db.key_issue(new)
        self.log("key_issued", key=key_id, demo=new.demo)
        body = (f'<p>Key for <strong>{esc(new.label)}</strong>{" (the demo key)" if new.demo else ""}. '
                f'Copy it now: it is shown this once and cannot be shown again. Only its SHA-256 is stored.</p>'
                f'<code class="once">{esc(key)}</code>'
                f'<p>Connections {new.max_connections}; per address {limit(new.per_ip_connections)}; session seconds '
                f'{limit(new.max_session_seconds)}; new connections per address per hour '
                f'{limit(new.connects_per_ip_per_hour)}.</p>'
                f'<p>It connects to <code>wss://{esc(request.host)}/v0/stream</code> exactly as an AISStream key '
                f'does.</p><p><a href="/admin/keys">Back to keys</a></p>')
        return self._page("Key issued", body, nonce)

    async def revoke_page(self, request: web.Request) -> web.Response:
        nonce, _ = await self._guard(request, post=False)
        key_id = self._uuid(request)
        match = [k for k in await self.db.keys_list() if k.id == key_id]
        if not match:
            raise web.HTTPNotFound(text="No such key.", headers=SECURITY_HEADERS)
        k = match[0]
        if k.revoked_at:
            return redirect("/admin/keys")
        body = (f'<p>Revoke <strong>{esc(k.label)}</strong>{" (the demo key)" if k.demo else ""}? Its open '
                f'connections close now and it can never connect again. This cannot be undone.</p>'
                f'<form method="post" action="/admin/keys/{esc(k.id)}/revoke"><input type="hidden" name="csrf" '
                f'value="{esc(self._csrf(nonce))}"><input type="hidden" name="confirm" value="yes">'
                f'<button>Revoke this key</button> <a href="/admin/keys">Cancel</a></form>')
        return self._page("Revoke a key", body, nonce)

    async def revoke(self, request: web.Request) -> web.Response:
        nonce, form = await self._guard(request, post=True)
        key_id = self._uuid(request)
        if form.get("confirm") != "yes":
            return redirect(f"/admin/keys/{key_id}/revoke")
        if await self.db.key_revoke(key_id):
            self.log("key_revoked", key=key_id)
        await self.hooks.key_revoked(key_id)
        return redirect("/admin/keys")

    @staticmethod
    def _uuid(request: web.Request) -> str:
        try:
            return str(uuid.UUID(request.match_info["id"]))
        except ValueError:
            raise web.HTTPNotFound(text="No such item.", headers=SECURITY_HEADERS) from None

    # -- stations -------------------------------------------------------------------------------------------------------
    async def stations_page(self, request: web.Request) -> web.Response:
        nonce, _ = await self._guard(request, post=False)
        return await self._stations(nonce)

    async def _stations(self, nonce: str, error: str = "", status: int = 200) -> web.Response:
        csrf = esc(self._csrf(nonce))
        stations = await self.db.stations_list()

        def switch(s, field: str, on: bool, label: str, confirm: str = "") -> str:
            return (f'<form method="post" action="/admin/stations/{esc(s.id)}"><input type="hidden" name="csrf" '
                    f'value="{csrf}"><input type="hidden" name="{field}" value="{"on" if on else "off"}">'
                    f'{confirm}<button>{label}</button></form>')

        rows = []
        for s in stations:
            stream = (switch(s, "stream_on", False, "Stream off") if s.stream_on else
                      switch(s, "stream_on", True, "Stream on",
                             '<label><input type="checkbox" name="agreed" value="yes" required> The host agreed to '
                             'the stream use</label> '))
            active = (switch(s, "active", False, "Turn the station off") if s.active else
                      switch(s, "active", True, "Turn the station on"))
            point = (f'<form method="post" action="/admin/stations/{esc(s.id)}/point"><input type="hidden" '
                     f'name="csrf" value="{csrf}"><input type="text" name="lat" inputmode="decimal" size="9" '
                     f'placeholder="32.7765" aria-label="Latitude" value="{"" if s.lat is None else s.lat}">'
                     f'<input type="text" name="lon" inputmode="decimal" size="9" placeholder="-79.9311" '
                     f'aria-label="Longitude" value="{"" if s.lon is None else s.lon}"><button>Set</button></form>')
            rows.append(f'<tr class="{"" if s.active else "off"}"><td>{esc(s.name)}</td><td>{esc(s.area)}</td>'
                        f'<td>{"on" if s.active else "off"}<br>{active}</td>'
                        f'<td>{"on" if s.stream_on else "off"}<br>{stream}</td><td>{when(s.last_post_at)}</td>'
                        f'<td>{s.minutes_24h} of 1440 minutes, {s.messages_24h} messages</td>'
                        f'<td>{when(s.created_at)}</td><td>{point}</td></tr>')
        body = (f'{f"<p class=err>{esc(error)}</p>" if error else ""}'
                f'<form method="post" action="/admin/stations"><fieldset><legend>Add a station</legend>'
                f'<input type="hidden" name="csrf" value="{csrf}">'
                f'<label>Public name <input type="text" name="name" maxlength="{MAX_NAME}" required></label>'
                f'<label>Area <input type="text" name="area" maxlength="{MAX_AREA}" '
                f'placeholder="Charleston Harbor"></label><button>Add</button>'
                f'<p class="note">The public name is what subscribers see in MetaData.Station. The station\'s token '
                f'is shown once, on the next page, with its AIS-catcher line. A new station starts with the stream '
                f'off.</p></fieldset></form>'
                f'<table><tr><th>Name</th><th>Area</th><th>Station</th><th>Stream</th><th>Last post</th>'
                f'<th>Heard, last 24 h</th><th>Added</th><th>Point (private)</th></tr>{"".join(rows)}</table>'
                f'<p class="note">A station\'s point gives its page its range. It never leaves the server: the page '
                f'shows a neighborhood about 2 km across and distances. Leave both boxes empty to clear it.</p>')
        return self._page("Stations", body, nonce, status)

    async def station_add(self, request: web.Request) -> web.Response:
        nonce, form = await self._guard(request, post=True)
        name = " ".join(str(form.get("name", "")).split())
        area = " ".join(str(form.get("area", "")).split())
        if not 1 <= len(name) <= MAX_NAME:
            return await self._stations(nonce, f"Public name: 1 to {MAX_NAME} characters", 400)
        if len(area) > MAX_AREA:
            return await self._stations(nonce, f"Area: at most {MAX_AREA} characters", 400)
        token = STATION_TOKEN_PREFIX + secrets.token_urlsafe(32)
        try:
            station_id = await self.db.station_add(name, area, token_hash(token))
        except DuplicateName:
            return await self._stations(nonce, "A station already has that public name.", 400)
        self.log("station_added", station=station_id)
        await self.hooks.stations_changed()
        line = f"-H https://{token}@{request.host}{STATION_PATH} gzip on interval 15 response off"
        body = (f'<p>Station <strong>{esc(name)}</strong>{f" ({esc(area)})" if area else ""} added, stream off. '
                f'Copy its line now: the token in it is shown this once and cannot be shown again. Only its SHA-256 '
                f'is stored.</p><p>The line for the station\'s AIS-catcher (its config, beside any other '
                f'<code>-H</code> outputs, which stay):</p><code class="once">{esc(line)}</code>'
                f'<p>Turn its stream on on the Stations page once the host has agreed to the stream use.</p>'
                f'<p><a href="/admin/stations">Back to stations</a></p>')
        return self._page("Station added", body, nonce)

    async def station_set(self, request: web.Request) -> web.Response:
        nonce, form = await self._guard(request, post=True)
        station_id = self._uuid(request)
        active = {"on": True, "off": False}.get(str(form.get("active", "")))
        stream_on = {"on": True, "off": False}.get(str(form.get("stream_on", "")))
        if active is None and stream_on is None:
            return await self._stations(nonce, "Nothing to change.", 400)
        if stream_on and form.get("agreed") != "yes":
            return await self._stations(nonce, "Tick that the host agreed to the stream use first.", 400)
        if not await self.db.station_set(station_id, active=active, stream_on=stream_on):
            raise web.HTTPNotFound(text="No such station.", headers=SECURITY_HEADERS)
        self.log("station_changed", station=station_id, active=active, stream_on=stream_on)
        await self.hooks.stations_changed()
        return redirect("/admin/stations")

    async def station_point(self, request: web.Request) -> web.Response:
        nonce, form = await self._guard(request, post=True)
        station_id = self._uuid(request)
        lat_s, lon_s = str(form.get("lat", "")).strip(), str(form.get("lon", "")).strip()
        lat = lon = None
        if lat_s or lon_s:
            try:
                lat, lon = float(lat_s), float(lon_s)
            except ValueError:
                return await self._stations(nonce, "Point: a latitude and a longitude in decimal degrees.", 400)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
                return await self._stations(nonce, "Point: latitude -90 to 90, longitude -180 to 180.", 400)
        if not await self.db.station_point(station_id, lat, lon):
            raise web.HTTPNotFound(text="No such station.", headers=SECURITY_HEADERS)
        self.log("station_point", station=station_id, point="set" if lat is not None else "cleared")
        await self.hooks.stations_changed()
        return redirect("/admin/stations")

    # -- the waitlist ---------------------------------------------------------------------------------------------------
    async def waitlist_page(self, request: web.Request) -> web.Response:
        nonce, _ = await self._guard(request, post=False)
        rows = await self.db.waitlist()
        table = "".join(f'<tr><td>{esc(r.name or "")}</td><td>{esc(r.email)}</td><td>{esc(r.port)}</td><td>{esc(r.plan)}</td>'
                        f'<td>{"yes" if r.can_host else "no"}</td><td>{when(r.created_at)}</td></tr>' for r in rows)
        hosts = sum(1 for r in rows if r.can_host)
        body = (f'<p>{len(rows)} on the list, {hosts} willing to host. Newest first. Read only.</p>'
                f'<table><tr><th>Name</th><th>Email</th><th>Port or area</th><th>Use</th><th>Could host</th><th>Joined</th></tr>'
                f'{table}</table>')
        return self._page("Waitlist", body, nonce)
