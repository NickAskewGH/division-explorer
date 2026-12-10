"""Debate scans for sessions missing from the Historic Hansard digital calendar."""

from __future__ import annotations

import calendar
import json
import re
import sqlite3
from datetime import date

from .historical_archive import totals
from .historical_journals import book_url
from .historical_names import Roster
from .storage import Archive

BOOKS = {
    32: "parliamentary-debates_february-march-1816_32",
    33: "parliamentary-debates_march-april-1816_33",
    34: "parliamentary-debates_april-july-1816_34",
    20: "sim_great-britain-parliament-parliamentary-debates_february-06-march-30-1829_20",
    21: "sim_great-britain-parliament-parliamentary-debates_march-31-june-24-1829_21",
}
ALTERNATE = (
    "sim_great-britain-parliament-parliamentary-debates_february-01-march-06-1816_32",
    "sim_great-britain-parliament-parliamentary-debates_march-07-april-25-1816_33",
    "sim_great-britain-parliament-parliamentary-debates_april-26-july-02-1916_34",
)
HEADING = re.compile(
    r"\bHOUSE OF (COMMONS|LORDS)[.,]?\s+(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday)[,.]?\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})",
    re.IGNORECASE,
)
MARKER = re.compile(
    r"\b(?:house|committee)\s+(?:then\s+|again\s+)?divided", re.IGNORECASE
)
SCHEMA = """CREATE TABLE IF NOT EXISTS historical_debate_volume(book TEXT PRIMARY KEY,source_url TEXT,digest TEXT,ocr TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS historical_debate_observation(book TEXT,offset INTEGER,provisional_date TEXT,wording TEXT,division_id TEXT,status TEXT,PRIMARY KEY(book,offset)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS historical_debate_list(division_id TEXT,book TEXT,raw_ocr TEXT,PRIMARY KEY(division_id,book)) WITHOUT ROWID;"""

# The same event may be put as an amendment in the report and as retention of the words in the Journal.
# Compare the full motion and the outcome before linking those observations.
REFERENCES = """
32 1011953 23:2 1025995 23:1 1362600 33:1 1623513 49:1 1937463 65:1 2097755 67:1 2623833 111:1
33 717913 198:1 1807905 257:1 2175802 266:1 2275486 269:1 2318257 273:1 2952115 309:1 3041821 310:1
34 208767 314:1 220327 318:1 345115 325:1 365622 327:1 436055 327:2 451178 328:1 625227 342:1 737244 343:1 892493 347:1 1006406 351:1 1048115 355:1 1185468 360:1 1248042 368:1 1398254 374:1 1559790 385:1 1560066 385:2 1677072 390:1 2002776 401:1 2162154 411:1 2254510 412:1 2348244 417:1 2350100 417:2 2403470 422:1 2411932 422:2 2589482 442:1 2595927 443:1 2664484 448:1 2675630 449:1 2698767 456:1 2718153 456:2 3046789 495:1
20 2107682 112:1 2296475 112:2 3300352 151:1 3492214 155:1 3564641 160:1 3583450 164:1 3604542 164:3 3640997 171:1 3665526 171:2 3784980 178:1 3902483 182:1 4162951 187:1 4172332 187:2
21 2246919 232:1 2553559 255:1 2844819 267:1 3387666 292:1 3562598 307:1 3571977 310:1 3573113 311:1 3734584 314:1 3804419 321:1 3861349 327:1 3950006 329:1 3977962 334:1 4031070 342:1 4086371 359:1 4304134 367:1 4321622 367:2 4490179 392:1
"""
NEW = {
    (32, 3272549): (
        "Army Estimates — Stuart Wortley’s amendment to reduce the proposed establishment by 10,000 men",
        130,
        202,
    ),
    (33, 1102886): ("Motion for the continuance of the Property Tax", 201, 238),
    (33, 1621643): (
        "Navy Estimates — amendment on an item of naval expenditure",
        38,
        124,
    ),
    (33, 1911442): (
        "Navy Estimates — Bennet’s amendment to reduce the Treasurer of the Navy’s salary",
        None,
        None,
    ),
    (33, 1938403): (
        "Navy Estimates — amendment to reduce the grant by £7,000 for contingencies",
        None,
        None,
    ),
    (34, 614301): (
        "Bank Restriction Bill — amendment to the period of restriction",
        None,
        None,
    ),
    (34, 618186): (
        "Bank Restriction Bill — Horner’s proposed clause on preparations for cash payments",
        None,
        None,
    ),
    (34, 1061751): (
        "Malt duties — original clause on malt made from different grains",
        68,
        30,
    ),
    (34, 1256663): (
        "Duties on horses — amendment concerning horses used in agriculture",
        None,
        None,
    ),
    (34, 2584225): (
        "Purchase of the collection of ancient marbles assembled by Lord Elgin",
        82,
        30,
    ),
    (34, 2783014): (
        "Public Revenues Consolidation Bill — amendment concerning the issue of Irish public money",
        66,
        108,
    ),
    (34, 2786272): (
        "Public Revenues Consolidation Bill — amendment concerning the Irish office and its deputy",
        57,
        107,
    ),
}
EXCLUDED = {
    (33, 2882572): "quoted historical precedent",
    (33, 2889727): "quoted historical precedent",
    (34, 1334959): "quoted historical precedent",
    (20, 3685833): "conditional speech, no vote",
    (21, 1430353): "House counted out before division",
}


