# SPDX-License-Identifier: AGPL-3.0-or-later
"""One email to a commercial key's holder before its free period ends (docs/KEYS.md, "The reminder").

Without it, a customer who read the terms weeks ago would find their program stopped. It goes once, about REMIND days
before the end, only to a working key whose holder has never subscribed: someone who subscribed, or subscribed and
cancelled, has already decided. It is a notice about their own key, not marketing.

Every early key's free period ends on the same day (aiswire/plans.py, FIRST_CHARGE), and the mail service may allow
only so many emails a day, which key links and alerts share. So at most PER_DAY reminders go out in 24 hours, and when
more than that are waiting, sending starts up to EARLIEST days before. The time each went is kept with its key
(stream_keys.reminded_at): a restart repeats none and doesn't reset the count. The email goes first and is recorded
after; if the record fails, the next try carries the same idempotency key, which Resend honours for 24 hours.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from html import escape as e
from typing import Callable

from .billing import Links
from .db import Database, ReminderDue
from .hosts import BUTTON, FONT, INK, QUIET, SITE, Email, MailError, Send, day, email_html, signature_text
from .plans import PLANS

REMIND = timedelta(days=7)
EARLIEST = timedelta(days=10)
LATEST = timedelta(days=3)           # a checkout puts the first charge at least 49 hours out (billing.py)
PER_DAY = 50
POLL_S = 3600.0
GIVE_UP = 3                          # this many failures in a row: the mail service is away, not one bad address


def reminder_email(k: ReminderDue, links: Links) -> Email:
    first = k.name.split()[0] if k.name and k.name.split() else "there"
    ends, port, coast = day(k.free_until), PLANS["port"], PLANS["coast"]
    subscribe = links.for_key(k.id)
    status = f"{SITE}/key-status"
    subject = f"Your AISWire key is free until {ends}"
    lead = (f"Your commercial AISWire key is free until {ends}. To keep it working after that, choose a plan. Your key "
            "stays the same, so there's nothing to change in your code.")
    nothing = "If you don't subscribe, nothing is charged and the key stops working that day. You can still subscribe later."
    terms = (f"If you subscribe now, the first charge is on {ends}. A plan renews every month at the same price until you "
             "cancel, in one click, in Stripe's customer portal"
             + (f" ({links.portal})" if links.portal else f" (linked from {SITE}/key)") +
             " or in your Link account at link.com. Prices are in US dollars, before any tax added at checkout. Your card "
             "statement shows \"LINK.COM*\" followed by AISWire.")
    plans = [(p, n, subscribe.get(p.slug, status)) for p, n in ((port, "2 connections"), (coast, "10 connections"))]
    why = "You're getting this one reminder because you have a commercial AISWire key."
    text = "\n".join([f"Hi {first},", "", lead, "",
                      *(f"{p.name}, ${p.usd_month} a month, {n}: {url}" for p, n, url in plans), "",
                      nothing, "", terms, "", "These links are for your key only, so please don't pass them on.", "",
                      "Questions? Reply to this email.", "", *signature_text(), "", why]) + "\n"
    para = f'style="margin:0 0 16px;font:16px/1.55 {FONT};color:{INK};"'
    small = f'style="margin:0 0 16px;font:14px/1.55 {FONT};color:{QUIET};"'
    buttons = "".join(
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 12px;"><tr>'
        f'<td style="background:{BUTTON};border-radius:6px;"><a href="{e(url)}" style="display:inline-block;padding:14px 24px;'
        f'font:600 16px/1 {FONT};color:#ffffff;text-decoration:none;">{p.name}, ${p.usd_month} a month</a></td>'
        f'<td style="padding:0 0 0 14px;font:15px/1.4 {FONT};color:{QUIET};">{n}</td></tr></table>' for p, n, url in plans)
    shown = e(terms)
    if links.portal:
        shown = shown.replace(f" ({e(links.portal)})", "").replace(
            "customer portal", f'<a href="{e(links.portal)}" style="color:{BUTTON};">customer portal</a>')
    body = (f"<p {para}>Hi {e(first)},</p><p {para}>{e(lead)}</p>{buttons}<p {para}>{e(nothing)}</p><p {small}>{shown}</p>"
            f"<p {small}>These links are for your key only, so please don&#8217;t pass them on.</p>"
            f"<p {para}>Questions? Reply to this email.</p>")
    html = email_html(title=subject, preview="Choose a plan to keep it working. Do nothing and nothing is charged.",
                      heading=f"Your key is free until {ends}", body=body, why=e(why))
    return Email(to=k.email, subject=subject, html=html, text=text)


class Reminders:
    def __init__(self, db: Database, send: Send, links: Links, *, clock: Callable[[], float], log: Callable[..., None]):
        self.db, self.send, self.links, self.clock, self.log = db, send, links, clock, log

    async def check(self) -> None:
        """Send what is due now, within the day's limit."""
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        room = PER_DAY - await self.db.reminded_since(now - timedelta(hours=24))
        waiting = await self.db.reminders_due(now + LATEST, now + EARLIEST)
        until = now + (EARLIEST if len(waiting) > PER_DAY else REMIND)
        failed = 0
        for k in waiting:
            if room <= 0 or failed >= GIVE_UP or k.free_until > until:
                break
            # Asked again just before each: they may have subscribed since the list was read.
            if not any(x.id == k.id for x in await self.db.reminders_due(now + LATEST, now + EARLIEST)):
                continue
            try:
                await self.send(reminder_email(k, self.links), f"key-reminder-{k.id}")
            except MailError as exc:
                if not str(exc).startswith("Resend answered 409"):   # 409: this key was used already, so it was sent
                    self.log("reminder_failed", key=k.id, reason=str(exc))
                    failed += 1
                    continue
            failed = 0
            await self.db.key_reminded(k.id, now)
            room -= 1
            self.log("reminder_sent", key=k.id)

    async def run(self) -> None:
        while True:
            try:
                await self.check()
            except Exception as exc:
                self.log("reminder_failed", reason=type(exc).__name__)
            await asyncio.sleep(POLL_S)
