# AISWire

**Live AIS from real stations, over one websocket. Works with your AISStream code: change the URL and the key.**

AISStream closes on December 31, 2026, after four years as a free global AIS
websocket. AISWire speaks its protocol: the same subscription message, the
same message JSON, the same message types. Your client keeps its parser. You
change the address and the key, and that's the switch. One field is added:
`MetaData.Station`, the station that heard the message.

```diff
- wss://stream.aisstream.io/v0/stream
+ wss://stream.aiswire.com/v0/stream
```

## Where it stands

- **Coverage:** Charleston Harbor, South Carolina, today, from our own
  station, Charleston 1. More US harbors as hosts put stations up
  (aiswire.com/host). It is not a global feed, and this page
  won't pretend it is. If your port isn't covered yet, the options at the
  bottom of this page are what else there is.
- **Live:** Charleston 1 has been on the stream since December 20, 2026.
  aiswire.com shows its state and the ships it heard in the last hour.
- **Keys:** a personal key is free, with one connection, for your own
  projects. Hosts' keys are free while their station is on watch. A
  commercial key is free for 30 days, and nobody pays before February 1,
  2027; then it's Port at $19 a month (2 connections) or Coast at $49 (10).
  Every key is still issued by hand: ask at aiswire.com/key and tell me which
  port you need. Check a key's plan, free period, connections and use at
  aiswire.com/key-status, or from code at `GET /v1/key`
  ([docs/KEYS.md](docs/KEYS.md#your-keys-status)).
- **Dates:** December 21, 2026 is the open day, two days before the 23rd I
  had planned. I had said pricing would be decided on January 31, 2027. It
  came early, on the open day. The promise that mattered holds: nobody is
  charged before February 1, 2027.

## Clean by rule

A message heard by two stations is sent once. Government and Navy vessels
are left out, by a rule anyone can read: docs/SUPPRESSION.md. Everything that
differs from AISStream, and the limits on a key: docs/PROTOCOL.md.

## Host a station

If you already run an AIS station, or you would put one up in a US port, that
is how AISWire grows. Hosts apply at aiswire.com/host, under AISWire's own
station host terms (aiswire.com/host/terms), and get a free Host key while
their station is on watch. An approved host gets a welcome email whose link
shows their station's line for AIS-catcher and their Host key, once;
aiswire.com/host/setup shows where the line goes. Hosting for the Five Blasts
app is separate, at fiveblasts.com/stations; a station can feed both, with one
line for each.

Every station on the stream is listed on aiswire.com with its state, 7-day uptime and the
ships only it hears (docs/STATIONS.md, which also sets the host standard). The terms, with
the credit line "Data: AISWire hosts", are live at aiswire.com/terms (version 2, Dec 21, 2026, with the plans;
version 1 stays at aiswire.com/terms/v1).

A host's station feeds the stream only after they accept the station host terms
with AISWire's stream use ticked, and its range shows only if they tick that too.

## The code

The server is this repo, under the AGPL-3.0 licence (LICENSE): the stream,
the intake stations post to, and the rules above, with their tests.

The moving chart on aiswire.com is a replay, labelled as one: NOAA's AIS
record for Charleston Harbor on October 12, 2024 (MarineCadastre, public
domain), drawn on the US Census Bureau's TIGER/Line water (public domain) at
90 times speed, with the same rule for government and Navy vessels.
scripts/build_harbor.py builds it. The photo of ONE München is Brian
Stansberry's (CC BY 4.0); the fonts are Archivo, Public Sans and Martian Mono
(SIL Open Font License, in site/fonts).

## Other options

If AISWire doesn't cover your port yet, here is what else you can switch to,
written by someone who had to answer the same question. I run Five Blasts, a
harbor app that logs ship movements in nine harbors, and it ran on AISStream
too.

Prices and terms below are as of December 19, 2026 (Kystverket, AIS Fleet and AIS Commons, December 20). Check each service's own
page before you count on any of it.

### Services in the same format

**Open Waters AIS.** A drop in replacement with a far wider network than
AISWire's today. Same message format as AISStream, so most projects switch
by changing the URL and the key. Free for personal use. Paid plans run 14, 24 and 49 dollars a month, and paid
plans allow commercial use. Contributors share their receptions under CC0 and
the combined database under ODbL. One honest caveat: part of its network today
is relayed from AISHub and from AISStream itself, so its coverage in some
ports may shrink in 2027. In the boxes I watch, its own volunteers add real
coverage in Miami.

**AISHub.** Free, but it is a cooperative, not a vendor. You run a station,
you share what it hears, and you get the whole network back, as long as your
station holds 90 percent uptime over seven days and hears at least ten
vessels. Its terms allow showing ships in your app, paid features included. Its
terms do not allow passing the raw data on to anyone else, for free or for
money. If you only need data for your own app and you can put an antenna up,
this is a real answer. It is the one Five Blasts uses now.

**aprs.fi.** Free for free apps. Paid apps negotiate. Worth a look if your
project is a hobby project.

### Other live streams

**Pelyr.** A live websocket stream, an HTTPS API and an MCP server, run from
Austria. It uses its own message format, so switching means rewriting your
parser. The free tier is for non-commercial use; paid tiers allow commercial
use and are priced at checkout. Its terms bar passing the raw data on to
anyone. Its sources page names government feeds in Finland and Norway, plus
community stations without saying where they are.

**AIS Commons.** A free network for people who feed it, run by Solward Kft. in
Hungary, which also runs a commercial ship data API. While one of your stations
sends data that passes its checks, you get everything the network hears back:
a websocket of decoded JSON, a raw NMEA stream and a REST API. It is not a drop
in replacement: its own message format, and access only while you feed. Its
terms allow commercial use, serving the data to your own customers included,
with a credit and link on your site; they bar relaying its feed, raw or as a
mirror. It keeps positions for about two hours. It is new, and its network
is still small.

**Kystverket.** Norway's coastal administration streams raw AIS for Norwegian
waters over a plain TCP socket, free and with no signup. It is raw NMEA, not
JSON, so you parse the sentences yourself, and it covers Norway only. Fishing
boats under 15 metres and leisure boats under 45 metres are left out. The data
is under Norway's open government licence (NLOD) and must be credited to
Kystverket. BarentsWatch offers the same data through an API.

**VT Explorer.** Raw NMEA feeds over TCP or UDP and a live API, by
subscription, priced on request by area and traffic. Its terms grant the right
to view the data; copies, distribution and use in online services need a
separate licence.

### Paid APIs

**VesselFinder.** 175 to 1,470 euros a month in credits. Its terms bar
redistribution and bar building a competing service on its data.

**Datalastic.** 199 euros a month and up. Its terms bar raw data in a public
facing app, so it fits internal tools better than products.

**Data Docked.** 80 to 400 euros a month for terrestrial data.

**AIS Fleet.** A map and apps for following vessels, from Saillogger LLC: free
for five boats, 1.99 dollars a month for Plus and 4.99 for Pro, with an MCP
server for AI assistants on the paid plans. For data, it sells single
positions, tracks and port calls per request, paid over machine payment
protocols, and a partner API by email. No live stream. Its sources page names
its members' receivers, AISHub contributors and the Finnish and Norwegian
government feeds.

**Kpler, which owns MarineTraffic.** No public price. Everything by contract.
Real coverage, real money.

### Receive it yourself

The cheapest long term answer is a receiver of your own. A software defined
radio or a dedicated AIS receiver, a small computer, and an antenna will hear
every ship within about 15 to 20 nautical miles of your roof, and the data is
yours because you received it. AIS Catcher is the open source software most
people run. This is work, not a signup, and it only covers where you live. It
is also how every network on this page got its data in the first place.

### If you do not need it live

NOAA publishes United States AIS through MarineCadastre, free under CC0, about
two months behind. Useless for a live map. Fine for research and history.

## Who wrote this

Luis Lozoya. I build Five Blasts (fiveblasts.com) and AISWire, and I am based
in Charleston, South Carolina. If I got something on this page wrong, open an
issue and I will fix it. Questions about AISWire go to GitHub issues too; a
request to remove your details goes by email (aiswire.com/privacy).

## Sources

- AISStream: https://aisstream.io/documentation and https://github.com/aisstream
- Open Waters AIS: https://openwaters.io/ais/pricing/ and https://openwaters.io/ais/faq/license/
- AISHub: https://www.aishub.net/terms
- aprs.fi: https://aprs.fi/page/api
- Pelyr: https://pelyr.com/pricing/, https://pelyr.com/pelyr-data-license and https://pelyr.com/sources
- AIS Commons: https://aiscommons.org/terms and https://aiscommons.org/docs
- Kystverket: https://www.kystverket.no/sjotransport-og-havn/ais/tilgang-pa-ais-data/
- AIS Fleet: https://aisfleet.com/docs/plans-and-billing/, https://aisfleet.com/docs/how-ais-works/ and https://aisfleet.com/llms.txt
- VT Explorer: https://vtexplorer.com/ais-data-en and https://vtexplorer.com/terms-of-use-en
- VesselFinder: https://www.vesselfinder.com/vessel-positions-api and https://www.vesselfinder.com/terms
- Datalastic: https://datalastic.com/pricing/ and https://datalastic.com/terms-of-services/
- Data Docked: https://datadocked.com/pricing
- Kpler: https://www.kpler.com/product/maritime/data-services
- AIS-catcher: https://github.com/jvde-github/AIS-catcher
- MarineCadastre: https://hub.marinecadastre.gov/pages/vesseltraffic
- US Census Bureau TIGER/Line: https://www.census.gov/geographies/mapping-files/time-series/geo/tiger-line-file.html
