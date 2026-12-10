CREATE TABLE source_snapshot (
    name TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    body BLOB NOT NULL
);

CREATE TABLE register_publication (
    id INTEGER PRIMARY KEY,
    published_on TEXT NOT NULL
);

CREATE TABLE division (
    id INTEGER PRIMARY KEY,
    sitting_number INTEGER NOT NULL,
    title TEXT NOT NULL,
    held_at TEXT NOT NULL,
    publication_updated TEXT,
    official_ayes INTEGER NOT NULL,
    official_noes INTEGER NOT NULL,
    register_id INTEGER NOT NULL REFERENCES register_publication(id),
    bill_url TEXT NOT NULL,
    debate_url TEXT NOT NULL
);

CREATE TABLE ballot (
    division_id INTEGER NOT NULL REFERENCES division(id),
    member_id INTEGER NOT NULL,
    recorded_as TEXT NOT NULL,
    member_name TEXT NOT NULL,
    party TEXT,
    constituency TEXT,
    proxy_name TEXT,
    PRIMARY KEY (division_id, member_id, recorded_as)
);

CREATE TABLE division_sic (
    division_id INTEGER NOT NULL REFERENCES division(id),
    sic_code TEXT NOT NULL,
    industry TEXT NOT NULL,
    status TEXT NOT NULL,
    rationale TEXT NOT NULL,
    evidence_url TEXT NOT NULL,
    PRIMARY KEY (division_id, sic_code)
);

CREATE TABLE register_interest (
    register_id INTEGER NOT NULL REFERENCES register_publication(id),
    interest_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    parent_interest_id INTEGER,
    registered_on TEXT,
    published_on TEXT,
    start_date TEXT,
    end_date TEXT,
    received_date TEXT,
    declared_value TEXT,
    donation_source TEXT,
    summary TEXT,
    donor_name TEXT,
    donor_identifier TEXT,
    donor_identifier_source TEXT,
    source_url TEXT NOT NULL,
    PRIMARY KEY (register_id, interest_id)
);
CREATE INDEX interest_by_member ON register_interest(register_id, member_id);

CREATE TABLE debate_contribution (
    debate_url TEXT NOT NULL,
    position INTEGER NOT NULL,
    contribution_id TEXT,
    member_id INTEGER NOT NULL,
    body_as_published TEXT NOT NULL,
    PRIMARY KEY (debate_url, position)
);
CREATE INDEX contribution_by_member ON debate_contribution(debate_url, member_id);

CREATE VIEW vote_donor_companies AS
SELECT d.id AS division_id, d.held_at, b.member_id, b.member_name, b.recorded_as,
       i.register_id, i.interest_id, i.category, i.donor_name, i.donor_identifier,
       i.donation_source, i.received_date, i.declared_value, i.source_url
FROM division d
JOIN ballot b ON b.division_id = d.id AND b.recorded_as IN ('Aye', 'No')
JOIN register_interest i ON i.register_id = d.register_id AND i.member_id = b.member_id
WHERE i.donor_identifier_source = 'Companies House'
  AND NULLIF(TRIM(i.donor_identifier), '') IS NOT NULL;

-- Count people once even when they have several register entries.
CREATE VIEW pilot_summary AS
SELECT d.id AS division_id, d.official_ayes, d.official_noes,
       COUNT(DISTINCT b.member_id) AS named_voters,
       COUNT(DISTINCT i.member_id) AS voters_in_register,
       (SELECT COUNT(DISTINCT c.member_id) FROM vote_donor_companies c
        WHERE c.division_id = d.id) AS voters_with_ch_donor_identifier
FROM division d
LEFT JOIN ballot b ON b.division_id = d.id AND b.recorded_as IN ('Aye', 'No')
LEFT JOIN register_interest i ON i.register_id = d.register_id AND i.member_id = b.member_id
GROUP BY d.id;
