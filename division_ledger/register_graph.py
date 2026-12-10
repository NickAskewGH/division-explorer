"""Register edition observations and donations grouped by their receipt month."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter

from .declaration_display import source_fields


def category_group(label: str) -> str:
    text = " ".join(label.casefold().split())
    for pattern, group in (
        ("family.*lobby", "Family members in lobbying"),
        ("family.*employ", "Family employment"),
        ("directorship", "Directorships"),
        ("shareholding", "Shareholdings"),
        ("land|propert", "Land and property"),
        ("visit", "Overseas visits"),
        ("gift|hospitality|overseas benefit", "Gifts and hospitality"),
        ("sponsor|donation|support", "Donations and support"),
        ("loan", "Loans and controlled transactions"),
        ("employment|earnings|profession", "Employment and earnings"),
        ("client", "Clients"),
        ("miscellaneous", "Miscellaneous"),
    ):
        if re.search(pattern, text):
            return group
    return label.strip() or "Category unrecorded"


# Historic XML includes administrative and nil statements among the member's entries.
KIND = """CASE
    WHEN lower(trim(description,' .')) IN ('nil','nil return','none','no registrable interests',
        'no registrable interests to declare','nil to declare') THEN 'nil'
    WHEN lower(description) LIKE '%has not taken%seat%' OR lower(trim(description,' .')) IN
        ('no return received','no return','awaiting return') THEN 'unavailable'
    ELSE 'entry' END"""


def timeline(
    db: sqlite3.Connection, aliases: dict[str, str], start: str, end: str
) -> dict:
    if (
        not aliases
        or not db.execute("SELECT 1 FROM register_edition LIMIT 1").fetchone()
    ):
        return {"editions": [], "categories": []}
    keys = list(aliases)
    marks = ",".join("?" for _ in keys)
    editions = {}
    for edition, day, url, partial in db.execute(
        """
        SELECT r.id,r.published_on,r.source_url,
          EXISTS (SELECT 1 FROM register_archived_chapter c WHERE c.edition_id=r.id AND c.status<>'acquired')
          OR (NOT EXISTS (SELECT 1 FROM register_import i WHERE i.edition_id=r.id)
              AND EXISTS (SELECT 1 FROM register_supplement s WHERE s.edition_id=r.id))
        FROM register_edition r WHERE r.published_on BETWEEN ? AND ? ORDER BY r.published_on,r.id""",
        (start, end),
    ):
        editions[edition] = {
            "id": edition,
            "day": day,
            "url": url,
            "partial": bool(partial),
            "members": {},
        }

    # Only a listed entry or explicit nil return establishes a count for that member.
    for edition, member in db.execute(
        f"""
        SELECT n.edition_id,n.member_id FROM register_nil_return n JOIN register_edition r ON r.id=n.edition_id
        WHERE r.published_on BETWEEN ? AND ? AND n.member_id IN ({marks})""",
        [start, end, *keys],
    ):
        editions[edition]["members"][aliases[member]] = {
            "counts": Counter(),
            "nil": True,
        }
    categories = set()
    groups = {}
    for edition, member, raw, kind, total, value, valued, annual, rates in db.execute(
        f"""
        SELECT o.edition_id,o.member_id,o.category,{KIND} AS kind,count(*),
               sum(v.amount_pence),count(v.amount_pence),sum(v.annual_pence),count(v.annual_pence)
        FROM register_observations o JOIN register_edition r ON r.id=o.edition_id
        LEFT JOIN register_entry_value v USING(edition_id,interest_id)
        WHERE o.member_id IN ({marks}) AND r.published_on BETWEEN ? AND ?
        GROUP BY o.edition_id,o.member_id,o.category,kind""",
        [*keys, start, end],
    ):
        if kind == "unavailable":
            continue
        record = editions[edition]["members"].setdefault(
            aliases[member], {"counts": Counter(), "nil": False}
        )
        if kind == "nil":
            record["nil"] = True
        else:
            if raw not in groups:
                groups[raw] = category_group(raw)
            group = groups[raw]
            record["counts"][group] += total
            for label, amount in (
                ("amounts", value),
                ("valued", valued),
                ("annual", annual),
                ("rates", rates),
            ):
                if amount is not None and (label in {"amounts", "annual"} or amount):
                    record.setdefault(label, Counter())[group] += amount
            categories.add(group)
    return {"editions": list(editions.values()), "categories": sorted(categories)}


def entries(
    db: sqlite3.Connection, aliases: dict[str, str], edition: str, category: str
) -> list[dict]:
    if not aliases:
        return []
    keys = list(aliases)
    marks = ",".join("?" for _ in keys)
    rows = db.execute(
        f"""SELECT o.interest_id,o.member_id,o.category,o.description,o.source_url,e.raw_json,
                   v.amount_pence,v.annual_pence,v.basis
        FROM register_observations o JOIN register_entry e USING(edition_id,interest_id)
        LEFT JOIN register_entry_value v USING(edition_id,interest_id)
        WHERE o.edition_id=? AND o.member_id IN ({marks}) AND ({KIND})='entry'
        ORDER BY o.category,o.description,o.interest_id""",
        [edition, *keys],
    )
    return [
        {
            "id": record_id,
            "member_id": aliases[mid],
            "category": label,
            "description": description,
            "url": url,
            "fields": source_fields(description, raw),
            "amount_pence": amount,
            "annual_pence": annual,
            "value_basis": basis,
        }
        for record_id, mid, label, description, url, raw, amount, annual, basis in rows
        if not category or category_group(label) == category
    ]


def receipt_months(events: list[dict], start: str, end: str) -> dict:
    months = {}
    undated = unvalued = 0
    undated_pence = None
    # The donation timeline supplies canonical records, newest receipt first.
    for event in reversed(events):
        day, amount = event["day"], event["amount_pence"]
        if day is None:
            undated += 1
            if amount is not None:
                undated_pence = (undated_pence or 0) + amount
            continue
        if not start <= day <= end:
            continue
        if amount is None:
            unvalued += 1
            continue
        members = months.setdefault(day[:7], {})
        point = members.setdefault(
            event["member_id"], {"amount_pence": 0, "entries": []}
        )
        point["amount_pence"] += amount
        point["entries"].append(
            {
                "id": event["id"],
                "donor": event["donor"],
                "received": day,
                "registered": event["declared"],
                "amount_pence": amount,
                "url": event["url"],
            }
        )
    return {
        "months": [
            {"id": month, "members": members} for month, members in months.items()
        ],
        "undated": undated,
        "undated_pence": undated_pence,
        "unvalued": unvalued,
    }
