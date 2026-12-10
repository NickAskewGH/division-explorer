"""Build a frozen, source-backed example for Commons division 1874. Reopen it offline on later runs."""

import csv
import hashlib
import io
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

DIVISION_ID = 1874
REGISTER_ID = 754  # The publication immediately preceding the division.
DEBATE_ID = "6BDDB4B2-ECAD-4540-992E-ECA12F9A1924"
DEBATE_URL = f"https://hansard.parliament.uk/Commons/2024-11-26/debates/{DEBATE_ID}/TobaccoAndVapesBill"
SOURCES = {
    "division": f"https://commonsvotes-api.parliament.uk/data/division/{DIVISION_ID}.json",
    "register": f"https://interests-api.parliament.uk/api/v1/Registers/{REGISTER_ID}",
    "interests_zip": f"https://interests-api.parliament.uk/api/v1/Interests/csv?registerId={REGISTER_ID}",
    "debate": f"https://hansard-api.parliament.uk/debates/debate/{DEBATE_ID}.json",
    "sic_list": "https://resources.companieshouse.gov.uk/sic/",
}


def build(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    sources: dict[str, bytes] = {}
    for name, url in SOURCES.items():
        with urlopen(url, timeout=30) as response:
            body = response.read()
        sources[name] = body
        db.execute(
            "INSERT INTO source_snapshot VALUES (?, ?, ?, ?, ?)",
            (
                name,
                url,
                datetime.now(UTC).isoformat(),
                hashlib.sha256(body).hexdigest(),
                body,
            ),
        )

    register = json.loads(sources["register"])
    db.execute(
        "INSERT INTO register_publication VALUES (?, ?)",
        (register["id"], register["publishedDate"]),
    )
    vote = json.loads(sources["division"])
    db.execute(
        "INSERT INTO division VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            vote["DivisionId"],
            vote["Number"],
            vote["Title"],
            vote["Date"],
            vote["PublicationUpdated"],
            vote["AyeCount"],
            vote["NoCount"],
            register["id"],
            "https://bills.parliament.uk/bills/3879",
            DEBATE_URL,
        ),
    )
    groups = {
        "Ayes": "Aye",
        "Noes": "No",
        "AyeTellers": "Aye teller",
        "NoTellers": "No teller",
        "NoVoteRecorded": "No vote recorded",
    }
    for field, recorded_as in groups.items():
        db.executemany(
            "INSERT INTO ballot VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    vote["DivisionId"],
                    mp["MemberId"],
                    recorded_as,
                    mp["Name"],
                    mp["Party"],
                    mp["MemberFrom"],
                    mp["ProxyName"],
                )
                for mp in vote[field]
            ),
        )

    industry_tags = [
        (
            "12000",
            "Manufacture of tobacco products",
            "The bill regulates tobacco products and their promotion.",
        ),
        (
            "46350",
            "Wholesale of tobacco products",
            "The proposed supply restrictions affect tobacco distribution.",
        ),
        (
            "47260",
            "Retail sale of tobacco products in specialised stores",
            "The bill restricts retail sales and provides for retail licensing.",
        ),
    ]
    db.executemany(
        "INSERT INTO division_sic VALUES (?, ?, ?, 'proposed', ?, ?)",
        (
            (vote["DivisionId"], code, label, reason, DEBATE_URL)
            for code, label, reason in industry_tags
        ),
    )
    with ZipFile(io.BytesIO(sources["interests_zip"])) as archive:
        for filename in archive.namelist():
            with (
                archive.open(filename) as raw,
                io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream,
            ):
                db.executemany(
                    """INSERT INTO register_interest VALUES
                       (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        (
                            register["id"],
                            row["ID"],
                            row["MNIS ID"],
                            row["Category"],
                            row["Parent Interest ID"] or None,
                            row["Registered"] or None,
                            row["Published"] or None,
                            row.get("StartDate") or None,
                            row.get("EndDate") or None,
                            row.get("ReceivedDate") or None,
                            row.get("Value") or None,
                            row.get("DonationSource") or None,
                            row["Summary"],
                            row.get("DonorName") or None,
                            row.get("DonorCompanyIdentifier") or None,
                            row.get("DonorCompanyIdentifierSource") or None,
                            row["Link"],
                        )
                        for row in csv.DictReader(stream)
                    ),
                )
    debate = json.loads(sources["debate"])
    db.executemany(
        "INSERT INTO debate_contribution VALUES (?, ?, ?, ?, ?)",
        (
            (
                DEBATE_URL,
                item["OrderInSection"],
                item["ExternalId"],
                item["MemberId"],
                item["Value"],
            )
            for item in debate["Items"]
            if item["ItemType"] == "Contribution" and item["MemberId"] is not None
        ),
    )
    db.commit()


def main() -> None:
    destination = Path(__file__).resolve().parents[1] / "data" / "commons-1874.sqlite3"
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination.parent) as staging:
            pending = Path(staging) / destination.name
            with closing(sqlite3.connect(pending)) as db:
                build(db)
            try:
                destination.hardlink_to(pending)
            except FileExistsError:
                pass  # Another run finished publishing the same example.

    with closing(sqlite3.connect(f"{destination.as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        summary = db.execute("SELECT * FROM pilot_summary").fetchone()
        print(destination)
        print(
            f"Official result: {summary['official_ayes']} Ayes, {summary['official_noes']} Noes"
        )
        print(f"Named Aye/No voters: {summary['named_voters']}")
        print(f"Voters in the preceding register: {summary['voters_in_register']}")
        print(
            f"Voters with a Companies House donor identifier, all sectors: {summary['voters_with_ch_donor_identifier']}"
        )


if __name__ == "__main__":
    main()
