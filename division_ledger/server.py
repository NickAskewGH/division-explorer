"""Local, read-only explorer API. Monetary series are queried one publication at a time."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import register_graph
from .declaration_display import source_fields
from .storage import DATA

STATIC = Path(__file__).with_name("web")


def items(db: sqlite3.Connection, sql: str, params: tuple | list = ()) -> list[dict]:
    return [dict(row) for row in db.execute(sql, params)]


def escaped(term: str) -> str:
    return (
        "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    )


def dates(q: dict[str, str]) -> tuple[str, str]:
    start = q.get("from", "") or "0001-01-01"
    end = q.get("to", "") or "9999-12-31"
    start = date.fromisoformat(start).isoformat()
    end = date.fromisoformat(end).isoformat()
    if start > end:
        raise ValueError("Start date must precede end date.")
    return start, end


def status(db: sqlite3.Connection) -> dict:
    return {
        "votes": db.execute("SELECT COUNT(*) FROM division").fetchone()[0],
        "latest_vote": db.execute("SELECT MAX(held_on) FROM division").fetchone()[0],
        "first_vote": db.execute("SELECT MIN(held_on) FROM division").fetchone()[0],
        "editions": db.execute("SELECT COUNT(*) FROM register_edition").fetchone()[0],
        "ec": db.execute("SELECT COUNT(*) FROM commission_donation").fetchone()[0],
        "recent": items(
            db,
            """SELECT source,status,finished_at FROM sync_run WHERE id IN
            (SELECT max(id) FROM sync_run GROUP BY source) ORDER BY id DESC""",
        ),
    }


def member_search(db: sqlite3.Connection, q: dict[str, str]) -> list[dict]:
    term = q.get("q", "").strip()
    if not term:
        selected = [s for s in q.get("ids", "").split(",") if s]
        if not selected:
            return []
        marks = ",".join("?" for _ in selected)
        return with_service(
            db, items(db, f"SELECT id,name FROM member WHERE id IN ({marks})", selected)
        )
    pattern = escaped(term)
    matches = items(
        db,
        r"""SELECT m.id,m.name,
        (SELECT constituency FROM member_term t WHERE t.member_id=m.id ORDER BY starts DESC LIMIT 1) AS constituency,
        (SELECT party FROM member_term t WHERE t.member_id=m.id ORDER BY starts DESC LIMIT 1) AS party,
        (SELECT max(coalesce(s.ends,'9999-12-31')) FROM member_service_period s WHERE s.member_id=m.id) AS last_active
        FROM member m WHERE (m.name LIKE ? ESCAPE '\' OR EXISTS
        (SELECT 1 FROM member_name n WHERE n.member_id=m.id AND n.name LIKE ? ESCAPE '\'))
        AND NOT EXISTS (SELECT 1 FROM member_alias a WHERE a.alias_id=m.id AND a.member_id<>m.id)
        ORDER BY last_active DESC,m.name=? COLLATE NOCASE DESC, m.name LIKE ? ESCAPE '\' DESC,
        m.name LIKE ? ESCAPE '\' DESC, m.name, m.id LIMIT 40 OFFSET ?""",
        (
            pattern,
            pattern,
            term,
            "% " + pattern[1:],
            pattern[1:],
            max(0, int(q.get("offset", "0"))),
        ),
    )
    return with_service(db, matches)


def with_service(db: sqlite3.Connection, matches: list[dict]) -> list[dict]:
    if matches:
        by_member = {m["id"]: [] for m in matches}
        marks = ",".join("?" for _ in matches)
        for member, start, end in db.execute(
            f"SELECT member_id,starts,ends FROM member_service_period WHERE member_id IN ({marks}) ORDER BY starts DESC",
            list(by_member),
        ):
            by_member[member].append({"start": start, "end": end})
        for m in matches:
            m.pop("last_active", None)
            m["service_periods"] = by_member[m["id"]]
    return matches


def donation_view(db: sqlite3.Connection) -> str:
    exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='register_donation_event'"
    ).fetchone()
    return "register_donation_event" if exists else "interest"


