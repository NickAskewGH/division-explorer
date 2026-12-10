"""Divisions in the three printed Commons Journals before the Hansard series."""

from __future__ import annotations

import csv
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

from .historical_names import Roster
from .storage import Archive

JOURNALS = {
    56: "january-22-october-22-1801",
    57: "october-29-1801-june-28-1802",
    58: "august-31-1802-november-3-1803",
}
INDEX = Path(__file__).with_name("journal_index.tsv")
DIVIDED = re.compile(r"\bho[uav][sſft]e\W{1,7}di[vuy]i[de]{2,3}d?\b", re.IGNORECASE)
FORTH = re.compile(r"\b(?:yeas|noes)\s+went\s+forth\b", re.IGNORECASE)
TELLERS = re.compile(r"\btellers?\s+for\s+the\s+(?:yeas|noes)", re.IGNORECASE)
QUESTION = re.compile(
    r"\b(?:que[sſf]tion(?:\W+being)?\W+put|motion\W+(?:was\W+)?made)\b", re.IGNORECASE
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS journal_page(volume INTEGER,leaf INTEGER,ocr TEXT NOT NULL,source_url TEXT NOT NULL,PRIMARY KEY(volume,leaf)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS journal_division(division_id TEXT PRIMARY KEY,volume INTEGER,leaf INTEGER,offset INTEGER,ocr_excerpt TEXT);
CREATE TABLE IF NOT EXISTS journal_teller(division_id TEXT,position TEXT,printed_name TEXT,member_id TEXT,PRIMARY KEY(division_id,position,printed_name)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS journal_version(volume INTEGER PRIMARY KEY,digest TEXT NOT NULL,index_hash TEXT NOT NULL);
"""


def pages(path: Path):
    for _, page in ET.iterparse(path, events=("end",)):
        if page.tag == "OBJECT":
            yield "\n".join(
                " ".join(w.text or "" for w in line.findall("WORD"))
                for line in page.findall(".//LINE")
            )
            page.clear()


def markers(text: str) -> list[int]:
    primary = list(DIVIDED.finditer(text))
    starts = [m.start() for m in primary]
    for other in FORTH.finditer(text):
        if not any(0 <= other.start() - m.end() < 180 for m in primary):
            starts.append(other.start())
    if not starts and (tellers := TELLERS.search(text)):
        starts.append(tellers.start())
    return sorted(starts)


def question(text: str) -> str:
    matches = list(QUESTION.finditer(text))
    passage = text[matches[-1].start() :] if matches else text[-450:]
    passage = re.sub(r"(?<=\w)-\s*\n\s*(?=[a-z])", "", passage)
    return " ".join(passage.split()).rstrip(",;: '’|")


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    import hashlib

    db.executescript(SCHEMA)
    with INDEX.open() as f:
        annotations = {
            (int(r["volume"]), int(r["leaf"]), int(r["item"])): r
            for r in csv.DictReader(f, delimiter="\t")
        }
    index_hash = hashlib.sha256(INDEX.read_bytes()).hexdigest()
    roster = None
    for volume, years in JOURNALS.items():
        book = f"sim_great-britain-house-of-commons-journal_{years}_{volume}"
        base = f"https://archive.org/download/{book}/"
        xml = archive.fetch(base + book + "_djvu.xml")
        if db.execute(
            "SELECT 1 FROM journal_version WHERE volume=? AND digest=? AND index_hash=?",
            (volume, xml.stem, index_hash),
        ).fetchone():
            continue
        archive.fetch("https://archive.org/metadata/" + book)
        archive.fetch(base + book + "_djvu.txt")
        archive.fetch(base + book + "_scandata.xml")
        if roster is None:
            roster = Roster(db, archive)
        leaves = sorted({leaf for v, leaf, _ in annotations if v == volume})
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(
                pool.map(
                    archive.fetch, (f"{base}page/n{leaf}_w2600.jpg" for leaf in leaves)
                )
            )
        with db:
            prev = ""
            expected = {key for key in annotations if key[0] == volume}
            for leaf, page in enumerate(pages(xml)):
                url = f"https://archive.org/details/{book}/page/n{leaf}/mode/1up"
                db.execute(
                    "INSERT OR REPLACE INTO journal_page VALUES(?,?,?,?)",
                    (volume, leaf, page, url),
                )
                for index, offset in enumerate(markers(page), 1):
                    loc = (volume, leaf, index)
                    if loc not in expected:
                        raise ValueError(
                            f"New Journal division marking requires a sitting date: {loc}"
                        )
                    expected.remove(loc)
                    a = annotations[loc]
                    if not a["day"]:
                        continue  # An annotated continuation or duplicate scan.
                    raw = (prev[-600:] + " " + page[:offset])[-1300:]
                    motion = question(raw)
                    key = f"journal:{volume}:{leaf}:{index}"
                    title = a["subject"] or motion or "Commons Journal division"
                    db.execute(
                        "INSERT OR REPLACE INTO division VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                        (
                            key,
                            a["day"],
                            None,
                            title,
                            motion,
                            url,
                            "House of Commons Journal",
                            int(a["ayes"]) if a["ayes"] else None,
                            int(a["noes"]) if a["noes"] else None,
                        ),
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO journal_division VALUES(?,?,?,?,?)",
                        (key, volume, leaf, offset, raw + page[offset : offset + 580]),
                    )
                    db.execute("DELETE FROM ballot WHERE division_id=?", (key,))
                    db.execute("DELETE FROM journal_teller WHERE division_id=?", (key,))
                    for side, field in (
                        ("Aye teller", "aye_tellers"),
                        ("No teller", "no_tellers"),
                    ):
                        for name in a[field].split(";"):
                            person, party, seat = roster.resolve(a["day"], name)
                            db.execute(
                                "INSERT INTO journal_teller VALUES(?,?,?,?)",
                                (key, side, name, person),
                            )
                            if person:
                                db.execute(
                                    "INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,NULL)",
                                    (key, person, side, party, seat),
                                )
                prev = page
            if expected:
                raise ValueError(
                    f"Journal scan no longer contains annotated records: {sorted(expected)}"
                )
            db.execute(
                "INSERT OR REPLACE INTO journal_version VALUES(?,?,?)",
                (volume, xml.stem, index_hash),
            )
