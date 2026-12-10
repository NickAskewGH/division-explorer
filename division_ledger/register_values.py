"""Index fixed sterling values and annual pay rates for each register edition."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from decimal import Decimal
from functools import lru_cache

from .interests import amount_in_pence
from .storage import Archive

VERSION = "edition-values-v2"
GBP = re.compile(
    r"(?P<sign>[−-]?)£\s*(?P<number>-?\d[\d,]*(?:\.\d+)?)(?:\s*(?P<scale>million|billion|thousand)\b|(?P<short>[km])\b)?",
    re.IGNORECASE,
)
BOUND = re.compile(
    r"(?:more than|less than|in excess of|exceed(?:ed|s|ing)?|at least|up to|above|under|over|minimum|maximum|between)\s*[:(]?\s*$",
    re.IGNORECASE,
)
NUMBER = re.compile(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?$")
BAND = re.compile(r"£\s*[\d,.]+\s*(?:[-–—]|to)\s*£?\s*\d", re.IGNORECASE)
PERIOD = re.compile(
    r"(?:(?:per\s+|an?\s+|each\s+|every\s+|/\s*)(year|annum|month|week|quarter|fortnight|day|hour)\b|(annually|yearly|monthly|weekly|quarterly|fortnightly|daily|hourly|p\.?a\.?|pcm)(?!\w))",
    re.IGNORECASE,
)
BEFORE_RATE = re.compile(
    r"\b(annual|yearly|monthly|weekly|quarterly|fortnightly|daily|hourly)\s+(?:salary|fee|remuneration|payments?|rate)\s*(?:of|is|at|:)?\s*$",
    re.IGNORECASE,
)
FACTORS = {
    "year": 1,
    "annual": 1,
    "yearly": 1,
    "annum": 1,
    "annually": 1,
    "pa": 1,
    "month": 12,
    "monthly": 12,
    "pcm": 12,
    "week": 52,
    "weekly": 52,
    "quarter": 4,
    "quarterly": 4,
    "fortnight": 26,
    "fortnightly": 26,
}
SCALES = {
    "k": 1000,
    "thousand": 1000,
    "m": 1_000_000,
    "million": 1_000_000,
    "billion": 1_000_000_000,
}
TOTAL = re.compile(
    r"\b(?:total(?:\s+(?:estimated\s+)?(?:cost|value|amount|payment))?|altogether)\s*(?:of|was|is|is estimated at|approximately|around)?\s*[:=]?\s*$",
    re.IGNORECASE,
)
PAYMENT = re.compile(
    r"\b(?:received|paid|payment|fee|honorarium|remuneration|donation|gift|cost|value|worth|valued|expenses|reimbursed|salary|earnings|royalt(?:y|ies)|rent(?:al income)?|benefit)\b",
    re.IGNORECASE,
)
VISIT_DONOR = re.compile(r"Donors_(?:Name|Value)_(\d+)$")


def official_value(fields: dict) -> tuple[int | None, int | None, str] | None:
    value = amount_in_pence(fields.get("Value") or "")
    period = (fields.get("RegularityOfPayment") or "").strip().casefold()
    if value is not None:
        if period:
            factor = FACTORS.get(period)
            return (
                (None, value * factor, f"Reported {period} pay × {factor}")
                if factor
                else None
            )
        return (value, None, "Published value")
    # Visit donors each have a separate amount. A top-level value, when supplied, already covers the entry.
    donors = {
        m[1] for key, val in fields.items() if val and (m := VISIT_DONOR.fullmatch(key))
    }
    values = [
        v
        for n in donors
        if (v := amount_in_pence(fields.get("Donors_Value_" + n) or "")) is not None
    ]
    if values:
        return (
            sum(values),
            None,
            f"Published values for {len(values)} of {len(donors)} visit donors",
        )
    return None


def pence(match: re.Match) -> int:
    sign = -1 if match["sign"] else 1
    return (
        int(
            Decimal(match["number"].replace(",", ""))
            * SCALES.get((match["scale"] or match["short"] or "").lower(), 1)
            * 100
        )
        * sign
    )


@lru_cache(maxsize=150_000)
def historical_value(
    category: str, text: str, recorded: int | None
) -> tuple[int | None, int | None, str] | None:
    matches = list(GBP.finditer(text))
    if any(not NUMBER.fullmatch(m["number"].rstrip(",")) for m in matches):
        return None
    if not matches:
        return (recorded, None, "Published amount") if recorded is not None else None
    totals = [
        m for m in matches if TOTAL.search(text[max(0, m.start() - 55) : m.start()])
    ]
    rates = [
        rate
        for m in matches
        if (
            rate := PERIOD.match(text[m.end() :].lstrip(" ,("))
            or BEFORE_RATE.search(text[max(0, m.start() - 65) : m.start()])
        )
    ]
    # Thresholds and payment bands bound a value without giving an amount to add.
    bounded = bool(BAND.search(text)) or any(
        BOUND.search(text[max(0, m.start() - 35) : m.start()]) for m in matches
    )
    if bounded or any(
        re.match(
            r"\s*(?:or|and) (?:more|less|above|under|over)\b",
            text[m.end() :],
            re.IGNORECASE,
        )
        for m in matches
    ):
        return None
    if rates:
        if len(matches) == 1:
            unit = next(v.lower().replace(".", "") for v in rates[0].groups() if v)
            if factor := FACTORS.get(unit):
                return (
                    None,
                    pence(matches[0]) * factor,
                    f"Reported pay per {unit} × {factor}",
                )
        return None
    if len(totals) == 1:
        return pence(totals[0]), None, "Published total"
    if recorded is not None:
        return (
            (pence(matches[0]) if len(matches) == 1 else recorded),
            None,
            "Published declaration amount",
        )
    if len(matches) == 1 and (
        PAYMENT.search(text)
        or (
            re.search(
                r"employment|earning|sponsor|gift|donation|directorship",
                category,
                re.IGNORECASE,
            )
            and text.lstrip().startswith("£")
        )
    ):
        return pence(matches[0]), None, "Sterling amount in the declaration"
    if len(matches) > 1 and re.search(r"\(1\).+\(2\)", text, re.DOTALL):
        after_amount = re.split(
            r"amount of donation[^:]*:", text, flags=re.IGNORECASE, maxsplit=1
        )
        if len(after_amount) == 2:
            numbered = re.split(
                r"\(\d+\)",
                re.split(
                    r"(?:Dates? of |Donor status|Destination of |Purpose of |\(Registered)",
                    after_amount[1],
                    maxsplit=1,
                    flags=re.IGNORECASE,
                )[0],
            )[1:]
            items = [list(GBP.finditer(item)) for item in numbered]
            if len(items) > 1 and all(len(group) == 1 for group in items):
                return (
                    sum(pence(group[0]) for group in items),
                    None,
                    "Sum of individually declared donor amounts",
                )
    return None


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    if not db.execute("SELECT 1 FROM register_entry LIMIT 1").fetchone():
        return
    supplements = defaultdict(list)
    for eid, url, digest in db.execute(
        "SELECT edition_id,source_url,content_hash FROM register_supplement ORDER BY edition_id,source_url"
    ):
        supplements[eid].append((url, digest))
    completed = dict(
        db.execute("SELECT edition_id,signature FROM register_value_edition")
    )
    editions = db.execute("""SELECT r.id,i.content_hash,i.parser_version FROM register_edition r
        LEFT JOIN register_import i ON i.edition_id=r.id ORDER BY r.published_on DESC""").fetchall()
    refreshed = 0
    for eid, digest, parser in editions:
        signature = hashlib.sha256(
            json.dumps([VERSION, digest, parser, supplements[eid]]).encode()
        ).hexdigest()
        if completed.get(eid) == signature:
            continue
        amounts = []
        for key, cat, description, previous, fields in db.execute(
            """SELECT i.id,i.category,i.description,i.amount_pence,
            CASE WHEN i.source='Commons Register API' THEN json_extract(e.raw_json,'$.fields') END
            FROM register_entry e JOIN interest i ON i.id=e.interest_id WHERE e.edition_id=?""",
            (eid,),
        ):
            if fields:
                value = official_value(json.loads(fields))
            else:
                value = historical_value(cat or "", description or "", previous)
            if value is not None:
                amounts.append((eid, key, *value))
        with db:
            db.execute("DELETE FROM register_entry_value WHERE edition_id=?", (eid,))
            db.executemany(
                "INSERT INTO register_entry_value VALUES(?,?,?,?,?)", amounts
            )
            db.execute(
                "INSERT OR REPLACE INTO register_value_edition VALUES(?,?)",
                (eid, signature),
            )
        refreshed += 1
    print(
        f"Registered interest values: {refreshed} of {len(editions)} editions refreshed",
        flush=True,
    )
