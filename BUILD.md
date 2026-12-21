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
| Backups | A nightly encrypted dump on the operator's Mac (the operator's private ops notes, `~/.aiswire/ops/BACKUPS.md`), with its own Keychain passphrase item, `aiswire-backup` |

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
protocol, which holds exactly. Coverage is said as it stands (Charleston Harbor) and never as a global
feed. The comparison of the other options stays below it, as written, under "Other options".

**Addresses (Dec 20, 2026).** aiswire.com (registered at Namecheap, DNS there) is the one-page site in `site/`, on
Vercel (IberiaTech Solutions team, project aiswire); its `/status` reads the server's. stream.aiswire.com is the server
on Fly (app aiswire, certificate by Fly): the websocket at `wss://stream.aiswire.com/v0/stream`, stations posting to
`/v1/station`. aiswire.fly.dev still answers, but nothing published names it.

**The site (Dec 20, 2026).** aiswire.com is plain HTML in `site/` with one shared `style.css` and its own fonts
(Archivo, Public Sans, Martian Mono, SIL OFL, in `site/fonts`): the home page, `/key` (the key form) and `/privacy`.
The home page: the moving harbor chart behind the headline and the one-line switch, the one-line change in Python,
JavaScript and Go, a photograph of a ship in Charleston Harbor, one message read line by line, the coverage map with
the station list and Charleston 1's photos, AISStream beside AISWire, questions. The coverage map is inline SVG drawn
by `scripts/build_map.py` from `data/land-southeast.json` (Natural Earth 1:10m land, public domain); a station's word
on it comes from `/stations.json`, never typed.

**One waitlist (Dec 20, 2026: "Two doors are fine. Two lists are not.").** `/key` posts to `site/api/waitlist.mjs`, a
Vercel function that checks the five answers (name since Dec 20, 2026) and inserts them into AISWire's `waitlist` with the publishable key
(insert only, RLS); the project URL and key are Vercel environment variables. fiveblasts.com/stream posts to the same
endpoint, so both doors land in this one table and Five Blasts keeps no copy.

**The public station list (Dec 20, 2026; Luis chose "Real hosts-offered count", and AISHub's station list,
host bar and credit line as ideas to build).** `GET /stations.json`, cached a minute, lists every station that is on
with its stream on (its name already public in `MetaData.Station`): state in five tiers, 7-day uptime from
`station_minutes`, the last hour's ships and the ships only it heard (held in memory, never written, government and
Navy never counted), and `hosts_offered`, the waitlist's can-host count. aiswire.com shows it under the map, and the
map's word for each station comes from it. No count is ever typed: "pending" stations are shown only as the real
number of hosts who offered, and only once at least one has (Dec 20, 2026: a zero reads as a weak business,
so the line then says "Near the water?" beside the hosting link). Copy names the coverage, Charleston Harbor, and
never leads with the station count; the station list and map still show every station as it is. The host standard (90% uptime, 10 ships an hour, 15 s interval, no downsampling, the
host's own receiver) is in docs/STATIONS.md; the terms, with the credit line "Data: AISWire hosts" and no relaying
of the feed, are a draft for counsel (docs/TERMS-DRAFT.md), not in force.

**Hosts sign up once (Dec 20, 2026: "One licence at /stations").** A host signs up at fiveblasts.com/stations under
one host licence with two uses, Five Blasts and AISWire; aiswire.com's hosting links go there, and the key form still
asks whether someone could host, which is the count `/stations.json` gives. AISWire still reads nothing from Five
Blasts. The licence waits on counsel, and no host's station feeds AISWire before it.

**The home page, redesigned (Dec 20, 2026: "something better UI/UX ... photos, something stunning, movement";
"Build it into the site").** It replaces the live hero kept earlier that day. The chart of Charleston Harbor is the
hero: the US Census Bureau's TIGER/Line water for Charleston and Berkeley counties (land is what is not water), and
four hours of NOAA's AIS record for October 12, 2024 (MarineCadastre, public domain) replayed at 90 times speed with
fading tracks (`site/harbor.js`, `site/harbor.json`, built by `scripts/harbor_cut.py` and `scripts/build_harbor.py`).
Each position report pings on the chart and prints beside it in AISStream's JSON, with no `MetaData.Station`, since
no AISWire station heard it; the page says "Replay" with the replay's own clock, and switches to the live stream once
Charleston 1 is on watch. Every rule holds in the replay: the suppression rule, plus the government ships it misses
(below), left out by number; private boats under 30 m unnamed; no line drawn across land where the record has a gap.
Under reduced motion it is one still frame. Gone: the glow, the row of zero counts, the identical cards and the
fictional sample feed. The photograph is ONE München under the Ravenel Bridge by Brian Stansberry, CC BY 4.0,
credited under it ("Keep it, credited"). The palette is a night chart for the hero and the closing and chart paper
for the reading, with the logo's cyan as the one accent; no amber.

**Bluesky (Dec 20, 2026).** AISWire's one social account is @aiswire.com on Bluesky (opened by the operator; X or Bluesky was the choice,
no Instagram or Facebook). The handle is verified by `site/.well-known/atproto-did`, which holds the account's public DID and is served
as text. Posts go out only with the operator's yes, and the first waits until Charleston 1 is on watch.

