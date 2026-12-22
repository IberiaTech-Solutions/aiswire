# SPDX-License-Identifier: AGPL-3.0-or-later
"""Approving a key request (aiswire/key_invites.py, /admin's waitlist) and the sanctions check (aiswire/screening.py),
on made-up lists. No network."""
from __future__ import annotations

import re
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp

from aiswire import key_invites as ki
from aiswire import screening as sc
from aiswire.plans import REFUSED_COUNTRIES
from tests import test_admin

ROOT = Path(__file__).resolve().parent.parent
FILES = {
    "SDN.CSV": '1,"ZORBANOV, Viktor Petrovich","individual","TEST1",-0-,"DOB 1960; a.k.a. \'THE BARON\'."\n'
               '2,"GRIMWALD TRADING COMPANY LIMITED",-0- ,"TEST2",-0-,-0-\n'
               '3,"SEA QUOKKA","vessel","TEST2",-0-,-0-\n4,"QUXAS",-0- ,"TEST3",-0-,-0-\n\x1a',
    "ALT.CSV": '1,11,"aka","ZORBANOFF, Wiktor",-0-\n',
    "CONS_PRIM.CSV": '9,"PLIMSOLL HOLDINGS",-0- ,"TEST4",-0-,-0-\n', "CONS_ALT.CSV": ""}


def lists() -> sc.SanctionsList:
    return sc.SanctionsList(FILES, "2026-12-17")


class Names(unittest.TestCase):
    def test_near_and_far(self):
        near = lambda name, about="": [h.name for h in lists().hits(name, about)]
        self.assertEqual(near("Viktor Zorbanov")[0], "ZORBANOV, Viktor Petrovich", "any order, no middle name")
        self.assertIn("ZORBANOV, Viktor Petrovich", near("Víktor Zorbánov"), "accents")
        self.assertIn("ZORBANOV, Viktor Petrovich", near("Victor Zorbanow"), "another spelling")
        self.assertIn("ZORBANOFF, Wiktor", near("Wiktor Zorbanoff"), "an alias")
        self.assertIn("THE BARON", near("Baron"), "a weak alias, from the remarks")
        self.assertIn("GRIMWALD TRADING COMPANY LIMITED", near("Grimwald Trading LLC"), "the kind of company is ignored")
        self.assertIn("QUXAS", near("Quxas Group"), "an organization of one word")
        self.assertIn("PLIMSOLL HOLDINGS", near("Jane Doe", "a map for Plimsoll Holdings"), "named in the project")
        self.assertEqual(near("Quxas Rivera"), [], "a person who shares a word with a company")
        for a, b in (("Mohamed", "MUHAMMAD"), ("Yusuf", "Youssef"), ("Hussein", "Husayn")):
            self.assertEqual(sc.frame(a.upper()), sc.frame(b.upper()), "two spellings of one name")
        for name in ("Ana Rivera", "John Smith", "Viktor Larsen", "Sea Quokka"):
            self.assertEqual(near(name), [], name)
        [alias] = [h for h in lists().hits("Wiktor Zorbanoff") if h.alias_of]
        self.assertEqual((alias.alias_of, alias.person, alias.program), ("ZORBANOV, Viktor Petrovich", True, "TEST1"))

    def test_similarity(self):
        self.assertEqual(sc.similarity("ABC", "ABC"), 1.0)
        self.assertEqual(sc.similarity("ABC", "XYZ"), 0.0)
        self.assertAlmostEqual(sc.similarity("MARTHA", "MARHTA"), 0.9611, 4)


