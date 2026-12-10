"""Join consecutive Commons terms across elections and party changes."""

from __future__ import annotations

from collections import defaultdict
from datetime import date


def intervals(roles, aliases):
    by_person = defaultdict(list)
    for role in roles:
        member = aliases.get(role["person_id"])
        if member and (start := role.get("start_date")):
            by_person[member].append(
                (
                    start,
                    role.get("end_date"),
                    role.get("start_reason") or "",
                    role.get("end_reason") or "",
                )
            )
    for member, terms in by_person.items():
        periods = []
        previous_reason = ""
        for start, end, start_reason, end_reason in sorted(
            terms, key=lambda t: (t[0], t[1] or "9999")
        ):
            if periods:
                previous_start, previous_end = periods[-1]
                continues = previous_end is None or start <= previous_end
                if previous_end and not continues:
                    if len(previous_end) == len(start) == 10:
                        gap = (
                            date.fromisoformat(start) - date.fromisoformat(previous_end)
                        ).days
                        election = (
                            previous_reason.startswith("general_election")
                            or previous_reason == "dissolution"
                        )
                        # Nineteenth-century polling for a general election spanned several weeks.
                        continues = gap <= 1 or (
                            gap <= 90
                            and election
                            and start_reason.startswith("general_election")
                        )
                    else:
                        continues = start[:4] == previous_end[:4]
                if continues:
                    if previous_end and (not end or end >= previous_end):
                        periods[-1] = (previous_start, end)
                        previous_reason = end_reason
                    continue
            periods.append((start, end))
            previous_reason = end_reason
        for start, end in periods:
            yield member, start, end
