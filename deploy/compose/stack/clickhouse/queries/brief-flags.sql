-- The flags beside the company brief's figures (docs/architecture/research-brief.md, "Flags"): the
-- rows of research.company_anomalies_as_of (migration 0005, one company) that belong to a shown
-- fact. A fact-level rule belongs to a fact by its fact_hash or other_fact_hash (so a flag on an
-- original that a 10-K/A replaced is not listed beside the amended value); a filing-level rule (no
-- fact) belongs to every shown fact of its filing. At most 20 per figure, then one line "n more".
-- A separate query from brief.sql, so the figures are printed even when this one reaches its limit.
-- Also run by screen.sh, once per company that passes (screener.md, decision 10), with labels such
-- as "revenue y0": a change here changes the screener's flags too.
-- Parameters: {cik:UInt32}, {as_of:DateTime64(3, 'UTC')}, and {shown:Array(Tuple(String, String,
-- String))}: per shown figure its label, fact hash and accession number, as brief.sql printed them.
-- Lines, tab-separated: label, rule, accession number, detail. The accession number is printed only
-- with its exact shape; the detail, which can quote a filer's own text (form-period's fiscal period),
-- is made valid UTF-8, cut to 120 characters, and each character outside printable ASCII made '?'.
WITH
    -- The view's rows first, then per row the shown figures it belongs to (no ARRAY JOIN here: its
    -- internal names would clash with the two inside the view)
    rows AS (
        SELECT rule, accession_no, fact_hash, other_fact_hash, detail, known_at
        FROM research.company_anomalies_as_of(cik = {cik:UInt32}, as_of = {as_of:DateTime64(3, 'UTC')})
    ),
    flags AS (
        SELECT arrayJoin(arrayMap(s -> s.1, arrayFilter(
                   s -> (rule IN ('balance-identity', 'negative-value', 'scale')
                         AND s.2 != '' AND (fact_hash = s.2 OR other_fact_hash = s.2))
                     OR (rule IN ('form-period', 'fiscal-year-label', 'repeated-period')
                         AND s.3 != '' AND accession_no = s.3),
                   {shown:Array(Tuple(String, String, String))}))) AS label,
               rule, accession_no, detail, known_at
        FROM rows
    ),
    ranked AS (
        SELECT *,
               row_number() OVER (PARTITION BY label ORDER BY known_at, rule, accession_no) AS rn,
               count() OVER (PARTITION BY label) AS total
        FROM flags
    )
-- The union is sorted as a whole (an ORDER BY after UNION ALL would sort only its last part)
SELECT * FROM (
    SELECT label, rn, rule,
           if(match(accession_no, '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'), accession_no, '?') AS accession,
           replaceRegexpAll(substringUTF8(toValidUTF8(detail), 1, 120), '[^ -~]', '?') AS detail
    FROM ranked
    WHERE rn <= 20
    UNION ALL
    SELECT DISTINCT label, 21, 'more', '', concat(toString(total - 20), ' more')
    FROM ranked
    WHERE total > 20
)
ORDER BY label, rn
