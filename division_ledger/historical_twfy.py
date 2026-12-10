"""The Public Whip / TheyWorkForYou division lists, cross-referenced to Commons Votes."""

from __future__ import annotations

import html
import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing
from datetime import date
from itertools import groupby
from typing import Any

import duckdb

from .commons import PEOPLE
from .storage import Archive

FEED = "https://www.theyworkforyou.com/pwdata/votes/"
SOURCE = "TheyWorkForYou / Public Whip"
POSITIONS = {
    "aye": "Aye",
    "no": "No",
    "both": "Abstain",
    "tellaye": "Aye teller",
    "tellno": "No teller",
    "absent": "No vote recorded",
}


def as_num(identifier: str) -> int:
    return int(identifier.rsplit("/", 1)[-1])


def _roster(db: sqlite3.Connection, archive: Archive):
    data = json.loads(archive.fetch(PEOPLE).read_bytes())
    aliases = dict(db.execute("SELECT alias_id,member_id FROM member_alias"))
    posts = {
        p["id"]: p["area"]["name"]
        for p in data["posts"]
        if p.get("organization_id") == "house-of-commons" and "area" in p
    }
    orgs = {o["id"]: o.get("name", o["id"]) for o in data["organizations"]}
    roles = {
        as_num(m["id"]): (orgs.get(m.get("on_behalf_of_id")), posts[m["post_id"]])
        for m in data["memberships"]
        if m.get("post_id") in posts
    }
    return aliases, roles


def _rows(cursor: duckdb.DuckDBPyConnection) -> Iterator[tuple[Any, ...]]:
    while batch := cursor.fetchmany(50000):
        yield from batch


def _canonical(db: sqlite3.Connection, data: duckdb.DuckDBPyConnection, votes, items):
    official = {}
    by_number = defaultdict(list)
    for day, num, key, ayes, noes in db.execute(
        "SELECT held_on,number,id,official_ayes,official_noes FROM division WHERE source='Commons Votes API'"
    ):
        official[day, num] = key
        by_number[num].append((date.fromisoformat(day), key, ayes, noes))
    aliases = dict(db.execute("SELECT alias_id,member_id FROM member_alias"))
    result = {}
    for src, day, num, _, _, title, _, _, ayes, noes, _ in items:
        if (day, num) in official:
            result[src] = (official[day, num], "same sitting date and division number")
            continue
        near = [
            row
            for row in by_number[num]
            if abs((date.fromisoformat(day) - row[0]).days) <= 7
        ]
        key, method = "publicwhip:" + src, "independent source record"
        if len(near) == 1:
            official_day, other, other_ayes, other_noes = near[0]
            explicit = re.search(
                r"\bUnpublished Divisions\b.*?\((\d{1,2} [A-Za-z]+ \d{4})\)",
                title or "",
                re.IGNORECASE,
            )
            if (ayes, noes) == (other_ayes, other_noes):
                key, method = (
                    other,
                    "number and both published totals agree within seven days",
                )
            elif (
                explicit
                and explicit[1].casefold()
                == official_day.strftime("%-d %B %Y").casefold()
            ):
                key, method = (
                    other,
                    "number and sitting date printed in the Public Whip title",
                )
            else:
                their_roll = {
                    (aliases.get(f"pw:{person}", f"pw:{person}"), POSITIONS[ballot])
                    for person, ballot in data.execute(
                        "SELECT person_id,vote FROM read_parquet(?) WHERE division_id=? AND vote IN ('aye','no')",
                        [str(votes), src],
                    ).fetchall()
                }
                official_roll = set(
                    db.execute(
                        "SELECT member_id,position FROM ballot WHERE division_id=? AND position IN ('Aye','No')",
                        (other,),
                    )
                )
                if len(their_roll) >= 10 and their_roll == official_roll:
                    key, method = (
                        other,
                        "number and identical named Aye/No voters within seven days",
                    )
        result[src] = (key, method)
    return result


