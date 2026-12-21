# AISWire: build record

AISWire is a live AIS stream from real stations, served in AISStream's message format so an AISStream client changes
one address. This file holds the design and the decisions behind it. How to run it is in `docs/`.

## The design: a separate project (Dec 20, 2026)

AISWire is fully separate, from the beginning. It has its own home and its own services, and it reads nothing from any
other project: no code, no database, no private network.

| Part | Where it lives |
|---|---|
| Code | This repo, public, AGPL-3.0 (`LICENSE`) |
| Database | AISWire's own Supabase project. The schema is the migrations in `supabase/migrations/`: stations, stream keys (hashes only), the waitlist, usage counts |
| Server | AISWire's own Fly app, `aiswire`: the stream at `/v0/stream`, the intake at `/v1/station`, the admin page at `/admin`, `/status` and `/health` |
| Intake | Stations post to AISWire directly, using AIS-catcher's own HTTP output (`docs/STATIONS.md`) |
| Keys | Issued and revoked on the admin page, behind a password the operator sets. The key is shown once and only its SHA-256 is stored |
| Backups | A nightly encrypted dump on the operator's Mac (`docs/BACKUPS.md`), with its own Keychain passphrase item, `aiswire-backup` |

The server reaches the database with its own role, `aiswire_server`. That role has rights on AISWire's tables and
nothing else. The public key can do one thing: add a row to the waitlist. Every credential lives in Fly secrets or the
operator's Keychain, never in this repo.

### What came from Five Blasts, and only this

Some code was copied once from the Five Blasts project and stands alone here, with its tests:

- the AIS decoder, which turns raw `!AIVDM` sentences into AISStream-format envelopes;
- the intake's protocol code: AIS-catcher's HTTP posts, the bearer token, gzip, and how a batch is split into
  sentences.

Nothing else came across: no configuration, no credentials, no database, no private internals. Each project keeps its
own copy and changes it on its own.

## How it is presented (Dec 20, 2026: "Direct now")

The README leads with AISWire as the drop-in replacement for AISStream's websocket: change one URL. The claim is the
protocol, which holds exactly. Coverage is said as it stands (Charleston, from our own station) and never as a global
feed. The comparison of the other options stays below it, as written, under "Other options".

**Addresses (Dec 20, 2026).** aiswire.com (registered at Namecheap, DNS there) is the one-page site in `site/`, on
Vercel (IberiaTech Solutions team, project aiswire); its `/status` reads the server's. stream.aiswire.com is the server
on Fly (app aiswire, certificate by Fly): the websocket at `wss://stream.aiswire.com/v0/stream`, stations posting to
`/v1/station`. aiswire.fly.dev still answers, but nothing published names it.

