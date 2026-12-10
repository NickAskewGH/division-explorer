"""Parliament's former separate family-employment register and missing member pages."""

from __future__ import annotations

import gzip
import json
import re
import sqlite3
import subprocess
from collections import defaultdict
from collections.abc import Iterator
from html import escape
from itertools import groupby
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .interests import (
    SOURCE_ERRORS,
    Entry,
    historic_entry,
    historic_nil_returns,
    xml_groups,
)
from .interests_archive import HEADING, MembersInEdition, plain
from .storage import Archive

FAMILY = "Family members employed and remunerated through parliamentary allowances"
PARSER_VERSION = "3"
MARCH_2012_VOLUME = (
    "https://web.archive.org/web/20120329055551id_/"
    "http://www.publications.parliament.uk:80/pa/cm/cmregmem/120305/120305.pdf"
)
JANUARY_2015_VOLUME = (
    "https://web.archive.org/web/20150205173046id_/"
    "http://www.publications.parliament.uk/pa/cm/cmregmem/911/911.pdf"
)
MARCH_2012_LATER_CAPTURE = (
    "https://web.archive.org/web/20161025152605id_/"
    "http://www.publications.parliament.uk/pa/cm/cmregmem/120305/part2.htm"
)
BLOCK = re.compile(
    r"<(h[1-4]|p)\b([^>]*?)(?<!/)>(.*?)</\1\s*>", re.IGNORECASE | re.DOTALL
)
END = re.compile(
    r'<(?:div|footer)\b[^>]*(?:id|class)=["\'][^"\']*(?:footer|publication-footer|bottomNav)',
    re.IGNORECASE,
)


