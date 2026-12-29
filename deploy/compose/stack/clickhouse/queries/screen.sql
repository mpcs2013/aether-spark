-- The screener's figures (docs/architecture/screener.md; WP4b.2, first part): for every company, as
-- known at one moment, the standard figures of each fiscal year with their source, under the
-- company brief's rules (research-brief.md): only research.facts_as_of, the whole company (no
-- dimensions), dollars only; a fiscal year is a duration of 350 to 380 days stated in a 10-K or
-- 10-K/A; for each figure and period the source is the filing accepted last (ties: the later
-- accession number), and within it the first item in the house mapping's order. Balance-sheet
-- figures are taken at the fiscal years' ends, from any form (a later 10-Q's comparative column
-- restates them too).
-- Parameter: {as_of:DateTime64(3, 'UTC')}. Run by deploy/compose/stack/screen.sh.
-- Five kinds of line, tab-separated, sorted:
--   tenk  cik                                     a 10-K or 10-K/A accepted in the 18 months up to
--                                                 the moment, whatever its items
--   member  cik  fiscal_year  public_float  member (1 or 0)  float_date  accession
--                                                 membership on the date (decision 11): the row of
--                                                 research.membership_as_of at the moment for the
--                                                 company's newest fiscal year
--   item  0  figure  kind  rank  item  note  version
--                                                 the house mapping's rows (decision 12), so the
--                                                 program checks each figure's item and shows what
--                                                 it includes
--   fy    cik  period_end  period_start          a fiscal year (its earliest start), from the
--                                                 revenue, operating-income and net-income items
--   fact  cik  figure  period_start  period_end  item  value  form  accession  accepted (UTC)
--         fact_hash (for the flags beside the figure, decision 10)
-- Strings are this file's or the mapping's constants or have their exact shape (the accession
-- number and the form only when they match it, otherwise '?'; the fact hash only when it is 64 hex
-- digits, otherwise empty); values are the stored decimals, unformatted.
WITH
    -- The house mapping (migrations 0006 on, decision 12): which items count as each figure, in order
    items AS (
        SELECT figure, kind, rank, concept FROM research.standard_items
    ),
    -- Every company's facts as known at the moment, whole company, in dollars, of the mapping's
    -- items only. The filter names the view's own key columns (concept, unit, dimensions), so it
    -- reaches the rows before the view sorts them, as the brief's company filter does, and the
    -- answer is the same as filtering after it (the volume test measures it with the mapping's set)
    known AS (
        SELECT f.cik AS cik, f.accession_no AS accession_no, f.form AS form, f.concept AS concept,
               f.value AS value, f.period_start AS period_start, f.period_end AS period_end,
               f.known_at AS known_at, f.fact_hash AS fact_hash, i.figure AS figure,
               i.kind AS kind, i.rank AS rank
        FROM research.facts_as_of(as_of = {as_of:DateTime64(3, 'UTC')}) AS f
        INNER JOIN items AS i ON f.concept = i.concept
        WHERE empty(f.dimensions) AND f.unit = 'iso4217:USD'
          AND f.concept IN (SELECT concept FROM research.standard_items)
    ),
    years AS (
        SELECT * FROM known
        WHERE kind = 'year' AND form IN ('10-K', '10-K/A')
          AND dateDiff('day', period_start, period_end) BETWEEN 350 AND 380
    ),
    -- The fiscal years: the end dates of a revenue, operating-income or net-income item, each with
    -- its earliest start (one end can have starts a day apart between filings). Net income too
    -- (decision 12): banks, insurers and REITs state it, often without the other two
    fiscal AS (
        SELECT cik, period_end, min(period_start) AS period_start FROM years
        WHERE figure IN ('revenue', 'operating income', 'net income')
        GROUP BY cik, period_end
    ),
    instants AS (
        SELECT k.* FROM known AS k
        INNER JOIN fiscal AS y ON k.cik = y.cik AND k.period_end = y.period_end
        WHERE k.kind = 'instant' AND k.period_start = k.period_end
    ),
    chosen AS (
        SELECT * FROM (SELECT * FROM years UNION ALL SELECT * FROM instants)
        ORDER BY cik, figure, period_end, known_at DESC, accession_no DESC, rank, period_start
        LIMIT 1 BY cik, figure, period_end
    ),
    -- The companies with a 10-K or 10-K/A accepted in the 18 months up to the moment, whatever its
    -- items (screener.md, decision 8): one without a recent fiscal year but with such a filing
    -- still files, under items the screener does not read yet. Read from research.facts, bounded by
    -- known_at as the view is: only which companies filed, never a value
    recent_10k AS (
        SELECT DISTINCT cik FROM research.facts
        WHERE form IN ('10-K', '10-K/A')
          AND known_at <= {as_of:DateTime64(3, 'UTC')}
          AND known_at > subtractMonths({as_of:DateTime64(3, 'UTC')}, 18)
    ),
    -- Membership on the date (screener.md, decision 11): the universe's own rule and view
    -- (data-plane.md 4c, ADR-0020), for each company its newest fiscal year's row as known at the
    -- moment (ties: the one accepted later)
    members AS (
        SELECT cik,
               argMax((fiscal_year, public_float, member, float_date, accession_no),
                      (fiscal_year, known_at)) AS m
        FROM research.membership_as_of(as_of = {as_of:DateTime64(3, 'UTC')})
        GROUP BY cik
    )
SELECT * FROM (
    SELECT 'tenk' AS kind, cik, '' AS a, '' AS b, '' AS c, '' AS d, '' AS e, '' AS f, '' AS g,
           '' AS h, '' AS i
    FROM recent_10k
    UNION ALL
    SELECT 'member', cik, toString(m.1), toString(m.2), toString(toUInt8(m.3)), toString(m.4),
           if(match(m.5, '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'), m.5, '?'), '', '', '', ''
    FROM members
    UNION ALL
    SELECT 'item', toUInt32(0), figure, kind, toString(rank), replaceOne(concept, 'us-gaap:', ''),
           note, version, '', '', ''
    FROM research.standard_items
    UNION ALL
    SELECT 'fy', cik, toString(period_end), toString(period_start), '', '', '', '', '', '', ''
    FROM fiscal
    UNION ALL
    SELECT 'fact', cik, figure, toString(period_start), toString(period_end),
           replaceOne(concept, 'us-gaap:', ''), toString(value),
           if(form IN ('10-K', '10-Q', '10-K/A', '10-Q/A'), form, '?'),
           if(match(accession_no, '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'), accession_no, '?'),
           formatDateTime(known_at, '%Y-%m-%d %H:%i:%S', 'UTC'),
           if(match(fact_hash, '^[0-9a-f]{64}$'), toString(fact_hash), '')
    FROM chosen
)
ORDER BY kind DESC, cik, a, b, c
