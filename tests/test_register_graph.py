import json
import sqlite3

from division_ledger import register_graph
from division_ledger.declaration_display import source_fields
from division_ledger.interests import EXTRA_SCHEMA
from division_ledger.register_values import historical_value, ingest, official_value
from division_ledger.server import declarations, interest_timeline, member_search
from division_ledger.service_periods import intervals
from division_ledger.storage import Archive, connect


def test_editions_plot_original_categories_nil_absence_and_partial_sources(tmp_path):
    db = connect(tmp_path)
    db.executescript(EXTRA_SCHEMA)
    with db:
        for n in range(1, 5):
            db.execute(
                "INSERT INTO register_edition VALUES(?,?,?)",
                (f"e{n}", f"2024-0{n}-01", "https://example.org/edition"),
            )
        db.execute(
            "INSERT INTO register_nil_return VALUES('e2','a','Alex','https://example.org/e2')"
        )
        db.execute(
            "INSERT INTO register_archived_chapter VALUES('e3','A',NULL,'no matching capture')"
        )
        db.execute(
            "INSERT INTO interest(id,member_id,category,description,source) VALUES('record','alias','Miscellaneous','Revised description','Commons Register API')"
        )
        db.execute(
            "INSERT INTO interest(id,member_id,category,description) VALUES('nil','b','','Nil.')"
        )
        db.execute(
            "INSERT INTO interest(id,member_id,category,description) VALUES('absent','c','','The member has not taken her seat.')"
        )
        old = json.dumps(
            {
                "fields": {
                    "Category": "Registrable shareholdings",
                    "Summary": "Originally published wording",
                    "Link": "https://example.org/original",
                }
            }
        )
        updated = json.dumps(
            {"fields": {"Category": "Miscellaneous", "Summary": "Revised description"}}
        )
        db.executemany(
            "INSERT INTO register_entry VALUES(?,?,?)",
            [
                ("e1", "record", old),
                ("e3", "record", updated),
                ("e1", "nil", "{}"),
                ("e1", "absent", "{}"),
            ],
        )
    aliases = {"a": "a", "alias": "a", "b": "b", "c": "c"}
    result = register_graph.timeline(db, aliases, "2024-01-01", "2024-12-31")
    first, second, third, fourth = result["editions"]
    assert first["members"]["a"]["counts"] == {"Shareholdings": 1}
    assert first["members"]["b"] == {"nil": True, "counts": {}}
    assert "c" not in first["members"]
    assert second["members"]["a"] == {"nil": True, "counts": {}}
    assert third["partial"] and third["members"]["a"]["counts"] == {"Miscellaneous": 1}
    assert fourth["members"] == {}
    assert result["categories"] == ["Miscellaneous", "Shareholdings"]
    details = register_graph.entries(db, aliases, "e1", "Shareholdings")
    assert [(d["member_id"], d["description"], d["url"]) for d in details] == [
        ("a", "Originally published wording", "https://example.org/original")
    ]
    assert register_graph.entries(db, aliases, "e1", "Miscellaneous") == []
    assert [
        e["id"]
        for e in register_graph.timeline(db, aliases, "2024-03-01", "2024-03-31")[
            "editions"
        ]
    ] == ["e3"]
    db.close()


def test_search_orders_service_and_preserves_distinct_spells(tmp_path):
    def term(person, start, end, join="general_election", leave="general_election"):
        return {
            "person_id": person,
            "start_date": start,
            "end_date": end,
            "start_reason": join,
            "end_reason": leave,
        }

    terms = [
        term("current", "2015-05-07", "2019-11-06"),
        term("current", "2019-12-13", "2021-09-01", leave="changed_party"),
        term("current", "2021-09-02", None, join="changed_party"),
        term("return", "1992-04-09", "1993-05-01", leave="resigned"),
        term("return", "2001-06-07", "2004-04-11"),
        term("single", "1978", "1978"),
        term("old", "1890-07-01", "1892-06-28"),
    ]
    db = connect(tmp_path)
    db.row_factory = sqlite3.Row
    people = ["old", "current", "return", "single", "unknown"]
    with db:
        db.executemany(
            "INSERT INTO member VALUES(?,?)", ((m, "Sam " + m) for m in people)
        )
        db.executemany(
            "INSERT INTO member_service_period VALUES(?,?,?)",
            intervals(terms, {m: m for m in people}),
        )
    found = member_search(db, {"q": "sam"})
    assert [m["id"] for m in found] == ["current", "return", "single", "old", "unknown"]
    assert found[0]["service_periods"] == [{"start": "2015-05-07", "end": None}]
    assert found[1]["service_periods"] == [
        {"start": "2001-06-07", "end": "2004-04-11"},
        {"start": "1992-04-09", "end": "1993-05-01"},
    ]
    assert found[-1]["service_periods"] == []
    db.close()


