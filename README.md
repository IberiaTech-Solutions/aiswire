# AISStream is shutting down. Here are your options.

AISStream closes on December 31, 2026, after four years as a free global AIS
websocket. A lot of projects, mine included, built on it. This page is a plain
list of what you can switch to, written by someone who had to answer the same
question. I run Five Blasts, a harbor app that logs ship movements in nine
harbors, and it ran on AISStream too.

Prices and terms below are as of December 19, 2026. Check each service's own
page before you count on any of it.

## Services in the same format

**Open Waters AIS.** The closest thing to a drop in replacement. Same message
format as AISStream, so most projects switch by changing the URL and the key.
Free for personal use. Paid plans run 14, 24 and 49 dollars a month, and paid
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

## Other live streams

**Pelyr.** A live websocket stream, an HTTPS API and an MCP server, run from
Austria. It uses its own message format, so switching means rewriting your
parser. The free tier is for non-commercial use; paid tiers allow commercial
use and are priced at checkout. Its terms bar passing the raw data on to
anyone. Its sources page names government feeds in Finland and Norway, plus
community stations without saying where they are.

**VT Explorer.** Raw NMEA feeds over TCP or UDP and a live API, by
subscription, priced on request by area and traffic. Its terms grant the right
to view the data; copies, distribution and use in online services need a
separate licence.

## Paid APIs

**VesselFinder.** 175 to 1,470 euros a month in credits. Its terms bar
redistribution and bar building a competing service on its data.

**Datalastic.** 199 euros a month and up. Its terms bar raw data in a public
facing app, so it fits internal tools better than products.

**Data Docked.** 80 to 400 euros a month for terrestrial data.

**Kpler, which owns MarineTraffic.** No public price. Everything by contract.
Real coverage, real money.

## Receive it yourself

The cheapest long term answer is a receiver of your own. A software defined
radio or a dedicated AIS receiver, a small computer, and an antenna will hear
every ship within about 15 to 20 nautical miles of your roof, and the data is
yours because you received it. AIS Catcher is the open source software most
people run. This is work, not a signup, and it only covers where you live. It
is also how every network on this page got its data in the first place.

## If you do not need it live

NOAA publishes United States AIS through MarineCadastre, free under CC0, about
two months behind. Useless for a live map. Fine for research and history.

## What I am testing

I am testing whether a small stream of United States ports, heard by stations
our hosts run themselves, is worth building. Same format as AISStream. Clean
by rule, with government vessels left out and each message tagged with the
station that heard it. Nothing is for sale and nothing is built. There is a
waitlist at fiveblasts.com/stream. Tell me which port you need. I decide on
January 31, 2027, and everyone on the list hears the answer either way.

If you already run a station, or you would put one up in a US port, the
waitlist asks about that too. Hosts would get the stream and Five Blasts Pro
free while their station is on watch.

Host signup: fiveblasts.com/stations

## The code in this repo

The stream server lives here, beside this guide, under the AGPL-3.0 licence
(LICENSE). It speaks AISStream's protocol, with one added field naming the
station that heard each message. The protocol and how it differs from
AISStream: docs/PROTOCOL.md. Which vessels are left out, and why:
docs/SUPPRESSION.md.

## Who wrote this

Luis Lozoya. I build Five Blasts (fiveblasts.com) and I am based in
Charleston, South Carolina. If I got something on this page wrong, open an
issue and I will fix it.

## Sources

- AISStream: https://aisstream.io/documentation and https://github.com/aisstream
- Open Waters AIS: https://openwaters.io/ais/pricing/ and https://openwaters.io/ais/faq/license/
- AISHub: https://www.aishub.net/terms
- aprs.fi: https://aprs.fi/page/api
- Pelyr: https://pelyr.com/pricing/, https://pelyr.com/pelyr-data-license and https://pelyr.com/sources
- VT Explorer: https://vtexplorer.com/ais-data-en and https://vtexplorer.com/terms-of-use-en
- VesselFinder: https://www.vesselfinder.com/vessel-positions-api and https://www.vesselfinder.com/terms
- Datalastic: https://datalastic.com/pricing/ and https://datalastic.com/terms-of-services/
- Data Docked: https://datadocked.com/pricing
- Kpler: https://www.kpler.com/product/maritime/data-services
- AIS-catcher: https://github.com/jvde-github/AIS-catcher
- MarineCadastre: https://hub.marinecadastre.gov/pages/vesseltraffic