def html_text(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith(b"\x1f\x8b"):
        data = gzip.decompress(data)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def statements(
    page: str, url: str, kind: str, lookup: MembersInEdition, members: dict[str, str]
) -> Iterator[Entry]:
    body = END.split(page, maxsplit=1)[0]
    paragraphs: list[tuple[str, str, str, str]] = []
    member = None
    heading = ""
    category = FAMILY if kind == "family" else ""
    for match in BLOCK.finditer(body):
        tag, _, inner = match.groups()
        text = plain(inner)
        if not text:
            continue
        if (
            member
            and kind == "member"
            and tag.casefold() == "p"
            and "<strong" in inner.casefold()
        ):
            # From 2015 the formatted original repeats the roster heading and
            # prints category headings as STRONG paragraphs.
            if text.casefold() == heading.casefold():
                continue
            if re.fullmatch(
                r"<strong\b[^>]*>.*</strong>", inner.strip(), re.IGNORECASE | re.DOTALL
            ) and (
                label := re.fullmatch(
                    r"\d{1,2}\.\s+((?:\([ab]\)\s*)?[A-Z].{2,145}?)", text
                )
            ):
                category = label[1]
                continue
        if tag.lower().startswith("h"):
            label = (
                HEADING.fullmatch(text)
                if kind == "family" or tag.casefold() == "h2"
                else None
            )
            if label:
                heading = text
                member = lookup.resolve(label[1], label[2], label[3])
                members[member] = f"{label[2]} {label[1].title()}"
                category = FAMILY if kind == "family" else ""
            elif (
                member
                and kind == "member"
                and re.match(r"(?:\d+[.)]\s*|\([ab]\)\s*)", text)
            ):
                category = re.sub(r"^\d+[.)]\s*", "", text)
            elif member and kind == "member" and tag.casefold() == "h3":
                # Some official pages put a declaration or nil return inside H3.
                paragraphs.append((member, heading, category, match[0]))
            elif member:
                member = None
        elif member:
            paragraphs.append((member, heading, category, match[0]))
    if paragraphs:
        # Historical address, donor-status, receipt and registration fields are distinct
        # paragraphs before 2015. Group the related paragraphs using the XML rules.
        for (mid, name, section), records in groupby(
            paragraphs, key=lambda row: (row[0], row[1], row[2])
        ):
            fields = []
            original = {}
            for _, _, _, source in records:
                node = ElementTree.Element("item")
                node.text = plain(source)
                fields.append(node)
                original[node] = source
            for group in xml_groups(fields):
                text = " ".join(item.text or "" for item in group)
                raw = {
                    "member_heading": name,
                    "category": section,
                    "source_url": url,
                    "paragraphs": [original[item] for item in group],
                }
                yield historic_entry(mid, section, text, url, raw)
        return
    if kind == "family":
        # Early editions use unclosed P tags, nested bold for member headings, and
        # one UL per declaration. Consecutive ULs can belong to the same member.
        for token in re.finditer(
            r"(?P<entry><ul\b[^>]*>.*?</ul\s*>)|"
            r"(?P<label><b\b[^>]*>(?:(?!<ul\b|<p\b).){1,600}?</b>\s*(?:</b>)?)",
            body,
            re.IGNORECASE | re.DOTALL,
        ):
            value = plain(token[0])
            if token.lastgroup == "label":
                if label := HEADING.fullmatch(value):
                    member = lookup.resolve(label[1], label[2], label[3])
                    heading = value
                    members[member] = f"{label[2]} {label[1].strip().title()}"
            elif member and value:
                yield historic_entry(
                    member,
                    FAMILY,
                    value,
                    url,
                    {
                        "member_heading": heading,
                        "source_url": url,
                        "entry_html": token[0],
                    },
                )


def pdf_section_html(heading: str, section: list[str]) -> str:
    elements = [f"<h2>{escape(heading)}</h2>"]
    paragraphs: list[str] = []

    def flush() -> None:
        if paragraphs:
            elements.append("<p>" + escape(" ".join(paragraphs)) + "</p>")
            paragraphs.clear()

    for line in section:
        value = line.strip()
        if value.isdigit():
            continue
        if re.match(r"^\d{1,2}\.\s+[A-Z]", value):
            flush()
            elements.append(f"<h3>{escape(value)}</h3>")
        elif not value:
            flush()
        else:
            if re.match(
                r"^(?:Name of donor|Address of donor|Amount of donation|Date of (?:receipt|acceptance)|Donor status|\(Registered)\b",
                value,
                re.IGNORECASE,
            ):
                flush()
            paragraphs.append(value)
    flush()
    return "".join(elements)


def pdf_statements(
    text: str,
    url: str,
    lookup: MembersInEdition,
    members: dict[str, str],
    known: set[str],
    kind: str = "member",
    roster: dict[str, str] | None = None,
) -> Iterator[Entry]:
    # This printed register has members present in neither its HTML index nor
    # mySociety's snapshot. Match every Part 1 heading against the sitting roster.
    parts = re.split(r"^\s*Part 2\s*$", text, maxsplit=1, flags=re.MULTILINE)
    if kind == "family" and len(parts) != 2:
        raise ValueError("Missing family-employment section in printed register")
    part = parts[-1] if kind == "family" else parts[0]
    lines = part.splitlines()
    headings: list[tuple[int, int, str, str]] = []
    for i, line in enumerate(lines):
        heading = line.strip()
        content_start = i + 1
        if (
            "," in heading
            and "(" in heading
            and ")" not in heading
            and len(heading) < 140
        ):
            for continuation in lines[i + 1 : i + 3]:
                heading += " " + continuation.strip()
                content_start += 1
                if ")" in continuation:
                    break
        if label := HEADING.fullmatch(heading):
            mid = lookup.resolve(label[1], label[2], label[3])
            if mid.startswith(("mnis:", "pw:")):
                headings.append((i, content_start, mid, heading))
                if roster is not None:
                    roster[mid] = heading
    if not headings:
        raise ValueError("The printed register contains no recognised Commons headings")
    for at, (start, content_start, mid, heading) in enumerate(headings):
        if mid in known:
            continue
        end = headings[at + 1][0] if at + 1 < len(headings) else len(lines)
        section = lines[content_start:end]
        for entry in statements(
            pdf_section_html(heading, section), url, kind, lookup, members
        ):
            entry.raw["printed_section"] = "\n".join(lines[start:end])
            yield entry


def import_version(kind: str) -> str:
    return "5" if kind.endswith("-pdf") else PARSER_VERSION


def store(
    db: sqlite3.Connection,
    archive: Archive,
    published: str,
    kind: str,
    url: str,
    lookup: MembersInEdition,
) -> None:
    edition = "register:archive:" + published
    state = db.execute(
        "SELECT content_hash FROM register_supplement WHERE edition_id=? AND source_url=?",
        (edition, url),
    ).fetchone()
    path = archive.fetch(url)
    digest = import_version(kind) + ":" + path.name.split(".", 1)[0]
    if state and state[0] == digest:
        return
    members: dict[str, str] = {}
    roster: dict[str, str] = {}
    if kind.endswith("-pdf"):
        known = {
            r[0]
            for r in db.execute(
                """SELECT DISTINCT i.member_id FROM register_entry e JOIN interest i ON i.id=e.interest_id
               WHERE e.edition_id=? AND (json_type(e.raw_json,'$.items')='array'
               OR EXISTS (SELECT 1 FROM register_supplement s WHERE s.edition_id=e.edition_id
                   AND s.kind='member' AND s.source_url=json_extract(e.raw_json,'$.source_url')))""",
                (edition,),
            )
        }
        pdf = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"], check=True, capture_output=True
        )
        rows = list(
            pdf_statements(
                pdf.stdout.decode(),
                url,
                lookup,
                members,
                known if kind == "member-pdf" else set(),
                kind.split("-")[0],
                roster,
            )
        )
    else:
        rows = list(statements(html_text(path), url, kind, lookup, members))
    if kind != "member-pdf" and (not rows or not members):
        raise ValueError(f"Empty {kind} supplement for {published} at {url}")
    # A recovered government page sometimes has an alternative filename for an MP
    # already present in the XML. Preserve its original while avoiding duplicate events.
    if kind == "member":
        duplicate = {
            m
            for m in members
            if db.execute(
                """SELECT 1 FROM interest i JOIN register_entry e ON e.interest_id=i.id
                   WHERE e.edition_id=? AND i.member_id=? AND json_type(e.raw_json,'$.items')='array' LIMIT 1""",
                (edition, m),
            ).fetchone()
        }
        rows = [entry for entry in rows if entry.member not in duplicate]
        members = {m: n for m, n in members.items() if m not in duplicate}
    previous_members: set[str] = set()
    with db:
        db.execute(
            "INSERT OR IGNORE INTO register_edition VALUES(?,?,?)",
            (edition, published, url),
        )
        if state:
            db.execute(
                """INSERT OR IGNORE INTO register_replaced_entry
                   SELECT edition_id,?,interest_id,raw_json FROM register_supplement_entry
                   WHERE edition_id=? AND source_url=?""",
                (state[0], edition, url),
            )
            db.execute(
                """DELETE FROM register_entry WHERE edition_id=?
                   AND json_extract(raw_json,'$.source_url')=?""",
                (edition, url),
            )
            db.execute(
                "DELETE FROM register_supplement_entry WHERE edition_id=? AND source_url=?",
                (edition, url),
            )
            previous_members = {
                r[0]
                for r in db.execute(
                    "SELECT member_id FROM register_supplement_member WHERE edition_id=? AND source_url=?",
                    (edition, url),
                )
            }
            db.execute(
                "DELETE FROM register_supplement_member WHERE edition_id=? AND source_url=?",
                (edition, url),
            )
            db.executemany(
                """DELETE FROM register_member WHERE edition_id=? AND member_id=?
                   AND NOT EXISTS (SELECT 1 FROM register_supplement_member s
                     WHERE s.edition_id=register_member.edition_id AND s.member_id=register_member.member_id)
                   AND NOT EXISTS (SELECT 1 FROM interest i JOIN register_entry e ON e.interest_id=i.id
                     WHERE i.member_id=register_member.member_id AND e.edition_id=register_member.edition_id)""",
                ((edition, m) for m in previous_members - members.keys()),
            )
        db.executemany("INSERT OR IGNORE INTO member VALUES(?,?)", members.items())
        if roster:
            db.execute(
                "DELETE FROM register_printed_roster WHERE edition_id=? AND source_url=?",
                (edition, url),
            )
            db.executemany(
                "INSERT INTO register_printed_roster VALUES(?,?,?,?)",
                ((edition, mid, url, heading) for mid, heading in roster.items()),
            )
        db.executemany(
            "INSERT OR IGNORE INTO register_member VALUES(?,?,?)",
            ((edition, m, n) for m, n in members.items()),
        )
        db.executemany(
            "INSERT OR IGNORE INTO register_supplement_member VALUES(?,?,?,?)",
            ((edition, url, m, n) for m, n in members.items()),
        )
        db.executemany(
            "INSERT OR IGNORE INTO interest VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (r.fields() for r in rows),
        )
        data = [
            (r.key, json.dumps(r.raw, ensure_ascii=False, separators=(",", ":")))
            for r in rows
        ]
        db.executemany(
            "INSERT OR IGNORE INTO register_entry VALUES(?,?,?)",
            ((edition, k, src) for k, src in data),
        )
        db.executemany(
            "INSERT OR REPLACE INTO register_supplement_entry VALUES(?,?,?,?)",
            ((edition, url, k, src) for k, src in data),
        )
        db.execute(
            "INSERT OR REPLACE INTO register_supplement VALUES(?,?,?,?,?)",
            (edition, url, kind, digest, len(rows)),
        )
        if kind.startswith("member"):
            historic_nil_returns(db, edition)
        if state:
            db.execute(
                """DELETE FROM interest WHERE id IN (
                   SELECT interest_id FROM register_replaced_entry WHERE edition_id=? AND content_hash=?)
                   AND NOT EXISTS (SELECT 1 FROM register_entry WHERE interest_id=interest.id)""",
                (edition, state[0]),
            )
            db.executemany(
                """DELETE FROM member WHERE id=? AND id LIKE 'register-person:%'
                   AND NOT EXISTS (SELECT 1 FROM register_member r WHERE r.member_id=member.id)
                   AND NOT EXISTS (SELECT 1 FROM interest i WHERE i.member_id=member.id)""",
                ((m,) for m in previous_members - members.keys()),
            )


