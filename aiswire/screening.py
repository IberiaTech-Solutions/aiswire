# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sanctions check on a key request, against OFAC's own published lists.

OFAC publishes its Specially Designated Nationals list and its consolidated non-SDN lists as files, free
(https://sanctionslist.ofac.treas.gov). The server keeps the names in memory, fetched every REFRESH_S, and compares a
request's name (and the business or project it names) with every person and organization on them. Nobody's name leaves
the server. Vessels and aircraft are left out: a key is issued to a person or a company.

The check clears a name or asks the operator to look; it never refuses one, and it never clears what it can't read:

- "clear": the lists are fresh and nothing on them comes near;
- "near": something does; /admin shows it and the operator decides;
- "manual": the name is one word, or not in Latin letters, which these comparisons can't be trusted with;
- "unavailable": no list yet, or none fetched for STALE_S.

A person's name inside a company's needs a closer match than inside a person's, or ordinary names would be flagged by the
hundred and nobody would read the flags. Anything but "clear" needs the operator's own search and tick (aiswire/admin.py). Names are compared word by word, in
any order, without accents, by Jaro-Winkler similarity: "Mohamed" meets "MUHAMMAD", "Núñez" meets "NUNEZ". It leans
toward showing too much, and can still miss a name.
"""
from __future__ import annotations

import asyncio
import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable

BASE = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/"
# Each pair of files and the fewest rows a whole one has: a cut or empty download is refused, and the old list kept.
FILES = {"SDN.CSV": 10_000, "ALT.CSV": 10_000, "CONS_PRIM.CSV": 200, "CONS_ALT.CSV": 400}
REFRESH_S = 24 * 3600.0
RETRY_S = 1800.0
STALE_S = 4 * 24 * 3600.0
MAX_BYTES = 40_000_000
MAX_HITS = 8

WORD = 0.84                  # two words this alike may be the same word
SPELT = 0.90                 # what two spellings of one name count as
NOT_LETTERS = str.maketrans({"ı": "i", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ß": "ss",
                             "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ð": "d", "þ": "th",
                             "'": "", "’": "", "‘": "", "`": "", "ʼ": ""})
# Words that say what kind of company it is, not which one.
FORMS = frozenset("LTD LIMITED INC INCORPORATED LLC LLP PLC CORP CORPORATION CO COMPANY SA SL SRL GMBH AG BV NV OY AB AS "
                  "LIABILITY JOINT STOCK JSC PJSC OJSC OOO OAO ZAO PAO AO THE OF AND FOR DE LA EL Y".split())

# Words many companies share: beside a listed one-word name they don't make it another name ("Quxas Group").
COMMON = frozenset("GROUP HOLDING HOLDINGS TRADING TRADE SHIPPING MARINE MARITIME LOGISTICS SERVICES SERVICE SOLUTIONS "
                   "INTERNATIONAL GLOBAL ENERGY INDUSTRIES ENTERPRISES FOUNDATION BANK SYSTEMS TECHNOLOGY TECHNOLOGIES".split())


def words(text: str) -> tuple[str, ...]:
    """The words of a name, without accents or case; the company-form words dropped unless nothing else is left."""
    flat = unicodedata.normalize("NFKD", text.translate(NOT_LETTERS))
    flat = "".join(c for c in flat if not unicodedata.combining(c)).upper()
    every = re.findall(r"[A-Z0-9]+", flat)
    return tuple(w for w in every if w not in FORMS) or tuple(every)


def latin(text: str) -> bool:
    """Whether every letter survives as A to Z: Cyrillic, Arabic or Chinese letters don't."""
    flat = unicodedata.normalize("NFKD", text.translate(NOT_LETTERS))
    return all(c.isascii() for c in flat if c.isalpha())


def frame(word: str) -> str:
    """The first letter and the consonants after it, doubled ones once: MOHAMED and MUHAMMAD are both MHMD."""
    out = word[:1]
    for c in word[1:]:
        if c not in "AEIOUY" and c != out[-1]:
            out += c
    return out


def similarity(a: str, b: str) -> float:
    """Jaro-Winkler similarity, 0 to 1."""
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    reach = max(max(la, lb) // 2 - 1, 0)
    used = [False] * lb
    mine = []
    for i, c in enumerate(a):
        for j in range(max(0, i - reach), min(lb, i + reach + 1)):
            if not used[j] and b[j] == c:
                used[j] = True
                mine.append(c)
                break
    m = len(mine)
    if not m:
        return 0.0
    theirs = [b[j] for j in range(lb) if used[j]]
    t = sum(x != y for x, y in zip(mine, theirs)) / 2
    jaro = (m / la + m / lb + (m - t) / m) / 3
    prefix = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        prefix += 1
    return jaro + prefix * 0.1 * (1 - jaro)


@dataclass(frozen=True)
class Hit:
    name: str                # as the list has it
    person: bool
    program: str
    alias_of: str | None     # the listed name, when an alias matched
    score: int               # 0 to 100


@dataclass(frozen=True)
class Screen:
    state: str               # clear, near, manual or unavailable
    hits: tuple[Hit, ...] = ()
    published: str = ""      # the lists' own date

    @property
    def clear(self) -> bool:
        return self.state == "clear"

    def note(self) -> str:
        """What is recorded with the approval (key_invites.screen_note)."""
        lists = f"OFAC lists of {self.published}"
        if self.state == "clear":
            return f"{lists}: checked by the server, no match."
        if self.state == "near":
            return (f"{lists}: {len(self.hits)} near by the server's check (best {self.hits[0].score}); "
                    "searched by the operator, no match.")
        return "Searched by the operator on OFAC's Sanctions List Search, no match."


class SanctionsList:
    """The names, ready to compare. Each distinct word is kept once and compared once per question."""

    def __init__(self, files: dict[str, str], published: str = ""):
        self.published = published
        self.entries: list[tuple[str, bool, str, str | None, tuple[int, ...]]] = []
        self._ids: dict[str, int] = {}
        for main, alt in (("SDN.CSV", "ALT.CSV"), ("CONS_PRIM.CSV", "CONS_ALT.CSV")):
            listed: dict[str, tuple[str, bool, str]] = {}
            for r in csv.reader(io.StringIO(files[main])):
                if len(r) < 4 or not r[0].strip().isdigit() or r[2].strip().lower() in ("vessel", "aircraft"):
                    continue
                name, person, program = r[1].strip(), r[2].strip().lower() == "individual", r[3].strip()
                listed[r[0].strip()] = (name, person, program)
                self._add(name, person, program, None)
                for weak in re.findall(r"a\.k\.a\. '([^']+)'", r[-1]):   # the weak aliases sit in the remarks
                    self._add(weak, person, program, name)
            for r in csv.reader(io.StringIO(files[alt])):
                if len(r) >= 4 and (of := listed.get(r[0].strip())):
                    self._add(r[3].strip(), of[1], of[2], of[0])
        self.vocabulary = list(self._ids)
        self.frames = [frame(w) for w in self.vocabulary]
        self._ids = {}

    def _add(self, name: str, person: bool, program: str, alias_of: str | None) -> None:
        ws = words(name)
        if ws:
            self.entries.append((name, person, program, alias_of,
                                 tuple(self._ids.setdefault(w, len(self._ids)) for w in ws)))

    def _alike(self, word: str) -> dict[int, float]:
        out, mine = {}, frame(word)
        for i, v in enumerate(self.vocabulary):
            short, long = sorted((len(word), len(v)))
            if short < 0.7 * long or (short < 3 and word != v):   # too different in length, or too short to tell
                continue
            s = similarity(word, v)
            if s < SPELT and len(mine) >= 3 and mine == self.frames[i]:   # the same name, spelt from another alphabet
                s = SPELT
            if s >= WORD:
                out[i] = s
        return out

    def hits(self, name: str, about: str = "") -> list[Hit]:
        """Entries near the name, or named outright in what they say they're building; the nearest first."""
        named = tuple(dict.fromkeys(words(name)))
        asked = [self._alike(w) for w in named]
        said = {w for w in words(about)}
        said_ids = {i for i, v in enumerate(self.vocabulary) if v in said} if said else set()
        found: dict[tuple[str, str | None], Hit] = {}
        for listed, person, program, alias_of, ids in self.entries:
            score = self._score(asked, ids, person)
            if not score and not person and len(ids) == 1 and self.vocabulary[ids[0]] in named \
                    and all(w in COMMON or w == self.vocabulary[ids[0]] for w in named):
                score = 1.0                              # an organization of one word, named in what was asked
            if score < 0.85 and said_ids and len(ids) >= 2 and all(i in said_ids for i in ids):
                score = 1.0
            if score:
                h = Hit(listed, person, program, alias_of, round(score * 100))
                old = found.get((listed, alias_of))
                if old is None or old.score < h.score:
                    found[(listed, alias_of)] = h
        return sorted(found.values(), key=lambda h: (-h.score, h.name))

    @staticmethod
    def _score(asked: list[dict[int, float]], ids: tuple[int, ...], person: bool) -> float:
        """How near one listed name is, or 0. Each asked word takes its best listed word, each listed word once."""
        left, total, matched, close = list(ids), 0.0, 0, 0
        for alike in asked:
            best, at = 0.0, -1
            for k, i in enumerate(left):
                s = alike.get(i, 0.0)
                if s > best:
                    best, at = s, k
            if at >= 0:
                left.pop(at)
                total += best
                matched += 1
                close += best >= 0.95
        if not matched:
            return 0.0
        of_asked, of_listed = total / len(asked), total / len(ids)
        if len(asked) == 1:
            return of_listed if len(ids) == 1 and of_listed >= 0.9 else 0.0
        if matched >= 2 and of_asked >= (0.88 if person else 0.94):          # everything asked is in the listed name
            return of_asked
        if len(ids) >= 2 and of_listed >= 0.90:        # the whole listed name is in what was asked
            return of_listed
        if close >= 2 and min(of_asked, of_listed) >= 0.6:   # two words the same, one different on each side
            return (of_asked + of_listed) / 2
        return 0.0


Fetch = Callable[[], Awaitable["tuple[dict[str, str], str]"]]    # -> (each file's text, the lists' date)


async def fetch_lists() -> tuple[dict[str, str], str]:
    import aiohttp
    out, dates = {}, []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120),
                                     headers={"User-Agent": "sanctions-check"}) as s:
        for name in FILES:
            async with s.get(BASE + name) as r:
                if r.status != 200:
                    raise ValueError(f"{name}: {r.status}")
                data = bytearray()
                async for part in r.content.iter_chunked(65536):
                    data += part
                    if len(data) > MAX_BYTES:
                        raise ValueError(f"{name}: too large")
                out[name] = data.decode("utf-8", "replace")
                if m := re.search(r"/(20\d\d-\d\d-\d\d)/", str(r.url)):
                    dates.append(m.group(1))
    return out, max(dates, default="")


