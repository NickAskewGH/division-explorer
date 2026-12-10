"""Access the published XML volumes of Historic Hansard, including mixed-house series."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .historical_dates import correct
from .storage import Archive

INDEX = "https://raw.githubusercontent.com/econandrew/uk-hansard-archive-urls/master/urls.txt"
ARCHIVE_HOST = "www.hansard-archive.parliament.uk"


def volume_urls(archive: Archive) -> list[str]:
    urls = []
    for link in archive.fetch(INDEX).read_text().splitlines():
        parsed = urlsplit(link.strip())
        if parsed.hostname != ARCHIVE_HOST or not parsed.path.endswith(".zip"):
            continue
        path = unquote(parsed.path)
        if "/S5LV" not in path:
            urls.append(f"https://{ARCHIVE_HOST}{path}")
    return sorted(set(urls))


NUMBER = re.compile(
    r"\bdivision\s*(?:no|n[uo]m(?:ber)?)[\s.\[\]:-]*(\d{1,4})\b", re.IGNORECASE
)
DIVIDED = re.compile(
    r"\b(?:house|committee)\s+(?:(?:then|again|having|accordingly|immediately)\s+)?divided\b",
    re.IGNORECASE,
)
AYES = re.compile(r"\b(?:ayes?|yeas?)\b\s*[.,:;—-]*\s*(\d{1,3})\b", re.IGNORECASE)
NOES = re.compile(r"\b(?:noes|nays)\b\s*[.,:;—-]*\s*(\d{1,3})\b", re.IGNORECASE)
FOR = re.compile(
    r"\bfor\s+(?:the|it|going|leave|bringing|receiving|reading)\b[^\d;:]{0,55}[:, .—-]*(\d{1,3})\b",
    re.IGNORECASE,
)
AGAINST = re.compile(r"\bagainst\b[^\d;:]{0,50}[:, .—-]*(\d{1,3})\b", re.IGNORECASE)
MARGIN = re.compile(r"\bmajority\b[^\d.]{0,35}\s+(\d{1,3})\b", re.IGNORECASE)
MOTION = re.compile(
    r"\b(?:question (?:put|proposed)|motion made|amendment (?:proposed|moved)|resolved,? that|I beg to move)\b",
    re.IGNORECASE,
)
SIDE = re.compile(
    r"^(?:list\s+of\s+(?:the\s+)?)?(ayes?|yeas?|noes|nays|minority|majority)\W*$",
    re.IGNORECASE,
)
TELLER = re.compile(
    r"^\W*tellers?(?:\s+for\s+(?:the\s+)?(?:ayes|noes|majority|minority))?\s*[:.—-]*\s*",
    re.IGNORECASE,
)
BRACKET_TITLE = re.compile(r"^\[([^\]]{3,210})\]")


def _text(node: ET.Element) -> str:
    return " ".join(" ".join(node.itertext()).split())


def totals(text: str) -> tuple[int | None, int | None]:
    yes, no = AYES.search(text), NOES.search(text)
    if not yes or not no:
        yes, no = FOR.search(text), AGAINST.search(text)
    return (int(yes[1]), int(no[1])) if yes and no else (None, None)


@dataclass
class Roll:
    day: str
    locator: str
    title: str
    motion: str
    number: str | None = None
    ayes: int | None = None
    noes: int | None = None
    names: list[tuple[str, str]] = field(default_factory=list)
    reported: str = ""
    side: str | None = None
    tellers: set[int] = field(default_factory=set)
    previous_cell: dict[int, int] = field(default_factory=dict)
    references: set[str] = field(default_factory=set)


def _side(label: str, roll: Roll) -> str:
    if label.lower() in {"aye", "ayes", "yea", "yeas"}:
        return "Aye"
    if label.lower() in {"noes", "nays"}:
        return "No"
    if roll.ayes is not None and roll.noes is not None and roll.ayes != roll.noes:
        margin = MARGIN.search(roll.reported)
        if not margin or abs(roll.ayes - roll.noes) == int(margin[1]):
            return (
                "Aye"
                if (roll.ayes > roll.noes) == (label.lower() == "majority")
                else "No"
            )
    return label.title()


def read_table(roll: Roll, rows: list[list[str]]) -> None:
    for row in rows:
        for col, value in enumerate(row):
            if not value:
                continue
            side = SIDE.fullmatch(value)
            if side:
                roll.side = _side(side[1], roll)
                roll.tellers.clear()
                roll.previous_cell.clear()
                continue
            if not roll.side:
                continue
            teller = TELLER.match(value)
            if teller:
                roll.tellers.add(col)
                value = value[teller.end() :]
            if (
                not value
                or NUMBER.search(value)
                or value.startswith("[")
                or re.search(r"\b[ap]\.?m\.?$", value, re.IGNORECASE)
            ):
                continue
            if (
                col not in roll.tellers
                and col in roll.previous_cell
                and (
                    value.startswith("(")
                    or (
                        "," not in value
                        and roll.names[roll.previous_cell[col]][1].endswith(",")
                    )
                )
            ):
                index = roll.previous_cell[col]
                position, label = roll.names[index]
                roll.names[index] = (position, label + " " + value)
                continue
            if col in roll.tellers:
                parts = re.split(r"\s+and\b\s*|\s*&\s*", value, flags=re.IGNORECASE)
                for name in parts:
                    name = name.strip(" ,.;:—")
                    if name and len(name) < 120 and re.search(r"[A-Za-z]{2}", name):
                        roll.names.append((roll.side + " teller", name))
            elif (
                not value.startswith("(")
                and len(value) < 120
                and re.search(r"[A-Za-z]{2}", value)
                and ("," in value or len(value.split()) <= 9)
            ):
                roll.previous_cell[col] = len(roll.names)
                roll.names.append((roll.side, value))


def _rows(table: ET.Element) -> list[list[str]]:
    return [
        [_text(c) for c in row if c.tag in {"th", "td"}] for row in table.iter("tr")
    ]


def _units(
    node: ET.Element, titles: tuple[str, ...] = ()
) -> Iterator[tuple[ET.Element, tuple[str, ...]]]:
    if node.tag in {"section", "subsection"}:
        label = node.find("title")
        if label is not None:
            titles = (*titles, _text(label))
    for child in node:
        if child.tag in {"p", "table", "division"}:
            yield child, titles
        elif child.tag not in {
            "writtenanswers",
            "writtenstatements",
            "title",
            "date",
            "image",
            "col",
            "houselords",
        } and len(child):
            yield from _units(child, titles)


def parse_sitting(house: ET.Element, day: str, prefix: str) -> list[Roll]:
    output: list[Roll] = []
    current: Roll | None = None
    context = ""
    question = ""
    prev_section: tuple[str, ...] = ()
    last_was_table = False
    for seq, (unit, sections) in enumerate(_units(house), 1):
        anchor = unit.get("id") or f"{prefix}-{seq}"
        if sections != prev_section:
            current = None
            context = ""
            question = ""
            prev_section = sections
        title = (
            " — ".join(s for s in sections[-2:] if s) or context or "Commons division"
        )
        if unit.tag == "p":
            line = _text(unit)
            if not line:
                continue
            if head := BRACKET_TITLE.match(line):
                context = head[1].strip(" .—-").title()
                if not sections:
                    title = context
            # Historical narrative can contain a contemporary division within a long speech.
            signal = (
                list(DIVIDED.finditer(line)) if day < "1911" or len(line) < 1100 else []
            )
            portion = line[signal[-1].start() :] if signal else line
            yes, no = totals(portion)
            count_table = unit.find(".//table") is not None and len(line) < 390
            formal = (
                bool(signal)
                and (len(portion) < 950 or yes is not None)
                and (day < "1911" or yes is not None or len(portion) < 110)
            )
            has_counts = yes is not None and (
                formal or count_table or (len(line) < 125 and AYES.search(line))
            )
            if formal or has_counts:
                if (
                    current
                    and current.ayes is None
                    and (current.number or (not signal and not current.names))
                ):
                    current.ayes, current.noes = yes, no
                    current.reported += " " + line
                    current.motion = " ".join(
                        filter(None, (question or current.motion, portion))
                    )
                else:
                    extract = portion[:1050]
                    preceding = (
                        line[max(0, signal[-1].start() - 340) : signal[-1].start()]
                        if signal
                        else ""
                    )
                    detail = " ".join(filter(None, [question or preceding, extract]))
                    current = Roll(
                        day, anchor, title, detail, None, yes, no, reported=extract
                    )
                    output.append(current)
                last_was_table = False
            else:
                if MOTION.search(line):
                    question = line[:2200]
                if (
                    current
                    and current.ayes is not None
                    and (last_was_table or question == line)
                ):
                    current = None
                last_was_table = False
            # Some early roll lists are nested inside ordinary paragraphs.
            tables = unit.findall(".//table")
            if not tables:
                continue
        else:
            tables = [unit] if unit.tag == "table" else list(unit.iter("table"))
        for table in tables:
            rows = _rows(table)
            if not rows:
                continue
            first = [value for row in rows[:4] for value in row if value]
            num = next((m[1] for value in first if (m := NUMBER.search(value))), None)
            labelled = any(SIDE.fullmatch(value) for value in first)
            if (
                not labelled
                and not num
                and not (
                    current
                    and current.side
                    and (last_was_table or any("," in v for v in first))
                )
            ):
                continue
            if num and current and current.number and current.number != num:
                current = None
            if current is None:
                if not (num or labelled):
                    continue
                current = Roll(day, anchor, title, question, num)
                output.append(current)
            if num:
                current.number = num
            current.references.add(anchor)
            read_table(current, rows)
            last_was_table = True
    # The string 'House divided' can describe a past event in a quoted speech.
    # Publish only rows that have counted votes, an actual division number or a roll.
    return [r for r in output if r.number or r.names or r.ayes is not None]


def parse_volume(path: Path) -> list[Roll]:
    result: list[Roll] = []
    with ZipFile(path) as volume:
        for name in volume.namelist():
            if not name.lower().endswith(".xml"):
                continue
            with volume.open(name) as stream:
                for _, node in ET.iterparse(stream, events=("end",)):
                    if node.tag == "housecommons":
                        date_node = node.find("date")
                        encoded = (
                            date_node.get("format", "") if date_node is not None else ""
                        )
                        day = (
                            correct(encoded, _text(date_node))
                            if date_node is not None
                            else None
                        )
                        ranges = {
                            "S1V": (1803, 1820),
                            "S2V": (1820, 1830),
                            "S3V": (1830, 1891),
                            "S4V": (1892, 1908),
                            "S5C": (1909, 1981),
                            "S6C": (1981, 2005),
                        }
                        lower, upper = ranges.get(Path(name).name[:3], (1803, 2005))
                        if day and lower <= int(day[:4]) <= upper:
                            result.extend(
                                parse_sitting(
                                    node, day, Path(name).stem + "-" + encoded
                                )
                            )
                        node.clear()
                    elif node.tag in {
                        "houselords",
                        "writtenanswers",
                        "frontmatter",
                        "tablecontents",
                        "index",
                    }:
                        node.clear()
    return result


def _parse_to_cache(args: tuple[Path, Path]) -> str:
    import gzip
    import json
    import os
    from tempfile import NamedTemporaryFile

    src, target = args
    if target.is_file():
        return target.name
    rolls = parse_volume(src)
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        try:
            with gzip.GzipFile(
                fileobj=tmp, mode="wb", compresslevel=2, mtime=0
            ) as stream:
                for r in rolls:
                    item = [
                        r.day,
                        r.locator,
                        r.title,
                        r.motion,
                        r.number,
                        r.ayes,
                        r.noes,
                        r.names,
                    ]
                    stream.write(
                        (
                            json.dumps(item, ensure_ascii=False, separators=(",", ":"))
                            + "\n"
                        ).encode()
                    )
            tmp.flush()
            os.replace(tmp.name, target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return target.name


def stage(archive: Archive, urls: list[str]) -> list[tuple[str, Path]]:
    from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

    folder = archive.root / "historical-work" / "xml-v4"
    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        sources = list(pool.map(archive.fetch, urls))
    staged = [folder / (source.stem + ".jsonl.gz") for source in sources]
    missing = ((s, t) for s, t in zip(sources, staged, strict=True) if not t.exists())
    with ProcessPoolExecutor(max_workers=6) as pool:
        for index, _ in enumerate(pool.map(_parse_to_cache, missing, chunksize=3), 1):
            if index % 150 == 0:
                print(
                    f"Historic Hansard XML parsed: {index} additional volumes",
                    flush=True,
                )
    return list(zip(urls, staged, strict=True))
