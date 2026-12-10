"""Commons Journal scans supplement the incomplete early published debate volumes."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from bisect import bisect_right
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from urllib.parse import urlencode

from . import historical_journal_later as later
from .historical_journal_layout import context
from .historical_journal_readings import (
    DAY_OVERRIDES,
    DUPLICATE_MARKERS,
    QUOTED_MARKERS,
    READINGS,
    SUBJECTS,
)
from .historical_names import Roster
from .journals import DIVIDED, FORTH, SCHEMA, pages, question
from .storage import Archive

CATALOGUE = "https://archive.org/advancedsearch.php?" + urlencode(
    {
        "q": "collection:pub_great-britain-house-of-commons-journal",
        "fl[]": ["identifier", "volume"],
        "rows": 750,
        "output": "json",
    },
    doseq=True,
)


def editions(archive: Archive) -> dict[int, list[str]]:
    documents = json.loads(archive.fetch(CATALOGUE).read_bytes())["response"]["docs"]
    result: dict[int, list[str]] = {}
    for record in documents:
        volume = str(record.get("volume", ""))
        ident = record["identifier"]
        if (
            volume.isdigit()
            and 59 <= int(volume) <= 155
            and ident.endswith("_" + volume)
        ):
            result.setdefault(int(volume), []).append(ident)
    for physical in result.values():
        # The two parts of volume 101 open in January and June respectively.
        physical.sort()
    return result


def books(archive: Archive) -> dict[int, str]:
    return {volume: physical[0] for volume, physical in editions(archive).items()}


def book_url(book: str, suffix: str) -> str:
    return f"https://archive.org/download/{book}/{book}_{suffix}"


MONTHS = {
    "jan": 1,
    "ian": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "mai": 5,
    "maj": 5,
    "may": 5,
    "jun": 6,
    "iun": 6,
    "fun": 6,
    "jul": 7,
    "iul": 7,
    "ful": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
FULL = re.compile(
    r"\b(\d{1,2}|[Il])\s*[°oº‘’'.*]*\s*(?:die|de|dic)\s+([A-Za-z]{3,})", re.IGNORECASE
)
RUNNING = re.compile(
    r"(?<!\d)(\d{1,2})\s*[°º'’]\s*[.,]*\s*([A-Za-z]{3,})", re.IGNORECASE
)
TELLER_SPLIT = re.compile(
    r"\b(?:tellers?|hellers?)\W+for\W+(?:the\W+)?(yeas|noes)\b", re.IGNORECASE
)
ENDBLOCK = re.compile(
    r"\b(?:so it|so the|then the|thereupon|accordingly|and it (?:was|appear))\b",
    re.IGNORECASE,
)
COMMITTEE = re.compile(
    r"\b(?:committee|committ[eè]+)\W{1,7}di[vuy]i[de]{2,3}d?\b", re.IGNORECASE
)
YEARS_TELLER = re.compile(
    r"\b(?:tellers?|hellers?)\W+for\W+(?:the\W+)?yeas\b", re.IGNORECASE
)
MIDNIGHT = re.compile(
    r"\b(?:house (?:having |had )?continued to sit|clock (?:on |in the )(?:[A-Z]+ )?morning)\b",
    re.IGNORECASE,
)


def markers(text: str, *, victorian: bool = False) -> list[int]:
    starts = sorted(
        m.start() for pattern in (DIVIDED, COMMITTEE) for m in pattern.finditer(text)
    )
    for pattern in (FORTH, YEARS_TELLER):
        for m in pattern.finditer(text):
            if not any(0 <= m.start() - i < 380 for i in starts):
                starts.append(m.start())
    return later.markers(text, starts) if victorian else sorted(starts)


EARLY_YEARS = {59: (1803, 11), 71: (1816, 2), 84: (1829, 2)}


def _day(day: str, word: str, year: int, first_month: int) -> date | None:
    month = MONTHS.get(word[:3].lower())
    if not month:
        return None
    try:
        return date(
            year + (month < first_month),
            month,
            int(day.replace("I", "1").replace("l", "1")),
        )
    except ValueError:
        return None


def boundaries(
    leaves: Sequence[str], year: int, first_month: int, *, victorian: bool = False
) -> list[tuple[tuple[int, int], date]]:
    candidates = []
    for i, page in enumerate(leaves):
        top = []
        for left, month in re.findall(
            r"(?<!\d)(\d{1,2})\s*[°º'’]\s*[-—–]{1,3}\s*\d{1,2}\s*[°º'’]\s*([A-Za-z]{3,})",
            page,
        ):
            if d := _day(left, month, year, first_month):
                top.append(d)
        for m in RUNNING.finditer(page):
            line = page[page.rfind("\n", 0, m.start()) + 1 : page.find("\n", m.end())]
            if len(line) > 60 or "die" in line.lower():
                continue
            prefix = line[: line.find(m[0])]
            if re.search("[A-Za-z]{4,}", prefix) and not re.search(
                r"Geo|Regis", prefix, re.IGNORECASE
            ):
                continue
            d = _day(m[1], m[2], year, first_month)
            if d:
                top.append(d)
        if top:
            candidates.append(((i, -1), min(top)))
        for m in FULL.finditer(page):
            d = _day(m[1], m[2], year, first_month)
            if d:
                candidates.append(((i, m.start()), d))
        if victorian:
            candidates.extend(
                ((i, k), d) for k, d in later.english_dates(page, year, first_month)
            )
    if victorian:
        candidates.sort(key=lambda item: item[0])
    # Longest chronological sequence discards dates in quotations and outlying OCR numerals.
    tails = []
    indices = []
    previous = []
    for i, (_, d) in enumerate(candidates):
        slot = bisect_right(tails, d)
        previous.append(indices[slot - 1] if slot else -1)
        if slot == len(tails):
            tails.append(d)
            indices.append(i)
        else:
            tails[slot] = d
            indices[slot] = i
    chain = []
    i = indices[-1] if indices else -1
    while i != -1:
        chain.append(candidates[i])
        i = previous[i]
    return list(reversed(chain))


def tally(block: str) -> tuple[int | None, int | None]:
    parts = TELLER_SPLIT.split(ENDBLOCK.split(block, maxsplit=1)[0])
    values = {}
    for i in range(1, len(parts) - 1, 2):
        text = parts[i + 1]
        marks = re.findall(
            r"(?:[:}\\|]|\s)\s*(\d{1,3})\s*(?=[.,;]|\n|$)", text, re.MULTILINE
        )
        usable = [int(x) for x in marks if 1 <= int(x) <= 658]
        if len(set(usable)) == 1:
            values[parts[i].lower()] = usable[0]
    ayes, noes = values.get("yeas"), values.get("noes")
    if (
        ayes is not None
        and noes is not None
        and (
            (re.search(r"\bin the affirmative\b", block, re.IGNORECASE) and ayes < noes)
            or (re.search(r"\bin the negative\b", block, re.IGNORECASE) and ayes > noes)
        )
    ):
        return None, None
    return ayes, noes


def candidates(
    leaves: Sequence[str], year: int, first_month: int, *, victorian: bool = False
) -> list[tuple[int, int, int, str, str, int | None, int | None, str, str]]:
    dates = boundaries(leaves, year, first_month, victorian=victorian)
    coords = [point for point, _ in dates]
    output = []
    for i, page in enumerate(leaves):
        starts = markers(page, victorian=victorian)
        for ix, offset in enumerate(starts, 1):
            pos = bisect_right(coords, (i, offset)) - 1
            if pos < 0:
                continue
            (prev, _), day = dates[pos]
            if i - prev > 6:
                continue
            upcoming = leaves[i + 1][:550] if i + 1 < len(leaves) else ""
            stop = starts[ix] if ix < len(starts) else len(page)
            block = (page[offset:stop] + (" " + upcoming if stop == len(page) else ""))[
                :680
            ]
            # A tally/teller paragraph continued on a second scan is not a second vote.
            if (
                not re.match(r"\b(?:hou|yeas|noes)", block, re.IGNORECASE)
                and i
                and markers(leaves[i - 1][-600:])
            ):
                continue
            prior = ((leaves[i - 1][-600:] + "\n") if i else "") + page[:offset]
            motion = question(prior[-1600:])
            aye, no = tally(block)
            if victorian:
                left, right = later.tally(block)
                aye = left if left is not None else aye
                no = right if right is not None else no
            # The journal prints a new civil date after midnight during a continuing sitting.
            # Hansard dates the vote to the sitting which began the preceding day.
            civil = day.isoformat()
            prefix = (leaves[i - 1] if i else "") + "\n" + page[:offset]
            printed_dates = list(FULL.finditer(prefix))
            last = printed_dates[-1] if printed_dates else None
            if (
                last
                and _day(last[1], last[2], year, first_month) == day
                and MIDNIGHT.search(prefix[max(0, last.start() - 300) : last.start()])
                and not re.search(
                    r"p\s*r\s*a\s*y\s*e\s*r\s*s", prefix[last.end() :], re.IGNORECASE
                )
            ):
                day -= timedelta(days=1)
                if MIDNIGHT.search(prior[-850:]):
                    motion = question(
                        re.split(
                            r"the house (?:having |had )?continued to sit",
                            prior[-1800:],
                            flags=re.IGNORECASE,
                        )[0]
                    )
            output.append(
                (i, ix, offset, day.isoformat(), motion, aye, no, block, civil)
            )
    return output


# Long and short parliamentary sessions sometimes share a calendar year.
VOLUME_STARTS = {
    59: (1803, 11),
    60: (1805, 1),
    61: (1806, 1),
    62: (1806, 12),
    63: (1808, 1),
    64: (1809, 1),
    65: (1810, 1),
    66: (1810, 11),
    67: (1812, 1),
    68: (1812, 11),
    69: (1813, 11),
    70: (1814, 11),
    71: (1816, 2),
    72: (1817, 1),
    73: (1818, 1),
    74: (1818, 8),
    75: (1819, 11),
    76: (1821, 1),
    77: (1822, 2),
    78: (1823, 2),
    79: (1824, 2),
    80: (1825, 2),
    81: (1826, 2),
    82: (1826, 7),
    83: (1828, 1),
    84: (1829, 2),
    85: (1830, 2),
    86: (1830, 9),
    87: (1831, 12),
    88: (1833, 1),
    89: (1834, 2),
    90: (1835, 2),
}

CANDIDATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS historical_journal_candidate(
 volume INTEGER, leaf INTEGER, item INTEGER, offset INTEGER, sitting_date TEXT, civil_date TEXT,
 motion TEXT, raw_excerpt TEXT, ocr_ayes INTEGER, ocr_noes INTEGER, division_id TEXT, status TEXT,
 PRIMARY KEY(volume,leaf,item)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS historical_journal_candidate_day ON historical_journal_candidate(sitting_date);
CREATE TABLE IF NOT EXISTS historical_journal_unlocated(volume INTEGER,leaf INTEGER,item INTEGER,offset INTEGER,raw_excerpt TEXT,source_url TEXT,PRIMARY KEY(volume,leaf,item)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS historical_journal_edition(volume INTEGER,part INTEGER,book TEXT,leaf_base INTEGER,page_count INTEGER,digest TEXT,version TEXT,PRIMARY KEY(volume,part)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS historical_journal_context(division_id TEXT PRIMARY KEY,debate_excerpt TEXT);
CREATE TABLE IF NOT EXISTS historical_journal_version(volume INTEGER PRIMARY KEY, digest TEXT, version TEXT);
"""