def test_declarations_show_source_dates_and_separate_glued_address_labels(tmp_path):
    db = connect(tmp_path)
    db.row_factory = sqlite3.Row
    with db:
        db.execute("INSERT INTO member VALUES('m','Alex')")
        db.execute(
            "INSERT INTO register_edition VALUES('edition','2001-05-03','https://example.org')"
        )
        db.execute("""INSERT INTO interest(id,member_id,category,description,registered_on)
        VALUES('old','m','Support','Name of donor: Example LtdAddress: 42 High StHours: 2',NULL),
        ('dated','m','Miscellaneous','Unpaid role','2004-06-08')""")
        db.execute("INSERT INTO register_entry VALUES('edition','old','{}')")
    dated, old = declarations(db, {"ids": "m"})["results"]
    assert (dated["date_label"], dated["display_date"]) == ("Registered", "2004-06-08")
    assert (old["date_label"], old["display_date"]) == ("First listed", "2001-05-03")
    assert [(f["label"], f["value"]) for f in old["fields"]] == [
        ("Name of donor", "Example Ltd"),
        ("Address", "42 High St"),
        ("Hours", "2"),
    ]
    html = json.dumps(
        {"items": ["<item>First paragraph.<br/>Second paragraph.</item>"]}
    )
    assert [f["value"] for f in source_fields("", html)] == [
        "First paragraph.",
        "Second paragraph.",
    ]
    structured = json.dumps(
        {
            "fields": {
                "DonorName": "Example Ltd",
                "DonorPublicAddress": "42 High St",
                "Value": "230.00",
            }
        }
    )
    assert [(f["label"], f["value"]) for f in source_fields("Gift", structured)] == [
        ("", "Gift"),
        ("Donor", "Example Ltd"),
        ("Donor address", "42 High St"),
        ("Value", "£230.00"),
    ]
    db.close()


def test_values_distinguish_receipts_rates_bounds_and_number_formats():
    donor_values = {
        "Donors_Name_1": "A",
        "Donors_Value_1": "7.10",
        "Donors_Name_2": "B",
        "Donors_Value_2": "3.20",
    }
    official_cases = [
        ({"Value": "3000.00", "RegularityOfPayment": "Monthly"}, (None, 3600000)),
        (donor_values, (1030, None)),
        ({"Value": "20", **donor_values}, (2000, None)),
        ({"ShareholdingThreshold": "Over £70,000"}, None),
    ]
    for fields, expected in official_cases:
        value = official_value(fields)
        assert (value[:2] if value else None) == expected
    historic_cases = [
        (
            "Employment and earnings",
            "Received £700. Hours: 3 hrs a week.",
            None,
            (70000, None),
        ),
        (
            "Employment and earnings",
            "Annual salary of £19,028.80.",
            None,
            (None, 1902880),
        ),
        ("Employment and earnings", "Annual salary of £19,028,80.", None, None),
        ("Directorships", "£5,001–£10,000", None, None),
        ("Property", "Valued at £70,000 or more.", None, None),
        (
            "Employment and earnings",
            "£25 M&S Voucher for speaking.",
            None,
            (2500, None),
        ),
        ("Donations", "£1,000 M. Norton-Griffiths", 100000, (100000, None)),
        ("Donations", "Donation of £2m.", None, (200000000, None)),
    ]
    for category, text, stored, expected in historic_cases:
        value = historical_value(category, text, stored)
        assert (value[:2] if value else None) == expected


def test_value_graph_uses_each_editions_amount_and_refreshes_a_corrected_edition(
    tmp_path,
):
    db = connect(tmp_path)
    db.executescript(EXTRA_SCHEMA)
    with db:
        db.executemany(
            "INSERT INTO register_edition VALUES(?,?,?)",
            [("e1", "2024-02-01", "source"), ("e2", "2024-03-01", "source")],
        )
        db.executemany(
            "INSERT INTO register_import VALUES(?,?,?)",
            [("e1", "hash-1", "1"), ("e2", "hash-2", "1")],
        )
        db.executemany(
            "INSERT INTO interest(id,member_id,source) VALUES(?,'mp','Commons Register API')",
            [("gift",), ("unvalued",)],
        )
        for edition, amount in [("e1", "200"), ("e2", "250")]:
            db.execute(
                "INSERT INTO register_entry VALUES(?,?,?)",
                (
                    edition,
                    "gift",
                    json.dumps(
                        {
                            "fields": {
                                "Category": "Gifts",
                                "Value": amount,
                                "Summary": "Reported gift",
                            }
                        }
                    ),
                ),
            )
            db.execute(
                "INSERT INTO register_entry VALUES(?,?,?)",
                (
                    edition,
                    "unvalued",
                    json.dumps(
                        {
                            "fields": {
                                "Category": "Miscellaneous",
                                "Summary": "Unpaid role",
                            }
                        }
                    ),
                ),
            )
    archive = Archive(tmp_path)
    ingest(db, archive, daily=True)
    ranges = {"mp": "mp"}
    first, last = register_graph.timeline(db, ranges, "2024-01-01", "2024-12-31")[
        "editions"
    ]
    assert first["members"]["mp"]["amounts"] == {"Gifts and hospitality": 20000}
    end = last["members"]["mp"]
    assert end["amounts"] == {"Gifts and hospitality": 25000}
    assert sum(end["valued"].values()) == 1 and sum(end["counts"].values()) == 2
    with db:
        db.execute(
            "UPDATE register_import SET content_hash='hash-3' WHERE edition_id='e2'"
        )
        db.execute(
            "UPDATE register_entry SET raw_json=? WHERE edition_id='e2' AND interest_id='gift'",
            (
                json.dumps(
                    {
                        "fields": {
                            "Category": "Gifts",
                            "Value": "0",
                            "Summary": "Corrected gift",
                        }
                    }
                ),
            ),
        )
    ingest(db, archive, daily=True)
    assert (
        register_graph.entries(db, ranges, "e2", "Gifts and hospitality")[0][
            "amount_pence"
        ]
        == 0
    )
    assert (
        register_graph.entries(db, ranges, "e1", "Gifts and hospitality")[0][
            "amount_pence"
        ]
        == 20000
    )
    db.close()


