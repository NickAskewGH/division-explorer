from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from division_ledger.historical_archive import (
    Roll,
    parse_sitting,
    parse_volume,
    read_table,
)
from division_ledger.historical_dates import correct
from division_ledger.historical_index import parse_html


def test_split_division_and_totals_interleaved_with_speeches():
    # The parliamentary XML splits printed columns across XML blocks and occasionally
    # places the opening of the Aye list before the speech and the announced result.
    house = ET.fromstring("""<housecommons><debates><section><title>Railway Bill</title>
        <division><table><tr><th>Division No.130.]</th><th>AYES.</th></tr>
        <tr><td>Bell, Sir William</td></tr></table></division><p>Further debate.</p>
        <p>Question put, That Clause 2 stand part of the Bill.</p>
        <p>The Committee divided: Ayes, 2; Noes, 1.</p>
        <division><table><tr><td>Black, J.</td></tr></table>
        <table><tr><th>NOES.</th></tr><tr><td>Brown, A.</td></tr></table></division>
        </section></debates></housecommons>""")
    (vote,) = parse_sitting(house, "1935-04-01", "volume")
    assert (vote.number, vote.ayes, vote.noes) == ("130", 2, 1)
    assert vote.names == [
        ("Aye", "Bell, Sir William"),
        ("Aye", "Black, J."),
        ("No", "Brown, A."),
    ]
    assert "Clause 2" in vote.motion


def test_adjacent_columns_and_tellers():
    vote = Roll("1995-09-13", "section", "Finance Bill", "")
    read_table(
        vote,
        [
            ["AYES"],
            ["Joyce, P.", "Tellers for the Ayes:"],
            ["(Coventry)", "Mr. Norman King and"],
            ["Johnson, A.", "Ms. Jane Fox"],
            ["NOES"],
            ["Smith, Jane", "Jones, Ruth"],
        ],
    )
    assert vote.names == [
        ("Aye", "Joyce, P. (Coventry)"),
        ("Aye teller", "Mr. Norman King"),
        ("Aye", "Johnson, A."),
        ("Aye teller", "Ms. Jane Fox"),
        ("No", "Smith, Jane"),
        ("No", "Jones, Ruth"),
    ]


def test_contradictory_minorities_keep_printed_description():
    vote = Roll(
        "1804-02-02", "section", "Motion", "", ayes=24, noes=6, reported="Majority 72"
    )
    read_table(vote, [["List of the Minority."], ["Smith, J."]])
    assert vote.names == [("Minority", "Smith, J.")]


def test_repeated_encoded_dates_are_corrected_per_sitting(tmp_path: Path):
    path = tmp_path / "source.zip"
    with ZipFile(path, "w") as f:
        f.writestr(
            "S6CV0300P0.xml",
            """<hansard>
          <housecommons><date format="1997-11-04">Tuesday 4 November 1997</date>
          <p>The House divided: Ayes 4, Noes 5.</p></housecommons>
          <housecommons><date format="1997-11-04">Friday 14 November 1997</date>
          <p>The House divided: Ayes 22, Noes 11.</p></housecommons>
          <houselords><date format="1997-11-05">Wednesday 5 November 1997</date>
          <p>The House divided: Ayes 8, Noes 10.</p></houselords></hansard>""",
        )
    assert [(r.day, r.ayes, r.noes) for r in parse_volume(path)] == [
        ("1997-11-04", 4, 5),
        ("1997-11-14", 22, 11),
    ]
    assert correct("1101-08-10", "Thursday, 10th August, 1911.") == "1911-08-10"


def test_html_fallback_extracts_printed_tallies_and_tellers():
    html = """<p><a class='permalink'>§</a>Question put, That the Bill be read.</p>
        <p>The House divided: Ayes 2, Noes 1.</p>
        <div class='division' id='division_7'><table>
        <tr><td>Division No. 7</td><td>AYES</td></tr><tr><td>Smith, M.</td>
        <td>Grey, A.</td></tr><tr><td>NOES</td></tr><tr><td>Fox, B.</td></tr>
        </table></div>"""
    (vote,) = parse_html(html, "1969-01-02", "A bill")
    assert (vote.number, vote.ayes, vote.noes) == ("7", 2, 1)
    assert Counter(side for side, _ in vote.names) == {"Aye": 2, "No": 1}