def reviewed_readings():
    markings = {}
    for row in READINGS.strip().splitlines():
        if not row.strip():
            continue
        fields, ayes, noes = row.split("|")
        volume, leaf, item, yes, no = fields.split()
        markings[int(volume), int(leaf), int(item)] = (
            int(yes) if yes != "-" else None,
            int(no) if no != "-" else None,
            [n for n in ayes.split(";") if n],
            [n for n in noes.split(";") if n],
        )
    return markings


def volume_version(volume, readings):
    data = [
        ("journal-supplement-v2", volume),
        *((k, v) for k, v in sorted(readings.items()) if k[0] == volume),
        *((k, v) for k, v in sorted(DAY_OVERRIDES.items()) if k[0] == volume),
        *((k, v) for k, v in sorted(SUBJECTS.items()) if k[0] == volume),
        *(k for k in sorted(DUPLICATE_MARKERS | QUOTED_MARKERS) if k[0] == volume),
    ]
    return hashlib.sha256(repr(data).encode()).hexdigest()


def _store_volume(
    db,
    archive,
    volume,
    book,
    roster,
    readings,
    *,
    part: int = 1,
    multipart: bool = False,
) -> None:
    xml = archive.fetch(book_url(book, "djvu.xml"))
    version = volume_version(volume, readings)
    # Physical leaf ordinals restart at zero in the second separately digitised part of volume 101.
    # Reserve a stable, disjoint range while keeping the actual image URI and printed volume.
    base = (part - 1) * 10000
    if (
        multipart
        and db.execute(
            "SELECT 1 FROM historical_journal_edition WHERE volume=? AND part=? AND digest=? AND version=?",
            (volume, part, xml.stem, version),
        ).fetchone()
    ):
        return
    if (
        not multipart
        and db.execute(
            "SELECT 1 FROM historical_journal_version WHERE volume=? AND digest=? AND version=?",
            (volume, xml.stem, version),
        ).fetchone()
    ):
        return
    scans = archive.fetch(book_url(book, "scandata.xml"))
    plain = archive.fetch(book_url(book, "djvu.txt"))
    if volume >= 91:
        metadata = json.loads(
            archive.fetch("https://archive.org/metadata/" + book).read_bytes()
        )
        original = {f["name"]: f for f in metadata["files"]}
        for suffix, path in [
            ("djvu.xml", xml),
            ("djvu.txt", plain),
            ("scandata.xml", scans),
        ]:
            record = original[book + "_" + suffix]
            with path.open("rb") as stream:
                if (
                    path.stat().st_size != int(record["size"])
                    or hashlib.file_digest(stream, "sha1").hexdigest() != record["sha1"]
                ):
                    raise ValueError(
                        f"Commons Journal source checksum differs for {book}_{suffix}"
                    )
    reviewed_pages = sorted({leaf for v, leaf, _ in readings if v == volume})
    if reviewed_pages:
        with ThreadPoolExecutor(max_workers=4) as downloads:
            list(
                downloads.map(
                    archive.fetch,
                    (
                        f"https://archive.org/download/{book}/page/n{i}_w2600.jpg"
                        for i in reviewed_pages
                    ),
                )
            )
    leaves = list(pages(xml))
    victorian = volume >= 91
    y, m = later.session_start(book) if victorian else VOLUME_STARTS[volume]
    records = candidates(leaves, y, m, victorian=victorian)
    matches = later.Matches(db, y) if victorian else None
    targets: dict[int, list[tuple[int, int]]] = {}
    for leaf, item, offset, *_ in records:
        if (volume, leaf, item) in readings:
            targets.setdefault(leaf, []).append((item, offset))
    column_text = context(xml, targets) if targets else {}

    source = f"https://archive.org/details/{book}/page/n"
    with db:
        db.executemany(
            "INSERT OR REPLACE INTO journal_page VALUES(?,?,?,?)",
            (
                (volume, base + n, t, f"{source}{n}/mode/1up")
                for n, t in enumerate(leaves)
            ),
        )
        for (
            physical_leaf,
            item,
            offset,
            day,
            motion,
            ayes,
            noes,
            block,
            civil,
        ) in records:
            leaf = base + physical_leaf
            loc = (volume, leaf, item)
            day = DAY_OVERRIDES.get(loc, day)
            if not (1803 <= int(day[:4]) <= (1900 if victorian else 1836)):
                continue
            local_context, column_question = column_text.get((leaf, item), ("", ""))
            if column_question and re.search(
                r"que[sſf]tion|motion|bill|clause", column_question, re.IGNORECASE
            ):
                motion = column_question
            printed = readings.get(loc)
            key = None
            yes_lobby, no_lobby = [], []
            source_url = f"{source}{physical_leaf}/mode/1up"
            if loc in DUPLICATE_MARKERS:
                status = "duplicate printed marker"
            elif loc in QUOTED_MARKERS:
                status = "quoted historical precedent"
            elif printed or loc in SUBJECTS:
                # Numbers that have not been read against the page image remain in the OCR evidence column only.
                key = f"journal:{volume}:{leaf}:{item}"
                votes_yes, votes_no, yes_lobby, no_lobby = printed or (
                    None,
                    None,
                    [],
                    [],
                )
                title = (
                    SUBJECTS.get(loc)
                    or re.sub(r"\s+(?:The|the|And|and|And the)\W*$", "", motion).strip(
                        " ;:"
                    )
                    or "Commons Journal division"
                )
                status = "reviewed scan"
                if local_context:
                    db.execute(
                        "INSERT OR REPLACE INTO historical_journal_context VALUES(?,?)",
                        (key, local_context),
                    )
                db.execute(
                    "INSERT INTO division VALUES(?,?,?,?,?,?,?,?,?,NULL) ON CONFLICT(id) DO UPDATE SET held_on=excluded.held_on,title=excluded.title,motion=excluded.motion,source_url=excluded.source_url,official_ayes=excluded.official_ayes,official_noes=excluded.official_noes",
                    (
                        key,
                        day,
                        None,
                        title,
                        motion,
                        source_url,
                        "House of Commons Journal",
                        votes_yes,
                        votes_no,
                    ),
                )
                db.execute(
                    "INSERT OR REPLACE INTO journal_division VALUES(?,?,?,?,?)",
                    (key, volume, leaf, offset, motion + " " + block),
                )
                db.execute("DELETE FROM journal_teller WHERE division_id=?", (key,))
                db.execute(
                    "DELETE FROM ballot WHERE division_id=? AND position IN ('Aye teller','No teller')",
                    (key,),
                )
                for side, names in [("Aye teller", yes_lobby), ("No teller", no_lobby)]:
                    for name in names:
                        ident, party, seat = roster.resolve(day, name)
                        db.execute(
                            "INSERT OR IGNORE INTO journal_teller VALUES(?,?,?,?)",
                            (key, side, name, ident),
                        )
                        if ident:
                            db.execute(
                                "INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,NULL)",
                                (key, ident, side, party, seat),
                            )
            elif matches:
                key, status = matches.find(day, ayes, noes, block)
            else:
                matched = []
                if ayes is not None and noes is not None:
                    matched = db.execute(
                        "SELECT id FROM division WHERE held_on=? AND official_ayes=? AND official_noes=? AND source!='House of Commons Journal'",
                        (day, ayes, noes),
                    ).fetchall()
                if len(matched) == 1:
                    key = matched[0][0]
                    status = "same sitting and both counts"
                else:
                    status = "review required"
            db.execute(
                "INSERT OR REPLACE INTO historical_journal_candidate VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    volume,
                    leaf,
                    item,
                    offset,
                    day,
                    civil,
                    motion,
                    block,
                    ayes,
                    noes,
                    key,
                    status,
                ),
            )
            if key or status == "review required":
                db.execute(
                    "INSERT OR REPLACE INTO historical_evidence VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        key or "",
                        source_url,
                        f"journal:{volume}:{leaf}:{item}",
                        day,
                        None,
                        SUBJECTS.get(loc) or motion,
                        motion,
                        printed[0] if printed else (ayes if key else None),
                        printed[1] if printed else (noes if key else None),
                    ),
                )
        digest = xml.stem
        if multipart:
            db.execute(
                "INSERT OR REPLACE INTO historical_journal_edition VALUES(?,?,?,?,?,?,?)",
                (volume, part, book, base, len(leaves), digest, version),
            )
            digests = [
                r[0]
                for r in db.execute(
                    "SELECT digest FROM historical_journal_edition WHERE volume=? ORDER BY part",
                    (volume,),
                )
            ]
            digest = hashlib.sha256(" ".join(digests).encode()).hexdigest()
        db.execute(
            "INSERT OR REPLACE INTO historical_journal_version VALUES(?,?,?)",
            (volume, digest, version),
        )


