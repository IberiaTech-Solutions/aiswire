# Keys

**Keys are issued by the operator, on the server's own admin page.** Ask the operator of the stream you connect to
for a key; they issue it, it is shown to them once, and they can revoke it.

## Approving a request (operators)

Requests from [aiswire.com/key](https://aiswire.com/key) wait on `/admin` → **Waitlist**, each with its country and the
server's sanctions check. **Approve and send the key link** records the approval and emails the person a link, never a
key ([aiswire/key_invites.py](../aiswire/key_invites.py)). The link opens `aiswire.com/key/welcome`; its button calls
`POST /v1/key/reveal`, which makes the key and shows it **once**. Until then no key exists. A link works once, for 7
days, and only its SHA-256 is stored (`public.key_invites`). **Send a new link** ends the unused one. If the email can't
go, `/admin` shows the link once, to send by hand. A commercial key's free period starts when the link is used.

**The sanctions check** ([aiswire/screening.py](../aiswire/screening.py)). The server fetches OFAC's published lists
(SDN and consolidated, with their aliases) once a day, keeps them in memory, and compares the name and the website or
project with every person and organization on them. No name leaves the server. With no match, one press approves. A near
match is listed with its score, and the operator must search OFAC's site and tick that it isn't them. The same tick is
asked when the name is one word or not in Latin letters, or when the lists are missing or over four days old. The check
is made again when Approve is pressed, and its result is recorded with the approval (`screen_note`). It is a help to the
operator, not legal advice, and it can miss a name.

**Your note.** Each request has a note of up to 1,000 characters, for what you wrote to the person and what you
promised. Only `/admin` shows it, nobody is emailed, and saving it empty removes it (`waitlist.note`, `noted_at`).

**Asked before?** A waiting request lists earlier requests and keys with the same name, or the same inbox (a `+tag`, and
Gmail's dots, ignored). Only the operator sees it, and it blocks nothing: two people can share a name.

**The reminder** ([aiswire/reminders.py](../aiswire/reminders.py)). A commercial key's holder who has never subscribed
gets one email about 7 days before the free period ends, with the subscribe links. At most 50 go out in 24 hours; when
more are waiting, sending starts up to 10 days before. `stream_keys.reminded_at` records it.

## Issuing by hand and revoking (operators)

`/admin` → **Keys**. The form takes a label, the holder's name, email and
port (from the waitlist; all three blank for the demo key), the limits below and a demo flag. Every key issued to a
person carries all three, so whoever holds a key can be reached about it. The next page shows the new key **once**: `aw_` followed by 32 random bytes in
base64url. Copy it then; it cannot be shown again, because only its SHA-256 is stored (`public.stream_keys.key_hash`).
The server never logs a key; its logs name a key by its row `id`.

**Revoke** asks for a confirmation, then sets the key's `revoked_at` (the row stays, for its history). Its open
connections on this server close at once with `Api Key Is Not Valid`, and it can never connect again. A key revoked
some other way (directly in the database) is caught by the re-check below, within about a minute.

The Keys page lists every key with its limits, when it was last seen, and its use over the last 24 hours.

**Logging in.** Failed logins are limited per client address and from every address together. A browser that has
logged in before keeps a signed device cookie for 180 days, and the limit on every address together doesn't apply
to it, so nobody can lock the operator out by failing logins from many addresses. Logging out ends the session on
this server; changing `ADMIN_SESSION_SECRET` ends every session and device cookie at once.

## Uses, the screen, and the free period (DRAFT: charging branch, until terms version 2)

Every key but the demo key is issued for one use (`use_kind`), recorded with the holder's country and the time of the
screen ([aiswire/plans.py](../aiswire/plans.py)):

| Use | Connections at issue | Ends |
|---|---|---|
| `personal` | 1 | Never. Never for commercial use. |
| `host` | 2 | Never, while the host's station is on watch. |
| `commercial` | 2 | 30 days after issue (`free_until`), unless a paid plan is in force. |

**The screen.** Issuing by hand, /admin refuses the key until the operator ticks that they searched the name and the company
on OFAC's Sanctions List Search with no match. It also refuses any key to a holder in China (with Hong Kong and
Macau), Cuba, Iran, North Korea, Russia, Syria or Venezuela. For Ukraine, the operator refuses Crimea, Donetsk and
Luhansk by region.

**Paid plans.** Port gives 2 connections and Coast 10; a key's own `max_connections` counts if it is higher. A plan
is in force while its Stripe subscription is active, trialing or past_due, up to two days past its paid period
(`public.stripe_subscriptions`, written only by the Stripe webhook, `POST /v1/stripe`: [aiswire/billing.py](../aiswire/billing.py)).
/admin's "Key issued" page gives each commercial key's checkout links, and the keys list keeps them while the key is
unpaid. A link is the server's own, `GET /v1/subscribe/<plan>?key=<id>` (the key's `id`, never the key): each visit
makes a Stripe Checkout Session whose trial ends on the key's `free_until`, so subscribing early never charges early.
The first charge falls on the day the free period ends (or 48 hours out, if less is left; at checkout, once it has
lapsed). A key already on a plan is sent to Stripe's customer portal. The route needs `STRIPE_API_KEY`, a restricted
key that may write Checkout Sessions and read Prices. A link is meant for its holder only: whoever opens it reaches a
checkout with the holder's email filled in, so send it to the holder and nowhere else. One client address may open 10
links a minute (an IPv6 address counts by its /64), and a link naming no key isn't looked up again for a minute.

