from contextlib import closing
from pathlib import Path

from division_ledger import motions
from division_ledger.storage import Archive, connect


def test_source_question_linkage_and_corrections(tmp_path: Path, monkeypatch) -> None:
    day = "2020-01-21"
    prefix = f"uk.org.publicwhip/debate/{day}"
    transcript = tmp_path / "current.xml"
    transcript.write_text(f"""<publicwhip latest="yes">
        <major-heading>Broadcasting</major-heading>
        <speech id="{prefix}b.10.1">
          <p>I beg to move,</p><p class="indent">That this House fund public broadcasting.</p>
          <p>This is my speech on an unrelated industry.</p></speech>
        <speech id="{prefix}b.10.2"><p>Some closing partisan rhetoric.</p>
          <p>Question put, That the original words stand part of the Question.</p>
          <p>The House divided: Ayes 20, Noes 10.</p></speech>
        <division id="{prefix}b.12.0" divnumber="007" divdate="{day}"/>
        <minor-heading>Different business</minor-heading>
        <speech id="{prefix}b.30.1"><p>Question put.</p></speech>
        <division id="{prefix}b.31.0" divnumber="8" divdate="{day}"/>
        </publicwhip>""")
    earlier = tmp_path / "old.xml"
    earlier.write_text(f"""<publicwhip latest="no"><gidredirect oldgid="{prefix}a.11.4"
          newgid="{prefix}b.12.0" matchtype="perfectmatch"/></publicwhip>""")
    listing = tmp_path / "index"

    def update_index(stamp: str):
        listing.write_text(
            f'<a href="debates{day}b.xml">b</a></td><td align="right">{stamp}  </td>'
        )

    update_index("2020-01-22 06:00")
    archive = Archive(tmp_path)
    reads = []

    def fetch(url: str, *, refresh: bool = False) -> Path:
        reads.append((url, refresh))
        return {
            motions.TRANSCRIPTS: listing,
            motions.TRANSCRIPTS + f"debates{day}b.xml": transcript,
            motions.TRANSCRIPTS + f"debates{day}a.xml": earlier,
        }[url]

    monkeypatch.setattr(archive, "fetch", fetch)
    bulk = [
        (
            prefix + "a.11.4",
            prefix + "a.9.1.1",
            prefix + "a.9.1",
            "Original words",
            "Question put, That the original words stand part of the Question.",
        )
    ]
    monkeypatch.setattr(motions, "_bulk", lambda archive, daily: bulk)
    with closing(connect(tmp_path)) as db:
        for key, number, text in [
            ("publicwhip:duplicate", "7", None),
            ("commons:99", "7", None),
            ("commons:100", "8", "Original wording from an archive."),
        ]:
            db.execute(
                "INSERT INTO division(id,held_on,number,motion,title,source) VALUES(?,?,?,?,?,?)",
                (key, day, number, text, "current title", "test"),
            )
        motions.ingest(db, archive, daily=False)
        saved = dict(db.execute("SELECT id,motion FROM division"))
        assert "That this House fund public broadcasting." in saved["commons:99"]
        assert (
            "rhetoric" not in saved["commons:99"]
            and "unrelated" not in saved["commons:99"]
        )
        assert saved["publicwhip:duplicate"] is None
        assert saved["commons:100"] == "Original wording from an archive."
        rows = db.execute("""SELECT division_id,kind,hansard_url FROM division_motion_evidence
            ORDER BY division_id,kind""").fetchall()
        assert [(key, kind) for key, kind, _ in rows] == [
            ("commons:100", "question_put"),
            ("commons:99", "linked_motion"),
            ("commons:99", "original_motion"),
            ("commons:99", "question_put"),
        ]
        assert all(url.endswith(day) for _, _, url in rows)

        # A revised edition removes a division and corrects its GID mapping.
        bulk.clear()
        transcript.write_text('<publicwhip latest="yes"/>')
        update_index("2020-02-01 06:00")
        motions.ingest(db, archive, daily=True)
        assert (motions.TRANSCRIPTS + f"debates{day}b.xml", True) in reads
        assert (
            db.execute("SELECT count(*) FROM division_motion_evidence").fetchone()[0]
            == 0
        )
        assert dict(db.execute("SELECT id,motion FROM division")) == {
            "commons:99": None,
            "publicwhip:duplicate": None,
            "commons:100": "Original wording from an archive.",
        }


def test_cross_date_match_needs_a_unique_number_and_both_tallies(
    tmp_path: Path,
) -> None:
    archive = Archive(tmp_path)
    with closing(connect(tmp_path)) as db:
        db.executescript(motions.SCHEMA)
        for key, day, num, ayes, noes in [
            ("commons:1", "2026-12-01", "150", 142, 300),
            ("commons:2", "2026-12-01", "151", 146, 288),
            ("commons:3", "2026-12-01", "152", 25, 30),
            ("commons:4", "2026-12-03", "152", 25, 30),
        ]:
            db.execute(
                """INSERT INTO division(id,held_on,number,title,source,official_ayes,official_noes)
                VALUES(?,?,?,'test title','Commons Votes API',?,?)""",
                (key, day, num, ayes, noes),
            )
        day = "2026-12-02"
        db.execute(
            "INSERT INTO motion_transcript_edition VALUES(?,?,?)", (day, "edition", "1")
        )
        for num, ayes, noes in [("150", 142, 300), ("151", 146, 287), ("152", 25, 30)]:
            gid = f"source/{num}"
            db.execute(
                "INSERT INTO motion_transcript_result VALUES(?,?,?,?,?,?,?,?)",
                (day, num, gid, ayes, noes, "heading", f"Business {num}", "official"),
            )
            db.execute(
                "INSERT INTO motion_transcript_question VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    day,
                    num,
                    gid,
                    gid,
                    "Question put, That the Bill be now read a Second time.",
                    "official",
                    None,
                    None,
                    None,
                    None,
                ),
            )
        motions._publish(db, archive, [])
        assert db.execute(
            "SELECT DISTINCT division_id FROM division_motion_evidence"
        ).fetchall() == [("commons:1",)]
        assert db.execute(
            "SELECT text FROM division_motion_evidence WHERE kind='debate_heading'"
        ).fetchone() == ("Business 150",)
        assert (
            "Business 150"
            not in db.execute(
                "SELECT motion FROM division WHERE id='commons:1'"
            ).fetchone()[0]
        )


