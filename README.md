# Division Explorer

Explore UK Commons votes, MPs’ registered interests and political donations, with company and industry links from Corporate Investigator. The [member comparison](http://127.0.0.1:8765/#members) plots donations and registered interests. The [division explorer](http://127.0.0.1:8765/#votes) searches titles, motion wording, dates, division numbers and five-digit Companies House SIC codes.

## Screenshots

The **donation timeline** compares monthly donations declared by Rachel Reeves and Simon Clarke, grouped by receipt date from January 2023 to May 2024.

![Two lines compare monthly donation totals for Rachel Reeves and Simon Clarke across 42 dated register entries.](docs/screenshots/donation-timeline.png)

The **division explorer** shows how each party voted at the second reading of the Tobacco and Vapes Bill on 26 November 2024. It also identifies candidate SIC codes for tobacco manufacturing, wholesale and retail.

![Party-coloured voting bars show 415 Ayes and 47 Noes for the Tobacco and Vapes Bill, with three related tobacco industry codes below.](docs/screenshots/division-explorer.png)

## Running it

The project uses Python 3.12, uv, just, Ruff, Pyright and pytest-asyncio. The PDF register importer uses Poppler’s `pdftotext`. On this Linux host the web app and timer run as user systemd units. A clean installation uses these commands from the checkout.

```sh
just setup
just backfill
just services
```

The timer runs at 05:30 Europe/London and catches up after downtime. The updater checks the Commons vote catalogue, cross-source division records, the interests register and the entire Commission export. It refreshes the corporate lookup, motion evidence and SIC assessments. Frozen historical volumes have resumable checkpoints. Source failures are recorded in `sync_run`, independent stages continue, and systemd retries a failed run after 30 minutes.

```sh
just coverage
systemctl --user list-timers division-ledger-sync.timer
journalctl --user -u division-ledger-sync.service -n 50
just daily
just check
```

`just run` starts this checkout’s installed background web service on `127.0.0.1:8765`. Use `just stop` to stop that service.

`just serve` always runs the backend in the foreground. `just run` also runs in the foreground when this checkout has no installed service or when you pass arguments such as `--port 8766`. Press `Ctrl+C` in that terminal to stop a foreground backend.

`just backfill --only historical` replays the historical source stage. `just daily --only sectors` assesses new or changed division text.

## Local data

`data/ledger.sqlite3` holds the indexed research tables. `data/raw/manifest.sqlite3` maps each acquired source URL and content version to its SHA-256, file path, size and retrieval time. Files in `data/raw/` retain the publisher’s bytes. `DIVISION_LEDGER_DATA` selects an alternative data directory. To take a consistent live copy of the SQLite database, use SQLite’s backup API.

| Question | Tables |
| --- | --- |
| Who voted and with which party? | `division`, `ballot`, `member`, `member_term`, `member_service_period`, `member_name`, `member_alias` |
| What did the historical source print? | `journal_page`, `journal_teller`, `historical_journal_candidate`, `historical_debate_list`, `historical_evidence`, `historical_observed_name`, `eggers_raw_division`, `eggers_raw_vote`, `tapir_roll` |
| What wording and industries belong to a vote? | `division_motion_evidence`, `historical_evidence`, `effective_division_sic`, `division_sic`, `sic`, `sic_review` |
| Which historical reports still need alignment to a vote? | `historical_evidence`, `historical_report`, `report_sic`, `report_sic_review` |
| What did an MP declare in an edition? | `register_edition`, `register_observations`, `register_entry`, `interest`, `register_nil_return`, `register_visit_donor` |
| Which declarations count once on the donation timeline? | `register_donation_event`, `register_interest_alias` |
| Which entries contributed to a value or annual pay total in an edition? | `register_entry_value` stores fixed amounts and annualised recurring pay in pence with the basis for each value. |
| Who gave money to a party, association or MP? | `commission_donation`, `commission_member_link`, `commission_previous` |
| Which company numbers and SICs are independently linked? | `corporate_snapshot`, `corporate_sic` |
| What did the last update do? | `archive_coverage`, `sync_run`, `motion_source_status` |

`just sql` opens an interactive SQLite shell. A quoted query also works directly.

```sh
just sql "SELECT series, records, earliest, latest FROM archive_coverage"
just sql "SELECT held_on, title FROM division JOIN effective_division_sic ON division.id = effective_division_sic.division_id WHERE code = '12000' ORDER BY held_on DESC LIMIT 15"
just sql "SELECT member.name, i.received_on, i.donor, i.amount_pence FROM register_donation_event i JOIN member ON member.id = i.member_id WHERE member.name LIKE '%Gove%' ORDER BY i.received_on"
```

Money is stored in integer pence. Dates use ISO format. The comparison opens with two editable example MPs and remembers the selection in this browser. The source selector chooses Commons declarations or payments the Commission attributes to an individual MP. It keeps party, constituency association and other recipients queryable in the full Commission table. The chart supports receipt date and registration or reporting date. Undated and unquantified declarations remain in the records. The declarations browser also includes employment, gifts, property, shareholdings and sponsored visits.

## Reading a division

The chart uses party affiliation on the sitting date where known. It distinguishes published counts, named voters, tellers, recorded abstentions, and MPs without a recorded vote. A member appearing in both lobbies counts once in the abstention bar. Where a published total exceeds the named roll, a grey segment shows the difference. The vote margin is published Ayes minus published Noes when both totals are available.

Each assessed division has a row in `sic_review`. The classifier compares its title, motion and linked parliamentary wording with the 731-code Companies House SIC catalogue, using industry vocabulary, ONS descriptions and a local sentence-embedding model. Long texts are assessed in overlapping passages. Each candidate retains its matching phrase or similarity evidence. A procedural or unmatched division keeps its status. These codes are research candidates.

Use `just sic include DIVISION CODE --note "Reason" --source URL` to add or confirm an industry link, `just sic exclude DIVISION CODE` to hide a candidate, and `just sic reset DIVISION CODE` to return to the automatic result. The explorer, industry search and donor connection scores read `effective_division_sic`. Your decisions survive rescoring and remain in `sic_annotation`.

The donor connection view follows a voting MP to a dated company donation, then to the company’s SICs in Corporate Investigator. It uses the registered company number and includes receipts on or before the sitting date. The displayed score counts the distinct SICs shared by the company and division. The named corporate build supplies the SIC observation date context. To explore directors and ownership in Corporate Investigator, copy the company number from the graph, open Corporate Investigator and paste it into the search field. Its local UI defaults to port 5183 and can be configured with `DIVISION_LEDGER_CI_URL`.

Corporate Investigator is read through its active local Companies House Parquet build. Only the industry observations for company numbers found in the parliamentary archive are indexed. The original corporate extract and its checksum are retained locally. Set `DIVISION_LEDGER_CI_BUILD` to an explicit build directory when several builds are active.

### MP search and the registered interests graph

Partial-name searches show Commons service spells in reverse chronological order. Serving MPs appear first, then former MPs by their last recorded service date. Re-election at the next general election and a change of party can continue a spell. Original constituency terms and their date precision remain available in `member_term`.

The registered interests graph counts the entries printed for each selected MP in each edition. Filter by interest category or publication date. Select a point to read its original declarations, including unpaid and unvalued interests. A nil return counts as zero. Missing observations interrupt the line, and hollow points identify the surviving records in a partial edition. [Registered interests graph](http://127.0.0.1:8765/#registered-interests)

Switch to **Total value (£)** to sum each edition’s stated sterling amounts, including valued gifts and sponsored visits. The point shows how many entries supplied an amount. **Recurring pay (£/year)** displays annual rates and annualises explicit monthly, weekly and quarterly rates. Open the point to inspect the original amounts and frequencies. Bands, asset-reporting thresholds and hourly rates with unknown working hours remain visible in the declarations. An entry repeated in successive publications contributes to each edition in which it appears.

Under **Total value (£)**, choose **By receipt month** to see each MP’s register donations grouped by calendar month. Each valued donation counts once on its receipt date, including receipts that predate the MP’s first edition. The date filter applies to the actual day received. Select a bar for the donors, amounts, receipt dates and source declarations. The chart reports undated donations separately.

The declarations list shows the registration date beside each heading. An entry with no supplied registration date shows the first recovered register edition containing it. Donor names, addresses, values and other published fields have separate rows. [All registered interests](http://127.0.0.1:8765/#declarations)

## Coverage and sources

The archive includes searchable original Commons Journals for 1801–1900, alongside the debate transcripts and named roll calls. Scans from 1816 and 1829 complete two years that are absent from the main Historic Hansard division index. The Journal records include tellers, the printed question, published totals and the scan location where available. Source observations with a provisional date or uncertain match remain individually queryable and carry their review status. [Commons Journal collection](https://archive.org/details/pub_great-britain-house-of-commons-journal)

The earliest local division is the **2 February 1801** amendment to the address in reply to the King’s Speech. The printed return gives 245 Ayes, 63 Noes and the four tellers. The first three UK Commons Journals preserve the contemporaneous questions and tallies. Later sources vary from named roll calls to aggregate totals. Unaligned and unnumbered historical observations remain searchable in `historical_evidence` with an empty `division_id`. [First division scan](https://archive.org/details/sim_great-britain-house-of-commons-journal_january-22-october-22-1801_56/page/n12/mode/1up) · [Historic Hansard](https://api.parliament.uk/historic-hansard/) · [Commons Votes](https://votes.parliament.uk/votes/commons)

The earliest recovered register edition is **30 October 1998**, with surviving chapters identified individually in `register_archived_chapter`. The first complete recovered edition is **2 December 1998**. Parliament’s first printed register appeared in 1975. Older published register dates and an MP’s earliest receipt date are separate facts. [Archived October index](https://web.archive.org/web/19981207014815id_/http://www.parliament.the-stationery-office.co.uk:80/pa/cm199798/cmregmem/memi02.htm) · [Parliament’s register catalogue](https://members.parliament.uk/members/commons/interests/publications) · [Historical register XML](https://www.theyworkforyou.com/pwdata/scrapedxml/regmem/) · [1975 publication](https://hansard.parliament.uk/Commons/1975-11-28/debates/354f8268-4dfd-4b65-a558-7774c6fd98b2/RegisterOfMembersInterests)

The Commission download covers all recipient types in the public UK donations register, with receipts from **1 January 2001**. The importer reconciles unique references with the publisher’s reported record count on every refresh. Corrections and removals keep the previous source row. [Electoral Commission donations](https://search.electoralcommission.org.uk/Search/Donations)

Contains Parliamentary information licensed under the Open Parliament Licence v3.0. Modern membership, division and motion sources include mySociety, TheyWorkForYou and Public Whip. [Members and identifiers](https://github.com/mysociety/parlparse) · [Division data](https://www.theyworkforyou.com/pwdata/votes/) · [Parliamentary motions](https://pages.mysociety.org/parl-motion-detector/datasets/parliamentary_motions/latest) · [Open Parliament Licence](https://www.parliament.uk/site-information/copyright-parliament/open-parliament-licence/)

Historical research data include the History of Parliament Trust and Andrew Eggers and Arthur Spirling, *Electoral Security as a Determinant of Legislator Activity, 1832–1918*. David Firth and Arthur Spirling’s *Divisions of the United Kingdom House of Commons, from 1992 to 2003 and beyond* (2003) provides additional roll calls. Warwick supplies the tapiR voting data for non-commercial use. [Eggers–Spirling database](https://andy.egge.rs/eggers_spirling_database.html) · [Firth–Spirling sources and terms](https://warwick.ac.uk/fac/sci/statistics/staff/academic-research/firth/software/tapir/)

The industry catalogue uses Companies House’s condensed list and the ONS SIC 2007 descriptions. The local semantic classifier uses the pinned all-MiniLM-L6-v2 model. [Companies House SIC](https://resources.companieshouse.gov.uk/sic/) · [ONS classification](https://onsdigital.github.io/dp-classification-tools/standard-industrial-classification/) · [Model and licence](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
