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

**The host's welcome, by email (Dec 21, 2026: "let's do it automatically with an email template with the logo..
professional"; after research on how large services do it, "Reveal link, no secrets", "7 days").** Approve on /admin
→ Hosts now also takes the host's country and the OFAC search, and emails a welcome through Resend (from
support@aiswire.com) holding a link and nothing secret. The link opens aiswire.com/host/welcome; pressing its button
gives the station a new token and issues the Host key in one transaction, and shows both once. Once only, 7 days, only
its hash stored (migration `20261222020000_host_invites`, which also lets the server set a station's token; applied by
hand). The research: Stripe and OpenAI show secret keys once and never email them; OWASP: no secret in email,
single-use expiring links, and a button press so mail scanners can't use the link up; MarineTraffic, the closest
station program, emails its stations' connection details. The details are in docs/STATIONS.md, "Hosts".

**Hosts split from Five Blasts (Dec 21, 2026: "each platform should do their own thing and not confuse people").**
Five Blasts' host terms (version 3) cover the Five Blasts app and fiveblasts.com only: no AISWire tick, range or key.
AISWire's own program, drafted on the branch aiswire-hosts (nothing published until Luis's yes on the wording):
- **The station host terms**, version 1, at aiswire.com/host/terms (`site/host/terms.html`): built from the AISWire
  parts of Five Blasts' version 2 (its record: five_blasts docs/stream/host-licence-draft.md). One use, the stream; the
  licence to store, carry, sell access and let key holders use the messages under AISWire's terms (never pass them
  on), sublicensable only to key holders; range on the station page its own tick; a free Host key while on watch (90%
  since the first day, over at most 30 days, as Five Blasts' rule); stopping; real reception only; what is public; a
  new version binds a station only once its host accepts it.
- **The sign-up** at aiswire.com/host (`site/host.html`, `host.js`, `api/host.mjs`), into `public.host_applications`
  (migration `20261222010000_hosts`, applied by hand): insert only for the public, read by the server.
- **/admin → Hosts:** Approve adds the station and records the acceptance from the application
  (`station_acceptances.application_id`), then shows the station's line once (superseded by the welcome email above).
- **The pages and docs** send hosts to aiswire.com/host; /terms keeps version 2's hosting section under a dated
  notice that points to the new terms; /privacy says what the sign-up keeps.
- **Charleston 1** needs nothing: the gating reads the latest acceptance's stream tick, not its version, and its row
  (version "2", the operator's own station) stands.
Decided (Luis, Dec 21, 2026): on watch as Five Blasts' rule; the antenna's place kept as an optional, private field;
the release in order: the migration (Luis, in Supabase), the server, then the site. The terms' grant names IberiaTech
Solutions LLC (Luis's edit); the footer stays as every page's. Luis approved the station host terms as written
("approve the host terms as written"); the effective date is filled in the commit that publishes the page.
The entry below is superseded.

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
Amber belongs to the operator's other brands and is not used here.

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
by hand from the admin page, and the demo key carries casual testers. (Superseded Dec 21, 2026: the January 31 gate
and the counsel gates on charging and on US hosts are dropped; see "Charging, drafted".)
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
- Gijón's data stays out of the stream until counsel answers the EU questions and the host accepts the stream use
  (Dec 21, 2026: EU stations stay out until then). Whether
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

## Charging, drafted (Dec 21, 2026, Luis's decisions; nothing live)

**DRAFT.** Built on the local `charging` branch, not pushed. Nothing goes live, no live charge is made, and nothing is
published, committed or pushed without Luis's word. Luis approves the terms and the page wording before December 23.

**The legal round, asked and answered the same afternoon:**

- **US hosts:** the counsel gate is dropped. US hosts join on their recorded acceptance of host licence v2, and Luis
  may write to them. (In the US our own reception needs no licence: Feist, no database right, 18 USC 2511(2)(g)(ii).)
- **Charging:** on Luis's own terms, without counsel review first ("Charge on your own terms").
- **EU stations:** kept out of the stream until counsel answers the GDPR Article 3(2)(b) and 27 questions and Spain's
  Ley 11/2022. The Gijón host is not asked about the stream use.
- **Counsel:** one limited-scope review in January: the sanctions and export clause, the EU questions.
- **Who gets a key:** every key but the demo key is screened. The name and company go through OFAC's Sanctions List
  Search, and no key goes to China (with Hong Kong and Macau), Cuba, Iran, North Korea, Russia, Syria or Venezuela, or
  to Crimea, Donetsk or Luhansk. That closes accepted risks 1 (the DOJ Data Security Program) and 4 (sanctions) in
  practice. Syria is on the list conservatively: OFAC lifted most of that programme in 2025.
- **Radio law (accepted risk 2):** closed as low risk. 18 USC 2511(2)(g)(ii) allows receiving marine radio, and
  47 USC 605(a) exempts transmissions for the general public's use.
- **EU database right:** not asserted and not relied on. With no EU stations, and the EU Data Act's Article 43
  possibly removing it for connected-product data, claiming it adds nothing.

**The model (Luis's brief):** the January 31 gate is dropped, and paid plans open with the December 23 open day.
Port $19 a month, Coast $49. Personal use is free, and so is hosting. Business (from $499) is "talk to us", with no
checkout. Asked and answered:

- **Plans:** Port gets 2 connections, Coast 10, personal 1 (never commercial), and hosts 2. Same data on every plan.
- **The free period:** commercial keys only. Each runs 30 days from its own issue date, with the plans stated at
  issue, and that period is the 30 days' notice terms v1 promises. Personal and host keys stay free with no end.
- **Lapse:** automatic. At the period's end the holder subscribes through Stripe checkout or the key lapses. No card
  is on file, so nothing is ever charged silently. Stripe's webhook (`POST /v1/stripe`, `aiswire/billing.py`) marks a
  key paid. The server refuses a lapsed key ("free period has ended") and closes its open sockets within a minute.
  /admin shows each key's state. A subscription stays paid while Stripe calls it active, trialing or past_due, up to
  two days past its period.
- **Stripe account:** a new, separate account named **AISWire** (acct_1Up7ZU…), with its sandbox (acct_1Up6Nh…).
  It isn't inside any other business's account, and it isn't in an organization, so no other account was
  touched. Going live needs Luis's verification of IberiaTech in Stripe.
- **Managed Payments:** Stripe as merchant of record for an extra 3.5% (about $0.67 on Port, $1.72 on Coast). Stripe
  registers, collects and files sales tax and VAT, and handles fraud and disputes. Stripe's docs name Link, Stripe's
  checkout service, as the merchant of record the buyer sees: at checkout, on receipts and emails, in support, and on
  the statement (LINK.COM*). Terms v2, the /key page and the key email say Link (Dec 21, 2026).
- **The tax code: txcd_10701410, "Electronically Delivered Information Services - Business Use"**, for Port and
  Coast. Checked Dec 21, 2026 against Stripe's Managed Payments eligibility page, where it is on the eligible list,
  and its tax-code list. Why it fits: the stream is information furnished electronically, over a websocket with no
  SaaS program in between (txcd_10701400 is the variant that assumes one), to companies building products (the
  business variant). Its description says it "does not include data brokering", and neither Stripe page defines
  that. In the usual sense (US state data-broker laws), data brokering means selling personal information about
  consumers you have no relationship with. AISWire sells ships' own radio broadcasts, builds no profiles of people,
  and leaves government vessels out. The review is told that plainly.
  - **The gate is Stripe's eligibility review approving Managed Payments for txcd_10701410, with this disclosure on
    record in the review** (Luis, Dec 21, 2026; "our own shore stations" widened the same day, so it stays true once
    hosts join):

    > AISWire sells a live feed of vessel position reports to businesses for use in their own products. The reports
    > come from AIS radio broadcasts that ships transmit about themselves for navigation safety, received by shore
    > stations that we operate or that station hosts operate under our host licence. We do not sell consumer
    > profiles, marketing lists, or information about individuals for advertising or eligibility decisions, and we do
    > not build profiles of people.

    If the review form has no field for it, the same text goes to Stripe support. Either way, Luis sees it before
    anything is sent. If Stripe declines the code, AISWire stays the seller and Stripe Tax is the fallback (about
    0.5%, and IberiaTech registers and files where it owes tax).
  - txcd_10000000 (general electronically supplied services) was weighed and not chosen: Stripe asks for the most
    specific code that applies.
  - Stripe's own restricted-customer countries (China, Cuba, Iran, North Korea, Russia, Syria and others) sit inside
    AISWire's refused list.

**The sandbox (Dec 21, 2026, AISWire sandbox acct_1Up6NhBfB5dKtawp; nothing in live mode).** Products AISWire Port
(prod_VqpiB4FNNcK3Au, price_1Up82nBfB5dKtawp5rkPqUqQ, $19/month, aiswire_port_monthly) and AISWire Coast
(prod_VqpiB8bwkmIRNG, price_1Up836BfB5dKtawp7UY6aguj, $49/month, aiswire_coast_monthly), both txcd_10701410. The two
fixed payment links made first (Port https://buy.stripe.com/test_6oU6oGfBzdltdtb1od1Fe00, Coast
https://buy.stripe.com/test_aFa4gygFDa9h4WF1od1Fe01) are superseded by the per-key checkout below and not used; live
mode makes none. Customer portal bpc_1Up83KBfB5dKtawp0G3YsALt:
cancel at period end, no proration, card update, invoice history; login
https://billing.stripe.com/p/login/test_6oU6oGfBzdltdtb1od1Fe00. Live mode needs all of these made again.

**Live mode, set up (Dec 21, 2026, AISWire live acct_1Up7ZUBZFry9o2Gx, in the Dashboard with Luis; nothing charged).**
Luis activated the account himself (IberiaTech Solutions LLC, Software as a service, the product description with the
disclosure above, statement descriptor AISWIRE) and clicked its agreement. Managed Payments: set up, status "Ready to
use", category Electronically Delivered Information Services - Business Use (txcd_10701410), shown "Eligible";
checkout: prebuilt (Checkout Sessions), no payment links; prices exclude tax ($19 + tax); refund requests "Email me
for approval" (Luis: the terms give no refund for part of a month; Link still refunds where the law requires one).
- Products AISWire Port ($19.00/month, lookup key aiswire_port_monthly) and AISWire Coast ($49.00/month,
  aiswire_coast_monthly), both txcd_10701410, both "Eligible" for Managed Payments.
- Customer portal bpc_1Up8qiBZFry9o2GxaYKHVfjI: cancel at the end of the billing period, cancellation survey, no plan
  switching or quantity changes; login https://billing.stripe.com/p/login/fZu00ieGJffAdQz6Ox2sM00 (the /key page links
  it).
- Webhook we_1Up8sOBZFry9o2GxsxToYfl6 "aiswire-stream" to https://stream.aiswire.com/v1/stripe, active, the four events
  (checkout.session.completed, customer.subscription.created/updated/deleted), snapshot payloads at API version
  2025-08-27.basil: the Dashboard offers no 2025-03-31.basil (the server's own calls); later basil releases only add
  fields, and the handler reads none that basil changed. Its signing secret was not shown to Claude.
- Still Luis's: the restricted key (Checkout Sessions write, Prices read) and the two secrets on Fly
  (`STRIPE_API_KEY`, `STRIPE_WEBHOOK_SECRET`; `AISWIRE_BILLING_PORTAL` is the login above). Until the charging code
  deploys, stream.aiswire.com has no /v1/stripe, so an event before then fails and Stripe retries it for 3 days.
- Public details (Luis, "Fill all four"): support email support@aiswire.com (Namecheap forwarding: MX
  eforward1-5.registrar-servers.com; support@ and a catch-all forward to the operator's Gmail, Dec 21), support URL https://aiswire.com/key, privacy https://aiswire.com/privacy, terms
  https://aiswire.com/terms; branding left at Stripe's defaults. Nothing of the operator's other businesses is on the
  account.
- ~/.aiswire/ops/stripe-live.sh is superseded: the products, portal and webhook exist.

The first test run (fixed payment link), through the real server code on 127.0.0.1 with the memory database and
`stripe listen`:
- **Proved:**
  - a commercial key's Port link carries its id to Checkout;
  - test card 4242 subscribes, **and is charged $20.71 at once, on Dec 21, for a key free until Jan 20**: the fixed
    link knew nothing of the key's free period, so subscribing early charged early and started the paid month that
    day. Caught on Luis's review of the key email; fixed by the per-key checkout below;
  - Managed Payments added South Carolina sales tax at 9% ($19.00 + $1.71 = $20.71) for a Charleston 29401 address,
    and the invoice was paid;
  - checkout.session.completed and customer.subscription.created arrived, were verified and answered 200;
  - the key gained plan port;
  - with its free period moved into the past it was still accepted;
  - a portal cancel sent customer.subscription.updated: still active until Jan 21, 2027 (period end, no refund);
  - ending the subscription sent customer.subscription.deleted, after which the key was refused with the lapsed
    error.
- **Not proved:**
  - live mode, real cards or payouts;
  - Stripe's eligibility review;
  - Postgres in that run (the contract tests cover it);
  - the deployed server on Fly with its secrets;
  - an open websocket being closed by revalidation (unit-tested only);
  - Coast checkout;
  - a renewal, a failed payment or past_due;
  - a buyer outside the US;
  - a subscription that arrives before its key (unit-tested only).
- **Seen:** the card statement reads "LINK.COM* AISWire…" and the page says "Sold through Link": under Managed Payments the
  buyer's statement shows Link, not AISWire alone. Terms v2 and the key email should say so.

**The free period travels with the checkout (Luis, Dec 21, 2026: "The email text is the promise; the plumbing matches
it").** A key's checkout link is now the server's own `GET /v1/subscribe/<plan>?key=<id>`. Each visit makes a Stripe
Checkout Session (Managed Payments on) with `subscription_data[trial_end]` = the key's `free_until`, so the first
charge falls when the free period ends, whenever the holder subscribes. Stripe's Checkout wants a trial to end at
least 48 hours out, so a key with less left gets 49 hours (more free time, never less); a lapsed key pays at checkout.
A key already on a plan goes to the portal. Fixed payment links can't do this: their trial is a fixed number of days
from the day of checkout, not a date per key. The server needs `STRIPE_API_KEY` (a restricted key: Checkout Sessions
write, Prices read); `AISWIRE_CHECKOUT_PORT` and `AISWIRE_CHECKOUT_COAST` are gone.

The second test run (Dec 21, 2026, sandbox): the real server code on 127.0.0.1, its Stripe calls made through the
logged-in Stripe CLI, a test key issued with free_until Jan 20, 2027 15:21:56 UTC. Harness-only: the customer was
made on a Stripe test clock and passed to the session, so the clock could be advanced.
- **Proved:**
  - the key's link answered 303 to a Stripe Checkout that read "29 days free. Then $19.00 per month starting January
    20, 2027. Total due today $0.00" ($20.71 a month with South Carolina's 9%);
  - Stripe accepted Managed Payments with a trial_end;
  - test card 4242 started the trial: a $0 invoice, no charge;
  - the webhook gave the key plan port while trialing;
  - with the clock at Jan 20 14:21:56, an hour before free_until: still no charge;
  - **the first charge: the invoice for $20.71 (subscription_cycle) is dated January 20, 2027, 15:21:56 UTC, the
    key's free_until to the second, and was paid an hour later (Stripe's usual delay before it collects)**;
  - the next period runs Jan 20 to Feb 20, 2027, so renewals fall on the day the free period ended (as terms v2,
    section 4, now says).
- **Not proved:**
  - the server's own HTTP call to Stripe with a real restricted key (unit-tested with a fake Stripe; the CLI made
    the same calls in the run);
  - Stripe's trial-ending reminder email (sandboxes don't send it);
  - a key with under 48 hours left, or a lapsed key, through Stripe (unit-tested only).
- **Seen:** Checkout counts "29 days free" because the trial ends at the hour the key was issued, 30 days on. The
  email's "free until <date>" and Stripe's "starting January 20, 2027" agree.

**Open question for Luis (recorded, not built, Dec 21, 2026):** a free commercial key runs at 2 connections, Port's
ceiling, so a Coast prospect can't try 10 connections during the free month. One thing already bears on it: a holder
who subscribes to Coast early is trialing, and a trialing plan is in force, so they get 10 connections from that
moment at no charge until free_until. No change to limits now.

**What the code does (`aiswire/plans.py`, `aiswire/billing.py`, migration 20261221050000):** each key records its use,
country, OFAC search time and, if commercial, its free period's end. `stripe_subscriptions` holds what the webhook
says: the key, plan, status and paid period. Card data never reaches AISWire. Checkout links carry the key's id, never
the key, and Checkout passes it back as `client_reference_id`. A subscription that arrives with no key (a link passed on without its key id)
waits on /admin, and the next key issued to the same email takes it; one that can't be screened is refunded in Stripe.

**Luis's answers on the approvals (Dec 21, 2026, evening):**
- **The /key page:** approved, minus the Subscribe buttons ("Approve, minus the buttons"). A plan is bought only
  through the per-key links in the key email, after the screen, so no stranger pays before being screened. The page
  keeps the plans table, the 30 free days, the renewal, cancel and statement lines, and a "Manage or cancel a plan"
  link to Stripe's live portal.
- **Terms v2 and the key email:** approved on Dec 21, 2026 ("Approve both"), after Luis's two edits to terms v2
  (renewal on the day the free period ended; "IberiaTech Solutions LLC is not liable") and the Link wording. Not
  published: terms v2 goes to aiswire.com/terms, and the email replaces the Dec 20 one, when paid plans open.
- **The Coast question ("No change for now"):** free commercial keys keep 2 connections. A Coast prospect gets 10 by
  subscribing to Coast early, with no charge before the free period ends.
- **Production (Dec 21, 2026):** both migrations (20261221040000 checks, 20261221050000 plans) go to the production
  database, then main deploys to Fly. The charging code stays off production until Luis says.
- **Git:** the charging work is committed on the local `charging` branch, not pushed: the repo is public.
- **When paid plans open ("Dec 23 free, paid by Jan 22"):** on Dec 23 commercial keys go out with 30 free days. The
  checkout links go into key emails once Stripe's live account and its Managed Payments review are through. The
  deadline is the first commercial key's free period, Jan 22, 2027. If the review is late, the free period is
  extended rather than anyone being charged early.

**Open day, decided (Luis, Dec 21, 2026, late).**
- **The README's promise.** It said pricing is decided on January 31, 2027, the list hears it first, and nothing is
  for sale before then. Luis chose: prices announced on Dec 23, the waitlist emailed them before the README and site
  change, and nobody charged before February 1, 2027. `plans.free_until` makes a commercial key free for FREE_DAYS or
  until `FIRST_CHARGE` (Feb 1, 2027, 12:00 UTC: Checkout shows the date in the buyer's zone, and midnight UTC read
  "January 31" in the Americas in the client test), whichever is later; terms v2 section 3, the /key page, the home
  page's FAQ and the key email say so in one clause each. The README says plainly that pricing came early.
- **Terms v2's effective date.** Version 1 promised 30 days before a change binds existing keys, so v2 applies to
  keys issued from Dec 23 at once and to earlier keys from Jan 22, 2027. Version 1 stays, word for word, at
  aiswire.com/terms/v1. `TERMS_VERSION` is "2" of December 23, 2026 on `charging`, so keys issued after the deploy
  record v2. The notice to existing holders and the waitlist email are drafts in ~/.aiswire/dec23-emails-draft.md,
  for Luis to send before the push.
- **Footers** read "Personal keys free; plans from $19. Not for navigation."
- **GitHub (Dec 21):** Wiki and Projects off; topics ais-data, marine-traffic and nmea added. On Dec 23 the About line
  gains "Free for personal use; paid plans from $19."
- **No co-author (Luis, Dec 21: "make sure claude is not in co-author in github ever"):** no commit or PR credits
  Claude. main's last commit was rewritten without the trailer and force-pushed (3235c62 became ee44caa; same files),
  and the two local `charging` commits were rewritten the same way. Claude Code's attribution is off, and
  .git/hooks/commit-msg refuses a message that credits Claude or Anthropic.

**The /terms/v1 archive is the published text (verified Dec 21, 2026).** site/terms/v1.html was made by copying
site/terms.html as committed on main (a525859, the source Vercel serves), not retyped. Checked three ways:
- the live page, fetched from https://aiswire.com/terms (200, Vercel cache HIT, last-modified Dec 21 16:22 GMT), is
  byte-identical to main's site/terms.html (`cmp`; both SHA-256 808c3c4f…);
- `diff` of the live page against the archive shows only three labelled additions: the `<title>` ("Terms of use,
  version 1"), the meta description, and one note under the lede ("Kept as published. Version 2 … replaces it: for
  keys issued before that day, this version applies until January 22, 2027.");
- with that note taken out, everything from `</head>` to the end of the file is byte-identical to the live page
  (7,279 bytes from `<main>` through the footer, SHA-256 f08573c7… both). The footer keeps v1's own line ("Early
  access: free keys, issued by hand"): the site-wide footer change was undone on the archive so it stays as published.

**The Dec 23 emails wait for Luis's read (Luis, Dec 21, 2026).** The two drafts in ~/.aiswire/dec23-emails-draft.md
(the prices to the waitlist; the version 2 notice to existing key holders) are in Luis's name and he has not read
them yet. They were put in front of him on Dec 21. Nothing in their content changes except by his edits, and neither
is sent until he approves the texts. **Approved on Dec 21, 2026, with one edit:** email 1's "On the site I said pricing would be
decided on January 31" misplaced the promise (the date was in the GitHub README; aiswire.com said only "Nothing is for
sale"), so it reads "I said pricing would be decided on January 31, and that people on the list would hear it first."
The email records a promise being changed, so it has to be accurate about where that promise was made. Email 2 is
the notice v1's change clause requires: it is published, emailed to holders, and takes effect 30 days later. Both
are ready to send on Dec 23; neither is sent yet.

**The client test (Dec 21, 2026, sandbox, Luis as the client at his personal address).** The `charging` server ran
on 127.0.0.1 with the memory database, its Stripe calls going through the sandbox CLI. The site was previewed locally,
and the approved key email was sent to the test address. Luis chose the sandbox now and a live test with his own card
on Dec 23 after the deploy, so that nothing goes public before the emails.
- **Worked:** the key email's Port link opened Checkout at "41 days free … $0.00 due today". Luis started the trial
  with test card 4242, which created a $0.00 invoice and no charge. Both webhooks were answered 200 and the key took
  plan port. The portal showed "Free trial ends Feb 1, 2027 · $20.71 due" ($19 plus South Carolina's 9%). Luis
  cancelled there, Stripe set cancel_at to the free period's end, the webhook kept the key on Port until then, and
  there were 0 charges.
- **Fixed:**
  - `FIRST_CHARGE` was midnight UTC, which Checkout showed as "starting January 31, 2027" in US time. It is now noon
    UTC, which is February 1 in every zone from UTC-11 to UTC+11, and a test checks every zone.
  - After paying, a client landed on /key's request form with nothing to say it worked. /key#subscribed now shows a
    confirmation with the manage/cancel link (CSS :target, no script).
  - The cancel link was buried in the fine print. It now has its own line under the plans ("Already subscribed?")
    and is in every page's footer ("Manage plan"); the /terms/v1 archive is left as published.
- **Wording fixed (Luis: "Name both ways"):** terms v2 section 4, the /key page and the key email said the portal is
  "linked from every receipt". Under Managed Payments, Link sends the receipts, and its customers cancel at link.com
  (Stripe's "How Managed Payments works"). They now name both: our portal (from /key and the key email) and the
  Link account at link.com, which Link's receipts point to. Link also emails a trial-start confirmation and a
  trial-ending reminder before the first charge.
- **Key email, changed on Luis's word ("change the email yes"):** "(30 days, and nobody pays before February 1,
  2027)" sat beside a February 1 date that is about 40 days out for a December key. It now reads "It's free until
  <free_until>; nobody pays before February 1, 2027."
- **Open:**
  - Gmail turns "LINK.COM*" in the plain-text email into a link to link.com.
  - The sandbox portal emails only team members, so the emailed login link is unproved until live.

**Personal keys used for business (Luis, Dec 21, 2026: "Usage flag on /admin" and "Ask for a website at request").**
A personal key is free with one connection, and one connection can feed a business's backend. Two checks, neither
automatic:
- **The key form asks for a website or project, optional.** It is stored in `waitlist.project` (migration
  20261221060000_project.sql; anon may insert it, nothing else) and shown on /admin/waitlist. A company site on a
  request marked personal is easy to see before issuing, and the answer is in writing.
- **/admin/keys flags a personal key that looks like a service:** data in at least 140 of the last 168 hours
  (`plans.SERVICE_HOURS_7D`, from key_usage). The flag says to ask the holder what it runs. A business needs a
  commercial key (terms v2 section 5), and section 11's 7 days' notice applies before revoking. Nothing happens to a
  key by itself.
- Personal sessions are not timed out (Luis left that out; it would bother honest users too).

**Sending as support@aiswire.com (Luis, Dec 21, 2026: the Dec 23 emails come from support@, not a gmail.com
address).** Namecheap only forwards mail *to* aiswire.com, into Luis's Gmail; it sends nothing. Mail
*from* support@ is written in that Gmail and leaves through Resend, which signs it as aiswire.com. Set up Dec 21:
1. Gmail "Send mail as" `AISWire <support@aiswire.com>`, confirmed through the forwarding; replies go from the address
   a message was sent to. It first used smtp.gmail.com with a Google app password (Luis's): the test arrived with
   SPF pass for gmail.com but DMARC fail and "via gmail.com", because the envelope was the gmail.com address.
2. Done Dec 21, 2026 (Luis: "yes"): aiswire.com's SPF is now
   `v=spf1 include:spf.efwd.registrar-servers.com include:_spf.google.com ~all`. The forwarding's own SPF record is
   locked under Mail Settings; a TXT record at @ in Host Records replaces it rather than sitting beside it (checked
   on dns1 and dns2.registrar-servers.com: one v=spf1 record; MX unchanged).
3. Resend (Luis: "Yes, set it up now" and "New free account as support@"): a free account of its own, signed up as
   support@aiswire.com, nothing shared with Standshot's. Domain aiswire.com, region us-east-1, sending only
   (receiving off, so the forwarding's MX stays), click and open tracking off (the site promises no trackers).
   Records added at Namecheap Host Records: CNAME `send` → send.forge.rmta.net (return path), CNAME `rsend` →
   rsend.forge.rmta.net, TXT `resend._domainkey` (DKIM, a 1024-bit key), TXT `_dmarc` `v=DMARC1; p=none;` (report
   nothing, enforce nothing: a first DMARC record). Verified by Resend 3:23 PM; @'s MX and SPF unchanged.
4. Luis made the API key (Sending access, aiswire.com only; it is in Gmail and nowhere else) and switched the Send-as
   SMTP to smtp.resend.com, port 587, TLS, username `resend`.
5. Gmail's signature "AISWire" is the default for support@ only, new mail and replies (Luis: "Polish, same words",
   then "more professional like Standshot", then "Upload it into Gmail now" for the logo): the logo, a cyan rule,
   Luis Lozoya, AISWire, "Live AIS from real harbor stations, over one websocket", aiswire.com · support@ · GitHub,
   IberiaTech Solutions LLC, Charleston, SC. The personal address keeps its own signature.
6. Tested Dec 21, 2026, 3:44 PM, support@ to Luis's personal address: Inbox, no "via gmail.com", delivered in a
   second over TLS 1.3; SPF pass (return path rsend.aiswire.com), DKIM pass for aiswire.com, DMARC pass. The logo is
   a Drive upload (the signature dialog takes only a link or Drive), shown 48 px; site/apple-touch-icon.png is the
   same tile.

**Search Console (Luis, Dec 21, 2026: "do indexing for ais").** Domain property aiswire.com in Luis's Search Console
account (his personal Google account, with his other sites), verified by a `google-site-verification` TXT record at @ beside
the SPF record; keep it, or the property stops being verified. The sitemap and robots.txt are in `charging` and 404
until the push, so the sitemap is submitted in step 5 of the Dec 23 runbook, not before.

**Readable in bright light (Luis, Dec 21, 2026: "Light/dark switch" and "More contrast in dark", live with the Dec 23
deploy).** The site followed the system setting only, so on a Mac in dark mode the reading sections were dark. Now:
- A sun/moon switch in every page's header (site/theme.js, loaded in the head so nothing flashes). It starts from the
  system setting; a visitor's choice is kept in their browser's localStorage and never sent. The /terms/v1 archive is
  left as published and follows the system setting.
- The maps by day (Luis: "i cant see the map in bright day"; "Day chart in light theme" and "Brighter night chart"):
  in the light theme the hero's harbor chart and the coverage map are a paper chart (pale water, sand land, dark coast,
  ships and words), the message column on white. Dark keeps the night chart, with lighter land, a solid coast and
  brighter names. harbor.js reads the colours from the canvas and redraws when the theme changes.
- Sections in bands (Luis: "maybe add different bg for different sections"; "Alternating bands"): the home page's
  code, coverage and FAQ sections sit on a deeper band (`--band`, warm by day, a lighter navy by night) between
  the plain paper ones, each with full spacing and a thin rule, so the page reads in chapters in both themes.
- Secondary text and links are past WCAG AAA's 7:1 with room for glare: grey text 9.2:1 on light (was 7.5) and
  10.3:1 on dark (was 7.8), the header and code grey 11.6:1 (was 8.9), light-theme links 7.4:1 (was 6.3).

**The Dec 23 trust list (Luis, Dec 21, 2026), checked against the code before any copy changed.**
- **Plan numbers (1):** no page on this branch, on main or on the live site says "1 connection / 200 a second" or
  "one region"; every page already says Port 2 and Coast 10, as terms v2 does. The server has no message-rate or
  region limit: only connections per key, per address and new connections per address per hour.
- **/status (2):** live, aiswire.com/status is a Vercel rewrite to stream.aiswire.com/status and answers 200 (plain
  text counts). The 404 came from the local preview, which didn't apply the rewrites; the preview now does.
- **The client's address in the logs:** the privacy page said a connection's address is "not written to the
  database or the logs", but the stream server logged it as `peer` on connect, update, disconnect and refusal,
  and the live Fly logs showed it. The peer field is dropped from every stream log line (a test scans for it).
  The address stays in memory for the per-address limits. The admin login lines still log the address (the
  operator's own, and anyone trying passwords). Deployed alone on Dec 21, 2026 (Luis: "yes"): Fly release v11
  is main ee44caa plus commit 17fa844 on the local branch `log-no-address` (log lines only; main's 96 tests
  pass). Checked live: a refused connection logs `{"event":"refused","reason":"Api Key Is Not Valid"}`, no
  address. The deploy also applied the three staged Stripe secrets; main's code doesn't read them. Lines logged
  before v11 still carry addresses for as long as Fly keeps its logs.
- **Station table (3):** when /stations.json can't be read, the table shows the last list this browser read,
  labelled "the last known state, as of <time>", or says plainly that the state is unknown; the map pin says so
  too. The list is kept in the visitor's localStorage; the privacy page now says so.
- **The hero's live line** never hid: `display: flex` overrode `hidden`. Fixed.
- **Hero (4):** each URL breaks only between host and path, Copy stays beside it; the sample JSON is set narrower
  and wraps at spaces under 1100px, so it never runs past its card. Checked at 320 to 1920px, both themes.
- **Terms address (5):** no PO Box appears anywhere in the repo or on the live terms, privacy or key pages, so
  neither address was touched. Waiting for Luis.
- **Plans (6), data strip and footer (7):** a Plans section (Personal, Port, Coast; 30 free days; nobody pays
  before Feb 1, 2027) and a data-handling strip on the home page; support@aiswire.com and "Run by IberiaTech
  Solutions LLC" in every footer.
- **Balance (8):** section padding 56 to 88px (was 96), the short column of the code, message and FAQ sections
  follows the long one (sticky), the ship photo cropped to 16:6 at the ship, the antenna photo zoomed to the
  antenna, the dark coverage map's land and coast lighter and heavier.
- **Phones (9):** at 320px the nav, the headline and the comparison table overflowed; the table now stacks, the
  GitHub link hides under 370px, and the headline is 34px there. Nothing runs past the screen from 320px up.

**The second Dec 23 list (Luis, Dec 21, 2026): one definition per live number.**
- **What each live figure counts, now said where it appears.** Three different counts had looked like one:
  `/status`'s "messages per hour" was messages *sent on the stream* (decoded, ruled, deduplicated), counted in
  memory since the last restart, so it read 7, 16, 40 and 65 in the hours after v10 and v11; a station's
  `messages_24h` and its chart count every sentence the station *sent*, all types, before the rules (about 900 an
  hour). `/status` now gives both on labelled lines, "sentences heard from stations, last hour" and "messages sent
  on the stream, last hour", and in the first hour after a restart a fifth line says when counting began. The
  station page's chart says "Messages heard per hour (every type; the stream sends the decoded ones, once)".
- **Ships, last hour** (the hero's live line, the coverage table, the station page) is one count: different MMSIs
  the station heard in the last 60 minutes, leaving out what the rule leaves out. The 10 / 14–16 / 15 seen in one
  check were reads at different moments of a rolling hour (the list and pages are cached a minute each, the hero
  reads once on load). Each place now says "in the last 60 minutes, as of <time>", and after a restart "counted
  since the server restarted at <time>" (`ships_counted_since` in stations.json and each station's JSON).
- **Uptime** on the list counted from the station's database row; its page counted from its first good minute. The
  list now counts from the first good minute too (the 7-day figure and the page's 30-day figure stay labelled by
  their windows).
- **Address (2):** "PO Box 21722" appears nowhere in the repo or on the live site; nothing to replace. The privacy
  page gains "Writing to us": support@aiswire.com, or IberiaTech Solutions LLC, PO Box 30476, Charleston, SC 29417,
  USA, which terms v2 already points to ("the address on the Privacy page"). Legal text: approved by Luis as written
  on Dec 21, 2026.
- **Plans (6):** a Business card, "From $499 a month, connections by agreement, Talk to us". The FAQ's cost answer
  names all three paid plans and their connections, and the commercial answer adds "nobody pays before February 1,
  2027", as terms v2 does.
- **Data strip and footer (7):** a fifth point, "Open source: the server is AGPL-3.0, on GitHub"; addresses "never
  logged or written to disk" (true since v11). Every footer: "Run by Luis Lozoya, IberiaTech Solutions LLC,
  Charleston, SC" (terms/v1 keeps its own).
- **Balance (8):** the closing block sits on the content column like every section above it (it ran from the
  window's edge). Spacing above and below its button, and below the last FAQ answer, is the same 88px.
- **The sample message (10)** is boxed in both themes.
- **Small items (12):** the port field's placeholder reads "For example, Port of Savannah" (it is the port field,
  not the new website field); the plan tables on /key and /terms keep headers and prices on one line from 700px and
  stack on phones (they ran 70 to 146px off a 320 to 390px screen before); the FAQ heading is "Frequently asked
  questions".
- **Not found on any page:** "one station so far", "two receivers", "1 connection / 200 a second", "one region".
- **Phones (13):** home, key, terms, privacy, a station page and the 404 at 320, 360, 390, 414, 768, 1024, 1280 and
  1920px: nothing runs past the screen (the 404's stream address now wraps).

**Dec 23 runbook, run on Dec 21 (Luis, Dec 21, 2026: "let's do it today then!!"; nothing public without his word).**
Moved up two days: terms v2 is published December 21, 2026 and existing keys move to it on January 20, 2027, 30
days later (Luis: "Approve as written"); email 2 says January 20; the README says the open day came two days early
(Luis: "Approve both"). The order and the steps below are unchanged.

> **Warning: pushing main is a publishing act.** Checked Dec 21, 2026:
> - **Vercel deploys aiswire.com to Production on every push to main.** The project's Git link (production branch
>   main, root directory `site`) built Production from 17fa844 within a minute of its push. A push of main publishes
>   the site at once: the prices, terms version 2, /key's plans, the privacy page. A push of any other branch builds a
>   Preview deployment on a vercel.app address.
> - **GitHub publishes the code and the history** the moment main is pushed: the repo is public.
> - **GitHub Actions only tests:** `.github/workflows/ci.yml` runs the tests and gitleaks on every push and deploys
>   nothing.
> - **Fly does not deploy on a push.** Releases v1 to v11 were each a `fly deploy` from this Mac; the push of 17fa844
>   made no release. The stream server changes only with step 2's `fly deploy`.
> - **Supabase does not apply migrations from the repo**: they go in by hand with the Supabase CLI. Checked in the
>   dashboard on Dec 21, 2026: the aiswire project has no GitHub and no Vercel integration, and no connections.
> - **Checked on GitHub the same day:** Vercel is the only app on the repo and the organization; no webhooks, deploy
>   keys, environments or Actions secrets.
> - **main is force-push protected** (branch protection set Dec 21, 2026, Luis): force pushes and deleting main are
>   blocked. Everything else is off on purpose: no required pull request or reviews, no required linear history, no
>   required checks, admins not locked out. That is what lets step 2 push local main straight to GitHub: local main
>   holds the merge of `charging` (two merge commits in all), and it builds on GitHub's main, so the push is a plain
>   fast-forward. A required pull request or linear history would refuse it. Don't turn those on before the push.
>
> - **Stripe, checked in the live Dashboard on Dec 21, 2026:** Managed Payments "Ready to use", all products
>   eligible, tax category "Electronically Delivered Information Services - Business Use"; no activation step asked.
>   The eligibility gate is through: the live client test can run on the day.
>
> So in step 2 the push is the moment the site goes public. The migration goes in first; `fly deploy` follows at
> once, because the new site links checkout and shows the new /status, which only the new server provides.
> `main` was merged locally on Dec 21, 2026 (312c715, 116 tests on it, gitleaks clean), and is not pushed. The same
> day, before any push (Luis: "yes"), the unpushed commits after 17fa844 were rewritten so Luis's personal email
> address appears nowhere in the history (it was in BUILD.md); the files at the tip are unchanged, the merge was
> b08b66a before. Backups: tags `backup/main-before-address-strip` and `backup/charging-before-address-strip`, local
> only and never to be pushed (they still hold the address).
1. Luis sends the two emails, once Luis has approved the texts: the prices to everyone on the waitlist, and the
   version 2 notice to every holder of a key issued before Dec 23. Both go out before step 2, because the README says
   the list was emailed the prices before the page changed. If the texts aren't approved, steps 2 to 4 wait.
2. On Luis's word: apply migration 20261221060000_project.sql (the waitlist's project column) before the site
   deploys, then merge `charging` into main, push (Vercel deploys the site: /terms v2, /terms/v1, /key with the
   plans, the README), and `fly deploy` (the server with checkout and the webhook; the three staged Stripe secrets
   apply).
3. GitHub's About line gains "Free for personal use; paid plans from $19."
4. Checks: /health; /terms, /terms/v1 and /key live; /admin shows checkout links for commercial keys. Then Luis's
   live test as a client, with his own card: a commercial key for his personal address, its Port link ("starting
   February 1, 2027", $0.00 due today), Start trial, the /key#subscribed confirmation, Link's trial-start email and
   receipt (check where they point for cancelling), the portal's emailed login link, then cancel in the portal so
   nothing is ever charged.
5. Search Console, property aiswire.com: once https://aiswire.com/sitemap.xml and /robots.txt answer 200, submit the
   sitemap (Indexing → Sitemaps) and request indexing of https://aiswire.com/ in URL inspection.

**Run on Dec 21, 2026 (Luis: "Yes, go live now"):**
- Step 1 had nobody to write to: /admin showed 0 on the waitlist and 0 live keys (only the operator's own Dec 20 test
  key, revoked), so no email was owed, and the README no longer says one was sent (Luis: "Cut the clause").
- Migration 20261221060000_project.sql applied with the Supabase CLI (the only one missing; checked with a dry run).
- `git push origin main`: 17fa844..d9cf975, a fast-forward; gitleaks clean, 116 tests, no personal address and no
  Claude credit in the range. Vercel published the site at once.
- `fly deploy`: release v12, healthy. Checked live: /health ok; /status with the labelled lines; /, /key, /terms,
  /terms/v1, /privacy, /stations/charleston-1, /robots.txt, /sitemap.xml and /apple-touch-icon.png all 200; /terms
  says "Version 2, published December 21, 2026" and "January 20, 2027"; /admin issues keys under version 2 of
  December 21 with the plans and the sanctions check.
- GitHub's About line gained "Free for personal use; paid plans from $19."
- Search Console: sitemap submitted, "Success", 6 pages. The homepage is already on Google (the old version);
  "Request indexing" hit the account's daily quota ("try again tomorrow"): ask again on Dec 22. The sitemap's
  lastmod brings the recrawl anyway.
- The live client test (Luis: "yes start trial and cancel after"). The first try of the Port link answered "Stripe
  didn't answer just now": Stripe's library refused the request ("Forbidden control character detected in
  headers"). Checked on the server without reading the values: STRIPE_API_KEY and STRIPE_WEBHOOK_SECRET each ended
  in a hidden ESC character (0x1b), so checkout could not start and no webhook would have passed its signature.
  The server's `.strip()` drops spaces and newlines, not ESC. Luis made a new restricted key, "aiswire stream
  server" (Checkout Sessions: Write, Prices: Read, nothing else; the old "aiswire-server" key was never used) and
  re-set both secrets from the clipboard with control characters removed: release v13, both clean.
  Then, as a client with a commercial key at his personal address (issued in /admin after a sanctions search on his
  name and the LLC, 0 results): Stripe's page said "41 days free", "$20.71 per month starting February 1, 2027"
  ($19 plus 9% South Carolina sales tax), $0.00 due today, sold through Link. Start trial returned to
  /key#subscribed ("You're subscribed..."); the webhook tied the subscription to the key and /admin showed
  "Port (trialing)"; Link emailed "Your AISWire subscription is confirmed" (first charge February 1, 2027). The
  portal link from /key asked for the email and sent a login link; the portal showed the plan trialing to
  Feb 1, 2027. Cancelled there ("Access ends on February 1, 2027"), so it ends with the trial and is never charged;
  the server logged customer.subscription.updated for the key.
- The old restricted key "aiswire-server" expired in Stripe (Luis: "delete the old key"); only "aiswire stream
  server" is left. BUILD.md's record pushed as 0044b87.
- A key's status for its holder (Luis: "Key status, no accounts"; "Server first, then site"): GET /v1/key with the
  key in the Authorization header, and the page at aiswire.com/key-status (docs/KEYS.md, "Your key's status").
  `fly deploy`: release v14, healthy; live: no key 401, a wrong key "Api Key Is Not Valid", the preflight from
  aiswire.com allowed and any other origin not. Then `git push origin main` (0044b87..af08493): the page, the link
  on /key, connect-src for stream.aiswire.com, and the privacy line "a connection or a key check" (Luis: "Approve
  the wording"). Checked in Chrome on aiswire.com: a wrong key reads back "That key isn't valid". Hosts' refused
  uploads and a cancelled plan's end date wait in NEXT.md.
- The backup took all nine tables (Luis: "fix the backup missing the two tables"): station_acceptances and
  stripe_subscriptions added, pushed as f70579a. Offsite backups have never run: the Keychain item `aiswire-backup`
  is Luis's to create, then the nightly job is installed and a restore tested.
- The security audit (Dec 21, 2026, Luis: "aduit for security", then "Everything, lows included"). Three
  read-only reviews (the admin page; the public server; data, site and infrastructure) and live checks. Live, and
  sound: HTTPS only on both hosts, TLS 1.0/1.1 refused; Fly-Client-IP can't be spoofed past the limits; no known
  vulnerability in the production packages; Supabase's advisor 0 errors (the one warning is the waitlist's insert,
  by design); GitHub secret scanning, push protection and Dependabot turned on. Fixed, on branch `security-fixes`:
  - High: a station could exhaust the decoder's memory and time with fragment counts up to 99 and endless half
    messages; fragments are now 1..9, at most 1,000 half messages are kept (the oldest dropped), and the ship
    memories are capped at 20,000.
  - Medium: the station page's range figures were measured from the private point, so a few ships' distances gave
    it away; they are now measured from the public 2 km cell's centre. A cancelled or smaller plan kept its extra
    sockets; the re-check now closes the newest beyond the limit. /admin could be locked for everyone by failing
    logins from many addresses; a browser that has logged in before is no longer held by that limit. Checkout
    links and invalid keys are limited per address (10 links, 20 invalid keys a minute), and a link naming no key
    isn't looked up again for a minute. The key form's endpoint refuses requests that come from no page or another
    site, and limits sends per address.
  - Low: the Stripe webhook is read to its end; "²" and other non-ASCII digits are refused, not a crash; an
    acceptance dated year 1 refused; HSTS on stream.aiswire.com; an IPv6 address counts by its /64 for every
    per-address limit; the database's certificate is verified against Supabase's own root (bundled in
    aiswire/certs; checked live: the right host passes, another name fails); every package, the image's base and
    the CI actions pinned, the gitleaks download checksummed, Dependabot proposing updates; the site's scripts moved
    out of the pages, so its CSP allows no inline script (checked in Chrome under the CSP: every page runs); the
    station numbers escaped; the secret scan knows Stripe's webhook secret; /admin logs no address.
  Shipped (Luis: "Deploy, then push"): `fly deploy`, release v15, healthy; it read its station through the verified
  database connection, HSTS on, a wrong key "Api Key Is Not Valid", no database error after a minute. Then
  `git push origin main` (f70579a..ec351c9), CI green, with the privacy line naming the checkout link and the key
  form (Luis: "Approve the wording"). Live: aiswire.com's CSP allows no inline script, and the station page runs
  under it in Chrome; the key form's endpoint answers 403 to a request from no page. Dependabot opened its first
  two pull requests (actions/checkout 7, actions/setup-python 7), left for Luis to review.
- Offsite backups running (Luis: "1 and 2 done"): he created the Keychain item `aiswire-backup`; the nightly job
  com.aiswire.backup is installed (23:45 local, iCloud Drive "AISWire backups", 30 nightly and 12 monthly). The
  first dump, all nine tables, encrypted, restored into a throwaway Postgres: every row count matched the manifest
  (restore test PASSED). He has also logged in to /admin since v15, so his browser carries the device cookie.

**The after-launch list, first pass (Dec 22, 2026, Luis: "yes fix 1-4", then "1-5").**
- **The three test errors before cd4d34b's push:** Docker Desktop was shut down at 22:53:04 on Dec 21, about ten
  seconds before that run ended (its own log), so the database tests lost their throwaway Postgres; the next run found
  no Docker and skipped them. Not a flaky test: six copies of the suite at once all pass. tests/pg.py now says so when
  a Postgres that answered stops answering. Without Docker, 12 database tests are skipped on the Mac; CI runs them.
- **The history scan planned for Dec 23:** every commit on every branch (94 scanned), gitleaks with the default rules
  and with .gitleaks.toml: no leaks; no private hostname or network address; every author a GitHub no-reply address.
  One Gmail address of Luis's was in this file since 1ffbe18; it is out of the current files and stays in
  history (Luis: "Leave history").
- **`days[].messages`:** counted right. On Dec 22 the three days sum to 48,376, the same as the by-hour totals; the
  118,451 noted for Dec 21 could not be reproduced (the day's full count is 32,697). Defined in docs/STATIONS.md, and
  a test ties a day to the sum of its hours.
- **When Charleston 1 goes down:** a question on the home page and "When a station goes quiet" in docs/PROTOCOL.md.
  Text approved by Luis on Dec 22, 2026 ("Approve and push"): no promised time and no refund for an outage.
- **www.aiswire.com** redirects to aiswire.com (308, site/vercel.json).
- **Small fixes:** a station's 24-hour charts say when they begin if it started inside them; the sample message's note
  sits under its box; the coverage table drops "Only this station" while there is one station, so its headers fit on
  one line. The closing button's spacing was already equal (88px above the section's end, as at its top).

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
- **Jan 31, 2027:** dropped as a gate on Dec 21, 2026 (Luis): paid plans open with the open day, once Luis approves
  terms version 2 and the page.
- **January 2027:** one limited counsel review (sanctions and export, the EU questions).

The standing gates:

- No host's data enters the stream until the host has accepted the host licence with the stream use ticked. A US
  host needs no counsel review first; an EU host waits for counsel (Dec 21, 2026).
- No live charge until Luis approves terms version 2, and Stripe's eligibility review approves Managed Payments (or
  Stripe Tax replaces it).
- A secret that reaches a commit stops the work. It is not pushed, and the operator is told.
