# How other networks write their terms: the basis for our drafts

> **DRAFT PENDING COUNSEL REVIEW.** This is a record of research, not legal advice and not anyone's terms. Our drafts
> ([TERMS-DRAFT.md](TERMS-DRAFT.md), and the host licence for fiveblasts.com/stations) take their **structure** from
> the patterns below. They copy no company's wording.

## What was read (Dec 20, 2026)

The operator read the published terms of seven networks that take data from volunteer receivers:

| Network | What was readable |
|---|---|
| AISHub | Its published terms |
| VesselFinder | Its published terms |
| Open Waters AIS | Its published terms and contributor licence |
| ADS-B Exchange | Its published terms, including the terms for sponsored receivers |
| FlightAware | Its published terms |
| Flightradar24 | Its published terms |
| MarineTraffic | **Partial:** its public terms and partner pages. Its signed host agreement isn't public. |

**The research sync, later on Dec 20, 2026, supersedes this page where they differ:**

- **The structural benchmark is AIS Trail's station terms, v4** (aistrail.com/legal/stations), the fullest published
  host licence found. Its licence is non-exclusive, perpetual, irrevocable and sublicensable, to sell and stream. The
  host warrants the data comes from its own receiver, with no relaying, and may feed other networks. The network
  expressly does not claim to own the AIS messages.
- **The second reference is VesselFinder's terms, section 11:** a worldwide, royalty-free, transferable grant to
  commercialize. Station data is not confidential. A station's precise coordinates are not published unless the host
  opts in.
- **MarineTraffic:** only its process is confirmed. The host signs and returns the agreement before free hardware
  ships, and may pay import fees. Nothing is modelled on it.
- **A licence isn't legally required for our own reception in the US** (BUILD.md, "The legal basis"). The host
  licence is a consent and expectations instrument, and the drafts say so. They never claim the licence is what makes
  carrying a station's data lawful.

## Five patterns that repeat in nearly all of them

1. **The host keeps its data and grants a broad licence.** The host stays the nominal owner (in our drafts, after the
   research sync: *we don't claim to own the AIS messages*, as AIS Trail puts it, since raw positions are facts). The network gets a free,
   worldwide, royalty-free licence it can sublicense, to use the data, pass it on and sell what it makes from it.
   Two networks differ: ADS-B Exchange's sponsored-receiver terms claim the raw data outright, and Open Waters asks
   for a public-domain dedication (CC0). **Our drafts follow the licence model:** the host keeps ownership and nothing
   is transferred.
2. **A host can stop at any time, but only from then on.** No network lets a host claw back or delete data it
   already sent. The licence is written to survive the end of hosting.
3. **Hosts are paid in access, never in money.** That means API keys and free premium or contributor accounts, tied
   to uptime and coverage. None of the seven shares revenue.
4. **The network may sell the aggregate; nobody else may pass on raw data.** Contributors and customers may not
   redistribute the raw data, free or paid. What customers make from it (maps, alerts, counts, analysis) is the only
   thing they may share.
5. **Quality is the host's duty; accuracy risk is the user's.** A host must send only real, live reception from its
   own receiver: nothing made up, replayed or taken from a third party. Every document says the data comes as is and
   never for navigation.

## Two things with no industry model

1. **Suppressing government and military vessels.** None of the AIS networks read publishes a clause like this, and
   no commercial provider publishes a suppression policy at all: suppression happens at the source, since warships
   need not carry AIS (BUILD.md, "The legal basis").
   AISWire's promise is stricter than the industry's and has nothing to copy, so its wording is our own: in the
   terms it is stated as **a published rule** ([SUPPRESSION.md](SUPPRESSION.md)): number blocks, declared types and
   a list of named ships that grows as ships are found. It is never stated as a guarantee that every government
   vessel is caught.
2. **One signup with two separately ticked uses.** None of the seven does this. Each either takes one broad grant
   from the host, or keeps separate documents for hosts, consumers and API customers. Our host licence is one licence
   with two uses (the Five Blasts app, and the AISWire stream), each ticked on its own. It is our own design. **We
   keep it, and it is the first section counsel reviews.**

## What we could not read, and don't model

- **MarineTraffic's signed host agreement** is not public anywhere. Only its process is confirmed.
- **AISStream** never published terms or a data licence: its terms address returns 404. AISWire matches AISStream's
  *protocol* (PROTOCOL.md). Nothing in our terms is modelled on AISStream.

No clause in our drafts rests on a document we could not read.

## Where each pattern lands in our drafts

| Pattern | AISWire terms (TERMS-DRAFT.md) | Host licence (fiveblasts.com/stations) |
|---|---|---|
| 1. Licence, not ownership | Hosting, H1 | The licence you give |
| 2. Stop from then on | Hosting, H3 | Stopping |
| 3. Access, not money | Hosting, H4 | What you get |
| 4. No raw redistribution | Using the stream, 3 | The two uses (b) |
| 5. Host quality / user risk | Using the stream, 5; Hosting, H5 | Your station's data; As is |
| No model: suppression | Using the stream, 6 | What the stream leaves out |
| No model: two ticked uses | For counsel, first | The two uses, counsel first |
