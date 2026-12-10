"""History of Parliament Trust Division Lists and the Eggers–Spirling roll-call matrices."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from collections import defaultdict
from zipfile import ZipFile

from .historical_archive import totals
from .historical_names import Roster
from .storage import Archive

URL = "https://andy.egge.rs/data/csv_archive_20150612.zip"
LANDING = "https://andy.egge.rs/eggers_spirling_database.html"
SOURCE = "History of Parliament Trust / Eggers–Spirling"
PARTIES = {
    "C": "Conservative",
    "L": "Liberal",
    "Lab": "Labour",
    "LU": "Liberal Unionist",
    "HR": "Home Rule",
}


def reader(z: ZipFile, name: str):
    return csv.DictReader(
        io.TextIOWrapper(
            z.open("csv_archive/" + name),
            encoding="utf-8-sig",
            errors="replace",
            newline="",
        )
    )


def _title(motion: str, num: str) -> str:
    cut = re.search(
        r",\s*(?:Motion made|Order (?:read|for)|Question (?:put|proposed)|Amendment proposed|considered in|moved,)",
        motion,
        re.IGNORECASE,
    )
    text = motion[: cut.start()] if cut and cut.start() > 5 else motion
    return (text.strip(' ,".')[:240] or f"Commons division {num}").strip()


def _summary(
    db: sqlite3.Connection, ident: str, day: str, num: str, motion: str
) -> None:
    title = _title(motion, num)
    aye, no = totals(motion)
    key = "eggers:" + ident
    db.execute(
        """INSERT INTO division VALUES(?,?,?,?,?,?,?,?,?,NULL)
        ON CONFLICT(id) DO UPDATE SET motion=excluded.motion,official_ayes=excluded.official_ayes,
        official_noes=excluded.official_noes""",
        (key, day, num or None, title, motion, LANDING, SOURCE, aye, no),
    )
    db.execute(
        "INSERT OR REPLACE INTO historical_evidence VALUES(?,?,?,?,?,?,?,?,?)",
        (key, URL, ident, day, num or None, title, motion, aye, no),
    )


def load(db: sqlite3.Connection, archive: Archive, roster: Roster) -> None:
    file = archive.fetch(URL)
    stamp = file.stem + ":v2"
    if db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?", (URL, stamp)
    ).fetchone():
        return
    all_keys = set()
    with ZipFile(file) as z:
        seats = {
            r["constituency_id"]: r["name"] for r in reader(z, "constituencies.csv")
        }
        services: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        for s in reader(z, "services.csv"):
            if s["constituency_id"] in seats:
                services[s["member_id"]].append(
                    (
                        s["start_date"],
                        s["end_date"] or "9999",
                        seats[s["constituency_id"]],
                    )
                )
        alias = dict(
            db.execute(
                "SELECT alias_id,member_id FROM member_alias WHERE alias_id LIKE 'eggers:%'"
            )
        )
        for parliament in range(12, 30):
            sub = URL + f"#parliament-{parliament}"
            summaries = {
                d["id"]: d
                for d in reader(
                    z, f"divisions_by_parliament/divisions_parliament_{parliament}.csv"
                )
            }
            all_keys.update(summaries)
            if db.execute(
                "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
                (sub, stamp),
            ).fetchone():
                continue
            with db:
                for ident, d in summaries.items():
                    _summary(db, ident, d["date"], d["number"], d["text"])
            by_division: dict[str, list[tuple]] = defaultdict(list)
            names = {}
            for mp in reader(
                z, f"divisions_by_parliament/votes_parliament_{parliament}.csv"
            ):
                eid = mp["mp.id"]
                votes = [
                    (key[1:], item)
                    for key, item in mp.items()
                    if key.startswith("d")
                    and item in {"1", "0"}
                    and key[1:] in summaries
                ]
                if not votes:
                    continue
                day = summaries[votes[0][0]]["date"]
                source_id = "eggers:member:" + eid
                services_here = services[eid]
                label = mp["mp.sname"] + ", " + mp["mp.fname"]
                area = next(
                    (seat for start, end, seat in services_here if start <= day <= end),
                    None,
                )
                if area:
                    label += " (" + area + ")"
                person, _, _ = roster.resolve(day, label)
                person = alias.get(source_id) or person or source_id
                alias[source_id] = person
                names[person] = mp["mp.name"] or label
                start_party, end_party = mp["mp.party_at_start"], mp["mp.party_at_end"]
                observed_party = (
                    PARTIES.get(start_party, start_party)
                    if start_party == end_party and start_party
                    else None
                )
                for division, side in votes:
                    date = summaries[division]["date"]
                    seat = next(
                        (
                            area
                            for start, end, area in services_here
                            if start <= date <= end
                        ),
                        None,
                    )
                    by_division[division].append(
                        (
                            "eggers:" + division,
                            person,
                            "Aye" if side == "1" else "No",
                            observed_party,
                            seat,
                            None,
                        )
                    )
            with db:
                db.executemany(
                    "INSERT OR IGNORE INTO member VALUES(?,?)", names.items()
                )
                db.executemany(
                    "INSERT OR REPLACE INTO member_alias VALUES(?,?)", alias.items()
                )
            batch = []
            for division, rows in by_division.items():
                batch.extend(rows)
                if len(batch) >= 20000:
                    with db:
                        db.executemany(
                            "INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,?)", batch
                        )
                    batch.clear()
            with db:
                db.executemany(
                    "INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,?)", batch
                )
                db.execute(
                    "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
                    (sub, stamp),
                )
            print(
                f"Eggers–Spirling parliament {parliament}: {len(summaries)} divisions",
                flush=True,
            )

        # In the raw files there are extra selections from Cromwell after the Trust's last parliament.
        # Earlier secondary transcriptions duplicate the main series and are preserved in the raw archive.
        extra = {}
        for d in reader(z, "raw_votes_and_divisions/divisions.csv"):
            if d["date"] <= "1910-11-23" or d["division_id"] in all_keys:
                continue
            num = d["number"] or d["cromwell_id"].partition("_")[2]
            extra[d["division_id"]] = (d["date"], num, d["text"])
        with db:
            for ident, (day, num, motion) in extra.items():
                _summary(db, ident, day, num, motion)
        published_names = {r["member.id"]: r["mp.name"] for r in reader(z, "mps.csv")}
        meta_cache = {}
        updates = []
        for v in reader(z, "raw_votes_and_divisions/votes.csv"):
            division = v["division_id"]
            supplemental = division in extra
            if division not in all_keys and not supplemental:
                continue
            is_teller = v["teller"] == "true"
            if not (supplemental or is_teller):
                continue
            position = {"AYE": "Aye", "NO": "No", "A": "Aye", "N": "No"}.get(
                v["position"]
            )
            if not position:
                continue
            if v["member_id"]:
                eid = v["member_id"]
                source_id = "eggers:member:" + eid
                person = alias.get(source_id, source_id)
                meta_cache[person] = published_names.get(eid) or v["voter"] or source_id
                updates.append(("eggers:" + division, person, position, is_teller))
            if len(updates) >= 5000:
                _supplement(db, updates, meta_cache)
                updates.clear()
                meta_cache.clear()
        _supplement(db, updates, meta_cache)
    with db:
        db.execute(
            "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)", (URL, stamp)
        )


def _supplement(
    db: sqlite3.Connection, rows: list[tuple], names: dict[str, str]
) -> None:
    with db:
        db.executemany("INSERT OR IGNORE INTO member VALUES(?,?)", names.items())
        for division, person, side, teller in rows:
            if teller:
                prior = db.execute(
                    "SELECT party,constituency FROM ballot WHERE division_id=? AND member_id=? AND position=?",
                    (division, person, side),
                ).fetchone() or (None, None)
                db.execute(
                    "DELETE FROM ballot WHERE division_id=? AND member_id=? AND position=?",
                    (division, person, side),
                )
                db.execute(
                    "INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,NULL)",
                    (division, person, side + " teller", *prior),
                )
            else:
                db.execute(
                    "INSERT OR IGNORE INTO ballot VALUES(?,?,?,NULL,NULL,NULL)",
                    (division, person, side),
                )


def reconcile_duplicates(db: sqlite3.Connection) -> int:
    """The Trust transcribes a short run of December 1900 divisions twice.

    Compare the full question, date, number, both totals and individual recorded
    choices. Same-number divisions with different evidence remain distinct.
    """
    db.execute("""CREATE TABLE IF NOT EXISTS historical_division_alias(
        alias_id TEXT PRIMARY KEY,division_id TEXT NOT NULL,method TEXT NOT NULL)""")
    groups = db.execute(
        """SELECT group_concat(id) FROM division WHERE source=? AND number IS NOT NULL
        AND official_ayes IS NOT NULL AND official_noes IS NOT NULL
        GROUP BY held_on,number,motion,official_ayes,official_noes HAVING COUNT(*)>1""",
        (SOURCE,),
    ).fetchall()
    removed = 0
    with db:
        for (group,) in groups:
            ids = sorted(group.split(","))
            key = ids[0]

            def choices(division_id: str):
                return {
                    (name, side.removesuffix(" teller"))
                    for name, side in db.execute(
                        "SELECT member_id,position FROM ballot WHERE division_id=?",
                        (division_id,),
                    )
                }

            proof = choices(key)
            if not proof:
                continue
            for other in ids[1:]:
                if choices(other) != proof:
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO historical_division_alias VALUES(?,?,?)",
                    (
                        other,
                        key,
                        "matching original question, tally, sitting, division number and all recorded ballots",
                    ),
                )
                db.execute(
                    "UPDATE historical_evidence SET division_id=? WHERE division_id=?",
                    (key, other),
                )
                index = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='historical_index'"
                ).fetchone()
                if index:
                    db.execute(
                        "UPDATE historical_index SET division_id=? WHERE division_id=?",
                        (key, other),
                    )
                for table in ("ballot", "division_sic", "sic_review"):
                    db.execute(f"DELETE FROM {table} WHERE division_id=?", (other,))
                db.execute("DELETE FROM division WHERE id=?", (other,))
                removed += 1
    return removed


def source_rows(db: sqlite3.Connection, archive: Archive) -> None:
    """Keep the original codings, spellings and duplicate scholarly transcriptions queryable."""
    path = archive.fetch(URL)
    base = URL + "#raw-tables"
    db.executescript("""
        CREATE TABLE IF NOT EXISTS eggers_raw_division(
            row_no INTEGER PRIMARY KEY, division_id INTEGER, text TEXT, date TEXT, cromwell_id TEXT,
            estimated_date TEXT, aydelotte_id TEXT, division_list_page TEXT, date_text TEXT,
            hpt_filename TEXT,number TEXT);
        CREATE TABLE IF NOT EXISTS eggers_raw_vote(
            row_no INTEGER PRIMARY KEY, vote_id INTEGER, member_id INTEGER, division_id INTEGER,
            code TEXT,position TEXT,voter TEXT,teller TEXT);
    """)
    if db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
        (base, path.stem),
    ).fetchone():
        return
    with ZipFile(path) as z:
        from itertools import batched

        for filename, table, cols in (
            ("divisions", "eggers_raw_division", 10),
            ("votes", "eggers_raw_vote", 7),
        ):
            raw = io.TextIOWrapper(
                z.open(f"csv_archive/raw_votes_and_divisions/{filename}.csv"),
                encoding="utf-8-sig",
                errors="replace",
                newline="",
            )
            with raw:
                rows = csv.reader(raw)
                next(rows)
                statement = (
                    f"INSERT OR REPLACE INTO {table} VALUES("
                    + ",".join("?" for _ in range(cols + 1))
                    + ")"
                )
                ordinal = 0
                for group in batched(rows, 25000):
                    with db:
                        db.executemany(
                            statement,
                            ((i, *r) for i, r in enumerate(group, ordinal + 1)),
                        )
                    ordinal += len(group)
                with db:
                    db.execute(f"DELETE FROM {table} WHERE row_no>?", (ordinal,))
    with db:
        db.execute(
            "CREATE INDEX IF NOT EXISTS eggers_raw_vote_division ON eggers_raw_vote(division_id)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS eggers_raw_division_key ON eggers_raw_division(division_id)"
        )
        db.execute(
            "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
            (base, path.stem),
        )
