# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keys (aiswire/keys.py): the key's shape, the cache, an outage, forgetting a revoked key, and the once-a-minute
touch, against the in-process database."""
from __future__ import annotations

import re
import unittest

from aiswire import keys as k
from aiswire.db import NewKey
from aiswire.protocol import ERR_KEY, ERR_KEY_UNVERIFIED
from tests.fake_db import FlakyDatabase, MemoryDatabase


def nk(key: str, **kw) -> NewKey:
    args = dict(key_hash=k.key_hash(key), label="t", email=None, max_connections=2, per_ip_connections=None,
                max_session_seconds=None, connects_per_ip_per_hour=None, demo=False)
    args.update(kw)
    return NewKey(**args)


class KeysTests(unittest.IsolatedAsyncioTestCase):
    def test_new_key_shape(self):
        key = k.new_key()
        self.assertRegex(key, r"^aw_[A-Za-z0-9_-]{43}$", "aw_ and 32 random bytes, base64url")
        self.assertNotEqual(key, k.new_key())
        self.assertEqual(len(k.key_hash(key)), 64)
        self.assertIsNotNone(re.fullmatch(r"[0-9a-f]{64}", k.key_hash(key)))

    async def test_cache_outage_forget_touch(self):
        db = FlakyDatabase(MemoryDatabase())
        good, revoked = k.new_key(), k.new_key()
        gid = await db.key_issue(nk(good, max_connections=3, connects_per_ip_per_hour=6, demo=True))
        rid = await db.key_issue(nk(revoked))
        await db.key_revoke(rid)
        t = [0.0]
        keys = k.Keys(db, clock=lambda: t[0])
        rec, err = await keys.check(good)
        self.assertIsNone(err)
        self.assertEqual((rec.id, rec.max_connections, rec.connects_per_ip_per_hour, rec.demo), (gid, 3, 6, True))
        self.assertEqual(await keys.check(k.new_key()), (None, ERR_KEY))
        self.assertEqual(await keys.check(revoked), (None, ERR_KEY))
        lookups = lambda: sum(1 for name, _ in db.inner.calls if name == "key_lookup")  # noqa: E731
        n = lookups()
        await keys.check(good)
        self.assertEqual(lookups(), n, "cached within a minute")
        self.assertFalse(any(good in repr(args) for _, args in db.inner.calls), "only the hash reaches the database")

        await db.key_revoke(gid)
        self.assertIsNotNone((await keys.check(good))[0], "still cached")
        keys.forget(gid)
        self.assertEqual(await keys.check(good), (None, ERR_KEY), "forgotten: asked again, now revoked")

        t[0] = k.KEY_CACHE_S + 1
        db.down = True
        self.assertEqual(await keys.check(good), (None, ERR_KEY), "an outage keeps the last answer for a known key")
        self.assertEqual(await keys.check(k.new_key()), (None, ERR_KEY_UNVERIFIED), "an unknown key during one: retry")
        await keys.touch(gid)   # a failing touch is logged, never raised
        db.down = False
        self.assertTrue(keys.touch_due("k1"))
        self.assertFalse(keys.touch_due("k1"), "at most once a minute")
        t[0] += k.TOUCH_S
        self.assertTrue(keys.touch_due("k1"))

    def test_rows(self):
        class Row:
            id, max_connections, per_ip_connections, max_session_seconds = "x", None, None, None
            connects_per_ip_per_hour, demo, revoked = None, False, False
        self.assertEqual(k.record_from_row(Row()), k.KeyRecord("x", k.DEFAULT_MAX_CONNECTIONS))
        Row.max_connections, Row.per_ip_connections, Row.max_session_seconds = 1, 1, 600
        Row.connects_per_ip_per_hour, Row.demo, Row.revoked = 6, True, True
        self.assertEqual(k.record_from_row(Row()), k.KeyRecord("x", 1, 1, 600, True, 6, True))


if __name__ == "__main__":
    unittest.main()