def journal_links():
    links = {}
    for line in REFERENCES.strip().splitlines():
        n, *parts = line.split()
        volume = int(n)
        for offset, page in zip(parts[::2], parts[1::2], strict=True):
            links[volume, int(offset)] = f"journal:{71 if volume >= 32 else 84}:{page}"
    return links


def observations(text, year):
    dates = list(HEADING.finditer(text))
    for i, h in enumerate(dates):
        if h[1].upper() != "COMMONS":
            continue
        day = date(
            year, list(calendar.month_name).index(h[2].title()), int(h[3])
        ).isoformat()
        end = dates[i + 1].start() if i + 1 < len(dates) else len(text)
        for m in MARKER.finditer(text, h.end(), end):
            yield m.start(), day


def name_lines(section):
    # The OCR occasionally joins adjacent columns or headers. Keep the complete unedited table separately.
    for line in section.splitlines():
        line = line.strip().strip("~|* ")
        if line.count(",") != 1 or not re.fullmatch(
            r"[A-ZÀ-Ý][A-Za-zÀ-ÿ .’'-]{1,28},\s*[A-Za-zÀ-ÿ .’'-]{1,35}", line
        ):
            continue
        if re.search(
            r"(?:HOUSE|bill|continued|majority|minority|list of|property|MARCH|MARC[HU]|TELLER|PAIRED)",
            line,
            re.IGNORECASE,
        ):
            continue
        yield line


