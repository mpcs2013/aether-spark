-- The golden set's selection, ClickHouse part (docs/architecture/data-plane.md, 5c choice 8; the
-- ADR-0015 note of 2026-12-13). The owner runs it read-only as the migration owner and passes back
-- only its output: one line per case, the case's name and an accession number, sorted. No value
-- leaves the store. Each case takes one filing by a fixed rule (the latest that meets its
-- criterion), so the same store gives the same answer. The first line records the store's state.
WITH
    filings AS (
        SELECT cik, accession_no, any(form) AS form, any(fiscal_year) AS fy,
               any(fiscal_period) AS fp, max(known_at) AS accepted,
               maxIf(period_end, empty(dimensions) AND NOT startsWith(concept, 'dei:')) AS pe,
               countIf(NOT startsWith(concept, 'dei:')) AS figures
        FROM research.facts
        GROUP BY cik, accession_no
    ),
    flags AS (
        SELECT rule, cik, accession_no, known_at, detail
        FROM research.anomalies_as_of(as_of = '2099-01-01 00:00:00.000')
    )
SELECT case_name, accession_no FROM (
    (SELECT '00-store' AS case_name,
            concat(toString(uniqExact(accession_no)), ' filings, latest acceptance ',
                   toString(max(known_at))) AS accession_no
     FROM research.facts)
    UNION ALL
    -- whose facts: a joint 10-K of Dow Inc. and The Dow Chemical Company, both labelled
    (SELECT 'c01-dow-joint', accession_no FROM research.facts WHERE form = '10-K'
     GROUP BY accession_no HAVING countIf(cik = 1751788) > 0 AND countIf(cik = 29915) > 0
     ORDER BY max(known_at) DESC LIMIT 1)
    UNION ALL
    -- a joint 10-Q of Corteva and EIDP
    (SELECT 'c02-corteva-joint-10q', accession_no FROM research.facts WHERE form = '10-Q'
     GROUP BY accession_no HAVING countIf(cik = 1755672) > 0 AND countIf(cik = 30554) > 0
     ORDER BY max(known_at) DESC LIMIT 1)
    UNION ALL
    -- Alphabet's 10-K for 2015, with Google Inc. as co-registrant
    (SELECT 'c03-alphabet-2015', accession_no FROM research.facts
     WHERE form = '10-K' AND fiscal_year = 2015
     GROUP BY accession_no HAVING countIf(cik = 1652044) > 0 AND countIf(cik = 1288776) > 0
     ORDER BY max(known_at) DESC LIMIT 1)
    UNION ALL
    -- Revlon 2019-08 to 2021-03: a co-registrant the SEC does not list, kept as a dimension
    (SELECT 'c04-revlon-not-filer', accession_no FROM research.facts
     WHERE cik = 887921 AND form = '10-K'
       AND known_at BETWEEN '2019-08-01 00:00:00.000' AND '2021-04-01 00:00:00.000'
       AND arrayExists(d -> d.1 = 'dei:LegalEntityAxis', dimensions)
     GROUP BY accession_no ORDER BY max(known_at) DESC LIMIT 1)
    UNION ALL
    -- calendar: Microsoft's first quarter (a June year-end)
    (SELECT 'c06-msft-june-q1', accession_no FROM filings
     WHERE cik = 789019 AND form = '10-Q' AND fp = 'Q1' ORDER BY accepted DESC LIMIT 1)
    UNION ALL
    -- Apple's 10-K (a 52/53-week year ending in late September)
    (SELECT 'c07-apple-5253', accession_no FROM filings
     WHERE cik = 320193 AND form = '10-K' ORDER BY accepted DESC LIMIT 1)
    UNION ALL
    -- a 10-K whose year ends in January, after its first week
    (SELECT 'c08-january-year-end', accession_no FROM filings
     WHERE form = '10-K' AND toMonth(pe) = 1 AND toDayOfMonth(pe) > 7 ORDER BY accepted DESC LIMIT 1)
    UNION ALL
    -- a 10-K whose year ends in the first seven days of January (a 52/53-week year)
    (SELECT 'c09-early-january', accession_no FROM filings
     WHERE form = '10-K' AND toMonth(pe) = 1 AND toDayOfMonth(pe) <= 7 ORDER BY accepted DESC LIMIT 1)
    UNION ALL
    -- Honeywell: the later of two 10-Ks stating one fiscal year
    (SELECT 'c10-honeywell-repeat', accession_no FROM flags
     WHERE rule = 'repeated-period' AND cik = 773840 ORDER BY known_at DESC LIMIT 1)
    UNION ALL
    -- a 10-K stating Q4
    (SELECT 'c11-10k-states-q4', accession_no FROM flags
     WHERE rule = 'form-period' AND startsWith(detail, '10-K ') ORDER BY known_at DESC LIMIT 1)
    UNION ALL
    -- a 10-Q with a three-month and a year-to-date revenue ending on the same day
    (SELECT 'c12-10q-3m-ytd', accession_no FROM research.facts
     WHERE form = '10-Q' AND fiscal_period = 'Q2' AND concept = 'us-gaap:Revenues' AND empty(dimensions)
     GROUP BY accession_no, period_end
     HAVING countIf(dateDiff('day', period_start, period_end) BETWEEN 80 AND 100) > 0
        AND countIf(dateDiff('day', period_start, period_end) BETWEEN 170 AND 190) > 0
     ORDER BY max(known_at) DESC LIMIT 1)
    UNION ALL
    -- amendments: the 10-K/A restating the most values of a 10-K, and that 10-K (D1)
    (SELECT pair.1, pair.2 FROM (
     SELECT arrayJoin([('c13-restating-10ka', amend), ('c13-restating-original', orig)]) AS pair
     FROM (
        SELECT a.1 AS amend, k[1].1 AS orig, count() AS differing
        FROM (
            SELECT groupArrayIf((accession_no, value, known_at), form = '10-K') AS k,
                   groupArrayIf((accession_no, value, known_at), form = '10-K/A') AS amends
            FROM research.facts WHERE form IN ('10-K', '10-K/A')
            GROUP BY cik, concept, unit, period_start, period_end, dimensions
            HAVING length(k) = 1 AND length(amends) > 0
        ) ARRAY JOIN amends AS a
        WHERE a.2 != k[1].2 AND a.3 > k[1].3
        GROUP BY amend, orig ORDER BY differing DESC, amend DESC LIMIT 1)))
    UNION ALL
    -- a 10-K/A without figures (Part III only)
    (SELECT 'c14-part3-10ka', accession_no FROM filings
     WHERE form = '10-K/A' AND figures = 0 ORDER BY accepted DESC LIMIT 1)
    UNION ALL
    -- a 10-K/A stating a float on the other side of USD 700 M from its 10-K's (any float value,
    -- per share class included: measured on 2026-12-13, no amendment crosses without dimensions)
    (SELECT 'c15-float-crosses', amend FROM (
        SELECT argMaxIf(accession_no, known_at, form = '10-K/A') AS amend,
               maxIf(known_at, form = '10-K/A') AS a_at,
               (countIf(form = '10-K' AND value < 700000000) > 0 AND countIf(form = '10-K/A' AND value >= 700000000) > 0)
               OR (countIf(form = '10-K' AND value >= 700000000) > 0 AND countIf(form = '10-K/A' AND value < 700000000) > 0) AS crosses
        FROM research.facts
        WHERE concept = 'dei:EntityPublicFloat' AND form IN ('10-K', '10-K/A')
        GROUP BY cik, fiscal_year
        HAVING countIf(form = '10-K') > 0 AND countIf(form = '10-K/A') > 0
    ) WHERE crosses ORDER BY a_at DESC LIMIT 1)
    UNION ALL
    -- values: the latest filing flagged by each 5b rule
    (SELECT 'c19-scale', accession_no FROM flags WHERE rule = 'scale' ORDER BY known_at DESC LIMIT 1)
    UNION ALL
    -- the filing c19's flag compares with (its reference, added 2026-12-13 for the pair's excerpt)
    (SELECT 'c19-scale-reference', other_accession_no FROM research.anomalies_as_of(as_of = '2099-01-01 00:00:00.000')
     WHERE rule = 'scale' ORDER BY known_at DESC, other_accession_no DESC LIMIT 1)
    UNION ALL
    (SELECT 'c20-negative-revenue', accession_no FROM flags
     WHERE rule = 'negative-value' ORDER BY known_at DESC LIMIT 1)
    UNION ALL
    (SELECT 'c21-balance-identity', accession_no FROM flags
     WHERE rule = 'balance-identity' ORDER BY known_at DESC LIMIT 1)
    UNION ALL
    -- a 10-K whose float is stated per share class only
    (SELECT 'c26-float-per-class', accession_no FROM research.facts
     WHERE form = '10-K' AND concept = 'dei:EntityPublicFloat'
     GROUP BY accession_no HAVING countIf(empty(dimensions)) = 0
     ORDER BY max(known_at) DESC LIMIT 1)
    UNION ALL
    -- a 10-K stating two floats at different dates
    (SELECT 'c27-two-floats', accession_no FROM research.facts
     WHERE form = '10-K' AND concept = 'dei:EntityPublicFloat' AND empty(dimensions)
     GROUP BY accession_no HAVING uniqExact(period_end) >= 2
     ORDER BY max(known_at) DESC LIMIT 1)
    UNION ALL
    -- a float of 0 in a 10-K followed by a positive float in the company's next 10-K (a spin-off)
    (SELECT 'c28-float-zero-spinoff', years[i].3 FROM (
        SELECT cik, arraySort(x -> x.1, groupArray((fiscal_year, value, accession_no, known_at))) AS years
        FROM research.facts
        WHERE form = '10-K' AND concept = 'dei:EntityPublicFloat' AND empty(dimensions)
        GROUP BY cik
    ) ARRAY JOIN arrayEnumerate(years) AS i
     WHERE i < length(years) AND years[i].2 = 0 AND years[i + 1].2 > 0
     ORDER BY years[i].4 DESC LIMIT 1)
)
ORDER BY case_name
FORMAT TSV;
