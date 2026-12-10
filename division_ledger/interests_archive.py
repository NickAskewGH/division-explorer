"""Import the complete pre-XML HTML editions mirrored by mySociety."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from collections import defaultdict
from collections.abc import Iterator
from html import unescape
from pathlib import Path
from typing import Any

from .interests import Entry, historic_entry

SPLIT_PAGES = re.compile(r'<page url="([^"]+)"[^>]*>', re.IGNORECASE)
ROWS = re.compile(
    r"<tr\b[^>]*>(.*?)(?=</tr>|<tr\b|</table>|$)", re.IGNORECASE | re.DOTALL
)
CELLS = re.compile(r"<td\b[^>]*>(.*?)(?=</td>|<td\b|$)", re.IGNORECASE | re.DOTALL)
HEADING = re.compile(r"^([^,]+),\s*(.+?)\s*\((.+)\)\s*$")


def plain(value: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())


def normal(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold().replace("&", " and "))
    return "".join(c for c in value if c.isalnum())


class MembersInEdition:
    """Resolve by a unique contemporary Commons seat or family name plus given name."""

    def __init__(
        self, popolo: dict[str, Any], published: str, aliases: dict[str, str]
    ) -> None:
        self.seats: dict[str, set[str]] = defaultdict(set)
        self.names: dict[str, set[str]] = defaultdict(set)
        self.surnames: dict[str, set[str]] = defaultdict(set)
        self.former: dict[tuple[str, str], set[str]] = defaultdict(set)
        earliest = str(int(published[:4]) - 2)
        posts = {
            p["id"]: p["area"]["name"]
            for p in popolo["posts"]
            if p.get("organization_id") == "house-of-commons"
        }
        people = {p["id"]: p for p in popolo["persons"]}
        for term in popolo["memberships"]:
            pid, post = term.get("person_id"), term.get("post_id")
            end = term.get("end_date", "9999")
            if (
                not pid
                or post not in posts
                or term.get("start_date", "0000") > published
                or end < earliest
            ):
                continue
            key = f"pw:{pid.rsplit('/', 1)[-1]}"
            mid = aliases.get(key, key)
            seat = normal(posts[post])
            current = end >= published
            if current:
                self.seats[seat].add(mid)
            for name in people[pid].get("other_names", ()):
                given, surname = name.get("given_name"), name.get("family_name")
                if alternate := name.get("name"):
                    first, separator, last = alternate.rpartition(" ")
                    if separator:
                        key = normal(last + "," + first)
                        if current:
                            self.names[key].add(mid)
                            self.surnames[normal(last)].add(mid)
                        else:
                            self.former[seat, key].add(mid)
                if given and surname:
                    if current:
                        self.surnames[normal(surname)].add(mid)
                    for first in {given, given.split()[0]}:
                        key = normal(surname + "," + first)
                        if current:
                            self.names[key].add(mid)
                        else:
                            self.former[seat, key].add(mid)

    def resolve(self, surname: str, given: str, seat: str) -> str:
        surname = re.sub(
            r"\s+(?:Junior|Jnr)$", "", surname.strip(), flags=re.IGNORECASE
        )
        occupants = self.seats.get(normal(seat), set())
        given = re.sub(
            r"\b(?:Rt\.?\s*Hon\.?|Sir|Dame|Dr|Miss|Mrs|Ms|Mr|the Rev|Rev)\b\.?\s*",
            "",
            given,
            flags=re.IGNORECASE,
        ).strip()
        for first in (given, given.split()[0] if given else ""):
            candidates = self.names.get(normal(surname + "," + first), set())
            if len(agreed := candidates & occupants) == 1:
                return next(iter(agreed))
            if len(candidates) == 1:
                return next(iter(candidates))
        if len(sitting := occupants & self.surnames.get(normal(surname), set())) == 1:
            return next(iter(sitting))
        # The separately published family register continued listing some MPs for
        # several months after a death, resignation, or by-election.
        for first in (given, given.split()[0] if given else ""):
            former = self.former.get(
                (normal(seat), normal(surname + "," + first)), set()
            )
            if len(former) == 1:
                return next(iter(former))
        # Keep an unresolved heading searchable without joining two people by surname.
        fingerprint = hashlib.sha256(
            normal(surname + "," + given + "," + seat).encode()
        ).hexdigest()[:24]
        return "register-person:" + fingerprint


def html_entries(
    path: Path, lookup: MembersInEdition, members: dict[str, str]
) -> Iterator[Entry]:
    content = path.read_bytes().decode("cp1252", errors="replace")
    split = SPLIT_PAGES.split(content)[1:]
    for url, page in zip(split[::2], split[1::2], strict=True):
        yield from chapter_entries(url, page, lookup, members)


def chapter_entries(
    url: str, page: str, lookup: MembersInEdition, members: dict[str, str]
) -> Iterator[Entry]:
    member = None
    category = ""
    for row in ROWS.findall(page):
        cells = [plain(cell) for cell in CELLS.findall(row)]
        if not any(cells):
            continue
        if any("parliamentary copyright" in cell.casefold() for cell in cells) and any(
            "prepared" in cell.casefold() for cell in cells
        ):
            break
        heading = (
            HEADING.fullmatch(cells[0]) if cells and "<b>" in row.casefold() else None
        )
        if heading:
            surname, given, seat = heading.groups()
            member = lookup.resolve(surname.strip(), given, seat)
            members[member] = f"{given} {surname.title()}"
            category = ""
        elif member and len(cells) >= 2 and re.fullmatch(r"\d+\.?", cells[0]):
            category = " ".join(cells[1:]).strip()
        elif member:
            description = " ".join(c for c in cells if c)
            source = url.replace(
                "http://www.publications.parliament.uk/",
                "https://publications.parliament.uk/",
            )
            yield historic_entry(
                member, category, description, source, {"row_html": row, "chapter": url}
            )


def pdf_nil_headings(text: str) -> Iterator[tuple[str, str, str, str]]:
    """Clear an edition's nil returns only after every heading parses successfully."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.strip().casefold() not in {"nil", "nil."}:
            continue
        preceding: list[str] = []
        for previous in reversed(lines[max(0, index - 6) : index]):
            value = previous.strip()
            if not value or value.isdecimal():
                continue
            preceding.insert(0, value)
            heading = " ".join(preceding)
            match = HEADING.fullmatch(heading)
            if match:
                yield heading, match[1], match[2], match[3]
                break
        else:
            raise ValueError(
                f"Unrecognised nil-return heading before line {index}: {preceding!r}"
            )


