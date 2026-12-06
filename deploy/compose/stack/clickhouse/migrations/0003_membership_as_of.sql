-- Universe membership "as known on D" (docs/architecture/data-plane.md, 4c sections 4 to 6;
-- ADR-0020 amendment 1; the owner's choices of 2026-12-03 and 2026-12-06): a view over the stored
-- dei:EntityPublicFloat facts, so there is no second copy and no second writer.
-- - Which filing: for each company and fiscal year (as the filing states it, decision A of
--   2026-12-06), among its 10-Ks and 10-K/As accepted by the moment, the one accepted last that
--   states a float without dimensions or per share class. A later amendment without one changes
--   nothing; 10-Qs never count. Ties go to the later accession number, as in facts_as_of.
-- - Which value: the float without dimensions at the earliest date among those floats; if it is
--   missing or 0, the sum of the per-class floats (us-gaap:StatementClassOfStockAxis alone) at that
--   date. Floats of other members (a joint venture, a non-registrant entity) do not count.
-- - member: a float of USD 700 M or more; a float of 0 is not a member, whatever the reason.
-- Use: SELECT ... FROM research.membership_as_of(as_of = '2025-06-30 00:00:00.000')
CREATE VIEW IF NOT EXISTS research.membership_as_of AS
WITH
    floats AS (
        SELECT cik, accession_no, any(fiscal_year) AS stated_year, max(known_at) AS accepted,
               groupArray((period_end, dimensions, value)) AS rows
        FROM research.facts
        WHERE concept = 'dei:EntityPublicFloat'
          AND form IN ('10-K', '10-K/A')
          AND known_at <= {as_of:DateTime64(3, 'UTC')}
          AND (empty(dimensions)
               OR (length(dimensions) = 1 AND dimensions[1].1 = 'us-gaap:StatementClassOfStockAxis'))
        GROUP BY cik, accession_no
    ),
    valued AS (
        SELECT cik, accession_no, stated_year, accepted,
               arrayMin(arrayMap(r -> r.1, rows)) AS float_date,
               arrayFilter(r -> r.1 = float_date AND empty(r.2), rows) AS totals,
               arraySum(arrayMap(r -> r.3, arrayFilter(r -> r.1 = float_date AND notEmpty(r.2), rows))) AS classes
        FROM floats
    )
SELECT cik,
       stated_year AS fiscal_year,
       if(length(totals) = 1 AND totals[1].3 > 0, totals[1].3, classes) AS public_float,
       public_float >= 700000000 AS member,
       float_date,
       accession_no,
       accepted AS known_at
FROM valued
ORDER BY cik, stated_year, accepted DESC, accession_no DESC
LIMIT 1 BY cik, stated_year;