class Checks(unittest.IsolatedAsyncioTestCase):
    async def test_states(self):
        now, logs, answer = [1000.0], [], [FILES]

        async def fetch():
            if answer[0] is None:
                raise OSError("away")
            return answer[0], "2026-12-17"
        s = sc.Screener(fetch, clock=lambda: now[0], log=lambda event, **f: logs.append(event))
        self.assertEqual((await s.check("Ana Rivera")).state, "unavailable", "no list yet")
        self.assertFalse(await s.refresh(), "a list too short to be whole is refused")
        self.assertIsNone(s.list)
        fewest, sc.FILES = sc.FILES, dict.fromkeys(sc.FILES, 0)
        try:
            self.assertTrue(await s.refresh())
        finally:
            sc.FILES = fewest
        self.assertEqual((await s.check("Ana Rivera")).state, "clear")
        self.assertEqual((await s.check("Viktor Zorbanov")).state, "near")
        self.assertEqual((await s.check("Ana")).state, "manual", "one word")
        self.assertEqual((await s.check("Виктор Зорбанов")).state, "manual", "letters it can't compare")
        answer[0] = None
        self.assertFalse(await s.refresh())
        self.assertEqual((await s.check("Ana Rivera")).state, "clear", "the last list is kept")
        now[0] += sc.STALE_S + 1
        self.assertEqual((await s.check("Ana Rivera")).state, "unavailable", "but not for long")


class Email(unittest.TestCase):
    def test_both(self):
        token = ki.new_link()
        self.assertRegex(token, ki.LINK_RE)
        for use in ("personal", "commercial"):
            e = ki.key_email(to="ana@example.org", name="Ana <b>Rivera</b>", use=use, token=token,
                             expires_at=datetime(2026, 12, 29, 3, tzinfo=timezone.utc), portal="https://pay.example/p")
            url = f"https://aiswire.com/key/welcome#{token}"
            self.assertIn(url, e.text)
            self.assertIn(f'href="{url}"', e.html)
            for part in (e.text, e.html):
                self.assertNotIn("aw_", part, "never the key")
                self.assertNotIn("Rivera", part, "the first name only")
                self.assertIn("December 29, 2026", part)
                self.assertIn("Regards,", part)
                self.assertIn("IberiaTech Solutions LLC, Charleston, SC", part, "signed by AISWire")
                for said in ("renews every month", "$19 a month", "$49 a month", "February 1, 2027", "https://pay.example/p",
                             "LINK.COM*"):
                    (self.assertIn if use == "commercial" else self.assertNotIn)(said, part.replace("&quot;", '"'))


class Site(unittest.TestCase):
    def test_countries(self):
        api = (ROOT / "site/api/waitlist.mjs").read_text("utf-8")
        listed = re.search(r"const REFUSED = new Set\(\[(.*?)\]\)", api).group(1)
        self.assertEqual(set(re.findall(r'"([A-Z]{2})"', listed)), set(REFUSED_COUNTRIES), "the form and /admin agree")
        page = (ROOT / "site/key.html").read_text("utf-8")
        codes = re.findall(r'<option value="([A-Z]{2})">', page)
        self.assertEqual((codes[0], len(codes), len(set(codes))), ("US", 249, 249))
        self.assertIn(ki.REVEAL_PATH, (ROOT / "site/key-welcome.js").read_text("utf-8"))


