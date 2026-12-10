"""Firth and Spirling's complete 1992–2005 Commons matrices, including independent roll evidence."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import datetime
from zipfile import ZipFile

from .historical_names import Roster
from .historical_store import Divisions
from .storage import Archive

BASE = "https://warwick.ac.uk/fac/sci/statistics/staff/academic-research/firth/software/tapir/"
SOURCE = "Firth–Spirling / tapiR"


def csv_file(z: ZipFile, name: str):
    return csv.reader(io.TextIOWrapper(z.open(name), encoding="latin1", newline=""))


def load(
    db: sqlite3.Connection, archive: Archive, divisions: Divisions, roster: Roster
) -> None:
    db.executescript("""CREATE TABLE IF NOT EXISTS tapir_roll(
        division_id TEXT NOT NULL,source_heading TEXT NOT NULL,printed_name TEXT NOT NULL,
        side TEXT NOT NULL,member_id TEXT,party_at_end TEXT,
        PRIMARY KEY(source_heading,printed_name,side)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS tapir_division ON tapir_roll(division_id);""")
    for years in ("9297", "9701", "0105"):
        url = f"{BASE}votes{years}.zip"
        path = archive.fetch(url)
        if db.execute(
            "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
            (url, path.stem),
        ).fetchone():
            continue
        with ZipFile(path) as z:
            topic_file = next((n for n in z.namelist() if "/Topics" in n), None)
            topics = dict(csv_file(z, topic_file)) if topic_file else {}
            votes_file = next(n for n in z.namelist() if f"Votes{years}.csv" in n)
            rows = csv_file(z, votes_file)
            headers = next(rows)[2:]
            metadata = []
            for heading in headers:
                number, stamp = heading.split(".")[:2]
                day = datetime.strptime(stamp, "%y%m%d").date().isoformat()
                num = str(int(number.removeprefix("div")))
                name = topics.get(heading) or f"Commons division {num}"
                existing = [r for r in divisions.days[day] if r[1] == num]
                key = existing[0][0] if len(existing) == 1 else "tapir:" + heading
                if key.startswith("tapir:"):
                    with db:
                        db.execute(
                            """INSERT OR IGNORE INTO division VALUES(?,?,?,?,NULL,?,?,NULL,NULL,NULL)""",
                            (key, day, num, name, BASE, SOURCE),
                        )
                    divisions.days[day].append((key, num, None, None, SOURCE))
                metadata.append((key, heading, day, num, name))
            # Columns are parliamentary session division numbers; cells include tellers as y/n.
            # Keep all original rows for reconciliation with Hansard, which distinguishes tellers.
            by_division = [[] for _ in headers]
            for row in rows:
                printed, party = row[:2]
                for i, v in enumerate(row[2:]):
                    if v in {"y", "n", "b", "yn", "ny"}:
                        side = {"y": "Aye", "n": "No"}.get(v, "Abstain")
                        by_division[i].append((printed.strip(), party, side))
            for (key, heading, day, num, name), mps in zip(
                metadata, by_division, strict=True
            ):
                original = []
                ballots = []
                for label, party, side in mps:
                    member, as_at_party, seat = roster.resolve(day, label)
                    original.append((key, heading, label, side, member, party))
                    if key.startswith("tapir:") and member:
                        ballots.append((key, member, side, as_at_party, seat, None))
                with db:
                    db.executemany(
                        "INSERT OR IGNORE INTO tapir_roll VALUES(?,?,?,?,?,?)", original
                    )
                    db.executemany(
                        "INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,?)", ballots
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO historical_evidence VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                        (key, url, heading, day, num, name, None),
                    )
            print(
                f"Firth–Spirling {years}: {len(metadata)} Commons divisions", flush=True
            )
        with db:
            db.execute(
                "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
                (url, path.stem),
            )