class Screener:
    def __init__(self, fetch: Fetch = fetch_lists, *, clock: Callable[[], float], log: Callable[..., None]):
        self._fetch, self.clock, self.log = fetch, clock, log
        self.list: SanctionsList | None = None
        self.fetched = 0.0
        self._cache: dict[tuple[str, str], Screen] = {}
        self._one = asyncio.Lock()

    async def refresh(self) -> bool:
        try:
            files, published = await self._fetch()
            for name, fewest in FILES.items():
                if files[name].count("\n") < fewest:
                    raise ValueError(f"{name}: {files[name].count(chr(10))} rows")
            new = await asyncio.to_thread(SanctionsList, files,
                                          published or datetime.fromtimestamp(self.clock(), timezone.utc).date().isoformat())
        except Exception as exc:
            self.log("sanctions_list_failed", error=type(exc).__name__)
            return False
        self.list, self.fetched = new, self.clock()
        self._cache.clear()
        self.log("sanctions_list", published=new.published, names=len(new.entries))
        return True

    async def run(self) -> None:
        while True:
            await asyncio.sleep(REFRESH_S if await self.refresh() else RETRY_S)

    async def check(self, name: str, about: str = "") -> Screen:
        lst = self.list
        if lst is None or self.clock() - self.fetched > STALE_S:
            return Screen("unavailable")
        key = (name, about)
        if key not in self._cache:
            async with self._one:                      # one comparison at a time: the stream shares this processor
                hits = await asyncio.to_thread(lst.hits, name, about)
            unsure = not latin(name + about) or len(set(words(name))) < 2
            if len(self._cache) > 500:
                self._cache.clear()
            self._cache[key] = Screen("manual" if unsure and not hits else "near" if hits else "clear",
                                      tuple(hits[:MAX_HITS]), lst.published)
        return self._cache[key]
