# Terms of use: the draft, as it stood before publication

> **Published as version 1 on December 20, 2026, at [aiswire.com/terms](../site/terms.html), without counsel review
> (the operator's decision, recorded in BUILD.md, "The published terms").** The published text is this draft with the
> watermark removed, a version and an effective date added, the counsel brackets set at the conservative choices
> (section 5's limit of liability, section 8's 30 days, a new section 9 on governing law), and H1's assignment carve-out.
> This file is kept unchanged below as the record of the draft. Revised Dec 20, 2026, on the patterns in
> [LEGAL-MODELS.md](LEGAL-MODELS.md), then on the research sync the same night (BUILD.md, "The legal basis";
> [SOURCES.md](SOURCES.md)).

These terms are between you and IberiaTech Solutions, which runs AISWire.

## Using the stream

0. **What the stream carries.** Only AIS that stations' own receivers hear, each message tagged with its station
   (`MetaData.Station`). Never data from AISHub, the Coast Guard's NAIS or aisstream.io ([SOURCES.md](SOURCES.md)).
1. **Your key.** A key is for the person or company it was issued to. Don't share it, sell it or lend it.
2. **What you may build.** You may build anything on the stream, free or paid, including commercial products, and
   share what you build.
3. **No passing on the raw messages.** Don't pass the messages on as a feed or a file, live or recorded, free or for
   money, and don't offer an archive of them. You may share what you make from them: maps, alerts, counts,
   statistics, analysis and anything else from which the messages themselves can't be rebuilt in bulk. [Counsel: is
   this definition of what can be shared tight enough?]
4. **Credit.** Wherever the public or your customers see data from AISWire, show "Data: AISWire hosts" with a link to
   https://aiswire.com. Use inside your own organization needs no credit.
5. **As is, and never for navigation.** AIS is broadcast by ships themselves. It can be wrong, incomplete or late, and
   a station can go quiet. The stream comes as is, with no warranty of any kind. You carry the risk of relying on it.
   Never use it for navigation or safety. [Counsel: a limit of liability, and its amount, while keys are free.]
6. **What the stream leaves out.** Before any subscriber sees a message, AISWire applies one published rule, the same
   for every key ([SUPPRESSION.md](SUPPRESSION.md)). It leaves out messages from MMSIs in the blocks used by US federal
   government vessels and by search and rescue aircraft, from ships declaring a military or law-enforcement type, and
   from ships on a named list of government vessels. Ships go on that list one by one as they are found. The rule
   can't recognise a government vessel that broadcasts an ordinary number and an ordinary type until it is added to
   the list. We publish every change to the rule. (Warships and government vessels need not carry AIS at all, and
   many don't: this rule covers those that do.)
7. **If a key breaks these terms.** We tell the key holder and give 7 days to stop, then revoke the key. Abuse that
   harms the service (overload, a shared key) can be stopped at once.
8. **Ending.** You can stop using the stream at any time. We can end early access or change what is offered, telling
   key holders [30] days ahead by the email on their key.

## Hosting a station

The binding text for hosts is the host licence at fiveblasts.com/stations. A host signs it once, and it covers both
services IberiaTech Solutions runs. What it grants AISWire, in short:

- **H1. No claim to the messages; a licence by consent.** IberiaTech Solutions doesn't claim to own the AIS messages a
  station hears. In the US, carrying what a receiver hears needs no licence: the host licence records what the host
  agrees to and what we promise in return. The host grants a worldwide, non-exclusive, royalty-free, perpetual and
  irrevocable licence, which can be sublicensed but never transferred: if the service is sold, the buyer needs each
  host's agreement again (the operator, Dec 20, 2026). It covers carrying the station's messages in the stream,
  selling access to them, and letting key holders use them under these terms. The host may feed the same data to
  any other network.
- **H2. Two uses, each ticked.** The Five Blasts app, and the AISWire stream, each ticked on its own and each
  switchable per station. A station's messages enter the stream only once its host has ticked the stream use.
- **H3. Stopping.** A host can stop at any time by switching the station or the stream use off. Stopping works from
  then on: messages already received stay licensed, and the licence for them survives the end of hosting.
- **H4. What a host gets.** Access, never money: an AISWire key and Five Blasts Pro, free while the station is on
  watch (sending at least 90% of the time over the last 30 days). There's no payment and no revenue share.
- **H5. Real reception only.** The host promises it sends only what its own receiver hears, live: nothing made up,
  replayed or altered, and nothing relayed from another network or service (AISHub, NAIS, aisstream.io or any other).
  AISWire can stop taking a station's messages at any time.
- **H6. What is public.** A station is listed by its public name and area, with its health: online or not, uptime,
  messages and ships heard. A station's data is not confidential. Its station page shows how far it hears,
  measured from a neighbourhood about 2 km across, only if the host ticks that. The station's precise point is never
  published, and neither are the host's address, name or contact.

## For counsel

> **Current as of Dec 21, 2026.** Still open for the January review: sanctions and export (especially for the Business
> tier), the three EU questions (GDPR Article 3(2)(b), Article 27, Spain's Ley 11/2022), and the licence transfer
> wording below. Settled by Luis without counsel: the governing law (South Carolina, confirmed), our EU database
> right (not asserted), and charging (terms version 2, [TERMS-V2-DRAFT.md](TERMS-V2-DRAFT.md), with its own list).

- **First: the one licence with two ticked uses** (H2). No network in the research does this, so it has no model.
  Does one licence for two services of one company, with each use ticked and switchable, hold? How does a host stop
  one use and keep the other? Can a host's earlier acceptance of the app use alone (one host so far, in Spain) stay
  as it is?
- **The framing.** The research found no licence legally required for our own reception in the US (Feist; no US
  database right; 47 CFR 80.393). The drafts treat the host licence as consent and expectations, not as what makes
  carrying the data lawful. Is that right, and does it change for Spanish stations?
- **Our EU database right.** AISWire, as compiler, may hold the sui generis right (Directive 96/9/EC; Spain, Law
  5/1998). Should the terms assert it against key holders in the EU?
- **A sale.** Decided: the host's licence doesn't pass to a buyer, who needs each host's yes again (VesselFinder's is
  transferable; the ADS-B Exchange sale is why hosts care). Counsel words it so it holds.
- **Open, unverified:** whether the EU Data Act's Article 43 carve-out touches AIS.
- Whether the line in 3 between raw messages and what is made from them is clear enough to enforce.
- Whether the wording in 6 says exactly what the rule does, no more.
- Whether "Data: AISWire hosts" is enough for hosts who want their own name credited.
- The governing law, the 7-day cure period, and a limit of liability while keys are free.
- Whether the relaying ban in 3 sits with hosts sending the same receiver's data to other networks (AISHub's terms
  forbid passing its raw data on from Jan 1, 2027; AISWire never carries AISHub's data, only hosts' own receivers).
