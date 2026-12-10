"""Historical division ingestion and raw-source reconciliation."""

from __future__ import annotations

import sqlite3

from . import (
    historical_archive,
    historical_eggers,
    historical_index,
    historical_journals,
    historical_tapir,
    historical_twfy,
)
from .commons import members
from .historical_names import Roster
from .historical_store import Divisions, index_source_lists, load_volume
from .storage import Archive


def prepare(db: sqlite3.Connection) -> None:
    db.executescript("""
        CREATE TABLE IF NOT EXISTS historical_checkpoint(url TEXT PRIMARY KEY, version TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS historical_gid(
            division_id TEXT,source_division_id TEXT PRIMARY KEY,source_gid TEXT,debate_gid TEXT,
            held_on TEXT,number TEXT);
        CREATE INDEX IF NOT EXISTS historical_gid_division ON historical_gid(division_id);
        CREATE TABLE IF NOT EXISTS historical_evidence(
            division_id TEXT NOT NULL,source_url TEXT NOT NULL,locator TEXT NOT NULL,
            held_on TEXT NOT NULL,number TEXT,title TEXT,motion TEXT,ayes INTEGER,noes INTEGER,
            PRIMARY KEY(source_url,locator)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS historical_evidence_division ON historical_evidence(division_id);
        CREATE TABLE IF NOT EXISTS historical_observed_roll(
            source_url TEXT,locator TEXT,names_json TEXT NOT NULL,PRIMARY KEY(source_url,locator)) WITHOUT ROWID;
        CREATE VIEW IF NOT EXISTS historical_observed_name AS SELECT e.division_id,r.source_url,r.locator,
            json_extract(n.value,'$[0]') AS position,json_extract(n.value,'$[1]') AS printed_name
            FROM historical_observed_roll r JOIN historical_evidence e USING(source_url,locator)
            JOIN json_each(r.names_json) n;
        CREATE TABLE IF NOT EXISTS historical_name(
            division_id TEXT NOT NULL,position TEXT NOT NULL,printed_name TEXT NOT NULL,member_id TEXT,
            PRIMARY KEY(division_id,position,printed_name)) WITHOUT ROWID;
    """)


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    prepare(db)
    if not db.execute("SELECT 1 FROM member_term LIMIT 1").fetchone():
        members(db, archive, daily=False)
    historical_twfy.load(db, archive, daily=daily)
    # Frozen historical collections need one complete backfill. The live Public Whip feed is
    # rechecked above even after a backfill, including corrections to older divisions.
    completed = db.execute(
        "SELECT 1 FROM historical_checkpoint WHERE url=? AND version=?",
        ("historical-backfill", "v5"),
    ).fetchone()
    if completed and daily:
        historical_journals.load(db, archive)
        return
    roster = Roster(db, archive)
    historical_eggers.load(db, archive, roster)
    historical_eggers.reconcile_duplicates(db)
    historical_eggers.source_rows(db, archive)
    divisions = Divisions(db)
    files = historical_archive.stage(archive, historical_archive.volume_urls(archive))
    for url, path in files:
        load_volume(db, divisions, roster, url, path)
    index_source_lists(db, files)
    historical_index.load(db, archive, divisions, roster)
    historical_tapir.load(db, archive, divisions, roster)
    historical_journals.load(db, archive)
    with db:
        db.execute(
            "INSERT OR REPLACE INTO historical_checkpoint VALUES(?,?)",
            ("historical-backfill", "v5"),
        )
