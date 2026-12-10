"""Surviving chapter-level captures of editions later replaced at the same URL."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from typing import Any

from .interests import put_edition
from .interests_archive import MembersInEdition, chapter_entries, plain
from .storage import Archive

PRINTED_REGISTER = (
    "1975-11-01",
    "https://hansard.parliament.uk/Commons/1975-11-28/debates/354f8268-4dfd-4b65-a558-7774c6fd98b2/RegisterOfMembersInterests",
    "The first printed register was published on 28 November 1975. No open full-volume copy was recovered.",
)
OCTOBER_1997_INDEX = (
    "1997-10-31",
    "https://web.archive.org/web/19980215231037id_/http://www.parliament.the-stationery-office.co.uk:80/pa/cm199798/cmregmem/memi02.htm",
    "The 1997 contents survive. The recovered member chapters at these addresses were revised in 1998.",
)


def import_additional_editions(
    db: sqlite3.Connection,
    archive: Archive,
    popolo: dict[str, Any],
    aliases: dict[str, str],
) -> None:
    from datetime import date

    from .interests_captures import ARCHIVED_REGISTERS, INDEX_ONLY

    archive.fetch(OCTOBER_1997_INDEX[1])
    gaps = [PRINTED_REGISTER, OCTOBER_1997_INDEX]
    printed = (
        (
            "1996-03-31",
            "https://publications.parliament.uk/pa/cm199798/cmregmem/memi01.htm",
        ),
        (
            "1997-01-31",
            "https://publications.parliament.uk/pa/cm199697/cmwib/wb970322/note.htm",
        ),
        (
            "1999-01-31",
            "https://publications.parliament.uk/pa/cm199899/cmjournal/255/ix001.htm",
        ),
        (
            "2001-01-31",
            "https://publications.parliament.uk/pa/cm200001/cmregmem/memi01.htm",
        ),
        (
            "2001-11-26",
            "https://publications.parliament.uk/pa/cm200102/cmregmem/memi01.htm",
        ),
    )
    gaps.extend(
        (
            dt,
            url,
            "Parliament documents this printed edition. A complete open copy has not been recovered.",
        )
        for dt, url in printed
    )
    for published, index_url in INDEX_ONLY:
        archive.fetch(index_url)
        gaps.append(
            (
                published,
                index_url,
                "The index survives. No date-matched member chapter was recovered.",
            )
        )
    with db:
        db.executemany("INSERT OR REPLACE INTO register_index_only VALUES(?,?,?)", gaps)
    for published, prepared, index_url, prefixes in ARCHIVED_REGISTERS:
        chapters = {
            n: f"https://web.archive.org/web/{stamp}id_/{prefix}memi{n:02}.htm"
            for prefix, numbers in prefixes.items()
            for n, stamp in numbers.items()
        }
        # A chapter without a surviving contemporary index can establish the printed
        # preparation date. Its registration dates and donor text remain usable.
        source_url = index_url or chapters[min(chapters)]
        source_path = archive.fetch(source_url)
        chapter_ids = sorted(chapters)
        basis = "printed preparation date; contemporary index unavailable"
        if index_url:
            index = source_path.read_text("cp1252", errors="replace")
            display = date.fromisoformat(published).strftime("%d %B %Y").lstrip("0")
            if display not in plain(index):
                raise ValueError(
                    f"Unexpected as-at date for archived register {published}"
                )
            chapter_ids = sorted(
                {
                    int(s)
                    for s in re.findall(r"memi(\d{2})\.htm", index, re.IGNORECASE)
                    if int(s) >= 3
                }
            )
            basis = "as-at date on contemporary index"
        printed = date.fromisoformat(prepared).strftime("%d %B %Y").lstrip("0")
        names: dict[str, str] = {}
        lookup = MembersInEdition(popolo, published, aliases)
        rows = []
        audit = []
        hashes = [source_path.name]
        edition = "register:archive:" + published
        for number in chapter_ids:
            if number not in chapters:
                audit.append((edition, f"memi{number:02}", None, "no matching capture"))
                continue
            url = chapters[number]
            path = archive.fetch(url)
            page = path.read_text("cp1252", errors="replace")
            if f"Prepared {printed}" not in plain(page):
                raise ValueError(
                    f"Wrong version of chapter {number} for register {published}"
                )
            entries = list(chapter_entries(url, page, lookup, names))
            if not entries:
                raise ValueError(f"No member entries in chapter {url}")
            rows.extend(entries)
            hashes.append(path.name)
            audit.append((edition, f"memi{number:02}", url, "acquired"))
        put_edition(
            db,
            edition,
            published,
            source_url,
            source_path,
            names,
            rows,
            content_hash=hashlib.sha256("\n".join(hashes).encode()).hexdigest(),
        )
        with db:
            db.execute("DELETE FROM register_index_only WHERE as_at=?", (published,))
            db.execute(
                "INSERT OR REPLACE INTO register_archive_dating VALUES(?,?,?,?)",
                (edition, basis, prepared, index_url),
            )
            db.executemany(
                "INSERT OR REPLACE INTO register_archived_chapter VALUES(?,?,?,?)",
                audit,
            )
