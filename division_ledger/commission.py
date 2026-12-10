"""Import and reconcile the Electoral Commission's complete Political Finance Online CSV."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode

from division_ledger.storage import Archive

# Explicitly include each regulated group and register, before- and after-poll
# reporting, Irish sources and donations outside section 75. The CSV export
# returns every row. The same search in JSON returns its independent total.
_FILTERS = urlencode(
    {
        "et": ["pp", "ppm", "tp", "perpar", "rd"],
        "register": ["gb", "ni", "none"],
        "isIrishSourceYes": "true",
        "isIrishSourceNo": "true",
        "prePoll": "true",
        "postPoll": "true",
        "includeOutsideSection75": "true",
        "start": 0,
        "rows": 2,
        "sort": "ECRef",
        "order": "asc",
    },
    doseq=True,
)
API = "https://search.electoralcommission.org.uk/api"
CSV_URL = f"{API}/csv/Donations?{_FILTERS}"
TOTAL_URL = f"{API}/search/Donations?{_FILTERS}"
RECORD_URL = "https://search.electoralcommission.org.uk/English/Donations/"
MP = "MP - Member of Parliament"

# The complete CSV row, including any additional columns, is saved in raw_json.
_REQUIRED = {
    "ECRef",
    "RegulatedEntityName",
    "RegulatedEntityType",
    "DonorName",
    "DonorStatus",
    "CompanyRegistrationNumber",
    "ReceivedDate",
    "AcceptedDate",
    "ReportedDate",
    "Value",
    "RegulatedDoneeType",
    "RegulatedEntityId",
    "DonationAction",
}
_COLUMNS = (
    "id",
    "recipient",
    "recipient_type",
    "donor",
    "company_number",
    "received_on",
    "accepted_on",
    "reported_on",
    "amount_pence",
    "source_url",
    "raw_json",
)
_NAMES = ", ".join(_COLUMNS)


@lru_cache(maxsize=32768)
def _date(raw: str) -> str | None:
    if not raw:
        return None
    day, month, year = map(int, raw.split("/"))
    return date(year, month, day).isoformat()


def _company_number(raw: str, donor_status: str) -> str | None:
    if donor_status not in {"Company", "Limited Liability Partnership"}:
        return None
    number = raw.strip().upper()
    if re.fullmatch(r"[0-9]{1,8}", number):
        return number.zfill(8)
    if re.fullmatch(r"[A-Z]{2}[0-9]{1,6}", number):
        return number[:2] + number[2:].zfill(6)
    return None


def _pence(raw: str) -> int | None:
    if not raw.strip():
        return None
    pence = Decimal(raw.replace("£", "").replace(",", "").strip()) * 100
    if not pence.is_finite() or pence != pence.to_integral_value():
        raise ValueError(f"Invalid sterling amount {raw!r}")
    return int(pence)


def _records(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        missing = _REQUIRED.difference(rows.fieldnames or ())
        if missing:
            raise ValueError(f"Commission CSV is missing columns {sorted(missing)}")
        for row in rows:
            identifier = row["ECRef"]
            if not identifier or None in row or None in row.values():
                raise ValueError(f"Malformed Commission CSV row {rows.line_num}")
            yield (
                identifier,
                row["RegulatedEntityName"],
                row["RegulatedEntityType"],
                row["DonorName"],
                _company_number(row["CompanyRegistrationNumber"], row["DonorStatus"]),
                _date(row["ReceivedDate"]),
                _date(row["AcceptedDate"]),
                _date(row["ReportedDate"]),
                _pence(row["Value"]),
                RECORD_URL + identifier,
                json.dumps(row, ensure_ascii=False, separators=(",", ":")),
            )


class _CountMismatch(ValueError):
    pass


def _support_tables(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS commission_import (
            id INTEGER PRIMARY KEY, imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sha256 TEXT NOT NULL, total INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS commission_previous (
            import_id INTEGER NOT NULL, id TEXT NOT NULL, change TEXT NOT NULL,
            previous_raw_json TEXT NOT NULL, PRIMARY KEY(import_id, id)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS commission_member_link (
            id TEXT PRIMARY KEY, member_id TEXT NOT NULL, method TEXT NOT NULL,
            evidence_id TEXT NOT NULL
        );
        """
    )