**The site (Dec 20, 2026).** aiswire.com is plain HTML in `site/` with one shared `style.css`: the home page (the
switch, a sample of the message format labelled as one, the server's own figures, the one-line change in Python,
JavaScript and Go, the coverage map, Charleston 1's photos, AISStream beside AISWire, questions), `/key` (the key form)
and `/privacy`. The map is inline SVG drawn by `scripts/build_map.py` from `data/land-southeast.json` (Natural Earth
1:10m land, public domain); a station's word on it ("Coming online", "Connected") comes from `/status`, never typed.

**One waitlist (Dec 20, 2026: "Two doors are fine. Two lists are not.").** `/key` posts to `site/api/waitlist.mjs`, a
Vercel function that checks the four answers and inserts them into AISWire's `waitlist` with the publishable key
(insert only, RLS); the project URL and key are Vercel environment variables. fiveblasts.com/stream posts to the same
endpoint, so both doors land in this one table and Five Blasts keeps no copy.

**The public station list (Dec 20, 2026; Luis chose "Real hosts-offered count", and AISHub's station list,
host bar and credit line as ideas to build).** `GET /stations.json`, cached a minute, lists every station that is on
with its stream on (its name already public in `MetaData.Station`): state in five tiers, 7-day uptime from
`station_minutes`, the last hour's ships and the ships only it heard (held in memory, never written, government and
Navy never counted), and `hosts_offered`, the waitlist's can-host count. aiswire.com shows it under the map, and the
map's word for each station comes from it. No count is ever typed: "pending" stations are shown only as the real
number of hosts who offered. The host standard (90% uptime, 10 ships an hour, 15 s interval, no downsampling, the
host's own receiver) is in docs/STATIONS.md; the terms, with the credit line "Data: AISWire hosts" and no relaying
of the feed, are a draft for counsel (docs/TERMS-DRAFT.md), not in force.

**Hosts choose per product.** A station sends to AISWire only under AISWire's own host agreement, accepted for AISWire
alone; signing up to host for Five Blasts is not consent for AISWire, nor the other way. aiswire.com takes hosting
interest on its own key form, never through fiveblasts.com. The agreement waits on counsel, and no host's station feeds
AISWire before it.

**The hero stays (Dec 20, 2026: "do your recommendation").** Of the three heroes compared (the live one, the
map leading, one centred column), the live one stays: the headline and the one-line switch beside the sample stream,
the product shown first. The map leads once three or more stations are on watch; until then one dot reads as small.

**Bluesky (Dec 20, 2026).** AISWire's one social account is @aiswire.com on Bluesky (opened by the operator; X or Bluesky was the choice,
no Instagram or Facebook). The handle is verified by `site/.well-known/atproto-did`, which holds the account's public DID and is served
as text. Posts go out only with the operator's yes, and the first waits until Charleston 1 is on watch.

**The page's samples are tested (Dec 20, 2026).** `tests/test_page_samples.py` reads the Python and JavaScript samples
out of `site/index.html`, swaps only the address and the key, runs each as its own process (Python with the test's
interpreter, JavaScript with Node's built-in WebSocket) against a local server, and has each print `PositionReport`
and the station's name after a station posts a Charleston position. Both pass. The Go sample is checked for the same
address, key and box only: running it needs Go and a module download, and the suite reaches nothing beyond
127.0.0.1.

## What the stream is

- **The protocol.** AISStream's, at `/v0/stream`: the same subscription and the same message JSON. One field is
  added, `MetaData.Station`, naming the station that heard the message. The differences are listed in
  `docs/PROTOCOL.md`.
- **The source.** Only stations whose stream switch is on. On day one that is one station: ours, in Charleston.
- **Clean by rule.** A message heard by two stations is sent once. Government and Navy vessels are left out. The
  exact rule (MMSI ranges and vessel types) is in `docs/SUPPRESSION.md`, and a test fails if the doc and the code
  disagree.
- **Limits per key:** connections, connections per address, session length and new connections per address per
  hour. `/status` gives the stations connected, messages per hour and subscribers connected.
- **The demo key.** One public demo key, listed in the README's testing section. It carries the same suppression as
  every key, under tight limits, and it can be revoked on the admin page.

## The dates

- **Dec 20, 2026, early access:** Charleston only, from our own station only. Free keys go by hand to people we
  approve. Nothing is sold, and no host's data is used.
- **Dec 23, 2026, open day:** the guide and the stream are announced as live. The code is already public, so the
  remaining step is to **audit the full git history before the open day**: a full secret and config scan of every
  commit. The stream opens on the 23rd whatever the audit finds; any finding is fixed before the announcement links
  here. First pass Dec 20, 2026 (13 commits, every branch): gitleaks with the default rules and with
  `.gitleaks.toml`, and a search of every diff for personal addresses, private hostnames and network addresses,
  Five Blasts' project ref and token shapes. Clean: every token-shaped string is a scanner pattern or a test value
  built at runtime, and every commit's author is GitHub's no-reply address. The same pass runs again on the 23rd over
  whatever is committed by then.
- **Jan 31, 2027:** the commercial decision (payments, pricing, outreach).

The standing gates:

- No host's data enters the stream until counsel has reviewed the host licence and the host has accepted it.
- Counsel gates the first charge and the first message to a host.
- A secret that reaches a commit stops the work. It is not pushed, and the operator is told.
