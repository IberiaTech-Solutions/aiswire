# What the stream leaves out, and why

Every message goes through the same rules before any subscriber sees it, whatever key the subscriber holds. The
rules live in [`aiswire/rules.py`](../aiswire/rules.py). This page states them in words, and
`tests/test_docs.py` fails the build if this table and the code ever disagree.

## The rule, as the code applies it

| Rule | Values |
|---|---|
| Excluded MMSI prefixes (nine-digit MMSIs) | `3669`, `111` |
| Excluded ship types | `35`, `55` |
| Excluded MMSIs (named government ships) | `366698000`, `366235000`, `366670000`, `366206000`, `367862000`, `369958000` |
| Dedupe window | `30` seconds |
| Country codes (MID) in use | `201` to `775` |
| Impossible speed | above `100` knots |
| Smallest jump checked | `1` km |
| Last believed position forgotten after | `600` seconds |
| Jumps in a row before the new position is believed | `3` |

## Government and Navy vessels

A message is left out when either of these is true:

1. **Its MMSI is in an excluded block.** The MMSI has nine digits and starts with:
   - `3669`: the block the United States assigns to federal government vessels;
   - `111`: search and rescue aircraft (ITU-R M.585).

   An MMSI that starts `366` but not `3669` is a normal US vessel and is sent, unless it is on the named list below.
2. **Its ship's declared type is excluded.** AIS static messages declare a ship type (ITU-R M.1371):
   - `35`: military operations;
   - `55`: law enforcement.

   The type is read from `ShipStaticData.Type` (Class A), from `StaticDataReport` part B's `ShipType` when part B
   is valid (Class B), and from `ExtendedClassBPositionReport.Type`. It is learned from any station: a ship declared
   military in a static message heard by one station is left out of every station's messages.

3. **Its MMSI is on the named list.** Some government ships use an ordinary MMSI and declare an ordinary type, so
   neither rule above catches them. They are named here one by one as they are found (the first, Dec 20, 2026, in
   NOAA's public record of Charleston Harbor):
   - `366698000`: CAPE DECISION, MARAD Ready Reserve Force;
   - `366235000`: CAPE DOMINGO, MARAD Ready Reserve Force;
   - `366670000`: CAPE DOUGLAS, MARAD Ready Reserve Force;
   - `366206000`: CAPE EDMONT, MARAD Ready Reserve Force;
   - `367862000`: JOSHUA HUMPHREYS, Navy fleet oiler (Military Sealift Command);
   - `369958000`: THOMAS JEFFERSON, NOAA survey ship.

**Before a ship's type is known**, that is, before any station has heard a static message from her, her messages
are sent (unless her MMSI is in an excluded block). Static messages come every six minutes from a Class A ship, so
a military or law enforcement vessel that declares its type can appear for up to a few minutes after the server
starts or after she comes into range, until her first static message is heard. From then on nothing more of hers is
sent, the static message that declared it included.

**A later declaration wins.** If a later static message from the same MMSI declares another type, her messages are
sent again. The server remembers up to 200,000 ships' types; the least recently declared are forgotten first.

Vessels that turn their AIS off, or never declare one of these types, are not detected by this rule. It is a rule
applied to what is broadcast, not a promise about every government vessel.

## Lines that can't be right

Some lines are well formed and still can't be true: a transponder left on its factory settings, a mistyped number,
two ships sharing one MMSI, or a GPS that slipped. Two checks leave them out.

1. **An MMSI no format allows.** ITU-R M.585 gives every MMSI a shape, and most carry a country code (the MID, three
   digits). A message is left out when its MMSI:
   - is `0`, or has more than nine digits;
   - starts with a digit or prefix no station may use: `1` other than `111`, or `9` other than `970`, `972`, `974`,
     `98` and `99`;
   - carries a country code outside `201` to `775`, the range in use: ships (MID first), coast stations (`00` then
     the MID), group calls (`0` then the MID), handhelds (`8` then the MID), and craft with a parent ship and aids to
     navigation (`98` or `99` then the MID). For example `123456789` (country code 123) is left out.

   The emergency devices (`970` AIS-SART, `972` man overboard, `974` EPIRB-AIS) carry no country code and are always
   sent.
2. **A position that jumps.** When a ship's own position report puts her more than 1 km from her last believed
   position, faster than 100 knots would take her, the report is left out. Times are when each station heard her.
   Closer than 1 km is never a jump, because stations post in batches and receive times can shift by a few seconds.
   A late copy of an older report never moves her back in time. Her last believed position is forgotten after 10
   minutes, and if 3 positions in a row jump, the third is believed from then on: the earlier one was the wrong one.
   Only her own position reports are checked: a static message's position is the last one heard, never a new fix.
   Positions marked "not available" (91, 181) and 0, 0 are never checked.

A line left out by either check is never counted as a ship heard and never used for range. Each station's page
(aiswire.com/stations/`<slug>`, [STATIONS.md](STATIONS.md)) shows how many of its messages were checked over the last
30 days and how many each check left out, so its host can see how clean its feed is. Government and Navy vessels'
messages are not among those counted there.

## One transmission, sent once

Two stations near each other often hear the same transmission. The stream sends it once.

A copy is the same transmission when it has the same MMSI, the same message type and exactly the same message body
(`Message`), and arrives within 30 seconds of the previous copy of it. A single station is never deduplicated
against itself: a moored ship can send the very same report every few seconds, and each one is real. So for each
transmission the server counts the copies each station heard, and sends one only when a station has heard more
copies than have been sent. Two stations that each hear the same three reports send three, not six, and not one.

The copy sent is the first one to arrive, tagged with the station that heard it.

## The station tag

Every message sent carries one added field, `MetaData.Station`: the public name of the station that heard it (for a
deduplicated transmission, the first station whose copy arrived). Nothing else in AISStream's envelope is changed.
See [PROTOCOL.md](PROTOCOL.md).