def _reconcile(db: sqlite3.Connection, path: Path, total: int) -> None:
    if total <= 0:
        raise _CountMismatch(
            f"Commission did not publish a positive result count: {total}"
        )
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    last_import = (
        "SELECT id,sha256,total FROM commission_import ORDER BY id DESC LIMIT 1"
    )
    previous = db.execute(last_import).fetchone()
    if (
        previous
        and tuple(previous)[1:] == (digest, total)
        and db.execute("SELECT count(*) FROM commission_donation").fetchone()[0]
        == total
    ):
        link_members(db)
        return

    # Staging and its unique reference index also catch repeated export rows.
    # Commit the temp work before taking the main write lock. This allows the
    # other source importers to make progress while this CSV is being read.
    db.execute("DROP TABLE IF EXISTS temp.commission_stage")
    db.execute(
        f"CREATE TEMP TABLE commission_stage AS SELECT {_NAMES} FROM commission_donation WHERE 0"
    )
    db.execute("CREATE UNIQUE INDEX temp.commission_stage_ref ON commission_stage(id)")
    with db:
        db.executemany(
            f"INSERT INTO commission_stage VALUES ({','.join('?' for _ in _COLUMNS)})",
            _records(path),
        )
        actual = db.execute("SELECT count(*) FROM commission_stage").fetchone()[0]
        if actual != total:
            raise _CountMismatch(
                f"Commission CSV has {actual} references; published total is {total}"
            )

    with db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute(last_import).fetchone()
        if latest != previous:
            if latest and tuple(latest)[1:] == (digest, total):
                return  # A concurrent import already published this exact export.
            raise RuntimeError(
                "A different Commission snapshot was imported during staging. Retry with the current export."
            )
        receipt = db.execute(
            "INSERT INTO commission_import(sha256,total) VALUES (?,?)", (digest, total)
        ).lastrowid
        db.execute(
            """INSERT INTO commission_previous
               SELECT ?,d.id,CASE WHEN s.id IS NULL THEN 'withdrawn' ELSE 'amended' END,d.raw_json
               FROM commission_donation d LEFT JOIN commission_stage s USING(id)
               WHERE s.id IS NULL OR s.raw_json <> d.raw_json""",
            (receipt,),
        )
        db.execute(
            """DELETE FROM commission_donation WHERE NOT EXISTS
               (SELECT 1 FROM commission_stage s WHERE s.id=commission_donation.id)"""
        )
        updates = ", ".join(
            f"{name}=excluded.{name}" for name in _COLUMNS if name != "id"
        )
        db.execute(
            f"""INSERT INTO commission_donation ({_NAMES}) SELECT {_NAMES} FROM commission_stage WHERE 1
                ON CONFLICT(id) DO UPDATE SET {updates}, member_id=NULL
                WHERE commission_donation.raw_json <> excluded.raw_json"""
        )
        _replace_links(db)
    db.execute("DROP TABLE IF EXISTS temp.commission_stage")


@lru_cache(maxsize=30000)
def _name(display: str) -> str:
    text = unicodedata.normalize("NFKD", display).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    tokens = re.findall(r"[^\W_]+", text)
    titles = {
        "mr",
        "mrs",
        "miss",
        "ms",
        "mx",
        "the",
        "right",
        "rt",
        "hon",
        "honourable",
        "dr",
        "sir",
        "dame",
        "prof",
        "professor",
        "rev",
        "reverend",
    }
    suffixes = {"mp", "qc", "kc", "cbe", "obe", "mbe", "pc"}
    while tokens and tokens[0] in titles:
        tokens.pop(0)
    while tokens and tokens[-1] in suffixes:
        tokens.pop()
    return " ".join(tokens)


def _replace_links(db: sqlite3.Connection) -> int:
    terms: dict[str, list[tuple[str, str, str | None]]] = defaultdict(list)
    for identifier, display, start, end in db.execute(
        """WITH names(id,name) AS (
               SELECT id,name FROM member UNION SELECT member_id,name FROM member_name
           )
           SELECT coalesce(a.member_id,n.id),n.name,t.starts,t.ends FROM member_term t
           JOIN names n ON n.id=t.member_id LEFT JOIN member_alias a ON a.alias_id=n.id
           WHERE t.starts IS NOT NULL"""
    ):
        key = _name(display)
        if " " in key:
            terms[key].append((identifier, start, end))

    rows = list(
        db.execute(
            """SELECT id, recipient, coalesce(received_on,accepted_on),
                  json_extract(raw_json,'$.RegulatedDoneeType'), json_extract(raw_json,'$.RegulatedEntityId')
           FROM commission_donation WHERE recipient_type='Regulated Donee' ORDER BY id"""
        )
    )
    verified: dict[str, dict[str, str]] = defaultdict(dict)
    direct: dict[str, str] = {}
    for reference, name, event, role, entity in rows:
        if role != MP or not event:
            continue
        candidates = {
            identifier
            for identifier, start, end in terms.get(_name(name), ())
            if start <= event and (not end or event <= end)
        }
        if len(candidates) == 1:
            member = candidates.pop()
            direct[reference] = member
            if entity:
                verified[entity].setdefault(member, reference)

    matches: list[tuple[str, str, str, str]] = []
    for reference, _, _, role, entity in rows:
        if reference in direct:
            matches.append(
                (reference, direct[reference], "mp_name_and_term", reference)
            )
        elif role != "Members Association" and len(verified.get(entity, {})) == 1:
            member, evidence = next(iter(verified[entity].items()))
            matches.append((reference, member, "commission_recipient_id", evidence))

    db.execute("DELETE FROM commission_member_link")
    db.executemany("INSERT INTO commission_member_link VALUES (?,?,?,?)", matches)
    db.execute(
        """UPDATE commission_donation AS d SET member_id=l.member_id
           FROM commission_member_link l WHERE l.id=d.id AND d.member_id IS NOT l.member_id"""
    )
    db.execute(
        """UPDATE commission_donation SET member_id=NULL WHERE member_id IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM commission_member_link l WHERE l.id=commission_donation.id)"""
    )
    return len(matches)


def link_members(db: sqlite3.Connection) -> int:
    """Rebuild personal-recipient links after new names or Commons terms are imported."""
    _support_tables(db)
    with db:
        db.execute("BEGIN IMMEDIATE")
        return _replace_links(db)


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    _support_tables(db)
    for attempt in range(2):
        refresh = daily or bool(attempt)
        path = archive.fetch(CSV_URL, refresh=refresh)
        summary = json.loads(archive.fetch(TOTAL_URL, refresh=refresh).read_bytes())
        try:
            _reconcile(db, path, int(summary["Total"]))
            return
        except _CountMismatch:
            if attempt:
                raise
            # The register can change between downloading the CSV and its count.
