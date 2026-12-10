"""Commons register editions, source observations, and deduplicated declared interests."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from html import unescape
from http.client import HTTPException
from io import TextIOWrapper
from itertools import groupby
from pathlib import Path
from subprocess import SubprocessError
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from .commons import PEOPLE
from .commons import members as import_members
from .storage import Archive

XML_BASE = "https://www.theyworkforyou.com/pwdata/scrapedxml/regmem/"
HTML_BASE = "https://www.theyworkforyou.com/pwdata/cmpages/regmem/"
REGISTERS = "https://interests-api.parliament.uk/api/v1/Registers"
CROSSOVER = "2024-03-18"
PARSER_VERSION = "7"
SOURCE_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    csv.Error,
    ElementTree.ParseError,
    BadZipFile,
    sqlite3.Error,
    SubprocessError,
    HTTPException,
    ExceptionGroup,
)

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS register_archive_dating (
    edition_id TEXT PRIMARY KEY, date_basis TEXT NOT NULL, prepared_on TEXT NOT NULL, index_url TEXT
);
CREATE TABLE IF NOT EXISTS register_archived_chapter (
    edition_id TEXT, chapter TEXT, source_url TEXT, status TEXT NOT NULL,
    PRIMARY KEY(edition_id, chapter)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_nil_return (
    edition_id TEXT, member_id TEXT, source_name TEXT, source_url TEXT,
    PRIMARY KEY(edition_id,member_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_document (
    edition_id TEXT PRIMARY KEY, source_url TEXT NOT NULL, content_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS register_supplement (
    edition_id TEXT, source_url TEXT, kind TEXT, content_hash TEXT, entries INTEGER,
    PRIMARY KEY(edition_id,source_url)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_supplement_entry (
    edition_id TEXT, source_url TEXT, interest_id TEXT, raw_json TEXT NOT NULL,
    PRIMARY KEY(edition_id,source_url,interest_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_supplement_member (
    edition_id TEXT, source_url TEXT, member_id TEXT, source_name TEXT,
    PRIMARY KEY(edition_id,source_url,member_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_source_listing (
    source_url TEXT PRIMARY KEY, listing_signature TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS register_original_html (
    edition_id TEXT PRIMARY KEY, source_url TEXT NOT NULL, content_hash TEXT NOT NULL, listing_signature TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS register_supplement_gap (
    edition_id TEXT,kind TEXT,source_url TEXT,note TEXT NOT NULL,
    PRIMARY KEY(edition_id,kind)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_roster_check (
    edition_id TEXT, member_id TEXT, original_url TEXT, status TEXT NOT NULL,
    checked_on TEXT, next_check_on TEXT, recovered_url TEXT, detail TEXT,
    PRIMARY KEY(edition_id,member_id,original_url)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_printed_roster (
    edition_id TEXT, member_id TEXT, source_url TEXT, heading TEXT NOT NULL,
    PRIMARY KEY(edition_id,member_id,source_url)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_replaced_entry (
    edition_id TEXT, content_hash TEXT, interest_id TEXT, raw_json TEXT NOT NULL,
    PRIMARY KEY(edition_id,content_hash,interest_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_import (
    edition_id TEXT PRIMARY KEY, content_hash TEXT NOT NULL, parser_version TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS register_member (
    edition_id TEXT, member_id TEXT, source_name TEXT,
    PRIMARY KEY(edition_id,member_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_interest_alias (
    interest_id TEXT PRIMARY KEY, canonical_id TEXT NOT NULL
);
CREATE VIEW IF NOT EXISTS register_donation_event AS
SELECT i.* FROM interest AS i WHERE i.is_donation = 1 AND NOT EXISTS
  (SELECT 1 FROM register_interest_alias a WHERE a.interest_id = i.id);
CREATE TABLE IF NOT EXISTS register_last_version (
    interest_id TEXT PRIMARY KEY, published_on TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS register_entry_interest ON register_entry(interest_id,edition_id);
CREATE INDEX IF NOT EXISTS register_edition_date ON register_edition(published_on,id);
CREATE VIEW IF NOT EXISTS register_official_fields AS
SELECT e.interest_id, e.edition_id, json_extract(e.raw_json,'$.fields') AS fields
FROM register_last_version v CROSS JOIN register_edition r ON r.published_on=v.published_on
CROSS JOIN register_entry e ON e.edition_id=r.id AND e.interest_id=v.interest_id;
CREATE VIEW IF NOT EXISTS register_parent AS
SELECT interest_id, 'register:official:' || json_extract(fields,'$."Parent Interest ID"') AS parent_id
FROM register_official_fields WHERE nullif(json_extract(fields,'$."Parent Interest ID"'),'') IS NOT NULL;
CREATE VIEW IF NOT EXISTS register_visit_donor AS
SELECT f.interest_id, donor.value AS name,
    nullif(json_extract(f.fields,'$.Donors_Value_' || substr(donor.key,13)),'') AS value_gbp,
    nullif(json_extract(f.fields,'$.Donors_PaymentType_' || substr(donor.key,13)),'') AS payment_type,
    nullif(json_extract(f.fields,'$.Donors_PaymentDescription_' || substr(donor.key,13)),'') AS description,
    nullif(json_extract(f.fields,'$.StartDate'),'') AS visit_start,
    nullif(json_extract(f.fields,'$.EndDate'),'') AS visit_end
FROM register_official_fields f, json_each(f.fields) donor
WHERE donor.key GLOB 'Donors_Name_[0-9]*' AND nullif(donor.value,'') IS NOT NULL;
CREATE TABLE IF NOT EXISTS register_index_only (
    as_at TEXT PRIMARY KEY, source_url TEXT NOT NULL, note TEXT NOT NULL
);
"""

