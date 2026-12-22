# SPDX-License-Identifier: AGPL-3.0-or-later
"""The operator's alerts (aiswire/alerts.py): the kind first, nothing that names the person, each request once, a
failed send tried again, a restart harmless, and a flood capped."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from aiswire import alerts
from aiswire.db import NewRequest
from aiswire.hosts import MailError
from tests.fake_db import MemoryDatabase

AT = datetime(2026, 12, 22, 10, 33, tzinfo=timezone.utc)


class AlertEmail(unittest.TestCase):
    def test_key(self):
        e = alerts.alert_email(NewRequest("key", AT, "Port of Savannah", use="personal", can_host=True))
        self.assertEqual((e.to, e.subject), ("support@aiswire.com", "Key request: personal, Port of Savannah"))
        for part in ("Could host a station: yes", "December 22, 2026, 5:33 AM EST",
                     "https://stream.aiswire.com/admin/waitlist"):
            self.assertIn(part, e.text)
        self.assertIn('href="https://stream.aiswire.com/admin/waitlist"', e.html)

    def test_station(self):
        e = alerts.alert_email(NewRequest("station", AT, "Cooper River", town="Charleston, SC"))
        self.assertEqual(e.subject, "Station application: Cooper River")
        self.assertIn("Town: Charleston, SC", e.text)
        self.assertIn("https://stream.aiswire.com/admin/hosts", e.text)

    def test_what_a_stranger_typed_is_tamed(self):
        e = alerts.alert_email(NewRequest("key", AT, "A\r\nBcc: x\u202e <b>hi</b> " + "z" * 200, use="unsure"))
        self.assertNotRegex(e.subject, r"[\r\n\u202e]")
        self.assertLessEqual(len(e.subject), 110)
        self.assertNotIn("<b>", e.html)


class Sending(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db, self.mail, self.logs, self.fail = MemoryDatabase(), [], [], None
        self.now = datetime.now(timezone.utc).timestamp() + 1

        async def send(email, key):
            if self.fail:
                raise MailError(self.fail)
            self.mail.append((email, key))
            return "id"
        self.send = send
        self.alerts = self.fresh()

    def fresh(self):
        return alerts.Alerts(self.db, self.send, clock=lambda: self.now, log=lambda e, **k: self.logs.append((e, k)))

    async def ask(self, n=1):
        for _ in range(n):
            i = len(self.db.waitlist_)
            await self.db.waitlist_insert(f"p{i}@example.org", "Savannah", "personal", False, "Ana Rivera")

    async def test_each_request_once_and_nobody_named(self):
        await self.ask()
        await self.db.host_apply(name="Ben Ode", email="ben@example.org", harbor="Cooper River", town="Charleston, SC",
                                 location="12 Pier Rd")
        self.assertTrue(await self.alerts.check())
        self.assertTrue(await self.alerts.check())
        self.assertEqual([e.subject for e, _ in self.mail],
                         ["Key request: personal, Savannah", "Station application: Cooper River"])
        for e, key in self.mail:
            for private in ("Ana", "Rivera", "Ben", "Ode", "example.org", "Pier"):
                self.assertNotIn(private, e.subject + e.text + e.html + key)
        self.assertNotIn("example.org", str(self.logs))

    async def test_a_restart_sends_the_same_email_under_the_same_key(self):
        await self.ask()
        await self.alerts.check()
        await self.fresh().check()
        self.assertEqual(self.mail[0], self.mail[1], "Resend drops the second by its idempotency key")

    async def test_a_failure_is_tried_again_and_409_counts_as_sent(self):
        await self.ask()
        self.fail = "Resend answered 500"
        self.assertFalse(await self.alerts.check())
        self.fail = None
        self.assertTrue(await self.alerts.check())
        self.assertEqual(len(self.mail), 1)
        await self.ask()
        self.fail = "Resend answered 409: This idempotency key has been used"
        self.assertTrue(await self.alerts.check())
        self.fail = None
        await self.alerts.check()
        self.assertEqual(len(self.mail), 1)

    async def test_old_requests_and_floods(self):
        await self.ask(alerts.PER_DAY + 5)
        await self.alerts.check()
        self.assertEqual(len(self.mail), alerts.PER_DAY)
        self.assertNotIn("won't be emailed", self.mail[-2][0].text)
        self.assertIn("won't be emailed", self.mail[-1][0].text)
        self.now += timedelta(hours=24).total_seconds()
        await self.fresh().check()
        self.assertEqual(len(self.mail), alerts.PER_DAY, "older than the lookback: never sent again")


if __name__ == "__main__":
    unittest.main()