def load(db: sqlite3.Connection, archive: Archive) -> None:
    db.executescript(SCHEMA + CANDIDATE_SCHEMA)
    catalogue = editions(archive)
    roster = Roster(db, archive)
    readings = reviewed_readings()
    for v in sorted(catalogue, key=lambda v: (v not in EARLY_YEARS, v)):
        for i, book in enumerate(catalogue[v], 1):
            _store_volume(
                db,
                archive,
                v,
                book,
                roster,
                readings,
                part=i,
                multipart=len(catalogue[v]) > 1,
            )
    index_pages(db)
    index_subjects(db, archive)
    index_unlocated_marks(db)
    later.reconcile(db)
    later.review_repeats(db)
    index_pending_evidence(db)
    from . import historical_debate_scans

    historical_debate_scans.load(db, archive, roster)


def index_pending_evidence(db: sqlite3.Connection) -> None:
    # Previously downloaded books can gain independent corroboration on a subsequent review.
    with db:
        db.execute("""INSERT INTO historical_evidence(division_id,source_url,locator,held_on,title,motion)
                    SELECT '',p.source_url,printf('journal:%d:%d:%d',c.volume,c.leaf,c.item),c.sitting_date,c.motion,c.motion
                    FROM historical_journal_candidate c JOIN journal_page p USING(volume,leaf)
                    WHERE c.status='review required'
                    ON CONFLICT(source_url,locator) DO UPDATE SET division_id='',held_on=excluded.held_on,
                    title=excluded.title,motion=excluded.motion,ayes=NULL,noes=NULL
                    WHERE historical_evidence.division_id!='' OR historical_evidence.held_on!=excluded.held_on
                    OR historical_evidence.title IS NOT excluded.title OR historical_evidence.motion IS NOT excluded.motion
                    OR historical_evidence.ayes IS NOT NULL OR historical_evidence.noes IS NOT NULL""")
        db.execute("""DELETE FROM historical_evidence WHERE division_id='' AND (source_url,locator) IN
                   (SELECT p.source_url,printf('journal:%d:%d:%d',c.volume,c.leaf,c.item)
                    FROM historical_journal_candidate c JOIN journal_page p USING(volume,leaf)
                    WHERE c.status IN ('duplicate printed marker','quoted historical precedent'))""")


