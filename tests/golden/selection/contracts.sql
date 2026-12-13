-- The golden cases' job contracts (docs/architecture/data-plane.md, 5c): one JSON line per filing,
-- as the ingester wrote it into ingest_ops.job_runs (file names, sizes and SHA-256, form, times,
-- filers; no values). The owner runs it read-only and saves the output for
-- tools/golden_excerpt.sh, which hashes every source file against it. The list is cases.json's
-- accession numbers (and their compare filings); add a new case's number here with it.
BEGIN READ ONLY;
SELECT contract::text
  FROM ingest_ops.job_runs
 WHERE accession_no = ANY (ARRAY[
    '0000200406-23-000016', '0000320193-26-000026', '0000773840-22-000018', '0000887921-21-000003',
    '0000895126-21-000090', '0000909832-19-000019', '0001065088-25-000068', '0001099219-26-000013',
    '0001099219-26-000062',
    '0001104659-20-023889', '0001140361-25-016679', '0001193125-19-222475', '0001193125-26-051453',
    '0001193125-26-323660', '0001193125-26-436133', '0001336917-26-000163', '0001375365-26-000027',
    '0001558370-21-000737', '0001571996-26-000008', '0001628280-25-007817', '0001628280-25-038568',
    '0001628280-26-053960', '0001628280-26-069523', '0001645590-19-000044', '0001652044-16-000012',
    '0001666700-20-000017', '0001685040-24-000007', '0001751788-26-000018', '0001755672-26-000035',
    '0001932393-23-000025',
    -- the survey's cases (c18, c22-c25)
    '0001564590-20-007405', '0001735707-23-000018', '0001751788-20-000007', '0001996810-26-000015',
    '0001996810-26-000163'
 ])
 ORDER BY accession_no;
COMMIT;