def load(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    divisions = archive.fetch(FEED + "divisions.parquet", refresh=daily)
    votes = archive.fetch(FEED + "votes.parquet", refresh=daily)
    stamp = f"v2:{divisions.stem}:{votes.stem}"
    db.execute("""CREATE TABLE IF NOT EXISTS historical_alignment(source_division_id TEXT PRIMARY KEY,
        division_id TEXT NOT NULL,method TEXT NOT NULL,source_title TEXT,source_ayes INTEGER,source_noes INTEGER)""")
    old = dict(db.execute("SELECT source_division_id, division_id FROM historical_gid"))
    already = db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?", (FEED, stamp)
    ).fetchone()
    with closing(duckdb.connect()) as data:
        items = data.execute(
            """SELECT division_id,division_date::VARCHAR,division_number::VARCHAR,
          source_gid,debate_gid,division_title,yes_text,no_text,yes_total,no_total,lastupdate::VARCHAR
          FROM read_parquet(?) WHERE chamber='commons' AND language='en' ORDER BY division_date,division_number""",
            [str(divisions)],
        ).fetchall()
        alignment = _canonical(db, data, votes, items)
        canonical = {src: key for src, (key, _) in alignment.items()}
        if already and old == canonical:
            return
        importing = set()
        with db:
            for (
                src,
                day,
                num,
                gid,
                debate,
                title,
                yes,
                no,
                ayes,
                noes,
                updated,
            ) in items:
                key = canonical[src]
                title = html.unescape(title or "")
                db.execute(
                    "INSERT OR REPLACE INTO historical_alignment VALUES(?,?,?,?,?,?)",
                    (src, key, alignment[src][1], title, ayes, noes),
                )
                if key != old.get(src) and old.get(src, "").startswith("publicwhip:"):
                    previous = old[src]
                    db.execute("DELETE FROM ballot WHERE division_id=?", (previous,))
                    db.execute(
                        "DELETE FROM division_sic WHERE division_id=?", (previous,)
                    )
                    db.execute(
                        "DELETE FROM sic_review WHERE division_id=?", (previous,)
                    )
                    db.execute("DELETE FROM division WHERE id=?", (previous,))
                if key.startswith("publicwhip:"):
                    importing.add(src)
                    motion = "\n".join(
                        f"{name} {value}"
                        for name, value in (("Aye:", yes), ("No:", no))
                        if value
                    )
                    link = f"https://votes.theyworkforyou.com/decisions/division/commons/{day}/{num}"
                    db.execute(
                        """INSERT INTO division VALUES(?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET title=excluded.title,updated=excluded.updated,
                        official_ayes=excluded.official_ayes,official_noes=excluded.official_noes,
                        motion=COALESCE(NULLIF(excluded.motion,''),division.motion)""",
                        (
                            key,
                            day,
                            num,
                            title or f"Commons division {num}",
                            motion,
                            link,
                            SOURCE,
                            ayes,
                            noes,
                            updated,
                        ),
                    )
                db.execute(
                    "INSERT OR REPLACE INTO historical_gid VALUES(?,?,?,?,?,?)",
                    (key, src, gid, debate, day, num),
                )
        if importing:
            aliases, roles = _roster(db, archive)
            data.execute("CREATE TEMP TABLE wanted(id VARCHAR)")
            data.executemany(
                "INSERT INTO wanted VALUES(?)", [(src,) for src in importing]
            )
            records = data.execute(
                """SELECT v.division_id,person_id,membership_id,vote,proxy
                FROM read_parquet(?) v JOIN wanted ON wanted.id=v.division_id ORDER BY v.division_id""",
                [str(votes)],
            )
            for src, group in groupby(_rows(records), key=lambda row: row[0]):
                key = canonical[src]
                positions = []
                for _, person, membership, ballot, proxy in group:
                    if ballot not in POSITIONS or person is None:
                        continue
                    member = aliases.get(f"pw:{person}", f"pw:{person}")
                    party, seat = roles.get(membership, (None, None))
                    proxy_id = (
                        aliases.get(f"pw:{int(proxy)}", f"pw:{int(proxy)}")
                        if proxy is not None
                        else None
                    )
                    positions.append(
                        (key, member, POSITIONS[ballot], party, seat, proxy_id)
                    )
                with db:
                    db.execute("DELETE FROM ballot WHERE division_id=?", (key,))
                    db.executemany(
                        "INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,?)", positions
                    )
        with db:
            db.execute(
                "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
                (FEED, stamp),
            )
