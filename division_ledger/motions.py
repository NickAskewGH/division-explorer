"""Link Commons divisions to published motions and the question put in Hansard."""

from __future__ import annotations

import html
import json
import re
import sqlite3
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree as ET

import duckdb

from .storage import Archive, now

BULK = "https://pages.mysociety.org/parl-motion-detector/data/parliamentary_motions/latest/"
TRANSCRIPTS = "https://www.theyworkforyou.com/pwdata/scrapedxml/debates/"
API = "https://hansard-api.parliament.uk/"
PARSER_VERSION = "5"
INDEX_ROW = re.compile(
    r'href="debates(\d{4}-\d{2}-\d{2})([a-z]*)\.xml"[^\n]*?'
    r'<td align="right">(\d{4}-\d{2}-\d{2} \d{2}:\d{2})'
)
GID = re.compile(r"uk\.org\.publicwhip/debate/(\d{4}-\d{2}-\d{2})([a-z]*)\.[\d.]+$")
QUESTION = re.compile(
    r"^(?:(?:main |original )?q\s*uestions?(?:, as amended,)? (?:put|again put|being put|accordingly put)"
    r"|question,? that .{0,400}?, put (?:forthwith|accordingly)\b"
    r"|motion made,? and question (?:put|proposed)"
    r"|(?:amendment|motion) (?:proposed|moved)\b|(?:the |mr |madam )?"
    r"(?:deputy )?(?:speaker|chairman|chair) (?:then |forthwith )?put\b"
    r"|(?:it being\b|.{0,65}having elapsed since the commencement of proceedings\b)"
    r".{0,360}?\bput (?:forthwith )?the question\b)",
    re.IGNORECASE,
)
VOTE_MARK = re.compile(
    r"^(?:(?:the )?(?:house|committee)(?: having)? divided\b|(?:ayes|noes)[ :,]+\d"
    r"|division (?:no\.?\s*)?\d+\.?$|votes cast by members for constituencies in .{0,70}ayes\b"
    r"|the speaker having certified .{0,100} as relating exclusively\b|I think the (?:ayes|noes) have it\b"
    r"|(?:Order\. )?(?:once again, )?I ask the Serjeant at Arms to investigate (?:the |a )?delay in .{0,35}lobby\b"
    r"|whereupon the doors were (?:un)?locked\b)",
    re.IGNORECASE,
)
DIVISION_START = re.compile(
    r"^The (?:House|Committee) proceeded to a Division[ .:—–-]*$", re.IGNORECASE
)
CONTINUATION = re.compile(
    r"""^(?:That(?:\s|,)|\d{1,3}\.\s|[“‘"']?\(\s*(?:\d+[a-z]?|[a-z]|[ivx]+)?\s*\))""",
    re.IGNORECASE,
)
MOVE = re.compile(
    r"^(?:I beg to move\b|motion made,? and question proposed\b|amendment (?:proposed|moved)\b)",
    re.IGNORECASE,
)
AMEND = re.compile(r"\bamendment\b", re.IGNORECASE)
ORIGINAL = re.compile(r"\boriginal words\b|\bmain question\b", re.IGNORECASE)
AMEND_QUESTION = re.compile(
    r"\bthe amendment (?:be|is)\b|\bwords proposed to be (?:added|inserted)\b"
    r"|\bproposed words be (?:there )?(?:added|inserted)\b",
    re.IGNORECASE,
)
GENERIC_QUESTION = re.compile(
    r"^question put\s*(?:\([^)]*\))?[\s.,:—-]*$", re.IGNORECASE
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS motion_transcript_edition(
    held_on TEXT PRIMARY KEY, file_url TEXT NOT NULL, revision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS motion_transcript_question(
    held_on TEXT NOT NULL, number TEXT NOT NULL, division_gid TEXT NOT NULL,
    question_gid TEXT, question_text TEXT, question_url TEXT,
    context_gid TEXT, context_text TEXT, context_url TEXT, context_kind TEXT,
    PRIMARY KEY(held_on,number,division_gid)
);
CREATE TABLE IF NOT EXISTS motion_api_question(
    held_on TEXT NOT NULL, number TEXT NOT NULL, division_gid TEXT NOT NULL,
    question_gid TEXT NOT NULL, question_text TEXT NOT NULL, source_url TEXT NOT NULL,
    raw_url TEXT NOT NULL, PRIMARY KEY(held_on,number,division_gid)
);
CREATE TABLE IF NOT EXISTS motion_transcript_result(
    held_on TEXT NOT NULL, number TEXT NOT NULL, division_gid TEXT PRIMARY KEY,
    ayes INTEGER, noes INTEGER, heading_gid TEXT, heading_text TEXT, heading_url TEXT
);
CREATE TABLE IF NOT EXISTS division_motion_evidence(
    division_id TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL, motion_gid TEXT NOT NULL,
    title TEXT, text TEXT NOT NULL, source_url TEXT NOT NULL, hansard_url TEXT NOT NULL,
    raw_url TEXT NOT NULL, PRIMARY KEY(division_id,kind,source,motion_gid)
);
CREATE TABLE IF NOT EXISTS motion_projection(division_id TEXT PRIMARY KEY,text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS motion_source_status(
    source TEXT PRIMARY KEY, checked_at TEXT NOT NULL, result TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Passage:
    text: str
    gid: str
    official: str
    marked: bool = False


def hansard_day(day: str) -> str:
    return f"https://hansard.parliament.uk/Commons/{day}"


def _number(value: str) -> str:
    # Hansard sometimes prints a zero-padded division number (e.g. 010 on 7 June 2022).
    return (value.lstrip("0") or "0") if value.isdecimal() else value


def twfy(gid: str) -> str:
    return "https://www.theyworkforyou.com/debates/?id=" + gid.rsplit("/", 1)[-1]


def _official(url: str | None, day: str) -> str:
    if url and (urlsplit(url).hostname or "").endswith(".parliament.uk"):
        return url
    return hansard_day(day)


def _question(paras: list[Passage]) -> Passage | None:
    # Parliament can print the vote count between the actual question and division marker.
    end = len(paras)
    for i in range(end - 1, -1, -1):
        # The Speaker may investigate a delayed lobby or take a point of order
        # after voting has begun. The earlier question is still the one voted on.
        if DIVISION_START.fullmatch(paras[i].text):
            end = i
            break
        if QUESTION.match(paras[i].text):
            break
    while end and VOTE_MARK.match(paras[end - 1].text):
        end -= 1
    if not end:
        return None
    i = end - 1
    while i >= 0:
        p = paras[i]
        if QUESTION.match(p.text):
            return Passage("\n".join(q.text for q in paras[i:end]), p.gid, p.official)
        if not (p.marked or CONTINUATION.match(p.text)):
            if end < len(paras):
                # A brief exchange may interrupt the division before its count.
                # Require the explicit question with "That", and stop at any
                # intervening parliamentary outcome, new proposal, or long speech.
                for j in range(end - 2, max(-1, end - 4), -1):
                    interruption = paras[j + 1].text
                    if len(interruption) > 200 or re.search(
                        r"\b(?:question|motion|amendment|resolved|withdrawn|agreed|negatived)\b",
                        interruption,
                        re.IGNORECASE,
                    ):
                        break
                    if re.match(
                        r"^(?:Main )?Question put\b.{0,130}?\bThat\b",
                        paras[j].text,
                        re.IGNORECASE,
                    ):
                        return paras[j]
            return None
        if i == 0 or not (
            QUESTION.match(paras[i - 1].text)
            or paras[i - 1].marked
            or CONTINUATION.match(paras[i - 1].text)
        ):
            break
        i -= 1
    # Deferred divisions often print only the text of the motion, directly before the list.
    first = paras[i]
    if first.marked and re.match(r"^That\s", first.text, re.IGNORECASE):
        return Passage(
            "\n".join(q.text for q in paras[i:end]), first.gid, first.official
        )
    return None


def _proposals(paras: list[Passage]) -> list[tuple[bool, Passage]]:
    found = []
    for i, intro in enumerate(paras):
        if not MOVE.match(intro.text):
            continue
        parts = [intro.text]
        # Unmarked speech following a motion belongs to the debate. Collect only the
        # indented or marked proposal and require an explicit moving formula.
        for p in paras[i + 1 :]:
            if (
                not p.marked
                or MOVE.match(p.text)
                or QUESTION.match(p.text)
                or VOTE_MARK.match(p.text)
            ):
                break
            parts.append(p.text)
        if len(parts) == 1 and (not intro.marked or len(intro.text) > 1000):
            continue
        text = "\n".join(parts)
        amendment = bool(AMEND.search(intro.text))
        if not amendment and not re.search(r"\bThat\b", text, re.IGNORECASE):
            continue
        found.append((amendment, Passage(text, intro.gid, intro.official)))
    return found


def _context(
    question: Passage, main: list[Passage], amendments: list[Passage]
) -> tuple[str, Passage] | None:
    if ORIGINAL.search(question.text) and len(main) == 1:
        return "original_motion", main[0]
    if AMEND_QUESTION.search(question.text) and len(amendments) == 1:
        return "proposed_amendment", amendments[0]
    if GENERIC_QUESTION.fullmatch(question.text) and len(main) == 1 and not amendments:
        return "original_motion", main[0]
    return None


def _transcript(path: Path, day: str) -> list[tuple]:
    root = ET.parse(path).getroot()
    if root.tag != "publicwhip" or root.get("latest") == "no":
        raise ValueError(f"Expected the current Commons transcript for {day}")
    # Restrict potential antecedents to one debate heading. No individual division
    # inherits speeches, an entire debate, or another amendment from a previous vote.
    tail: deque[Passage] = deque(maxlen=200)
    main: list[Passage] = []
    amendments: list[Passage] = []
    rows = []
    heading: Passage | None = None
    previous_division = False
    for elem in root:
        if elem.tag.endswith("heading"):
            tail.clear()
            main.clear()
            amendments.clear()
            heading = Passage(
                " ".join("".join(elem.itertext()).split()),
                elem.get("id") or "",
                _official(elem.get("url"), day),
            )
        elif elem.tag == "speech":
            gid = elem.get("id") or ""
            official = _official(elem.get("url"), day)
            paras = []
            for p in elem:
                if p.tag not in {"p", "para"}:
                    # A table, list, or quotation can interrupt a question.
                    tail.clear()
                    paras.clear()
                    continue
                text = " ".join("".join(p.itertext()).split())
                if text:
                    paras.append(
                        Passage(
                            text,
                            gid,
                            official,
                            p.get("pwmotiontext") == "yes"
                            or p.get("class") == "indent",
                        )
                    )
            tail.extend(paras)
            if (
                previous_division
                and elem.get("nospeaker") == "true"
                and len(paras) >= 2
                and re.match(r"^That\b", paras[0].text, re.IGNORECASE)
                and all(p.marked or CONTINUATION.match(p.text) for p in paras[1:-1])
                and re.fullmatch(
                    r"Question accordingly (?:agreed to|negatived)\.",
                    paras[-1].text,
                    re.IGNORECASE,
                )
            ):
                # In some deferred divisions the motion and its disposition are
                # printed together immediately after the official division list.
                row = rows[-1]
                text = "\n".join(p.text for p in paras[:-1])
                rows[-1] = row[:3] + (paras[0].gid, text, paras[0].official) + row[6:]
            for is_amendment, proposal in _proposals(paras):
                (amendments if is_amendment else main).append(proposal)
        elif elem.tag == "division":
            gid, number = elem.get("id"), elem.get("divnumber")
            if gid and number and elem.get("divdate", day) == day:
                q = _question(list(tail))
                result = _context(q, main, amendments) if q else None
                kind, context = result or (None, None)
                tally = elem.find("divisioncount")
                rows.append(
                    (
                        day,
                        number,
                        gid,
                        q.gid if q else None,
                        q.text if q else None,
                        q.official if q else None,
                        context.gid if context else None,
                        context.text if context else None,
                        context.official if context else None,
                        kind,
                        tally.get("ayes") if tally is not None else None,
                        tally.get("noes") if tally is not None else None,
                        heading.gid if heading else None,
                        heading.text if heading else None,
                        heading.official if heading else None,
                    )
                )
            tail.clear()
            amendments.clear()
        previous_division = bool(
            elem.tag == "division"
            and rows
            and rows[-1][2] == elem.get("id")
            and rows[-1][4] is None
        )
    return rows


def _index(archive: Archive, daily: bool) -> dict[str, tuple[str, str]]:
    path = archive.fetch(TRANSCRIPTS, refresh=daily)
    versions: dict[str, tuple[str, str]] = {}
    for day, suffix, mtime in INDEX_ROW.findall(path.read_text()):
        if day not in versions or (len(suffix), suffix) > (
            len(versions[day][0]),
            versions[day][0],
        ):
            versions[day] = suffix, mtime
    if not versions:
        raise ValueError("Could not read the Commons transcript index")
    return versions


def _update_transcripts(
    db: sqlite3.Connection, archive: Archive, dates: set[str], daily: bool
) -> None:
    index = _index(archive, daily)
    seen = {
        day: (url, revision)
        for day, url, revision in db.execute("SELECT * FROM motion_transcript_edition")
    }
    pending = []
    for day in sorted(dates.intersection(index), reverse=True):
        suffix, mtime = index[day]
        url = f"{TRANSCRIPTS}debates{day}{suffix}.xml"
        revision = f"{PARSER_VERSION}/{mtime}"
        if seen.get(day) != (url, revision):
            changed = (
                day in seen
                and seen[day][0] == url
                and seen[day][1].split("/", 1)[-1] != mtime
            )
            pending.append((day, url, revision, changed))

    def extract(job: tuple[str, str, str, bool]):
        day, url, revision, refresh = job
        rows = _transcript(archive.fetch(url, refresh=refresh), day)
        return day, url, revision, rows

    with ThreadPoolExecutor(max_workers=5) as pool:
        for start in range(0, len(pending), 32):
            fetched = list(pool.map(extract, pending[start : start + 32]))
            with db:
                for day, url, revision, rows in fetched:
                    db.execute(
                        "DELETE FROM motion_transcript_question WHERE held_on=?", (day,)
                    )
                    db.executemany(
                        "INSERT INTO motion_transcript_question VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (row[:10] for row in rows),
                    )
                    db.execute(
                        "DELETE FROM motion_transcript_result WHERE held_on=?", (day,)
                    )
                    db.executemany(
                        "INSERT INTO motion_transcript_result VALUES(?,?,?,?,?,?,?,?)",
                        (row[:3] + row[10:] for row in rows),
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO motion_transcript_edition VALUES(?,?,?)",
                        (day, url, revision),
                    )
    with db:
        db.execute(
            "INSERT OR REPLACE INTO motion_source_status VALUES(?,?,?)",
            (
                "Commons Hansard via ParlParse",
                now(),
                f"{len(pending)} sitting transcripts updated",
            ),
        )


def _bulk(archive: Archive, daily: bool) -> list[tuple]:
    motions = archive.fetch(BULK + "motions.parquet", refresh=daily)
    links = archive.fetch(BULK + "division-links.csv", refresh=daily)
    with closing(duckdb.connect()) as catalog:
        data = catalog.execute(
            """SELECT l.division_gid,l.motion_gid,m.speech_id,m.motion_title,m.motion_text
            FROM read_csv(?) AS l LEFT JOIN read_parquet(?) AS m
            ON l.motion_gid=m.gid AND l.chamber=m.chamber WHERE l.chamber='house-of-commons'""",
            [str(links), str(motions)],
        ).fetchall()
    if not data or any(not row[4] for row in data):
        raise ValueError(
            "Missing linked parliamentary motions in publisher's Commons catalogue"
        )
    return data


def _api_debate(
    debate: dict, wanted: set[tuple[str, str]], raw_url: str
) -> list[tuple]:
    overview = debate["Overview"]
    day = overview["Date"][:10]
    if overview.get("House") != "Commons":
        return []
    slug = "".join(
        word[:1].upper() + word[1:] for word in re.findall(r"\w+", overview["Title"])
    )
    base = f"{hansard_day(day)}/debates/{overview['ExtId']}/{slug}"
    tail: deque[Passage] = deque(maxlen=200)
    rows = []
    for item in debate["Items"]:
        if item["ItemType"] == "Contribution":
            # Hansard groups multiple physical paragraphs in one contribution. Keep
            # boundaries so a member's closing remarks cannot become the motion.
            value = re.sub(
                r"</p>|<br\s*/?>", "\n\n", item.get("Value") or "", flags=re.IGNORECASE
            )
            gid = item.get("ExternalId") or ""
            for raw in re.split(r"\n\s*\n", value):
                text = " ".join(html.unescape(re.sub(r"<[^>]+>", "", raw)).split())
                if text:
                    tail.append(Passage(text, gid, base + "#contribution-" + gid))
        elif item["ItemType"] == "Division":
            number = _number(str(item.get("Value", "")).split("|")[0])
            if (day, number) in wanted:
                q = _question(list(tail))
                div_gid = item.get("ExternalId")
                if q and div_gid and q.gid:
                    rows.append(
                        (day, number, div_gid, q.gid, q.text, q.official, raw_url)
                    )
            tail.clear()
    return rows


def _update_api(
    db: sqlite3.Connection, archive: Archive, days: set[tuple[str, str]], daily: bool
) -> None:
    # Parliament's primary API can publish before the next nightly ParlParse edition.
    # Revisit recent debates, and retain previous successful editions through outages.
    end = date.today()
    start = (end - timedelta(days=45)).isoformat()
    wanted = {key for key in days if start <= key[0] <= end.isoformat()}
    if not wanted:
        return
    try:
        results = []
        total = 1
        while len(results) < total:
            params = {
                "queryParameters.house": "Commons",
                "queryParameters.startDate": start,
                "queryParameters.endDate": end.isoformat(),
                "queryParameters.take": "25",
                "queryParameters.skip": str(len(results)),
                "queryParameters.includeCommitteeDivisions": "false",
            }
            source = archive.fetch(
                API + "search/divisions.json?" + urlencode(params), refresh=daily
            )
            page = json.loads(source.read_bytes())
            total = int(page["TotalResultCount"])
            if total and not page["Results"]:
                raise ValueError("Incomplete Hansard division search")
            results.extend(page["Results"])
        if (
            len(results) != total
            or len({row["ExternalId"] for row in results}) != total
        ):
            raise ValueError("Hansard division search changed during pagination")
        by_debate: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for row in results:
            key = (row["Date"][:10], _number(str(row["Number"])))
            if (
                key in wanted
                and row["House"] == "Commons"
                and not row.get("IsCommitteeDivision")
                and row.get("DebateSectionExtId")
            ):
                by_debate[row["DebateSectionExtId"]].add(key)

        def fetch(item: tuple[str, set[tuple[str, str]]]) -> list[tuple]:
            gid, keys = item
            raw_url = f"{API}debates/debate/{gid}.json"
            return _api_debate(
                json.loads(archive.fetch(raw_url, refresh=daily).read_bytes()),
                keys,
                raw_url,
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            extracted = [
                row for group in pool.map(fetch, by_debate.items()) for row in group
            ]
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
        result = f"Hansard API update incomplete ({error}). Used the Commons transcript archive."
    else:
        result = f"{len(extracted)} recent Commons questions in {len(by_debate)} debate sections"
        with db:
            db.execute(
                "DELETE FROM motion_api_question WHERE held_on BETWEEN ? AND ?",
                (start, end.isoformat()),
            )
            db.executemany(
                "INSERT INTO motion_api_question VALUES(?,?,?,?,?,?,?)", extracted
            )
    with db:
        db.execute(
            "INSERT OR REPLACE INTO motion_source_status VALUES(?,?,?)",
            ("UK Parliament Hansard API", now(), result),
        )


def _resolve_bulk(
    rows: list[tuple], by_gid: dict[str, set[tuple[str, str]]], archive: Archive
) -> dict[str, tuple[str, str]]:
    # A revised transcript may move the division to another column. Follow the
    # publisher's explicit GID redirects. A shared date or nearest column is ambiguous.
    resolved = {}
    redirects: dict[str, dict[str, set[str]]] = {}
    for division_gid, *_ in rows:
        gid = division_gid
        visited = set()
        while gid not in by_gid and gid not in visited:
            visited.add(gid)
            match = GID.fullmatch(gid)
            if not match:
                break
            day, suffix = match.groups()
            file_url = f"{TRANSCRIPTS}debates{day}{suffix}.xml"
            if file_url not in redirects:
                try:
                    root = ET.parse(archive.fetch(file_url)).getroot()
                except HTTPError as error:
                    if error.code not in {404, 410}:
                        raise
                    redirects[file_url] = {}
                    break
                links: dict[str, set[str]] = defaultdict(set)
                for node in root:
                    old, new = node.get("oldgid"), node.get("newgid")
                    if (
                        node.tag == "gidredirect"
                        and old
                        and new
                        and node.get("matchtype") in {"perfectmatch", "changes"}
                    ):
                        links[old].add(new)
                    if (
                        node.tag == "division"
                        and (div_gid := node.get("id"))
                        and (number := node.get("divnumber"))
                    ):
                        by_gid.setdefault(div_gid, set()).add(
                            (node.get("divdate") or day, _number(number))
                        )
                redirects[file_url] = links
            if gid in by_gid:
                break
            destinations = redirects[file_url].get(gid, set())
            if len(destinations) != 1:
                break
            gid = next(iter(destinations))
        if len(by_gid.get(gid, ())) == 1:
            resolved[division_gid] = next(iter(by_gid[gid]))
    return resolved


def _publish(db: sqlite3.Connection, archive: Archive, bulk: list[tuple]) -> None:
    ids: dict[tuple[str, str], set[str]] = defaultdict(set)
    for key, day, num in db.execute(
        "SELECT id,held_on,number FROM division WHERE number IS NOT NULL"
    ):
        ids[(day, _number(num))].add(key)
    canonical = {}
    for pair, keys in ids.items():
        preferred = (
            {k for k in keys if k.startswith("commons:")}
            or {k for k in keys if k.startswith("publicwhip:")}
            or keys
        )
        if len(preferred) == 1:
            canonical[pair] = next(iter(preferred))
    by_gid: dict[str, set[tuple[str, str]]] = defaultdict(set)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='historical_gid'").fetchone():
        for gid, day, num, target in db.execute(
            """SELECT h.source_gid,h.held_on,h.number,d.id FROM historical_gid h
               LEFT JOIN division d ON d.id=h.division_id WHERE h.source_gid IS NOT NULL"""
        ):
            by_gid[gid].add((day, _number(num)))
            if (
                target
                and target.startswith("commons:")
                and not canonical.get((day, _number(num)), "").startswith("commons:")
            ):
                canonical[(day, _number(num))] = target
    # Some official vote dates and the Hansard publication date differ (including
    # 1/2 December 2026). A nearby number alone can recur between sessions.
    official: dict[tuple[str, int, int], list[tuple[date, str]]] = defaultdict(list)
    for (
        key,
        day,
        num,
        ayes,
        noes,
    ) in db.execute("""SELECT id,held_on,number,official_ayes,official_noes FROM division
            WHERE id LIKE 'commons:%' AND official_ayes IS NOT NULL AND official_noes IS NOT NULL"""):
        official[(_number(num), ayes, noes)].append((date.fromisoformat(day), key))
    nearby: dict[tuple[str, str], set[str]] = defaultdict(set)
    for day, num, ayes, noes in db.execute(
        "SELECT held_on,number,ayes,noes FROM motion_transcript_result"
    ):
        if (
            ayes is not None
            and noes is not None
            and not canonical.get((day, _number(num)), "").startswith("commons:")
            and not any(
                k.startswith("commons:") for k in ids.get((day, _number(num)), ())
            )
        ):
            observed = date.fromisoformat(day)
            nearby[(day, _number(num))].update(
                k
                for d, k in official[(_number(num), ayes, noes)]
                if abs((observed - d).days) <= 7
            )
    canonical.update(
        (pair, next(iter(matches)))
        for pair, matches in nearby.items()
        if len(matches) == 1
    )
    evidence = []
    proposed: dict[str, dict[str, str]] = defaultdict(dict)
    for row in db.execute("""SELECT q.*, e.file_url FROM motion_transcript_question q
                          JOIN motion_transcript_edition e USING(held_on)"""):
        day, num, gid, qid, question, q_url, cid, context, c_url, kind, raw_url = row
        pair = (day, _number(num))
        by_gid[gid].add(pair)
        key = canonical.get(pair)
        if not key:
            continue
        if question:
            evidence.append(
                (
                    key,
                    "question_put",
                    "Commons Hansard via ParlParse",
                    qid,
                    None,
                    question,
                    twfy(qid),
                    q_url,
                    raw_url,
                )
            )
            proposed[key]["question"] = question
        if context:
            evidence.append(
                (
                    key,
                    kind,
                    "Commons Hansard via ParlParse",
                    cid,
                    None,
                    context,
                    twfy(cid),
                    c_url,
                    raw_url,
                )
            )
            proposed[key][kind] = context
    for (
        day,
        num,
        gid,
        title,
        url,
        file_url,
    ) in db.execute("""SELECT r.held_on,r.number,r.heading_gid,
                r.heading_text,r.heading_url,e.file_url FROM motion_transcript_result r
                JOIN motion_transcript_edition e USING(held_on) WHERE r.heading_gid IS NOT NULL"""):
        if gid and title and (key := canonical.get((day, _number(num)))):
            evidence.append(
                (
                    key,
                    "debate_heading",
                    "Commons Hansard via ParlParse",
                    gid,
                    title,
                    title,
                    twfy(gid),
                    url,
                    file_url,
                )
            )
    for day, num, _, gid, question, url, file_url in db.execute(
        "SELECT * FROM motion_api_question"
    ):
        if key := canonical.get((day, _number(num))):
            evidence.append(
                (
                    key,
                    "question_put",
                    "UK Parliament Hansard API",
                    gid,
                    None,
                    question,
                    url,
                    url,
                    file_url,
                )
            )
            proposed[key]["question"] = question
    known_days = {day for day, _ in canonical}
    eligible = [
        r
        for r in bulk
        if r[0] in by_gid
        or ((match := GID.fullmatch(r[0])) and match.group(1) in known_days)
    ]
    pairs = _resolve_bulk(eligible, by_gid, archive)
    for div_gid, gid, speech, title, text in bulk:
        pair = pairs.get(div_gid)
        if pair and (key := canonical.get(pair)):
            evidence.append(
                (
                    key,
                    "linked_motion",
                    "mySociety Parliamentary motions",
                    gid,
                    title,
                    text,
                    twfy(speech),
                    hansard_day(pair[0]),
                    BULK + "motions.parquet",
                )
            )
            proposed[key]["linked"] = text
    values = {}

    def words(value: str) -> str:
        return " ".join(value.casefold().split()).rstrip(".")

    for key, parts in proposed.items():
        value = parts.get("linked") or parts["question"]
        for name, label in (
            ("original_motion", "Original motion"),
            ("proposed_amendment", "Proposed amendment"),
        ):
            if (
                name in parts
                and words(parts[name]) not in words(value)
                and words(value) not in words(parts[name])
            ):
                value += f"\n\n{label}\n{parts[name]}"
        values[key] = value
    # Touch only blank ledger fields or text previously populated by this module.
    # Source withdrawals and recanonicalisation also remove our old projections.
    with db:
        db.execute("DELETE FROM division_motion_evidence")
        db.executemany(
            "INSERT OR IGNORE INTO division_motion_evidence VALUES(?,?,?,?,?,?,?,?,?)",
            evidence,
        )
        count = db.execute(
            "SELECT COUNT(*) FROM division_motion_evidence WHERE kind='linked_motion'"
        ).fetchone()[0]
        db.execute(
            "INSERT OR REPLACE INTO motion_source_status VALUES(?,?,?)",
            (
                "mySociety Parliamentary motions",
                now(),
                f"{count}/{len(bulk)} published Commons division links matched",
            ),
        )
        old = dict(db.execute("SELECT division_id,text FROM motion_projection"))
        current = dict(db.execute("SELECT id,motion FROM division"))
        managed = {
            key: value
            for key, value in values.items()
            if key in current
            and (not current[key] or (key in old and current[key] == old[key]))
        }
        db.executemany(
            "UPDATE division SET motion=? WHERE id=?",
            [(value, key) for key, value in managed.items() if current[key] != value],
        )
        db.executemany(
            "UPDATE division SET motion=NULL WHERE id=? AND motion=?",
            [(key, value) for key, value in old.items() if key not in values],
        )
        db.execute("DELETE FROM motion_projection")
        db.executemany("INSERT INTO motion_projection VALUES(?,?)", managed.items())


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    db.executescript(SCHEMA)
    bulk = _bulk(archive, daily)
    modern = db.execute("""SELECT held_on,number FROM division
                        WHERE id LIKE 'commons:%' OR id LIKE 'publicwhip:%'""").fetchall()
    days = {day for day, _ in modern}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='historical_gid'").fetchone():
        published = {
            (day, _number(n))
            for day, n in db.execute(
                "SELECT held_on,number FROM historical_gid WHERE coalesce(source_gid,'')!=''"
            )
        }
        days.update(day for day, _ in published)
        # Results can appear on a different sitting date even when there were no
        # other Commons Votes entries on that date.
        official = db.execute(
            "SELECT held_on,number FROM division WHERE id LIKE 'commons:%'"
        )
        missing_days = {d for d, n in official if (d, _number(n)) not in published}
        for d in missing_days:
            sitting = date.fromisoformat(d)
            days.update(
                (sitting + timedelta(days=offset)).isoformat()
                for offset in range(-7, 8)
            )
    _update_transcripts(db, archive, days, daily)
    _update_api(db, archive, set(modern), daily)
    _publish(db, archive, bulk)
