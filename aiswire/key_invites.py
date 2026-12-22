# SPDX-License-Identifier: AGPL-3.0-or-later
"""An approved key request's email: a link that shows the key once, never the key (docs/KEYS.md, "Approving a request").

Approving a request on /admin's waitlist emails its sender a button that opens aiswire.com/key/welcome#<link token>.
That page shows nothing until its button is pressed; then it sends the token to POST /v1/key/reveal, which makes the
key, records it and marks the link used, in one transaction, and answers with the key, once. It is the hosts' welcome
(aiswire/hosts.py, which says why it has this shape) for keys: only the link's SHA-256 is kept, it works once, for
LINK_DAYS days, and a new one ends the old. A commercial key's free period starts when the link is used.
"""
from __future__ import annotations

import base64
import re
import secrets
from datetime import datetime
from html import escape as e

from .hosts import BUTTON, FONT, INK, LINK_DAYS, LOGO_URL, NIGHT, PAPER, QUIET, RULE, SITE, Email, day, signature_html, signature_text
from .plans import FIRST_CHARGE, FREE_DAYS, PLANS
from .terms import TERMS_VERSION

LINK_RE = re.compile(r"^kw_[A-Za-z0-9_-]{43}$")
REVEAL_PATH = "/v1/key/reveal"
WELCOME_PATH = "/key/welcome"
SUBJECT = "Your AISWire key is ready"


def new_link() -> str:
    """A key link's token: kw_ and 32 random bytes, base64url (43 characters)."""
    return "kw_" + base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")


def welcome_url(token: str) -> str:
    return f"{SITE}{WELCOME_PATH}#{token}"


