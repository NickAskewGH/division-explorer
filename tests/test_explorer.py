import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from division_ledger.curate import annotate
from division_ledger.sectors import ons_activities, passages, vocabulary
from division_ledger.server import (
    connections,
    declarations,
    member_search,
    money,
    vote_detail,
    vote_search,
)
from division_ledger.storage import connect


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    db = connect(tmp_path)
    db.row_factory = sqlite3.Row
    with db:
        db.executemany(
            "INSERT INTO member VALUES(?,?)",
            [("mnis:1", "Alex North"), ("mnis:2", "Sam South")],
        )
        db.execute("INSERT INTO member_name VALUES('mnis:1','Alex West')")
        db.execute("INSERT INTO member_alias VALUES('pw:1','mnis:1')")
        db.execute("""INSERT INTO division(id,held_on,title,source,official_ayes,official_noes)
            VALUES('v','2024-02-01','Railway Bill','Historic Hansard',10,12)""")
        db.executescript("""CREATE TABLE historical_name(division_id,position,printed_name,member_id);
            INSERT INTO historical_name VALUES('v','Aye','Unidentified A',NULL),('v','No','Unidentified B',NULL);
            INSERT INTO ballot VALUES('v','mnis:1','Aye','Party A',NULL,NULL),('v','mnis:1','No','Party A',NULL,NULL),
            ('v','mnis:2','No vote recorded','Party B',NULL,NULL);
            INSERT INTO sic VALUES('49100','Passenger rail'),('49200','Freight rail');
            INSERT INTO division_sic VALUES('v','49100','railway','Sector rule'),('v','49200','railway','Sector rule');
            INSERT INTO corporate_snapshot VALUES('build','abc','ids','source',1);
            INSERT INTO corporate_sic VALUES('build','abc','00000001','49100','49100 - Passenger rail',1,'original',2,3),
                ('build','abc','00000001','49200','49200 - Freight rail',2,'original',2,3);
            INSERT INTO interest(id,member_id,description,received_on,company_number,amount_pence,is_donation)
            VALUES('a','mnis:1','Campaign support','2024-01-15','00000001',10000,1),
            ('b','mnis:1','Later receipt','2024-02-02','00000001',25000,1),
            ('c','pw:1','Gift with no date',NULL,NULL,5000,1),('d','mnis:1','Directorship',NULL,NULL,NULL,0);
            INSERT INTO commission_donation(id,member_id,received_on,amount_pence,raw_json) VALUES
            ('ec1','mnis:1','2024-01-19',10000,'{}'),('ec2','mnis:1','2024-01-20',9000,'{"DonationAction":"Returned"}');
        """)
    try:
        yield db
    finally:
        db.close()


def test_ballot_counts_preserve_printed_names_and_actual_abstentions(ledger):
    result = vote_detail(ledger, {"id": "v"})
    assert result["both_lobbies"] == 1
    assert result["counts"] == {
        "Party A": {"Abstain": 1},
        "Party B": {"No vote recorded": 1},
        "Party unrecorded": {"Aye": 1, "No": 1},
    }
    assert len(result["ballots"]) == 5
    assert result["division"]["official_ayes"] == 10
    ledger.executescript("""
        CREATE TABLE historical_evidence(division_id,title,motion,source_url);
        INSERT INTO historical_evidence VALUES('v','Freight wagons','That the clause be read.','https://example.org/archive');
    """)
    assert vote_search(ledger, {"q": "freight wagons"})["results"][0]["id"] == "v"
    assert vote_detail(ledger, {"id": "v"})["evidence"][0]["title"] == "Freight wagons"
    assert vote_search(ledger, {"q": "01/02/2024"})["results"][0]["id"] == "v"
    assert (
        vote_search(ledger, {"q": "49100", "from": "2024-02-01", "to": "2024-02-01"})[
            "results"
        ][0]["id"]
        == "v"
    )


