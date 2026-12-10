CREATE TABLE IF NOT EXISTS member(id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS member_alias(alias_id TEXT PRIMARY KEY, member_id TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS alias_member ON member_alias(member_id);
CREATE TABLE IF NOT EXISTS member_name(member_id TEXT,name TEXT,PRIMARY KEY(member_id,name)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS member_term(member_id TEXT NOT NULL, starts TEXT, ends TEXT, party TEXT, constituency TEXT, PRIMARY KEY(member_id,starts,constituency));
CREATE TABLE IF NOT EXISTS member_service_period(member_id TEXT NOT NULL,starts TEXT NOT NULL,ends TEXT,PRIMARY KEY(member_id,starts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS division(id TEXT PRIMARY KEY, held_on TEXT NOT NULL, number TEXT, title TEXT NOT NULL, motion TEXT, source_url TEXT, source TEXT NOT NULL, official_ayes INTEGER, official_noes INTEGER, updated TEXT);
CREATE INDEX IF NOT EXISTS division_date ON division(held_on DESC);
CREATE TABLE IF NOT EXISTS commons_withdrawal(division_id TEXT NOT NULL,detected_at TEXT NOT NULL,restored_at TEXT,PRIMARY KEY(division_id,detected_at)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ballot(division_id TEXT NOT NULL,member_id TEXT NOT NULL,position TEXT NOT NULL,party TEXT,constituency TEXT,proxy TEXT,PRIMARY KEY(division_id,member_id,position)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_edition(id TEXT PRIMARY KEY,published_on TEXT,source_url TEXT);
CREATE TABLE IF NOT EXISTS interest(id TEXT PRIMARY KEY,member_id TEXT,category TEXT,description TEXT,donor TEXT,company_number TEXT,received_on TEXT,registered_on TEXT,amount_pence INTEGER,is_donation INTEGER,source_url TEXT,source TEXT);
CREATE INDEX IF NOT EXISTS interest_member ON interest(member_id,is_donation,received_on);
CREATE TABLE IF NOT EXISTS register_entry(edition_id TEXT,interest_id TEXT,raw_json TEXT,PRIMARY KEY(edition_id,interest_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_entry_value(edition_id TEXT,interest_id TEXT,amount_pence INTEGER,annual_pence INTEGER,basis TEXT NOT NULL,PRIMARY KEY(edition_id,interest_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS register_value_edition(edition_id TEXT PRIMARY KEY,signature TEXT NOT NULL);
CREATE VIEW IF NOT EXISTS register_observations AS
SELECT e.edition_id,i.id AS interest_id,i.member_id,
 coalesce(CASE WHEN i.source='Commons Register API' THEN json_extract(e.raw_json,'$.fields.Category') END,i.category,'') AS category,
 coalesce(CASE WHEN i.source='Commons Register API' THEN json_extract(e.raw_json,'$.fields.Summary') END,i.description,'') AS description,
 coalesce(nullif(json_extract(e.raw_json,'$.fields.Link'),''),nullif(json_extract(e.raw_json,'$.source_url'),''),r.source_url,i.source_url) AS source_url
FROM interest i JOIN register_entry e ON e.interest_id=i.id JOIN register_edition r ON r.id=e.edition_id;
CREATE TABLE IF NOT EXISTS commission_donation(id TEXT PRIMARY KEY,recipient TEXT,recipient_type TEXT,donor TEXT,company_number TEXT,received_on TEXT,accepted_on TEXT,reported_on TEXT,amount_pence INTEGER,member_id TEXT,source_url TEXT,raw_json TEXT);
CREATE INDEX IF NOT EXISTS commission_member ON commission_donation(member_id,received_on);
CREATE TABLE IF NOT EXISTS sic(code TEXT PRIMARY KEY,label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS division_sic(division_id TEXT,code TEXT,rationale TEXT NOT NULL,method TEXT NOT NULL,PRIMARY KEY(division_id,code)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sic_review(division_id TEXT PRIMARY KEY,input_hash TEXT NOT NULL,method TEXT NOT NULL,status TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS sic_by_code ON division_sic(code,division_id);
CREATE TABLE IF NOT EXISTS sic_annotation(id INTEGER PRIMARY KEY,division_id TEXT NOT NULL,code TEXT NOT NULL,action TEXT NOT NULL CHECK(action IN ('include','exclude','reset')),note TEXT,source_url TEXT,recorded_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS annotated_code ON sic_annotation(division_id,code,id DESC);
CREATE VIEW IF NOT EXISTS current_sic_annotation AS SELECT a.* FROM sic_annotation a
WHERE a.id=(SELECT max(b.id) FROM sic_annotation b WHERE b.division_id=a.division_id AND b.code=a.code) AND a.action<>'reset';
CREATE VIEW IF NOT EXISTS effective_division_sic AS
SELECT s.division_id,s.code,s.rationale,s.method,NULL AS source_url FROM division_sic s
WHERE NOT EXISTS (SELECT 1 FROM current_sic_annotation a WHERE a.division_id=s.division_id AND a.code=s.code)
UNION ALL SELECT division_id,code,coalesce(nullif(note,''),'Added by the researcher'),'Researcher included',source_url FROM current_sic_annotation WHERE action='include';
CREATE TRIGGER IF NOT EXISTS remove_division_industries AFTER DELETE ON division BEGIN
    DELETE FROM division_sic WHERE division_id=OLD.id;
    DELETE FROM sic_review WHERE division_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS current_division_sic BEFORE INSERT ON division_sic
WHEN NOT EXISTS (SELECT 1 FROM division WHERE id=NEW.division_id) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS current_division_review BEFORE INSERT ON sic_review
WHEN NOT EXISTS (SELECT 1 FROM division WHERE id=NEW.division_id) BEGIN SELECT RAISE(IGNORE); END;
CREATE TABLE IF NOT EXISTS historical_report(id INTEGER PRIMARY KEY,source_url TEXT NOT NULL,locator TEXT NOT NULL,UNIQUE(source_url,locator));
CREATE TABLE IF NOT EXISTS report_sic(report_id INTEGER,code TEXT,rationale TEXT NOT NULL,method TEXT NOT NULL,PRIMARY KEY(report_id,code)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS report_sic_review(report_id INTEGER PRIMARY KEY,input_hash TEXT NOT NULL,method TEXT NOT NULL,status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync_run(id INTEGER PRIMARY KEY,source TEXT NOT NULL,started_at TEXT NOT NULL,finished_at TEXT,status TEXT NOT NULL,detail TEXT);
CREATE TABLE IF NOT EXISTS corporate_snapshot(build TEXT,digest TEXT,number_hash TEXT,source_url TEXT,active INTEGER,PRIMARY KEY(build,digest));
CREATE TABLE IF NOT EXISTS corporate_sic(build TEXT,digest TEXT,company_number TEXT,code TEXT,raw_sic TEXT,ordinal INTEGER,source_dataset TEXT,source_file INTEGER,source_row INTEGER,PRIMARY KEY(build,digest,company_number,ordinal)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS corporate_by_sic ON corporate_sic(build,digest,code,company_number);
CREATE INDEX IF NOT EXISTS interest_company ON interest(company_number,member_id,received_on) WHERE company_number IS NOT NULL;
CREATE INDEX IF NOT EXISTS ec_company ON commission_donation(company_number,member_id,received_on) WHERE company_number IS NOT NULL;
CREATE VIEW IF NOT EXISTS archive_coverage AS
SELECT 'Commons divisions' AS series,count(*) AS records,min(held_on) AS earliest,max(held_on) AS latest FROM division
UNION ALL SELECT 'Register editions',count(*),min(published_on),max(published_on) FROM register_edition
UNION ALL SELECT 'Electoral Commission receipts',count(*),min(received_on),max(received_on) FROM commission_donation;
