# Stations

A station is a receiver (a radio, an antenna and [AIS-catcher](https://github.com/jvde-github/AIS-catcher)) that
posts what it hears to this server, directly, over HTTPS. Its sentences go through its own decoder, the rules
([SUPPRESSION.md](SUPPRESSION.md)) and out to subscribers, tagged with its public name in `MetaData.Station`, but only
while its stream is on.

## Hosts

A host applies at [aiswire.com/host](https://aiswire.com/host) under AISWire's station host terms
([aiswire.com/host/terms](https://aiswire.com/host/terms), version `HOST_LICENCE_VERSION` in `aiswire/terms.py`). The
sign-up (`site/api/host.mjs`) inserts the application into `public.host_applications`, which the public may insert into
and read nothing from: who applied, the station's name if given, its harbor and town, where the antenna is (private)
and the equipment if given, the terms version, the stream use (required) and the range tick (optional, never ticked in
advance).

On `/admin` → **Hosts**, **Approve** adds the station (stream off), records the host's acceptance from the
application itself, naming it (`station_acceptances.application_id`), and sends the host's welcome: nothing is copied
by hand. Approve asks for the host's country and the OFAC search, as every key does (`aiswire/plans.py`).

The welcome (`aiswire/hosts.py`) is an email with a link and nothing secret, sent through Resend when `RESEND_API_KEY`
is set (from `AISWIRE_MAIL_FROM`, `AISWire <support@aiswire.com>` by default; replies go to support@aiswire.com). Its
button opens `aiswire.com/host/welcome#<token>`; the token rides in the URL's fragment, which no browser sends to a
server. The page does nothing until the host presses its button; then `POST /v1/host/reveal` gives the station a new
token, issues the host's Host key, and marks the link used, in one transaction (`public.host_invites`), and the page
shows the station's line and the key, once. Until then the station has a token nobody was shown, so it can't post.
The link works once, for 7 days; only its SHA-256 is stored. While it is unused, **Send a new link** on Hosts ends it
and sends another. Without `RESEND_API_KEY`, or when Resend refuses, `/admin` shows the link once to send by hand.

The operator gets a short email at support@aiswire.com for each new application and each key request, within about a
minute (`aiswire/alerts.py`): what was asked for and a link to `/admin`, never the person's name, email or antenna.

The shape follows what large services do (the research of Dec 21, 2026): secret keys are shown once and never emailed
(Stripe, OpenAI), and OWASP's guidance is no secret in an email and single-use, expiring links that a mail scanner
opening them can't use up.

The station's stream is turned on, on **Stations**, once it is heard. A later change a host asks for in writing (a
tick off or on) is recorded on **Stations**; the latest record counts.

A host's key is free while their station is on watch: sending at least 90% of the time since its first day, counted
over at most the last 30 days (the station host terms, "What you get").

Hosting for the Five Blasts app is a separate program with its own terms (fiveblasts.com/stations), and AISWire reads
nothing from it. A station that feeds both runs two `-H` lines in AIS-catcher, one per service, each with its own
token.

## The line

Each station is added on `/admin` → **Stations**, which shows its token once, inside the exact line for its
AIS-catcher configuration:

```
-H https://<token>@<host>/v1/station gzip on interval 15 response off
```

AIS-catcher takes several `-H` outputs, so the line goes beside any it already has (another network, another
service), which keep working. Restart AIS-catcher after adding it. Only the token's SHA-256 is stored; a lost token
means adding the station again under a new name, or keeping the old one turned off.

## The protocol

```
POST /v1/station
Authorization: Bearer <token>
Content-Encoding: gzip        (optional)
```

This is what AIS-catcher's HTTP output sends: a token before the `@` in the URL becomes a Bearer header. Basic
authentication (`user:password@` or AIS-catcher's `userpwd`) also works, the token being the password.

The body is either AIS-catcher's JSON, one or more sentences per message with the time it heard them:

```json
{"protocol": "jsonaiscatcher", "msgs": [{"rxtime": "20261220150000", "nmea": ["!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"]}]}
```

or plain NMEA lines (its NMEA protocol). Gzipped or not, with or without `Content-Encoding: gzip`. Each sentence with
a good checksum is an AIS sentence that counts; anything else in a post is ignored.

| Answer | When |
|---|---|
| `200 {"ok": true, "messages": <n>}` | Taken: `n` good AIS sentences |
| `401` | No token, or a token no station has |
| `403` | The station is turned off on `/admin` |
| `400` | Not AIS-catcher JSON or NMEA, or a broken gzip |
| `413` | Too large (below) |
| `429` | Posted again within a second (with `Retry-After`) |

| Limit | Value |
|---|---|
| Body on the wire | 2,000,000 bytes |
| Body unzipped | 8,000,000 bytes |
| Sentences per post | 20,000 |
| Posts per station | one per 1 second |

A new station's token works at once: an unknown token makes the server re-read the station list (at most once a
minute), and the list is re-read every 5 minutes anyway.

## What is kept

- **Minutes:** every UTC minute with at least one good AIS sentence, per station, with the count
  (`public.station_minutes`), and the station's last post (`last_post_at`). Counted whether its stream is on or off;
  this is the station's usage, shown on `/admin` as minutes heard in the last 24 hours.
- **Nothing else.** The sentences themselves are not recorded; they are decoded and sent, or dropped.
- **In memory only:** for each station whose stream is on, the ships it heard in the last hour (their MMSIs and when),
  for the public list below; never written, forgotten after an hour and on every restart. Government and Navy vessels
  are never counted.

## The public list

`GET /stations.json` (and aiswire.com's coverage section) lists every station that is on and whose stream is on: its
name is already public, in every message's `MetaData.Station`. Read from the database at most once a minute.

| Field | Meaning |
|---|---|
| `name`, `area` | As entered on `/admin` |
| `slug` | The station page's address: aiswire.com/stations/`slug` |
| `state` | `online` (posted in the last 10 minutes), `offline` (up to 24 hours), `offline_days` (up to 7 days), `dead` (longer), `not_connected` (never posted) |
| `last_heard` | Its last post (UTC), or null |
| `uptime_7d` | Percent of minutes with a good sentence over the last 7 days (or since its first good sentence, if newer) |
| `messages_24h` | Good sentences it sent in the last 24 hours, every type, before the stream's rules (not what the stream sent) |
| `ships_last_hour` | Different vessels (MMSIs) it heard in the last 60 minutes, leaving out the ones the rule leaves out |
| `only_here_last_hour` | Of those, ships no other station heard: what this station adds |

Beside them, `as_of` (when the list was read: it is cached for a minute), `ships_counted_since` (the server's start
time when that was under an hour ago, since ships are counted in memory; otherwise null), and `hosts_offered`: how many waitlist answers said they could host a station (a count, nothing else).
No location beyond the area a host agreed to, and never a host's name or contact.

## Each station's page

`GET /stations/<slug>.json`, shown at aiswire.com/stations/`<slug>` (Charleston 1 is `charleston-1`), is one station's
record, for developers deciding whether it covers what they need and for its host to see it is on watch. Read from
the database at most once a minute; only stations that are on with their stream on have one. Every figure is counted
by the server (`aiswire/station_page.py`); none is typed in.

- **From `station_minutes`:** `uptime_30d` (minutes with a good sentence over the last 30 days, or since its first),
  `hours_on_watch` (all such minutes, in hours), `streak_days` (days in a row at 90% or more, today not breaking it),
  `days` (each local day's uptime and messages), `busiest_hours` (messages by local hour of day over 30 days) and
  `last_24h` (messages per UTC hour). `messages` means the same in all three: good sentences the station sent, every
  type, before the stream's rules (not what the stream sent). A day in `days` runs midnight to midnight in the
  station's time zone (`tz`), so it is the sum of that day's hours, not of `last_24h`, and today's is still growing.
- **Ships, counted as they are heard:** the server keeps, per station, the ships of each UTC hour and of each local
  day (`station_hours`, `station_days`), written once a minute with the station minutes. A restart loses the counts of
  the hour and the day under way, and the stored count then keeps the larger of the two. Government and Navy vessels
  are never counted, as on the list.
- **Range:** only once the operator has set the station's point on `/admin`. The point never leaves the server: the
  page gets `range.centre`, the middle of the 2 km grid cell the point lies in (the station is within about 1.4 km of
  it), a 2 km radius, the farthest ship heard in each of 16 directions over 30 days (`sectors_km`), the median and
  90th-percentile distance, and how many positions were placed. Every distance is measured from `range.centre`, not
  from the point: the ships' positions are on the stream, so distances from the point would give it away (found in
  the Dec 21, 2026 security audit). A position more than 150 km from the centre is taken as a bad report and left
  out.
- **Lines that can't be right (`checks`):** over the last 30 days, `checked` (the station's messages the rules looked
  at), `bad_mmsi` and `jump` (those left out as an MMSI no format allows or a position that jumped,
  [SUPPRESSION.md](SUPPRESSION.md)), and `kept_pct` (the share that passed). Counted per UTC hour in `station_hours`
  with the ships, written once a minute; a restart keeps the larger count of the hour, as for ships. `since` is when
  counting began while that is inside the 30 days, then null. Null altogether until anything has been checked.
  Government and Navy vessels' messages are not counted here, so nothing on the page moves with them.
- **What to check:** the page reads the state and today's uptime and says what a host should look at (power, network,
  AIS-catcher, the antenna). There is no host sign-in yet: the page is public, like the list.

## The host standard

What a station should reach before its stream is turned on, measured on the public list over 7 days. These are the
bar for a host's free access, not a promise the service makes; the station host terms (aiswire.com/host/terms) are the
binding text (the Five Blasts host licence no longer covers AISWire, since December 21, 2026).

| Measure | Minimum |
|---|---|
| Uptime (`uptime_7d`) | 90% |
| Ships heard | 10 in a typical hour |
| Delay | AIS-catcher's `interval` 15 seconds or less (the line above uses 15) |
| Downsampling | None: every sentence it hears, as AIS-catcher's HTTP output sends them |
| Its own receiver | A radio the host runs; never data relayed from another network or service |

A station below the bar for a week is told, then its stream turned off until it is back; its host keeps the stream
free for as long as the station is on watch.

## Its two switches

- **Stream:** off when the station is added. On, its sentences enter the stream; the admin page asks to confirm that
  the host agreed to the stream use first. Off, they are only counted.
- **Station:** on when added. Off, its posts are refused (`403`) and nothing is counted.

## time_utc

A message's `time_utc` is the time the station heard it (AIS-catcher's `rxtime`, to the second) when the station sent
one within the last 15 minutes, else the time its post reached the server ([PROTOCOL.md](PROTOCOL.md)).
