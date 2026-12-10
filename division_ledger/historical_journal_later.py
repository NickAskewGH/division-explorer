"""Dated headings, tellers and printed results in the Victorian Commons Journals."""

from __future__ import annotations

import calendar
import re
import sqlite3
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta

from .historical_names import simple, split_name

WEEKDAYS = "|".join(calendar.day_name)
MONTHS = "|".join(calendar.month_name[1:])
ENGLISH = re.compile(
    rf"(?im)^[ \t]*(?:[A-Z]\.\s*)?({WEEKDAYS})[,.;:]?[ \t\n]+(\d{{1,2}}|[lI]\d?)(?:st|nd|rd|th|d|t[hli]|\.)?[ \t]+({MONTHS})\b[.,]?(?:[ \t]+((?:18\d{{2}}|1900)))?"
)
ENGLISH_RUNNING = re.compile(
    rf"(?im)^[ \t]*(?:\d+\.?[ \t]+)?(\d{{1,2}})\.?[ \t]+({MONTHS})[ .,]*(?:(?:18\d{{2}}|1900)\.)?[ \t]*$"
)
LOBBY = re.compile(
    r"\b(?:yeas|noes)\s+(?:went|to)\s+(?:forth|the\s+(?:right|left|old\s+lobby|new\s+lobby))",
    re.IGNORECASE,
)
TELLER = re.compile(r"\b(?:[tih]ellers?|teli[ae]rs?)\s+for\b", re.IGNORECASE)
END = re.compile(
    r"\b(?:so\s+it|the\s+question\s+being|and\s+the\s+question|then\s+the\s+(?:main\s+)?question|accordingly)\b",
    re.IGNORECASE,
)
MONTH_NUM = {m.lower(): i for i, m in enumerate(calendar.month_name) if i}


def session_start(book: str) -> tuple[int, int]:
    spine = book.rsplit("journal_", 1)[1].rsplit("_", 1)[0]
    opening_year = re.search(r"\b(?:18|19)\d{2}\b", spine)
    if not opening_year:
        raise ValueError(f"Journal catalogue title has no opening year: {book}")
    year = int(opening_year[0])
    month = MONTH_NUM.get(spine.split("-")[0], 1)
    # Short catalogue titles for two-calendar-year sessions omit the day and month.
    # The first (autumn/winter) and second (spring/summer) parts use different years.
    if re.fullmatch(r"18\d{2}-\d{4}", spine):
        month = 9
    return year, month


def english_dates(page: str, year: int, first_month: int):
    for m in ENGLISH.finditer(page):
        month = MONTH_NUM[m[3].lower()]
        y = int(m[4]) if m[4] else year + int(month < first_month)
        try:
            d = date(y, month, int(m[2].replace("I", "1").replace("l", "1")))
        except ValueError:
            continue
        if (
            year <= y <= year + 1
            and calendar.day_name[d.weekday()].lower() == m[1].lower()
        ):
            yield m.start(), d
    for m in ENGLISH_RUNNING.finditer(page):
        month = MONTH_NUM[m[2].lower()]
        try:
            d = date(year + int(month < first_month), month, int(m[1]))
        except ValueError:
            continue
        yield -1, d


def markers(text: str, primary: Sequence[int]) -> list[int]:
    starts = list(primary)
    for m in LOBBY.finditer(text):
        if not any(abs(m.start() - s) < 350 for s in starts):
            starts.append(m.start())
    if not starts and (m := TELLER.search(text)):
        starts.append(m.start())
    return sorted(starts)


def teller_blocks(text: str) -> tuple[str, str]:
    body = END.split(text, maxsplit=1)[0]
    marks = list(TELLER.finditer(body))
    if len(marks) < 2:
        return "", ""
    return body[marks[0].start() : marks[1].start()], body[
        marks[1].start() : min(len(body), marks[1].end() + 200)
    ]