def key_email(*, to: str, name: str, use: str, token: str, expires_at: datetime, portal: str = "") -> Email:
    """The email for one approved request, signed by AISWire. The commercial one says the price, the renewal and how to
    cancel before anyone subscribes."""
    url, until = welcome_url(token), day(expires_at)
    first = name.split()[0] if name.split() else name
    port, coast = PLANS["port"], PLANS["coast"]
    if use == "commercial":
        about = [f"Your key is commercial: 2 connections at a time, free for {FREE_DAYS} days from the day you open the "
                 f"link, and nobody pays before {day(FIRST_CHARGE)}."]
        plans = [f"{port.name}: ${port.usd_month} a month, 2 connections at a time",
                 f"{coast.name}: ${coast.usd_month} a month, 10 connections at a time"]
        paying = ["The links to subscribe are on the page with your key, and any time at aiswire.com/key-status. If you "
                  "don't subscribe, nothing is charged and the key stops when its free period ends.",
                  "A plan renews every month at the same price until you cancel. You can cancel in one click in Stripe's "
                  "customer portal (linked from aiswire.com/key" + (f", or {portal}" if portal else "") + ") or in your "
                  "Link account at link.com: that stops the next renewal, and the key works to the end of the month you "
                  "paid for. Prices are in US dollars, before any tax added at checkout. Link, Stripe's checkout, is the merchant of record, so your card statement shows \"LINK.COM*\" "
                  "followed by AISWire."]
    else:
        about = ["Your key is personal: free, with no end date, 1 connection at a time, for your own projects, learning "
                 "and research. If you start using it for a business, reply and we'll move you to a commercial key."]
        plans, paying = [], []
    covers = ("AISWire covers Charleston Harbor, South Carolina, today. Anywhere else, the key connects but shows no "
              "ships until a station is there.")
    terms = (f"The key is issued under AISWire's terms of use, version {TERMS_VERSION} ({SITE}/terms). Build what you "
             "like on the stream, but don't pass the raw messages on, and don't share, sell or lend the key.")
    text = "\n".join([
        f"Hi {first},", "",
        "Your AISWire key is ready. It's behind this link and shown once, so open it when you can save the key somewhere "
        "safe:", "", url, "",
        f"The link works once, until {until}. If it runs out, reply to this email and we'll send a new one.", "",
        "YOUR KEY", *about, "",
        *(["KEEPING IT AFTER THE FREE PERIOD", *(f"- {p}" for p in plans), "", *(x for p in paying for x in (p, ""))]
          if plans else []),
        "COVERAGE", covers, "", "TERMS", terms, "",
        "Questions? Reply to this email.", "",
        *signature_text(), "",
        f"You're getting this because you asked for a key at {SITE}/key. If that wasn't you, ignore it: no key is made "
        "unless the link is used.",
    ]) + "\n"

    p = f'style="margin:0 0 16px;font:16px/1.55 {FONT};color:{INK};"'
    h2 = f'style="margin:26px 0 8px;font:700 17px/1.3 {FONT};color:{INK};"'
    a = f'style="color:{BUTTON};"'

    def linked(s: str) -> str:
        out = e(s)
        for shown, to_ in ((f"{SITE}/terms", f"{SITE}/terms"), ("aiswire.com/key-status", f"{SITE}/key-status")):
            out = out.replace(shown, f'<a href="{to_}" {a}>{shown.removeprefix("https://")}</a>')
        if portal:
            out = out.replace(f", or {e(portal)}", f' or <a href="{e(portal)}" {a}>here</a>')
        return re.sub(r"(?<![/.])aiswire\.com/key(?![-\w])", f'<a href="{SITE}/key" {a}>aiswire.com/key</a>', out)
    plan_rows = "".join(
        f'<tr><td style="padding:10px 16px;border-bottom:1px solid {RULE};font:600 15px/1.4 {FONT};color:{INK};">{x.name}</td>'
        f'<td style="padding:10px 16px;border-bottom:1px solid {RULE};font:15px/1.4 {FONT};color:{INK};">${x.usd_month} a month</td>'
        f'<td style="padding:10px 16px;border-bottom:1px solid {RULE};font:15px/1.4 {FONT};color:{QUIET};">{n} connections</td></tr>'
        for x, n in ((port, 2), (coast, 10)))
    keep = (f'<h2 {h2}>Keeping it after the free period</h2><table role="presentation" width="100%" cellpadding="0" '
            f'cellspacing="0" border="0" style="margin:0 0 16px;border-top:1px solid {RULE};">{plan_rows}</table>'
            + "".join(f"<p {p}>{linked(x)}</p>" for x in paying)) if plans else ""
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{SUBJECT}</title>
</head>
<body style="margin:0;padding:0;background:{PAPER};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">Open your link when you can save the key: it's shown once.</div>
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
<h1 style="margin:0 0 20px;font:700 24px/1.25 {FONT};color:{INK};">Your key is ready</h1>
<p {p}>Hi {e(first)},</p>
<p {p}>Your AISWire key is behind the button. It&#8217;s shown once, so open it when you can save the key somewhere safe.</p>
<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 20px;"><tr>
<td style="background:{BUTTON};border-radius:6px;"><a href="{e(url)}" style="display:inline-block;padding:14px 24px;font:600 16px/1 {FONT};color:#ffffff;text-decoration:none;">Show my key</a></td>
</tr></table>
<p style="margin:0 0 8px;font:14px/1.5 {FONT};color:{QUIET};">The link works once, until {e(until)}. If it runs out, reply to this email and we&#8217;ll send a new one.</p>
<h2 {h2}>Your key</h2>
{"".join(f"<p {p}>{linked(x)}</p>" for x in about)}
{keep}
<h2 {h2}>Coverage</h2>
<p {p}>{linked(covers)}</p>
<h2 {h2}>Terms</h2>
<p {p}>{linked(terms)}</p>
<p {p}>Questions? Reply to this email.</p>
</td></tr>
{signature_html()}
<tr><td style="padding:18px 32px 24px;border-top:1px solid {RULE};">
<p style="margin:0;font:13px/1.5 {FONT};color:{QUIET};">You&#8217;re getting this because you asked for a key at <a href="{SITE}/key" style="color:{QUIET};">aiswire.com/key</a>. If that wasn&#8217;t you, ignore it: no key is made unless the link is used.</p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""
    return Email(to=to, subject=SUBJECT, html=html, text=text)