def selected_ids(db: sqlite3.Connection, q: dict[str, str]) -> dict[str, str]:
    ids = list(dict.fromkeys(s for s in q.get("ids", "").split(",") if s))
    aliases = {s: s for s in ids}
    if ids:
        marks = ",".join("?" for _ in ids)
        aliases.update(
            db.execute(
                f"SELECT alias_id,member_id FROM member_alias WHERE member_id IN ({marks})",
                ids,
            )
        )
    return aliases


def declarations(db: sqlite3.Connection, q: dict[str, str]) -> dict:
    aliases = selected_ids(db, q)
    if not aliases:
        return {"results": [], "more": False}
    marks = ",".join("?" for _ in aliases)
    params = list(aliases)
    sql = f"FROM interest i LEFT JOIN member m ON m.id=i.member_id WHERE i.member_id IN ({marks})"
    if term := q.get("q", "").strip():
        sql += r" AND (i.category LIKE ? ESCAPE '\' OR i.description LIKE ? ESCAPE '\' OR i.donor LIKE ? ESCAPE '\')"
        params.extend([escaped(term)] * 3)
    offset = max(0, int(q.get("offset", "0")))
    rows = items(
        db,
        """SELECT i.id,m.name,i.category,i.description,i.registered_on,i.source_url,
          coalesce(nullif(i.registered_on,''),(SELECT min(r.published_on) FROM register_entry e
          JOIN register_edition r ON r.id=e.edition_id WHERE e.interest_id=i.id)) AS display_date """
        + sql
        + " ORDER BY display_date DESC,i.id LIMIT 21 OFFSET ?",
        [*params, offset],
    )
    for row in rows[:20]:
        raw = db.execute(
            """SELECT e.raw_json FROM register_entry e JOIN register_edition r ON r.id=e.edition_id
            WHERE e.interest_id=? ORDER BY r.published_on DESC LIMIT 1""",
            (row["id"],),
        ).fetchone()
        row["fields"] = source_fields(row["description"] or "", raw[0] if raw else None)
        row["date_label"] = "Registered" if row["registered_on"] else "First listed"
    return {"results": rows[:20], "more": len(rows) > 20}


def examples(db: sqlite3.Connection) -> list[dict]:
    # Select identifiable Commons members with several dated, quantified receipts.
    rows = items(
        db,
        f"""SELECT m.id,m.name FROM member m JOIN {donation_view(db)} i ON i.member_id=m.id
        WHERE i.is_donation=1 AND i.amount_pence>0 AND i.received_on>='2020-01-01'
        GROUP BY m.id HAVING COUNT(DISTINCT i.received_on)>=3 ORDER BY m.name LIMIT 2""",
    )
    return rows


def money(db: sqlite3.Connection, q: dict[str, str]) -> dict:
    aliases = selected_ids(db, q)
    if not aliases:
        return {"events": [], "undated": 0, "unquantified": 0}
    start, end = dates(q)
    source = q.get("source", "register")
    if source not in ("register", "commission"):
        raise ValueError("Unknown donation source.")
    basis = q.get("basis", "received")
    if basis not in ("received", "declared"):
        raise ValueError("Unknown date basis.")
    keys = list(aliases)
    params = ",".join("?" for _ in keys)
    if source == "register":
        sql = f"""SELECT id,member_id,received_on AS day,amount_pence,donor,description,
           registered_on AS declared,source_url AS url,company_number,source AS publication
           FROM {donation_view(db)} WHERE is_donation=1 AND member_id IN ({params})"""
    else:
        sql = f"""SELECT id,member_id,received_on AS day,amount_pence,donor,recipient_type AS description,
            reported_on AS declared,source_url AS url,company_number,'Electoral Commission' AS publication
            FROM commission_donation WHERE member_id IN ({params})
            AND coalesce(json_extract(raw_json,'$.DonationAction'),'')=''"""
    events = []
    undated = unquantified = 0
    for record in items(db, sql, keys):
        record["member_id"] = aliases[record["member_id"]]
        record["received"] = record["day"]
        day = record["day"] = record[basis]
        try:
            parsed = date.fromisoformat(day or "")
            if parsed.year < 1900 or parsed > date.today():
                raise ValueError
        except (ValueError, TypeError):
            undated += 1
            record["day"] = None
            if q.get("from") or q.get("to"):
                continue
        else:
            if day < start or day > end:
                continue
        if record["amount_pence"] is None:
            unquantified += 1
        events.append(record)
    events.sort(key=lambda r: (r["day"] or "", r["id"]), reverse=True)
    return {"events": events, "undated": undated, "unquantified": unquantified}


