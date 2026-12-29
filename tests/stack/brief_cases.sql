-- The company brief (WP4b.1, docs/architecture/research-brief.md): made-up facts, one company per
-- case, CIKs 7654370 to 7654382, for what the golden excerpts do not hold. Inserted and removed by
-- tests/stack/run.sh as the migration owner, with brief_cases_pg.sql's companies and tickers; the
-- expected briefs are in tests/stack/brief/. Each fact gets its own hash (the flags are matched by
-- it). Times are UTC; a date in a brief means the end of that day in New York.
INSERT INTO research.facts
    (cik, accession_no, form, concept, unit, value, decimals, period_start, period_end, dimensions,
     known_at, filed_date, fiscal_year, fiscal_period, fact_hash)
SELECT cik, accession_no, form, concept, unit, value, -6, period_start, period_end, [], known_at,
       toDate(known_at), fiscal_year, fiscal_period,
       lower(hex(SHA256(concat(toString(cik), accession_no, concept, unit, toString(period_start), toString(period_end)))))
FROM values(
    'cik UInt32, accession_no String, form String, concept String, unit String, value Decimal(38, 6),
     period_start Date, period_end Date, known_at DateTime64(3, \'UTC\'), fiscal_year UInt16,
     fiscal_period String',
    -- 7654370, the plain case: a 10-K for 2024 with 2023 beside it, then a 10-Q for 2025's first
    -- quarter with a newer balance sheet
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 1000000000, '2024-01-01', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 900000000, '2023-01-01', '2023-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 100000000, '2024-01-01', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 90000000, '2023-01-01', '2023-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 5000000000, '2024-12-31', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:CashAndCashEquivalentsAtCarryingValue', 'iso4217:USD', 50000000, '2024-12-31', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:LongTermDebt', 'iso4217:USD', 300000000, '2024-12-31', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    -- ... with the screener's other three figures (net income, operating cash flow, equity), and a
    -- quarter's net income in the 10-Q, which is no fiscal year
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 80000000, '2024-01-01', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 70000000, '2023-01-01', '2023-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:NetCashProvidedByUsedInOperatingActivities', 'iso4217:USD', 150000000, '2024-01-01', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:NetCashProvidedByUsedInOperatingActivities', 'iso4217:USD', 140000000, '2023-01-01', '2023-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 1500000000, '2024-12-31', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654370, '0007654370-25-000002', '10-Q', 'us-gaap:Revenues', 'iso4217:USD', 260000000, '2025-01-01', '2025-03-31', '2025-05-05 20:00:00.000', 2025, 'Q1'),
    (7654370, '0007654370-25-000002', '10-Q', 'us-gaap:Assets', 'iso4217:USD', 5100000000, '2025-03-31', '2025-03-31', '2025-05-05 20:00:00.000', 2025, 'Q1'),
    (7654370, '0007654370-25-000002', '10-Q', 'us-gaap:CashAndCashEquivalentsAtCarryingValue', 'iso4217:USD', 60000000, '2025-03-31', '2025-03-31', '2025-05-05 20:00:00.000', 2025, 'Q1'),
    (7654370, '0007654370-25-000002', '10-Q', 'us-gaap:LongTermDebt', 'iso4217:USD', 310000000, '2025-03-31', '2025-03-31', '2025-05-05 20:00:00.000', 2025, 'Q1'),
    (7654370, '0007654370-25-000002', '10-Q', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 20000000, '2025-01-01', '2025-03-31', '2025-05-05 20:00:00.000', 2025, 'Q1'),
    (7654370, '0007654370-25-000002', '10-Q', 'us-gaap:StockholdersEquity', 'iso4217:USD', 1550000000, '2025-03-31', '2025-03-31', '2025-05-05 20:00:00.000', 2025, 'Q1'),
    -- 7654371, the fallbacks: revenue as the second item (the third, in the same filing, is not
    -- taken), cash with restricted cash, long-term debt non-current only, no operating income
    (7654371, '0007654371-25-000001', '10-K', 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax', 'iso4217:USD', 700000000, '2024-01-01', '2024-12-31', '2025-02-11 21:00:00.000', 2024, 'FY'),
    (7654371, '0007654371-25-000001', '10-K', 'us-gaap:SalesRevenueNet', 'iso4217:USD', 999, '2024-01-01', '2024-12-31', '2025-02-11 21:00:00.000', 2024, 'FY'),
    (7654371, '0007654371-25-000001', '10-K', 'us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents', 'iso4217:USD', 40000000, '2024-12-31', '2024-12-31', '2025-02-11 21:00:00.000', 2024, 'FY'),
    (7654371, '0007654371-25-000001', '10-K', 'us-gaap:LongTermDebtNoncurrent', 'iso4217:USD', 200000000, '2024-12-31', '2024-12-31', '2025-02-11 21:00:00.000', 2024, 'FY'),
    (7654371, '0007654371-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 2000000000, '2024-12-31', '2024-12-31', '2025-02-11 21:00:00.000', 2024, 'FY'),
    -- ... and a 10-Q with long-term debt as LongTermDebt: the two dates' items differ
    (7654371, '0007654371-25-000002', '10-Q', 'us-gaap:Assets', 'iso4217:USD', 2100000000, '2025-03-31', '2025-03-31', '2025-05-06 20:00:00.000', 2025, 'Q1'),
    (7654371, '0007654371-25-000002', '10-Q', 'us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents', 'iso4217:USD', 45000000, '2025-03-31', '2025-03-31', '2025-05-06 20:00:00.000', 2025, 'Q1'),
    (7654371, '0007654371-25-000002', '10-Q', 'us-gaap:LongTermDebt', 'iso4217:USD', 210000000, '2025-03-31', '2025-03-31', '2025-05-06 20:00:00.000', 2025, 'Q1'),
    -- 7654372, a year restated under another item (ASC 606): the 10-K for 2017 states Revenues; the
    -- 10-K for 2018 states 2017 again as RevenueFromContract... with another value
    (7654372, '0007654372-18-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 500000000, '2017-01-01', '2017-12-31', '2018-02-12 21:00:00.000', 2017, 'FY'),
    (7654372, '0007654372-18-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 480000000, '2016-01-01', '2016-12-31', '2018-02-12 21:00:00.000', 2017, 'FY'),
    (7654372, '0007654372-18-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 1000000000, '2017-12-31', '2017-12-31', '2018-02-12 21:00:00.000', 2017, 'FY'),
    (7654372, '0007654372-19-000001', '10-K', 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax', 'iso4217:USD', 600000000, '2018-01-01', '2018-12-31', '2019-02-11 21:00:00.000', 2018, 'FY'),
    (7654372, '0007654372-19-000001', '10-K', 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax', 'iso4217:USD', 520000000, '2017-01-01', '2017-12-31', '2019-02-11 21:00:00.000', 2018, 'FY'),
    (7654372, '0007654372-19-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 1100000000, '2018-12-31', '2018-12-31', '2019-02-11 21:00:00.000', 2018, 'FY'),
    -- 7654373, 52/53-week years: a 10-Q's trailing twelve months are no fiscal year; a later 10-K
    -- states the year ending 2024-12-28 again with a start one day off
    (7654373, '0007654373-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 800000000, '2023-12-31', '2024-12-28', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654373, '0007654373-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 3000000000, '2024-12-28', '2024-12-28', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654373, '0007654373-25-000002', '10-Q', 'us-gaap:Revenues', 'iso4217:USD', 820000000, '2024-03-31', '2025-03-29', '2025-05-08 20:00:00.000', 2025, 'Q1'),
    (7654373, '0007654373-25-000002', '10-Q', 'us-gaap:Assets', 'iso4217:USD', 3050000000, '2025-03-29', '2025-03-29', '2025-05-08 20:00:00.000', 2025, 'Q1'),
    (7654373, '0007654373-26-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 850000000, '2024-12-29', '2026-01-03', '2026-02-19 21:00:00.000', 2025, 'FY'),
    (7654373, '0007654373-26-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 801000000, '2024-01-01', '2024-12-28', '2026-02-19 21:00:00.000', 2025, 'FY'),
    (7654373, '0007654373-26-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 3200000000, '2026-01-03', '2026-01-03', '2026-02-19 21:00:00.000', 2025, 'FY'),
    -- 7654374, a change of fiscal year from June to December: the year to 2024-06-30 overlaps the
    -- newer calendar 2024, so the older year is the one to 2023-06-30
    (7654374, '0007654374-24-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 300000000, '2023-07-01', '2024-06-30', '2024-08-29 20:00:00.000', 2024, 'FY'),
    (7654374, '0007654374-24-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 280000000, '2022-07-01', '2023-06-30', '2024-08-29 20:00:00.000', 2024, 'FY'),
    (7654374, '0007654374-24-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 900000000, '2024-06-30', '2024-06-30', '2024-08-29 20:00:00.000', 2024, 'FY'),
    (7654374, '0007654374-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 310000000, '2024-01-01', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654374, '0007654374-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 950000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    -- 7654375, a footnote's later instant: long-term debt at 2025-02-15 (a subsequent event) does
    -- not move the balance-sheet date
    (7654375, '0007654375-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 100000000, '2024-01-01', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654375, '0007654375-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 900000000, '2024-12-31', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654375, '0007654375-25-000001', '10-K', 'us-gaap:LongTermDebt', 'iso4217:USD', 400000000, '2024-12-31', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654375, '0007654375-25-000001', '10-K', 'us-gaap:LongTermDebt', 'iso4217:USD', 450000000, '2025-02-15', '2025-02-15', '2025-03-03 21:00:00.000', 2024, 'FY'),
    -- 7654376, a negative full-year revenue with its negative-value flag
    (7654376, '0007654376-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', -25000000, '2024-01-01', '2024-12-31', '2025-03-04 21:00:00.000', 2024, 'FY'),
    (7654376, '0007654376-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 800000000, '2024-12-31', '2024-12-31', '2025-03-04 21:00:00.000', 2024, 'FY'),
    -- 7654377, a filing-level flag: a 10-K stating Q4 (form-period) beside its filing's figures
    (7654377, '0007654377-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 120000000, '2024-01-01', '2024-12-31', '2025-03-05 21:00:00.000', 2024, 'Q4'),
    (7654377, '0007654377-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 700000000, '2024-12-31', '2024-12-31', '2025-03-05 21:00:00.000', 2024, 'Q4'),
    -- 7654378, revenue in euros only: "not reported (unit iso4217:EUR)"; operating income in dollars
    (7654378, '0007654378-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:EUR', 70000000, '2024-01-01', '2024-12-31', '2025-03-06 21:00:00.000', 2024, 'FY'),
    (7654378, '0007654378-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 9000000, '2024-01-01', '2024-12-31', '2025-03-06 21:00:00.000', 2024, 'FY'),
    (7654378, '0007654378-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 600000000, '2024-12-31', '2024-12-31', '2025-03-06 21:00:00.000', 2024, 'FY'),
    -- 7654381, a company outside the universe (no ref.issuers row) with facts of its own
    (7654381, '0007654381-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 55000000, '2024-01-01', '2024-12-31', '2025-03-07 21:00:00.000', 2024, 'FY'),
    (7654381, '0007654381-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 400000000, '2024-12-31', '2024-12-31', '2025-03-07 21:00:00.000', 2024, 'FY'),
    -- 7654382, an insurer: net income but no revenue or operating income item, so its fiscal years
    -- come from net income (as the screener's do); operating cash flow from continuing operations
    -- for the newer year only, and equity including noncontrolling interests, each with its note
    (7654382, '0007654382-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 45000000, '2024-01-01', '2024-12-31', '2025-03-11 21:00:00.000', 2024, 'FY'),
    (7654382, '0007654382-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 40000000, '2023-01-01', '2023-12-31', '2025-03-11 21:00:00.000', 2024, 'FY'),
    (7654382, '0007654382-25-000001', '10-K', 'us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations', 'iso4217:USD', 70000000, '2024-01-01', '2024-12-31', '2025-03-11 21:00:00.000', 2024, 'FY'),
    (7654382, '0007654382-25-000001', '10-K', 'us-gaap:Assets', 'iso4217:USD', 3000000000, '2024-12-31', '2024-12-31', '2025-03-11 21:00:00.000', 2024, 'FY'),
    (7654382, '0007654382-25-000001', '10-K', 'us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest', 'iso4217:USD', 600000000, '2024-12-31', '2024-12-31', '2025-03-11 21:00:00.000', 2024, 'FY')
)
UNION ALL
-- 7654379, filer-written strings that must not reach a terminal as they are: a revenue in a unit
-- holding an escape, a carriage return, a NUL, an invalid byte and 10,000 characters (shown as
-- "not reported (unit ...)"), and the same in the 10-K's fiscal period (form-period's detail).
-- One statement with the rest, so the owner inserts it with one call
SELECT 7654379, '0007654379-25-000001', '10-K', concept, unit, value, -6, ps, pe, [],
       toDateTime64('2025-03-10 21:00:00.000', 3, 'UTC'), toDate('2025-03-10'), 2024,
       concat('Q4\x1B[31m\r\0\xFF', repeat('B', 10000)),
       lower(hex(SHA256(concat('7654379', concept, unit, toString(pe)))))
FROM values('concept String, unit String, value Decimal(38, 6), ps Date, pe Date',
    ('us-gaap:Revenues', concat('iso4217:\x1B[31mEUR\r\0\xFF', repeat('A', 10000)), 10000000, '2024-01-01', '2024-12-31'),
    ('us-gaap:OperatingIncomeLoss', 'iso4217:USD', 2000000, '2024-01-01', '2024-12-31'),
    ('us-gaap:Assets', 'iso4217:USD', 300000000, '2024-12-31', '2024-12-31'));