**The page's samples are tested (Dec 20, 2026).** `tests/test_page_samples.py` reads the Python and JavaScript samples
out of `site/index.html`, swaps only the address and the key, runs each as its own process (Python with the test's
interpreter, JavaScript with Node's built-in WebSocket) against a local server, and has each print `PositionReport`
and the station's name after a station posts a Charleston position. Both pass. The Go sample is checked for the same
address, key and box only: running it needs Go and a module download, and the suite reaches nothing beyond
127.0.0.1.

## The business model and where things stand (Dec 20, 2026, the operator's sync)

Recorded as given. Where it disagrees with what this file or the repo already says, the older text stands until the
operator decides, and the disagreement is listed under "Open conflicts" below.

**What AISWire is.** A live AIS stream in AISStream's exact protocol, fully separate from Five Blasts: its own repo,
Supabase project, intake and Fly app. The server is open source under AGPL-3.0; the site is aiswire.com. The stream
address is fixed and never changes: `wss://stream.aiswire.com/v0/stream`. The brand is the signal mast mark in cyan.
Amber belongs to Five Blasts and Standshot and is not used here.

**State on Dec 20, 2026.** The home page is live at aiswire.com. The server is deployed. **Charleston 1 has posted
to AISWire since 8:21 PM ET Dec 20, 2026**: its AIS-catcher took the AISWire output beside AISHub and the Five Blasts
intake, which stay. `/status` showed stations connected 1, and aiswire.com's station list showed Charleston 1 online.
**Confirmed end to end the same night:** a temporary operator key (one connection, 10 minutes) subscribed exactly as
an AISStream client does, a bounding box over the harbor, and got 15 live messages from 11 ships in under 3 minutes
(PositionReport, StandardClassBPositionReport, StaticDataReport), every one tagged `MetaData.Station`
"Charleston 1"; the key was revoked right after and no live key remains. So the gate on hand-issued keys and on the
README's live wording, real Charleston data confirmed flowing, is met, and the operator said "Issue keys now": the
pages and the README say keys go out by hand now, and the home page's top carries a live line (Charleston 1's ships
in the last hour, from `stations.json`, hidden when no station is online). Still the
operator's: the admin password (no /admin until it is set) and the backup passphrase.

**Who pays.** During early access nobody pays: IberiaTech Solutions carries the running cost. Keys are free, issued
by hand from the admin page, and the demo key carries casual testers. Customers pay only after two gates that do not
move: the January 31, 2027 commercial decision, and counsel's answers. Counsel also gates the first message to a host.
When charging starts (Stripe), personal use stays free, hosts stay free (the stream, plus Five Blasts Pro, in exchange
for their data), and commercial use pays, at the friendly end of the market on purpose. The running cost, the price
sketch and the market check are kept in the operator's private notes, not in this public repo (Dec 20, 2026: "Move
numbers private").

