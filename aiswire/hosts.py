# SPDX-License-Identifier: AGPL-3.0-or-later
"""The host's welcome: an email with a link, never a secret (docs/STATIONS.md, "Hosts").

Approving an application on /admin adds the station and emails the host a welcome whose button opens
aiswire.com/host/welcome#<link token>. That page shows nothing until the host presses its button; then it sends the
token to POST /v1/host/reveal, which gives the station a new token, issues the host's free Host key and marks the link
used, in one transaction, and answers with the station's AIS-catcher line and the key, once. Nothing secret is stored
or sent by email: only the link's SHA-256 is kept, and the link works once, for LINK_DAYS days. /admin can send a new
one while the old is unused; a new link ends the old.

Why this shape (the research of Dec 21, 2026): Stripe and OpenAI show a secret key once and never email it; OWASP's
Forgot Password cheat sheet says no secret in email and single-use, expiring tokens; link scanners in mail systems
open links, so using the link takes a press of the button (a POST), not the opening of the page. The token rides in
the URL's fragment, which browsers never send to a server, so it stays out of request logs and Referer headers.

The email goes through Resend (https://resend.com/docs/api-reference/emails/send-email) when RESEND_API_KEY is set,
from AISWIRE_MAIL_FROM (AISWire <support@aiswire.com> by default), replies to support@aiswire.com. Without the key,
/admin shows the link once to send by hand. The logo is a hosted PNG (aiswire.com/email/logo.png): mail clients don't
show SVG, and attached images show unreliably.
"""
from __future__ import annotations

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from typing import Awaitable, Callable, Mapping

LINK_PREFIX = "hw_"
LINK_RE = re.compile(r"^hw_[A-Za-z0-9_-]{43}$")
LINK_DAYS = 7
REVEAL_PATH = "/v1/host/reveal"
SITE = "https://aiswire.com"                 # fixed, never from a request's Host header (OWASP: no host injection)
WELCOME_PATH = "/host/welcome"
LOGO_URL = f"{SITE}/email/logo.png"
SUPPORT = "support@aiswire.com"
PER_MINUTE = 10                              # reveal requests per client address per minute
ORIGINS = ("https://aiswire.com", "https://www.aiswire.com")

ENV_RESEND_KEY = "RESEND_API_KEY"
ENV_MAIL_FROM = "AISWIRE_MAIL_FROM"
DEFAULT_FROM = f"AISWire <{SUPPORT}>"
RESEND_URL = "https://api.resend.com/emails"


def new_link() -> str:
    """A welcome link's token: hw_ and 32 random bytes, base64url (43 characters)."""
    return LINK_PREFIX + base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")


def link_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def welcome_url(token: str) -> str:
    return f"{SITE}{WELCOME_PATH}#{token}"


