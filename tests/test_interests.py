from contextlib import closing
from pathlib import Path

from division_ledger.interests import (
    EXTRA_SCHEMA,
    Entry,
    historic_entry,
    official_entry,
    put_edition,
    reconcile_receipts,
    xml_entries,
)
from division_ledger.interests_archive import pdf_nil_headings
from division_ledger.storage import connect


def test_pre_2015_register_fields_make_one_receipt(tmp_path: Path) -> None:
    xml = tmp_path / "archive.xml"
    xml.write_text("""<publicwhip><regmem personid="uk.org.publicwhip/person/12" membername="Jane Example">
        <category name="Sponsorships" type="4">
        <item>Name of donor: Canal Company</item><item>Address of donor: England</item>
        <item>Amount of donation: £2,300.10</item><item>Date of receipt of donation: 21 January 2010</item>
        <item>Donor status: company, registration no. 1234567</item>
        <item>(Registered 25 January 2010)</item></category></regmem>
        <regmem personid="uk.org.publicwhip/person/15" membername="Alex Example"><item>Nil.</item></regmem></publicwhip>""")
    members = {}
    receipt, nil = xml_entries(
        xml, "https://example.org/register", {"pw:12": "mnis:321"}, members
    )
    assert (receipt.member, receipt.donor, receipt.pence, receipt.company_number) == (
        "mnis:321",
        "Canal Company",
        230010,
        "01234567",
    )
    assert (receipt.received, receipt.registered) == ("2010-01-21", "2010-01-25")
    assert len(receipt.raw["items"]) == 6
    assert not nil.is_donation
    assert members["pw:15"] == "Alex Example"


def test_source_dates_and_donor_identifiers_require_evidence() -> None:
    entry = historic_entry(
        "mnis:1",
        "Sponsorships",
        "Name of donor: Community group Date of receipt: 1 January 2020 to 2 February 2020 "
        "Donor status: charity, registration no 1234567 (Registered 5 February 2020)",
        "url",
        {},
    )
    assert entry.received is None and entry.company_number is None
    assert entry.registered == "2020-02-05"
    entry = historic_entry(
        "mnis:1", "Sponsorships", "£2,005 from Jane Example", "url", {}
    )
    assert (entry.pence, entry.donor) == (200500, "Jane Example")
    row = {
        "ID": "288",
        "MNIS ID": "1",
        "Member": "Jane Example",
        "Category": "Donations",
        "Parent Interest ID": "192",
        "DonorCompanyIdentifier": "1223344",
        "DonorCompanyIdentifierSource": "Charity Commission",
        "Value": "24.37",
        "Link": "url",
        "ReceivedDate": "0204-02-01",
        "Registered": "2024-02-03",
    }
    published = official_entry(row, "PublishedInterest-Category_2.csv")
    assert published.is_donation and published.pence == 2437
    assert published.received is None and published.company_number is None
    assert published.raw["fields"]["Parent Interest ID"] == "192"


def test_repeated_publication_revisions_and_simultaneous_receipts(
    tmp_path: Path,
) -> None:
    with closing(connect(tmp_path)) as db:
        db.executescript(EXTRA_SCHEMA)

        def entry(text: str) -> Entry:
            return historic_entry(
                "mnis:9",
                "Sponsorships",
                f"Name of donor: Example Amount of donation: £500 Date of receipt: 9 March 2023 "
                f"(Registered 15 March 2023) {text}",
                "url",
                {"source": text},
            )

        def put(edition: str, items: list[Entry], digest: str) -> int:
            return put_edition(
                db,
                edition,
                edition,
                "url",
                tmp_path / digest,
                {"mnis:9": "Alex"},
                items,
            )

        assert put("2023-04-01", [entry("original")], "abc") == 1
        assert put("2023-04-15", [entry("corrected")], "def") == 1
        assert put("2023-04-15", [entry("corrected")], "def") == 0
        reconcile_receipts(db)
        assert db.execute(
            "SELECT count(*) FROM register_donation_event"
        ).fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM register_entry").fetchone() == (2,)
        put("2023-05-01", [entry("original"), entry("corrected")], "ghi")
        reconcile_receipts(db)
        assert db.execute(
            "SELECT count(*) FROM register_donation_event"
        ).fetchone() == (2,)


def test_nil_returns_allow_wrapped_constituency_and_exclude_other_content() -> None:
    text = "Smith, Jane (Northern Place and\nEastern Town)\nNil\n\nEvans, Sam (Central)\nNil.\n"
    assert list(pdf_nil_headings(text)) == [
        (
            "Smith, Jane (Northern Place and Eastern Town)",
            "Smith",
            "Jane",
            "Northern Place and Eastern Town",
        ),
        ("Evans, Sam (Central)", "Evans", "Sam", "Central"),
    ]


