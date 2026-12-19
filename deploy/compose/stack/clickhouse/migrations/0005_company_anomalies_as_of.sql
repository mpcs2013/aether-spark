-- Flagged anomalies "as known on D" for one company (docs/architecture/research-brief.md, "The
-- flags for one company"; WP4b.1): research.anomalies_as_of (0004) with the company chosen before
-- any rule runs. Every rule groups by company (cik), so a company's rows are exactly its rows of
-- 0004's view; the facts are sorted by company first, so the filter reads that company's parts
-- only. The whole view needs more than 4 GB on the Spark (gate-g4.md, step 6); an everyday command
-- needs one company's. The text below the CREATE line is 0004's, except the name and the one line
-- marked "the company": tests/python/test_company_anomalies_view.py keeps the two equal.
-- Read by the migration owner only, SQL SECURITY INVOKER as 0004.
-- Use: SELECT ... FROM research.company_anomalies_as_of(cik = 320193, as_of = '2025-06-30 00:00:00.000')
CREATE VIEW IF NOT EXISTS research.company_anomalies_as_of SQL SECURITY INVOKER AS
WITH
    known AS (
        SELECT cik, accession_no, form, concept, unit, value, decimals, period_start, period_end,
               dimensions, known_at, fiscal_year, fiscal_period, fact_hash
        FROM research.facts
        WHERE known_at <= {as_of:DateTime64(3, 'UTC')}
          AND cik = {cik:UInt32} -- the company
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