def test_api_division_extracts_only_the_question() -> None:
    debate = {
        "Overview": {
            "Date": "2024-11-26T00:00:00",
            "House": "Commons",
            "Title": "Tobacco and Vapes Bill",
            "ExtId": "DEBATE",
        },
        "Items": [
            {
                "ItemType": "Contribution",
                "ExternalId": "SPEECH",
                "Value": "Here are my closing remarks.\r\n\r\n<em>Question put, </em>That the Bill be now read a Second time.",
            },
            {
                "ItemType": "Contribution",
                "ExternalId": "COLUMN",
                "Value": '<span class="column"></span>',
            },
            {
                "ItemType": "Division",
                "ExternalId": "DIV",
                "Value": "48|18:46|415|47|The House divided:",
            },
        ],
    }
    rows = motions._api_debate(
        debate, {("2024-11-26", "48")}, "https://example.test/debate.json"
    )
    assert len(rows) == 1
    assert rows[0][4] == "Question put, That the Bill be now read a Second time."
    assert rows[0][5].endswith("/DEBATE/TobaccoAndVapesBill#contribution-SPEECH")


def test_question_precedes_a_lobby_delay_and_keeps_numbered_motion_text() -> None:
    lines = [
        "A member's unrelated closing remarks.",
        "Question put,",
        "That, for the year ending in March:",
        "(1) funds be authorised for hospital equipment;",
        "(2) further funds be authorised for medicines.",
        "The House proceeded to a Division.",
        "I ask the Serjeant at Arms to investigate the delay in the No Lobby.",
        "The House divided:",
        "Ayes 175, Noes 33.",
    ]
    passages = [motions.Passage(t, "source", "official") for t in lines]
    question = motions._question(passages)
    assert question is not None and question.text == "\n".join(lines[1:5])


def test_hansard_outage_retains_prior_official_evidence(
    tmp_path: Path, monkeypatch
) -> None:
    today = motions.date.today().isoformat()
    archive = Archive(tmp_path)

    def unavailable(url: str, *, refresh: bool = False) -> Path:
        raise ConnectionError("service unavailable")

    monkeypatch.setattr(archive, "fetch", unavailable)
    with closing(connect(tmp_path)) as db:
        db.executescript(motions.SCHEMA)
        db.execute(
            "INSERT INTO motion_api_question VALUES(?,?,?,?,?,?,?)",
            (today, "1", "division", "speech", "Question put.", "official", "raw"),
        )
        motions._update_api(db, archive, {(today, "1")}, True)
        assert (
            db.execute("SELECT question_text FROM motion_api_question").fetchone()[0]
            == "Question put."
        )
        assert (
            "service unavailable"
            in db.execute("SELECT result FROM motion_source_status").fetchone()[0]
        )


def test_deferred_result_and_brief_interruption_do_not_import_speeches(
    tmp_path: Path,
) -> None:
    path = tmp_path / "commons.xml"
    path.write_text("""<publicwhip latest="yes">
      <minor-heading id="h">Motion one</minor-heading>
      <speech id="speaker"><p>Question put, That this House approve the order.</p></speech>
      <speech id="interruption"><p>You can't take it.</p></speech>
      <speech id="chair"><p>Please calm down.</p><p>The House divided:</p><p>Ayes 10, Noes 5.</p></speech>
      <division id="d1" divnumber="1"/>
      <minor-heading id="h2">Deferred division</minor-heading>
      <speech id="tally"><p>The House divided:</p></speech>
      <division id="d2" divnumber="2"/>
      <speech id="reporter" nospeaker="true"><p>That this House approve the levy.</p>
        <p>Question accordingly agreed to.</p></speech>
      </publicwhip>""")
    rows = motions._transcript(path, "2026-12-01")
    assert [(r[3], r[4]) for r in rows] == [
        ("speaker", "Question put, That this House approve the order."),
        ("reporter", "That this House approve the levy."),
    ]


def test_older_amendment_formula_and_lobby_notice() -> None:
    wording = (
        "Question, That the proposed words be there added, put forthwith, "
        "pursuant to Standing Order No. 31 (Questions on amendments):—"
    )
    items = [
        motions.Passage(t, "source", "official")
        for t in (
            wording,
            "I ask the Serjeant at Arms to investigate the delay in the Aye Lobby.",
            "The House divided: Ayes 281, Noes 175.",
        )
    ]
    assert motions._question(items) == items[0]
