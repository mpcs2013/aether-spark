-- The pipeline's anomaly records (docs/architecture/data-plane.md, section 5; NFR-DQ-04; P4a step
-- 5a, the owner's decisions of 2026-12-10): one row per fact, or per set of duplicate facts, that a
-- rule flagged in a filing. `kept_out` says whether the fact stayed out of research.facts (5a's
-- rules: the same fact with inconsistent values, a value that cannot be stored exactly) or was
-- loaded with the flag (5b's rules). Reported values are kept as the filing gives them, so a reader
-- can judge the case without the raw files, bounded as the child bounds them (xbrl.py): at most 100
-- values per row (`more_values` counts the rest), a value cut at 64 characters.
-- The pipeline only adds rows (0001's defaults for `pipeline`: SELECT, INSERT); a job run again adds
-- none, since the key holds a hash of the anomaly's content (ON CONFLICT DO NOTHING). `just reload`
-- deletes the listed filings' rows as the migration owner, with their facts.
CREATE TABLE pipeline.anomalies (
    accession_no text NOT NULL,
    anomaly_hash text NOT NULL,
    rule text NOT NULL,
    cik bigint NOT NULL,
    concept text NOT NULL,
    unit text NOT NULL,
    period_start date NOT NULL,
    period_end date NOT NULL,
    dimensions jsonb NOT NULL,
    facts jsonb NOT NULL,
    more_values integer NOT NULL DEFAULT 0,
    kept_out boolean NOT NULL,
    found_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_anomalies PRIMARY KEY (accession_no, anomaly_hash),
    CONSTRAINT ck_anomalies_accession CHECK (accession_no ~ '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'),
    CONSTRAINT ck_anomalies_hash CHECK (anomaly_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_anomalies_rule CHECK (rule IN ('inconsistent-duplicates', 'too-precise', 'too-large')),
    CONSTRAINT ck_anomalies_cik CHECK (cik BETWEEN 1 AND 4294967295),
    CONSTRAINT ck_anomalies_dimensions CHECK (jsonb_typeof(dimensions) = 'array'),
    CONSTRAINT ck_anomalies_facts CHECK (jsonb_typeof(facts) = 'array' AND jsonb_array_length(facts) BETWEEN 1 AND 100),
    CONSTRAINT ck_anomalies_more CHECK (more_values >= 0)
);

CREATE INDEX ix_anomalies_rule ON pipeline.anomalies (rule, accession_no);