def cors(origin: str | None, preflight: bool = False) -> dict[str, str]:
    """An allowed origin is named back; any other gets none, so its page can't read the answer."""
    h = {"Vary": "Origin", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    if origin in ORIGINS:
        h["Access-Control-Allow-Origin"] = origin
        if preflight:
            h.update({"Access-Control-Allow-Methods": "POST", "Access-Control-Allow-Headers": "Content-Type",
                      "Access-Control-Max-Age": "600"})
    return h


def day(t: datetime) -> str:
    """December 28, 2026 (UTC): the date a link runs out, in words."""
    t = t.astimezone(timezone.utc)
    return f"{t:%B} {t.day}, {t.year}"


# -- the email ---------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    html: str
    text: str


TAGLINE = "Live AIS from real harbor stations, over one websocket"
SUBJECT = "Your AISWire station is approved"
NIGHT, PAPER, INK, QUIET, RULE, BUTTON = "#07111c", "#f8f5f0", "#121c26", "#3b434d", "#e6e1d6", "#005776"
FONT = "'Helvetica Neue', Helvetica, Arial, sans-serif"
MONO = "Menlo, Consolas, 'Courier New', monospace"


def signature_text() -> list[str]:
    """How every email is signed: by AISWire, not by a person (Luis, Dec 22, 2026)."""
    return ["Regards,", "AISWire", "", "--", "AISWire", TAGLINE, f"aiswire.com | {SUPPORT}",
            "IberiaTech Solutions LLC, Charleston, SC"]


def signature_html() -> str:
    a = f'style="color:{BUTTON};"'
    return f"""<tr><td style="padding:8px 32px 28px;">
<p style="margin:0 0 14px;font:16px/1.55 {FONT};color:{INK};">Regards,</p>
<p style="margin:0;font:700 16px/1.5 {FONT};color:{INK};">AISWire</p>
<p style="margin:0;font:14px/1.6 {FONT};color:{QUIET};">{TAGLINE}<br>
<a href="{SITE}" {a}>aiswire.com</a> &nbsp;|&nbsp; <a href="mailto:{SUPPORT}" {a}>{SUPPORT}</a><br>
IberiaTech Solutions LLC, Charleston, SC</p>
</td></tr>"""


def email_html(*, title: str, preview: str, heading: str, body: str, why: str) -> str:
    """The frame of an email to a customer: the logo, the heading, the body, the signature, and why they got it. `body`
    and `why` are HTML, already escaped."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{escape(title)}</title>
</head>
<body style="margin:0;padding:0;background:{PAPER};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{escape(preview)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{PAPER};">
<tr><td align="center" style="padding:32px 16px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;background:#ffffff;border:1px solid {RULE};border-radius:6px;">
<tr><td style="background:{NIGHT};padding:22px 32px;border-radius:6px 6px 0 0;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
<td style="padding:0 12px 0 0;"><img src="{LOGO_URL}" width="36" height="36" alt="" style="display:block;border:0;"></td>
<td style="font:700 20px/1 {FONT};color:#f5f1e9;letter-spacing:0.01em;">AISWire</td>
</tr></table>
</td></tr>
<tr><td style="padding:36px 32px 12px;">
<h1 style="margin:0 0 20px;font:700 24px/1.25 {FONT};color:{INK};">{escape(heading)}</h1>
{body}
</td></tr>
{signature_html()}
<tr><td style="padding:18px 32px 24px;border-top:1px solid {RULE};">
<p style="margin:0;font:13px/1.5 {FONT};color:{QUIET};">{why}</p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""


def welcome_email(*, to: str, name: str, station: str, area: str, token: str, expires_at: datetime) -> Email:
    """The welcome: who it's for, the button, what happens next. It holds the link and nothing else secret."""
    url = welcome_url(token)
    first = name.split()[0] if name.split() else name
    where = f"{station} ({area})" if area else station
    until = day(expires_at)
    steps = [
        "Open the link and copy your station line and your key. Keep both private.",
        "Add the line to AIS-catcher, beside any other -H outputs you have, and restart it.",
        "When we hear your station, we turn its stream on, and its page goes live on aiswire.com.",
    ]
    text = "\n".join([
        f"Hi {first},",
        "",
        f"Your station {where} is approved. Welcome to AISWire.",
        "",
        "Your station's line for AIS-catcher and your free Host key are behind this link. They're shown once, so "
        "open it when you can copy them straight into AIS-catcher:",
        "",
        url,
        "",
        f"The link works once, until {until}. If it runs out, reply to this email and we'll send a new one.",
        "",
        "What happens next",
        *[f"{i}. {s}" for i, s in enumerate(steps, 1)],
        "",
        "Your Host key is free while your station is on watch, under the station host terms, version 1 "
        f"({SITE}/host/terms). Check it any time at {SITE}/key-status.",
        "",
        "Questions? Reply to this email.",
        "",
        *signature_text(),
        "",
        f"You're getting this because you applied to host an AISWire station at {SITE}/host. If that wasn't you, "
        "ignore it: nothing happens unless the link is used.",
    ]) + "\n"

    e = escape
    p = f'style="margin:0 0 16px;font:16px/1.55 {FONT};color:{INK};"'
    li = "".join(
        f'<tr><td valign="top" style="width:28px;padding:0 0 10px;font:600 15px/1.5 {FONT};color:{BUTTON};">{i}.</td>'
        f'<td style="padding:0 0 10px;font:15px/1.5 {FONT};color:{INK};">{e(s).replace("-H", f"<code style=\"font-family:{MONO};font-size:14px;\">-H</code>")}</td></tr>'
        for i, s in enumerate(steps, 1))
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{e(SUBJECT)}</title>
</head>
<body style="margin:0;padding:0;background:{PAPER};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">Open your link to get your station line and your Host key.</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{PAPER};">
<tr><td align="center" style="padding:32px 16px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;background:#ffffff;border:1px solid {RULE};border-radius:6px;">
<tr><td style="background:{NIGHT};padding:22px 32px;border-radius:6px 6px 0 0;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
<td style="padding:0 12px 0 0;"><img src="{LOGO_URL}" width="36" height="36" alt="" style="display:block;border:0;"></td>
<td style="font:700 20px/1 {FONT};color:#f5f1e9;letter-spacing:0.01em;">AISWire</td>
</tr></table>
</td></tr>
<tr><td style="padding:36px 32px 8px;">
<h1 style="margin:0 0 20px;font:700 24px/1.25 {FONT};color:{INK};">Your station is approved</h1>
<p {p}>Hi {e(first)},</p>
<p {p}>Your station <strong>{e(where)}</strong> is approved. Welcome to AISWire.</p>
<p {p}>Your station&#8217;s line for AIS-catcher and your free Host key are behind the button. They&#8217;re shown once, so open it when you can copy them straight into AIS-catcher.</p>
<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 20px;"><tr>
<td style="background:{BUTTON};border-radius:6px;"><a href="{e(url)}" style="display:inline-block;padding:14px 24px;font:600 16px/1 {FONT};color:#ffffff;text-decoration:none;">Get my station line and key</a></td>
</tr></table>
<p style="margin:0 0 28px;font:14px/1.5 {FONT};color:{QUIET};">The link works once, until {e(until)}. If it runs out, reply to this email and we&#8217;ll send a new one.</p>
<h2 style="margin:0 0 14px;font:700 17px/1.3 {FONT};color:{INK};">What happens next</h2>
<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 18px;">{li}</table>
<p {p}>Your Host key is free while your station is on watch, under the <a href="{SITE}/host/terms" style="color:{BUTTON};">station host terms</a>, version 1. Check it any time at <a href="{SITE}/key-status" style="color:{BUTTON};">aiswire.com/key-status</a>.</p>
<p {p}>Questions? Reply to this email.</p>
</td></tr>
{signature_html()}
<tr><td style="padding:20px 32px 28px;border-top:1px solid {RULE};">
<p style="margin:0;font:13px/1.5 {FONT};color:{QUIET};">You&#8217;re getting this because you applied to host an AISWire station at <a href="{SITE}/host" style="color:{QUIET};">aiswire.com/host</a>. If that wasn&#8217;t you, ignore it: nothing happens unless the link is used.</p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""
    return Email(to=to, subject=SUBJECT, html=html, text=text)


# -- sending -----------------------------------------------------------------------------------------------------------
class MailError(Exception):
    """The email wasn't sent; the message says why, never with a secret in it."""


Send = Callable[[Email, str], Awaitable[str]]   # (the email, an idempotency key) -> the provider's id for it


def resend(api_key: str, sender: str = DEFAULT_FROM, reply_to: str = SUPPORT, *, url: str = RESEND_URL,
           timeout_s: float = 15.0) -> Send:
    """Send through Resend's API. The key stays in this closure: never logged, never in an error."""
    async def send(email: Email, idempotency_key: str) -> str:
        import aiohttp
        body = {"from": sender, "to": [email.to], "subject": email.subject, "html": email.html, "text": email.text,
                "reply_to": reply_to}
        headers = {"Authorization": f"Bearer {api_key}", "Idempotency-Key": idempotency_key}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as s:
                async with s.post(url, json=body, headers=headers) as r:
                    data = await r.json(content_type=None)
                    if r.status != 200 or not isinstance(data, dict) or not data.get("id"):
                        msg = data.get("message") if isinstance(data, dict) else None
                        raise MailError(f"Resend answered {r.status}" + (f": {str(msg)[:200]}" if msg else ""))
                    return str(data["id"])
        except MailError:
            raise
        except Exception as exc:
            raise MailError(f"Resend unreachable ({type(exc).__name__})") from None
    return send


def mailer_from_env(env: Mapping[str, str]) -> Send | None:
    """Resend when RESEND_API_KEY is set (re_...), else None: /admin then shows the link to send by hand."""
    key = env.get(ENV_RESEND_KEY, "").strip()
    if not key:
        return None
    if not key.startswith("re_"):
        raise ValueError(f"{ENV_RESEND_KEY} must be a Resend API key (re_...)")
    sender = env.get(ENV_MAIL_FROM, "").strip() or DEFAULT_FROM
    if not re.fullmatch(r"[^<>]{1,60} <[^<>@\s]+@aiswire\.com>", sender):
        raise ValueError(f"{ENV_MAIL_FROM} must look like: AISWire <support@aiswire.com>")
    return resend(key, sender)