class Approve(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_admin.AdminOn.asyncSetUp
    asyncTearDown = test_admin.AdminOn.asyncTearDown
    browser = test_admin.AdminOn.browser

    async def ready(self):
        self.sent = []

        async def mailer(email, idem):
            self.sent.append((email, idem))
            return "em_1"
        self.server.admin.mailer = mailer
        s = sc.Screener(clock=time.time, log=lambda *a, **k: None)
        s.list, s.fetched = lists(), time.time()
        self.server.admin.screener = s
        b = self.browser()
        await b.login(self.password)
        return b

    async def ask(self, email, name, plan="personal", country="US", project=None):
        await self.db.waitlist_insert(email, "Savannah", plan, False, name, project, country)
        return self.db.waitlist_[-1].id

    async def test_clear_to_key(self):
        b = await self.ready()
        rid = await self.ask("ana@example.org", "Ana Rivera", "commercial")
        _, page, _ = await b.get("/admin/waitlist")
        self.assertIn("<strong>no match</strong>", page)
        self.assertNotIn('name="screened"', page, "nothing to tick when the lists are clear")
        csrf = b.csrf(page)
        form = {"csrf": csrf, "use_kind": "commercial", "country": "US"}
        self.assertEqual((await b.post(f"/admin/waitlist/{rid}", {**form, "csrf": "0" * 64}))[0], 403)
        self.assertEqual((await b.post(f"/admin/waitlist/{rid}", {**form, "use_kind": "host"}))[0], 400)
        self.assertEqual((await b.post(f"/admin/waitlist/{rid}", {**form, "country": "IR"}))[0], 400)
        self.assertEqual(self.sent, [])
        status, page, _ = await b.post(f"/admin/waitlist/{rid}", form)
        self.assertEqual(status, 200)
        [(email, idem)] = self.sent
        self.assertEqual((email.to, idem), ("ana@example.org", "key-invite-1"))
        old = re.search(r"#(kw_[A-Za-z0-9_-]{43})", email.text).group(1)
        self.assertNotIn(old, page, "sent by email, so not shown")
        self.assertEqual(self.db.keys, {}, "no key until the link is used")
        self.assertEqual((await b.post(f"/admin/waitlist/{rid}", form))[0], 400, "approved once")
        self.assertEqual((await b.post(f"/admin/waitlist/{rid}/link", {"csrf": csrf}))[0], 200)
        new = re.search(r"#(kw_[A-Za-z0-9_-]{43})", self.sent[1][0].text).group(1)

        async with aiohttp.ClientSession() as session:
            async def reveal(token, origin="https://aiswire.com"):
                async with session.post(self.base + ki.REVEAL_PATH, json={"token": token},
                                        headers={"Origin": origin, "Fly-Client-IP": "203.0.113.9"}) as r:
                    return r.status, await r.json(), r.headers
            self.assertEqual((await reveal("kw_short"))[0], 400)
            self.assertEqual((await reveal("kw_" + "A" * 43))[0], 404)
            self.assertEqual((await reveal(old))[0], 410, "the new link ended it")
            status, body, headers = await reveal(new)
            self.assertEqual(status, 200, body)
            self.assertEqual((headers["Access-Control-Allow-Origin"], headers["Cache-Control"]),
                             ("https://aiswire.com", "no-store"))
            self.assertEqual((body["use"], body["connections"]), ("commercial", 2))
            self.assertRegex(body["key"], r"^aw_[A-Za-z0-9_-]{43}$")
            self.assertTrue(body["free_until"])
            self.secrets_seen = [old, new, body["key"]]
            status, again, _ = await reveal(new)
            self.assertEqual(status, 410)
            self.assertNotIn("key", again)
            async with session.get(self.base + "/v1/key", headers={"Authorization": f"Bearer {body['key']}"}) as r:
                self.assertEqual((r.status, (await r.json())["state"]), (200, "active"), "the key works")
        self.assertEqual(len(self.db.keys), 1)
        _, page, _ = await b.get("/admin/waitlist")
        self.assertIn("Key shown", page)
        self.assertEqual((await b.post(f"/admin/waitlist/{rid}/link", {"csrf": csrf}))[0], 400)

    async def test_near_refused_and_unavailable(self):
        b = await self.ready()
        near = await self.ask("v@example.org", "Viktor Zorbanov")
        await self.ask("r@example.org", "Rita Refused", country="IR")
        plain = await self.ask("u@example.org", "Una Plain")
        _, page, _ = await b.get("/admin/waitlist")
        self.assertIn("ZORBANOV, Viktor Petrovich", page)
        self.assertIn("Refused: no key goes to", page)
        form = {"csrf": b.csrf(page), "use_kind": "personal", "country": "US"}
        self.assertEqual((await b.post(f"/admin/waitlist/{near}", form))[0], 400, "a near match needs the operator's tick")
        self.server.admin.screener = None
        self.assertEqual((await b.post(f"/admin/waitlist/{plain}", form))[0], 400, "no list: the tick again")
        self.assertEqual(self.sent, [])
        self.server.admin.mailer = None
        status, page, _ = await b.post(f"/admin/waitlist/{plain}", {**form, "screened": "1"})
        self.assertEqual(status, 200)
        self.secrets_seen = re.findall(r"kw_[A-Za-z0-9_-]{43}", page)
        self.assertEqual(len(self.secrets_seen), 1, "no mail: the link is shown once, to send by hand")
        self.assertIn("Searched by the operator", self.db.key_invites[0]["screen_note"])


if __name__ == "__main__":
    unittest.main()
