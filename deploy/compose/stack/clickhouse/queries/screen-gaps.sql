-- What the house mapping misses (docs/architecture/screener.md, decision 13; WP4b.2): for each
-- standard figure, how many companies' newest 10-K or 10-K/A (accepted in the 18 months up to the
-- moment) states none of its items (the house mapping, research.standard_items), and which other
-- items those filings state whose names look like the figure's, with how many companies state
-- each. Counts and US-GAAP item names only: never a company, never a value, so the owner can pass
-- them on; the mapping's next rows are chosen from them. Read from research.facts bounded by
-- known_at (which items a filing states, not their values): the whole company (no dimensions), in
-- dollars, an amount over 350 to 380 days or one at a date, as the screener reads them.
-- Parameter: {as_of:DateTime64(3, 'UTC')}. Run by deploy/compose/stack/screen.sh (gaps=only).
-- Three kinds of line, four tab-separated columns:
--   filers   companies  version                   companies with such a filing; the mapping's version
--   missing  figure  companies                    whose newest one states none of the figure's items
--   gap      figure  companies  item              an item those filings state (at most 20 a figure,
--                                                 the most stated first; its name matches the
--                                                 figure's pattern below, and not its `other`)
WITH
    -- Each company's newest 10-K or 10-K/A in the 18 months (ties: the later accession number)
    newest AS (
        SELECT cik, argMax(accession_no, (known_at, accession_no)) AS accession_no
        FROM research.facts
        WHERE form IN ('10-K', '10-K/A')
          AND known_at <= {as_of:DateTime64(3, 'UTC')}
          AND known_at > subtractMonths({as_of:DateTime64(3, 'UTC')}, 18)
        GROUP BY cik
    ),
    -- The items those filings state, as the screener could read them
    stated AS (
        SELECT DISTINCT cik, concept, if(period_start = period_end, 'instant', 'year') AS kind
        FROM research.facts
        WHERE (cik, accession_no) IN (SELECT cik, accession_no FROM newest)
          AND known_at <= {as_of:DateTime64(3, 'UTC')}
          AND empty(dimensions) AND unit = 'iso4217:USD' AND startsWith(concept, 'us-gaap:')
          AND (period_start = period_end OR dateDiff('day', period_start, period_end) BETWEEN 350 AND 380)
    ),
    figures AS (SELECT DISTINCT figure, kind FROM research.standard_items),
    -- Per figure, the companies whose newest filing states none of its items
    missing AS (
        SELECT g.figure AS figure, g.kind AS kind, n.cik AS cik
        FROM figures AS g CROSS JOIN newest AS n
        WHERE (n.cik, g.figure) NOT IN (
            SELECT s.cik, m.figure FROM stated AS s
            INNER JOIN research.standard_items AS m ON s.concept = m.concept AND s.kind = m.kind)
    ),
    -- The names that look like each figure's (a bank's or an insurer's revenue, a REIT's debt), and
    -- those that only look like it (`other`, empty for none). Long-term debt's leave out the debt
    -- securities a company owns (assets) and the repayment schedule (parts of the debt, never
    -- summed): on the owner's first count they filled the 20 places (the owner's approval of
    -- 2026-12-29, decision 13); after the second, also what is never the debt's balance: current
    -- amounts only, borrowing capacity, unamortized discounts and costs, fair value, face amount,
    -- securitized borrowings (the same day's approval)
    patterns AS (
        SELECT * FROM values('figure String, pattern String, other String',
            ('revenue', 'Revenue|Sales|InterestAndDividendIncome|InterestIncome|NoninterestIncome|Premiums', ''),
            ('operating income', 'OperatingIncome|OperatingProfit|IncomeLossFromContinuingOperationsBefore', ''),
            ('net income', 'NetIncome|ProfitLoss', ''),
            ('operating cash flow', 'OperatingActivities', ''),
            ('cash', 'Cash', ''),
            ('long-term debt', 'Debt|Borrowing|NotesPayable|SeniorNotes', 'AvailableForSale|HeldToMaturity|Securities|Maturities|Current|Capacity|Unamortized|FairValue|FaceAmount|TransfersAccountedFor'),
            ('equity', 'Equity|PartnersCapital|MembersCapital', ''))
    ),
    candidates AS (
        SELECT m.figure AS figure, replaceOne(s.concept, 'us-gaap:', '') AS item,
               uniqExact(m.cik) AS companies
        FROM missing AS m
        INNER JOIN stated AS s ON s.cik = m.cik AND s.kind = m.kind
        INNER JOIN patterns AS p ON p.figure = m.figure
        WHERE match(replaceOne(s.concept, 'us-gaap:', ''), p.pattern)
          AND (p.other = '' OR NOT match(replaceOne(s.concept, 'us-gaap:', ''), p.other))
          AND match(replaceOne(s.concept, 'us-gaap:', ''), '^[A-Za-z]{1,120}$')
        GROUP BY figure, item
        ORDER BY figure, companies DESC, item
        LIMIT 20 BY figure
    )
SELECT * FROM (
    SELECT 'filers' AS line, toString((SELECT count() FROM newest)) AS a,
           (SELECT any(version) FROM research.standard_items) AS b, '' AS c
    UNION ALL
    SELECT 'missing', g.figure, toString(countIf(m.cik != 0)), ''
    FROM figures AS g LEFT JOIN missing AS m ON g.figure = m.figure
    GROUP BY g.figure
    UNION ALL
    SELECT 'gap', figure, toString(companies), item FROM candidates
)
ORDER BY line, a, toUInt64OrZero(b) DESC, c
