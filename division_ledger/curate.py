"""Include, exclude or reset one industry link for a parliamentary division."""

import argparse
import sqlite3
from contextlib import closing
from urllib.parse import urlsplit

from .storage import connect, now


def annotate(
    db: sqlite3.Connection,
    division: str,
    code: str,
    action: str,
    note: str = "",
    source: str = "",
) -> None:
    if not db.execute("SELECT 1 FROM division WHERE id=?", (division,)).fetchone():
        raise ValueError(f"Unknown division {division}")
    if not db.execute("SELECT 1 FROM sic WHERE code=?", (code,)).fetchone():
        raise ValueError(f"Unknown Companies House SIC code {code}")
    if source and urlsplit(source).scheme not in {"http", "https"}:
        raise ValueError("The source link must use HTTP or HTTPS.")
    with db:
        db.execute(
            "INSERT INTO sic_annotation(division_id,code,action,note,source_url,recorded_at) VALUES(?,?,?,?,?,?)",
            (division, code, action, note, source or None, now()),
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["include", "exclude", "reset"])
    parser.add_argument("division")
    parser.add_argument("code")
    parser.add_argument("--note", default="")
    parser.add_argument("--source", default="")
    args = parser.parse_args()
    with closing(connect()) as db:
        try:
            annotate(db, args.division, args.code, args.action, args.note, args.source)
        except ValueError as exc:
            parser.error(str(exc))
    print(f"Recorded {args.action} for {args.division} and SIC {args.code}.")


if __name__ == "__main__":
    main()