def interest_timeline(db: sqlite3.Connection, q: dict[str, str]) -> dict:
    start, end = dates(q)
    graph = register_graph.timeline(db, selected_ids(db, q), start, end)
    # An undated receipt cannot be assigned to any date range. Keep it in the
    # selection-wide exclusion total, then filter dated records by their receipt day.
    donations = money(
        db, {"ids": q.get("ids", ""), "source": "register", "basis": "received"}
    )
    graph["receipts"] = register_graph.receipt_months(donations["events"], start, end)
    return graph


def vote_search(db: sqlite3.Connection, q: dict[str, str]) -> dict:
    start, end = dates(q)
    sql = "FROM division d WHERE held_on>=? AND held_on<=?"
    params: list = [start, end]
    if term := q.get("q", "").strip():
        parsed = None
        if term[0].isdigit():
            for form in ("%Y-%m-%d", "%d/%m/%Y", "%d %B %Y", "%d %b %Y"):
                try:
                    parsed = datetime.strptime(term, form).date().isoformat()
                except ValueError:
                    continue
                break
        if parsed:
            sql += " AND d.held_on=?"
            params.append(parsed)
        elif term.isdigit() and len(term) == 5:
            sql += " AND EXISTS (SELECT 1 FROM effective_division_sic s WHERE s.division_id=d.id AND s.code=?)"
            params.append(term)
        else:
            pattern = escaped(term)
            conditions = [
                r"d.title LIKE ? ESCAPE '\'",
                r"d.motion LIKE ? ESCAPE '\'",
                r"d.held_on LIKE ? ESCAPE '\'",
                "d.id=?",
                "d.number=?",
            ]
            params.extend((pattern, pattern, pattern, term, term.removeprefix("#")))
            for table, column in (
                ("division_motion_evidence", "text"),
                ("historical_evidence", "motion"),
            ):
                if db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name=?", (table,)
                ).fetchone():
                    conditions.append(
                        rf"EXISTS (SELECT 1 FROM {table} e WHERE e.division_id=d.id "
                        rf"AND (e.title LIKE ? ESCAPE '\' OR e.{column} LIKE ? ESCAPE '\'))"
                    )
                    params.extend((pattern, pattern))
            sql += " AND (" + " OR ".join(conditions) + ")"
    offset = max(0, int(q.get("offset", "0")))
    rows = items(
        db,
        "SELECT d.id,d.title,d.held_on,d.number,d.official_ayes,d.official_noes "
        + sql
        + " ORDER BY d.held_on DESC,d.number+0 DESC,d.id LIMIT 31 OFFSET ?",
        [*params, offset],
    )
    return {"results": rows[:30], "more": len(rows) > 30}


