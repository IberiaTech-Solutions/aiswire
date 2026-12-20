# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keys (aiswire/keys.py): the cache, an outage, the once-a-minute touch, and PostgREST's RPC shape against a local
fake."""
from __future__ import annotations

import unittest

from aiswire import keys as k
from aiswire.protocol import ERR_KEY, ERR_KEY_UNVERIFIED
from tests.fake_postgrest import DB_KEY, FakePostgrest, new_key


class MemoryStore:
    def __init__(self):
        self.rows: dict[str, k.KeyRecord] = {}
        self.lookups = 0
        self.seen_hashes: list[str] = []
        self.down = False

    async def lookup(self, h):
        self.lookups += 1
        if self.down:
            raise ConnectionError("down")
        return self.rows.get(h)

    async def seen(self, h):
        self.seen_hashes.append(h)


class KeysTests(unittest.IsolatedAsyncioTestCase):
    async def test_cache_outage_touch(self):
        good, revoked = new_key(), new_key()
        store = MemoryStore()
        store.rows[k.key_hash(good)] = k.KeyRecord("id-good", 2)
        store.rows[k.key_hash(revoked)] = k.KeyRecord("id-revoked", 2, revoked=True)
        t = [0.0]
        keys = k.Keys(store, clock=lambda: t[0])
        rec, err = await keys.check(good)
        self.assertIsNone(err)
        self.assertEqual(rec.max_connections, 2)
        self.assertEqual(await keys.check(new_key()), (None, ERR_KEY))
        self.assertEqual(await keys.check(revoked), (None, ERR_KEY))
        n = store.lookups
        await keys.check(good)
        self.assertEqual(store.lookups, n, "cached within a minute")
        t[0] = k.KEY_CACHE_S + 1
        store.down = True
        rec, err = await keys.check(good)
        self.assertIsNotNone(rec, "an outage keeps the last answer for a known key")
        self.assertEqual(await keys.check(new_key()), (None, ERR_KEY_UNVERIFIED), "an unknown key during one: retry")
        store.down = False
        self.assertTrue(keys.touch_due("k1"))
        self.assertFalse(keys.touch_due("k1"), "at most once a minute")
        t[0] += k.TOUCH_S
        self.assertTrue(keys.touch_due("k1"))

    def test_rows_and_url(self):
        r = k.record_from_row({"id": "x", "max_connections": None, "per_ip_connections": None,
                               "max_session_seconds": None, "revoked": False})
        self.assertEqual(r, k.KeyRecord("x", k.DEFAULT_MAX_CONNECTIONS, None, None, False))
        r = k.record_from_row({"id": "y", "max_connections": 1, "per_ip_connections": 1, "max_session_seconds": 600,
                               "revoked": True})
        self.assertEqual(r, k.KeyRecord("y", 1, 1, 600, True))
        self.assertEqual(k.check_db_url("https://db.example.org/"), "https://db.example.org")
        self.assertEqual(k.check_db_url("http://127.0.0.1:5555"), "http://127.0.0.1:5555")
        for bad in ("http://db.example.org", "ftp://x", "", "db.example.org"):
            with self.assertRaises(ValueError):
                k.check_db_url(bad)

    async def test_postgrest_rpc_shape(self):
        fake = FakePostgrest()
        url = await fake.start()
        key, revoked = new_key(), new_key()
        fake.add(key, max_connections=3, per_ip_connections=1, max_session_seconds=600)
        fake.add(revoked, revoked=True)
        store = k.PostgrestKeys(url, DB_KEY)
        try:
            rec = await store.lookup(k.key_hash(key))
            self.assertEqual((rec.max_connections, rec.per_ip_connections, rec.max_session_seconds, rec.revoked),
                             (3, 1, 600, False))
            self.assertTrue((await store.lookup(k.key_hash(revoked))).revoked)
            self.assertIsNone(await store.lookup("c" * 64))
            await store.seen(k.key_hash(key))
            fn, body, headers = fake.calls[0]
            self.assertEqual(fn, "stream_key_check")
            self.assertEqual(body, {"p_key_hash": k.key_hash(key)}, "only the hash ever leaves the server")
            self.assertEqual(headers["apikey"], DB_KEY)
            self.assertEqual(headers["Authorization"], f"Bearer {DB_KEY}")
            self.assertEqual(fake.calls[-1][:2], ("stream_key_seen", {"p_key_hash": k.key_hash(key)}))
            self.assertNotIn(key, repr(fake.calls), "the key itself is never sent")
            self.assertNotIn(DB_KEY, repr(store))
            fake.down = True
            with self.assertRaises(RuntimeError):
                await store.lookup(k.key_hash(key))
        finally:
            await store.close()
        wrong = k.PostgrestKeys(url, "test-wrong-db-key")
        fake.down = False
        try:
            with self.assertRaises(RuntimeError):
                await wrong.lookup(k.key_hash(key))
        finally:
            await wrong.close()
            await fake.stop()


if __name__ == "__main__":
    unittest.main()