# Public source fields retain currency and date strings verbatim in register_entry.
DATE_TEXT = r"(?:\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})"
IDENTIFIERS = re.compile(
    r"\bcompan(?:y|ies house)\s*[,(:-]?\s*(?:reg(?:istration)?\.?\s*(?:no\.?|number)?|"
    r"number|no\.?)\s*[:#]?\s*\b([a-z]{2}\d{5,6}|\d{5,8})\b",
    re.IGNORECASE,
)
MONEY = r"£\s*([\d,]+(?:\.\d{1,2})?)"
FULL_RECEIPT = re.compile(
    r"\b(?:date\s+(?:of\s+receipt|received)(?: of (?:donation|payment))?|received(?:\s+on)?)\s*:?\s*("
    + DATE_TEXT
    + r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def company_no(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().upper()
    if charity := re.search(r"\b(?:REGISTERED )?CHARITY\b", cleaned):
        cleaned = cleaned[: charity.start()]
    if re.match(r"(?:VAT|UTR|ABN)\b", cleaned):
        return None
    identifier = re.match(
        r"(?:^|.*?\b(?:COMPANY,?\s*(?:REGISTRATION(?: NO)?[.:]?)?|REGISTERED IN ENGLAND NO\.?|REGISTRATION(?: NO)?[.:]?|NO[.:]?))"
        r"\s*(?P<code>\d{1,8}|[A-Z]{2}\d{4,6}|(?:IP|IR)\d{5}R)\b",
        cleaned,
    )
    if identifier is None:
        return None
    code = identifier["code"]
    if re.fullmatch(r"\d+", code):
        return code.zfill(8)
    if re.fullmatch(r"[A-Z]{2}\d+", code):
        return code[:2] + code[2:].zfill(6)
    return code


def single_receipt(text: str) -> str | None:
    match = FULL_RECEIPT.search(text)
    if match is None:
        return None
    # A declared aggregate covering multiple days has no single receipt date.
    if re.match(
        r"\s*(?:[-–—/]|,?\s*(?:to|until|through|and)\s+(?:\d|[A-Z][a-z]+\s+\d))",
        text[match.end() :],
        re.IGNORECASE,
    ):
        return None
    return valid_date(match[1])


def shorthand_payment(text: str) -> tuple[str, int] | None:
    # Early registers commonly print "Name £amount" or "£amount from Name".
    value = re.fullmatch(r"(.{2,100}?)\s+(?:[-–]\s*)?" + MONEY + r"\.?", text)
    if value:
        name, amount = value.groups()
    else:
        value = re.fullmatch(MONEY + r"\s+(?:[Ff]rom\s+)?(.{2,100}?)\.?", text)
        if value is None:
            return None
        amount, name = value.groups()
    if (
        not name[0].isupper()
        or not any(c.isalpha() for c in name)
        or re.search(
            r"£|:|;|\b(?:per|annum|annual|year|received|fundraising|donation|sponsorship|value|total|raised|average|exceeds|exceeding|costs|cost|including|income|fees|estimate|salary|from|worth)\b",
            name,
            re.IGNORECASE,
        )
    ):
        return None
    pence = amount_in_pence(amount)
    return (name, pence) if pence is not None else None


FIELD_BREAK = re.compile(
    r"(?i)\s+(?=(?:(?:Address|Name|Status) of donor|Donor status|Date (?:of (?:receipt|acceptance)|received|accepted)|Amount of donation|Amount and nature|\(?Registered\b|Payment type|Destination of visit|Dates of visit|Purpose of visit))"
)


@lru_cache(maxsize=100_000)
def valid_date(value: str) -> str | None:
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", value.strip(), flags=re.IGNORECASE)
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%d/%m/%Y"):
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        # Parliament was established in its modern form centuries before this register.
        if 1800 <= parsed.year <= date.today().year + 1:
            return parsed.isoformat()
    return None


def amount_in_pence(value: str) -> int | None:
    if not value:
        return None
    value = value.strip().replace("£", "").replace(",", "")
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", value):
        return None
    try:
        return int(Decimal(value) * 100)
    except (InvalidOperation, ValueError):
        return None


def stated_contribution(text: str) -> int | None:
    """Extract a clearly labelled single lump sum in a pre-formatted-register entry."""
    values = re.findall(MONEY, text)
    if len(values) != 1 or re.search(
        r"\b(?:per (?:annum|month|year|week)|annually|annual|monthly|over|less than|more than|at least|up to|exceeding|threshold|pledged)\b",
        text,
        re.IGNORECASE,
    ):
        return None
    if re.search(
        r"(?:\b(?:donation|contribution|payment|gift|cheque) (?:of|for)|"
        r"\b(?:received|donated|contributed|gave)|\bamount(?:ing|ed)? to)\s*£|"
        + MONEY
        + r"\s+(?:was\s+)?received\b",
        text,
        re.IGNORECASE,
    ):
        return amount_in_pence(values[0])
    return None


def label_text(value: str) -> str:
    return " ".join(unescape(value).split()).strip()


def donation_category(category: str) -> bool:
    return any(
        word in category.casefold()
        for word in (
            "donation",
            "sponsorship",
            "support linked to an mp",
            "other support not included",
        )
    )


def donation_declaration(category: str, description: str) -> bool:
    if not donation_category(category):
        return False
    label = re.sub(r"^\([a-c]\)\s*", "", description.casefold()).rstrip(" .:")
    if label in {"nil", "none", "support in the capacity as an mp"}:
        return False
    return not (
        description.endswith(":")
        or re.fullmatch(
            r"donations? to (?:my|the) constituency party(?: or association)?(?:,? (?:which|that) (?:have been|will be).*electoral commission| (?:received )?from)",
            label,
        )
    )


@dataclass
class Entry:
    key: str
    member: str
    category: str
    description: str
    donor: str | None
    company_number: str | None
    received: str | None
    registered: str | None
    pence: int | None
    is_donation: bool
    url: str
    source: str
    raw: dict[str, Any]

    def fields(self) -> tuple[object, ...]:
        return (
            self.key,
            self.member,
            self.category,
            self.description,
            self.donor,
            self.company_number,
            self.received,
            self.registered,
            self.pence,
            int(self.is_donation),
            self.url,
            self.source,
        )


def historic_entry(
    member: str, category: str, description: str, source_url: str, raw: dict[str, Any]
) -> Entry:
    text = label_text(description).replace("Â£", "£")
    lines = FIELD_BREAK.split(text)
    donor = None
    pence = None
    for field in lines:
        if field.casefold().startswith("name of donor:"):
            donor = field.partition(":")[2].strip() or None
        if field.casefold().startswith(("amount of donation", "amount and nature")):
            values = re.findall(r"£\s*([\d,]+(?:\.\d{1,2})?)", field)
            totals = re.findall(
                r"\btotal(?:\s+value)?[\s:]*£\s*([\d,]+(?:\.\d{1,2})?)",
                field,
                re.IGNORECASE,
            )
            if len(totals) == 1:
                pence = amount_in_pence(totals[0])
            elif len(values) == 1:
                pence = amount_in_pence(values[0])
    if (
        pence is None
        and donor is None
        and donation_category(category)
        and (payment := shorthand_payment(text))
    ):
        donor, pence = payment
    if pence is None and donation_category(category):
        pence = stated_contribution(text)
    received = single_receipt(text)
    registered = re.search(
        r"\bregistered\s*:?\s*(" + DATE_TEXT + ")", text, re.IGNORECASE
    )
    company = IDENTIFIERS.search(text)
    # Stable across editions. Distinguish simultaneous identical records below.
    normalized = re.sub(r"[\s.]+", " ", text.casefold()).strip()
    fingerprint = hashlib.sha256(
        (member + "\n" + category.casefold() + "\n" + normalized).encode()
    ).hexdigest()
    return Entry(
        "register:history:" + fingerprint,
        member,
        category,
        text,
        donor,
        company_no(company[1]) if company else None,
        received,
        valid_date(registered[1]) if registered else None,
        pence,
        donation_declaration(category, text),
        source_url,
        "Commons register archive",
        raw,
    )


def official_entry(row: dict[str, str], filename: str) -> Entry:
    identifier = row.get("DonorCompanyIdentifier") or None
    if row.get("DonorCompanyIdentifierSource", "").casefold() != "companies house":
        identifier = None
    return Entry(
        "register:official:" + row["ID"],
        "mnis:" + row["MNIS ID"],
        row["Category"],
        row.get("Summary", ""),
        row.get("DonorName") or None,
        company_no(identifier),
        valid_date(row.get("ReceivedDate", "")),
        valid_date(row.get("Registered", "")),
        amount_in_pence(row.get("Value", "")),
        filename.endswith("Category_2.csv"),
        row["Link"],
        "Commons Register API",
        {"file": filename, "fields": row},
    )


def official_rows(path: Path, members: dict[str, str]) -> Iterator[Entry]:
    with ZipFile(path) as archive:
        for filename in sorted(archive.namelist()):
            if not filename.lower().endswith(".csv"):
                continue
            with (
                archive.open(filename) as raw,
                TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream,
            ):
                for row in csv.DictReader(stream):
                    entry = official_entry(row, filename)
                    members[entry.member] = row["Member"]
                    yield entry


def text_of(element: ElementTree.Element) -> str:
    # BR elements in historical data may contain an entire field or just divide two fields.
    return label_text(" ".join(element.itertext()))


def xml_groups(
    elements: list[ElementTree.Element],
) -> Iterator[list[ElementTree.Element]]:
    """Pre-2015 XML represents a donor and its amount/receipt date as sibling items."""
    current: list[ElementTree.Element] = []
    for item in elements:
        text = text_of(item)
        if not text:
            continue
        donor_start = text.casefold().startswith("name of donor:")
        continuation = text.casefold().startswith(
            (
                "address of donor",
                "amount of donation",
                "amount and nature",
                "date of receipt",
                "date received",
                "date of acceptance",
                "date accepted",
                "donor status",
                "(registered",
                "registered ",
                "(updated",
                "updated ",
                "sponsorship in",
                "date of visit",
                "dates of visit",
                "destination of visit",
                "purpose of visit",
                "name of donor organisation",
            )
        )
        if current and (donor_start or not continuation):
            yield current
            current = []
        current.append(item)
    if current:
        yield current


# Some pre-2015 source XML leaves the next printed heading inside the previous
# category. Recognise only genuine published headings, preserving numbered donor lists.
INLINE_LABELS = {
    "directorships",
    "remunerated directorships",
    "remunerated employment office profession etc",
    "clients",
    "sponsorships",
    "gifts benefits and hospitality uk",
    "overseas visits",
    "overseas benefits and gifts",
    "land and property",
    "registrable shareholdings",
    "shareholdings",
    "miscellaneous",
    "miscellaneous and unremunerated interests",
    "sponsorship or financial or material support",
    "employment and earnings",
    "gifts benefits and hospitality from uk sources",
    "donations and other support including loans for activities as an mp",
}


def printed_sections(
    initial: str, items: list[ElementTree.Element]
) -> Iterator[tuple[str, list[ElementTree.Element]]]:
    current = initial
    section: list[ElementTree.Element] = []
    for item in items:
        text = text_of(item)
        if not current and re.match(
            r"^(?:\([ab]\)\s*)?(?:donations to my constituency party|support in the capacity as an mp)",
            text,
            re.IGNORECASE,
        ):
            current = "Sponsorships"
        if heading := re.fullmatch(r"(?:[1-9]|10|11)?\.\s+(.{4,150})", text):
            label = " ".join(re.findall(r"[a-z]+", heading[1].casefold()))
            if label in INLINE_LABELS or label.startswith(
                "remunerated employment office profession"
            ):
                if section:
                    yield current, section
                current = heading[1].strip()
                section = []
                continue
        section.append(item)
    if section:
        yield current, section


def xml_entries(
    path: Path, url: str, aliases: dict[str, str], members: dict[str, str]
) -> Iterator[Entry]:
    for person in ElementTree.parse(path).getroot():
        if person.tag != "regmem":
            continue
        key = "pw:" + person.attrib["personid"].rsplit("/", 1)[-1]
        member = aliases.get(key, key)
        members[member] = person.attrib["membername"]
        if (person.text or "").strip().casefold().rstrip(".") in ("nil", "none"):
            yield historic_entry(
                member,
                "",
                person.text or "",
                url,
                {
                    "member": person.attrib,
                    "category": {},
                    "items": [],
                    "body": person.text,
                },
            )
        sections: list[tuple[dict[str, str], list[ElementTree.Element]]] = []
        # Top-level ITEMs in older editions are siblings from the same section:
        # a donor, address, amount and registration date often occupy four rows.
        for categorised, chunk in groupby(
            person, key=lambda child: child.tag == "category"
        ):
            if categorised:
                sections.extend(
                    (section.attrib, list(section.iter("item"))) for section in chunk
                )
            else:
                items = [item for section in chunk for item in section.iter("item")]
                sections.append(({}, items))
        for attributes, items in sections:
            if not attributes:
                items = [
                    item
                    for item in items
                    if not xml_member_heading(item, members[member])
                ]
            for effective_category, part in printed_sections(
                attributes.get("name", ""), items
            ):
                for group in xml_groups(part):
                    raw = {
                        "member": person.attrib,
                        "category": attributes,
                        "items": [
                            ElementTree.tostring(elem, encoding="unicode").strip()
                            for elem in group
                        ],
                    }
                    if (prefix := (person.text or "").strip()) in {"(a)", "(b)"}:
                        raw["member_prefix"] = prefix
                    yield historic_entry(
                        member,
                        effective_category,
                        " ".join(text_of(elem) for elem in group),
                        url,
                        raw,
                    )


def xml_member_heading(item: ElementTree.Element, name: str) -> bool:
    if item.get("class") == "RegisterOfInterestsMemberHeader" or any(
        part.get("class") == "nm2" for part in item.iter("span")
    ):
        return True
    # Earlier rosters use plain text. Requiring the published MP's own surname
    # keeps other comma-separated details in the source.
    heading = re.fullmatch(
        r"([^\d,:()]{2,45}),\s+([^\d:()]{1,50})\s*\(.{2,100}\)", text_of(item)
    )
    if not heading:
        return False
    surname_words = re.findall(r"[^\W\d_]+", heading[1].casefold())
    given_words = re.findall(r"[^\W\d_]+", heading[2].casefold())
    official_words = set(re.findall(r"[^\W\d_]+", name.casefold()))
    return bool(
        set(surname_words) & official_words and set(given_words) & official_words
    )


def historic_nil_returns(db: sqlite3.Connection, edition: str) -> None:
    db.execute("DELETE FROM register_nil_return WHERE edition_id=?", (edition,))
    db.execute(
        """INSERT OR IGNORE INTO register_nil_return
        SELECT e.edition_id,i.member_id,m.source_name,coalesce(json_extract(e.raw_json,'$.source_url'),p.source_url)
        FROM register_entry e JOIN interest i ON i.id=e.interest_id
        JOIN register_member m ON m.edition_id=e.edition_id AND m.member_id=i.member_id
        JOIN register_edition p ON p.id=e.edition_id
        WHERE e.edition_id=? AND i.category='' AND lower(rtrim(trim(i.description),'.')) IN
        ('nil','none','no registrable interests','nothing to register')""",
        (edition,),
    )


def put_edition(
    db: sqlite3.Connection,
    edition: str,
    published: str,
    url: str,
    path: Path,
    members: dict[str, str],
    entries: Iterable[Entry],
    *,
    content_hash: str | None = None,
) -> int:
    digest = content_hash or path.name.split(".", 1)[0]
    done = db.execute(
        "SELECT content_hash,parser_version FROM register_import WHERE edition_id=?",
        (edition,),
    ).fetchone()
    if done and tuple(done) == (digest, PARSER_VERSION):
        return 0
    # Parse and validate the entire edition before taking the database writer lock.
    rows = list(entries)
    if not rows:
        raise ValueError(f"Empty register edition {edition}")
    counts: Counter[str] = Counter()
    for e in rows:
        counts[e.key] += 1
        if counts[e.key] > 1:
            if e.source == "Commons Register API":
                raise ValueError(
                    f"Duplicated parliamentary interest ID {e.key} in {edition}"
                )
            e.key += f":{counts[e.key]}"
    current = [
        (e.key, json.dumps(e.raw, ensure_ascii=False, separators=(",", ":")))
        for e in rows
    ]
    is_modern = rows[0].source == "Commons Register API"
    with db:
        db.execute(
            "INSERT INTO register_edition VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET published_on=excluded.published_on,source_url=excluded.source_url",
            (edition, published, url),
        )
        # Another worker may have completed this source while it was being parsed.
        done = db.execute(
            "SELECT content_hash,parser_version FROM register_import WHERE edition_id=?",
            (edition,),
        ).fetchone()
        if done and tuple(done) == (digest, PARSER_VERSION):
            return 0
        previous = (
            {
                r[0]
                for r in db.execute(
                    "SELECT interest_id FROM register_entry WHERE edition_id=?",
                    (edition,),
                )
            }
            if done
            else set()
        )
        if done:
            if done[0] != digest:
                db.execute(
                    """INSERT OR IGNORE INTO register_replaced_entry
                    SELECT edition_id, ?, interest_id, raw_json FROM register_entry WHERE edition_id=?""",
                    (done[0], edition),
                )
            db.execute(
                """DELETE FROM register_entry WHERE edition_id=? AND interest_id NOT IN
                (SELECT interest_id FROM register_supplement_entry WHERE edition_id=?)""",
                (edition, edition),
            )
            db.execute(
                """DELETE FROM register_member WHERE edition_id=? AND member_id NOT IN
                (SELECT member_id FROM register_supplement_member WHERE edition_id=?)""",
                (edition, edition),
            )
        db.executemany(
            "INSERT OR IGNORE INTO member(id,name) VALUES(?,?)", members.items()
        )
        db.executemany(
            "INSERT OR REPLACE INTO register_member VALUES(?,?,?)",
            ((edition, mid, name) for mid, name in members.items()),
        )
        db.executemany(
            "INSERT OR REPLACE INTO register_entry VALUES(?,?,?)",
            ((edition, k, raw) for k, raw in current),
        )
        if is_modern:
            db.executemany(
                """INSERT INTO interest VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET category=excluded.category,member_id=excluded.member_id,
                description=excluded.description,donor=excluded.donor,company_number=excluded.company_number,
                received_on=excluded.received_on,registered_on=excluded.registered_on,amount_pence=excluded.amount_pence,
                is_donation=excluded.is_donation,source_url=excluded.source_url,source=excluded.source
                WHERE ? >= COALESCE((SELECT published_on FROM register_last_version WHERE interest_id=excluded.id),'')""",
                (e.fields() + (published,) for e in rows),
            )
            db.executemany(
                """INSERT INTO register_last_version VALUES(?,?) ON CONFLICT(interest_id)
                DO UPDATE SET published_on=MAX(published_on,excluded.published_on)""",
                ((e.key, published) for e in rows),
            )
        else:
            if done:
                db.executemany(
                    """INSERT INTO interest VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET donor=excluded.donor, company_number=excluded.company_number,
                    received_on=excluded.received_on, registered_on=excluded.registered_on,
                    amount_pence=excluded.amount_pence, is_donation=excluded.is_donation
                    WHERE interest.donor IS NOT excluded.donor OR interest.company_number IS NOT excluded.company_number
                    OR interest.received_on IS NOT excluded.received_on OR interest.registered_on IS NOT excluded.registered_on
                    OR interest.amount_pence IS NOT excluded.amount_pence OR interest.is_donation IS NOT excluded.is_donation""",
                    (e.fields() for e in rows),
                )
            else:
                db.executemany(
                    "INSERT OR IGNORE INTO interest VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (e.fields() for e in rows),
                )
        for removed in previous.difference(e.key for e in rows):
            latest = db.execute(
                """SELECT p.published_on,e.raw_json FROM register_entry e
                JOIN register_edition p ON p.id=e.edition_id WHERE e.interest_id=?
                ORDER BY p.published_on DESC LIMIT 1""",
                (removed,),
            ).fetchone()
            if latest is None:
                db.execute("DELETE FROM interest WHERE id=?", (removed,))
                db.execute(
                    "DELETE FROM register_last_version WHERE interest_id=?", (removed,)
                )
            elif is_modern:
                raw = json.loads(latest[1])
                e = official_entry(raw["fields"], raw["file"])
                db.execute(
                    "INSERT OR REPLACE INTO interest VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    e.fields(),
                )
                db.execute(
                    "INSERT OR REPLACE INTO register_last_version VALUES(?,?)",
                    (removed, latest[0]),
                )
        db.execute(
            "INSERT OR REPLACE INTO register_import VALUES(?,?,?)",
            (edition, digest, PARSER_VERSION),
        )
        if not is_modern:
            historic_nil_returns(db, edition)
    return len(rows)


def register_indexes(archive: Archive) -> list[dict[str, Any]]:
    editions = {}
    skip = 0
    while True:
        url = f"{REGISTERS}?Skip={skip}&Take=100"
        data = json.loads(archive.fetch(url, refresh=True).read_bytes())
        for row in data["items"]:
            if row["type"] == "Commons":
                editions[row["id"]] = row
        skip += len(data["items"])
        if skip >= data["totalResults"]:
            break
        if not data["items"]:
            raise ValueError("The register index returned an empty intermediate page")
    return sorted(
        editions.values(), key=lambda item: (item["publishedDate"], item["id"])
    )


def reconcile_receipts(db: sqlite3.Connection) -> None:
    # Textual revisions can change a historical ID; keep all rows and suppress a second
    # chart event only for an unambiguous receipt never reported twice in one edition.
    candidates: dict[tuple[str, str, str, str, int], list[str]] = defaultdict(list)
    for identifier, mid, donor, received, registered, pence in db.execute(
        """SELECT id,member_id,donor,received_on,registered_on,amount_pence FROM interest
        WHERE is_donation=1 AND nullif(trim(donor),'') IS NOT NULL AND amount_pence IS NOT NULL
        AND coalesce(received_on,registered_on) IS NOT NULL"""
    ):
        donor_key = " ".join(donor.casefold().strip(" .").split())
        candidates[
            mid,
            donor_key,
            received or registered,
            "received" if received else "registered",
            pence,
        ].append(identifier)
    links: list[tuple[str, str]] = []
    for ids in candidates.values():
        if len(ids) < 2:
            continue
        official = [i for i in ids if i.startswith("register:official:")]
        if len(official) > 1:
            continue
        marks = ",".join("?" for _ in ids)
        seen_together = db.execute(
            f"""SELECT 1 FROM register_entry WHERE interest_id IN ({marks})
            GROUP BY edition_id HAVING count(*)>1 LIMIT 1""",
            ids,
        ).fetchone()
        if seen_together:
            continue
        canonical = official[0] if official else min(ids)
        links.extend((i, canonical) for i in ids if i != canonical)
    with db:
        db.execute("DELETE FROM register_interest_alias")
        db.executemany("INSERT INTO register_interest_alias VALUES(?,?)", links)


def directory_files(archive: Archive, base: str, extension: str) -> dict[str, str]:
    page = archive.fetch(base, refresh=True).read_text()
    pattern = (
        r'href="(regmem[0-9]{4}-[0-9]{2}-[0-9]{2}\.'
        + extension
        + r')"[^<]*</a></td>\s*<td[^>]*>([^<]+)</td>\s*<td[^>]*>([^<]+)</td>'
    )
    files = {
        name: modified.strip() + " " + size.strip()
        for name, modified, size in re.findall(pattern, page, re.IGNORECASE)
    }
    if not files:
        raise ValueError(f"No register files found in the directory at {base}")
    return files


def history_catalogues(
    db: sqlite3.Connection,
    archive: Archive,
    aliases: dict[str, str],
    popolo: dict[str, Any],
) -> None:
    from .interests_archive import MembersInEdition, html_entries

    xml = directory_files(archive, XML_BASE, "xml")
    html = directory_files(archive, HTML_BASE, "html")
    sources = [(XML_BASE, n, signature) for n, signature in xml.items()]
    sources.extend(
        (HTML_BASE, n, signature)
        for n, signature in html.items()
        if n.replace(".html", ".xml") not in xml
    )
    known = dict(
        db.execute("SELECT source_url,listing_signature FROM register_source_listing")
    )
    versions = dict(db.execute("SELECT edition_id,parser_version FROM register_import"))
    errors: list[Exception] = []
    originals = dict(
        db.execute("SELECT edition_id,listing_signature FROM register_original_html")
    )
    for base, filename, signature in sorted(sources, key=lambda item: item[1]):
        published = filename[6:16]
        if published >= CROSSOVER:
            continue
        url = base + filename
        edition = "register:archive:" + published
        html_name = filename.replace(".xml", ".html")
        if (
            base == XML_BASE
            and html_name in html
            and originals.get(edition) != html[html_name]
        ):
            try:
                original_url = HTML_BASE + html_name
                original = archive.fetch(original_url, refresh=edition in originals)
                with db:
                    db.execute(
                        "INSERT OR REPLACE INTO register_original_html VALUES(?,?,?,?)",
                        (
                            edition,
                            original_url,
                            original.name.split(".", 1)[0],
                            html[html_name],
                        ),
                    )
            except SOURCE_ERRORS as exc:
                exc.add_note("Original parliamentary HTML " + html_name)
                errors.append(exc)
        if known.get(url) == signature and versions.get(edition) == PARSER_VERSION:
            continue
        try:
            path = archive.fetch(
                url,
                refresh=known.get(url) != signature
                and (url in known or edition in versions),
            )
            members: dict[str, str] = {}
            if base == HTML_BASE:
                entries = html_entries(
                    path, MembersInEdition(popolo, published, aliases), members
                )
            else:
                entries = xml_entries(path, url, aliases, members)
            put_edition(db, edition, published, url, path, members, entries)
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO register_source_listing VALUES(?,?)",
                    (url, signature),
                )
        except SOURCE_ERRORS as exc:
            exc.add_note(f"Historical register {published} at {url}")
            errors.append(exc)
    if errors:
        raise ExceptionGroup("Some archive editions could not be updated", errors)


def import_published(
    db: sqlite3.Connection,
    archive: Archive,
    row: dict[str, Any],
    popolo: dict[str, Any],
    aliases: dict[str, str],
    *,
    daily: bool,
    check_pdf: bool,
) -> None:
    from .interests_archive import import_document

    edition = "register:parliament:" + str(row["id"])
    links = {link["rel"]: link["href"] for link in row["links"]}
    url = links["csv"]
    path = archive.fetch(url, refresh=daily)
    previous = db.execute(
        "SELECT content_hash FROM register_import WHERE edition_id=?", (edition,)
    ).fetchone()
    source_changed = not previous or previous[0] != path.name.split(".", 1)[0]
    members: dict[str, str] = {}
    put_edition(
        db,
        edition,
        row["publishedDate"],
        url,
        path,
        members,
        official_rows(path, members),
    )
    doc_url = links["registerDocument"]
    pdf = archive.fetch(doc_url, refresh=daily and (check_pdf or source_changed))
    import_document(db, edition, row["publishedDate"], doc_url, pdf, popolo, aliases)


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    db.executescript(EXTRA_SCHEMA)
    if not db.execute("SELECT 1 FROM member_alias LIMIT 1").fetchone():
        import_members(db, archive, daily=daily)
    aliases = dict(db.execute("SELECT alias_id,member_id FROM member_alias"))
    popolo = json.loads(archive.fetch(PEOPLE).read_bytes())
    errors: list[Exception] = []
    try:
        history_catalogues(db, archive, aliases, popolo)
    except SOURCE_ERRORS as exc:
        exc.add_note("Historical register catalogues")
        errors.append(exc)
    try:
        editions = register_indexes(archive)
        older = editions[:-2]
        pdfs = {row["id"] for row in editions[-2:]}
        # Revisit an older full document every day as well, so changes affecting only
        # nil declarations can be picked up even when the CSV did not change.
        if older:
            pdfs.add(older[date.today().toordinal() % len(older)]["id"])
        for row in editions:
            try:
                import_published(
                    db,
                    archive,
                    row,
                    popolo,
                    aliases,
                    daily=daily,
                    check_pdf=row["id"] in pdfs,
                )
            except SOURCE_ERRORS as exc:
                exc.add_note(
                    f"Official register {row['id']} as at {row['publishedDate']}"
                )
                errors.append(exc)
    except SOURCE_ERRORS as exc:
        exc.add_note("Parliament register index")
        errors.append(exc)
    if not daily:
        from .interests_wayback import import_additional_editions

        try:
            import_additional_editions(db, archive, popolo, aliases)
        except SOURCE_ERRORS as exc:
            exc.add_note("Archived register chapters")
            errors.append(exc)
    from .interests_roster import recover_member_pages
    from .interests_supplement import import_supplements

    try:
        import_supplements(db, archive, popolo, aliases)
        recover_member_pages(db, archive, popolo, aliases, daily=daily)
    except SOURCE_ERRORS as exc:
        exc.add_note("Separate parliamentary register publications")
        errors.append(exc)
    reconcile_receipts(db)
    if errors:
        raise ExceptionGroup("Some register sources could not be updated", errors)
