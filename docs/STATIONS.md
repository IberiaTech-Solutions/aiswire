# Stations

A station is a receiver (a radio, an antenna and [AIS-catcher](https://github.com/jvde-github/AIS-catcher)) that
posts what it hears to this server, directly, over HTTPS. Its sentences go through its own decoder, the rules
([SUPPRESSION.md](SUPPRESSION.md)) and out to subscribers, tagged with its public name in `MetaData.Station`, but only
while its stream is on.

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

## Its two switches

- **Stream:** off when the station is added. On, its sentences enter the stream; the admin page asks to confirm that
  the host agreed to the stream use first. Off, they are only counted.
- **Station:** on when added. Off, its posts are refused (`403`) and nothing is counted.

## time_utc

A message's `time_utc` is the time the station heard it (AIS-catcher's `rxtime`, to the second) when the station sent
one within the last 15 minutes, else the time its post reached the server ([PROTOCOL.md](PROTOCOL.md)).