**Why they pay.** Not for the key, for what it unlocks: live ship data their product needs, antennas they don't have
to own, a server someone else keeps running, and AISStream's format with one URL changed.

**Keys, the procedure.** Requests arrive through the form on aiswire.com/key and the form on fiveblasts.com/stream,
and both land in the same AISWire `waitlist` table (both checked end to end on Dec 20, 2026: a test row from each door
landed in AISWire's table and was deleted; Five Blasts' own stream table holds no rows, and fiveblasts.com keeps only a
signup count, never the answers). The operator approves each request in one look and issues the key on the admin
page: hashed, shown once, with the standard limits (connections, connections per address, longest session). Every key
is tied to a name, an email and a port, so the January conversion is a list. Support goes to GitHub issues, not
email. The operator approved the key email's text on Dec 20, 2026 ("Approve as written"); it is kept privately with the posts, and he sends it from his own email. The first Bluesky thread went out from @aiswire.com the same night, with his yes.

**Gates that do not move.**

- AISHub data never enters the stream.
- Government and Navy vessels are suppressed, per `docs/SUPPRESSION.md`, with its test.
- Hosts sign up once, at fiveblasts.com/stations, under one licence with two uses (Dec 20, 2026: "One licence at
  /stations"; the licence waits on counsel).
- Gijón's data stays out of the stream until counsel clears the extended licence and the host accepts it. Whether
  Gijón ever accepted the current host terms is unconfirmed: check the application record before any ask.
- Nobody contacts a host without the operator's word.
- AISWire joins openwatersio/awesome-ais-aggregators only once hosts can feed it: that list takes networks that
  accept receivers' feeds. Draft the entry then and open the pull request with the operator's yes (Dec 20, 2026).
- Copy is direct about the protocol and honest about coverage. If a number is not real, it is not on the page.

### Open conflicts (Dec 20, 2026, waiting on the operator)

Settled the same night: where hosts sign up (one licence at fiveblasts.com/stations; the README, the terms draft and
the pages now say so) and the figures in a public file (moved to private notes). Then four more (Dec 20, 2026):

- **Government ships the number rule missed** ("Add a named government list"): building the replay from NOAA's record
  of Oct 12, 2024 found MARAD's Ready Reserve ro-ros (CAPE DECISION, CAPE DOMINGO, CAPE DOUGLAS, CAPE EDMONT), the Navy
  oiler JOSHUA HUMPHREYS and NOAA Ship THOMAS JEFFERSON passing the MMSI and type rule. They are now a named list,
  `EXCLUDED_MMSIS` in `aiswire/rules.py`, each with its name in `docs/SUPPRESSION.md`; `tests/test_docs.py` keeps the
  two in step, and more are added by name as they are found.
- **What hosts get** ("Stream plus Five Blasts Pro"): the stream and Five Blasts Pro, free while their station is on
  watch, on aiswire.com, `/key`, the README and the terms draft, as fiveblasts.com/stream says.
- **Support** ("Issues, plus an email for data removal"): questions go to GitHub issues (`/privacy`, the README); a
  request to remove someone's details keeps the email, since it shouldn't be public.
- **Name and port on each key** ("Add name to the forms and keys"): both forms ask a name (aiswire.com/key and
  fiveblasts.com/stream, through the one endpoint); migration `20261221010000_names` adds `name` to the waitlist and
  `name` and `port` to `stream_keys`, applied to AISWire's database the same night; `/admin` issues a key with the
  holder's name, email and port and lists them. Waitlist rows from before have no name.

- **Open day** ("Waitlist opens Dec 23"): December 23 opens the waitlist to everyone and announces the guide and the
  code; keys go out by hand once Charleston 1 is on watch and its data is confirmed flowing. The footers, the
  comparison table, `/key` and the README say so.
- **Whose stations** ("Ours first, hosts' later"): Charleston 1 is our own station; hosts' stations join once counsel
  clears the host licence and the host accepts. The home page and the README say both.

Still open:

1. **Gijón.** Five Blasts' record (docs/research/harbors/gijon/stations.md there) has no Gijón host: Gijón is heard
   through AISHub's station 2526 and AISStream, and nobody was asked to host. So there is no application to have
   accepted, and the data Five Blasts shows for Gijón today is AISHub's, which never enters AISWire anyway.

## Federation with Open Waters: a plan, nothing connected (Dec 20, 2026: "Draft a plan, connect nothing")

The idea came from r/AIS, where Open Waters invited AIS Commons to federate. Open Waters' server (aiscast,
`docs/federation.md`) lets another server join as a **node**: it opens a websocket to the peer as an ordinary client,
publishes its own volunteer receptions, and subscribes to everything the peer serves. Data travels one hop. For
AISWire it is the one route seen so far to coverage beyond Charleston before any host signs. It is for the
January 31, 2027 decision; nothing is built or connected, and Open Waters has not been asked.