def test_embedded_printed_category_preserves_funded_visit(tmp_path: Path) -> None:
    source = tmp_path / "register.xml"
    source.write_text("""<publicwhip><regmem personid="p/1" membername="Test MP">
      <category name="Sponsorships"><item>Donations to my constituency party received from:</item>
      <item>Sample Name £500</item><item><span>6. Overseas visits</span></item>
      <item>Name of donor: Exchange</item><item>Amount of donation: £400</item>
      <item>Date of visit: 5 January 2010</item></category></regmem></publicwhip>""")
    heading, donation, visit = xml_entries(source, "evidence", {}, {})
    assert not heading.is_donation and donation.is_donation
    assert (visit.category, visit.donor, visit.pence, visit.is_donation) == (
        "Overseas visits",
        "Exchange",
        40000,
        False,
    )
    assert len(visit.raw["items"]) == 3


def test_same_edition_source_replacement_retains_previous_payload(
    tmp_path: Path,
) -> None:
    with closing(connect(tmp_path)) as db:
        db.executescript(EXTRA_SCHEMA)
        first = historic_entry(
            "mnis:7", "Sponsorships", "Donor £200", "url", {"version": "original"}
        )
        corrected = historic_entry(
            "mnis:7", "Sponsorships", "Donor £300", "url", {"version": "corrected"}
        )
        put_edition(
            db,
            "edition",
            "2020-01-01",
            "url",
            tmp_path / "a",
            {"mnis:7": "Member"},
            [first],
        )
        put_edition(
            db,
            "edition",
            "2020-01-01",
            "url",
            tmp_path / "b",
            {"mnis:7": "Member"},
            [corrected],
        )
        assert db.execute(
            "select json_extract(raw_json,'$.version') from register_replaced_entry"
        ).fetchone() == ("original",)
        assert db.execute(
            "select amount_pence from register_donation_event"
        ).fetchall() == [(30000,)]


def test_catalogue_detects_new_and_changed_historical_sources(
    tmp_path: Path, monkeypatch
) -> None:
    from division_ledger.interests import HTML_BASE, XML_BASE, history_catalogues
    from division_ledger.storage import Archive

    archive = Archive(tmp_path)
    xml_name = "regmem2010-01-01.xml"
    new_name = "regmem2010-01-15.xml"
    index_xml, index_html = tmp_path / "xml-index", tmp_path / "html-index"

    def listing(name: str, modified: str) -> str:
        return f'<tr><td><a href="{name}">{name}</a></td><td>{modified}</td><td>2K</td></tr>'

    index_xml.write_text(listing(xml_name, "2010-01-01"))
    index_html.write_text(listing("regmem2025-01-01.html", "2025-01-01"))
    old, corrected, new = (
        tmp_path / n for n in ("old.xml", "corrected.xml", "new.xml")
    )
    for path, amount in ((old, 10), (corrected, 50), (new, 15)):
        path.write_text(
            f'<publicwhip><regmem personid="pw/1" membername="Test"><category name="Sponsorships"><item>Example Ltd £{amount}</item></category></regmem></publicwhip>'
        )
    paths = {
        XML_BASE: index_xml,
        HTML_BASE: index_html,
        XML_BASE + xml_name: old,
        XML_BASE + new_name: new,
    }
    calls = []

    def fetch(url: str, *, refresh: bool = False) -> Path:
        calls.append((url, refresh))
        return paths[url]

    monkeypatch.setattr(archive, "fetch", fetch)
    with closing(connect(tmp_path)) as db:
        db.executescript(EXTRA_SCHEMA)
        history_catalogues(db, archive, {}, {})
        calls.clear()
        history_catalogues(db, archive, {}, {})
        assert calls == [(XML_BASE, True), (HTML_BASE, True)]
        paths[XML_BASE + xml_name] = corrected
        index_xml.write_text(
            listing(xml_name, "2010-02-01") + listing(new_name, "2010-02-01")
        )
        history_catalogues(db, archive, {}, {})
        assert (XML_BASE + xml_name, True) in calls
        assert (XML_BASE + new_name, False) in calls
        assert db.execute(
            "select amount_pence from register_donation_event order by 1"
        ).fetchall() == [(1500,), (5000,)]
        assert db.execute(
            "select count(*) from register_replaced_entry"
        ).fetchone() == (1,)


def test_ungrouped_xml_donor_fields_and_bare_nil_return(tmp_path: Path) -> None:
    source = tmp_path / "register.xml"
    source.write_text("""<publicwhip>
      <regmem personid="pw/1" membername="Test MP">
       <item>MP, Test (Sample constituency)</item>
       <item>(a) Donations to my constituency party or association:</item>
       <item>Name of donor: Example Ltd</item><item>Address of donor: private</item>
       <item>Amount of donation: £250</item><item>(Registered 8 March 2010)</item>
       <item><strong>6. Overseas visits</strong></item><item>Name of donor: Host</item>
       <item>Purpose of visit: meeting</item>
      </regmem><regmem personid="pw/2" membername="Another MP">Nil.</regmem>
    </publicwhip>""")
    names = {}
    rows = list(xml_entries(source, "https://example.test/register", {}, names))
    label, donation, visit, nil = rows
    assert not label.is_donation
    assert donation.donor == "Example Ltd" and donation.pence == 25000
    assert donation.is_donation and donation.registered == "2010-03-08"
    assert len(donation.raw["items"]) == 4
    assert not visit.is_donation and visit.category == "Overseas visits"
    assert nil.description == "Nil." and nil.member == "pw:2"
    with closing(connect(tmp_path)) as db:
        db.executescript(EXTRA_SCHEMA)
        put_edition(
            db,
            "edition",
            "2010-03-15",
            "https://example.test/register",
            source,
            names,
            rows,
        )
        assert db.execute(
            "SELECT edition_id,member_id FROM register_nil_return"
        ).fetchall() == [("edition", "pw:2")]