A plan cancelled or changed to fewer connections takes effect at the next re-check, within about a minute: the
key's oldest connections stay up to its new limit, and the newest beyond it are closed with
`Too many connections for this Api Key`.

**Lapsing.** A commercial key past `free_until` with no plan in force is refused with
`Api Key's free period has ended: subscribe at aiswire.com/key to keep using it`, or, once it has had a plan that has
since ended (cancelled or unpaid), `Api Key's plan has ended: subscribe at aiswire.com/key to keep using it`. Its open
connections close at the next re-check, within about a minute. Subscribing brings it back within a minute: the webhook drops its cached answer
at once. Keys issued before uses existed have none, and never lapse.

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

## Your key's status

A key's holder can see their own key: on the page at [aiswire.com/key-status](https://aiswire.com/key-status), or from
code at `GET /v1/key` with the key in the Authorization header
([aiswire/key_status.py](../aiswire/key_status.py)). There are no accounts: the key is the login. Billing stays in
Stripe's customer portal.

```
curl -H "Authorization: Bearer $AISWIRE_KEY" https://stream.aiswire.com/v1/key
```

```json
{
  "state": "active",
  "use": "commercial",
  "issued": "2026-12-21T21:00:00Z",
  "terms_version": "2",
  "free_until": "2027-02-01T12:00:00Z",
  "plan": {"name": "port", "status": "trialing", "in_force": true, "period_end": "2027-02-01T12:00:00Z"},
  "connections": {"allowed": 2, "open_now": 1, "per_address": null, "new_per_address_per_hour": null,
                  "longest_session_seconds": null},
  "usage": {"connections_24h": 3, "messages_24h": 41812, "hours_with_data_7d": 19},
  "links": {"manage": "https://billing.stripe.com/p/login/..."},
  "checked_at": "2026-12-21T22:05:31Z"
}
```

- `state` is `active`, or `lapsed` for a commercial key past its free period with no plan in force (the stream refuses
  it; this answer still comes, with the links to subscribe).
- `plan` is the key's latest subscription as Stripe last reported it, in force or not, or `null`. A plan cancelled in
  the portal keeps its status (`trialing` or `active`) until its period ends, then shows `canceled`.
- `connections.allowed` is the key's own limit or its plan's, whichever is larger. `open_now` counts this server's
  open sockets for the key. `usage` counts whole UTC hours: the last 24, and the hours with data in the last 168.
- `links.subscribe` (a commercial key with no plan in force) holds each plan's checkout link, which names the key's id,
  never the key. `links.manage` (once there is a subscription) is the customer portal.
- The key is read only from the `Authorization: Bearer` header, never from the URL. A key unknown or revoked gets
  `401` with the stream's own error (`Api Key Is Not Valid`), and `503` if the database can't answer. Each client
  address may ask 30 times a minute (`429` after that, with `Retry-After: 60`).
- The answer never names who holds the key (label, name or email), and the log records only the key's id, as for
  the stream. Browsers may read it only from aiswire.com's pages (CORS).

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

`aiswire_server` reads the twelve tables; inserts stations, keys, links, minutes and usage; updates a key's `revoked_at`,
`reminded_at` and `last_seen_at`, a request's note, a station's switches, its point and last post, and adds to the counts. It deletes nothing and can touch no other
table. The public (publishable) key can only insert into the waitlist. `tests/test_migration.py` checks all of it.