def _separate_columns(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if line.count(",") == 2:
            # A second surname followed by a comma after a completed given name or initial.
            parts = re.split(
                r"(?<=[A-Za-z.])\s+(?=[A-Z][a-zÀ-ÿ’'-]{2,},)", line.strip()
            )
            if len(parts) == 2 and all(list(name_lines(part)) for part in parts):
                lines.extend(parts)
                continue
        lines.append(line)
    return "\n".join(lines)


def _lists(db, roster, key, book, section, day, majority, minority):
    db.execute(
        "INSERT OR REPLACE INTO historical_debate_list VALUES(?,?,?)",
        (key, book, section),
    )
    observations = []
    lobbies: dict[str, set[str]] = {}
    tellers = dict(
        db.execute(
            "SELECT member_id,position FROM ballot WHERE division_id=? AND position IN ('Aye teller','No teller')",
            (key,),
        )
    )
    for side, part in (majority, minority):
        for printed in name_lines(_separate_columns(part)):
            person, party, seat = roster.resolve(day, printed)
            if person:
                lobbies.setdefault(person, set()).add(side)
            observations.append((side, printed, person, party, seat))
    names = []
    for side, printed, person, party, seat in observations:
        names.append((side, printed))
        if person and (len(lobbies[person]) > 1 or person in tellers):
            # Distinct names/initials can point to the same biographical ID. Preserve the printed names as evidence.
            db.execute(
                "DELETE FROM ballot WHERE division_id=? AND member_id=? AND position IN ('Aye','No')",
                (key, person),
            )
            if len(lobbies[person]) > 1 or tellers[person] != side + " teller":
                person = None
        db.execute(
            "INSERT OR REPLACE INTO historical_name VALUES(?,?,?,?)",
            (key, side, printed, person),
        )
        if person and person not in tellers and side in ("Aye", "No"):
            db.execute(
                "INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,NULL)",
                (key, person, side, party, seat),
            )
    locator = f"book:{book}:{key}:roll"
    url = book_url(book, "djvu.txt")
    db.execute(
        "INSERT OR REPLACE INTO historical_evidence VALUES(?,?,?,?,?,?,?,?,?)",
        (key, url, locator, day, None, None, None, None, None),
    )
    db.execute(
        "INSERT OR REPLACE INTO historical_observed_roll VALUES(?,?,?)",
        (url, locator, json.dumps(names, ensure_ascii=False)),
    )


def store_lists(db, roster, book, offset, key, day, text):
    if (book, offset) == (BOOKS[33], 1102886):
        start = text.index("List of the Majority.", offset)
        end = text.index("Wednesday, March 20.", start)
        section = text[start:end]
        maj = section.index("TELLER.")
        middle = section.index("List of the Minority.")
        cut = section.index("PAIRED OFF.", middle)
        _lists(
            db,
            roster,
            key,
            book,
            section,
            day,
            ("No", section[:maj]),
            ("Aye", section[middle:cut]),
        )
    elif (book, offset) == (BOOKS[20], 4162951):
        start = text.index("List of the Majority", offset)
        end = text.index("disposal of funds for charitable purposes.", start)
        section = text[start:end]
        maj = section.index("PAIRED OFF.")
        mid = section.index("MINORITY.", maj)
        cut = section.index("TELLERS.", mid)
        _lists(
            db,
            roster,
            key,
            book,
            section,
            day,
            ("Aye", section[:maj]),
            ("No", section[mid:cut]),
        )
    else:
        found = reported_list(text, offset)
        if found:
            section, majority, minority = found
            ay, no = db.execute(
                "SELECT official_ayes,official_noes FROM division WHERE id=?", (key,)
            ).fetchone()
            major, minor = "Majority", "Minority"
            if ay is not None and no is not None and ay != no:
                major, minor = ("Aye", "No") if ay > no else ("No", "Aye")
            _lists(
                db,
                roster,
                key,
                book,
                section,
                day,
                (major, majority),
                (minor, minority),
            )


LIST_TITLE = re.compile(r"\blists? of (?:the )?(majority|minority)\b", re.IGNORECASE)
LIST_END = re.compile(
    r"(?im)^.{0,160}\b(?:had|was|were|moved|remarked|observed|begged|explained|stated|replied|wished|presented|proposed|objected|ordered|appeared)\b[^\n]*|^.{0,100}\.\]"
)


def reported_list(text: str, offset: int) -> tuple[str, str, str] | None:
    heading = LIST_TITLE.search(text, offset, offset + 1000)
    if not heading or MARKER.search(text, offset + 22, heading.start()):
        return None
    tail = text[heading.start() : heading.start() + 14500]
    limits = [
        m.start()
        for pattern in (LIST_END, HEADING, MARKER)
        if (m := pattern.search(tail, heading.end() - heading.start()))
    ]
    section = tail[: min(limits)] if limits else tail
    # Printed subheadings identify the lobby even when the OCR has interleaved two name columns.
    current = heading[1].lower()
    blocks: dict[str, list[str]] = {"majority": [], "minority": []}
    for line in section.splitlines():
        mark = re.fullmatch(
            r"\W*(?:list of the )?(majority|minority)\W*", line, re.IGNORECASE
        )
        if mark:
            current = mark[1].lower()
            continue
        if re.search(r"\b(?:TELLERS?|PAIRED)\b", line, re.IGNORECASE):
            current = ""
        if current:
            blocks[current].append(line)
    return section, "\n".join(blocks["majority"]), "\n".join(blocks["minority"])


def load(db: sqlite3.Connection, archive: Archive, roster: Roster) -> None:
    db.executescript(SCHEMA)
    links = journal_links()
    version = "debate-scans-v3"
    if db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
        ("debate-scans", version),
    ).fetchone():
        return
    for book in (*BOOKS.values(), *ALTERNATE):
        url = book_url(book, "djvu.txt")
        p = archive.fetch(url)
        t = p.read_text()
        db.execute(
            "INSERT OR REPLACE INTO historical_debate_volume VALUES(?,?,?,?)",
            (book, url, p.stem, t),
        )
        db.commit()
        number = next((n for n, b in BOOKS.items() if b == book), None)
        if number is None:
            continue
        with db:
            for table in ("historical_observed_roll", "historical_evidence"):
                db.execute(
                    f"DELETE FROM {table} WHERE source_url=? AND locator=?",
                    (url, f"book:{book}:roll"),
                )
            for offset, day in observations(t, 1829 if number < 30 else 1816):
                loc = (number, offset)
                key = links.get(loc)
                title = None
                ay, no = totals(t[offset : offset + 260])
                # Isolate this question from the report of the previous day's debates. Official totals are taken from reviewed records only.
                original = t[max(0, offset - 580) : offset + 420]
                motion = " ".join(original.split())
                status = "identified Journal division" if key else "review required"
                if loc in NEW:
                    title, ay, no = NEW[loc]
                    key = f"historic-scan:{number}:{offset}"
                    status = "reviewed debate report"
                    db.execute(
                        "INSERT INTO division VALUES(?,?,?,?,?,?,?,?,?,NULL) ON CONFLICT(id) DO UPDATE SET held_on=excluded.held_on,title=excluded.title,motion=excluded.motion,official_ayes=excluded.official_ayes,official_noes=excluded.official_noes",
                        (
                            key,
                            day,
                            None,
                            title,
                            motion,
                            "https://archive.org/details/" + book,
                            "Historic Hansard",
                            ay,
                            no,
                        ),
                    )
                elif loc in EXCLUDED:
                    status = EXCLUDED[loc]
                db.execute(
                    "INSERT OR REPLACE INTO historical_debate_observation VALUES(?,?,?,?,?,?)",
                    (book, offset, day, original, key, status),
                )
                if key or status == "review required":
                    db.execute(
                        "INSERT OR REPLACE INTO historical_evidence VALUES(?,?,?,?,?,?,?,?,?)",
                        (
                            key or "",
                            url,
                            f"offset:{offset}",
                            day,
                            None,
                            title,
                            motion,
                            ay if key else None,
                            no if key else None,
                        ),
                    )
                if key:
                    store_lists(db, roster, book, offset, key, day, t)
    with db:
        db.execute(
            "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
            ("debate-scans", version),
        )
