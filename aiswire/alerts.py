# SPDX-License-Identifier: AGPL-3.0-or-later
"""The operator's alerts: a short email to support@aiswire.com when someone asks for a key or applies to host a station
(Luis, Dec 22, 2026: the first request waited six hours, unseen).

The kind comes first in the subject. The email says what was asked for and links to /admin; it never carries the
person's name or email, or where an antenna is: those stay on /admin.

The two forms write to the database from the site, so the server looks for new rows every POLL_S. Nothing is stored
about what was sent. Each email has its own idempotency key, which Resend honours for 24 hours, and only rows younger
than LOOKBACK are looked at: a restart asks for the same emails again and Resend sends none of them twice. At most
PER_DAY go out in 24 hours, so a flood of the form can't use up the mail the hosts' welcome needs; the last one says
so. A failed send is tried again after RETRY_S.
"""
from __future__ import annotations

import asyncio
import re
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Callable
from zoneinfo import ZoneInfo

from .db import Database, NewRequest
from .hosts import BUTTON, FONT, INK, PAPER, QUIET, RULE, SUPPORT, Email, MailError, Send

ADMIN = "https://stream.aiswire.com/admin"
POLL_S = 60.0
RETRY_S = 600.0
LOOKBACK = timedelta(hours=23)               # under the 24 hours Resend keeps an idempotency key
PER_DAY = 20
EASTERN = ZoneInfo("America/New_York")


def line(text: str, limit: int = 80) -> str:
    """What a stranger typed, on one line, without control characters, cut to `limit`."""
    text = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]", " ", text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def alert_email(r: NewRequest, *, last_today: bool = False) -> Email:
    t = r.created_at.astimezone(EASTERN)
    received = f"{t:%B} {t.day}, {t.year}, {t.hour % 12 or 12}:{t:%M %p} {t.tzname()}"
    if r.kind == "key":
        subject = f"Key request: {r.use}, {line(r.place)}"
        facts = [("Use", r.use), ("Port or area", line(r.place, 120)),
                 ("Could host a station", "yes" if r.can_host else "no")]
        url, where = f"{ADMIN}/waitlist", "Waitlist"
    else:
        subject = f"Station application: {line(r.place)}"
        facts = [("Harbor", line(r.place, 120)), ("Town", line(r.town or "", 120))]
        url, where = f"{ADMIN}/hosts", "Hosts"
    facts.append(("Received", received))
    note = (f"That's {PER_DAY} alerts in 24 hours, so the next ones today won't be emailed. Look on /admin."
            if last_today else "")
    text = "\n".join([*(f"{k}: {v}" for k, v in facts), "", f"Open {where} on /admin: {url}", *(["", note] if note else [])]) + "\n"
    rows = "".join(f'<tr><td style="padding:0 20px 8px 0;font:14px/1.5 {FONT};color:{QUIET};">{escape(k)}</td>'
                   f'<td style="padding:0 0 8px;font:15px/1.5 {FONT};color:{INK};">{escape(v)}</td></tr>' for k, v in facts)
    html = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{escape(subject)}</title></head>'
            f'<body style="margin:0;padding:24px;background:{PAPER};">'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="max-width:520px;background:#ffffff;'
            f'border:1px solid {RULE};border-radius:6px;"><tr><td style="padding:24px 28px;">'
            f'<h1 style="margin:0 0 16px;font:700 19px/1.3 {FONT};color:{INK};">'
            f'{"Key request" if r.kind == "key" else "Station application"}</h1>'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0">{rows}</table>'
            f'<p style="margin:12px 0 0;font:600 15px/1.5 {FONT};"><a href="{url}" style="color:{BUTTON};">'
            f'Open {where} on /admin</a></p>'
            + (f'<p style="margin:12px 0 0;font:14px/1.5 {FONT};color:{QUIET};">{escape(note)}</p>' if note else "")
            + '</td></tr></table></body></html>')
    return Email(to=SUPPORT, subject=subject, html=html, text=text)


class Alerts:
    def __init__(self, db: Database, send: Send, *, clock: Callable[[], float], log: Callable[..., None]):
        self.db, self.send, self.clock, self.log = db, send, clock, log
        self.done: dict[str, datetime] = {}      # idempotency key -> the row's time, while it is inside LOOKBACK
        self.sent: deque[float] = deque()        # when each email of the last 24 hours went

    async def check(self) -> bool:
        """Email every new request once. False when a send failed and should be tried again later."""
        now = self.clock()
        since = datetime.fromtimestamp(now, timezone.utc) - LOOKBACK
        self.done = {k: t for k, t in self.done.items() if t >= since}
        while self.sent and now - self.sent[0] >= 86400:
            self.sent.popleft()
        for r in await self.db.requests_since(since):
            key = f"alert-{r.kind}-{int(r.created_at.timestamp() * 1_000_000)}"
            if key in self.done:
                continue
            if len(self.sent) >= PER_DAY:
                self.done[key] = r.created_at
                self.log("alert_skipped", kind=r.kind, reason="daily limit")
                continue
            try:
                await self.send(alert_email(r, last_today=len(self.sent) == PER_DAY - 1), key)
            except MailError as exc:
                if not str(exc).startswith("Resend answered 409"):   # 409: this key was used already, so it was sent
                    self.log("alert_failed", kind=r.kind, reason=str(exc))
                    return False
            self.done[key] = r.created_at
            self.sent.append(now)
            self.log("alert_sent", kind=r.kind)
        return True

    async def run(self) -> None:
        while True:
            ok = False
            try:
                ok = await self.check()
            except Exception as exc:
                self.log("alert_failed", reason=type(exc).__name__)
            await asyncio.sleep(POLL_S if ok else RETRY_S)