def tally(text: str) -> tuple[int | None, int | None]:
    sides = []
    for side, part in zip(("yeas", "noes"), teller_blocks(text), strict=True):
        if not re.search(r"\b" + side + r"\b", part, re.IGNORECASE):
            sides.append(None)
            continue
        nums = {
            int(n)
            for n in re.findall(r"(?<![\w°])\d{1,3}(?![\w°])", part)
            if int(n) <= 670
        }
        sides.append(next(iter(nums)) if len(nums) == 1 else None)
    return sides[0], sides[1]


def _words(text: str) -> set[str]:
    return set(simple(text).split())


class Matches:
    """Only pair complementary observations if the named sitting has a unique candidate."""

    def __init__(self, db: sqlite3.Connection, year: int):
        self.rows: dict[str, list[tuple]] = defaultdict(list)
        self.tellers: dict[str, dict[str, set[str]]] = defaultdict(
            lambda: defaultdict(set)
        )
        start, stop = f"{year}-01-01", f"{year + 2}-01-01"
        for key, day, a, n, motion in db.execute(
            "SELECT id,held_on,official_ayes,official_noes,motion FROM division WHERE held_on>=? AND held_on<? AND source!='House of Commons Journal'",
            (start, stop),
        ):
            self.rows[day].append((key, a, n, motion or ""))
        for key, side, name in db.execute(
            "SELECT d.id,b.position,m.name FROM division d CROSS JOIN ballot b CROSS JOIN member m WHERE d.held_on>=? AND d.held_on<? AND b.division_id=d.id AND b.position IN ('Aye teller','No teller') AND m.id=b.member_id",
            (start, stop),
        ):
            surname = split_name(name)[0]
            if len(surname) > 2:
                self.tellers[key][side].add(surname)

    def find(self, day, yes, no, block):
        rows = self.rows.get(day, [])
        exact = [
            r[0]
            for r in rows
            if yes is not None and no is not None and r[1:3] == (yes, no)
        ]
        if len(exact) == 1:
            return exact[0], "same sitting and both counts"
        evidence = []
        yw, nw = map(_words, teller_blocks(block))
        if yw and nw:
            for key, sy, sn, _ in rows:
                hits_y = self.tellers[key]["Aye teller"] & yw
                hits_n = self.tellers[key]["No teller"] & nw
                if not hits_y or not hits_n or len(hits_y | hits_n) < 2:
                    continue
                confirmed = (yes is not None and yes == sy) or (
                    no is not None and no == sn
                )
                other_agrees = (yes is None or sy is None or yes == sy) and (
                    no is None or sn is None or no == sn
                )
                if confirmed and other_agrees:
                    evidence.append(key)
        if len(evidence) == 1:
            return evidence[0], "same sitting, tally and opposing tellers"
        return None, "review required"


# Eight questions read against the original reports for the interval before the Eggers roll calls start.
FEBRUARY_1836 = {
    (8, 1): "hansard:1836-02-04:S3V0031P0-01366",
    (12, 1): "hansard:1836-02-05:S3V0031P0-01380",
    (17, 1): "hansard:1836-02-08:S3V0031P0-01430",
    (20, 1): "hansard:1836-02-09:S3V0031P0-01511",
    (20, 2): "hansard:1836-02-09:S3V0031P0-01551",
    (39, 1): "hansard:1836-02-15:S3V0031P0-01734",
    (50, 1): "hansard:1836-02-17:S3V0031P0-01810",
    (51, 1): "hansard:1836-02-17:S3V0031P0-01833",
}
PROCEDURAL_WORDS = """
a accordingly act add added addition address adjourn adjourned affirmative after afternoon again
all amended amendment an and any article as at ayes be been before being bill by chair clause
committee commons consider consideration could day end first following for forth framed from
further has having he her his hon honourable house in ingrossed insert inserted instead it just
late leave left lord made majesty may member members morning motion mr negative new next no noes
now off on or order otherwise out page parliament part passed place portion proposed provisions
put question read received report resolution resolved right royal said say second shall she
should sir sitting so speaker stand subject such table taken that the them there thereof
thereunto these they third this those time to upon was we week whereas which whole with word
words year yeas
"""
PROCEDURAL = frozenset(PROCEDURAL_WORDS.split())


