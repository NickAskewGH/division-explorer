"""Check for original declarations where a Commons term spans an omitted member page."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode

from .interests import SOURCE_ERRORS
from .interests_archive import MembersInEdition
from .interests_missing import MEMBER_PAGES
from .interests_supplement import html_text, statements, store
from .storage import Archive

MAY_2022_INDEX = (
    "https://web.archive.org/web/20240815152423id_/"
    "https://publications.parliament.uk/pa/cm/cmregmem/220516/contents.htm"
)


def recover_member_pages(
    db: sqlite3.Connection,
    archive: Archive,
    popolo: dict[str, Any],
    aliases: dict[str, str],
    *,
    daily: bool,
) -> None:
    with db:
        db.executemany(
            """INSERT OR IGNORE INTO register_roster_check (edition_id,member_id,original_url,status)
               VALUES(?,?,?,'awaiting source check')""",
            (("register:archive:" + day, mid, url) for day, mid, url in MEMBER_PAGES),
        )
        db.execute("""UPDATE register_roster_check AS c SET status='recovered',recovered_url=(
            SELECT s.source_url FROM register_supplement_member m JOIN register_supplement s
            ON s.edition_id=m.edition_id AND s.source_url=m.source_url
            WHERE m.edition_id=c.edition_id AND m.member_id=c.member_id AND s.kind LIKE 'member%' LIMIT 1)
            WHERE c.status!='recovered' AND EXISTS(
            SELECT 1 FROM register_supplement_member m JOIN register_supplement s
            ON s.edition_id=m.edition_id AND s.source_url=m.source_url
            WHERE m.edition_id=c.edition_id AND m.member_id=c.member_id AND s.kind LIKE 'member%')""")
        db.execute("""UPDATE register_roster_check AS c SET status='no matching heading in archived volume',
            detail=(SELECT s.source_url FROM register_supplement s WHERE s.edition_id=c.edition_id
                    AND s.kind='member-pdf' LIMIT 1), next_check_on=NULL
            WHERE status!='recovered' AND EXISTS (SELECT 1 FROM register_supplement s
            WHERE s.edition_id=c.edition_id AND s.kind='member-pdf' AND
            (SELECT count(*) FROM register_printed_roster p WHERE p.edition_id=s.edition_id
              AND p.source_url=s.source_url)>600)
            AND NOT EXISTS (SELECT 1 FROM register_printed_roster p WHERE p.edition_id=c.edition_id
              AND p.member_id=c.member_id)""")
    # The only archive capture of this full PDF is truncated. The original
    # contents still give a complete list of published individual member pages.
    links = {
        name.casefold()
        for name in re.findall(
            r'href=["\']([^"\']+_[^"\']+\.htm)["\']',
            html_text(archive.fetch(MAY_2022_INDEX)),
            re.IGNORECASE,
        )
    }
    if len(links) > 600:
        with db:
            for mid, original in db.execute(
                "SELECT member_id,original_url FROM register_roster_check WHERE edition_id='register:archive:2022-05-16' AND status!='recovered'"
            ).fetchall():
                if original.rsplit("/", 1)[1].casefold() not in links:
                    db.execute(
                        """UPDATE register_roster_check SET status='not listed in published index',
                       detail=?,next_check_on=NULL WHERE edition_id='register:archive:2022-05-16' AND member_id=?""",
                        (MAY_2022_INDEX, mid),
                    )
    today = datetime.now(UTC).date()
    # Contemporary updates have already completed before this historical pass. Space
    # outstanding archive requests over daily runs and honour upstream throttling.
    pending = db.execute(
        """SELECT edition_id,member_id,original_url,checked_on FROM register_roster_check
        WHERE status IN ('awaiting source check','no archived copy found','retry pending')
        AND (next_check_on IS NULL OR next_check_on<=?)
        ORDER BY coalesce(next_check_on,''),edition_id,member_id LIMIT ?""",
        (today.isoformat(), 8 if daily else len(MEMBER_PAGES)),
    ).fetchall()
    lookups: dict[str, MembersInEdition] = {}
    for edition, mid, original, last in pending:
        status = "no archived copy found"
        detail = None
        recovered = None
        retry = 180
        throttled = False
        try:
            target = original.removeprefix("https://")
            url = "https://archive.org/wayback/available?" + urlencode({"url": target})
            info = json.loads(archive.fetch(url, refresh=last is not None).read_bytes())
            closest = info.get("archived_snapshots", {}).get("closest")
            if closest:
                stamp = closest["timestamp"]
                replay = (
                    closest["url"]
                    .replace("http://web.archive.org", "https://web.archive.org", 1)
                    .replace("/" + stamp + "/", "/" + stamp + "id_/", 1)
                )
                if not replay.startswith("https://web.archive.org/web/"):
                    raise ValueError("Unexpected archive replay address")
                day = edition.rsplit(":", 1)[-1]
                if day not in lookups:
                    lookups[day] = MembersInEdition(popolo, day, aliases)
                lookup = lookups[day]
                names: dict[str, str] = {}
                rows = list(
                    statements(
                        html_text(archive.fetch(replay)),
                        replay,
                        "member",
                        lookup,
                        names,
                    )
                )
                if {mid} != names.keys() or not rows:
                    raise ValueError(
                        "Published page does not identify this member and a declaration"
                    )
                store(db, archive, day, "member", replay, lookup)
                status = "recovered"
                recovered = replay
        except SOURCE_ERRORS as exc:
            throttled = isinstance(exc, HTTPError) and exc.code == 429
            status = "retry pending"
            detail = str(exc)[:300]
            retry = 1
        with db:
            db.execute(
                """UPDATE register_roster_check SET status=?,checked_on=?,next_check_on=?,
                recovered_url=?,detail=? WHERE edition_id=? AND member_id=? AND original_url=?""",
                (
                    status,
                    today.isoformat(),
                    None if recovered else (today + timedelta(days=retry)).isoformat(),
                    recovered,
                    detail,
                    edition,
                    mid,
                    original,
                ),
            )
        if throttled:
            break
