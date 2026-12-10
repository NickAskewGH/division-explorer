"""Reconcile the published alphabetical index, including divisions absent from available XML."""

from __future__ import annotations

import html
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

from .historical_archive import Roll, parse_sitting
from .historical_names import Roster
from .historical_store import SOURCE, Divisions
from .storage import Archive

INDEX = "https://api.parliament.uk/historic-hansard/divisions/"
LINK = re.compile(
    r"""href=["'](/historic-hansard/commons/(\d{4})/([a-z]{3})/(\d{2})/[^"']+/division_(\d+))["']"""
)
TAG = re.compile(r"<[^>]+>")
TR = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.DOTALL | re.IGNORECASE)
CELL = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.DOTALL | re.IGNORECASE)
TITLE = re.compile(
    r"""<td\s+class=["']title["'][^>]*>(.*?)</td>""", re.DOTALL | re.IGNORECASE
)
BLOCK = re.compile(
    r"""(<p\b[^>]*>.*?</p>|<div\s+class=['"]division['"][^>]*>.*?</div>)""",
    re.DOTALL | re.IGNORECASE,
)
TABLE = re.compile(r"<table\b[^>]*>(.*?)</table>", re.DOTALL | re.IGNORECASE)
NUM = re.compile(r"""id=['"]division_(\d+)['"]""")
PERMALINK = re.compile(
    r"""<a\b[^>]*class=['"][^'"]*permalink[^'"]*['"][^>]*>.*?</a>""",
    re.DOTALL | re.IGNORECASE,
)


def plain(text: str) -> str:
    return " ".join(html.unescape(TAG.sub(" ", text)).split())


def index_rows(archive: Archive) -> list[tuple[str, str, str, str]]:
    first = archive.fetch(INDEX).read_text()
    letters = re.findall(r"""<span class='letter-nav'><a href="([a-z])">""", first)
    pages = [first] + [archive.fetch(INDEX + c).read_text() for c in letters]
    by_url = {}
    for page in pages:
        principal = ""
        for row in TR.findall(page):
            label = TITLE.search(row)
            if label and plain(label[1]):
                principal = plain(label[1])
            subtitle = re.search(
                r"""<td\s+class=["']division_section["'][^>]*>(.*?)</td>""",
                row,
                re.DOTALL | re.IGNORECASE,
            )
            title = " — ".join(
                filter(None, (principal, plain(subtitle[1]) if subtitle else None))
            )
            for link, year, month, day, num in LINK.findall(row):
                date = (
                    datetime.strptime(f"{year}-{month}-{day}", "%Y-%b-%d")
                    .date()
                    .isoformat()
                )
                url = urljoin(INDEX, link)
                by_url[url] = (date, num, title or "Commons division " + num, url)
    return list(by_url.values())


def parse_html(page: str, date: str, label: str) -> list[Roll]:
    house = ET.Element("housecommons")
    section = ET.SubElement(house, "section")
    heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", page, re.DOTALL | re.IGNORECASE)
    ET.SubElement(section, "title").text = (
        plain(heading[1]) if heading and label.startswith("Commons division") else label
    )
    for match in BLOCK.finditer(page):
        block = match[0]
        if block.startswith("<p"):
            ET.SubElement(section, "p", id=f"p-{match.start()}").text = plain(
                PERMALINK.sub(" ", block)
            )
        else:
            anchor = NUM.search(block)
            div = ET.SubElement(
                section,
                "division",
                id=(f"division_{anchor[1]}" if anchor else f"block-{match.start()}"),
            )
            for raw in TABLE.findall(block):
                table = ET.SubElement(div, "table")
                for row in TR.findall(raw):
                    tr = ET.SubElement(table, "tr")
                    for text in CELL.findall(row):
                        value = plain(text)
                        # A few printed division numbers contain OCR substitutions (e.g. 8O for 80).
                        value = re.sub(
                            r"(\bDivision\s+No\.?\s*)([0-9OoIl]{1,4})\b",
                            lambda m: (
                                m[1] + m[2].translate(str.maketrans("OoIl", "0011"))
                            ),
                            value,
                            flags=re.IGNORECASE,
                        )
                        ET.SubElement(tr, "td").text = value
    return parse_sitting(house, date, "html-" + date)


def linked_roll(page: str, day: str, title: str, number: str) -> Roll | None:
    rolls = parse_html(page, day, title)
    anchor = "division_" + number
    found = [r for r in rolls if anchor in r.references]
    if not found:
        found = [r for r in rolls if r.number == number]
    if len(found) != 1 or not (found[0].names or found[0].ayes is not None):
        return None
    return found[0]


def load(
    db: sqlite3.Connection, archive: Archive, divisions: Divisions, roster: Roster
) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS historical_index(
        source_url TEXT PRIMARY KEY,division_id TEXT,held_on TEXT NOT NULL,number TEXT NOT NULL,title TEXT)""")
    rows = index_rows(archive)
    digest = f"v3:{len(rows)}"
    if db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?", (INDEX, digest)
    ).fetchone():
        return
    missing = []
    links = []
    for day, num, title, url in rows:
        match = [r for r in divisions.days.get(day, []) if r[1] == num]
        if len(match) == 1:
            key = match[0][0]
            links.append((url, key, day, num, title))
        else:
            missing.append((day, num, title, url))
    with db:
        db.executemany(
            "INSERT OR REPLACE INTO historical_index VALUES(?,?,?,?,?)", links
        )
        db.executemany(
            """UPDATE division SET source_url=?,
            title=CASE WHEN lower(title) LIKE '%orders of the day%' OR title='Commons division' THEN ? ELSE title END
            WHERE id=? AND source=?""",
            ((url, title, key, SOURCE) for url, key, _, _, title in links),
        )
    print(
        f"Historic Hansard index: {len(rows)} numbered notices, {len(missing)} need original pages",
        flush=True,
    )

    db.execute(
        """CREATE TABLE IF NOT EXISTS historical_missing_page(source_url TEXT PRIMARY KEY,detail TEXT)"""
    )

    def get(
        row: tuple[str, str, str, str],
    ) -> tuple[tuple[str, str, str, str], Path | None]:
        # Some published index links were already broken when Parliament froze the historic site.
        for candidate in (row[3].rsplit("/division_", 1)[0], row[3]):
            try:
                return row, archive.fetch(candidate)
            except HTTPError as exc:
                if exc.code not in {404, 410}:
                    raise
        return row, None

    with ThreadPoolExecutor(max_workers=6) as pool:
        for (day, num, title, url), page in pool.map(get, missing):
            roll = (
                linked_roll(page.read_text(errors="replace"), day, title, num)
                if page
                else None
            )
            if roll:
                roll.locator = "division_" + num
            with db:
                if page is None:
                    db.execute(
                        "INSERT OR REPLACE INTO historical_missing_page VALUES(?,?)",
                        (url, "Published index links to a missing original page"),
                    )
                key = divisions.publish(roll, url, roster, url) if roll else None
                if roll is None:
                    db.execute(
                        "INSERT OR REPLACE INTO historical_evidence VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                        ("", url, "division_" + num, day, num, title, None),
                    )
                db.execute(
                    "INSERT OR REPLACE INTO historical_index VALUES(?,?,?,?,?)",
                    (url, key, day, num, title),
                )
    with db:
        db.execute(
            "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)", (INDEX, digest)
        )