def test_member_lookup_declarations_and_independent_receipt_series(ledger):
    assert member_search(ledger, {"q": "west"})[0]["name"] == "Alex North"
    assert member_search(ledger, {"q": "%"}) == []
    series = money(ledger, {"ids": "mnis:1", "from": "2024-01-01", "to": "2024-01-31"})
    assert [e["id"] for e in series["events"]] == ["a"]
    assert series["undated"] == 1
    ledger.execute("UPDATE interest SET registered_on='2024-01-26' WHERE id='c'")
    by_registration = money(
        ledger,
        {
            "ids": "mnis:1",
            "basis": "declared",
            "from": "2024-01-01",
            "to": "2024-01-31",
        },
    )
    assert [(r["id"], r["day"], r["received"]) for r in by_registration["events"]] == [
        ("c", "2024-01-26", None)
    ]
    full = money(ledger, {"ids": "mnis:1"})["events"]
    assert {e["id"] for e in full} == {"a", "b", "c"}
    assert all(e["member_id"] == "mnis:1" for e in full)
    assert [
        e["id"]
        for e in money(ledger, {"ids": "mnis:1", "source": "commission"})["events"]
    ] == ["ec1"]
    assert (
        declarations(ledger, {"ids": "mnis:1", "q": "directorship"})["results"][0]["id"]
        == "d"
    )


def test_corporate_paths_count_shared_codes_once_and_require_prior_receipt(ledger):
    ledger.execute("UPDATE interest SET member_id='pw:1' WHERE id='a'")
    result = connections(ledger, {"id": "v"})
    assert result["build"] == "build"
    assert len(result["paths"]) == 1
    path = result["paths"][0]
    assert path["member_id"] == "mnis:1"
    assert (path["id"], path["position"], path["codes"], path["score"]) == (
        "a",
        "Abstain",
        ["49100", "49200"],
        2,
    )


def test_sector_rules_and_long_motion_coverage():
    ons = ons_activities(
        'SICmeta["C1200x"] = { title:"Tobacco",includes:["making cigarettes","making cigars"],excludes:["growing tobacco"] };'
    )
    assert ons["1200x"] == "making cigarettes making cigars"
    labels = {
        "49100": "Passenger rail",
        "49200": "Rail freight",
        "12000": "Tobacco products",
    }
    result = {
        code
        for pattern, codes in vocabulary(labels)
        if pattern.search("Construction of a new railway")
        for code in codes
    }
    assert result == {"49100", "49200"}
    words = [f"industry{i}" for i in range(300)]
    covered = {w for part in passages(" ".join(words)) for w in part.split()}
    assert covered == set(words)


def test_retired_division_cannot_acquire_stale_sector_matches(ledger):
    ledger.execute("DELETE FROM division WHERE id='v'")
    ledger.execute("INSERT INTO division_sic VALUES('v','49100','stale','Sector rule')")
    ledger.execute("INSERT INTO sic_review VALUES('v','stale','old','Candidates')")
    assert not ledger.execute(
        "SELECT 1 FROM division_sic WHERE division_id='v'"
    ).fetchone()
    assert not ledger.execute(
        "SELECT 1 FROM sic_review WHERE division_id='v'"
    ).fetchone()


def test_manual_sector_decisions_apply_to_search_and_paths_without_erasing_the_source(
    ledger,
):
    annotate(ledger, "v", "49100", "exclude", "Out of scope")
    assert not vote_search(ledger, {"q": "49100"})["results"]
    assert connections(ledger, {"id": "v"})["paths"][0]["score"] == 1
    annotate(
        ledger, "v", "49100", "include", "Bill clause 2", "https://example.org/bill"
    )
    link = next(
        s for s in vote_detail(ledger, {"id": "v"})["sectors"] if s["code"] == "49100"
    )
    assert (
        link["method"] == "Researcher included"
        and link["source_url"] == "https://example.org/bill"
    )
    annotate(ledger, "v", "49100", "reset")
    assert connections(ledger, {"id": "v"})["paths"][0]["score"] == 2
    assert ledger.execute("SELECT count(*) FROM sic_annotation").fetchone()[0] == 3
