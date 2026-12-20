# Keys

**Keys are issued by the operator, never by this server.** The server has no endpoint to create, list or revoke a
key, and no admin credential for the database that holds them. Ask the operator of the stream you connect to for a
key; they issue it, show it to you once, and can revoke it.

What the server holds is a low-privilege key (`STREAM_DB_KEY`) that can call exactly two Postgres functions over
PostgREST, each answering only for the SHA-256 of a key a client presented:

| Function | Body | Answer |
|---|---|---|
| `stream_key_check` | `{"p_key_hash": "<sha256 hex>"}` | `[]`, or one row: `id`, `max_connections`, `per_ip_connections`, `max_session_seconds`, `revoked` |
| `stream_key_seen` | `{"p_key_hash": "<sha256 hex>"}` | nothing; records that the key was used (at most once a minute) |

The server never sends a key itself anywhere, never logs it, and names a key in its logs only by its row `id`.

- Answers are cached for a minute per key; keys in use are re-checked every 30 seconds, so a revoked key's open
  sockets close within about a minute.
- If the database cannot be reached, a key already known keeps its last answer, so connected subscribers are not
  dropped; a key not seen recently is told to try again shortly.
- `max_connections` (2 if unset), `per_ip_connections` and `max_session_seconds` (no limit if unset) are enforced at
  connect time ([PROTOCOL.md](PROTOCOL.md), Limits).

An operator running their own copy provides the two functions in their own database, with the key table behind
them readable by no one else. Every key is read only: a key can subscribe and nothing more.
