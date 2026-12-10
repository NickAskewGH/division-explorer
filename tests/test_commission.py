import csv
import json
from contextlib import closing
from pathlib import Path

import pytest

from division_ledger import commission
from division_ledger.storage import Archive, connect


def _export(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream, sorted(commission._REQUIRED | {"AccountingUnitName"})
        )
        writer.writeheader()
        writer.writerows(rows)
    return path


def _entry(reference: str, **fields: str) -> dict[str, str]:
    return {
        "ECRef": reference,
        "RegulatedEntityName": "The Rt Hon Alex Sample MP",
        "RegulatedEntityType": "Regulated Donee",
        "RegulatedDoneeType": commission.MP,
        "RegulatedEntityId": "31",
        "DonorName": "Example Ltd",
        "DonorStatus": "Company",
        "CompanyRegistrationNumber": "000031",
        "Value": "£1,250.40",
        "ReceivedDate": "12/07/2024",
        **fields,
    }


def test_complete_export_is_checked_before_reconciling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / "donations.csv"
    summary = tmp_path / "total.json"
    summary.write_text(json.dumps({"Total": 2}))
    a, b = _entry("C1"), _entry("C2", DonationAction="Returned")
    _export(snapshot, [a, b])
    archive = Archive(tmp_path)
    calls: list[tuple[str, bool]] = []

    def fetch(url: str, *, refresh: bool = False) -> Path:
        calls.append((url, refresh))
        return {commission.CSV_URL: snapshot, commission.TOTAL_URL: summary}[url]

    monkeypatch.setattr(archive, "fetch", fetch)
    with closing(connect(tmp_path)) as db:
        commission.ingest(db, archive, daily=False)
        assert db.execute(
            "SELECT amount_pence, company_number, received_on, json_extract(raw_json,'$.DonationAction') "
            "FROM commission_donation WHERE id='C2'"
        ).fetchone() == (125040, "00000031", "2024-07-12", "Returned")

        # One missing row would otherwise look like a withdrawal.
        _export(snapshot, [a])
        with pytest.raises(ValueError, match="published total"):
            commission.ingest(db, archive, daily=True)
        assert (
            calls[-4:] == [(commission.CSV_URL, True), (commission.TOTAL_URL, True)] * 2
        )
        assert db.execute("SELECT count(*) FROM commission_donation").fetchone() == (2,)

        _export(snapshot, [dict(a, Value="£40.01"), _entry("C3")])
        commission.ingest(db, archive, daily=True)
        commission.ingest(db, archive, daily=True)
        assert db.execute(
            "SELECT id,amount_pence FROM commission_donation ORDER BY id"
        ).fetchall() == [("C1", 4001), ("C3", 125040)]
        assert db.execute(
            "SELECT id,change,json_extract(previous_raw_json,'$.Value') FROM commission_previous ORDER BY id"
        ).fetchall() == [
            ("C1", "amended", "£1,250.40"),
            ("C2", "withdrawn", "£1,250.40"),
        ]
        assert db.execute("SELECT count(*) FROM commission_import").fetchone() == (2,)


def test_recipient_links_require_dated_member_identity_or_established_ec_identifier(
    tmp_path: Path,
) -> None:
    entries = [
        _entry("C1"),
        _entry(
            "C2", ReceivedDate="01/01/2008", RegulatedDoneeType="Leadership Candidate"
        ),
        _entry("C3", RegulatedEntityType="Political Party", RegulatedDoneeType=""),
        _entry("C4", RegulatedDoneeType="Members Association"),
        _entry("C5", ReceivedDate="01/01/1995", RegulatedEntityId="999"),
        _entry("C6", RegulatedDoneeType="Candidate", RegulatedEntityId="888"),
    ]
    with closing(connect(tmp_path)) as db:
        db.executescript("""
            INSERT INTO member VALUES ('mnis:1','Lord Harbour'), ('mnis:2','Alex Sample');
            INSERT INTO member_name VALUES ('mnis:1','Alex Sample');
            INSERT INTO member_term VALUES
                ('mnis:1','2020-01-01',NULL,'Independent','A'),
                ('mnis:2','2000-01-01','2004-01-01','Independent','B');
        """)
        commission._support_tables(db)
        commission._reconcile(
            db, _export(tmp_path / "register.csv", entries), len(entries)
        )
        assert commission.link_members(db) == 2
        assert db.execute(
            "SELECT id,method,evidence_id FROM commission_member_link ORDER BY id"
        ).fetchall() == [
            ("C1", "mp_name_and_term", "C1"),
            ("C2", "commission_recipient_id", "C1"),
        ]
        # New overlapping term introduces a namesake and invalidates the entire inferred identity.
        db.execute("UPDATE member_term SET ends=NULL WHERE member_id='mnis:2'")
        db.commit()
        assert commission.link_members(db) == 0
        assert db.execute(
            "SELECT count(*) FROM commission_donation WHERE member_id IS NOT NULL"
        ).fetchone() == (0,)
