"""Commons division lists and the parliamentary member identifier crosswalk."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from .service_periods import intervals
from .storage import Archive, now

PEOPLE = (
    "https://raw.githubusercontent.com/mysociety/parlparse/master/members/people.json"
)
VOTES = "https://commonsvotes-api.parliament.uk/data"
SIDES = {
    "Ayes": "Aye",
    "Noes": "No",
    "AyeTellers": "Aye teller",
    "NoTellers": "No teller",
    "NoVoteRecorded": "No vote recorded",
}


def members(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    data = json.loads(archive.fetch(PEOPLE, refresh=daily).read_bytes())
    posts = {
        p["id"]: p["area"]["name"]
        for p in data["posts"]
        if p.get("organization_id") == "house-of-commons" and "area" in p
    }
    orgs = {o["id"]: o.get("name", o["id"]) for o in data["organizations"]}
    roles = [
        m
        for m in data["memberships"]
        if m.get("post_id") in posts and m.get("person_id")
    ]
    relevant = {m["person_id"] for m in roles}
    aliases: dict[str, str] = {}
    names = []
    alternate_names = []
    redirects = {}
    for p in data["persons"]:
        if p.get("redirect"):
            redirects[p["id"]] = p["redirect"]
        if p["id"] not in relevant:
            continue
        pw = "pw:" + p["id"].rsplit("/", 1)[-1]
        mnis = next(
            (
                i["identifier"]
                for i in p.get("identifiers", [])
                if i["scheme"] == "datadotparl_id"
            ),
            None,
        )
        canonical = f"mnis:{mnis}" if mnis else pw
        aliases[p["id"]] = canonical
        labels = [
            n for n in p.get("other_names", []) if n.get("note") == "Main"
        ] or p.get("other_names", [])

        def full_name(n: dict) -> str:
            surname = n.get("family_name") or n.get("lordname")
            if surname:
                return " ".join(filter(None, (n.get("given_name"), surname)))
            return n.get("name") or n.get("lordofname") or ""

        if labels:
            ordered = sorted(
                labels,
                key=lambda n: (bool(n.get("family_name")), n.get("start_date", "")),
                reverse=True,
            )
            label = next((full_name(n) for n in ordered if full_name(n)), "")
            if label:
                names.append((canonical, label))
        for n in p.get("other_names", []):
            if label := full_name(n):
                alternate_names.append((canonical, label))
    for old, new in redirects.items():
        if new in aliases:
            aliases[old] = aliases[new]
    with db:
        db.executemany(
            "INSERT INTO member VALUES(?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",
            names,
        )
        db.executemany("INSERT OR IGNORE INTO member_name VALUES(?,?)", alternate_names)
        db.executemany(
            "INSERT OR REPLACE INTO member_alias VALUES(?,?)",
            (("pw:" + key.rsplit("/", 1)[-1], val) for key, val in aliases.items()),
        )
        # Replace the roster atomically, including ended/corrected terms.
        db.execute("DELETE FROM member_term")
        db.execute("DELETE FROM member_service_period")
        db.executemany(
            "INSERT INTO member_service_period VALUES(?,?,?)", intervals(roles, aliases)
        )
        db.executemany(
            "INSERT OR REPLACE INTO member_term VALUES(?,?,?,?,?)",
            (
                (
                    aliases[m["person_id"]],
                    m.get("start_date"),
                    m.get("end_date"),
                    orgs.get(m.get("on_behalf_of_id")),
                    posts[m["post_id"]],
                )
                for m in roles
                if m["person_id"] in aliases
            ),
        )


def save_vote(db: sqlite3.Connection, vote: dict[str, Any]) -> None:
    key = f"commons:{vote['DivisionId']}"
    url = f"https://votes.parliament.uk/votes/commons/division/{vote['DivisionId']}"
    db.execute(
        """INSERT INTO division VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
        held_on=excluded.held_on,number=excluded.number,title=excluded.title,
        motion=COALESCE(NULLIF(excluded.motion,''),division.motion),official_ayes=excluded.official_ayes,
        official_noes=excluded.official_noes,updated=excluded.updated""",
        (
            key,
            vote["Date"][:10],
            str(vote["Number"]),
            vote["Title"],
            vote.get("FriendlyDescription"),
            url,
            "Commons Votes API",
            vote["AyeCount"],
            vote["NoCount"],
            vote.get("PublicationUpdated"),
        ),
    )
    db.execute("DELETE FROM ballot WHERE division_id=?", (key,))
    rows = []
    people = []
    for field, position in SIDES.items():
        for mp in vote.get(field) or []:
            person = f"mnis:{mp['MemberId']}"
            people.append((person, mp["Name"]))
            rows.append(
                (
                    key,
                    person,
                    position,
                    mp.get("Party"),
                    mp.get("MemberFrom"),
                    mp.get("ProxyName"),
                )
            )
    db.executemany("INSERT OR IGNORE INTO member VALUES(?,?)", people)
    db.executemany("INSERT OR IGNORE INTO ballot VALUES(?,?,?,?,?,?)", rows)


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    # Fix pagination to completed and current calendar years. Recheck every index for corrections.
    years = range(2016, date.today().year + 1)

    def index(year: int) -> list[dict]:
        query = f"queryParameters.startDate={year}-01-01&queryParameters.endDate={year}-12-31"
        total = int(
            archive.fetch(
                f"{VOTES}/divisions.json/searchTotalResults?{query}", refresh=True
            ).read_text()
        )
        results = []
        for skip in range(0, total, 25):
            page = archive.fetch(
                f"{VOTES}/divisions.json/search?{query}&queryParameters.take=25&queryParameters.skip={skip}",
                refresh=True,
            )
            results.extend(json.loads(page.read_bytes()))
        if len({row["DivisionId"] for row in results}) != total:
            raise ValueError(
                f"Commons {year}: index changed during pagination, retry the import"
            )
        return results

    with ThreadPoolExecutor(max_workers=4) as pool:
        summaries = [row for group in pool.map(index, years) for row in group]
    old = dict(
        db.execute("SELECT id,updated FROM division WHERE source='Commons Votes API'")
    )
    changed = [
        s
        for s in summaries
        if old.get(f"commons:{s['DivisionId']}", "missing")
        != s.get("PublicationUpdated")
    ]

    def detail(row: dict) -> dict:
        url = f"{VOTES}/division/{row['DivisionId']}.json"
        return json.loads(
            archive.fetch(
                url, refresh=f"commons:{row['DivisionId']}" in old
            ).read_bytes()
        )

    print(
        f"Commons index: {len(summaries)} divisions, {len(changed)} to load", flush=True
    )
    with ThreadPoolExecutor(max_workers=6) as pool:
        for start in range(0, len(changed), 24):
            votes = list(pool.map(detail, changed[start : start + 24]))
            with db:
                for vote in votes:
                    save_vote(db, vote)
            if start % 240 == 0:
                print(
                    f"Commons detail: {start + len(votes)}/{len(changed)}", flush=True
                )
    # Keep a disappeared division and its rolls available with their source status.
    listed = {f"commons:{row['DivisionId']}" for row in summaries}
    withdrawn = {
        r[0]
        for r in db.execute(
            "SELECT division_id FROM commons_withdrawal WHERE restored_at IS NULL"
        )
    }
    checked = now()
    with db:
        db.executemany(
            "INSERT INTO commons_withdrawal VALUES(?,?,NULL)",
            ((key, checked) for key in old.keys() - listed - withdrawn),
        )
        db.executemany(
            "UPDATE commons_withdrawal SET restored_at=? WHERE division_id=? AND restored_at IS NULL",
            ((checked, key) for key in listed & withdrawn),
        )
