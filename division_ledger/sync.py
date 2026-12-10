"""Run the source imports and refresh the local industry index."""

from __future__ import annotations

import argparse
import fcntl
import importlib
import sqlite3
import traceback
from contextlib import closing
from pathlib import Path

from .storage import DATA, Archive, connect, now

STAGES = {
    "members": ("commons", "members"),
    "commons": ("commons", "ingest"),
    "historical": ("historical", "ingest"),
    "journals": ("journals", "ingest"),
    "interests": ("interests", "ingest"),
    "interest_values": ("register_values", "ingest"),
    "commission": ("commission", "ingest"),
    "corporate": ("corporate", "ingest"),
    "motions": ("motions", "ingest"),
    "sectors": ("sectors", "ingest"),
}


def refresh(
    db: sqlite3.Connection, archive: Archive, stages: list[str], daily: bool
) -> bool:
    with db:
        db.execute(
            "UPDATE sync_run SET status='interrupted', finished_at=? WHERE status='running'",
            (now(),),
        )
    successful = True
    for name, (module, function) in STAGES.items():
        if stages and name not in stages:
            continue
        with db:
            run_id = db.execute(
                "INSERT INTO sync_run(source,started_at,status) VALUES(?,?,'running')",
                (name, now()),
            ).lastrowid
        print(f"{now()}  Starting {name}", flush=True)
        try:
            loader = getattr(
                importlib.import_module(f".{module}", __package__), function
            )
            loader(db, archive, daily=daily)
        except Exception as exc:  # noqa: BLE001 - isolate publisher failures and record their traceback
            db.rollback()
            state, detail = "failed", f"{type(exc).__name__}: {exc}"
            successful = False
            traceback.print_exc()
        else:
            state, detail = "complete", None
        with db:
            db.execute(
                "UPDATE sync_run SET status=?,detail=?,finished_at=? WHERE id=?",
                (state, detail, now(), run_id),
            )
        print(f"{now()}  {name} {state}", flush=True)
    return successful


def run(root: Path, stages: list[str], daily: bool) -> bool:
    root.mkdir(parents=True, exist_ok=True)
    with (root / "sync.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another archive update is running.", flush=True)
            return False
        with closing(connect(root)) as db:
            return refresh(db, Archive(root), stages, daily)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--daily",
        action="store_true",
        help="Refresh changing sources and resume any pending work.",
    )
    parser.add_argument(
        "--only",
        action="append",
        choices=STAGES,
        default=[],
        help="Limit to one or more named sources.",
    )
    args = parser.parse_args()
    raise SystemExit(0 if run(DATA, args.only, args.daily) else 1)


if __name__ == "__main__":
    main()
