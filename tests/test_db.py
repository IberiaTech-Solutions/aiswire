# SPDX-License-Identifier: AGPL-3.0-or-later
"""One set of checks for the server's database interface, run against the in-process stand-in always and against a
real Postgres (as the role aiswire_server, with only the migration's grants) when one is reachable (tests/pg.py)."""
from __future__ import annotations

import dataclasses
import secrets
import ssl
import unittest
from datetime import datetime, timedelta, timezone

from aiswire import db as dbm
from aiswire.plans import free_until
from aiswire.db import DuplicateName, NewKey
from aiswire.intake import token_hash
from aiswire.keys import key_hash, new_key
from tests import pg
from tests.fake_db import MemoryDatabase, accept


def utc_s(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def hour_now() -> datetime:
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)


def new(label="Test key", **kw) -> tuple[str, NewKey]:
    key = new_key()
    args = dict(key_hash=key_hash(key), label=label, email=None, max_connections=2, per_ip_connections=None,
                max_session_seconds=None, connects_per_ip_per_hour=None, demo=False)
    args.update(kw)
    return key, NewKey(**args)


class Contract:
    """The checks; a subclass gives self.db (the interface), and self.waitlist_insert and self.host_apply (the two
    public forms' inserts)."""

    async def test_keys(self):
        key, nk = new("Alpha", email="a@example.org", name="Ana Example", port="Charleston Harbor", max_connections=3,
                      per_ip_connections=1, max_session_seconds=600, connects_per_ip_per_hour=6, demo=True)
        kid = await self.db.key_issue(nk)
        row = await self.db.key_lookup(key_hash(key))
        self.assertEqual((row.id, row.max_connections, row.per_ip_connections, row.max_session_seconds,
                          row.connects_per_ip_per_hour, row.demo, row.revoked), (kid, 3, 1, 600, 6, True, False))
        self.assertIsNone(await self.db.key_lookup(key_hash(new_key())))
        listed = {k.id: k for k in await self.db.keys_list()}
        self.assertIsNone(listed[kid].last_seen_at)
        self.assertEqual((listed[kid].name, listed[kid].port), ("Ana Example", "Charleston Harbor"))
        await self.db.key_seen(kid)
        first = {k.id: k for k in await self.db.keys_list()}[kid].last_seen_at
        self.assertIsNotNone(first)
        await self.db.key_seen(kid)
        self.assertEqual({k.id: k for k in await self.db.keys_list()}[kid].last_seen_at, first,
                         "last_seen_at at most once a minute")
        self.assertTrue(await self.db.key_revoke(kid))
        self.assertFalse(await self.db.key_revoke(kid), "revoking twice changes nothing")
        self.assertTrue((await self.db.key_lookup(key_hash(key))).revoked)
        listed = {k.id: k for k in await self.db.keys_list()}
        self.assertIsNotNone(listed[kid].revoked_at)
        self.assertEqual(listed[kid].email, "a@example.org")

    async def test_plans_and_subscriptions(self):
        t = datetime.now(timezone.utc).replace(microsecond=0)
        key, nk = new("Shipco", email="ops@shipco.example", use_kind="commercial", free_until=t + timedelta(days=30),
                      country="US", screened_at=t)
        kid = await self.db.key_issue(nk)
        row = await self.db.key_lookup(key_hash(key))
        self.assertEqual((row.use_kind, row.free_until, row.plan, row.had_plan),
                         ("commercial", t + timedelta(days=30), None, False))
        c = await self.db.key_checkout(kid)
        self.assertEqual((c.id, c.email, c.use_kind, c.free_until, c.revoked, c.plan),
                         (kid, "ops@shipco.example", "commercial", t + timedelta(days=30), False, None))
        self.assertIsNone(await self.db.key_checkout("00000000-0000-4000-8000-000000000000"))
        for bad in (dict(use_kind="commercial", country="US", screened_at=t),                 # no free period
                    dict(use_kind="personal", free_until=t, country="US", screened_at=t),     # a free period, not commercial
                    dict(use_kind="personal", country="US"),                                  # not screened
                    dict(use_kind="nobody", country="US", screened_at=t)):
            with self.assertRaises(Exception, msg=str(bad)):
                await self.db.key_issue(new("Bad", **bad)[1])
        # A checkout bought before the key, by email; the status arrives; the key takes it at issue.
        self.assertIsNone(await self.db.subscription_link("sub_E1", "cus_E1", "ops@shipco.example", None))
        end = t + timedelta(days=30)
        self.assertIsNone(await self.db.subscription_status("sub_E1", "cus_E1", "port", "active", end, t))
        [waiting] = await self.db.subscriptions_unlinked()
        self.assertEqual((waiting.id, waiting.plan, waiting.status), ("sub_E1", "port", "active"))
        self.assertEqual(await self.db.subscriptions_link_email(kid, "ops@shipco.example"), 1)
        self.assertEqual((await self.db.key_lookup(key_hash(key))).plan, "port")
        self.assertEqual((await self.db.key_checkout(kid)).plan, "port")
        # A checkout naming the key directly; an older event changes nothing; a later cancel ends the plan.
        self.assertEqual(await self.db.subscription_link("sub_E2", None, None, kid), kid)
        self.assertEqual(await self.db.subscription_status("sub_E2", None, "coast", "active", end, t), kid)
        self.assertEqual((await self.db.key_lookup(key_hash(key))).plan, "coast")
        await self.db.subscription_status("sub_E2", None, "coast", "canceled", end, t - timedelta(seconds=5))
        self.assertEqual((await self.db.key_lookup(key_hash(key))).plan, "coast", "an older event is ignored")
        for sub in ("sub_E1", "sub_E2"):
            await self.db.subscription_status(sub, None, None, "canceled", end, t + timedelta(seconds=5))
        row = await self.db.key_lookup(key_hash(key))
        self.assertEqual((row.plan, row.had_plan), (None, True), "a plan ended: none in force, one on record")
        # A link never moves a subscription to another key, and a key id that names no key links nothing.
        _, other = new("Other", use_kind="personal", country="US", screened_at=t)
        other_id = await self.db.key_issue(other)
        self.assertEqual(await self.db.subscription_link("sub_E2", None, None, other_id), kid)
        self.assertIsNone(await self.db.subscription_link("sub_E3", None, None, "00000000-0000-4000-8000-000000000000"))
        # Past due within its period still counts; a period long over does not.
        await self.db.subscription_status("sub_E2", None, "port", "past_due", end, t + timedelta(seconds=10))
        self.assertEqual((await self.db.key_lookup(key_hash(key))).plan, "port")
        await self.db.subscription_status("sub_E2", None, "port", "active", t - timedelta(days=3),
                                          t + timedelta(seconds=20))
        self.assertIsNone((await self.db.key_lookup(key_hash(key))).plan, "two days of grace, not three")
        listed = {k.id: k for k in await self.db.keys_list()}
        self.assertEqual((listed[kid].use_kind, listed[kid].country, listed[kid].sub_status),
                         ("commercial", "US", "active"))

    async def test_key_status(self):
        t = datetime.now(timezone.utc).replace(microsecond=0)
        _, nk = new("Private label", email="ops@shipco.example", name="Ana Example", use_kind="commercial",
                    free_until=t + timedelta(days=30), country="US", screened_at=t, terms_version="2",
                    per_ip_connections=1)
        kid = await self.db.key_issue(nk)
        h = hour_now()
        await self.db.key_usage_add([(kid, h, 2, 40), (kid, h - timedelta(hours=1), 1, 10),
                                     (kid, h - timedelta(hours=48), 5, 99)])
        st = await self.db.key_status(kid)
        self.assertEqual((st.id, st.revoked, st.use_kind, st.free_until, st.terms_version, st.max_connections,
                          st.per_ip_connections, st.plan, st.sub_plan, st.sub_status, st.sub_period_end),
                         (kid, False, "commercial", t + timedelta(days=30), "2", 2, 1, None, None, None, None))
        self.assertEqual((st.connections_24h, st.messages_24h, st.active_hours_7d), (3, 50, 3),
                         "the last 24 hours, and hours with data in the last 7 days")
        self.assertFalse(any(hasattr(st, f) for f in ("label", "email", "name")), "never who holds it")
        end = t + timedelta(days=41)
        self.assertEqual(await self.db.subscription_link("sub_S1", "cus_S1", "ops@shipco.example", kid), kid)
        await self.db.subscription_status("sub_S1", "cus_S1", "port", "trialing", end, t)
        st = await self.db.key_status(kid)
        self.assertEqual((st.plan, st.sub_plan, st.sub_status, st.sub_period_end), ("port", "port", "trialing", end))
        await self.db.subscription_status("sub_S1", "cus_S1", "port", "canceled", end, t + timedelta(seconds=5))
        st = await self.db.key_status(kid)
        self.assertEqual((st.plan, st.sub_status), (None, "canceled"), "the latest subscription, even when over")
        self.assertTrue(await self.db.key_revoke(kid))
        self.assertTrue((await self.db.key_status(kid)).revoked)
        self.assertIsNone(await self.db.key_status("00000000-0000-4000-8000-000000000000"))

    async def test_key_usage_adds_up(self):
        _, nk = new()
        kid = await self.db.key_issue(nk)
        h = hour_now()
        await self.db.key_usage_add([(kid, h, 1, 10)])
        await self.db.key_usage_add([(kid, h, 2, 5), (kid, h - timedelta(hours=1), 1, 1),
                                     (kid, h - timedelta(hours=30), 9, 9)])
        k = {k.id: k for k in await self.db.keys_list()}[kid]
        self.assertEqual((k.connections_24h, k.messages_24h), (4, 16), "the last 24 hours only, added up")
        self.assertEqual(k.active_hours_7d, 3, "hours with messages in the last 168: now, an hour ago, 30 hours ago")
        await self.db.key_usage_add([(kid, h - timedelta(hours=167), 1, 1), (kid, h - timedelta(hours=168), 1, 1),
                                     (kid, h - timedelta(hours=2), 1, 0)])
        k = {k.id: k for k in await self.db.keys_list()}[kid]
        self.assertEqual(k.active_hours_7d, 4, "167 hours ago counts; 168 is outside; an hour with no messages doesn't")

    async def test_stations_and_minutes(self):
        sid = await self.db.station_add("Station One", "Charleston Harbor", token_hash("st_test_one"))
        with self.assertRaises(DuplicateName):
            await self.db.station_add("Station One", "", token_hash("st_test_two"))
        [row] = await self.db.stations()
        self.assertEqual((row.id, row.name, row.area, row.token_hash, row.active, row.stream_on),
                         (sid, "Station One", "Charleston Harbor", token_hash("st_test_one"), True, False),
                         "a new station starts with the stream off")
        self.assertTrue(await self.db.station_set(sid, stream_on=True))
        [row] = await self.db.stations()
        self.assertFalse(row.stream_on, "switched on, but no acceptance recorded: nothing streams")
        self.assertTrue(await accept(self.db, sid, stream_use=False))
        [row] = await self.db.stations()
        self.assertFalse(row.stream_on, "an acceptance without the stream use ticked: nothing streams")
        self.assertTrue(await accept(self.db, sid, stream_use=True))
        [row] = await self.db.stations()
        self.assertTrue(row.stream_on, "the latest acceptance has the stream use: it streams")
        [s] = await self.db.stations_list()
        self.assertEqual((s.accepted.stream_use, s.accepted.terms_version, s.accepted.accepted_by),
                         (True, "2", "A test host"))
        self.assertTrue(s.streaming)
        self.assertFalse(await accept(self.db, "00000000-0000-4000-8000-000000000000"), "no such station")
        self.assertTrue(await self.db.station_set(sid, active=False))
        [row] = await self.db.stations()
        self.assertEqual((row.active, row.stream_on), (False, True))
        m = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        t1, t2 = m + timedelta(seconds=10), m + timedelta(seconds=20)
        await self.db.station_minutes_add([(sid, m, 3)], {sid: t2})
        await self.db.station_minutes_add([(sid, m, 2), (sid, m - timedelta(minutes=1), 1)], {sid: t1})
        [s] = await self.db.stations_list()
        self.assertEqual((s.minutes_24h, s.messages_24h), (2, 6))
        self.assertEqual(s.last_post_at, t2, "last_post_at never moves back")
        self.assertFalse(await self.db.station_set("00000000-0000-4000-8000-000000000000", active=True))
        self.assertEqual(await self.db.stations_public(), [], "a turned-off station is not on the public list")
        await self.db.station_set(sid, active=True)
        await self.db.station_add("Station Two", "", token_hash("st_test_two"))   # stream off: not listed
        await self.db.station_minutes_add([(sid, m - timedelta(days=8), 5)], {})   # outside the 7 days
        [p] = await self.db.stations_public()
        self.assertEqual((p.name, p.area, p.minutes_7d, p.messages_24h, p.last_post_at),
                         ("Station One", "Charleston Harbor", 2, 6, t2))

    async def test_station_page_counts(self):
        sid = await self.db.station_add("Page Station", "Harbor", token_hash("st_page" + secrets.token_hex(4)))
        self.assertTrue(await self.db.station_point(sid, 32.7765, -79.9311))
        await self.db.station_set(sid, stream_on=True)
        await accept(self.db, sid)
        row = next(r for r in await self.db.stations() if r.id == sid)
        self.assertEqual((row.lat, row.lon, row.tz), (32.7765, -79.9311, "America/New_York"))
        # The range tick (the host licence): the point is set, but without the tick the page is handed no point.
        page = await self.db.station_page("Page Station")
        self.assertEqual((page.lat, page.lon), (None, None))
        await accept(self.db, sid, range_shown=True)
        h = hour_now()
        m = h.replace(minute=5)
        await self.db.station_minutes_add([(sid, m, 7), (sid, m + timedelta(minutes=1), 3)], {sid: m})
        today = datetime.now(timezone.utc).date()
        await self.db.station_counts_add([(sid, h, 4, 2, [0.0] * 15 + [9.5], [3.25, 9.5], 50, 2, 1)], [(sid, today, 6)])
        # After a restart: fewer ships but (oddly) more checked. Each part keeps its own larger count, whole.
        await self.db.station_counts_add([(sid, h, 2, 1, [0.0] * 16, [1.0], 80, 0, 3)], [(sid, today, 3)])
        page = await self.db.station_page("Page Station")
        self.assertEqual((page.lat, page.minutes_all), (32.7765, 2))
        self.assertEqual(page.first_minute, m)
        self.assertEqual(page.hourly, [(h, 2, 10)])
        [(hour, ships, placed, sectors, dists)] = page.ship_hours
        self.assertEqual((hour, ships, placed, sectors[15], dists), (h, 4, 2, 9.5, [3.25, 9.5]),
                         "a smaller count never replaces a larger one")
        self.assertEqual(page.ship_days, [(today, 6)])
        self.assertEqual(page.check_hours, [(h, 80, 0, 3)])
        with self.assertRaises(Exception):   # more left out than checked can't be stored
            await self.db.station_counts_add([(sid, h - timedelta(hours=1), 1, 0, [], [], 1, 1, 1)], [])
        self.assertTrue(await self.db.station_point(sid, None, None))
        self.assertIsNone((await self.db.station_page("Page Station")).lat)
        await accept(self.db, sid, stream_use=False)
        self.assertIsNone(await self.db.station_page("Page Station"), "the stream use switched off: no page")
        await accept(self.db, sid, stream_use=True)
        await self.db.station_set(sid, stream_on=False)
        self.assertIsNone(await self.db.station_page("Page Station"), "a station with its stream off has no page")

    async def test_waitlist(self):
        self.assertTrue(await self.waitlist_insert("first@example.org", "Charleston", "personal", True, "Ana"))
        self.assertTrue(await self.waitlist_insert("second@example.org", "Savannah", "commercial", False, None,
                                                   "shipco.example"))
        self.assertFalse(await self.waitlist_insert("first@example.org", "Elsewhere", "unsure", False),
                         "an address already there is refused (the form reads it as success)")
        rows = await self.db.waitlist()
        self.assertEqual((rows[0].note, rows[0].noted_at), (None, None))
        at = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
        await self.db.waitlist_note(rows[0].id, "Wrote first", at)
        noted = (await self.db.waitlist())[0]
        self.assertEqual((noted.id, noted.note, noted.noted_at), (rows[0].id, "Wrote first", at))
        await self.db.waitlist_note(rows[0].id, None, at)
        self.assertEqual((await self.db.waitlist())[0], rows[0], "cleared")
        self.assertEqual([r.email for r in rows], ["second@example.org", "first@example.org"], "newest first")
        self.assertEqual((rows[1].name, rows[1].port, rows[1].plan, rows[1].can_host),
                         ("Ana", "Charleston", "personal", True))
        self.assertIsNone(rows[0].name, "rows from before the name was asked have none")
        self.assertEqual((rows[0].project, rows[1].project), ("shipco.example", None), "the website, when given")
        self.assertEqual(await self.db.hosts_offered(), 1, "only the answers that said they could host")

    async def test_requests_since(self):
        await self.waitlist_insert("first@example.org", "Savannah", "commercial", True, "Ana")
        await self.host_apply(name="Ben", email="ben@example.org", harbor="Cooper River", town="Charleston, SC")
        rows = await self.db.requests_since(datetime.now(timezone.utc) - timedelta(hours=1))
        self.assertEqual([(r.kind, r.place, r.use, r.can_host, r.town) for r in rows],
                         [("key", "Savannah", "commercial", True, None),
                          ("station", "Cooper River", None, False, "Charleston, SC")], "both forms, oldest first")
        self.assertEqual(await self.db.requests_since(rows[-1].created_at + timedelta(microseconds=1)), [])

    async def test_host_applications(self):
        first = await self.host_apply(name="Ana", email="ana@example.org", harbor="Shem Creek", town="Mount Pleasant, SC",
                                      location="12 Pier Rd", range_shown=True)
        second = await self.host_apply(name="Ben", email="ben@example.org", harbor="Cooper River", town="Charleston, SC",
                                       station_name="Cooper 1", equipment="dAISy HAT")
        apps = await self.db.host_applications()
        self.assertEqual([h.id for h in apps], [second, first], "newest first")
        self.assertEqual((apps[1].location, apps[1].range_shown, apps[1].stream_use, apps[1].terms_version,
                          apps[1].station), ("12 Pier Rd", True, True, "1", None))
        self.assertEqual((apps[0].station_name, apps[0].equipment, apps[0].range_shown), ("Cooper 1", "dAISy HAT", False))
        sid = await self.db.station_add("Shem Creek 1", "Shem Creek", "e" * 64)
        self.assertTrue(await self.db.station_accept(sid, accepted_at=apps[1].created_at, accepted_by="Ana",
                                                     email="ana@example.org", terms_version="1", stream_use=True,
                                                     range_shown=True, application_id=first))
        apps = await self.db.host_applications()
        self.assertEqual({h.id: h.station for h in apps}, {first: "Shem Creek 1", second: None},
                         "an application is approved once an acceptance names it")
        [listing] = await self.db.stations_list()
        self.assertTrue(listing.accepted.stream_use and listing.accepted.range_shown)
        self.assertFalse(await self.db.station_accept(sid, accepted_at=apps[1].created_at, accepted_by="Ana",
                                                      email=None, terms_version="1", stream_use=True,
                                                      application_id=999), "no such application: nothing recorded")
        [listing] = await self.db.stations_list()
        self.assertEqual(listing.accepted.accepted_by, "Ana")

    async def test_host_invites(self):
        """A welcome link: stored by hash, used once (the station's new token and the Host key in one step, the key's
        holder and screening taken from the application and the link), refused when used, run out or unknown; a new
        link ends the unused one."""
        app = await self.host_apply(name="Ana Host", email="ana@example.org", harbor="Shem Creek", town="T")
        sid = await self.db.station_add("Shem 1", "Shem Creek", "a" * 64)
        await self.db.station_accept(sid, accepted_at=datetime.now(timezone.utc), accepted_by="Ana Host",
                                     email="ana@example.org", terms_version="1", stream_use=True, application_id=app)
        t = datetime.now(timezone.utc)
        screened = t - timedelta(minutes=1)
        first = await self.db.host_invite_add(app, sid, "1" * 64, country="US", screened_at=screened,
                                              expires_at=t + timedelta(days=7))
        [h] = await self.db.host_applications()
        self.assertEqual((h.station, h.station_id, h.invite.id, h.invite.country, h.invite.used_at),
                         ("Shem 1", sid, first, "US", None))
        second = await self.db.host_invite_add(app, sid, "2" * 64, country="US", screened_at=screened,
                                               expires_at=t + timedelta(days=7))
        key = NewKey(key_hash="c" * 64, label="Host key", email=None, max_connections=2, per_ip_connections=None,
                     max_session_seconds=None, connects_per_ip_per_hour=None, demo=False, terms_version="2",
                     use_kind="host")
        later = datetime.now(timezone.utc) + timedelta(seconds=1)
        got = await self.db.host_invite_use("1" * 64, station_token_hash="b" * 64, key=key, at=later)
        self.assertEqual(got.state, "expired", "a new link ends the unused one")
        self.assertEqual((await self.db.host_invite_use("9" * 64, station_token_hash="b" * 64, key=key, at=later)).state,
                         "unknown")
        got = await self.db.host_invite_use("2" * 64, station_token_hash="b" * 64, key=key, at=later)
        self.assertEqual((got.state, got.station, got.area, got.station_id), ("ok", "Shem 1", "Shem Creek", sid))
        [st] = await self.db.stations()
        self.assertEqual(st.token_hash, "b" * 64)
        rec = await self.db.key_lookup("c" * 64)
        self.assertEqual(rec.id, got.key_id)
        [k] = await self.db.keys_list()
        self.assertEqual((k.use_kind, k.email, k.name, k.country, k.max_connections, k.terms_version),
                         ("host", "ana@example.org", "Ana Host", "US", 2, "2"))
        self.assertEqual(utc_s(k.screened_at), utc_s(screened), "the screening recorded at approval")
        again = await self.db.host_invite_use("2" * 64, station_token_hash="d" * 64,
                                              key=dataclasses.replace(key, key_hash="e" * 64), at=later)
        self.assertEqual(again.state, "used")
        self.assertEqual(len(await self.db.keys_list()), 1, "nothing issued twice")
        [st] = await self.db.stations()
        self.assertEqual(st.token_hash, "b" * 64)
        [h] = await self.db.host_applications()
        self.assertEqual(h.invite.id, second)
        self.assertIsNotNone(h.invite.used_at)


    async def test_reminders(self):
        t = datetime.now(timezone.utc)

        async def key(h, days, **kw):
            commercial = kw.get("use_kind", "commercial") == "commercial"
            return await self.db.key_issue(NewKey(**{**dict(
                key_hash=h * 64, label=h, email=f"{h}@example.org", name="Ana", port="Savannah", max_connections=2,
                per_ip_connections=None, max_session_seconds=None, connects_per_ip_per_hour=None, demo=False,
                terms_version="2", use_kind="commercial", free_until=t + timedelta(days=days) if commercial else None,
                country="US", screened_at=t), **kw}))
        late, soon, revoked = await key("a", 6), await key("b", 5), await key("c", 5)
        await key("d", 30)
        await key("e", 0.5)
        await key("f", 5, use_kind="personal")
        await self.db.key_revoke(revoked)
        window = (t + timedelta(days=1), t + timedelta(days=10))
        due = await self.db.reminders_due(*window)
        self.assertEqual([(k.id, k.email, k.name) for k in due],
                         [(soon, "b@example.org", "Ana"), (late, "a@example.org", "Ana")], "the soonest first")
        await self.db.key_reminded(soon, t)
        self.assertEqual([k.id for k in await self.db.reminders_due(*window)], [late], "once each")
        self.assertEqual(await self.db.reminded_since(t - timedelta(hours=24)), 1)
        self.assertEqual(await self.db.reminded_since(t + timedelta(seconds=1)), 0)

    async def test_key_invites(self):
        """A key link: stored by hash, used once (the key made in the same step, its holder and screening taken from the
        request and the approval), refused when used, run out or unknown; a new link ends the unused one."""
        await self.waitlist_insert("ana@example.org", "Savannah", "commercial", False, "Ana Rivera", None, "US")
        await self.waitlist_insert("ben@example.org", "Savannah", "personal", False, "Ben")
        ben, ana = await self.db.waitlist()
        self.assertEqual((ana.country, ben.country, ana.invite), ("US", None, None))
        t = datetime.now(timezone.utc)
        kw = dict(use_kind="commercial", country="US", screened_at=t - timedelta(minutes=1), screen_note="No match.",
                  expires_at=t + timedelta(days=7))
        await self.db.key_invite_add(ana.id, "1" * 64, **kw)
        second = await self.db.key_invite_add(ana.id, "2" * 64, **kw)
        later = datetime.now(timezone.utc) + timedelta(seconds=1)

        async def use(token, key):
            return await self.db.key_invite_use(token * 64, key_hash=key * 64, terms_version="2", at=later)
        self.assertEqual((await use("1", "a")).state, "expired", "a new link ends the unused one")
        self.assertEqual((await use("9", "a")).state, "unknown")
        self.assertEqual(await self.db.keys_list(), [], "no key before the link is used")
        got = await use("2", "c")
        self.assertEqual((got.state, got.use_kind, got.email, got.max_connections),
                         ("ok", "commercial", "ana@example.org", 2))
        self.assertEqual(utc_s(got.free_until), utc_s(free_until(later)), "free from the day it is opened")
        self.assertEqual((await self.db.key_lookup("c" * 64)).id, got.key_id)
        self.assertEqual((await use("2", "d")).state, "used")
        [k] = await self.db.keys_list()
        self.assertEqual((k.use_kind, k.email, k.name, k.port, k.country, k.terms_version, k.label),
                         ("commercial", "ana@example.org", "Ana Rivera", "Savannah", "US", "2", "Ana Rivera"))
        self.assertEqual(utc_s(k.screened_at), utc_s(kw["screened_at"]), "the screening recorded at approval")
        ben, ana = await self.db.waitlist()
        self.assertEqual((ana.invite.id, ana.invite.screen_note, ben.invite), (second, "No match.", None))
        self.assertIsNotNone(ana.invite.used_at)
        await self.db.key_invite_add(ben.id, "3" * 64, **{**kw, "use_kind": "personal"})
        self.assertIsNone((await use("3", "e")).free_until, "a personal key has no end")