def vote_detail(db: sqlite3.Connection, q: dict[str, str]) -> dict:
    key = q.get("id", "")
    row = db.execute("SELECT * FROM division WHERE id=?", (key,)).fetchone()
    if row is None:
        raise KeyError
    division = dict(row)
    withdrawn = db.execute(
        "SELECT detected_at FROM commons_withdrawal WHERE division_id=? AND restored_at IS NULL",
        (key,),
    ).fetchone()
    division["withdrawn_on"] = withdrawn[0][:10] if withdrawn else None
    ballots = items(
        db,
        """SELECT b.member_id,coalesce(m.name,b.member_id) AS name,b.position,
        coalesce(nullif(b.party,''),'Party unrecorded') AS party,b.constituency,b.proxy
        FROM ballot b LEFT JOIN member m ON m.id=b.member_id WHERE b.division_id=? ORDER BY m.name""",
        (key,),
    )
    printed_sources = {
        "Historic Hansard": [("historical_name", "position")],
        "House of Commons Journal": [
            ("journal_teller", "position"),
            ("historical_name", "position"),
        ],
        "Firth–Spirling / tapiR": [("tapir_roll", "side")],
    }.get(division["source"], [])
    if printed_sources:
        printed = {}
        for name_table, side in printed_sources:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name=?", (name_table,)
            ).fetchone():
                continue
            for item in items(
                db,
                f"""SELECT member_id,printed_name AS name,{side} AS position,
            'Party unrecorded' AS party,NULL AS constituency,NULL AS proxy FROM {name_table}
            WHERE division_id=? AND (member_id IS NULL OR {side} IN ('Majority','Minority'))""",
                (key,),
            ):
                printed[(item["name"], item["position"])] = item
        ballots.extend(printed.values())
        ballots.sort(key=lambda b: b["name"].casefold())
    positions: dict[str, set[str]] = defaultdict(set)
    for b in ballots:
        if b["member_id"]:
            positions[b["member_id"]].add(b["position"])
    both = {m for m, sides in positions.items() if {"Aye", "No"} <= sides}
    seen = set()
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for b in ballots:
        pos = b["position"]
        if b["member_id"] in both and pos in ("Aye", "No"):
            if b["member_id"] in seen:
                continue
            seen.add(b["member_id"])
            pos = "Abstain"
        counts[b["party"]][pos] += 1
    sectors = items(
        db,
        "SELECT s.code,c.label,s.method,s.rationale,s.source_url FROM effective_division_sic s JOIN sic c ON c.code=s.code WHERE division_id=? ORDER BY s.method,s.code",
        (key,),
    )
    review = db.execute(
        "SELECT status FROM sic_review WHERE division_id=?", (key,)
    ).fetchone()
    evidence = []
    if db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='division_motion_evidence'"
    ).fetchone():
        evidence = items(
            db,
            "SELECT kind,title,text,source,source_url FROM division_motion_evidence WHERE division_id=? ORDER BY kind,source",
            (key,),
        )
    if db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='historical_evidence'"
    ).fetchone():
        evidence.extend(
            items(
                db,
                """SELECT 'archive_context' AS kind, title,coalesce(motion,'') AS text,
                'Historical source' AS source,source_url FROM historical_evidence
                WHERE division_id=? AND (coalesce(title,'')<>? OR coalesce(motion,'')<>?)
                ORDER BY title,source_url""",
                (key, division["title"], division["motion"] or ""),
            )
        )
    return {
        "division": division,
        "ballots": ballots,
        "counts": counts,
        "both_lobbies": len(both),
        "sectors": sectors,
        "evidence": evidence,
        "review": "Candidates"
        if sectors
        else (
            "No current SIC links"
            if review and review[0] == "Candidates"
            else review[0]
            if review
            else "Pending"
        ),
        "automatic_review": review[0] if review else "Pending",
    }