def import_document(
    db: sqlite3.Connection,
    edition: str,
    published: str,
    url: str,
    path: Path,
    popolo: dict[str, Any],
    aliases: dict[str, str],
) -> None:
    import subprocess

    previous = db.execute(
        "SELECT content_hash FROM register_document WHERE edition_id=?", (edition,)
    ).fetchone()
    digest = path.name.split(".", 1)[0]
    if previous and previous[0] == digest:
        with db:
            db.execute(
                """INSERT OR IGNORE INTO register_member
                SELECT edition_id, member_id, source_name FROM register_nil_return WHERE edition_id=?""",
                (edition,),
            )
        return
    text = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"], check=True, capture_output=True
    ).stdout.decode("utf-8")
    lookup = MembersInEdition(popolo, published, aliases)
    records = [
        (lookup.resolve(surname, given, seat), heading)
        for heading, surname, given, seat in pdf_nil_headings(text)
    ]
    if not records and "Register of Members" not in text:
        raise ValueError(f"Unreadable register document {edition}")
    with db:
        db.executemany("INSERT OR IGNORE INTO member(id,name) VALUES(?,?)", records)
        db.execute(
            """DELETE FROM register_member WHERE edition_id=? AND member_id IN
            (SELECT member_id FROM register_nil_return WHERE edition_id=?) AND member_id NOT IN
            (SELECT i.member_id FROM register_entry e JOIN interest i ON i.id=e.interest_id WHERE e.edition_id=?)""",
            (edition, edition, edition),
        )
        db.execute("DELETE FROM register_nil_return WHERE edition_id=?", (edition,))
        db.executemany(
            "INSERT INTO register_nil_return VALUES(?,?,?,?)",
            ((edition, mid, name, url) for mid, name in records),
        )
        db.executemany(
            "INSERT OR IGNORE INTO register_member VALUES(?,?,?)",
            ((edition, mid, name) for mid, name in records),
        )
        db.execute(
            "INSERT OR REPLACE INTO register_document VALUES(?,?,?)",
            (edition, url, digest),
        )