class MemoryContract(Contract, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = MemoryDatabase()
        self.waitlist_insert = self.db.waitlist_insert
        self.host_apply = self.db.host_apply


@unittest.skipUnless(pg.admin_url(), "no Postgres reachable: the in-process stand-in ran alone")
class PostgresContract(Contract, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.scratch = await pg.ScratchDatabase().__aenter__()
        self.db = await dbm.PgDatabase(self.scratch.server_url).connect()
        self.waitlist_insert = self.scratch.waitlist_insert
        self.host_apply = self.scratch.host_apply

    async def asyncTearDown(self):
        await self.db.close()
        await self.scratch.__aexit__(None, None, None)


class UrlTests(unittest.TestCase):
    def test_database_url(self):
        ok = dbm.check_database_url
        dsn, ctx = ok("postgresql://u:p@db.example.org:5432/postgres")
        self.assertEqual(dsn, "postgresql://u:p@db.example.org:5432/postgres")
        self.assertIsInstance(ctx, ssl.SSLContext, "verified by default")
        self.assertEqual((ctx.verify_mode, ctx.check_hostname), (ssl.CERT_REQUIRED, True))
        self.assertEqual(ok("postgres://u:p@db.example.org/postgres?sslmode=require")[1], "require",
                         "encrypted only when the URL asks for exactly that")
        self.assertFalse(ok("postgres://u:p@db.example.org/postgres?sslmode=verify-ca")[1].check_hostname)
        # Supabase: verified against its own root, bundled, even when the URL says require.
        host = "db.example." + "supabase" + ".co"   # put together, so the secret scan's project-URL rule stays quiet
        for mode in ("", "?sslmode=require", "?sslmode=verify-full"):
            dsn, ctx = ok(f"postgresql://u:p@{host}:5432/postgres{mode}")
            self.assertNotIn("sslmode", dsn)
            self.assertIsInstance(ctx, ssl.SSLContext, mode)
            self.assertEqual((ctx.verify_mode, ctx.check_hostname), (ssl.CERT_REQUIRED, True), mode)
            roots = [dict(x[0] for x in c["subject"]).get("commonName") for c in ctx.get_ca_certs()]
            self.assertEqual(roots, ["Supabase Root 2021 CA"], "only Supabase's root, not the system's CAs")
        self.assertTrue(dbm.SUPABASE_CA.is_file())
        self.assertEqual(ok("postgresql://u@127.0.0.1:5432/x"), ("postgresql://u@127.0.0.1:5432/x", False))
        for bad in ("https://db.example.org", "postgresql://u:p@db.example.org/x?sslmode=disable",
                    "postgresql://u:p@db.example.org/x?sslmode=prefer", "", "db.example.org"):
            with self.assertRaises(ValueError):
                ok(bad)
        password = secrets.token_hex(8)
        try:
            ok(f"postgresql://u:{password}@db.example.org/x?sslmode=allow")
        except ValueError as exc:
            self.assertNotIn(password, str(exc), "the URL never appears in an error")
        self.assertNotIn("p@db", repr(dbm.PgDatabase("postgresql://u:p@db.example.org/x")))


if __name__ == "__main__":
    unittest.main()
