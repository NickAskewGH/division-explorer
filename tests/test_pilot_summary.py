import sqlite3
from contextlib import closing
from pathlib import Path


def test_summary_counts_named_voters_once_in_the_selected_register() -> None:
    schema = Path(__file__).resolve().parents[1] / "examples" / "commons_pilot.sql"
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(schema.read_text(encoding="utf-8"))
        db.executescript(
            """
            INSERT INTO register_publication VALUES (1, '2024-11-25'), (2, '2024-12-09');
            INSERT INTO division VALUES
                (7, 1, 'Example', '2024-11-26', NULL, 2, 1, 1, 'bill', 'debate');
            INSERT INTO ballot (division_id, member_id, recorded_as, member_name) VALUES
                (7, 10, 'Aye', 'Member A'), (7, 11, 'No', 'Member B'),
                (7, 12, 'Aye teller', 'Member C'), (7, 13, 'No vote recorded', 'Member D');
            INSERT INTO register_interest
                (register_id, interest_id, member_id, category, donor_identifier,
                 donor_identifier_source, source_url)
            VALUES
                (1, 1, 10, 'Gifts', '00001234', 'Companies House', 'a'),
                (1, 2, 10, 'Gifts', '00001234', 'Companies House', 'b'),
                (1, 3, 12, 'Gifts', '00001234', 'Companies House', 'c'),
                (1, 4, 13, 'Gifts', '00001234', 'Companies House', 'd'),
                (2, 5, 11, 'Gifts', '00001234', 'Companies House', 'e');
            """
        )
        assert db.execute("SELECT * FROM pilot_summary").fetchone() == (
            7,
            2,
            1,
            2,
            1,
            1,
        )
        assert db.execute(
            "SELECT interest_id, donor_identifier FROM vote_donor_companies ORDER BY interest_id"
        ).fetchall() == [(1, "00001234"), (2, "00001234")]
