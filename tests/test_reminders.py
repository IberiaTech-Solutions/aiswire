# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one email before a commercial key's free period ends (aiswire/reminders.py), and /admin's note on who asked
before (aiswire/admin.py, asked_before)."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from aiswire import reminders as rem
from aiswire.admin import asked_before, mailbox
from aiswire.billing import Links
from aiswire.db import NewKey, ReminderDue
from aiswire.hosts import MailError
from tests.fake_db import MemoryDatabase

LINKS = Links(base="https://stream.example", portal="https://pay.example/p")
END = datetime(2027, 2, 1, 12, tzinfo=timezone.utc)


class Email(unittest.TestCase):
    def test_what_it_says(self):
        e = rem.reminder_email(ReminderDue("k1", "ana@example.org", "Ana <b>Rivera</b>", END), LINKS)
        self.assertEqual((e.to, e.subject), ("ana@example.org", "Your AISWire key is free until February 1, 2027"))
        for part in (e.text, e.html):
            for said in ("$19 a month", "$49 a month", "renews every month", "nothing is charged", "https://pay.example/p",
                         "the first charge is on February 1, 2027", "Regards,", "IberiaTech Solutions LLC"):
                self.assertIn(said, part.replace("&#x27;", "'"))
            for plan in LINKS.for_key("k1").values():
                self.assertIn(plan, part)
            self.assertNotIn("Rivera", part)
            self.assertNotIn("aw_", part)

    def test_without_checkout_links(self):
        e = rem.reminder_email(ReminderDue("k1", "ana@example.org", None, END), Links())
        self.assertIn("Hi there,", e.text)
        self.assertIn("https://aiswire.com/key-status", e.text)


class Sending(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db, self.mail, self.logs, self.fail = MemoryDatabase(), [], [], {}
        self.now = END - timedelta(days=30)
        self.reminders = self.fresh()

    def fresh(self):
        async def send(email, key):
            if email.to in self.fail:
                raise MailError(self.fail[email.to])
            self.mail.append((email.to, key))
            return "id"
        return rem.Reminders(self.db, send, LINKS, clock=lambda: self.now.timestamp(),
                             log=lambda e, **k: self.logs.append((e, k)))

    async def keys(self, n, start=0):
        return [await self.db.key_issue(NewKey(
            key_hash=f"{i:064x}", label="k", email=f"p{i}@example.org", name="Ana", port="Savannah", max_connections=2,
            per_ip_connections=None, max_session_seconds=None, connects_per_ip_per_hour=None, demo=False,
            terms_version="2", use_kind="commercial", free_until=END, country="US", screened_at=self.now))
            for i in range(start, start + n)]

    async def at(self, days):
        self.now = END - timedelta(days=days)
        await self.reminders.check()

    async def test_once_seven_days_before(self):
        [k] = await self.keys(1)
        await self.at(9)
        self.assertEqual(self.mail, [], "not yet")
        await self.at(7)
        self.assertEqual(self.mail, [("p0@example.org", f"key-reminder-{k}")])
        self.reminders = self.fresh()
        await self.at(6)
        self.assertEqual(len(self.mail), 1, "a restart repeats nothing")
        self.assertNotIn("example.org", str(self.logs), "nobody's address in the logs")

    async def test_not_who_subscribed_or_too_late(self):
        a, b = await self.keys(2)
        self.db.subs["sub_1"] = {"key_id": a, "status": "canceled", "plan": "port", "updated_at": self.now,
                                 "period_end": self.now}
        await self.at(7)
        self.assertEqual([to for to, _ in self.mail], ["p1@example.org"], "they decided already, even if they cancelled")
        await self.keys(1, 5)
        await self.at(0.5)
        self.assertEqual(len(self.mail), 1)

    async def test_three_hundred_are_spread_out(self):
        await self.keys(300)
        per_day = []
        for hour in range(10 * 24, 0, -1):
            before = len(self.mail)
            await self.at(hour / 24)
            per_day.append(len(self.mail) - before)
        self.assertEqual(len({to for to, _ in self.mail}), 300, "everyone")
        self.assertEqual(len(self.mail), 300, "once")
        self.assertLessEqual(max(sum(per_day[i:i + 24]) for i in range(len(per_day))), rem.PER_DAY)
        self.assertLessEqual(max(i for i, n in enumerate(per_day) if n), 6 * 24, "done with days to spare")

    async def test_failures(self):
        await self.keys(3)
        self.fail = {"p0@example.org": "Resend answered 422", "p1@example.org": "Resend answered 409: used"}
        await self.at(7)
        self.assertEqual([to for to, _ in self.mail], ["p2@example.org"], "one bad address holds up nobody")
        self.fail = {}
        await self.at(6.9)
        self.assertEqual([to for to, _ in self.mail], ["p2@example.org", "p0@example.org"], "409: it had gone")


class AskedBefore(unittest.IsolatedAsyncioTestCase):
    def test_mailbox(self):
        self.assertEqual(mailbox("Ana.Rivera+two@GoogleMail.com"), mailbox("anarivera@googlemail.com"))
        self.assertEqual(mailbox("ana.rivera+two@example.org"), "ana.rivera@example.org")

    async def test_notes(self):
        db = MemoryDatabase()
        for email, name in (("ana@example.org", "Ana Rivera"), ("ana+2@example.org", "Someone Else"),
                            ("new@example.net", "RIVERA, Ána"), ("ben@example.org", "Ben Ode")):
            await db.waitlist_insert(email, "Savannah", "commercial", False, name)
        ben, third, second, first = await db.waitlist()
        rows = [first, second, third, ben]
        self.assertEqual(asked_before(first, rows, []), [], "the first is no repeat of a later one")
        self.assertEqual([x.split(" asked")[0] for x in asked_before(second, rows, [])], ["same inbox: ana@example.org"])
        self.assertEqual([x.split(" asked")[0] for x in asked_before(third, rows, [])], ["same name: ana@example.org"])
        self.assertEqual(asked_before(ben, rows, []), [])


if __name__ == "__main__":
    unittest.main()