def test_receipt_months_count_canonical_donations_by_member_and_receipt_day(tmp_path):
    db = connect(tmp_path)
    db.row_factory = sqlite3.Row
    db.executescript(EXTRA_SCHEMA)
    with db:
        db.execute("INSERT INTO member_alias VALUES('old-member-id','mp')")
        db.executemany(
            """INSERT INTO interest(id,member_id,received_on,amount_pence,donor,registered_on,
               is_donation,category,source_url) VALUES(?,?,?,?,'A donor','2024-08-01',1,
               'Donations and support','https://example.org/declaration')""",
            [
                ("gift", "mp", "2023-11-14", 100001),
                ("old-wording", "mp", "2023-11-14", 100001),
                ("separate-gift", "old-member-id", "2023-11-14", 100001),
                ("earlier-in-month", "mp", "2023-11-01", 49),
                ("zero", "mp", "2023-12-01", 0),
                ("other-mp-gift", "other-mp", "2023-11-14", 560),
                ("no-date", "mp", None, 5000),
                ("invalid-date", "mp", "2023-02-30", None),
                ("no-value", "mp", "2023-11-14", None),
            ],
        )
        db.execute("INSERT INTO register_interest_alias VALUES('old-wording','gift')")
        for edition, day in [("aug", "2024-08-04"), ("sep", "2024-09-02")]:
            db.execute(
                "INSERT INTO register_edition VALUES(?,?,'source')", (edition, day)
            )
            db.execute("INSERT INTO register_entry VALUES(?,'gift','{}')", (edition,))
            db.execute(
                "INSERT INTO register_entry_value VALUES(?,'gift',100001,NULL,'Published value')",
                (edition,),
            )
        db.execute("""INSERT INTO interest(id,member_id,received_on,amount_pence,is_donation)
                   VALUES('salary','mp','2023-11-14',10000,0)""")
        db.execute("""INSERT INTO commission_donation(id,member_id,received_on,amount_pence)
                   VALUES('ec','mp','2023-11-14',100001)""")

    selection = {"ids": "mp,other-mp"}
    graph = interest_timeline(db, selection)
    assert [
        edition["members"]["mp"]["amounts"]["Donations and support"]
        for edition in graph["editions"]
    ] == [100001, 100001]
    receipts = graph["receipts"]
    assert (receipts["undated"], receipts["undated_pence"], receipts["unvalued"]) == (
        2,
        5000,
        1,
    )
    november, december = receipts["months"]
    assert [november["id"], december["id"]] == ["2023-11", "2023-12"]
    assert december["members"]["mp"]["amount_pence"] == 0
    assert november["members"]["other-mp"]["amount_pence"] == 560
    total = november["members"]["mp"]
    assert (
        total["amount_pence"]
        == 200051
        == sum(r["amount_pence"] for r in total["entries"])
    )
    assert [r["id"] for r in total["entries"]] == [
        "earlier-in-month",
        "gift",
        "separate-gift",
    ]
    assert total["entries"][1] == {
        "id": "gift",
        "donor": "A donor",
        "received": "2023-11-14",
        "registered": "2024-08-01",
        "amount_pence": 100001,
        "url": "https://example.org/declaration",
    }

    day = interest_timeline(db, {**selection, "from": "2023-11-14", "to": "2023-11-14"})
    assert day["editions"] == []
    assert day["receipts"]["months"][0]["members"]["mp"]["amount_pence"] == 200002
    assert day["receipts"]["undated_pence"] == 5000
    august = interest_timeline(
        db, {**selection, "from": "2024-08-01", "to": "2024-08-31"}
    )
    assert august["receipts"]["months"] == [] and august["receipts"]["unvalued"] == 0
    assert interest_timeline(db, {})["receipts"]["months"] == []
    db.close()
