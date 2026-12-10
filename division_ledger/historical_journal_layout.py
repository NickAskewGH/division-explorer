"""Read the two printed Journal columns separately where the supplied OCR joins them."""

from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree as ET

from .journals import question


def _words(line: ET.Element) -> list[tuple[str, int, int]]:
    result = []
    for word in line.findall("WORD"):
        coords = word.get("coords", "").split(",")
        if len(coords) == 4 and all(t.lstrip("-").isdigit() for t in coords):
            left, bottom, right, _ = map(int, coords)
            result.append((word.text or "", (left + right) // 2, bottom))
    return result


def context(
    path: Path, targets: dict[int, list[tuple[int, int]]]
) -> dict[tuple[int, int], tuple[str, str]]:
    """Return local debate wording and the question immediately preceding each reviewed marker."""
    out = {}
    previous_right = ""
    for leaf, o in enumerate(
        el for _, el in ET.iterparse(path, events=("end",)) if el.tag == "OBJECT"
    ):
        if leaf not in targets and leaf + 1 not in targets:
            o.clear()
            continue
        half = int(o.get("width", "0")) // 2
        lines = o.findall(".//LINE")
        rawlines = [
            " ".join(w.text or "" for w in line.findall("WORD")) for line in lines
        ]
        columns: list[list[tuple[int, str]]] = [[], []]
        for line in lines:
            words = _words(line)
            for side in (0, 1):
                run = [w for w in words if int(w[1] >= half) == side]
                if run:
                    columns[side].append(
                        (
                            sorted(w[2] for w in run)[len(run) // 2],
                            " ".join(w[0] for w in run),
                        )
                    )
        for c in columns:
            c.sort()
        raw = "\n".join(rawlines)
        for item, offset in targets.get(leaf, []):
            n = raw.count("\n", 0, offset)
            index = len(rawlines[n][: offset - raw.rfind("\n", 0, offset) - 1].split())
            words = _words(lines[n])
            if index >= len(words):
                continue
            _, x, y = words[index]
            side = int(x >= half)
            before = (
                previous_right if side == 0 else "\n".join(s for _, s in columns[0])
            )
            before += "\n" + "\n".join(
                s for baseline, s in columns[side] if baseline < y - 25
            )
            block = before[-1600:]
            motion = question(block)
            motion = re.split(
                r"\b(?:and )?the house (?:having |had )?continued to sit",
                motion,
                flags=re.IGNORECASE,
            )[0].strip(" :;,.")
            motion = re.sub(
                r"\s+(?:The|And|And the)$", "", motion, flags=re.IGNORECASE
            ).strip(" :;,.")
            out[leaf, item] = (" ".join(block.split()), motion)
        previous_right = "\n".join(s for _, s in columns[1])[-1600:]
        o.clear()
    return out
