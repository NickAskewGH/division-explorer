"""Read company SIC observations from the adjacent Corporate Investigator build."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import duckdb

from .storage import Archive


def active_build() -> Path | None:
    if pinned := os.environ.get("DIVISION_LEDGER_CI_BUILD"):
        return Path(pinned).resolve(strict=True)
    neighbour = Path(__file__).resolve().parents[2] / "corporate-investigator" / "data"
    selected = set()
    for metadata in (neighbour / "metadata").glob("*.db"):
        with closing(
            sqlite3.connect(metadata.as_uri() + "?mode=ro", uri=True)
        ) as catalog:
            if catalog.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='dataset_versions'"
            ).fetchone():
                selected.update(
                    row[0]
                    for row in catalog.execute(
                        "SELECT dataset_id FROM dataset_versions WHERE status='ACTIVE'"
                    )
                )
    if len(selected) > 1:
        raise ValueError(
            "Multiple active Corporate Investigator builds. Set DIVISION_LEDGER_CI_BUILD to select one."
        )
    return neighbour / "builds" / selected.pop() if selected else None


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    build = active_build()
    if build is None:
        print("No active local Corporate Investigator build found.", flush=True)
        return
    path = (build / "companies/parquet/company_sic_codes.parquet").resolve(strict=True)
    numbers = sorted(
        {
            row[0].upper()
            for row in db.execute("""
        SELECT company_number FROM interest WHERE company_number IS NOT NULL
        UNION SELECT company_number FROM commission_donation WHERE company_number IS NOT NULL
    """)
            if re.fullmatch(r"[a-zA-Z0-9]{8}", row[0])
        }
    )
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    signature = hashlib.sha256("\n".join(numbers).encode()).hexdigest()
    if db.execute(
        "SELECT 1 FROM corporate_snapshot WHERE build=? AND digest=? AND number_hash=? AND active=1",
        (build.name, digest, signature),
    ).fetchone():
        return
    source = path.as_uri()
    archived = archive.fetch(source, refresh=True)
    if archived.stem != digest:
        raise RuntimeError(
            "Corporate Investigator changed its source file during acquisition."
        )
    with closing(duckdb.connect()) as reader:
        reader.execute("CREATE TABLE wanted(company_number VARCHAR PRIMARY KEY)")
        if numbers:
            reader.executemany("INSERT INTO wanted VALUES(?)", [(n,) for n in numbers])
        rows = reader.execute(
            """SELECT company_number,sic_code,ordinal,source_dataset_id,source_file_id,source_row_number
            FROM read_parquet(?) JOIN wanted USING(company_number)""",
            [str(archived)],
        ).fetchall()
    with db:
        db.execute("UPDATE corporate_snapshot SET active=0 WHERE active=1")
        db.execute(
            "INSERT OR REPLACE INTO corporate_snapshot VALUES(?,?,?,?,1)",
            (build.name, digest, signature, source),
        )
        db.executemany(
            "INSERT OR REPLACE INTO corporate_sic VALUES(?,?,?,?,?,?,?,?,?)",
            (
                (build.name, digest, number, raw[:5], raw, ordinal, dataset, file, row)
                for number, raw, ordinal, dataset, file, row in rows
                if raw and re.match(r"^[0-9]{5}\b", raw)
            ),
        )
    print(
        f"{build.name}: {len(rows):,} company SIC observations for the parliamentary archive",
        flush=True,
    )
