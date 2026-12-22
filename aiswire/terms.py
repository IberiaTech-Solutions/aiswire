# SPDX-License-Identifier: AGPL-3.0-or-later
"""The published terms' versions, in one place (Dec 20, 2026, the operator's decision; BUILD.md, "The published terms").

TERMS_VERSION is AISWire's terms of use (aiswire.com/terms). HOST_LICENCE_VERSION is AISWire's own station host terms
(aiswire.com/host/terms), which a host accepts on the sign-up at aiswire.com/host; the sign-up's function sends the
same version (site/api/host.mjs). Until Dec 21, 2026 hosts were to sign Five Blasts' host licence, whose version 2
named both services; Five Blasts' version 3 no longer covers AISWire, so AISWire's own terms start again at 1.
Charleston 1's acceptance row (the operator's own station) records "2" from then. A change to either text gets a new
version here and on its page; the old text stays in git."""

TERMS_VERSION = "2"
TERMS_DATE = "December 21, 2026"
HOST_LICENCE_VERSION = "1"
HOST_LICENCE_DATE = "December 21, 2026"

# Shown when a key is issued, to send with the key; the key's record stores TERMS_VERSION (aiswire/admin.py).
INTERIM_NOTICE = (
    f"This key is issued under AISWire's terms of use, version {TERMS_VERSION} of {TERMS_DATE}, as published at "
    "aiswire.com/terms. You may build anything on the stream, free or paid, but you may not pass the raw messages on, "
    "as a feed or a file, live or recorded, free or for money. The key is for you alone: don't share, sell or lend it.")