def connections(db: sqlite3.Connection, q: dict[str, str]) -> dict:
    key = q.get("id", "")
    snapshot = db.execute(
        "SELECT build,digest FROM corporate_snapshot WHERE active=1"
    ).fetchone()
    if not snapshot:
        return {"build": None, "paths": []}
    source = q.get("source", "register")
    if source == "register":
        receipts = donation_view(db)
        accepted = "r.is_donation=1"
    elif source == "commission":
        receipts = "commission_donation"
        accepted = "coalesce(json_extract(r.raw_json,'$.DonationAction'),'')=''"
    else:
        raise ValueError("Unknown donation source.")
    sql = f"""WITH voters AS MATERIALIZED (
          SELECT coalesce(a.member_id,b.member_id) AS person,b.position FROM ballot b
          LEFT JOIN member_alias a ON a.alias_id=b.member_id WHERE b.division_id=?
          AND b.position IN ('Aye','No','Abstain','Aye teller','No teller'))
          SELECT DISTINCT r.id,m.id AS member_id,m.name,b.position,r.donor,r.company_number,r.amount_pence,
          r.received_on,r.source_url,c.code FROM division d JOIN effective_division_sic s ON s.division_id=d.id
          JOIN corporate_sic c ON c.code=s.code AND c.build=? AND c.digest=?
          JOIN {receipts} r ON r.company_number=c.company_number AND r.received_on<=d.held_on
          LEFT JOIN member_alias a ON a.alias_id=r.member_id
          JOIN voters b ON b.person=coalesce(a.member_id,r.member_id)
          JOIN member m ON m.id=b.person
          WHERE d.id=? AND r.received_on>='1900-01-01' AND {accepted}"""
    paths = {}
    for record in items(db, sql, (key, *snapshot, key)):
        code = record.pop("code")
        entry = paths.setdefault(
            record["id"], {**record, "codes": set(), "positions": set()}
        )
        entry["codes"].add(code)
        entry["positions"].add(record["position"])
    for entry in paths.values():
        entry["score"] = len(entry["codes"])
        entry["codes"] = sorted(entry["codes"])
        positions = entry.pop("positions")
        entry["position"] = (
            "Abstain" if {"Aye", "No"} <= positions else " / ".join(sorted(positions))
        )
    ranked = sorted(
        paths.values(),
        key=lambda entry: (entry["score"], entry["received_on"], entry["id"]),
        reverse=True,
    )
    return {
        "build": snapshot[0],
        "investigator_url": os.environ.get(
            "DIVISION_LEDGER_CI_URL", "http://127.0.0.1:5183/"
        ),
        "paths": ranked,
    }


ROUTES = {
    "/api/status": lambda db, q: status(db),
    "/api/examples": lambda db, q: examples(db),
    "/api/members": member_search,
    "/api/donations": money,
    "/api/interests": declarations,
    "/api/interest-timeline": interest_timeline,
    "/api/interest-edition": lambda db, q: register_graph.entries(
        db, selected_ids(db, q), q.get("edition", ""), q.get("category", "")
    ),
    "/api/divisions": vote_search,
    "/api/division": vote_detail,
    "/api/connections": connections,
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        target = urlsplit(self.path)
        try:
            if target.path in ROUTES:
                q = {k: v[-1] for k, v in parse_qs(target.query).items()}
                with closing(
                    sqlite3.connect(
                        f"{(DATA / 'ledger.sqlite3').absolute().as_uri()}?mode=ro",
                        uri=True,
                        timeout=15,
                    )
                ) as db:
                    db.row_factory = sqlite3.Row
                    # A request can span several reads while the daily import commits new editions.
                    db.execute("BEGIN")
                    value = ROUTES[target.path](db, q)
                self.output(
                    200,
                    "application/json; charset=utf-8",
                    json.dumps(value, ensure_ascii=False).encode(),
                )
            elif target.path in {
                "/",
                "/index.html",
                "/app.css",
                "/app.js",
                "/register-chart.js",
                "/heading.woff2",
                "/body.woff2",
                "/favicon.svg",
            }:
                fname = target.path.lstrip("/") or "index.html"
                path = STATIC / fname
                self.output(
                    200,
                    mimetypes.guess_type(fname)[0] or "application/octet-stream",
                    path.read_bytes(),
                )
            else:
                self.send_error(404)
        except (ValueError, TypeError) as exc:
            self.output(
                400, "application/json", json.dumps({"error": str(exc)}).encode()
            )
        except (KeyError, FileNotFoundError):
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except sqlite3.Error as exc:
            self.log_error("%s", exc)
            self.output(
                503,
                "application/json",
                b'{"error":"Local database is temporarily unavailable."}',
            )

    def output(self, status_code: int, kind: str, body: bytes) -> None:
        self.send_response(status_code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-cache")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(
            f"Division Explorer listening on http://127.0.0.1:{args.port}", flush=True
        )
        server.serve_forever()


if __name__ == "__main__":
    main()
