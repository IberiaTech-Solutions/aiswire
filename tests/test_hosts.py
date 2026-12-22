# SPDX-License-Identifier: AGPL-3.0-or-later
"""The host's welcome (aiswire/hosts.py): the email holds the link and nothing secret, names are escaped, the sender's
request is the one Resend documents, and a refusal or an outage becomes a MailError without the API key in it."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from aiohttp import web

from aiswire import hosts
from tests.util import free_port, test_secret


class Email(unittest.TestCase):
    def test_welcome(self):
        token = hosts.new_link()
        self.assertRegex(token, hosts.LINK_RE)
        self.assertNotEqual(token, hosts.new_link())
        e = hosts.welcome_email(to="ana@example.org", name="Ana <b>Rivera</b>", station="Shem & <i>Co</i>", area="",
                                token=token, expires_at=datetime(2026, 12, 29, 3, tzinfo=timezone.utc))
        self.assertEqual(e.subject, "Your AISWire station is approved")
        self.assertLessEqual(len(e.subject), 50)
        url = f"https://aiswire.com/host/welcome#{token}"
        self.assertIn(url, e.text)
        self.assertIn(f'href="{url}"', e.html)
        self.assertIn("Hi Ana,", e.text)
        self.assertNotIn("Rivera", e.html + e.text, "the first name only")
        self.assertIn("Shem &amp; <i>Co</i>".replace("<i>", "&lt;i&gt;").replace("</i>", "&lt;/i&gt;"), e.html,
                      "escaped")
        self.assertIn("December 29, 2026", e.text)
        self.assertIn('src="https://aiswire.com/email/logo.png"', e.html)
        self.assertIn('alt=""', e.html, "the wordmark beside it says AISWire")
        for part in (e.text, e.html):
            self.assertNotIn("st_", part)
            self.assertNotIn("aw_", part)

    def test_from_env(self):
        self.assertIsNone(hosts.mailer_from_env({}))
        with self.assertRaises(ValueError):
            hosts.mailer_from_env({"RESEND_API_KEY": "sk_live_x"})
        with self.assertRaises(ValueError):
            hosts.mailer_from_env({"RESEND_API_KEY": "re_x", "AISWIRE_MAIL_FROM": "Someone <a@gmail.com>"})
        self.assertIsNotNone(hosts.mailer_from_env({"RESEND_API_KEY": "re_x"}))
        self.assertIsNotNone(hosts.mailer_from_env({"RESEND_API_KEY": "re_x",
                                                    "AISWIRE_MAIL_FROM": "AISWire <hosts@aiswire.com>"}))


class Sender(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.got = []
        self.answer = (200, {"id": "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794"})

        async def emails(request: web.Request) -> web.Response:
            self.got.append((dict(request.headers), await request.json()))
            status, body = self.answer
            return web.json_response(body, status=status)
        app = web.Application()
        app.router.add_post("/emails", emails)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        port = free_port()
        await web.TCPSite(self.runner, "127.0.0.1", port).start()
        self.url = f"http://127.0.0.1:{port}/emails"

    async def asyncTearDown(self):
        await self.runner.cleanup()

    async def test_send(self):
        key = "re_" + test_secret()
        send = hosts.resend(key, url=self.url)
        e = hosts.Email(to="ana@example.org", subject="S", html="<p>h</p>", text="t")
        self.assertEqual(await send(e, "host-invite-7"), "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794")
        [(headers, body)] = self.got
        self.assertEqual(headers["Authorization"], f"Bearer {key}")
        self.assertEqual(headers["Idempotency-Key"], "host-invite-7")
        self.assertEqual(body, {"from": "AISWire <support@aiswire.com>", "to": ["ana@example.org"], "subject": "S",
                                "html": "<p>h</p>", "text": "t", "reply_to": "support@aiswire.com"})
        self.answer = (403, {"statusCode": 403, "name": "validation_error",
                             "message": "The aiswire.com domain is not verified."})
        with self.assertRaises(hosts.MailError) as cm:
            await send(e, "host-invite-8")
        self.assertEqual(str(cm.exception), "Resend answered 403: The aiswire.com domain is not verified.")
        await self.runner.cleanup()
        with self.assertRaises(hosts.MailError) as cm:
            await send(e, "host-invite-9")
        self.assertIn("Resend unreachable", str(cm.exception))
        self.assertNotIn(key, str(cm.exception))
        self.runner = web.AppRunner(web.Application())
        await self.runner.setup()


if __name__ == "__main__":
    unittest.main()
