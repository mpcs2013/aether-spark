-- Flagged anomalies "as known on D" (docs/architecture/data-plane.md, 5b; NFR-DQ-04 note of
-- 2026-12-12; ADR-0002 note of 2026-12-12): the data-quality rules computed from the stored facts
-- accepted by the moment, so there is no writer, nothing goes stale and a backtest sees only what
-- was known then. The facts stay in research.facts: the check cannot tell which fact is wrong.
-- Values that cannot be stored and inconsistent duplicates are kept out instead (5a,
-- pipeline.anomalies in the data Postgres).
-- Flags belong to facts: every stored version is judged on its own, so an original that a 10-K/A
-- corrects stays flagged. The filing-level rules (form-period, fiscal-year-label, repeated-period)
-- give one row per filing and company, with no fact, concept, unit or value, and the filing's
-- period end in both period columns.
-- - balance-identity: per company, filing and instant, without dimensions, in iso4217:USD, one
--   us-gaap:Assets and one us-gaap:LiabilitiesAndStockholdersEquity differing by more than
--   10^-d, d the smaller decimals of the two; NULL decimals (INF) count as exact.
-- - negative-value: one of twelve never-negative items, without dimensions, below 0.
-- - scale: per full context, the non-zero value of the filing accepted first (ties to the smaller
--   accession number) is the reference; a later filing's non-zero value whose absolute value is
--   1,000, 1,000,000, 1/1,000 or 1/1,000,000 times the reference's, within 0.1 %.
-- - form-period: a 10-K or 10-K/A not stating FY; a 10-Q or 10-Q/A not stating Q1-Q3.
-- - fiscal-year-label: a filing's period end is the latest period_end of its facts without
--   dimensions outside the dei namespace; seven days before that date gives its year and month (a
--   52/53-week year ends in a month's last days or the next month's first). Its offset is that
--   year minus its fiscal year. Per company, fiscal period and month, the most common offset among
--   original 10-Ks and 10-Qs is the usual one; a filing with another offset is flagged, and a tie
--   flags every filing of the group; a group of one original is never flagged.
-- - repeated-period: two or more original 10-Ks or 10-Qs of one company (the facts' cik) stating
--   the same fiscal year and period; each is flagged, naming the first of the others.
-- Read by the migration owner only. SQL SECURITY INVOKER is written out, not left to the server's
-- default (as 0002 and 0003 are today): a reader needs its own SELECT on research.facts.
-- Use: SELECT ... FROM research.anomalies_as_of(as_of = '2025-06-30 00:00:00.000')
CREATE VIEW IF NOT EXISTS research.anomalies_as_of SQL SECURITY INVOKER AS
WITH
    known AS (
        SELECT cik, accession_no, form, concept, unit, value, decimals, period_start, period_end,
               dimensions, known_at, fiscal_year, fiscal_period, fact_hash
        FROM research.facts
        WHERE known_at <= {as_of:DateTime64(3, 'UTC')}
    ),
    filings AS (
        SELECT cik, accession_no, any(form) AS form, any(fiscal_year) AS fy,
               any(fiscal_period) AS fp, max(known_at) AS accepted,
               maxIf(period_end, empty(dimensions) AND NOT startsWith(concept, 'dei:')) AS pe,
               year(pe - 7) - fy AS off,
               toMonth(pe - 7) AS m
        FROM known
        GROUP BY cik, accession_no
    ),
    offsets AS (
        SELECT cik, fp, m, groupArray((off, n)) AS seen, sum(n) AS originals
        FROM (
            SELECT cik, fp, m, off, count() AS n
            FROM filings
            WHERE form IN ('10-K', '10-Q') AND pe > toDate(0)
            GROUP BY cik, fp, m, off
        )
        GROUP BY cik, fp, m
    ),
    usual AS (
        SELECT cik, fp, m,
               arrayFilter(x -> x.2 = arrayMax(arrayMap(y -> y.2, seen)), seen) AS top,
               if(length(top) = 1, toNullable(top[1].1), NULL) AS usual_off
        FROM offsets
        WHERE originals >= 2
    ),
    contexts AS (
        SELECT cik, concept, unit, period_start, period_end, dimensions,
               arraySort(groupArray((known_at, accession_no, value, fact_hash))) AS versions
        FROM known
        WHERE value != 0
        GROUP BY cik, concept, unit, period_start, period_end, dimensions
        HAVING uniqExact(accession_no) >= 2
    ),
    balances AS (
        SELECT cik, accession_no, period_end, any(known_at) AS accepted,
               arrayFilter(r -> r.1 = 'us-gaap:Assets', groupArray((concept, value, decimals, fact_hash))) AS a,
               arrayFilter(r -> r.1 = 'us-gaap:LiabilitiesAndStockholdersEquity', groupArray((concept, value, decimals, fact_hash))) AS l
        FROM known
        WHERE empty(dimensions) AND period_start = period_end AND unit = 'iso4217:USD'
          AND concept IN ('us-gaap:Assets', 'us-gaap:LiabilitiesAndStockholdersEquity')
        GROUP BY cik, accession_no, period_end
        HAVING length(a) = 1 AND length(l) = 1
    )
SELECT 'balance-identity' AS rule, cik, accession_no, accepted AS known_at,
       a[1].4 AS fact_hash, 'us-gaap:Assets' AS concept, 'iso4217:USD' AS unit,
       period_end AS period_start, period_end,
       CAST([], 'Array(Tuple(axis String, member String))') AS dimensions,
       toNullable(a[1].2) AS value,
       accession_no AS other_accession_no, l[1].4 AS other_fact_hash, toNullable(l[1].2) AS other_value,
       multiIf(isNull(a[1].3) AND isNull(l[1].3), 'both exact',
               concat('decimals ', toString(coalesce(least(a[1].3, l[1].3), a[1].3, l[1].3)))) AS detail
FROM balances
WHERE if(isNull(a[1].3) AND isNull(l[1].3),
         a[1].2 != l[1].2,
         abs(a[1].2 - l[1].2) > toDecimal128(exp10(-coalesce(least(a[1].3, l[1].3), a[1].3, l[1].3)), 6))

UNION ALL

SELECT 'negative-value', cik, accession_no, known_at, fact_hash, concept, unit, period_start,
       period_end, dimensions, toNullable(value), '', '', CAST(NULL, 'Nullable(Decimal(38, 6))'), ''
FROM known
WHERE empty(dimensions) AND value < 0
  AND concept IN ('us-gaap:Assets', 'us-gaap:AssetsCurrent', 'us-gaap:Liabilities',
                  'us-gaap:LiabilitiesCurrent', 'us-gaap:LiabilitiesAndStockholdersEquity',
                  'us-gaap:CashAndCashEquivalentsAtCarryingValue', 'us-gaap:Revenues',
                  'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax',
                  'us-gaap:CommonStockSharesOutstanding',
                  'us-gaap:WeightedAverageNumberOfSharesOutstandingBasic',
                  'dei:EntityCommonStockSharesOutstanding', 'dei:EntityPublicFloat')

UNION ALL

SELECT 'scale', cik, later.2, later.1, later.4, concept, unit, period_start, period_end,
       dimensions, toNullable(later.3), versions[1].2, versions[1].4, toNullable(versions[1].3),
       concat('x ', toString(round(abs(toFloat64(later.3)) / abs(toFloat64(versions[1].3)), 6)))
FROM contexts
ARRAY JOIN arraySlice(versions, 2) AS later
WHERE later.2 != versions[1].2
  AND arrayExists(k -> abs(toFloat64(later.3)) / abs(toFloat64(versions[1].3)) BETWEEN 0.999 * k AND 1.001 * k,
                  [1000., 1000000., 0.001, 0.000001])

UNION ALL

SELECT 'form-period', cik, accession_no, accepted, '', '', '', pe, pe,
       CAST([], 'Array(Tuple(axis String, member String))'), CAST(NULL, 'Nullable(Decimal(38, 6))'),
       '', '', CAST(NULL, 'Nullable(Decimal(38, 6))'), concat(form, ' states ', fp)
FROM filings
WHERE (form IN ('10-K', '10-K/A') AND fp != 'FY')
   OR (form IN ('10-Q', '10-Q/A') AND fp NOT IN ('Q1', 'Q2', 'Q3'))

UNION ALL

SELECT 'fiscal-year-label', f.cik, f.accession_no, f.accepted, '', '', '', f.pe, f.pe,
       CAST([], 'Array(Tuple(axis String, member String))'), CAST(NULL, 'Nullable(Decimal(38, 6))'),
       '', '', CAST(NULL, 'Nullable(Decimal(38, 6))'),
       concat('offset ', toString(f.off), ', usual ', if(isNull(u.usual_off), 'a tie', toString(u.usual_off)))
FROM filings AS f
INNER JOIN usual AS u ON f.cik = u.cik AND f.fp = u.fp AND f.m = u.m
WHERE f.pe > toDate(0) AND (isNull(u.usual_off) OR f.off != u.usual_off)

UNION ALL

SELECT 'repeated-period', cik, own.1, own.2, '', '', '', own.3, own.3,
       CAST([], 'Array(Tuple(axis String, member String))'), CAST(NULL, 'Nullable(Decimal(38, 6))'),
       arrayFilter(x -> x != own.1, arrayMap(x -> x.1, same))[1], '', CAST(NULL, 'Nullable(Decimal(38, 6))'),
       concat(toString(length(same)), ' filings state ', toString(fy), ' ', fp)
FROM (
    SELECT cik, fy, fp, arraySort(groupArray((accession_no, accepted, pe))) AS same
    FROM filings
    WHERE form IN ('10-K', '10-Q')
    GROUP BY cik, fy, fp
    HAVING count() >= 2
)
ARRAY JOIN same AS own;