def distinctive_run(question, transcript) -> bool:
    # The same parliamentary formula occurs in thousands of divisions. An independent substantive passage
    # must survive even if the extraction joined adjacent printed columns.
    from difflib import SequenceMatcher

    q = simple(question).split()
    t = simple(transcript).split()
    focus = {w for w in q if w not in PROCEDURAL and len(w) >= 4}
    if len(focus.intersection(t)) < 4:
        return False
    for match in SequenceMatcher(None, q, t, autojunk=False).get_matching_blocks():
        if (
            match.size >= 12
            and len(focus.intersection(q[match.a : match.a + match.size])) >= 4
        ):
            return True
    return False


def compare_witnesses(matches: Matches, day, yes, no, block, motion):
    yw, nw = map(_words, teller_blocks(block))
    options = []
    for key, cy, cn, original in matches.rows.get(day, []):
        y_names = matches.tellers[key]["Aye teller"] & yw
        n_names = matches.tellers[key]["No teller"] & nw
        opposed = bool(y_names and n_names and len(y_names | n_names) >= 2)
        count_ok = bool(
            (yes is not None and cy == yes) or (no is not None and cn == no)
        )
        phrase = distinctive_run(motion, original)
        if phrase and (opposed or count_ok):
            options.append(
                (key, "same sitting, distinctive question and tellers or tally")
            )
        elif (
            opposed
            and len(y_names) >= 2
            and len(n_names) >= 2
            and len(y_names | n_names) >= 4
        ):
            options.append((key, "same sitting and four named tellers"))
    if len(options) == 1:
        return options[0]
    return None, "review required"


def adjacent_match(matches, day, yes, no, block, motion):
    # A volume can use the civil day reached during a late sitting, or a header that spans two days.
    # Require independent name/wording evidence as well as a tally before crossing a day boundary.
    yw, nw = map(_words, teller_blocks(block))
    found = []
    origin = date.fromisoformat(day)
    for delta in (-1, 1):
        candidate_day = (origin + timedelta(days=delta)).isoformat()
        for key, ay, ny, question in matches.rows.get(candidate_day, []):
            y = matches.tellers[key]["Aye teller"] & yw
            n = matches.tellers[key]["No teller"] & nw
            sides = bool(y and n and len(y | n) >= 2)
            exact = yes is not None and no is not None and (yes, no) == (ay, ny)
            partial = (yes is not None and yes == ay) or (no is not None and no == ny)
            if (exact and sides) or (
                partial and distinctive_run(motion, question) and (sides or exact)
            ):
                found.append((key, candidate_day))
    return found[0] if len(found) == 1 else (None, day)