def test_index_marker_on_financial_table_is_not_a_division():
    from division_ledger.historical_index import linked_roll

    page = """<div class='division' id='division_1'><table>
        <tr><td>Approved estimates</td><td>£</td></tr>
        <tr><td>Education</td><td>45,000</td></tr>
        </table></div>"""
    assert linked_roll(page, "1950-01-01", "Estimates", "1") is None


def test_index_number_can_be_an_anchor_on_part_of_the_published_roll():
    from division_ledger.historical_index import linked_roll

    page = """<p>The House divided: Ayes 1, Noes 0.</p>
        <div class='division' id='division_8'><table>
        <tr><td>Division No. 8O.]</td><td>AYES</td></tr>
        <tr><td>Smith, Jane</td></tr>
        </table></div>"""
    roll = linked_roll(page, "1953-02-09", "Railways", "8")
    assert roll and roll.number == "80" and roll.names == [("Aye", "Smith, Jane")]


def test_journal_running_header_spans_two_sittings_and_continues_after_midnight():
    from division_ledger.historical_journals import candidates

    leaves = [
        "6°—7° Martii.\nQuestion put, That leave be granted. The House divided.\n"
        "The House having continued to sit till after twelve of the clock on Saturday morning;\n"
        "Sabbati, 7° die Martii. Question put, That the Bill be read. The House divided.\n"
        "Text of the resolution. "
        + "Further proceedings. " * 55
        + "\nQuestion put, That the clause be read. The House divided.",
        "9° Martii.\nLunæ, 9° die Martii.\nPrayers. Question put, That the Bill pass. The House divided.",
    ]
    votes = candidates(leaves, 1829, 2)
    assert [(v[3], v[8]) for v in votes] == [
        ("1829-03-06", "1829-03-06"),
        ("1829-03-06", "1829-03-07"),
        ("1829-03-06", "1829-03-07"),
        ("1829-03-09", "1829-03-09"),
    ]


def test_debate_scan_identifies_chamber_and_preserves_ambiguously_merged_columns():
    from division_ledger.historical_debate_scans import name_lines, observations

    extract = "HOUSE OF LORDS.\nMonday, March 6. The House divided.\nHOUSE OF COMMONS.\nMonday, March 6. The Committee divided."
    assert list(observations(extract, 1809)) == [
        (extract.index("Committee"), "1809-03-06")
    ]
    assert list(
        name_lines("Smith, John\nMiller, R. Evans, W.\nHOUSE OF COMMONS,\nGrey, T.")
    ) == ["Smith, John", "Grey, T."]


def test_review_required_journal_evidence_carries_no_counts_and_excludes_quotations():
    import sqlite3

    from division_ledger.historical import prepare
    from division_ledger.historical_journals import (
        CANDIDATE_SCHEMA,
        index_pending_evidence,
    )
    from division_ledger.journals import SCHEMA

    db = sqlite3.connect(":memory:")
    prepare(db)
    db.executescript(SCHEMA + CANDIDATE_SCHEMA)
    db.execute(
        "INSERT INTO journal_page VALUES(71,10,'motion','https://example.test/page/n10')"
    )
    for i, status in enumerate(
        ("review required", "quoted historical precedent", "duplicate printed marker"),
        1,
    ):
        db.execute(
            "INSERT INTO historical_journal_candidate VALUES(71,10,?,0,'1816-02-09','1816-02-09','question','text',3,4,NULL,?)",
            (i, status),
        )
    index_pending_evidence(db)
    index_pending_evidence(db)
    assert list(
        db.execute(
            "SELECT division_id,locator,title,ayes,noes FROM historical_evidence"
        )
    ) == [("", "journal:71:10:1", "question", None, None)]
    db.close()


