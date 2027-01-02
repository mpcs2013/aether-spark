-- Market value, P/E and P/S as known at a moment (docs/architecture/prices.md, decisions 4 to 6,
-- section 3; WP4b.3 PR 4a). The rules exist once, here: the brief (and later the screener and the
-- advisor) read these views and compute nothing of their own. Every view runs with the caller's
-- rights (SQL SECURITY INVOKER); only the migration owner reads them. They read research's facts
-- through research.facts_as_of and the house mapping through research.standard_items; no view in
-- research or meta names a prices object (decision 2).

-- The market days (decision 5) from {from:Date} to {to:Date}: the days on which at least half as many
-- securities have a close as on the busiest of the 30 days before it (itself included), so one
-- halted or stray security does not make a day of its own. It looks only backwards, so a day's
-- standing never depends on a later day. Readers ask for the range they need (a brief, the last 60
-- days), so a query never counts the whole history; they take the days up to the last one whose
-- close is known at their moment. Use: SELECT trade_date FROM prices.market_days(from = '…', to = '…')
CREATE OR REPLACE VIEW prices.market_days SQL SECURITY INVOKER AS
SELECT trade_date
FROM (
    SELECT trade_date, n,
           max(n) OVER (ORDER BY toUInt32(trade_date) RANGE BETWEEN 30 PRECEDING AND CURRENT ROW) AS busiest
    FROM (
        SELECT trade_date, uniqExact(security_id) AS n
        FROM prices.daily
        WHERE source = 'sharadar' AND trade_date BETWEEN subtractDays({from:Date}, 30) AND {to:Date}
        GROUP BY trade_date
    )
)
WHERE 2 * n >= busiest AND trade_date >= {from:Date};