def index_unlocated_marks(db: sqlite3.Connection) -> None:
    versions = list(
        db.execute("SELECT volume,digest,version FROM historical_journal_version")
    )
    for volume, digest, version in versions:
        key = f"journal-unlocated:{volume}"
        if db.execute(
            "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
            (key, digest + version),
        ).fetchone():
            continue
        known = set(
            db.execute(
                "SELECT leaf,item FROM historical_journal_candidate WHERE volume=?",
                (volume,),
            )
        )
        rows = []
        for leaf, ocr, url in db.execute(
            "SELECT leaf,ocr,source_url FROM journal_page WHERE volume=?", (volume,)
        ):
            for item, offset in enumerate(markers(ocr, victorian=volume >= 91), 1):
                if (leaf, item) not in known:
                    rows.append(
                        (
                            volume,
                            leaf,
                            item,
                            offset,
                            ocr[max(0, offset - 450) : offset + 620],
                            url,
                        )
                    )
        with db:
            db.execute(
                "DELETE FROM historical_journal_unlocated WHERE volume=?", (volume,)
            )
            db.executemany(
                "INSERT INTO historical_journal_unlocated VALUES(?,?,?,?,?,?)", rows
            )
            db.execute(
                "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
                (key, digest + version),
            )


def index_pages(db: sqlite3.Connection) -> None:
    # Keeping the indexed text allows old OCR to be deleted correctly on SQLite releases before 3.43.
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS historical_journal_search USING fts5(ocr,volume UNINDEXED,leaf UNINDEXED,source_url UNINDEXED,tokenize='unicode61 remove_diacritics 2')"
    )
    editions = list(
        db.execute(
            "SELECT volume,digest FROM journal_version UNION SELECT volume,digest FROM historical_journal_version"
        )
    )
    for volume, digest in editions:
        label = f"journal-search:{volume}"
        if db.execute(
            "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
            (label, digest),
        ).fetchone():
            continue
        with db:
            db.execute(
                "DELETE FROM historical_journal_search WHERE rowid BETWEEN ? AND ?",
                (volume * 1000000, (volume + 1) * 1000000 - 1),
            )
            db.execute(
                "INSERT INTO historical_journal_search(rowid,ocr,volume,leaf,source_url) SELECT volume*1000000+leaf,ocr,volume,leaf,source_url FROM journal_page WHERE volume=?",
                (volume,),
            )
            db.execute(
                "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
                (label, digest),
            )


