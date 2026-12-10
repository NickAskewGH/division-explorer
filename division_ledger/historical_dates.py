"""Validate Historic Hansard's machine-readable dates against printed sitting headers."""

from __future__ import annotations

import calendar
import re
from datetime import date

_MONTHS = {n[:3].lower(): i for i, n in enumerate(calendar.month_name) if n}
_MONTH = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?", re.IGNORECASE
)
_YEAR = re.compile(r"(?<!\d)(?:18|19|20)\d{2}(?!\d)")
_DAY = re.compile(r"(?<!\d)([1-3]?\d)(?:st|nd|rd|th)?(?!\d)", re.IGNORECASE)
_WEEK = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*", re.IGNORECASE)


def correct(encoded: str, printed: str) -> str | None:
    try:
        raw = date.fromisoformat(encoded)
        if not 1803 <= raw.year <= 2005:
            raw = None
    except ValueError:
        raw = None
    label = re.sub(r"<[^>]+>", " ", printed)
    year = _YEAR.search(label)
    month = _MONTH.search(label)
    day = _DAY.search(label[: year.start()] + label[year.end() :] if year else label)
    if year and month and day:
        try:
            candidate = date(int(year[0]), _MONTHS[month[1].lower()], int(day[1]))
            weekday = _WEEK.search(label)
            if (
                candidate != raw
                and raw
                and weekday
                and raw.strftime("%a").lower() == weekday[1].lower()
                and candidate.strftime("%a").lower() != weekday[1].lower()
            ):
                return raw.isoformat()
            if 1803 <= candidate.year <= 2005:
                return candidate.isoformat()
        except ValueError:
            pass
    return raw.isoformat() if raw else None
