# The protocol

The stream speaks [AISStream](https://aisstream.io/documentation)'s websocket protocol, so a client written for
AISStream changes its URL and its API key and nothing else. This page lists what is the same, the one field added,
and every difference.

## Connecting

```
wss://<host>/v0/stream
```

Within **3 seconds** of connecting, send one JSON subscription:

```json
{
  "APIKey": "<your key>",
  "BoundingBoxes": [[[32.5, -80.2], [33.0, -79.5]]],
  "FiltersShipMMSI": ["368207620"],
  "FilterMessageTypes": ["PositionReport"]
}
```

- `APIKey` (required): a key issued by the operator ([KEYS.md](KEYS.md)).
- `BoundingBoxes` (required): a list of boxes, each two corners `[[lat, lon], [lat, lon]]` in any order. A message
  is sent when its position is inside any box, corners included. A static message that carries no position of its
  own is placed by the ship's last known position.
- `FiltersShipMMSI` (optional): up to 50 MMSIs, as strings.
- `FilterMessageTypes` (optional): AISStream's message type names.

An empty optional list means no filter. Sending another subscription on the same open socket replaces the filters;
the `APIKey` cannot change.

## Messages

Each message is AISStream's envelope:

```json
{
  "MessageType": "PositionReport",
  "MetaData": {"MMSI": 368207620, "MMSI_String": 368207620, "ShipName": "", "latitude": 32.78,
               "longitude": -79.92, "time_utc": "2026-12-20 15:00:00.000000000 +0000 UTC",
               "Station": "Charleston"},
  "Message": {"PositionReport": {"MessageID": 1, "UserID": 368207620, "...": "..."}}
}
```

The message types sent today, decoded from raw AIS by [`aiswire/decoder.py`](../aiswire/decoder.py), each with
every field AISStream's body carries, in AISStream's names, key order, nesting and types:

| AIS message | `MessageType` |
|---|---|
| 1, 2, 3 | `PositionReport` |
| 5 | `ShipStaticData` |
| 18 | `StandardClassBPositionReport` |
| 19 | `ExtendedClassBPositionReport` |
| 24 | `StaticDataReport` |

A filter may name any of AISStream's other types; it is accepted and matches nothing yet.

### The one added field

`MetaData.Station`: the public name of the station that heard the message. It is added; nothing in AISStream's
envelope is renamed or removed.

### The rules

Government and Navy vessels are left out and a transmission heard by two stations is sent once. The exact rule is in
[SUPPRESSION.md](SUPPRESSION.md). It is the same for every key.

## Errors

Anything refused is answered with one message, `{"error": "<text>"}`, and the socket is closed (code 1008).

| When | `error` |
|---|---|
| The key is unknown or revoked (AISStream's own wording) | `Api Key Is Not Valid` |
| The key database could not be reached and this key has not been seen recently | `Api Key could not be verified right now, try again shortly` |
| A commercial key past its 30 free days with no paid plan | `Api Key's free period has ended: subscribe at aiswire.com/key to keep using it` |
| A commercial key whose plan has ended (cancelled or unpaid) and whose free days are over | `Api Key's plan has ended: subscribe at aiswire.com/key to keep using it` |
| No subscription within 3 seconds | `Subscription message not received within 3 seconds of connecting` |
| The key already has its maximum number of open connections | `Too many connections for this Api Key` |
| The key already has its maximum from this client address | `Too many connections for this Api Key from this address` |
| The key's session limit is reached | `Session limit reached: connections with this Api Key last at most <n> seconds; reconnect to continue` |
| The key's new connections from this client address in the last hour are at its limit | `Too many new connections for this Api Key from this address in the last hour; try again later` |
| This client address sent 20 invalid keys in the last minute | `Too many invalid Api Keys from this address; try again in a minute` |
| A later subscription names another key | `APIKey cannot change on an open connection` |
| The subscription is malformed | a sentence saying what is wrong, e.g. `BoundingBoxes is required: ...` |

A revoked key is refused at its next connection, and its open sockets are closed with `Api Key Is Not Valid` within
about a minute. A key that is now allowed fewer connections (a plan cancelled or changed, a limit lowered) keeps its
oldest sockets up to the new limit; the newest beyond it are closed with `Too many connections for this Api Key`
within about a minute.

Other closes: `1001` when the server is stopping (reconnect), `1013` when a subscriber stayed too far behind (see
Limits), `1011` when a send failed.

## When a station goes quiet

A station that loses power or its network sends nothing, and the stream says nothing about it: open connections stay
open, no error is sent, and the websocket pings go on. Messages start again by themselves when the station is back;
what it missed is not sent later. So don't read silence as a broken connection. Check the station's `state` in
https://aiswire.com/stations.json: it turns `offline` 10 minutes after the station's last post (the list is read at
most once a minute). Reconnect when the socket closes, not when it is quiet.

## Limits

| Limit | Value |
|---|---|
| Connections per key | set per key by the operator (2 by default) |
| Connections per key per client address | set per key, optional |
| Session length | set per key, optional; the socket is closed with the error above |
| New connections per key per client address per hour | set per key, optional |
| Bounding boxes per subscription | 100 |
| MMSIs per subscription | 50 |
| Subscription message size | 64 KB |
| Messages waiting for one subscriber | 2,000; beyond that, newer messages are dropped for that subscriber only |
| Behind for 30 seconds | the subscriber is closed with `1013` |

The client address is the one the hosting proxy reports (`Fly-Client-IP` on Fly), else the connection's peer. An
IPv6 address counts by its /64 (the block one line or one host usually holds), so moving between addresses in it
doesn't reset a per-address limit.

## Differences from AISStream

- **One added field**, `MetaData.Station` (above).
- **Message types**: only the five above are decoded today.
- **MetaData**: `ShipName` is the ship's last known name, trimmed, never padded; `MMSI_String` is added by the server
  (a number, as AISStream sends it).
- **Short messages**: a message a transmitter sent short (some cut type 5) carries `null` for the fields it lacks,
  where AISStream may send zeros.
- **No usable position**: a position report whose position is "not available" (latitude 91 or longitude 181) is
  dropped, not sent.
- **`time_utc`** is the time the station heard the message, to the second, when its post carries one (AIS-catcher's
  `rxtime`) within the last 15 minutes; otherwise the time its post reached the server. Stations post every 15
  seconds or so, so a message without its own time can be up to about 15 seconds older than its `time_utc` says.
- **Coverage**: only what the stations posting to this server hear, and only those whose stream is on
  ([STATIONS.md](STATIONS.md)).
- **Errors** other than the invalid key use this server's own wording (table above), and the limits above are this
  server's.
- **The rules**: government and Navy vessels are left out and duplicates across stations are sent once
  ([SUPPRESSION.md](SUPPRESSION.md)).

## Status

`GET /status` answers in public, one figure a line:

```
stations connected 1
sentences heard from stations, last hour 1180
messages sent on the stream, last hour 940
subscribers connected 2
```

A browser asking for `aiswire.com/status` (its `Accept` header names `text/html`) is shown a page instead: the same
figures with a verdict and the stations, read from this text and `/stations.json`. Everything else, `curl` and monitors
included, gets the text above.

A station is connected when it has sent a sentence into the stream in the last 5 minutes (a station whose stream is
off is not counted). The two hourly counts measure different things, and each is labelled:

- **sentences heard from stations**: every sentence stream-on stations sent in the last 60 minutes, of every type,
  before decoding. This is what a station's page counts (its `messages_24h` and its "messages heard per hour" chart).
- **messages sent on the stream**: messages that reached subscribers in the last 60 minutes, after decoding (the five
  types the stream carries), the rules and deduplication. A message two stations heard is sent once.

Both are counted in memory and start again when the server restarts. Within the first hour a fifth line says so:
`counted since the server started at 14:05 UTC, under an hour ago`. `GET /health` answers `ok` and the server's counters.