def index_subjects(db: sqlite3.Connection, archive: Archive) -> None:
    """The bound annual subject indexes cite the printed pages for topics, bills and motions."""
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS historical_journal_subject_index USING fts5(ocr,volume UNINDEXED,book UNINDEXED,source_url UNINDEXED,tokenize='unicode61 remove_diacritics 2')"
    )
    done = {
        r[0] for r in db.execute("SELECT book FROM historical_journal_subject_index")
    }
    docs = json.loads(archive.fetch(CATALOGUE).read_bytes())["response"]["docs"]
    pending = [
        (int(item["volume"]), item["identifier"])
        for item in docs
        if str(item.get("volume", "")).isdigit()
        and 91 <= int(item["volume"]) <= 155
        and item["identifier"].endswith("_index")
        and item["identifier"] not in done
    ]
    if not pending:
        return

    def acquire(item):
        volume, book = item
        url = book_url(book, "djvu.txt")
        text = archive.fetch(url)
        meta = json.loads(
            archive.fetch("https://archive.org/metadata/" + book).read_bytes()
        )
        source = next(f for f in meta["files"] if f["name"] == book + "_djvu.txt")
        with text.open("rb") as stream:
            if hashlib.file_digest(stream, "sha1").hexdigest() != source["sha1"]:
                raise ValueError("Unexpected checksum for " + url)
        return volume, book, url, text

    with ThreadPoolExecutor(max_workers=5) as pool:
        for volume, book, url, path in pool.map(acquire, pending):
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO historical_journal_subject_index(rowid,ocr,volume,book,source_url) VALUES(?,?,?,?,?)",
                    (volume, path.read_text(), volume, book, url),
                )
