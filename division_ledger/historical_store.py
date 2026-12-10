"""Publish historical observations while keeping each transcript and original tally traceable."""

from __future__ import annotations

import gzip
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from .historical_archive import Roll
from .historical_names import Roster

SOURCE = "Historic Hansard"
PRINTED_NUMBER = re.compile(
    r"\bdiv(?:ision)?\.?\s*(?:list)?[\s.,—-]*(?:no|number)\.?[\s.,]*(\d{1,4})",
    re.IGNORECASE,
)


def motion_number(text: str) -> str | None:
    after = re.split(
        r"\b(?:House|Committee) (?:then |again )?divided\b",
        text or "",
        flags=re.IGNORECASE,
    )
    if len(after) < 2:
        return None
    match = PRINTED_NUMBER.search(after[-1])
    return match[1] if match else None


class Divisions:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.days: dict[str, list[tuple]] = defaultdict(list)
        for key, day, num, ayes, noes, source in db.execute(
            "SELECT id,held_on,number,official_ayes,official_noes,source FROM division ORDER BY id"
        ):
            self.days[day].append((key, num, ayes, noes, source))

    def publish(
        self, r: Roll, url: str, roster: Roster, page: str | None = None
    ) -> str | None:
        candidates = self.days[r.day]
        if r.number is None:
            printed = motion_number(r.motion)
            if printed and any(item[1] == printed for item in candidates):
                r.number = printed
        same = [item for item in candidates if r.number and item[1] == r.number]
        counts = [
            item
            for item in candidates
            if r.ayes is not None and (item[2], item[3]) == (r.ayes, r.noes)
        ]
        if len(same) > 1:
            exact = [item for item in same if item in counts]
            if len(exact) == 1:
                same = exact
        matched = (
            same[0]
            if len(same) == 1
            else (counts[0] if len(counts) == 1 and not r.number else None)
        )
        if matched:
            key = matched[0]
        elif (
            not r.number
            and candidates
            and ("1836-02-22" <= r.day <= "1910-11-23" or r.day >= "1997-11-04")
            and any(item[4] != SOURCE for item in candidates)
        ):
            # These structured series cover the sitting. Keep an unnumbered, uncorroborated
            # OCR occurrence separately rather than publishing a possible duplicate as a new division.
            key = None
        else:
            suffix = r.number if r.number and not same else r.locator
            key = f"hansard:{r.day}:{suffix}"
            if not any(item[0] == key for item in candidates):
                candidates.append((key, r.number, r.ayes, r.noes, SOURCE))
        source_key = key or ""
        self.db.execute(
            "INSERT OR REPLACE INTO historical_evidence VALUES(?,?,?,?,?,?,?,?,?)",
            (
                source_key,
                url,
                r.locator,
                r.day,
                r.number,
                r.title,
                r.motion,
                r.ayes,
                r.noes,
            ),
        )
        if r.names:
            self.db.execute(
                "INSERT OR REPLACE INTO historical_observed_roll VALUES(?,?,?)",
                (
                    url,
                    r.locator,
                    json.dumps(r.names, ensure_ascii=False, separators=(",", ":")),
                ),
            )
        if key is None:
            return None
        if matched and matched[4] != SOURCE:
            # The cross-source document is corroborating evidence. The canonical roll is independent.
            return key
        self.db.execute(
            """INSERT INTO division VALUES(?,?,?,?,?,?,?,?,?,NULL) ON CONFLICT(id) DO UPDATE SET
            source_url=CASE WHEN ? THEN excluded.source_url ELSE division.source_url END,
            motion=CASE WHEN length(COALESCE(excluded.motion,''))>length(COALESCE(division.motion,'')) THEN excluded.motion ELSE division.motion END,
            official_ayes=COALESCE(division.official_ayes,excluded.official_ayes),official_noes=COALESCE(division.official_noes,excluded.official_noes)""",
            (
                key,
                r.day,
                r.number,
                r.title,
                r.motion,
                page or url,
                SOURCE,
                r.ayes,
                r.noes,
                bool(page),
            ),
        )
        printed = []
        votes = []
        for position, label in r.names:
            person, party, area = roster.resolve(r.day, label)
            printed.append((key, position, label, person))
            if person and position in {
                "Aye",
                "No",
                "Aye teller",
                "No teller",
                "Abstain",
            }:
                votes.append((key, person, position, party, area, None))
        self.db.executemany(
            "INSERT OR IGNORE INTO historical_name VALUES(?,?,?,?)", printed
        )
        self.db.executemany("INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,?)", votes)
        return key