def test_scanned_lobbies_preserve_paired_names_outside_named_ballots():
    from division_ledger.historical_debate_scans import reported_list

    transcript = (
        "The House divided: for the question 5, against it 4.\nList of the Majority and Minority.\n"
        "MAJORITY.\nSmith, John\nPAIRED OFF.\nJones, T.\nMINORITY.\nGreen, A.\nTELLERS.\nReed, T.\n"
        "Mr. Long moved that the House adjourn."
    )
    found = reported_list(transcript, 0)
    assert found
    original, majority, minority = found
    assert "Jones, T." in original and "Jones" not in majority
    assert "Smith" in majority and "Green" in minority and "Reed" not in minority


def test_victorian_journal_dates_and_split_teller_columns():
    from datetime import date

    from division_ledger.historical_journal_later import (
        english_dates,
        session_start,
        tally,
    )

    assert session_start(
        "sim_great-britain-house-of-commons-journal_1868-1969_124"
    ) == (1868, 9)
    # The spine's erroneous century is checked against the printed sitting and weekday.
    page = "Wednesday, 23rd June, 1869.\nFriday, 23rd June, 1969.\n"
    assert list(english_dates(page, 1868, 9)) == [(0, date(1869, 6, 23))]
    printed = "Tellers for the (Mr. Herbert Gladstone, ) 135\nYeas, Mr. M’ Arthur:\nTellers for the (Sir William Walrond,\nNoes, Mr. Anstruther : } 155.\nSo it passed in the Negative."
    assert tally(printed) == (135, 155)


def test_teller_witnesses_require_unique_sitting_match():
    from collections import defaultdict

    from division_ledger.historical_journal_later import (
        Matches,
        compare_witnesses,
        distinctive_run,
    )

    m = object.__new__(Matches)
    day = "1871-04-20"
    m.rows = {day: [("a", 81, 90, "a procedural question")]}
    m.tellers = defaultdict(
        lambda: defaultdict(set),
        {"a": {"Aye teller": {"sixsmith", "grey"}, "No teller": {"wilson", "hall"}}},
    )
    printed = "Tellers for the Yeas, Mr Sixsmith and Mr Grey. Tellers for the Noes, Mr Wilson and Mr Hall. So it passed in the Negative."
    assert compare_witnesses(m, day, None, None, printed, "") == (
        "a",
        "same sitting and four named tellers",
    )
    m.rows[day].append(("b", 80, 90, "another procedural question"))
    m.tellers["b"] = m.tellers["a"]
    assert compare_witnesses(m, day, None, None, printed, "")[0] is None
    assert not distinctive_run(
        "Question being put, That the words proposed to be left out stand part of the question",
        "Question being put, That the words proposed to be left out stand part of the question",
    )


def test_journal_full_text_replaces_superseded_ocr_without_duplicate_hits():
    import sqlite3

    from division_ledger.historical import prepare
    from division_ledger.historical_journals import CANDIDATE_SCHEMA, index_pages
    from division_ledger.journals import SCHEMA

    db = sqlite3.connect(":memory:")
    prepare(db)
    db.executescript(SCHEMA + CANDIDATE_SCHEMA)
    db.execute(
        "INSERT INTO journal_page VALUES(155,22,'naval arsenals','https://example.org/page/22')"
    )
    db.execute("INSERT INTO historical_journal_version VALUES(155,'first','parser')")
    index_pages(db)
    index_pages(db)
    assert db.execute(
        "SELECT leaf FROM historical_journal_search WHERE historical_journal_search MATCH 'arsenals'"
    ).fetchall() == [(22,)]
    db.execute("UPDATE journal_page SET ocr='naval colleges'")
    db.execute("UPDATE historical_journal_version SET digest='second'")
    index_pages(db)
    assert (
        db.execute(
            "SELECT leaf FROM historical_journal_search WHERE historical_journal_search MATCH 'arsenals'"
        ).fetchall()
        == []
    )
    assert db.execute(
        "SELECT leaf FROM historical_journal_search WHERE historical_journal_search MATCH 'colleges'"
    ).fetchall() == [(22,)]
    db.close()


