# Sources: what AISWire takes in, under what terms

Started Dec 20, 2026 (the operator's research sync). Every source AISWire touches is listed here with its licence and
what it may be used for. A source not listed here is not used. If a source's terms change, its row says what changes,
and anything it supplied can be removed on its own (see "Kept apart").

## The rules

1. **Every record carries its source.** Each message in the stream carries `MetaData.Station`, the station that heard
   it (PROTOCOL.md). The intake takes messages only from stations with their own token, so a message with no station
   can't enter the stream.
2. **AISHub's data never enters the stream**, in any form. AISHub's terms forbid passing on raw AIS, positions or tracks,
   free or paid. From Jan 1, 2027 that binds existing members too.
3. **USCG NAIS data never enters the stream.** NAIS is the Coast Guard's own feed: access by interagency agreement,
   and no retransmission, sharing or commercial use without approval.
4. **aisstream.io data is restricted.** It never published terms or a data licence, so nothing from it enters the
   stream. AISWire matches its protocol, not its data.
5. **Kept apart.** The stream keeps no archive of messages. What it stores (per-minute station uptime, per-hour and
   per-day ship counts) is kept per station, so one station's records can be removed alone. The replay on aiswire.com
   is one NOAA file in its own folder.

`tests/test_repo.py` checks rules 2 to 4 in the code: the server connects to no outside feed.

## The register

| # | Source | What it is | Licence or terms | Used for | Credit |
|---|---|---|---|---|---|
| 1 | **Hosts' own receivers** (today Charleston 1, our own) | AIS a station's own antenna hears, sent live to `/v1/station` | Own reception: in the US, facts with no copyright or database right (BUILD.md, "The legal basis"). Hosts' stations join under the host licence, by consent. | The live stream; each station's public page | "Data: AISWire hosts" |
| 2 | **NOAA Office for Coastal Management, MarineCadastre.gov** | US AIS as recorded by the Coast Guard and released by NOAA, by year | Public domain (CC0) | The replay on aiswire.com only, labelled "Replay"; never the live stream | "Replay: NOAA Office for Coastal Management, MarineCadastre.gov" |
| 3 | **AISHub** | A data-sharing cooperative of volunteer stations | Its terms forbid passing raw AIS, positions or tracks on to anyone | **Nothing.** Never in the stream. A receiver that also feeds AISHub sends AISWire its own reception, never AISHub's data. | n/a |
| 4 | **aisstream.io** | A free global AIS websocket, closing Dec 31, 2026 | No published terms (its terms address returns 404) | **Nothing.** Restricted. AISWire speaks its protocol; none of its data is used. | n/a |
| 5 | **USCG NAIS** | The Coast Guard's own national AIS network | Interagency agreement; no retransmission or commercial use without approval | **Nothing.** Never in the stream. (MarineCadastre's yearly files, row 2, are NOAA's public release.) | n/a |

### Not AIS: the chart on aiswire.com

| Source | Licence | Used for | Credit |
|---|---|---|---|
| US Census Bureau, TIGER/Line | Public domain | The harbor chart's water and land | "Chart: US Census Bureau TIGER/Line and Natural Earth" |
| Natural Earth | Public domain | The chart's coastline at small scale | Same line |

### Clean live sources, if ever needed (none used)

| Source | Licence | Condition |
|---|---|---|
| Finland, Fintraffic Digitraffic | CC BY 4.0 | Credit Digitraffic on every use |
| Norway, Kystverket | NLOD 2.0 | Credit the Norwegian Coastal Administration. Kystverket leaves out fishing boats under 15 m and leisure boats under 45 m. |

Adding one needs its own row here first, its own source tag, and its own place in the stream's metadata.
