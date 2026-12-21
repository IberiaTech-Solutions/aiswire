# Keys

**Keys are issued by the operator, on the server's own admin page.** Ask the operator of the stream you connect to
for a key; they issue it, it is shown to them once, and they can revoke it.

## Issuing and revoking (operators)

`/admin` → **Keys** ([DEPLOY.md](DEPLOY.md) sets up the admin password). The form takes a label, the holder's name, email and
port (from the waitlist; all three blank for the demo key), the limits below and a demo flag. Every key issued to a
person carries all three, so whoever holds a key can be reached about it. The next page shows the new key **once**: `aw_` followed by 32 random bytes in
base64url. Copy it then; it cannot be shown again, because only its SHA-256 is stored (`public.stream_keys.key_hash`).
The server never logs a key; its logs name a key by its row `id`.

**Revoke** asks for a confirmation, then sets the key's `revoked_at` (the row stays, for its history). Its open
connections on this server close at once with `Api Key Is Not Valid`, and it can never connect again. A key revoked
some other way (directly in the database) is caught by the re-check below, within about a minute.

The Keys page lists every key with its limits, when it was last seen, and its use over the last 24 hours.

## Limits

Set per key; blank means none, except connections (2 by default).

| Limit | Column | What happens when it is reached |
|---|---|---|
| Connections | `max_connections` | `Too many connections for this Api Key` |
| Connections per client address | `per_ip_connections` | `Too many connections for this Api Key from this address` |
| Session length, seconds (60 to 86,400) | `max_session_seconds` | the socket is closed with the session error |
| New connections per client address per hour | `connects_per_ip_per_hour` | `Too many new connections for this Api Key from this address in the last hour; try again later` |

The exact error texts are in [PROTOCOL.md](PROTOCOL.md). Every key is read only: a key can subscribe and nothing more,
and the rules ([SUPPRESSION.md](SUPPRESSION.md)) are the same for every key.

## The demo key

One public demo key, read only, tightly limited, revocable like any other. Tick **The public demo key** when issuing
it; any limit left blank takes the demo's:

| Limit | Demo |
|---|---|
| `max_connections` | 20 |
| `per_ip_connections` | 1 |
| `max_session_seconds` | 600 |
| `connects_per_ip_per_hour` | 6 |

## How the server checks a key

- A presented key is hashed (SHA-256) and looked up in `public.stream_keys` by that hash, over the server's own
  database login (`aiswire_server`). Only the hash ever leaves the server.
- Answers are cached for a minute per key; keys in use are re-checked every 30 seconds, so a key revoked outside
  `/admin` has its open sockets closed within about a minute.
- If the database cannot be reached, a key already known keeps its last answer, so connected subscribers are not
  dropped; a key not seen recently is told to try again shortly.
- `last_seen_at` is written at most once a minute per key. Each key's connections and messages are counted per UTC
  hour into `public.key_usage`, written once a minute.

## What the server's database login can do

`aiswire_server` reads the seven tables; inserts stations, keys, minutes and usage; updates a key's `revoked_at` and
`last_seen_at`, a station's switches, its point and last post, and adds to the counts. It deletes nothing and can touch no other
table. The public (publishable) key can only insert into the waitlist. `tests/test_migration.py` checks all of it.
