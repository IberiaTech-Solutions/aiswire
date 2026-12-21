# AISWire terms of use, version 2: APPROVED, NOT YET PUBLISHED

> **Approved by Luis on Dec 21, 2026 ("Approve both"); not published.** Written that day from version 1
> (aiswire.com/terms) and Luis's decisions (BUILD.md, "Charging, drafted"). Nothing here applies until it is published
> at aiswire.com/terms as version 2, when paid plans open.
> Not reviewed by counsel: Luis decided to charge on his own terms. The open questions for the January review are at
> the end.
>
> **What changed from version 1:** plans and prices (2), the free period as the notice version 1 promised (3),
> paying through Link (Stripe) as merchant of record, renewal and cancelling (4), the sanctions line (10), and refunds when we
> refuse or end (11, 12). Sections 5 to 9 are version 1's 2 to 6, with only the liability cap's reference to paid
> plans made explicit.

---

**Terms of use. Version 2, effective [the day Luis publishes it].** These terms are between you and IberiaTech
Solutions LLC, which runs AISWire. Each published version keeps its date. A change takes effect for existing keys no
sooner than 30 days after it is published, and we email every key holder when it is.

## The service

**0. What the stream carries.** Only AIS that stations' own receivers hear, each message tagged with its station
(`MetaData.Station`). Never data from AISHub, the Coast Guard's NAIS or aisstream.io (the source register).

**1. Your key.** A key is for the person or company it was issued to, and for one use: personal, hosting or
commercial. Don't share it, sell it or lend it.

**2. Plans.** All plans carry the same stream. Prices are in US dollars a month, before any tax Stripe adds at
checkout.

| Plan | Price | Connections at once | For |
|---|---|---|---|
| Personal | Free | 1 | Your own projects, learning and research. Not for a business or anything you sell. |
| Host | Free | 2 | Hosts whose station is on watch (the host licence, below). |
| Port | $19 | 2 | Commercial use. |
| Coast | $49 | 10 | Commercial use at more scale. |
| Business | From $499 | By agreement | Talk to us. Not sold through checkout. |

**3. Thirty free days, then you choose.** Every commercial key is free for 30 days from the day it is issued, or until February 1, 2027 if that is later. The
email with your key gives that date and the plans and prices above: that email is our 30 days' notice before
anything costs money. At the end of the free period you subscribe through the checkout link in that email, or the key
stops working. We never hold a card for you, so nothing is ever charged unless you subscribe.

**4. Paying, renewing, cancelling.**

- **Who sells it to you.** Link, Stripe's checkout service, sells you the subscription as merchant of record: Link
  charges you, collects and pays any sales tax or VAT, sends your receipts, and handles questions about a payment.
  Link's terms, shown at checkout, apply to the payment itself. These terms apply to the stream. Your card statement
  shows the charge as "LINK.COM*" followed by AISWire.
- **Renewal.** A plan renews automatically every month, on the day of the month your free period ended and the first
  charge was made, at the price you subscribed at, until you cancel. We change a price only with 30 days' notice by
  email, and you can cancel before it applies.
- **Cancelling.** One click in Stripe's customer portal, linked from aiswire.com/key and from your key email, or in
  your Link account at link.com, which Link's receipts point to.
  Cancelling stops the next renewal. Your key keeps working to the end of the month you paid for, then stops.
- **Refunds.** We don't refund part of a month when you cancel, except where the law where you live requires it
  (Stripe applies cooling-off periods where they apply). We refund in full what you paid for time you didn't get if
  we refuse your key under section 10, or end a plan under section 12.
- **A failed payment.** Stripe retries it for a while. The key keeps working while it retries and stops if the
  subscription ends.

## Using the stream

**5. What you may build.** You may build anything on the stream, free or paid, including commercial products, and
share what you build. A personal key is for personal use only (section 2).