def load_volume(
    db: sqlite3.Connection, divisions: Divisions, roster: Roster, url: str, path: Path
) -> bool:
    version = "xml-v4:" + path.name
    if db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?", (url, version)
    ).fetchone():
        return False
    if db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version LIKE 'xml-v3:%'",
        (url,),
    ).fetchone():
        update_volume_dates(db, divisions, roster, url, path)
        return True
    with gzip.open(path, "rt", encoding="utf-8") as f, db:
        for line in f:
            day, loc, title, motion, num, ayes, noes, names = json.loads(line)
            if not day or day < "1803-11-22" or day > "2005-12-31":
                continue
            roll = Roll(day, loc, title, motion, num, ayes, noes, names)
            divisions.publish(roll, url, roster)
        db.execute(
            "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)", (url, version)
        )
    return True


def update_volume_dates(
    db: sqlite3.Connection, divisions: Divisions, roster: Roster, url: str, parsed: Path
) -> None:
    """Migrate a cached volume built with older date normalization without losing other sources."""
    with gzip.open(parsed, "rt", encoding="utf-8") as stream, db:
        for line in stream:
            day, loc, title, motion, num, ayes, noes, names = json.loads(line)
            before = db.execute(
                "SELECT division_id,held_on FROM historical_evidence WHERE source_url=? AND locator=?",
                (url, loc),
            ).fetchone()
            if before and before[1] == day:
                continue
            if before:
                key, original = before
                db.execute(
                    "DELETE FROM historical_evidence WHERE source_url=? AND locator=?",
                    (url, loc),
                )
                if (
                    key.startswith("hansard:")
                    and not db.execute(
                        "SELECT 1 FROM historical_evidence WHERE division_id=? LIMIT 1",
                        (key,),
                    ).fetchone()
                ):
                    for table in (
                        "historical_name",
                        "ballot",
                        "division_sic",
                        "sic_review",
                    ):
                        db.execute(f"DELETE FROM {table} WHERE division_id=?", (key,))
                    db.execute("DELETE FROM division WHERE id=?", (key,))
                    divisions.days[original] = [
                        r for r in divisions.days[original] if r[0] != key
                    ]
            divisions.publish(
                Roll(day, loc, title, motion, num, ayes, noes, names), url, roster
            )
        db.execute(
            "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
            (url, "xml-v4:" + parsed.name),
        )


def index_source_lists(db: sqlite3.Connection, files: list[tuple[str, Path]]) -> None:
    """Expose original XML roll rows even when another source supplies the canonical vote."""
    stamp = "v4"
    if db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
        ("historical-xml-printed", stamp),
    ).fetchone():
        return
    for url, path in files:
        with gzip.open(path, "rt", encoding="utf-8") as f, db:
            rows = []
            for line in f:
                record = json.loads(line)
                if record[7]:
                    rows.append(
                        (
                            url,
                            record[1],
                            json.dumps(
                                record[7], ensure_ascii=False, separators=(",", ":")
                            ),
                        )
                    )
            db.executemany(
                "INSERT OR REPLACE INTO historical_observed_roll VALUES(?,?,?)", rows
            )
    with db:
        db.execute(
            "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
            ("historical-xml-printed", stamp),
        )