def test_multipart_journal_preserves_both_original_page_urls(tmp_path):
    import hashlib
    import json
    from contextlib import closing

    from division_ledger.historical import prepare
    from division_ledger.historical_journals import (
        CANDIDATE_SCHEMA,
        _store_volume,
        book_url,
    )
    from division_ledger.journals import SCHEMA
    from division_ledger.storage import connect

    parts = (
        "sim_great-britain-house-of-commons-journal_january-22-may-29-1846_101",
        "sim_great-britain-house-of-commons-journal_june-5-1846-january-12-1847_101",
    )
    paths = {}

    class Offline:
        def fetch(self, url):
            return paths[url]

    for part, book in enumerate(parts, 1):
        manifest = []
        for extension, data in [
            (
                "djvu.xml",
                f"<DOC><OBJECT><LINE><WORD>part{part}</WORD></LINE></OBJECT></DOC>",
            ),
            ("scandata.xml", "<scan/>"),
            ("djvu.txt", f"part{part}"),
        ]:
            raw = data.encode()
            p = tmp_path / (
                hashlib.sha256(raw).hexdigest() + "." + extension.split(".")[-1]
            )
            p.write_bytes(raw)
            paths[book_url(book, extension)] = p
            manifest.append(
                {
                    "name": book + "_" + extension,
                    "size": str(len(raw)),
                    "sha1": hashlib.sha1(raw).hexdigest(),
                }
            )
        meta = tmp_path / f"part{part}.json"
        meta.write_text(json.dumps({"files": manifest}))
        paths["https://archive.org/metadata/" + book] = meta
    with closing(connect(tmp_path)) as db:
        prepare(db)
        db.executescript(SCHEMA + CANDIDATE_SCHEMA)
        for _ in range(2):
            for n, book in enumerate(parts, 1):
                _store_volume(
                    db, Offline(), 101, book, None, {}, part=n, multipart=True
                )
        assert list(
            db.execute("SELECT leaf,ocr,source_url FROM journal_page ORDER BY leaf")
        ) == [
            (0, "part1", f"https://archive.org/details/{parts[0]}/page/n0/mode/1up"),
            (
                10000,
                "part2",
                f"https://archive.org/details/{parts[1]}/page/n0/mode/1up",
            ),
        ]
        assert (
            db.execute("SELECT count(*) FROM historical_journal_edition").fetchone()[0]
            == 2
        )


def test_conflicting_unconfirmed_journal_occurrences_stay_in_source_evidence():
    import sqlite3

    from division_ledger.historical import prepare
    from division_ledger.historical_journal_later import review_repeats
    from division_ledger.historical_journals import CANDIDATE_SCHEMA
    from division_ledger.journals import SCHEMA

    db = sqlite3.connect(":memory:")
    prepare(db)
    db.executescript(SCHEMA + CANDIDATE_SCHEMA)
    for leaf in (1, 2):
        url = f"https://example.org/{leaf}"
        db.execute(
            "INSERT INTO journal_page VALUES(101,?,?,?)", (leaf, "printing", url)
        )
        db.execute(
            "INSERT INTO historical_journal_candidate VALUES(101,?,1,10,'1846-06-05','1846-06-05','motion','printing',NULL,NULL,'eggers:test','same sitting and four named tellers')",
            (leaf,),
        )
        db.execute(
            "INSERT INTO historical_evidence VALUES('eggers:test',?,?,'1846-06-05',NULL,NULL,'motion',NULL,NULL)",
            (url, f"journal:101:{leaf}:1"),
        )
    review_repeats(db)
    assert db.execute(
        "SELECT count(division_id) FROM historical_journal_candidate"
    ).fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM historical_journal_overlap").fetchone() == (
        2,
    )
    assert db.execute(
        "SELECT count(*) FROM historical_evidence WHERE division_id=''"
    ).fetchone() == (2,)
    db.close()
