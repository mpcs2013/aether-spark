-- The sourced company brief's figures (docs/architecture/research-brief.md; WP4b.1, UC-07): for one
-- company and one moment, revenue and operating income for the last two fiscal years, cash and
-- long-term debt at the latest balance-sheet date and at the newer fiscal year's end, each as known
-- at the moment, with its source. Read through research.facts_as_of, so the rule that keeps a brief
-- from seeing the future lives in one place; the company filter reaches the facts' primary key.
-- Parameters: {cik:UInt32}, {as_of:DateTime64(3, 'UTC')}; with join_use_nulls = 0 (the server's
-- default; brief.sh sets it beside its limits): an unmatched join gives defaults ('' and 0), which
-- the final SELECT reads as "no value". Run by deploy/compose/stack/brief.sh;
-- WP5a.1's fundamentals tools start from this file. When WP4b.2's mapping view exists, `items`
-- comes from it.
-- One line per figure and period, tab-separated: order, figure, period, value, unit, item, note,
-- form, accession number, acceptance time (UTC), fact hash. A figure with no value has an empty
-- value and its reason in the note. Every string is either one of this file's constants or cleaned
-- here: an accession number or form only when it has its exact shape, a unit cut to 32 characters
-- with each character outside printable ASCII made '?'.
WITH
    items AS (
        SELECT * FROM values('figure String, kind String, rank UInt8, concept String',
            ('revenue', 'year', 1, 'us-gaap:Revenues'),
            ('revenue', 'year', 2, 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax'),
            ('revenue', 'year', 3, 'us-gaap:SalesRevenueNet'),
            ('operating income', 'year', 1, 'us-gaap:OperatingIncomeLoss'),
            ('cash', 'instant', 1, 'us-gaap:CashAndCashEquivalentsAtCarryingValue'),
            ('cash', 'instant', 2, 'us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents'),
            ('long-term debt', 'instant', 1, 'us-gaap:LongTermDebt'),
            ('long-term debt', 'instant', 2, 'us-gaap:LongTermDebtNoncurrent'))
    ),
    -- The company's facts as known at the moment, for the whole company (no dimensions)
    known AS (
        SELECT f.accession_no AS accession_no, f.form AS form, f.concept AS concept, f.unit AS unit,
               f.value AS value, f.period_start AS period_start, f.period_end AS period_end,
               f.known_at AS known_at, f.fact_hash AS fact_hash
        FROM research.facts_as_of(as_of = {as_of:DateTime64(3, 'UTC')}) AS f
        WHERE f.cik = {cik:UInt32} AND empty(f.dimensions)
          AND f.concept IN ('us-gaap:Assets', 'us-gaap:Revenues',
                            'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax',
                            'us-gaap:SalesRevenueNet', 'us-gaap:OperatingIncomeLoss',
                            'us-gaap:CashAndCashEquivalentsAtCarryingValue',
                            'us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents',
                            'us-gaap:LongTermDebt', 'us-gaap:LongTermDebtNoncurrent')
    ),
    -- A fiscal year: a duration of 350 to 380 days stated in an annual report (a 10-Q's trailing
    -- twelve months do not count), in any unit (the unit is judged per figure below)
    years AS (
        SELECT k.*, i.figure AS figure, i.rank AS rank
        FROM known AS k INNER JOIN items AS i ON k.concept = i.concept
        WHERE i.kind = 'year' AND k.form IN ('10-K', '10-K/A')
          AND dateDiff('day', k.period_start, k.period_end) BETWEEN 350 AND 380
    ),
    -- The newer year: the latest such end date; the older: the latest end on or before the newer
    -- year's start, so the two never overlap (also after a change of fiscal year)
    newer AS (SELECT maxOrNull(period_end) AS e FROM years),
    newer_start AS (SELECT minOrNull(period_start) AS s FROM years WHERE period_end = (SELECT e FROM newer)),
    older AS (SELECT maxOrNull(period_end) AS e FROM years WHERE period_end <= (SELECT s FROM newer_start)),
    -- The latest balance-sheet date: the latest instant of Assets in dollars (a footnote's later date
    -- for one item does not count)
    sheet AS (
        SELECT maxOrNull(period_end) AS d FROM known
        WHERE concept = 'us-gaap:Assets' AND unit = 'iso4217:USD' AND period_start = period_end
    ),
    instants AS (
        SELECT k.*, i.figure AS figure, i.rank AS rank
        FROM known AS k INNER JOIN items AS i ON k.concept = i.concept
        WHERE i.kind = 'instant' AND k.period_start = k.period_end
    ),
    -- The slots: each figure at each of its periods, numbered as printed
    periods AS (
        SELECT 'year' AS kind, 1 AS n, e AS period_end FROM newer WHERE e IS NOT NULL
        UNION ALL
        SELECT 'year', 2, e FROM older WHERE e IS NOT NULL
        UNION ALL
        SELECT 'instant', 1, d FROM sheet WHERE d IS NOT NULL
        UNION ALL
        SELECT 'instant', 2, e FROM newer
        WHERE e IS NOT NULL AND (e != (SELECT d FROM sheet) OR (SELECT d FROM sheet) IS NULL)
    ),
    figures AS (
        SELECT * FROM values('figure String, kind String, f UInt8',
            ('revenue', 'year', 1), ('operating income', 'year', 2),
            ('cash', 'instant', 3), ('long-term debt', 'instant', 4))
    ),
    slots AS (
        SELECT g.figure AS figure, g.kind AS kind, g.f AS f, p.n AS n, p.period_end AS period_end
        FROM figures AS g LEFT JOIN periods AS p ON g.kind = p.kind
    ),
    -- Per slot, the source: the filing accepted last (ties: the later accession number) among those
    -- stating any of the figure's items for that period in dollars; within it, the first item in the
    -- list (and the earlier start, where one year end has two)
    candidates AS (
        SELECT figure, period_end, period_start, rank, concept, unit, value, form, accession_no,
               known_at, fact_hash
        FROM years WHERE unit = 'iso4217:USD'
        UNION ALL
        SELECT figure, period_end, period_start, rank, concept, unit, value, form, accession_no,
               known_at, fact_hash
        FROM instants WHERE unit = 'iso4217:USD'
    ),
    chosen AS (
        SELECT * FROM candidates
        ORDER BY figure, period_end, known_at DESC, accession_no DESC, rank, period_start
        LIMIT 1 BY figure, period_end
    ),
    -- A slot with no dollar value but a value in another unit names that unit
    other_units AS (
        SELECT figure, period_end, min(unit) AS other_unit
        FROM (SELECT figure, period_end, unit FROM years UNION ALL SELECT figure, period_end, unit FROM instants)
        WHERE unit != 'iso4217:USD'
        GROUP BY figure, period_end
    ),
    -- An instant figure whose item differs between its two dates says so
    mixed AS (
        SELECT c.figure AS figure FROM chosen AS c INNER JOIN items AS i ON c.figure = i.figure AND c.concept = i.concept
        WHERE i.kind = 'instant'
        GROUP BY c.figure HAVING uniqExact(c.concept) > 1
    )
SELECT
    concat(toString(s.f), toString(ifNull(s.n, 0))) AS ord,
    s.figure,
    multiIf(s.period_end IS NULL AND s.kind = 'year', 'no fiscal year known',
            s.period_end IS NULL, 'no balance sheet known',
            s.kind = 'year', concat('FY ending ', toString(s.period_end),
                                    if(c.accession_no = '', '', concat(' (from ', toString(c.period_start), ')'))),
            concat('at ', toString(s.period_end))) AS period,
    if(c.accession_no = '', '',
       concat(if(c.value < 0, '-', ''),
              reverse(arrayStringConcat(arrayMap(i -> substring(reverse(splitByChar('.', toString(abs(c.value)))[1]), i, 3),
                                                 range(1, length(splitByChar('.', toString(abs(c.value)))[1]) + 1, 3)), ',')),
              if(length(splitByChar('.', toString(abs(c.value)))) > 1,
                 concat('.', splitByChar('.', toString(abs(c.value)))[2]), ''))) AS value,
    if(c.accession_no = '', '', 'USD') AS unit,
    if(c.accession_no = '', '', replaceOne(c.concept, 'us-gaap:', '')) AS item,
    multiIf(c.accession_no = '' AND o.other_unit != '',
            concat('not reported (unit ', replaceRegexpAll(substringUTF8(toValidUTF8(o.other_unit), 1, 32), '[^ -~]', '?'), ')'),
            c.accession_no = '', 'not reported',
            c.concept = 'us-gaap:LongTermDebtNoncurrent', 'non-current only',
            c.concept = 'us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents', 'includes restricted cash',
            '') AS note_item,
    if(m.figure != '' AND c.accession_no != '', 'items differ between the two dates', '') AS note_mixed,
    if(c.form IN ('10-K', '10-Q', '10-K/A', '10-Q/A'), c.form, if(c.accession_no = '', '', '?')) AS form,
    if(match(c.accession_no, '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'), c.accession_no, if(c.accession_no = '', '', '?')) AS accession,
    if(c.accession_no = '', '', formatDateTime(c.known_at, '%Y-%m-%d %H:%i:%S', 'UTC')) AS accepted,
    if(match(c.fact_hash, '^[0-9a-f]{64}$'), c.fact_hash, '') AS fact_hash
FROM slots AS s
LEFT JOIN chosen AS c ON s.figure = c.figure AND s.period_end = c.period_end
LEFT JOIN other_units AS o ON s.figure = o.figure AND s.period_end = o.period_end
LEFT JOIN mixed AS m ON s.figure = m.figure
ORDER BY ord