**6. No passing on the raw messages.** Don't pass the messages on as a feed or a file, live or recorded, free or for
money, and don't offer an archive of them. You may share what you make from them: maps, alerts, counts, statistics,
analysis and anything else from which the messages themselves can't be rebuilt in bulk.

**7. Credit.** Wherever the public or your customers see data from AISWire, show "Data: AISWire hosts" with a link
to https://aiswire.com. Use inside your own organization needs no credit.

**8. As is, and never for navigation.** AIS is broadcast by ships themselves. It can be wrong, incomplete or late,
and a station can go quiet. The stream comes as is, with no warranty of any kind, on every plan, paid or free. You
carry the risk of relying on it. Never use it for navigation or safety. To the fullest extent the law allows,
IberiaTech Solutions LLC is not liable for any indirect, incidental, special or consequential loss, or for lost profits or
data, arising from the stream or these terms. Its total liability for anything arising from them is limited to the
greater of what you paid for AISWire in the 12 months before the claim and 100 US dollars.

**9. What the stream leaves out.** [Version 1's section 6, unchanged.]

## The rest

**10. Who may use it.** You may not use the stream, or pass a key, the stream or anything you can rebuild it from,
to anyone in or ordinarily resident in China (including Hong Kong and Macau), Cuba, Iran, North Korea, Russia, Syria
or Venezuela, or the Crimea, Donetsk or Luhansk regions of Ukraine. The same goes for anyone on a US sanctions list,
or a company owned or controlled by any of them. We check every request for a key against these before we issue it.
We may refuse a key, or revoke one, under this section.

**11. If a key breaks these terms.** We tell the key holder and give 7 days to stop, then revoke the key. Abuse that
harms the service (overload, a shared key) can be stopped at once. A key revoked for breaking these terms is not
refunded.

**12. Ending.** You can stop using the stream at any time, and cancel as in section 4. We can end a plan, or the
service, telling key holders 30 days ahead by the email on their key, and we refund any paid time after the end.

**13. Governing law.** These terms are governed by the laws of the State of South Carolina, United States, without
regard to its conflict-of-law rules. Any dispute goes to the state or federal courts in Charleston County, South
Carolina.

## Hosting a station

[Version 1's section, unchanged: the host licence at fiveblasts.com/stations/terms, H1 to H6.]

## Questions

Ask on GitHub issues. For anything private, write to the address on the Privacy page.

---

## Notes for Luis

- **South Carolina:** confirmed against the formation papers on Dec 21, 2026 (Luis). Your brief asked for a "For
  counsel" note to verify it; it isn't needed, so section 13 stands without one.
- **Managed Payments:** section 4 depends on Stripe approving AISWire for Managed Payments under tax code
  txcd_10701410. If the review fails, Stripe Tax replaces it: "Who sells it to you" then names IberiaTech Solutions as
  the seller, with Stripe only processing the card. One paragraph changes; nothing else does.
- **Auto-renewal disclosures** (California and other states): the renewal, the price, how to cancel and the end of
  the free period must be clear before the buyer subscribes, and in the email after. The /key page draft and the key
  email draft carry them, the email next to the checkout links. Stripe's checkout shows the recurring price, and its receipts
  link the portal.
- **Personal vs commercial** is on the holder's word at the request: the /admin screen records the use, and a
  personal key has 1 connection.

## For counsel (January review; none of these block this draft)

- **Sanctions and export:** whether the refused list and the OFAC name search are enough for paid plans, and what the
  Business tier (contracts, larger customers) needs beyond them: export classification of the data, end-use
  questions, ownership checks.
- **The EU questions:** GDPR Article 3(2)(b) (does tracking vessels heard by an EU station count as monitoring
  behaviour), Article 27 (an EU representative), and Spain's Ley 11/2022. They gate EU stations, not this draft.
- **The licence transfer wording** (host licence H1): that the carve-out for a successor under the same control holds,
  and that any other transfer needs each host's fresh yes.
- **Merchant of record:** how Stripe's reseller terms at checkout sit beside sections 4 and 8.