-- Each day's close as traded, as known at the moment (decision 4): a close of day d counts from the
-- end of day d in New York, so the moment's day counts only once it has ended there (a moment of
-- 23:59:59.999 in New York, as the brief's and the screener's dates mean, takes that day's close).
-- A corrected close is a second version; the newest version is used, also for earlier moments (the
-- design's accepted residual). The provider's adjusted columns are never read here.
-- Use: SELECT ... FROM prices.close_as_of(as_of = '2025-06-30 03:59:59.999')
CREATE OR REPLACE VIEW prices.close_as_of SQL SECURITY INVOKER AS
SELECT source, security_id, trade_date,
       tupleElement(newest, 1) AS close_as_traded, tupleElement(newest, 2) AS batch_id,
       tupleElement(newest, 3) AS fetched_at
FROM (
    SELECT source, security_id, trade_date,
           argMax((close_as_traded, batch_id, fetched_at), fetched_at) AS newest
    FROM prices.daily
    WHERE trade_date < toDate(addMilliseconds({as_of:DateTime64(3, 'UTC')}, 1), 'America/New_York')
    GROUP BY source, security_id, trade_date
);

-- Per company passed in ({issuers:Array(UInt32)}, the CIKs), one row: the security and its close,
-- the shares from the company's own cover page with the split factor between their date and the
-- close's day, market value, the newest fiscal year's net income and revenue by the house mapping
-- (with their filings and notes), P/E and P/S, or the reason each is not computed (decision 5).
-- Use: SELECT ... FROM prices.valuation_as_of(as_of = '…', issuers = [320193, 789019])
-- An empty string in a *_reason column means computed. Unmatched joins give defaults (join_use_nulls
-- 0, the server's default): a date of 1970-01-01, a value of 0 and '' mean "none".
CREATE OR REPLACE VIEW prices.valuation_as_of SQL SECURITY INVOKER AS
WITH
    {as_of:DateTime64(3, 'UTC')} AS moment,
    -- Closes of days before this date are known at the moment (as in prices.close_as_of)
    toDate(addMilliseconds(moment, 1), 'America/New_York') AS day_after,
    -- The known market days of the last 60 calendar days, for a close's age in market days
    (SELECT groupArray(trade_date)
     FROM prices.market_days(from = subtractDays(toDate(addMilliseconds({as_of:DateTime64(3, 'UTC')}, 1), 'America/New_York'), 60),
                             to = subtractDays(toDate(addMilliseconds({as_of:DateTime64(3, 'UTC')}, 1), 'America/New_York'), 1))) AS recent_days,
    issuers AS (SELECT arrayJoin({issuers:Array(UInt32)}) AS cik),
    -- The house mapping's rows for the two figures, and the years found as the brief finds them
    items AS (
        SELECT figure, kind, rank, concept, note FROM research.standard_items
        WHERE figure IN ('revenue', 'operating income', 'net income')
    ),
    known AS (
        SELECT f.cik AS cik, f.accession_no AS accession_no, f.form AS form, f.concept AS concept,
               f.unit AS unit, f.value AS value, f.period_start AS period_start,
               f.period_end AS period_end, f.known_at AS known_at, f.dimensions AS dimensions
        FROM research.facts_as_of(as_of = {as_of:DateTime64(3, 'UTC')}) AS f
        WHERE has({issuers:Array(UInt32)}, f.cik)
          AND (f.concept = 'dei:EntityCommonStockSharesOutstanding' OR f.concept IN (SELECT concept FROM items))
    ),
    -- A fiscal year: a duration of 350 to 380 days stated in an annual report, for the whole company
    -- (brief.sql's rule); the newest is found from revenue, operating income and net income
    years AS (
        SELECT k.*, i.figure AS figure, i.rank AS rank, i.note AS note
        FROM known AS k INNER JOIN items AS i ON k.concept = i.concept
        WHERE i.kind = 'year' AND empty(k.dimensions) AND k.form IN ('10-K', '10-K/A')
          AND dateDiff('day', k.period_start, k.period_end) BETWEEN 350 AND 380
    ),
    newer AS (SELECT cik, max(period_end) AS fy_end FROM years GROUP BY cik),
    -- Per company and figure, the source: the filing accepted last (ties: the later accession
    -- number) stating one of the figure's items for that year in dollars; within it the first item
    chosen AS (
        SELECT y.cik AS cik, y.figure AS figure, y.value AS value, y.concept AS concept, y.note AS note,
               y.form AS form, y.accession_no AS accession_no, y.known_at AS known_at
        FROM years AS y INNER JOIN newer AS n ON y.cik = n.cik AND y.period_end = n.fy_end
        WHERE y.unit = 'iso4217:USD' AND y.figure IN ('net income', 'revenue')
        ORDER BY y.cik, y.figure, y.known_at DESC, y.accession_no DESC, y.rank, y.period_start
        LIMIT 1 BY y.cik, y.figure
    ),
    -- The cover page's shares: the whole company, or by class of stock alone (another entity's
    -- shares, as a co-registrant's member, never count); the newest date stated (S)
    cover AS (
        SELECT * FROM known
        WHERE concept = 'dei:EntityCommonStockSharesOutstanding' AND unit = 'xbrli:shares'
          AND (empty(dimensions)
               OR (length(dimensions) = 1 AND tupleElement(dimensions[1], 'axis') = 'us-gaap:StatementClassOfStockAxis'))
    ),
    cover_date AS (SELECT cik, max(period_end) AS s FROM cover GROUP BY cik),
    cover_at AS (
        SELECT c.* FROM cover AS c INNER JOIN cover_date AS d ON c.cik = d.cik AND c.period_end = d.s
    ),
    -- Two or more classes on that date: the other classes have no price here. One class member alone
    -- (some single-class companies tag the count so) is the company's count
    classes AS (
        SELECT cik, uniqExactIf(tupleElement(dimensions[1], 'member'), notEmpty(dimensions)) AS n
        FROM cover_at GROUP BY cik
    ),
    shares AS (
        SELECT cik, period_end AS s, value, form, accession_no, known_at
        FROM cover_at
        ORDER BY cik, notEmpty(dimensions), known_at DESC, accession_no DESC, dimensions
        LIMIT 1 BY cik
    ),
    -- The provider's securities whose CIK was passed in, common stock only (an ADR's cover page counts
    -- other shares); their newest version, today's ticker list, as the peers are (an accepted
    -- residual: the list's CIK and category are not point in time)
    secs AS (
        SELECT security_id, argMax(ticker, fetched_at) AS sec_ticker,
               argMax(category, fetched_at) AS sec_category, argMax(cik, fetched_at) AS sec_cik
        FROM prices.securities
        WHERE source = 'sharadar'
        GROUP BY security_id
        HAVING has({issuers:Array(UInt32)}, sec_cik) AND positionCaseInsensitive(sec_category, 'common stock') > 0
           AND positionCaseInsensitive(sec_category, 'adr') = 0
    ),
    last_close AS (
        SELECT security_id, max(trade_date) AS close_date,
               argMax(close_as_traded, trade_date) AS close, argMax(batch_id, trade_date) AS close_batch
        FROM prices.close_as_of(as_of = {as_of:DateTime64(3, 'UTC')})
        WHERE source = 'sharadar' AND security_id IN (SELECT security_id FROM secs)
        GROUP BY security_id
    ),
    -- A close is recent when at most 5 known market days follow its day (decision 5)
    cands AS (
        SELECT s.sec_cik AS cik, s.security_id AS security_id, s.sec_ticker AS ticker, s.sec_category AS category,
               l.close_date AS close_date, l.close AS close, l.close_batch AS close_batch,
               l.close_date > toDate(0)
                   AND l.close_date >= subtractDays(day_after, 60)
                   AND length(arrayFilter(d -> d > l.close_date, recent_days)) <= 5 AS recent
        FROM secs AS s LEFT JOIN last_close AS l ON s.security_id = l.security_id
    ),
    -- Per company: a secondary class with a recent close, or two securities with one, is "several
    -- share classes" (a class listed only after the moment, or gone long before it, does not count:
    -- the reviews of 2027-01-02); the security is the recent one, or else the one with the newest close
    picked AS (
        SELECT cik,
               countIf(recent AND positionCaseInsensitive(category, 'secondary') > 0) AS secondary,
               countIf(recent) AS recent_n,
               argMax((security_id, ticker, close_date, close, close_batch), (recent, close_date)) AS pick,
               tupleElement(pick, 1) AS p_security_id, tupleElement(pick, 2) AS p_ticker,
               tupleElement(pick, 3) AS p_close_date, tupleElement(pick, 4) AS p_close,
               tupleElement(pick, 5) AS p_close_batch,
               max(recent) AS has_recent
        FROM cands GROUP BY cik
    ),
    -- Splits, as given, known at the moment (an action counts from the end of its date)
    splits AS (
        SELECT security_id, action_date, argMax(value, fetched_at) AS ratio
        FROM prices.actions
        WHERE source = 'sharadar' AND action = 'split' AND action_date < day_after
          AND security_id IN (SELECT security_id FROM secs)
        GROUP BY security_id, action_date
    ),
    -- Between the shares' date S and the close's day P: a split after S and on or before P
    -- multiplies the count; with P before S, a split after P and on or before S divides it
    factors AS (
        SELECT p.cik AS cik, 1 AS matched,
               arrayFold((acc, x) -> CAST(acc * x AS Decimal(38, 6)),
                         groupArrayIf(CAST(assumeNotNull(sp.ratio) AS Decimal(38, 6)),
                                      sp.action_date > sh.s AND sp.action_date <= p.p_close_date),
                         toDecimal128(1, 6)) AS up,
               arrayFold((acc, x) -> CAST(acc * x AS Decimal(38, 6)),
                         groupArrayIf(CAST(assumeNotNull(sp.ratio) AS Decimal(38, 6)),
                                      sp.action_date > p.p_close_date AND sp.action_date <= sh.s),
                         toDecimal128(1, 6)) AS down
        FROM picked AS p
        INNER JOIN shares AS sh ON p.cik = sh.cik
        LEFT JOIN splits AS sp ON p.p_security_id = sp.security_id
        GROUP BY p.cik
    ),
    base AS (
        SELECT i.cik AS cik,
               p.p_security_id AS security_id, p.p_ticker AS ticker, p.p_close_date AS close_date,
               p.p_close AS close, p.p_close_batch AS close_batch,
               sh.s AS shares_date, sh.value AS shares, sh.form AS shares_form,
               sh.accession_no AS shares_accession, sh.known_at AS shares_known_at,
               -- No factors row (no security or no share count): read as 1. A product of ratios too
               -- small for 6 places (reverse splits of 1:1000 and 1:2000) is 0: not computed
               if(f.matched = 0 OR f.up = 0 OR f.down = 0, toDecimal128(1, 6), f.up) AS up,
               if(f.matched = 0 OR f.up = 0 OR f.down = 0, toDecimal128(1, 6), f.down) AS down,
               f.matched = 1 AND (f.up = 0 OR f.down = 0) AS factor_out_of_range,
               multiIf(p.p_security_id = '', 'not computed: no price for this company',
                       p.secondary > 0 OR p.recent_n > 1 OR c.n > 1, 'not computed: several share classes',
                       sh.accession_no = '' OR sh.value <= 0, 'not computed: no share count',
                       sh.s < subtractMonths(toDate(moment, 'America/New_York'), 15), 'not computed: no recent share count',
                       NOT p.has_recent, 'not computed: no recent price',
                       factor_out_of_range, 'not computed: split factor out of range',
                       '') AS value_reason
        FROM issuers AS i
        LEFT JOIN picked AS p ON i.cik = p.cik
        LEFT JOIN shares AS sh ON i.cik = sh.cik
        LEFT JOIN classes AS c ON i.cik = c.cik
        LEFT JOIN factors AS f ON i.cik = f.cik
    ),
    valued AS (
        SELECT b.*,
               if(b.value_reason = '', CAST(b.shares * b.up / b.down AS Decimal(38, 6)), toDecimal128(0, 6)) AS shares_at_close,
               if(b.value_reason = '', CAST(shares_at_close * b.close AS Decimal(38, 6)), toDecimal128(0, 6)) AS market_value
        FROM base AS b
    )
SELECT v.cik AS cik, v.security_id AS security_id, v.ticker AS ticker,
       v.close_date AS close_date, v.close AS close_as_traded, v.close_batch AS close_batch,
       v.shares_date AS shares_date, v.shares AS shares, v.shares_form AS shares_form,
       v.shares_accession AS shares_accession, v.shares_known_at AS shares_known_at,
       if(v.up != 1 OR v.down != 1, CAST(v.up / v.down AS Decimal(38, 6)), toDecimal128(1, 6)) AS split_factor,
       v.shares_at_close AS shares_at_close,
       v.market_value AS market_value, v.value_reason AS value_reason,
       n.fy_end AS fiscal_year_end,
       ni.value AS net_income, ni.concept AS net_income_item, ni.note AS net_income_note,
       ni.form AS net_income_form, ni.accession_no AS net_income_accession, ni.known_at AS net_income_known_at,
       rv.value AS revenue, rv.concept AS revenue_item, rv.note AS revenue_note,
       rv.form AS revenue_form, rv.accession_no AS revenue_accession, rv.known_at AS revenue_known_at,
       multiIf(v.value_reason != '', 'not computed: no market value',
               ni.accession_no = '', 'not reported',
               ni.value <= 0, 'not meaningful: a loss',
               '') AS pe_reason,
       -- `if` computes both branches, so a divisor that is not used is made 1
       if(pe_reason = '', roundBankers(CAST(v.market_value AS Decimal(76, 12)) / if(ni.value > 0, ni.value, 1), 2), toDecimal256(0, 12)) AS pe,
       multiIf(v.value_reason != '', 'not computed: no market value',
               rv.accession_no = '', 'not reported',
               rv.value <= 0, 'not meaningful: revenue not positive',
               '') AS ps_reason,
       if(ps_reason = '', roundBankers(CAST(v.market_value AS Decimal(76, 12)) / if(rv.value > 0, rv.value, 1), 2), toDecimal256(0, 12)) AS ps
FROM valued AS v
LEFT JOIN newer AS n ON v.cik = n.cik
LEFT JOIN (SELECT * FROM chosen WHERE figure = 'net income') AS ni ON v.cik = ni.cik
LEFT JOIN (SELECT * FROM chosen WHERE figure = 'revenue') AS rv ON v.cik = rv.cik
-- The reasons read an unmatched join as its defaults; with NULLs instead they would read "computed",
-- so the view refuses to run then (the security review of 2027-01-02)
WHERE throwIf(getSetting('join_use_nulls') != 0,
              'prices.valuation_as_of reads unmatched joins as defaults: run it with join_use_nulls = 0') = 0;
