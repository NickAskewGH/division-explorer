"""SQLite ledger and content-addressed, replayable HTTP source archive."""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

DATA = Path(
    os.environ.get("DIVISION_LEDGER_DATA", Path(__file__).resolve().parents[1] / "data")
)
SCHEMA = Path(__file__).with_name("schema.sql")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect(root: Path = DATA) -> sqlite3.Connection:
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "ledger.sqlite3", timeout=300)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript(SCHEMA.read_text())
    return db


class Archive:
    def __init__(self, root: Path = DATA) -> None:
        self.root = Path(root)
        self.raw = self.root / "raw"
        self.raw.mkdir(parents=True, exist_ok=True)
        self.manifest = self.raw / "manifest.sqlite3"
        with closing(sqlite3.connect(self.manifest, timeout=60)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS snapshot(
                id INTEGER PRIMARY KEY, url TEXT NOT NULL, sha256 TEXT NOT NULL,
                path TEXT NOT NULL, bytes INTEGER NOT NULL, fetched_at TEXT NOT NULL,
                etag TEXT, modified TEXT, UNIQUE(url,sha256))""")
            db.execute("CREATE INDEX IF NOT EXISTS latest ON snapshot(url,id DESC)")
            db.commit()

    def fetch(self, url: str, *, refresh: bool = False) -> Path:
        with closing(sqlite3.connect(self.manifest, timeout=90)) as db:
            last = db.execute(
                "SELECT path,etag,modified FROM snapshot WHERE url=? ORDER BY id DESC LIMIT 1",
                (url,),
            ).fetchone()
            headers = {
                "User-Agent": "DivisionLedger/1 (UK parliamentary research)",
                "Accept-Encoding": "identity",
            }
            if last and (self.raw / last[0]).is_file():
                if not refresh:
                    return self.raw / last[0]
                if last[1]:
                    headers["If-None-Match"] = last[1]
                if last[2]:
                    headers["If-Modified-Since"] = last[2]
            for attempt in range(4):
                try:
                    return self._save(db, url, headers)
                except HTTPError as exc:
                    if exc.code == 304 and last:
                        return self.raw / last[0]
                    if (
                        exc.code not in {408, 425, 429, 500, 502, 503, 504}
                        or attempt == 3
                    ):
                        raise
                    wait = exc.headers.get("Retry-After", "")
                    time.sleep(min(int(wait), 60) if wait.isdecimal() else 2**attempt)
                except (URLError, TimeoutError, ConnectionError, HTTPException):
                    if attempt == 3:
                        raise
                    time.sleep(2**attempt)
        raise RuntimeError(f"Could not acquire {url}")

    def _save(self, db: sqlite3.Connection, url: str, headers: dict[str, str]) -> Path:
        with (
            urlopen(Request(url, headers=headers), timeout=60) as response,
            tempfile.NamedTemporaryFile(dir=self.raw, delete=False) as output,
        ):
            tmp = Path(output.name)
            try:
                shutil.copyfileobj(response, output, length=1024 * 1024)
                size = output.tell()
                if response.headers.get("Content-Length") and size != int(
                    response.headers["Content-Length"]
                ):
                    raise ConnectionError("Incomplete response")
                output.flush()
                with tmp.open("rb") as f:
                    digest = hashlib.file_digest(f, "sha256").hexdigest()
                suffix = Path(urlsplit(url).path).suffix
                if len(suffix) > 8 or not suffix[1:].isalnum():
                    suffix = ""
                relative = Path(digest[:2]) / (digest + suffix)
                target = self.raw / relative
                target.parent.mkdir(exist_ok=True)
                if not target.exists():
                    os.replace(tmp, target)
                db.execute(
                    """INSERT INTO snapshot(url,sha256,path,bytes,fetched_at,etag,modified)
                      VALUES(?,?,?,?,?,?,?) ON CONFLICT(url,sha256) DO UPDATE SET
                      id=(SELECT MAX(id)+1 FROM snapshot),fetched_at=excluded.fetched_at,
                      etag=excluded.etag,modified=excluded.modified""",
                    (
                        url,
                        digest,
                        str(relative),
                        size,
                        now(),
                        response.headers.get("ETag"),
                        response.headers.get("Last-Modified"),
                    ),
                )
                db.commit()
                return target
            finally:
                tmp.unlink(missing_ok=True)