def test_family_html_bold_and_unclosed_paragraphs_and_original_mp_page() -> None:
    from division_ledger.interests_archive import MembersInEdition
    from division_ledger.interests_supplement import FAMILY, statements

    lookup = MembersInEdition(
        {
            "posts": [
                {
                    "id": "p",
                    "organization_id": "house-of-commons",
                    "area": {"name": "North"},
                },
                {
                    "id": "q",
                    "organization_id": "house-of-commons",
                    "area": {"name": "South"},
                },
            ],
            "memberships": [
                {"person_id": "pw/1", "post_id": "p", "end_date": "2010-02-01"},
                {"person_id": "pw/2", "post_id": "q"},
            ],
            "persons": [
                {
                    "id": "pw/1",
                    "other_names": [{"given_name": "Ann", "family_name": "Bell"}],
                },
                {
                    "id": "pw/2",
                    "other_names": [{"given_name": "Ian", "family_name": "Cross"}],
                },
            ],
        },
        "2010-04-01",
        {},
    )
    page = (
        "<P><B>BELL<B>, Ann (North)</B></B><UL>I employ my sister.</UL>"
        "<B>CROSS, Ian (South)</B><UL>I employ my brother.</UL><UL>I employ my wife.</UL>"
    )
    entries = list(statements(page, "archive", "family", lookup, {}))
    assert [(e.member, e.category, e.is_donation) for e in entries] == [
        ("pw:1", FAMILY, False),
        ("pw:2", FAMILY, False),
        ("pw:2", FAMILY, False),
    ]
    page = (
        "<h2>CROSS, Ian (South)</h2><h3>5. Gifts, benefits and hospitality (UK)</h3>"
        "<p>Name of donor: Host</p><p>Amount of donation: £20</p>"
        "<h3>8. Land and Property</h3><h3>A flat.</h3><h2>BELL, Ann (North)</h2><h3>Nil.</h3>"
    )
    gift, land, nil = statements(page, "archive", "member", lookup, {})
    assert (
        gift.member == "pw:2"
        and gift.donor == "Host"
        and gift.pence == 2000
        and not gift.is_donation
    )
    assert land.category == "Land and Property" and land.description == "A flat."
    assert nil.member == "pw:1" and nil.description == "Nil."


def test_printed_register_keeps_wrapped_seats_and_excludes_other_rosters() -> None:
    from division_ledger.interests_archive import MembersInEdition
    from division_ledger.interests_supplement import pdf_statements

    lookup = MembersInEdition(
        {
            "posts": [
                {
                    "id": "a",
                    "organization_id": "house-of-commons",
                    "area": {"name": "Northern Town"},
                },
                {
                    "id": "b",
                    "organization_id": "house-of-commons",
                    "area": {"name": "South"},
                },
            ],
            "persons": [
                {
                    "id": "pw/1",
                    "other_names": [{"given_name": "Ann", "family_name": "Bell"}],
                },
                {
                    "id": "pw/2",
                    "other_names": [{"given_name": "Bill", "family_name": "Cross"}],
                },
            ],
            "memberships": [
                {"person_id": "pw/1", "post_id": "a"},
                {"person_id": "pw/2", "post_id": "b"},
            ],
        },
        "2012-03-05",
        {},
    )
    text = """Part 1
BELL, Ann (Northern
Town)
4. Sponsorships
   Name of donor: Example Ltd
   Amount of donation: £500
   (Registered 4 March 2012)
CROSS, Bill (South)
   Nil.
Part 2
BELL, Ann (Northern Town)
   I employ my sister as my secretary.
"""
    roster = {}
    (receipt,) = pdf_statements(
        text, "register.pdf", lookup, {}, {"pw:2"}, roster=roster
    )
    assert (
        receipt.member == "pw:1"
        and receipt.donor == "Example Ltd"
        and receipt.pence == 50000
    )
    assert "Town)" not in receipt.description
    assert roster == {
        "pw:1": "BELL, Ann (Northern Town)",
        "pw:2": "CROSS, Bill (South)",
    }
    (family,) = pdf_statements(text, "register.pdf", lookup, {}, set(), "family")
    assert (
        family.description == "I employ my sister as my secretary."
        and not family.is_donation
    )
