-- The golden set's selection, data Postgres part (docs/architecture/data-plane.md, 5c choice 8;
-- the ADR-0015 note of 2026-12-13): the cases that depend on the ingester's records (filers, files,
-- acceptance times) or on the kept-out records (5a). The owner runs it read-only as the migration
-- owner and passes back only its output: one line per case, the case's name and an accession
-- number, sorted. Each case takes one filing by a fixed rule. The first line records the store's
-- state.
BEGIN READ ONLY;
SELECT case_name, accession_no FROM (
    SELECT '00-store' AS case_name,
           count(*) || ' filings, latest acceptance ' || to_char(max(known_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS accession_no
      FROM ref.filings
    UNION ALL
    -- whose facts: a Prologis 10-K filed with its LP, whose member only states the LP's CIK
    (SELECT 'c05-prologis-lp', f.accession_no FROM ref.filings f
      WHERE f.cik = 1045609 AND f.form = '10-K'
        AND EXISTS (SELECT 1 FROM ref.filing_filers ff WHERE ff.accession_no = f.accession_no AND ff.cik = 1045610)
      ORDER BY f.known_at DESC LIMIT 1)
    UNION ALL
    -- values: the latest filing with inconsistent duplicates kept out (5a)
    (SELECT 'c16-inconsistent-duplicates', f.accession_no FROM ref.filings f
      WHERE EXISTS (SELECT 1 FROM pipeline.anomalies a WHERE a.accession_no = f.accession_no AND a.rule = 'inconsistent-duplicates')
      ORDER BY f.known_at DESC LIMIT 1)
    UNION ALL
    -- the latest filing with a value too precise to store kept out (5a)
    (SELECT 'c17-too-precise', f.accession_no FROM ref.filings f
      WHERE EXISTS (SELECT 1 FROM pipeline.anomalies a WHERE a.accession_no = f.accession_no AND a.rule = 'too-precise')
      ORDER BY f.known_at DESC LIMIT 1)
    UNION ALL
    -- files: a Microsoft 10-K with an instance and no separate linkbase file (linkbases inside the schema)
    (SELECT 'c29-linkbases-in-schema', f.accession_no FROM ref.filings f
      WHERE f.cik = 789019 AND f.form = '10-K'
        AND EXISTS (SELECT 1 FROM ref.filing_files x WHERE x.accession_no = f.accession_no AND x.kind = 'instance')
        AND NOT EXISTS (SELECT 1 FROM ref.filing_files x WHERE x.accession_no = f.accession_no AND x.kind = 'linkbase')
      ORDER BY f.known_at DESC LIMIT 1)
    UNION ALL
    -- a 10-K/A with an instance, a schema and exactly two linkbases
    (SELECT 'c30-10ka-two-linkbases', f.accession_no FROM ref.filings f
      WHERE f.form = '10-K/A'
        AND EXISTS (SELECT 1 FROM ref.filing_files x WHERE x.accession_no = f.accession_no AND x.kind = 'instance')
        AND EXISTS (SELECT 1 FROM ref.filing_files x WHERE x.accession_no = f.accession_no AND x.kind = 'schema')
        AND (SELECT count(*) FROM ref.filing_files x WHERE x.accession_no = f.accession_no AND x.kind = 'linkbase') = 2
      ORDER BY f.known_at DESC LIMIT 1)
    UNION ALL
    -- the filing with the largest instance
    (SELECT 'c31-largest-instance', x.accession_no FROM ref.filing_files x
      WHERE x.kind = 'instance' ORDER BY x.size DESC, x.accession_no DESC LIMIT 1)
    UNION ALL
    -- an amendment without an XBRL instance
    (SELECT 'c32-amendment-without-xbrl', f.accession_no FROM ref.filings f
      WHERE f.form IN ('10-K/A', '10-Q/A')
        AND NOT EXISTS (SELECT 1 FROM ref.filing_files x WHERE x.accession_no = f.accession_no AND x.kind = 'instance')
      ORDER BY f.known_at DESC LIMIT 1)
    UNION ALL
    -- time: a 10-K or 10-Q accepted after 17:30 Eastern time
    (SELECT 'c33-after-1730-et', f.accession_no FROM ref.filings f
      WHERE f.form IN ('10-K', '10-Q') AND (f.known_at AT TIME ZONE 'America/New_York')::time > time '17:30'
      ORDER BY f.known_at DESC LIMIT 1)
    UNION ALL
    -- a 10-K or 10-Q accepted within three days after a daylight-saving change in New York
    (SELECT 'c34-after-dst-change', f.accession_no FROM ref.filings f
      WHERE f.form IN ('10-K', '10-Q')
        AND (f.known_at AT TIME ZONE 'America/New_York') - (f.known_at AT TIME ZONE 'UTC')
         <> ((f.known_at - interval '3 days') AT TIME ZONE 'America/New_York') - ((f.known_at - interval '3 days') AT TIME ZONE 'UTC')
      ORDER BY f.known_at DESC LIMIT 1)
) s
ORDER BY case_name;
COMMIT;