def reconcile(db: sqlite3.Connection) -> None:
    db.executescript("""CREATE TABLE IF NOT EXISTS historical_journal_alignment(
        volume INTEGER,leaf INTEGER,item INTEGER,provisional_date TEXT,canonical_date TEXT,division_id TEXT,method TEXT,
        PRIMARY KEY(volume,leaf,item)) WITHOUT ROWID;
        CREATE VIEW IF NOT EXISTS historical_journal_repeat AS SELECT volume,division_id,count(*) AS occurrences FROM
        historical_journal_candidate WHERE division_id IS NOT NULL GROUP BY volume,division_id HAVING count(*)>1;""")
    for volume, digest, parsed in db.execute(
        "SELECT volume,digest,version FROM historical_journal_version WHERE volume>=91"
    ).fetchall():
        done = f"journal-linked:{volume}"
        version = digest + parsed + "-link-v2"
        if db.execute(
            "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
            (done, version),
        ).fetchone():
            continue
        rows = db.execute(
            "SELECT c.leaf,c.item,c.sitting_date,c.motion,c.raw_excerpt,c.ocr_ayes,c.ocr_noes,p.source_url FROM historical_journal_candidate c JOIN journal_page p USING(volume,leaf) WHERE c.volume=? AND c.status='review required' ORDER BY leaf,item",
            (volume,),
        ).fetchall()
        if rows:
            matches = Matches(db, min(int(r[2][:4]) for r in rows))
            with db:
                for leaf, item, day, motion, block, yes, no, url in rows:
                    canonical_day = day
                    if (volume, leaf, item) == (110, 154, 1):
                        # HC Deb 29 March 1855, vol. 137 cols. 1355–1369: Clay's Church Rates Abolition Bill.
                        key, canonical_day, status = (
                            "eggers:8464",
                            "1855-03-29",
                            "reviewed Church Rates Abolition question",
                        )
                    elif volume == 91 and (leaf, item) in FEBRUARY_1836:
                        key = FEBRUARY_1836[leaf, item]
                        status = "reviewed February 1836 question"
                    else:
                        key, status = compare_witnesses(
                            matches, day, yes, no, block, motion
                        )
                    if not key:
                        key, canonical_day = adjacent_match(
                            matches, day, yes, no, block, motion
                        )
                        status = "adjacent printed day, tally and independent witnesses"
                    if not key:
                        continue
                    # Check that the named canonical record exists in this database before accepting a match.
                    row = db.execute(
                        "SELECT official_ayes,official_noes FROM division WHERE id=? AND held_on=?",
                        (key, canonical_day),
                    ).fetchone()
                    if not row:
                        continue
                    db.execute(
                        "INSERT OR REPLACE INTO historical_journal_alignment VALUES(?,?,?,?,?,?,?)",
                        (volume, leaf, item, day, canonical_day, key, status),
                    )
                    db.execute(
                        "UPDATE historical_journal_candidate SET division_id=?, status=? WHERE volume=? AND leaf=? AND item=?",
                        (key, status, volume, leaf, item),
                    )
                    db.execute(
                        "UPDATE historical_evidence SET division_id=?,held_on=?,ayes=?,noes=? WHERE source_url=? AND locator=?",
                        (
                            key,
                            canonical_day,
                            yes if yes == row[0] else None,
                            no if no == row[1] else None,
                            url,
                            f"journal:{volume}:{leaf}:{item}",
                        ),
                    )
        with db:
            db.execute(
                "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
                (done, version),
            )


def review_repeats(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS historical_journal_overlap(
             volume INTEGER,leaf INTEGER,item INTEGER,proposed_division_id TEXT,original_method TEXT,
             PRIMARY KEY(volume,leaf,item)) WITHOUT ROWID""")
    rank = {
        "same sitting and four named tellers": 1,
        "same sitting, tally and opposing tellers": 3,
        "adjacent printed day, tally and independent witnesses": 3,
        "same sitting, distinctive question and tellers or tally": 4,
        "same sitting and both counts": 5,
        "reviewed February 1836 question": 6,
        "reviewed Church Rates Abolition question": 6,
    }
    sets = db.execute(
        "SELECT volume,division_id FROM historical_journal_candidate WHERE volume>=91 AND division_id IS NOT NULL GROUP BY volume,division_id HAVING COUNT(*)>1"
    ).fetchall()
    for volume, key in sets:
        with db:
            rows = db.execute(
                "SELECT c.leaf,c.item,c.status,p.source_url,c.sitting_date FROM historical_journal_candidate c JOIN journal_page p USING(volume,leaf) WHERE c.volume=? AND c.division_id=?",
                (volume, key),
            ).fetchall()
            best = max(rank.get(row[2], 0) for row in rows)
            winners = [
                (leaf, item)
                for leaf, item, method, _, _ in rows
                if rank.get(method, 0) == best
            ]
            for leaf, item, method, url, day in rows:
                if len(winners) == 1 and winners[0] == (leaf, item):
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO historical_journal_overlap VALUES(?,?,?,?,?)",
                    (volume, leaf, item, key, method),
                )
                db.execute(
                    "UPDATE historical_journal_candidate SET division_id=NULL,status='ambiguous repeated source observation' WHERE volume=? AND leaf=? AND item=?",
                    (volume, leaf, item),
                )
                db.execute(
                    "UPDATE historical_evidence SET division_id='',held_on=?,ayes=NULL,noes=NULL WHERE source_url=? AND locator=?",
                    (day, url, f"journal:{volume}:{leaf}:{item}"),
                )
