"""Resolve printed division lists against representatives actually serving on the sitting date."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from functools import lru_cache

from .commons import PEOPLE
from .storage import Archive

_TITLES = re.compile(
    r"\b(?:right|rt|honourable|hon|hn|honble|the|mrs|mr|miss|ms|sir|dr|dame|lady|lord|viscount(?:ess)?|earl|baron(?:ess)?|duchess|duke|capt(?:ain)?|major|maj|lieut(?:enant)?|lt|brig(?:adier)?|col(?:onel)?|gen(?:eral)?|commander|com|cdr|admiral|ald(?:erman)?|rev|esq|bt)\b",
    re.IGNORECASE,
)
_PARENS = re.compile(r"\(([^)]*)\)")


@lru_cache(maxsize=200000)
def simple(text: str) -> str:
    latin = (
        unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    )
    return " ".join(re.findall(r"[a-z]+", latin))


def forenames(text: str) -> list[str]:
    return _TITLES.sub(" ", simple(text)).split()


@lru_cache(maxsize=200000)
def split_name(label: str) -> tuple[str, tuple[str, ...], str]:
    areas = _PARENS.findall(label)
    label = _PARENS.sub(" ", label)
    if "," in label:
        family, given = label.split(",", 1)
        family = simple(family)
        first = forenames(given)
    else:
        parts = forenames(label)
        if not parts:
            return "", (), ""
        if len(parts) > 1 and len(parts[-1]) == 1:
            family, first = parts[0], parts[1:]
        else:
            family, first = parts[-1], parts[:-1]
    return family, tuple(first), simple(areas[-1]) if areas else ""


class Roster:
    def __init__(self, db: sqlite3.Connection, archive: Archive):
        aliases = dict(db.execute("SELECT alias_id,member_id FROM member_alias"))
        people = json.loads(archive.fetch(PEOPLE).read_bytes())["persons"]
        names: dict[str, set[tuple[str, tuple[str, ...]]]] = defaultdict(set)
        for p in people:
            ident = aliases.get("pw:" + p["id"].rsplit("/", 1)[-1])
            if not ident:
                continue
            for n in p.get("other_names", []):
                if n.get("family_name"):
                    names[ident].add(
                        (
                            simple(n["family_name"]),
                            tuple(forenames(n.get("given_name", ""))),
                        )
                    )
        self.years: dict[int, dict[str, list[tuple]]] = defaultdict(
            lambda: defaultdict(list)
        )
        rows = db.execute(
            "SELECT member_id,starts,ends,party,constituency FROM member_term WHERE starts IS NOT NULL"
        )
        for ident, start, end, party, area in rows:
            end = end or "2099-12-31"
            if start[:4].isdigit() and end[:4].isdigit():
                for family, first in names[ident]:
                    entry = (start, end, ident, first, party, area, simple(area or ""))
                    for year in range(int(start[:4]), min(int(end[:4]), 2005) + 1):
                        self.years[year][family].append(entry)

        self.resolve = lru_cache(maxsize=160000)(self._resolve)

    def _resolve(
        self, day: str, label: str
    ) -> tuple[str | None, str | None, str | None]:
        family, first, area = split_name(label)
        entries = self.years.get(int(day[:4]), {}).get(family, [])
        active = [r for r in entries if r[0] <= day <= r[1]]
        if first:
            # First initials alone can be shared by multiple MPs. Confirm among serving members.
            initials = "".join(word[0] for word in first)

            def compatible(other: tuple[str, ...]) -> bool:
                if not other or other[0][0] != first[0][0]:
                    return False
                if len(first[0]) > 1 and len(other[0]) > 1 and other[0] != first[0]:
                    return False
                known = "".join(word[0] for word in other)
                return known.startswith(initials) or initials.startswith(known)

            active = [r for r in active if compatible(r[3])]
        if len({r[2] for r in active}) > 1 and area:
            by_seat = [
                r
                for r in active
                if area == r[6] or (len(area) > 3 and area in r[6].split())
            ]
            if by_seat:
                active = by_seat
        records = {(r[2], r[4], r[5]) for r in active}
        if len(records) == 1:
            return next(iter(records))
        return None, None, None