**What we would get.** Every event the peer serves carries `source`, `station`, `license`, `attribution` and
`synthesized`. AISWire would serve only:

- volunteer receptions (`station:`, `udp:`, `mmsi:`, `peer:` sources), CC0 under Open Waters' contributor
  agreement;
- government feeds whose licence allows passing on, each with its own credit (Kystverket under NLOD, Fintraffic's
  Digitraffic under CC BY 4.0);

and drop everything else by its `license`: AISHub, AISStream and any source whose licence we can't name (aiscast drops
those itself). `synthesized` events are never served as VHF receptions. Today a node can't subscribe to only some
sources, so the filter is ours, in code, with a test like the suppression rule's.

**What it would cost us.**

1. **CC0 on what we send.** A node publishes only receptions contributed under the same contributor agreement, so
   Charleston 1's receptions would go out as CC0: anyone, Five Blasts' competitors included, may reuse them. Hosts'
   stations could join only under the same grant, which is not the host licence now drafted ("one licence with two
   uses"). Counsel's question before anything else.
2. **ODbL on the aggregate.** Open Waters licenses its combined database under ODbL. Whether a live stream of single
   receptions is a "database" under it, and what share-alike would then ask of AISWire's stream, is for counsel.
3. **Their limits and their word.** An unlisted node gets the feeder tier when its stations qualify (1,000
   previously unheard messages in a rolling 24 hours): unlimited area, thinned at 200 messages a second. No limits
   only if Open Waters lists our node. Whether a node may serve what it receives to its own paying customers, and
   whether Open Waters wants that, is theirs to say: ask before building.
4. **What AISWire is.** It would stop being "our own stations and hosts' only" and become one door into an open
   network that also sells the same AISStream-compatible stream (14 to 49 dollars a month). The site's coverage
   lines, the README and the comparison would say so plainly, by place and by source.
5. **The rules stay.** Government and Navy suppression applies to every event, whatever its source. AISHub data never
   enters the stream. Removal requests: revoking works per token, so a peer removes a node's data whole; ours would
   have to drop a peer's station on our side.

**If the operator says go:** counsel on 1 and 2, then a short message to Open Waters (drafted for the operator's yes),
then the node in `aiswire/` behind a switch that is off, with the licence filter and its test, and a station label
that names the network ("via Open Waters") on every message we pass on.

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

## Next, from DockTalk and AIS Commons (Dec 20, 2026)

Looked at docktalk.app (a VHF network with public station pages) and aiscommons.org (a feeder network) for ideas.
Built the same night: each station's page (aiswire.com/stations/<slug>, docs/STATIONS.md), with what to check, uptime,
hours on watch, a streak and range, and a 404 page. Planned (Luis, Dec 20, 2026: all four, free to build):

1. **A sample message per type** on aiswire.com: one real, decoded example of each of the five types, so a developer
   sees the JSON before asking for a key, each labelled a sample, as the one on the page is today.
2. **The terms in short:** a plain-language box at the top of `/privacy` and of the terms once counsel has them.
3. **Hiding a vessel by MMSI:** an owner can ask for their vessel to be left out; by email like a removal request,
   added to `EXCLUDED_MMSIS` with its reason in docs/SUPPRESSION.md (never the owner's name).
4. **Call names for hosts:** a host may pick the public name of their station instead of a place or their own name;
   `/admin` already sets the name, so this is a line in the host terms and the host form.

Not now: a leaderboard (only once there are several stations); hardware for hosts at prime spots (costs money: Luis's
call); DockTalk's Charleston station in Mount Pleasant as a possible host (nobody is contacted without Luis's word).

## The legal basis, and what never enters the stream (Dec 20, 2026, the operator's research sync)

The operator's research, recorded as found. It is not legal advice, and counsel confirms each point before anything
relies on it.

**Our own reception, in the US: no licence is legally required.** AIS that our own antennas receive is facts, and facts
carry no copyright (*Feist Publications v. Rural Telephone Service*, 499 U.S. 340 (1991)). The US has no database right.
The FCC's rules treat AIS as a broadcast service (47 CFR 80.393), with no expectation of privacy. So the host licence is
a **consent and expectations instrument**: it says what a host agrees to and what we promise in return. It is not a
legal precondition for carrying what a station hears, and no draft claims otherwise (docs/TERMS-DRAFT.md; the host
licence at fiveblasts.com/stations).

**USCG NAIS is a different legal object, and never enters the stream.** The Coast Guard's own Nationwide AIS feed has
tiered access, needs an interagency agreement, and may not be retransmitted, shared or used commercially without
approval. AISWire takes none of it (docs/SOURCES.md, rule 3). NOAA's yearly MarineCadastre files are a public-domain
release and are used only for the site's replay.

**The EU database right is an AISWire asset.** The sui generis right (Directive 96/9/EC; in Spain, Law 5/1998)
protects whoever makes a substantial investment in compiling a database: for a feed, that is AISWire, the compiler,
not a host's raw reception. A Madrid commercial court enforced it in 2016, even over data compiled from public
sources. It matters the day AISWire's stream or counts are copied wholesale in the EU, and the day Spanish stations
join.

**No AIS-specific enforcement against a host-fed network was found.** The nearest cases are the ADS-B Exchange feeder
revolt after its sale (feeders left, and some took their data to new networks) and the exactEarth/Kpler contract
settlement. Both point to trust and contract, not to the courts. They are why the host licence can't be transferred: if AISWire is sold, the buyer needs each host's agreement
again (the operator, Dec 20, 2026; amended the same night with one carve-out, below in "The published terms").

**Open question, not built on:** whether the EU Data Act's Article 43 carve-out for data generated by connected
products touches AIS. Unverified.

**Suppression happens at the source, so ours is our own.** Warships and government vessels need not fit AIS at all
(IMO Resolution A.1106(29), paragraph 3; in the US, 33 CFR 164.01(c)), and a master may switch AIS off for safety or
security. No commercial provider publishes a suppression policy, and MarineTraffic openly catalogues warships that do
transmit. AISWire's rule (docs/SUPPRESSION.md) is a differentiator with no industry wording to copy. It is the
named-list rule already live: number blocks, declared types, and named ships added as they are found. The pages say
exactly what that rule does, no more. **No incident was found of a publisher being sued or harmed over a government
vessel's position.**

**Sources.** Every source AISWire touches, with its licence and use, is in docs/SOURCES.md: hosts' own receivers and
NOAA's replay file in; AISHub, aisstream.io and NAIS never in the stream. A test checks that the server connects to no
outside feed.

The commercial-licence comparison for the January 31 decision (what established AIS licences allow, and their prices)
is in the operator's private notes, not here.

## The published terms: launched without counsel review (Dec 20, 2026, the operator's decision)

**The decision.** The operator decided on December 20, 2026: no counsel review before launch. The final texts were made
from the drafts prepared for counsel, on the December 2026 research. This is the operator's decision and the risks
below are accepted by the operator, not resolved: nothing in this section says they are settled.

**What is published.**

- AISWire's terms of use, **version 1, effective December 20, 2026**: [aiswire.com/terms](site/terms.html). It is
  docs/TERMS-DRAFT.md with the watermark removed, the version and date added, the counsel brackets set as listed below,
  and the H1 carve-out. TERMS-DRAFT.md stays as the record of the draft.
- The host licence, **version 2 of the station host terms, effective December 20, 2026**, at
  fiveblasts.com/stations/terms. It replaces the data clause of version 1 (December 7, 2026); the rest of version 1
  stays as it was. Hosts tick each use on their own (neither ticked in advance).
- Versions live in `aiswire/terms.py` (TERMS_VERSION, HOST_LICENCE_VERSION). A change to either text gets a new
  version there and on its page.

**The four open risks, accepted by the operator.**

1. The DOJ Data Security Program, 28 CFR Part 202: whether it applies is unverified.
2. 47 USC 605(a) and 18 USC 2511(2)(g)(ii): coverage of receiving and passing on AIS is assumed, not confirmed by
   counsel.
3. Spain and the EU, open: whether GDPR Article 3(2)(b) reaches station health data; whether an EU representative is
   needed under Article 27; and Ley 11/2022, Article 106.15.
4. Sanctions screening: the approach is unreviewed.

**One amendment, the operator's decision.** H1 and the host licence: the licence may be assigned only to a successor
company under the same control as IberiaTech Solutions that continues the same service under the same terms, with
notice to hosts. Any other transfer, including a sale of the service to a third party, needs each host's fresh
agreement before that host's station's data is used. The carve-out is the operator's decision.

**Placeholders chosen without counsel (the conservative option at each bracket).**

- Section 5, limit of liability while keys are free: no liability for indirect, incidental, special or consequential
  loss or lost profits or data, to the fullest extent the law allows; total liability capped at the greater of what
  the key holder paid in the 12 months before the claim and 100 US dollars.
- Section 8, notice before ending early access or changing what is offered: 30 days, by the email on the key.
- Section 9, governing law: South Carolina, United States, with the state or federal courts in Charleston County. It
  rests on IberiaTech Solutions LLC being a South Carolina company, which the operator confirmed on Dec 21, 2026.
- Section 3's definition of what may be shared: kept exactly as drafted, its counsel question removed.

**How acceptance is recorded and enforced.**

- Hosts accept on the host sign-up page; their identity, the time, the version and the ticked uses are stored there,
  and a later switch is stored the same way with its own time. AISWire reads nothing from that service: the operator
  copies each acceptance into AISWire's own `station_acceptances` table on /admin (append only; the latest row counts).
- A station's messages enter the stream only while its stream is switched on **and** its latest recorded acceptance
  has the stream use ticked (`STREAMS` in aiswire/db.py, used by the intake, the station page and the public list).
  /admin refuses to switch a stream on without one, and a recorded switch off stops the stream at once.
- Charleston 1 is the operator's own station: migration 20261221030000 records that as its acceptance, so its stream
  carries on.
- Each key records the terms version it was issued under. /admin shows the interim notice (aiswire/terms.py) at issue,
  to send with the key. Keys issued before December 20, 2026 carry no version.

**The fix round (Dec 20, 2026, late night, the operator's instructions): the texts are the source of truth.** Each
mismatch flagged with the published texts was fixed in the code or the page, never in the texts:

1. **The app use is enforced.** The other service's ingest takes a host station's data only when the station's
   latest recorded acceptance has its app use ticked, the same gate as `STREAMS` here. The Gijón host's application
   (the host terms' version 1, effective December 7, 2026, app use only) is their app use record.
2. **The range tick is recorded and enforced.** `station_acceptances.range_shown`, its own tick in each record, set on
   /admin from the host's own record. The station page is handed the point only while the latest record has it
   (`RANGE` in aiswire/db.py), so no tick, no range, even with the point set. Charleston 1's record has it, as the
   operator's own station. A recorded change clears the cached pages at once.
3. **The privacy page** says a removal request covers personal details, never AIS messages already received, and
   that a host's acceptance record is kept while their station's data is used. It names the hosts' record.
4. **Keys issued before the terms (checked Dec 20, 2026, 11 PM ET).** One key existed: "Operator end-to-end check,
   Dec 20", the operator's own test key, issued and revoked the same evening, with no name, email or port. Its holder
   is the operator, so there was no one to notify and nothing to reissue; it stays revoked, with no terms version
   recorded, since it was never used under the terms. Every key from now on records version 1 when it is issued, and
   /admin shows the interim notice to send with it.
5. **Free keys while a station is on watch (H4) are issued by hand on /admin.** That is the standing method, and it
   meets the licence's promise at today's scale (one host station besides the operator's). Automating it waits until
   hand issue stops keeping up.
6. **The privacy page's address** is AISWire's own: support@aiswire.com, a Namecheap forward set on December 20, 2026.

Settled Dec 21, 2026 (Luis: "the LLC was formed in South Carolina"): IberiaTech Solutions LLC is a South Carolina
company, so section 9's governing law (South Carolina, the courts in Charleston County) stands as published.

## Lines that can't be right (Dec 21, 2026, Luis: "start building the data-quality rules")

The first of the four ideas from AIS Commons' docs (Luis, Dec 20, 2026: all four; our own words, nothing copied).
The stream's rules (`aiswire/rules.py`, docs/SUPPRESSION.md) now also leave out an MMSI no ITU-R M.585 format allows
(0, too long, an unused prefix, a country code outside 201 to 775), and a ship's own position report that jumps more
than 1 km faster than 100 knots from her last believed position (by receive time; forgotten after 10 minutes; the
third jump in a row is believed). Ships heard and range never count either.

**The checks on each station's page (Dec 21, 2026, Luis: "yes").** The page has a section, "Lines that can't be
right": over the last 30 days, the station's messages checked, those left out as no such MMSI and as an impossible
jump, and the share that passed (`checks` in /stations/<slug>.json). The server counts them per UTC hour beside the
ships (`Watch.check`) and writes them to `station_hours` once a minute (migration 20261221040000: `checked`,
`bad_mmsi`, `jumps`, never more left out than checked). After a restart each part of an hour keeps its larger count,
whole. Government and Navy vessels' messages are not among those checked, so no figure moves with them. The in-memory
`Cleaner.by_station` from that morning is gone: a restart lost it, and the stored hours replace it. Next: the quick
start and the try-it key box.

## The operator's notes, off the repo (Dec 20, 2026, the operator's decision)

The repo stays public, but the deploy and backup runbooks moved to the operator's Mac (`~/.aiswire/ops/DEPLOY.md`,
`BACKUPS.md`), so the repo no longer walks anyone through running a copy. Copies stay in git history. The source
register (SOURCES.md, which the terms link to), the suppression rule, the protocol, keys and the station guide stay
public: subscribers, hosts and the terms rely on them.

## The dates

- **Dec 20, 2026, early access:** Charleston only, from our own station only. Free keys go by hand to people we
  approve. Nothing is sold, and no host's data is used.
- **Dec 23, 2026, open day:** the guide and the code are announced. Keys already go out by hand: Charleston's data
  was confirmed flowing on Dec 20, 2026, and that night the operator said "Issue keys now" (it replaces the same
  day's "Waitlist opens Dec 23"). The code is already public, so the
  remaining step is to **audit the full git history before the open day**: a full secret and config scan of every
  commit. The waitlist opens on the 23rd whatever the audit finds; any finding is fixed before the announcement links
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
