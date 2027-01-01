# SPDX-License-Identifier: AGPL-3.0-or-later
"""The admin page, on the stream server itself, at /admin (docs/KEYS.md, docs/STATIONS.md).

Keys are issued and revoked here, stations added and switched, key requests and hosts approved. Plain server-rendered HTML, no
JavaScript.

- Off unless ADMIN_PASSWORD_HASH is set: with it unset, /admin is a 404. Its format is
  `scrypt:<N>:<r>:<p>:<salt>:<hash>` (salt and hash base64url), made by `python -m aiswire hash-password`, which
  reads the password without echoing it. The password itself is never in a file or an environment variable.
- A session is a signed cookie (HMAC-SHA256 with ADMIN_SESSION_SECRET, at least 32 characters): HttpOnly, Secure,
  SameSite=Strict, Path=/admin, SESSION_S long. Logging out ends it on this server.
- Every POST carries a CSRF token tied to the session (the login form's, to a short-lived cookie of its own), and a
  POST whose Origin header names another host is refused.
- Failed logins are limited per client address (LOGIN_MAX_FAILS in LOGIN_WINDOW_S; an IPv6 address counts by its
  /64) and overall (LOGIN_MAX_FAILS_ALL). A browser that has logged in before carries a signed device cookie
  (DEVICE_S long), and the overall limit doesn't apply to it, so nobody can lock the operator out by failing logins
  from many addresses (Dec 21, 2026 security audit). The device cookie grants nothing else: the password is still
  needed. The password and every token are compared in constant time. The logs never hold a client's address.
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
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable
from urllib.parse import urlsplit

from aiohttp import web

from .billing import Links
from . import hosts, key_invites
from .db import Database, DuplicateName, NewKey
from .intake import PATH as STATION_PATH, token_hash
from .keys import DEFAULT_MAX_CONNECTIONS, key_hash, new_key
from .plans import free_until as plans_free_until
from .plans import (FIRST_CHARGE, FREE_DAYS, OFAC_SEARCH, looks_like_service, PLANS, REFUSED_COUNTRIES, REFUSED_REGIONS_NOTE, USE_CONNECTIONS, USES)
from .screening import Screen, Screener, words
from .terms import HOST_LICENCE_VERSION, INTERIM_NOTICE, TERMS_VERSION

ENV_PASSWORD_HASH = "ADMIN_PASSWORD_HASH"
ENV_SESSION_SECRET = "ADMIN_SESSION_SECRET"

SESSION_COOKIE = "aiswire_admin"
LOGIN_COOKIE = "aiswire_login"
DEVICE_COOKIE = "aiswire_device"
DEVICE_S = 180 * 86400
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

    def blocked(self, ip: str, known_device: bool = False) -> bool:
        """True when this address is at its limit, or everyone is at the overall limit and this browser has never
        logged in (known_device: the operator's own browser is never locked out by others' failures)."""
        now = self.clock()
        self._trim(self.all, now)
        q = self.by_ip.get(ip)
        if q is not None:
            self._trim(q, now)
            if not q:
                del self.by_ip[ip]
                q = None
        over_all = len(self.all) >= LOGIN_MAX_FAILS_ALL and not known_device
        return over_all or (q is not None and len(q) >= LOGIN_MAX_FAILS)

    def failed(self, ip: str) -> None:
        now = self.clock()
        self.by_ip.setdefault(ip, deque()).append(now)
        self.all.append(now)
        if len(self.by_ip) > 10_000:
            for k in [k for k, q in self.by_ip.items() if not q or q[-1] <= now - LOGIN_WINDOW_S]:
                del self.by_ip[k]


# -- the page -----------------------------------------------------------------------------------------------------------
CSS = """
:root{--night:oklch(.175 .028 250);--night-2:oklch(.235 .032 250);--on-night:oklch(.96 .012 85);
--on-night-quiet:oklch(.74 .02 240);--paper:oklch(.972 .008 85);--card:oklch(.993 .004 85);--paper-2:oklch(.945 .012 85);
--ink:oklch(.22 .025 250);--quiet:oklch(.45 .02 250);--rule:oklch(.22 .025 250/.13);--sig:oklch(.8 .13 210);
--ok:oklch(.62 .14 155);--bad:oklch(.52 .17 25);--hold:oklch(.97 .05 95);--hold-edge:oklch(.75 .13 85)}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;color:var(--ink);
background:var(--paper);display:grid;grid-template-columns:236px minmax(0,1fr);min-height:100vh}
a{color:inherit}
aside{background:var(--night);color:var(--on-night);padding:22px 14px;display:flex;flex-direction:column;gap:22px;
position:sticky;top:0;height:100vh}
.brand{display:flex;align-items:center;gap:10px;padding:0 8px;text-decoration:none;font-weight:650;font-size:16px}
.brand svg{width:28px;height:28px;color:var(--sig);flex:none}.brand small{display:block;font-weight:500;font-size:12px;
color:var(--on-night-quiet);letter-spacing:.02em}
nav{display:flex;flex-direction:column;gap:2px}
nav a{display:flex;justify-content:space-between;padding:9px 12px;border-radius:8px;text-decoration:none;
color:var(--on-night-quiet);font-weight:500}
nav a:hover{color:var(--on-night);background:oklch(1 0 0/.05)}
nav a[aria-current=page]{background:var(--night-2);color:var(--on-night);font-weight:600}
.foot{margin-top:auto;display:flex;flex-direction:column;gap:10px;padding:0 8px;font-size:13px;color:var(--on-night-quiet)}
.foot a{text-decoration:none}.foot a:hover{color:var(--on-night)}
.foot code{font:12px ui-monospace,SFMono-Regular,Menlo,monospace}
.foot button{background:none;color:var(--on-night);border:1px solid oklch(1 0 0/.22);width:100%}
.foot button:hover{background:oklch(1 0 0/.06)}
main{padding:34px clamp(18px,4vw,44px) 64px;max-width:1280px;width:100%}
h1{font-size:27px;line-height:1.2;font-weight:680;letter-spacing:-.01em;margin:0 0 6px}
h2{font-size:15px;font-weight:650;margin:0 0 14px}
main>p,.lede{color:var(--quiet);margin:0 0 18px;max-width:78ch}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));margin:22px 0 26px;
border-top:1px solid var(--rule);border-bottom:1px solid var(--rule)}
.figs div{padding:14px 18px 14px 0}.figs dt{font-size:13px;color:var(--quiet)}
.figs dd{margin:2px 0 0;font:600 26px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace;font-variant-numeric:tabular-nums}
form{margin:0}
fieldset{background:var(--card);border:1px solid var(--rule);border-radius:14px;padding:20px 22px;margin:0 0 26px;min-width:0}
legend{float:left;width:100%;font-size:15px;font-weight:650;margin:0 0 14px;padding:0}
.fields{clear:both;display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:14px 16px;margin-bottom:14px}
label{display:flex;flex-direction:column;gap:5px;font-size:13px;font-weight:600;color:var(--quiet)}
label.check{flex-direction:row;align-items:center;gap:8px;font-weight:500;color:var(--ink);margin:4px 0 14px}
input[type=text],input[type=email],input[type=number],input[type=password]{font:inherit;font-weight:400;color:var(--ink);
background:#fff;border:1px solid oklch(.22 .025 250/.25);border-radius:8px;padding:8px 10px;width:100%;min-width:0}
input:focus-visible,button:focus-visible,a:focus-visible{outline:2px solid var(--sig);outline-offset:2px}
input[type=checkbox]{width:16px;height:16px;accent-color:var(--night)}
button{font:inherit;font-weight:600;font-size:14px;padding:8px 14px;border-radius:8px;cursor:pointer;
background:var(--night);color:var(--on-night);border:1px solid var(--night)}
button:hover{background:var(--night-2)}
td button{background:var(--card);color:var(--ink);border-color:oklch(.22 .025 250/.25);padding:5px 10px;font-size:13px}
td button:hover{background:var(--paper-2)}
button.danger{background:var(--bad);border-color:var(--bad)}
.note{font-size:13px;color:var(--quiet);margin:12px 0 0;max-width:80ch}
.notice{background:var(--card);border:1px solid var(--rule);border-radius:10px;padding:14px;max-width:80ch}
.err{background:oklch(.96 .03 25);border:1px solid oklch(.52 .17 25/.35);color:var(--bad);border-radius:10px;
padding:10px 14px;margin:0 0 18px;font-weight:500}
.table{background:var(--card);border:1px solid var(--rule);border-radius:14px;overflow-x:auto;margin:0 0 22px}
table{border-collapse:collapse;width:100%;min-width:720px}
th,td{padding:11px 14px;text-align:left;vertical-align:top;font-size:14px;border-bottom:1px solid var(--rule)}
tr:last-child td{border-bottom:0}
th{font-size:12px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--quiet);
background:var(--paper-2);white-space:nowrap}
td{font-variant-numeric:tabular-nums;white-space:nowrap}td form{display:flex;flex-wrap:nowrap;gap:6px;align-items:center;margin-top:6px}
tr.action td{white-space:normal;border-top:0;padding-top:0}tr.action form{flex-wrap:wrap;gap:8px 14px}tr.action label.check{margin:0}tr:has(+tr.action) td{border-bottom:0}
form.approve>p,form.approve>ul,form.approve>label{flex-basis:100%;margin:0}form.approve .err{padding:8px 12px}form.approve ul{padding-left:20px}
form.approve .row{display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px}form.approve label.check{display:block}form.approve label.check input{vertical-align:-3px;margin-right:4px}
.note+.table{margin-top:18px}td select{font:inherit;padding:5px 8px;border:1px solid oklch(.22 .025 250/.25);border-radius:8px;background:#fff;color:var(--ink)}
td input[type=text]{width:7.5em;padding:5px 8px}td input[name=country]{width:3.5em}
td label{flex-direction:row;align-items:center;gap:6px;font-weight:500;color:var(--ink)}
td textarea{font:inherit;flex:1 1 32em;max-width:80ch;min-height:2.6em;padding:6px 8px;border:1px solid oklch(.22 .025 250/.25);
border-radius:8px;background:#fff;color:var(--ink);resize:vertical}td textarea:focus-visible{outline:2px solid var(--sig);outline-offset:2px}
tr.off td{color:var(--quiet)}
.state{display:inline-flex;align-items:center;gap:7px;font-weight:600}
.state::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--quiet);opacity:.55}
.state.on::before{background:var(--ok);opacity:1}
.empty{padding:22px 14px;color:var(--quiet)}
code.once{display:block;background:var(--hold);border:1px solid var(--hold-edge);border-radius:10px;padding:14px;
font:15px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all;margin:8px 0 14px}
body.login{display:grid;grid-template-columns:1fr;place-items:center;background:var(--night)}
body.login main{max-width:400px;padding:24px}
body.login .card{background:var(--card);border-radius:16px;padding:30px 28px}
body.login .brand{color:var(--ink);padding:0;margin-bottom:22px}body.login .brand small{color:var(--quiet)}
body.login h1{font-size:22px}body.login label{margin:16px 0}body.login button{width:100%;padding:10px}
@media (max-width:860px){body{grid-template-columns:1fr}
aside{position:static;height:auto;flex-direction:row;flex-wrap:wrap;align-items:center;gap:10px 16px;padding:12px 14px}
nav{flex-direction:row;overflow-x:auto}.foot{margin:0 0 0 auto;flex-direction:row;align-items:center;padding:0}
.foot code{display:none}.foot button{width:auto}}
"""

LOGO = ('<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" '
        'stroke-linejoin="round" aria-hidden="true"><path d="M20.11 23.39A5.5 5.5 0 1 1 27.89 23.39"/>'
        '<path d="M16.22 27.28A11 11 0 1 1 31.78 27.28"/><path d="M12.33 31.17A16.5 16.5 0 1 1 35.67 31.17"/>'
        '<path d="M24 19.5V42M12 42H36"/></svg>')
NAV = (("Keys", "/admin/keys", {"Keys", "Key issued", "Revoke a key"}),
       ("Stations", "/admin/stations", {"Stations", "Station added"}),
       ("Hosts", "/admin/hosts", {"Hosts", "Host approved"}),
       ("Waitlist", "/admin/waitlist", {"Waitlist"}))
ONLINE_S = 600


def figs(items) -> str:
    """A row of figures: (label, value) pairs."""
    return '<dl class="figs">' + "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in items) + "</dl>"


def table(head: str, rows: str, empty: str) -> str:
    return f'<div class="table"><table><tr>{head}</tr>{rows}</table>' + ("" if rows else f'<p class="empty">{esc(empty)}</p>') + "</div>"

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


NOTE_MAX = 1000   # as public.waitlist.note's check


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
    key_changed: Callable[[str], None] = lambda key_id: None   # a key's paid state changed: drop its cached answer


def mailbox(email: str) -> str:
    """The inbox an address reaches: without a +tag, and for Gmail without its dots."""
    user, _, host = email.strip().lower().rpartition("@")
    user = user.split("+")[0]
    if host in ("gmail.com", "googlemail.com"):
        user, host = user.replace(".", ""), "gmail.com"
    return f"{user}@{host}"


def asked_before(r, rows, keys) -> list[str]:
    """Earlier requests and keys that look like the same person or company, for the operator to weigh: the same inbox,
    or the same name in any order. Two people can share a name, so it never blocks anything."""
    def same(email: str | None, name: str | None) -> str:
        if email and mailbox(email) == mailbox(r.email):
            return "same inbox"
        return "same name" if r.name and name and sorted(words(r.name)) == sorted(words(name)) else ""
    out = []
    for o in rows:
        if o.id != r.id and o.created_at <= r.created_at and (why := same(o.email, o.name)):
            state = ("not approved" if o.invite is None else "key shown" if o.invite.used_at else "link unused")
            out.append(f"{why}: {o.email} asked for a {o.plan} key on {hosts.day(o.created_at)} ({state})")
    listed = {o.email for o in rows}
    for k in keys:
        if not k.demo and k.email not in listed and (why := same(k.email, k.name)):
            out.append(f"{why}: a {k.use_kind or 'earlier'} key was issued to {k.email or k.name} on "
                       f"{hosts.day(k.created_at)}{' (revoked)' if k.revoked_at else ''}")
    return out


class FormError(ValueError):
    pass


class Admin:
    def __init__(self, db: Database, password_hash: str, session_secret: str, hooks: AdminHooks, *,
                 clock: Callable[[], float] = time.time, log: Callable[..., None] = lambda event, **fields: None,
                 links: Links = Links(), mailer: "hosts.Send | None" = None,
                 screener: Screener | None = None):
        parse_password_hash(password_hash)   # refuse a malformed hash at start
        self.db = db
        self.links = links
        self.mailer = mailer                 # the hosts' and keys' links (aiswire/hosts.py); None: shown to send by hand
        self.screener = screener             # OFAC's lists (aiswire/screening.py); None: the operator searches by hand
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
            web.post("/admin/acceptances", self.station_accept),
            web.post("/admin/stations/{id}", self.station_set),
            web.post("/admin/stations/{id}/point", self.station_point),
            web.get("/admin/waitlist", self.waitlist_page), web.post("/admin/waitlist/{id}", self.request_approve),
            web.post("/admin/waitlist/{id}/link", self.request_link),
            web.post("/admin/waitlist/{id}/note", self.request_note),
            web.get("/admin/hosts", self.hosts_page), web.post("/admin/hosts/{id}", self.host_approve),
            web.post("/admin/hosts/{id}/link", self.host_link),
        ]

    # -- sessions -------------------------------------------------------------------------------------------------------
    def _session(self, request: web.Request) -> str | None:
        """The session's nonce when the cookie is valid, unexpired and not logged out."""
        raw = request.cookies.get(SESSION_COOKIE, "")
        parts = raw.split(".")
        if len(parts) != 3 or not (parts[0].isascii() and parts[0].isdigit()):
            return None
        issued, nonce, sig = parts
        if not self.signer.same("session", f"{issued}.{nonce}", sig):
            return None
        now = self.clock()
        if not 0 <= now - int(issued) < SESSION_S:
            return None
        self._ended = {n: exp for n, exp in self._ended.items() if exp > now}
        return None if nonce in self._ended else nonce

    def _known_device(self, request: web.Request) -> bool:
        """Whether this browser has logged in here within DEVICE_S (a signed cookie set at login)."""
        parts = request.cookies.get(DEVICE_COOKIE, "").split(".")
        if len(parts) != 3 or not (parts[0].isascii() and parts[0].isdigit()):
            return False
        issued, nonce, sig = parts
        return self.signer.same("device", f"{issued}.{nonce}", sig) and 0 <= self.clock() - int(issued) < DEVICE_S

    def _csrf(self, nonce: str) -> str:
        return self.signer.sign("csrf", nonce)

    def _origin_ok(self, request: web.Request) -> bool:
        origin = request.headers.get("Origin")
        if not origin or origin == "null":
            return origin is None
        return urlsplit(origin).netloc == request.host

    def _page(self, title: str, body: str, nonce: str | None = None, status: int = 200) -> web.Response:
        head = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
                f'content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
                f'<title>{esc(title)} · AISWire admin</title><style>{CSS}</style></head>')
        brand = f'<span class="brand">{LOGO}<span>AISWire<small>Admin</small></span></span>'
        if nonce is None:
            doc = (f'{head}<body class="login"><main><div class="card">{brand}<h1>{esc(title)}</h1>{body}</div></main>'
                   f'</body></html>')
        else:
            links = "".join(f'<a href="{href}"{" aria-current=page" if title in titles else ""}>{esc(name)}</a>'
                            for name, href, titles in NAV)
            doc = (f'{head}<body><aside>{brand}<nav aria-label="Admin">{links}</nav><div class="foot">'
                   f'<code>stream.aiswire.com</code>'
                   f'<form method="post" action="/admin/logout"><input type="hidden" name="csrf" '
                   f'value="{esc(self._csrf(nonce))}"><button>Log out</button></form></div></aside>'
                   f'<main><h1>{esc(title)}</h1>{body}</main></body></html>')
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
        known = self._known_device(request)
        if self.limiter.blocked(ip, known):
            self.log("admin_login_limited", known_device=known)
            return self._login_form("Too many failed attempts. Try again in 15 minutes.", status=429)
        form = await request.post()
        pre = request.cookies.get(LOGIN_COOKIE, "")
        if not pre or not self.signer.same("login", pre, str(form.get("csrf", ""))):
            return self._login_form("The form expired: try again.", status=403)
        password = str(form.get("password", ""))
        # One check at a time, off the event loop: scrypt takes about 32 MB and a tenth of a second, so a burst of
        # logins can neither exhaust the machine's memory nor stall the stream.
        async with self._verifying:
            if self.limiter.blocked(ip, known):
                return self._login_form("Too many failed attempts. Try again in 15 minutes.", status=429)
            ok = bool(password) and await asyncio.get_running_loop().run_in_executor(
                None, verify_password, password, self._password_hash)
        if not ok:
            self.limiter.failed(ip)
            self.log("admin_login_failed", known_device=known)
            return self._login_form("Wrong password.", status=401)
        self.log("admin_login", known_device=known)
        issued = str(int(self.clock()))
        nonce = secrets.token_urlsafe(24)
        value = f"{issued}.{nonce}"
        resp = redirect("/admin/keys")
        self._set_cookie(resp, SESSION_COOKIE, f"{value}.{self.signer.sign('session', value)}", SESSION_S)
        resp.del_cookie(LOGIN_COOKIE, path="/admin")
        device = f"{issued}.{secrets.token_urlsafe(16)}"
        self._set_cookie(resp, DEVICE_COOKIE, f"{device}.{self.signer.sign('device', device)}", DEVICE_S)
        return resp

    async def logout(self, request: web.Request) -> web.Response:
        nonce, _ = await self._guard(request, post=True)
        self._ended[nonce] = self.clock() + SESSION_S
        self.log("admin_logout")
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
            f'<td>{k.connections_24h} connections, {k.messages_24h} messages; '
            f'data in {k.active_hours_7d} of the last 168 hours</td>'
            f'<td>{f"version {esc(k.terms_version)}" if k.terms_version else "none recorded"}</td>'
            f'<td>{esc(k.use_kind or "")}{f" ({esc(k.country)})" if k.country else ""}'
            + (f'<p class="note">Looks like a service: a personal key with data in {k.active_hours_7d} of 168 hours. '
               f'Ask the holder what it runs; a business needs a commercial key (terms v2, sections 5 and 11: '
               f'7 days\' notice before revoking).</p>'
               if looks_like_service(k.use_kind, k.active_hours_7d) and not k.revoked_at else '')
            + '</td>'
            f'<td>{self._paid_cell(k)}</td>'
            f'<td>{self._revoke_cell(k)}</td></tr>' for k in keys)
        waiting = await self.db.subscriptions_unlinked()
        waiting_rows = "".join(
            f'<tr><td>{esc(s.email or "")}</td><td>{esc(PLANS[s.plan].name if s.plan in PLANS else "")}</td>'
            f'<td>{esc(s.status or "")}</td><td>{when(s.period_end)}</td><td><code>{esc(s.id)}</code></td></tr>'
            for s in waiting)
        demo = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in DEMO_LIMITS.items())
        live = sum(1 for k in keys if not k.revoked_at)
        body = (f'{f"<p class=err>{esc(error)}</p>" if error else ""}'
                f'{figs([("Live keys", live), ("Revoked", len(keys) - live), ("Connections, 24 h", sum(k.connections_24h for k in keys)), ("Messages sent, 24 h", sum(k.messages_24h for k in keys))])}'
                f'<form method="post" action="/admin/keys"><fieldset><legend>Issue a key</legend>'
                f'<input type="hidden" name="csrf" value="{esc(self._csrf(nonce))}"><div class="fields">'
                f'<label>Label <input type="text" name="label" maxlength="{MAX_LABEL}" required></label>'
                f'<label>Name <input type="text" name="name" maxlength="{MAX_PERSON}"></label>'
                f'<label>Email <input type="email" name="email" maxlength="254"></label>'
                f'<label>Port <input type="text" name="port" maxlength="{MAX_PERSON}" '
                f'placeholder="Charleston Harbor"></label>'
                f'<label>Use <select name="use_kind"><option value="">(the demo key only)</option>'
                + "".join(f'<option value="{u}">{u}</option>' for u in USES) +
                f'</select></label>'
                f'<label>Country (2 letters) <input type="text" name="country" maxlength="2" pattern="[A-Za-z]{{2}}" '
                f'placeholder="US"></label>'
                f'<label>Connections <input type="number" name="max_connections" min="1" max="100" '
                f'placeholder="{DEFAULT_MAX_CONNECTIONS}"></label>'
                f'<label>Per address <input type="number" name="per_ip_connections" min="1" max="100"></label>'
                f'<label>Session seconds <input type="number" name="max_session_seconds" min="60" max="86400"></label>'
                f'<label>New connections per address per hour <input type="number" name="connects_per_ip_per_hour" '
                f'min="1" max="3600"></label></div>'
                f'<label class="check"><input type="checkbox" name="demo" value="1"> The public demo key (blank limits '
                f'become: {esc(demo)})</label>'
                f'<label class="check"><input type="checkbox" name="screened" value="1"> I searched the name and the '
                f'company on <a href="{OFAC_SEARCH}" target="_blank" rel="noopener">OFAC\'s Sanctions List Search</a>: '
                f'no match. Refused countries: {esc(", ".join(REFUSED_COUNTRIES.values()))}. '
                f'{esc(REFUSED_REGIONS_NOTE)}</label>'
                f'<button>Issue the key</button>'
                f'<p class="note">Personal keys are free with {USE_CONNECTIONS["personal"]} connection, never for '
                f'commercial use; host keys are free while the host\'s station is on watch. A commercial key is free '
                f'for {FREE_DAYS} days from today, and never before {when(FIRST_CHARGE)}, then needs a plan ('
                + ", ".join(f"{p.name} ${p.usd_month}/month, {p.max_connections} connections" for p in PLANS.values())
                + f') or it lapses. The next page gives its checkout links.</p>'
                f'<p class="note">The key is shown once, on the next page. Only its SHA-256 is stored. A key for a '
                f'person carries their name, email and port (from the waitlist); the demo key carries none.</p>'
                f'<p class="note">Every key is issued under the terms, version {esc(TERMS_VERSION)}, and its record '
                f'stores that. The next page shows the notice to send with the key: {esc(INTERIM_NOTICE)}</p>'
                f'</fieldset></form>'
                f'<p>{live} live, {len(keys) - live} revoked. '
                f'Blank limits mean none (connections: {DEFAULT_MAX_CONNECTIONS}).</p>'
                + table('<th>Label</th><th>Name</th><th>Email</th><th>Port</th><th>Connections</th><th>Per address</th>'
                        '<th>Session seconds</th><th>New per address per hour</th><th>Issued</th><th>Last seen</th>'
                        '<th>Usage</th><th>Terms</th><th>Use</th><th>Paid</th><th></th>', rows,
                        "No keys yet. Issue the first above.")
                + '<h2>Subscriptions waiting for a key</h2><p class="note">Bought on aiswire.com/key before a key '
                  'existed. The next key issued to the same email takes it; if you refuse the request, refund it in '
                  'Stripe.</p>'
                + table('<th>Email</th><th>Plan</th><th>Status</th><th>Paid to</th><th>Subscription</th>',
                        waiting_rows, "None."))
        return self._page("Keys", body, nonce, status)

    def _paid_cell(self, k) -> str:
        if k.use_kind != "commercial":
            return "free" if k.use_kind else ""
        if k.plan in PLANS:
            return f"{esc(PLANS[k.plan].name)} ({esc(k.sub_status or '')})"
        until = k.free_until.timestamp() if k.free_until else 0
        state = "free until" if until > self.clock() else "lapsed"
        cell = f"{state} {when(k.free_until)}{f' ({esc(k.sub_status)})' if k.sub_status else ''}"
        # Its checkout links again, for a key issued before they were set or whose email went astray.
        links = self.links.for_key(k.id) if not k.revoked_at else {}
        if links:
            cell += ('<details><summary>Checkout links</summary>'
                     + "".join(f'<p>{esc(PLANS[s].name)}: <code>{esc(u)}</code></p>' for s, u in links.items())
                     + '</details>')
        return cell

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
        if not (raw.isascii() and raw.isdigit()) or not lo <= int(raw) <= hi:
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
        # The use and the screen (aiswire/plans.py): every key but the demo key has both.
        use = str(form.get("use_kind", "")).strip().lower() or None
        country = str(form.get("country", "")).strip().upper() or None
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        free_until = screened_at = None
        if demo:
            if use is not None:
                raise FormError("The demo key has no use: leave Use blank")
            country = None
        else:
            if use not in USES:
                raise FormError("Use: personal, host or commercial")
            country = self._screen(form)
            screened_at = now
            if limits["max_connections"] is None:
                limits["max_connections"] = USE_CONNECTIONS[use]
            if use == "commercial":
                free_until = plans_free_until(now)
        key = new_key()
        return key, NewKey(key_hash=key_hash(key), label=label, email=email, name=name, port=port,
                           max_connections=limits["max_connections"] or DEFAULT_MAX_CONNECTIONS,
                           per_ip_connections=limits["per_ip_connections"],
                           max_session_seconds=limits["max_session_seconds"],
                           connects_per_ip_per_hour=limits["connects_per_ip_per_hour"], demo=demo,
                           terms_version=TERMS_VERSION, use_kind=use, free_until=free_until, country=country,
                           screened_at=screened_at)

    def _screen(self, form: dict) -> str:
        """The country and the OFAC search every key needs (aiswire/plans.py): the country, or FormError."""
        country = str(form.get("country", "")).strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise FormError("Country: the holder's two-letter country code")
        if country in REFUSED_COUNTRIES:
            self.log("key_refused", reason="country")
            raise FormError(f"Refused: no key goes to {REFUSED_COUNTRIES[country]} (terms, the sanctions line)")
        if str(form.get("screened", "")) != "1":
            raise FormError("Search the name and company on OFAC's Sanctions List Search first, then tick the box")
        return country

    async def key_issue(self, request: web.Request) -> web.Response:
        nonce, form = await self._guard(request, post=True)
        try:
            key, new = self._new_key_from(form)
        except FormError as exc:
            return await self._keys(nonce, str(exc), status=400)
        key_id = await self.db.key_issue(new)
        self.log("key_issued", key=key_id, demo=new.demo, use=new.use_kind)
        paid = ""
        if new.use_kind == "commercial":
            took = await self.db.subscriptions_link_email(key_id, new.email) if new.email else 0
            if took:
                self.hooks.key_changed(key_id)
            links = self.links.for_key(key_id)
            paid = (f'<p>Commercial: free until <strong>{when(new.free_until)}</strong>, then a '
                    f'plan or it lapses.'
                    + (f' It took {took} subscription(s) already bought with {esc(new.email)}: it is paid now.' if took
                       else '') + '</p>'
                    + ("<ul>" + "".join(f'<li>{esc(PLANS[s].name)} (${PLANS[s].usd_month}/month): '
                                        f'<code>{esc(u)}</code></li>' for s, u in links.items()) + "</ul>"
                       if links else '<p class="err">No checkout links yet (STRIPE_API_KEY unset): the keys list '
                                     'shows them once it is set.</p>')
                    + (f'<p>Manage or cancel: <code>{esc(self.links.portal)}</code></p>' if self.links.portal else ''))
        body = (f'<p>Key for <strong>{esc(new.label)}</strong>{" (the demo key)" if new.demo else ""}. '
                f'Copy it now: it is shown this once and cannot be shown again. Only its SHA-256 is stored.</p>'
                f'<code class="once">{esc(key)}</code>'
                f'<p>Connections {new.max_connections}; per address {limit(new.per_ip_connections)}; session seconds '
                f'{limit(new.max_session_seconds)}; new connections per address per hour '
                f'{limit(new.connects_per_ip_per_hour)}.</p>'
                f'<p>It connects to <code>wss://{esc(request.host)}/v0/stream</code> exactly as an AISStream key '
                f'does.</p><p>Issued under the terms, version {esc(TERMS_VERSION)}, recorded with the key. Send this '
                f'notice with it:</p><p class="notice">{esc(INTERIM_NOTICE)}</p>{paid}'
                f'<p><a href="/admin/keys">Back to keys</a></p>')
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
                f'<button class="danger">Revoke this key</button> <a href="/admin/keys">Cancel</a></form>')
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
        online = 0
        for s in stations:
            ok = s.accepted is not None and s.accepted.stream_use
            stream = (switch(s, "stream_on", False, "Stream off") if s.stream_on else
                      switch(s, "stream_on", True, "Stream on") if ok else
                      '<p class="note">Record an acceptance with the stream use first.</p>')
            a = s.accepted
            accepted = ("None recorded" if a is None else
                        f'{"Stream use ticked" if a.stream_use else "Stream use not ticked"}<br>'
                        f'{"Range ticked" if a.range_shown else "Range not ticked: none shown"}<br>version '
                        f'{esc(a.terms_version)}, {when(a.accepted_at)}<br>{esc(a.accepted_by)}')
            active = (switch(s, "active", False, "Turn the station off") if s.active else
                      switch(s, "active", True, "Turn the station on"))
            point = (f'<form method="post" action="/admin/stations/{esc(s.id)}/point"><input type="hidden" '
                     f'name="csrf" value="{csrf}"><input type="text" name="lat" inputmode="decimal" size="9" '
                     f'placeholder="32.7765" aria-label="Latitude" value="{"" if s.lat is None else s.lat}">'
                     f'<input type="text" name="lon" inputmode="decimal" size="9" placeholder="-79.9311" '
                     f'aria-label="Longitude" value="{"" if s.lon is None else s.lon}"><button>Set</button></form>')
            heard = s.active and s.last_post_at is not None and self.clock() - s.last_post_at.timestamp() < ONLINE_S
            online += heard
            rows.append(f'<tr class="{"" if s.active else "off"}"><td><strong>{esc(s.name)}</strong><br>'
                        f'<span class="state{" on" if heard else ""}">{"Online" if heard else "Not heard"}</span></td>'
                        f'<td>{esc(s.area)}</td>'
                        f'<td>{"on" if s.active else "off"}{active}</td>'
                        f'<td>{("streaming" if s.streaming else "on, not streaming") if s.stream_on else "off"}'
                        f'{stream}</td><td>{accepted}</td><td>{when(s.last_post_at)}</td>'
                        f'<td>{s.minutes_24h} of 1440 minutes, {s.messages_24h} messages</td>'
                        f'<td>{when(s.created_at)}</td><td>{point}</td></tr>')
        body = (f'{f"<p class=err>{esc(error)}</p>" if error else ""}'
                f'{figs([("Stations", len(stations)), ("Online now", online), ("Streaming", sum(1 for s in stations if s.streaming)), ("Messages, 24 h", sum(s.messages_24h for s in stations))])}'
                f'<form method="post" action="/admin/stations"><fieldset><legend>Add a station</legend>'
                f'<input type="hidden" name="csrf" value="{csrf}"><div class="fields">'
                f'<label>Public name <input type="text" name="name" maxlength="{MAX_NAME}" required></label>'
                f'<label>Area <input type="text" name="area" maxlength="{MAX_AREA}" '
                f'placeholder="Charleston Harbor"></label></div><button>Add the station</button>'
                f'<p class="note">The public name is what subscribers see in MetaData.Station. The station\'s token '
                f'is shown once, on the next page, with its AIS-catcher line. A new station starts with the stream '
                f'off.</p></fieldset></form>'
                + f'<form method="post" action="/admin/acceptances"><fieldset><legend>Record a host\'s acceptance'
                f'</legend><input type="hidden" name="csrf" value="{csrf}"><div class="fields">'
                f'<label>Station <select name="station" required><option value=""></option>'
                + "".join(f'<option value="{esc(s.id)}">{esc(s.name)}</option>' for s in stations) +
                f'</select></label>'
                f'<label>Host\'s name <input type="text" name="accepted_by" maxlength="{MAX_PERSON}" required></label>'
                f'<label>Host\'s email <input type="email" name="email" maxlength="254"></label>'
                f'<label>Accepted at (Eastern) <input type="datetime-local" name="accepted_at" required></label>'
                f'<label>Licence version <input type="text" name="terms_version" maxlength="20" '
                f'value="{esc(HOST_LICENCE_VERSION)}" required></label>'
                f'<label>The stream use <select name="stream_use" required><option value=""></option>'
                f'<option value="yes">Ticked</option><option value="no">Not ticked</option></select></label>'
                f'<label>Range on the station page <select name="range_shown" required><option value=""></option>'
                f'<option value="yes">Ticked</option><option value="no">Not ticked</option></select></label></div>'
                f'<button>Record it</button><p class="note">A new host\'s acceptance is recorded from their '
                f'application, on <a href="/admin/hosts">Hosts</a>. Use this for a change a host asks for in writing '
                f'(a tick switched off or on): its time, the version and the ticks. Each record is kept; the latest '
                f'counts. A station\'s messages enter the stream only while its stream is on and its latest record has the '
                f'stream use ticked, and its page shows range only while that record has range ticked, even with '
                f'its point set. A switch off is recorded the same way, as not ticked.</p></fieldset></form>'
                + table('<th>Name</th><th>Area</th><th>Station</th><th>Stream</th><th>Acceptance</th><th>Last post</th>'
                        '<th>Heard, last 24 h</th><th>Added</th><th>Point (private)</th>', "".join(rows),
                        "No stations yet.") +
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
                f'<p>Record the host\'s acceptance with the stream use ticked, then turn its stream on, on the Stations '
                f'page.</p>'
                f'<p><a href="/admin/stations">Back to stations</a></p>')
        return self._page("Station added", body, nonce)

    async def station_set(self, request: web.Request) -> web.Response:
        nonce, form = await self._guard(request, post=True)
        station_id = self._uuid(request)
        active = {"on": True, "off": False}.get(str(form.get("active", "")))
        stream_on = {"on": True, "off": False}.get(str(form.get("stream_on", "")))
        if active is None and stream_on is None:
            return await self._stations(nonce, "Nothing to change.", 400)
        if stream_on:
            match = [s for s in await self.db.stations_list() if s.id == station_id]
            if match and not (match[0].accepted is not None and match[0].accepted.stream_use):
                return await self._stations(
                    nonce, "Record the host's acceptance with the stream use ticked first.", 400)
        if not await self.db.station_set(station_id, active=active, stream_on=stream_on):
            raise web.HTTPNotFound(text="No such station.", headers=SECURITY_HEADERS)
        self.log("station_changed", station=station_id, active=active, stream_on=stream_on)
        await self.hooks.stations_changed()
        return redirect("/admin/stations")

    async def station_accept(self, request: web.Request) -> web.Response:
        nonce, form = await self._guard(request, post=True)
        try:
            station_id = str(uuid.UUID(str(form.get("station", ""))))
        except ValueError:
            return await self._stations(nonce, "Acceptance: choose the station.", 400)
        by = " ".join(str(form.get("accepted_by", "")).split())
        if not 1 <= len(by) <= MAX_PERSON:
            return await self._stations(nonce, f"Acceptance: the host's name, 1 to {MAX_PERSON} characters.", 400)
        email = str(form.get("email", "")).strip().lower() or None
        if email is not None and (len(email) > 254 or not EMAIL.match(email)):
            return await self._stations(nonce, "Acceptance: the email is not an address (or leave it blank).", 400)
        version = str(form.get("terms_version", "")).strip()
        if not 1 <= len(version) <= 20:
            return await self._stations(nonce, "Acceptance: the licence version, as the host's record shows it.", 400)
        use = {"yes": True, "no": False}.get(str(form.get("stream_use", "")))
        if use is None:
            return await self._stations(nonce, "Acceptance: say whether the stream use was ticked.", 400)
        shown = {"yes": True, "no": False}.get(str(form.get("range_shown", "")))
        if shown is None:
            return await self._stations(nonce, "Acceptance: say whether range was ticked.", 400)
        from zoneinfo import ZoneInfo
        try:
            at = datetime.fromisoformat(str(form.get("accepted_at", ""))).replace(tzinfo=ZoneInfo("America/New_York"))
        except ValueError:
            return await self._stations(nonce, "Acceptance: the date and time the host accepted.", 400)
        if at.year < 2026:   # before AISWire (and a year-1 date can't even be turned into a timestamp)
            return await self._stations(nonce, "Acceptance: a date from 2026 on.", 400)
        if at.timestamp() > self.clock() + 300:
            return await self._stations(nonce, "Acceptance: that time is in the future.", 400)
        if not await self.db.station_accept(station_id, accepted_at=at, accepted_by=by, email=email,
                                            terms_version=version, stream_use=use, range_shown=shown):
            raise web.HTTPNotFound(text="No such station.", headers=SECURITY_HEADERS)
        self.log("station_acceptance", station=station_id, stream_use=use, range_shown=shown, version=version)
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

    # -- hosts: applications from aiswire.com/host --------------------------------------------------------------------
    async def hosts_page(self, request: web.Request) -> web.Response:
        nonce, _ = await self._guard(request, post=False)
        return await self._hosts(nonce)

    async def _hosts(self, nonce: str, error: str = "", status: int = 200) -> web.Response:
        csrf = esc(self._csrf(nonce))
        apps = await self.db.host_applications()
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        rows = []
        for h in apps:
            if h.station is None:
                action = (f'<form method="post" action="/admin/hosts/{h.id}" class="row"><input type="hidden" '
                          f'name="csrf" value="{csrf}"><label>Public name <input type="text" name="name" '
                          f'maxlength="{MAX_NAME}" value="{esc(h.station_name or "")}" required></label><label>Area '
                          f'<input type="text" name="area" maxlength="{MAX_AREA}" value="{esc(h.harbor)}"></label>'
                          f'<label>Country <input type="text" name="country" maxlength="2" size="3" '
                          f'pattern="[A-Za-z]{{2}}" value="US" required></label>'
                          f'<label class="check"><input type="checkbox" name="screened" value="1" required> I searched '
                          f'the name on <a href="{OFAC_SEARCH}" target="_blank" rel="noopener">OFAC\'s Sanctions List '
                          f'Search</a>: no match</label><button>Approve and send the welcome</button></form>')
            else:
                i = h.invite
                if i is None:
                    state = "No welcome link (approved before links)."
                elif i.used_at is not None:
                    state = f"Line and key revealed {when(i.used_at)}."
                elif i.expires_at <= now:
                    state = f"Welcome link expired {when(i.expires_at)}, unused."
                else:
                    state = f"Welcome link sent {when(i.created_at)}, unused, until {when(i.expires_at)}."
                resend = ""
                if i is not None and i.used_at is None:
                    resend = (f'<form method="post" action="/admin/hosts/{h.id}/link" class="row"><input '
                              f'type="hidden" name="csrf" value="{csrf}"><button>Send a new link</button></form>')
                action = f'Approved: <strong>{esc(h.station)}</strong>. {esc(state)}{resend}'
            rows.append(f'<tr><td><strong>{esc(h.name)}</strong><br>{esc(h.email)}</td>'
                        f'<td>{esc(h.station_name or "(none given)")}<br>{esc(h.harbor)}, {esc(h.town)}</td>'
                        f'<td>{esc(h.location or "")}</td><td>{esc(h.equipment or "")}</td>'
                        f'<td>version {esc(h.terms_version)}<br>Stream use ticked<br>'
                        f'{"Range ticked" if h.range_shown else "Range not ticked"}</td>'
                        f'<td>{when(h.created_at)}</td></tr>'
                        f'<tr class="action"><td colspan="6">{action}</td></tr>')
        waiting = sum(1 for h in apps if h.station is None)
        mail = ("The welcome goes by email through Resend." if self.mailer is not None else
                "RESEND_API_KEY is unset: the welcome link is shown here once, to send by hand.")
        body = (f'{f"<p class=err>{esc(error)}</p>" if error else ""}'
                + figs([("Applications", len(apps)), ("Waiting", waiting)])
                + '<p class="note">From the sign-up at aiswire.com/host, newest first. Approve adds the station '
                  '(stream off), records the host\'s acceptance from the application itself (its time, version and '
                  'ticks) and sends the host a welcome with a link: it shows the station\'s AIS-catcher line and the '
                  f'host\'s Host key once, for {hosts.LINK_DAYS} days. Nothing secret is emailed or stored. '
                  f'{mail} Where the antenna is stays private: use it for the station\'s point, on Stations, only '
                  'when range is ticked.</p>'
                + table('<th>Host</th><th>Station</th><th>Antenna (private)</th><th>Equipment</th>'
                        '<th>Accepted</th><th>Applied</th>', "".join(rows),
                        "No applications yet. Hosts apply at aiswire.com/host."))
        return self._page("Hosts", body, nonce, status)

    async def _application(self, request: web.Request):
        try:
            app_id = int(request.match_info["id"])
        except ValueError:
            raise web.HTTPNotFound(text="No such application.", headers=SECURITY_HEADERS) from None
        match = [h for h in await self.db.host_applications() if h.id == app_id]
        if not match:
            raise web.HTTPNotFound(text="No such application.", headers=SECURITY_HEADERS)
        return match[0]

    async def _send_link(self, h, station: str, area: str, station_id: str, country: str,
                         screened_at: datetime) -> str:
        """A new welcome link for the application (ending any unused one), emailed when Resend is set up: the HTML
        that says what happened. The link itself is shown only when the email couldn't go."""
        token = hosts.new_link()
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        expires = now + timedelta(days=hosts.LINK_DAYS)
        invite_id = await self.db.host_invite_add(h.id, station_id, hosts.link_hash(token), country=country,
                                                  screened_at=screened_at, expires_at=expires)
        email = hosts.welcome_email(to=h.email, name=h.name, station=station, area=area, token=token,
                                    expires_at=expires)
        reason = "RESEND_API_KEY is unset"
        if self.mailer is not None:
            try:
                await self.mailer(email, f"host-invite-{invite_id}")
            except hosts.MailError as exc:
                reason = str(exc)
            else:
                self.log("host_link_sent", application=h.id, invite=invite_id, mailed=True)
                return (f'<p>Welcome email sent to <strong>{esc(h.email)}</strong>. Its link shows the station\'s '
                        f'line and the host\'s Host key once, until {esc(hosts.day(expires))}. Nothing secret was '
                        f'emailed or stored.</p>')
        self.log("host_link_sent", application=h.id, invite=invite_id, mailed=False)
        return (f'<p class="err">No email sent: {esc(reason)}.</p><p>Send this link to <strong>{esc(h.email)}'
                f'</strong> yourself, from support@aiswire.com. It is shown this once, works once, and runs out on '
                f'{esc(hosts.day(expires))}:</p><code class="once">{esc(hosts.welcome_url(token))}</code>')

    async def host_approve(self, request: web.Request) -> web.Response:
        """Add the station, record the acceptance from the application and send the welcome link, in one step."""
        nonce, form = await self._guard(request, post=True)
        h = await self._application(request)
        if h.station is not None:
            return await self._hosts(nonce, f"Already approved, as {h.station}.", 400)
        name = " ".join(str(form.get("name", "")).split())
        area = " ".join(str(form.get("area", "")).split())
        if not 1 <= len(name) <= MAX_NAME:
            return await self._hosts(nonce, f"Public name: 1 to {MAX_NAME} characters", 400)
        if len(area) > MAX_AREA:
            return await self._hosts(nonce, f"Area: at most {MAX_AREA} characters", 400)
        try:
            country = self._screen(form)
        except FormError as exc:
            return await self._hosts(nonce, str(exc), 400)
        # A token nobody is shown: the station can't post until its host uses the welcome link, which sets its own.
        unseen = token_hash(STATION_TOKEN_PREFIX + secrets.token_urlsafe(32))
        try:
            station_id = await self.db.station_add(name, area, unseen)
        except DuplicateName:
            return await self._hosts(nonce, "A station already has that public name.", 400)
        await self.db.station_accept(station_id, accepted_at=h.created_at, accepted_by=h.name, email=h.email,
                                     terms_version=h.terms_version, stream_use=h.stream_use,
                                     range_shown=h.range_shown, application_id=h.id)
        self.log("host_approved", application=h.id, station=station_id, range_shown=h.range_shown,
                 version=h.terms_version)
        await self.hooks.stations_changed()
        sent = await self._send_link(h, name, area, station_id, country,
                                     datetime.fromtimestamp(self.clock(), timezone.utc))
        body = (f'<p>Station <strong>{esc(name)}</strong>{f" ({esc(area)})" if area else ""} added for '
                f'{esc(h.name)}, stream off, with their acceptance recorded (version {esc(h.terms_version)}, '
                f'{"range ticked" if h.range_shown else "range not ticked"}).</p>{sent}'
                f'<p>Next: once the station is heard (Last post, on Stations), turn its stream on.</p>'
                f'<p><a href="/admin/hosts">Back to hosts</a></p>')
        return self._page("Host approved", body, nonce)

    async def host_link(self, request: web.Request) -> web.Response:
        """A new welcome link for an approved host whose link is unused (lost, or run out): the old one stops."""
        nonce, _ = await self._guard(request, post=True)
        h = await self._application(request)
        i = h.invite
        if h.station is None or h.station_id is None or i is None:
            return await self._hosts(nonce, "Approve the application first.", 400)
        if i.used_at is not None:
            return await self._hosts(nonce, f"{h.station}'s link was used {when(i.used_at)}: its line and key are out. "
                                            "If the host didn't open it, revoke the key on Keys and turn the "
                                            "station off.", 400)
        area = next((s.area for s in await self.db.stations_list() if s.id == h.station_id), "")
        sent = await self._send_link(h, h.station, area, h.station_id, i.country, i.screened_at)
        body = (f'<p>A new welcome link for <strong>{esc(h.station)}</strong>; the earlier one no longer works.</p>'
                f'{sent}<p><a href="/admin/hosts">Back to hosts</a></p>')
        return self._page("New link sent", body, nonce)

    # -- the waitlist: key requests from aiswire.com/key, approved here ------------------------------------------------
    async def waitlist_page(self, request: web.Request) -> web.Response:
        nonce, _ = await self._guard(request, post=False)
        return await self._waitlist(nonce)

    async def _screened(self, r) -> Screen:
        """The server's check of a request against OFAC's lists; "unavailable" when it can't make one."""
        if self.screener is None or not r.name:
            return Screen("unavailable")
        return await self.screener.check(r.name, r.project or "")

    @staticmethod
    def _screen_html(sc: Screen) -> str:
        search = f'<a href="{OFAC_SEARCH}" target="_blank" rel="noopener">OFAC\'s Sanctions List Search</a>'
        tick = ('<label class="check"><input type="checkbox" name="screened" value="1" required> I searched the name '
                f'and the company on {search}: no match</label>')
        if sc.state == "clear":
            return f'<p class="note">Sanctions check: <strong>no match</strong> on OFAC\'s lists of {esc(sc.published)}.</p>'
        if sc.state == "near":
            hits = "".join(f'<li>{esc(h.name)} ({"person" if h.person else "organization"}, {esc(h.program)}'
                           f'{f", alias of {esc(h.alias_of)}" if h.alias_of else ""}): {h.score}</li>' for h in sc.hits)
            return (f'<p class="err">Sanctions check: near a name on OFAC\'s lists of {esc(sc.published)}. Look before '
                    f'you approve.</p><ul>{hits}</ul>{tick}')
        why = ("this name is one word or not in Latin letters, so the server can't clear it" if sc.state == "manual" else
               "the server has no fresh copy of OFAC's lists right now")
        return f'<p class="note">Sanctions check: {why}.</p>{tick}'

    async def _waitlist(self, nonce: str, error: str = "", status: int = 200) -> web.Response:
        csrf = esc(self._csrf(nonce))
        rows, keys = await asyncio.gather(self.db.waitlist(), self.db.keys_list())
        by_hand = {k.email for k in keys if k.email and k.revoked_at is None}
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        out, waiting = [], 0
        for r in rows:
            i = r.invite
            if i is not None:
                if i.used_at is not None:
                    state = f"Key shown {when(i.used_at)}."
                elif i.expires_at <= now:
                    state = f"Link expired {when(i.expires_at)}, unused."
                else:
                    state = f"Link sent {when(i.created_at)}, unused, until {when(i.expires_at)}."
                again = ("" if i.used_at is not None else
                         f'<form method="post" action="/admin/waitlist/{esc(r.id)}/link" class="row"><input type="hidden" '
                         f'name="csrf" value="{csrf}"><button>Send a new link</button></form>')
                action = (f"Approved: <strong>{esc(i.use_kind)}</strong>, {esc(i.country)}. {esc(state)} "
                          f'<span class="note">{esc(i.screen_note)}</span>{again}')
            elif r.email in by_hand:
                action = "A key was issued to this address by hand: see Keys."
            elif r.country in REFUSED_COUNTRIES:
                action = f"Refused: no key goes to {esc(REFUSED_COUNTRIES[r.country])} (terms, the sanctions line)."
            elif not r.name:
                action = "No name was given: issue it by hand on Keys."
            else:
                waiting += 1
                options = "".join(f'<option value="{u}"{" selected" if r.plan == u else ""}>{u}</option>'
                                  for u in ("personal", "commercial"))
                blank = "" if r.plan in ("personal", "commercial") else '<option value="" selected>choose</option>'
                earlier = "".join(f"<li>{esc(x)}</li>" for x in asked_before(r, rows, keys))
                before = f'<p class="before"><strong>Asked before?</strong></p><ul>{earlier}</ul>' if earlier else ""
                region = f'<p class="err">{esc(REFUSED_REGIONS_NOTE)} Ask before approving.</p>' if r.country == "UA" else ""
                action = (f'<form class="approve" method="post" action="/admin/waitlist/{esc(r.id)}"><input type="hidden" name="csrf" '
                          f'value="{csrf}">{before}{self._screen_html(await self._screened(r))}{region}<div class="row">'
                          f'<label>Use <select name="use_kind" required>{blank}{options}</select></label>'
                          f'<label>Country <input type="text" name="country" maxlength="2" size="3" '
                          f'pattern="[A-Za-z]{{2}}" value="{esc(r.country or "")}" required></label>'
                          f'<button>Approve and send the key link</button></div></form>')
            saved = f'<span class="note">Saved {when(r.noted_at)}</span>' if r.note else ""
            action += (f'<form method="post" action="/admin/waitlist/{esc(r.id)}/note"><input type="hidden" name="csrf" '
                       f'value="{csrf}"><textarea name="note" rows="2" maxlength="{NOTE_MAX}" aria-label="Your note on '
                       f'this request" placeholder="Your note: what you wrote, what you promised">{esc(r.note or "")}'
                       f'</textarea><button>Save note</button>{saved}</form>')
            out.append(f'<tr><td><strong>{esc(r.name or "(no name)")}</strong><br>{esc(r.email)}</td><td>{esc(r.port)}</td>'
                       f'<td>{esc(r.country or "not asked")}</td><td>{esc(r.plan)}</td><td>{esc(r.project or "")}</td>'
                       f'<td>{"yes" if r.can_host else "no"}</td><td>{when(r.created_at)}</td></tr>'
                       f'<tr class="action"><td colspan="7">{action}</td></tr>')
        mail = ("" if self.mailer is not None else
                " RESEND_API_KEY is unset: the link is shown here once, to send by hand.")
        body = (f'{f"<p class=err>{esc(error)}</p>" if error else ""}'
                + figs([("Requests", len(rows)), ("Waiting", waiting), ("Willing to host", sum(r.can_host for r in rows))])
                + '<p class="note">From aiswire.com/key, newest first. Approve emails the person a link that shows their '
                  f'key once, for {hosts.LINK_DAYS} days. The key is made when they open it; nothing secret is emailed or '
                  f'stored.{mail} A website or project that looks like a business on a request marked personal: ask '
                  'before approving. A port with no station: they will see no ships, so write first. '
                  'Notes are only seen here; an empty one is removed.</p>'
                + table('<th>Who</th><th>Port or area</th><th>Country</th><th>Asked for</th><th>Website or project</th>'
                        '<th>Could host</th><th>Asked</th>', "".join(out),
                        "Nobody yet. Key requests come from aiswire.com/key."))
        return self._page("Waitlist", body, nonce, status)

    async def _request(self, request: web.Request):
        rid = self._uuid(request)
        match = [r for r in await self.db.waitlist() if r.id == rid]
        if not match:
            raise web.HTTPNotFound(text="No such request.", headers=SECURITY_HEADERS)
        return match[0]

    async def _send_key_link(self, r, use: str, country: str, screened_at: datetime, note: str) -> str:
        """A new link for the request (ending any unused one), emailed when Resend is set up: the HTML that says what
        happened. The link itself is shown only when the email couldn't go."""
        token = key_invites.new_link()
        expires = datetime.fromtimestamp(self.clock(), timezone.utc) + timedelta(days=hosts.LINK_DAYS)
        invite_id = await self.db.key_invite_add(r.id, hosts.link_hash(token), use_kind=use, country=country,
                                                 screened_at=screened_at, screen_note=note, expires_at=expires)
        reason = "RESEND_API_KEY is unset"
        if self.mailer is not None:
            try:
                await self.mailer(key_invites.key_email(to=r.email, name=r.name, use=use, token=token,
                                                        expires_at=expires, portal=self.links.portal),
                                  f"key-invite-{invite_id}")
            except hosts.MailError as exc:
                reason = str(exc)
            else:
                self.log("key_link_sent", invite=invite_id, use=use, mailed=True)
                return (f'<p>Email sent to <strong>{esc(r.email)}</strong>. Its link shows their {esc(use)} key once, until '
                        f'{esc(hosts.day(expires))}. Nothing secret was emailed or stored.</p>')
        self.log("key_link_sent", invite=invite_id, use=use, mailed=False)
        return (f'<p class="err">No email sent: {esc(reason)}.</p><p>Send this link to <strong>{esc(r.email)}</strong> '
                f'yourself, from support@aiswire.com. It is shown this once, works once, and runs out on '
                f'{esc(hosts.day(expires))}:</p><code class="once">{esc(key_invites.welcome_url(token))}</code>')

    async def request_approve(self, request: web.Request) -> web.Response:
        """Record the approval and send the link, in one step. The check is made again here, not taken from the page."""
        nonce, form = await self._guard(request, post=True)
        r = await self._request(request)
        if r.invite is not None:
            return await self._waitlist(nonce, "Already approved.", 400)
        if not r.name:
            return await self._waitlist(nonce, "No name was given: issue it by hand on Keys.", 400)
        use = str(form.get("use_kind", ""))
        if use not in ("personal", "commercial"):
            return await self._waitlist(nonce, "Use: personal or commercial.", 400)
        sc = await self._screened(r)
        try:
            country = self._screen({**form, "screened": "1"} if sc.clear else form)
        except FormError as exc:
            return await self._waitlist(nonce, str(exc), 400)
        self.log("key_approved", use=use, check=sc.state)
        sent = await self._send_key_link(r, use, country, datetime.fromtimestamp(self.clock(), timezone.utc), sc.note())
        return self._page("Request approved", f'<p>Approved for <strong>{esc(r.name)}</strong>: {esc(use)}, '
                          f'{esc(country)}. {esc(sc.note())}</p>{sent}<p><a href="/admin/waitlist">Back to the waitlist'
                          '</a></p>', nonce)

    async def request_note(self, request: web.Request) -> web.Response:
        """Save the operator's note on a request (empty: remove it). Nobody is emailed."""
        nonce, form = await self._guard(request, post=True)
        r = await self._request(request)
        note = str(form.get("note", "")).replace("\r\n", "\n").replace("\x00", "").strip()
        if len(note) > NOTE_MAX:
            return await self._waitlist(nonce, f"Note: at most {NOTE_MAX} characters.", 400)
        await self.db.waitlist_note(r.id, note or None, datetime.fromtimestamp(self.clock(), timezone.utc))
        raise web.HTTPSeeOther("/admin/waitlist", headers=SECURITY_HEADERS)

    async def request_link(self, request: web.Request) -> web.Response:
        """A new link for an approved request whose link is unused (lost, or run out): the old one stops."""
        nonce, _ = await self._guard(request, post=True)
        r = await self._request(request)
        i = r.invite
        if i is None:
            return await self._waitlist(nonce, "Approve the request first.", 400)
        if i.used_at is not None:
            return await self._waitlist(nonce, f"That link was used {when(i.used_at)}: the key is out. If they didn't open "
                                               "it, revoke the key on Keys.", 400)
        sent = await self._send_key_link(r, i.use_kind, i.country, i.screened_at, i.screen_note)
        return self._page("New link sent", f'<p>A new link for <strong>{esc(r.name)}</strong>; the earlier one no longer '
                          f'works.</p>{sent}<p><a href="/admin/waitlist">Back to the waitlist</a></p>', nonce)