def import_supplements(
    db: sqlite3.Connection,
    archive: Archive,
    popolo: dict[str, Any],
    aliases: dict[str, str],
) -> None:
    from .interests_supplement_sources import AUDIT_VOLUMES, FAMILY_FILES, MEMBER_FILES

    with db:
        db.execute(
            """INSERT OR REPLACE INTO register_supplement_gap VALUES(?,?,?,?)""",
            (
                "register:archive:2014-03-21",
                "family",
                "https://publications.parliament.uk/pa/cm/cmregmem/contents1314.htm",
                "Parliament indexes 10 and 24 March with no separate Part 2 listed for 21 March. The mirror has identical Part 1 entries on 21 and 24 March.",
            ),
        )
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for day, url in FAMILY_FILES.items():
        groups[day].append(("family", url))
    for day, urls in MEMBER_FILES.items():
        groups[day].extend(("member", url) for url in urls)
    groups["2012-03-05"].append(("family", MARCH_2012_LATER_CAPTURE))
    groups["2012-03-05"].append(("member-pdf", MARCH_2012_VOLUME))
    groups["2015-01-26"].append(("family-pdf", JANUARY_2015_VOLUME))
    for day, url in AUDIT_VOLUMES.items():
        groups[day].append(("member-pdf", url))
    errors = []
    for published, items in sorted(groups.items()):
        pending = [
            (kind, url)
            for kind, url in items
            if not db.execute(
                "SELECT 1 FROM register_supplement WHERE edition_id=? AND source_url=? AND content_hash LIKE ?",
                ("register:archive:" + published, url, import_version(kind) + ":%"),
            ).fetchone()
        ]
        if not pending:
            continue
        lookup = MembersInEdition(popolo, published, aliases)
        for kind, url in pending:
            try:
                store(db, archive, published, kind, url, lookup)
            except SOURCE_ERRORS as exc:
                exc.add_note(url)
                errors.append(exc)
    if errors:
        raise ExceptionGroup("Supplementary Commons register sources", errors)
