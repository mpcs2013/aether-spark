-- The screener (WP4b.2, docs/architecture/screener.md): made-up facts, one company per case, CIKs
-- 7654390 to 7654395, 7654397, 7654398 and 7654400 to 7654405. Inserted and removed by
-- tests/stack/run.sh as the migration owner, with screen_cases_pg.sql's companies and tickers;
-- the expected tables are in tests/stack/screen/, written by hand from these rows. Times are UTC; a date given to the
-- screener means the end of that day in New York.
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
    -- 7654390, the grower: the 10-K for 2023 (2022 beside it), then the 10-K for 2024 (2023 beside
    -- it); 2022's operating income only in the first. Revenue +20 % twice, margins 15 %
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 1200000000, '2023-01-01', '2023-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 1000000000, '2022-01-01', '2022-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 180000000, '2023-01-01', '2023-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 150000000, '2022-01-01', '2022-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 120000000, '2023-01-01', '2023-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:NetCashProvidedByUsedInOperatingActivities', 'iso4217:USD', 150000000, '2023-01-01', '2023-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:CashAndCashEquivalentsAtCarryingValue', 'iso4217:USD', 200000000, '2023-12-31', '2023-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:LongTermDebt', 'iso4217:USD', 500000000, '2023-12-31', '2023-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-24-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 1000000000, '2023-12-31', '2023-12-31', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 1440000000, '2024-01-01', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 1200000000, '2023-01-01', '2023-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 216000000, '2024-01-01', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 180000000, '2023-01-01', '2023-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 150000000, '2024-01-01', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:NetCashProvidedByUsedInOperatingActivities', 'iso4217:USD', 170000000, '2024-01-01', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:CashAndCashEquivalentsAtCarryingValue', 'iso4217:USD', 250000000, '2024-12-31', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:LongTermDebt', 'iso4217:USD', 500000000, '2024-12-31', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 1100000000, '2024-12-31', '2024-12-31', '2025-02-10 21:00:00.000', 2024, 'FY'),
    -- 7654391, the shrinker: one 10-K with three years; net margin 1.25 % (half-even: 1.2)
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 800000000, '2024-01-01', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 900000000, '2023-01-01', '2023-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 1000000000, '2022-01-01', '2022-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 40000000, '2024-01-01', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 90000000, '2023-01-01', '2023-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 120000000, '2022-01-01', '2022-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 10000000, '2024-01-01', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:NetCashProvidedByUsedInOperatingActivities', 'iso4217:USD', 60000000, '2024-01-01', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:CashAndCashEquivalentsAtCarryingValue', 'iso4217:USD', 50000000, '2024-12-31', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:LongTermDebt', 'iso4217:USD', 900000000, '2024-12-31', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 600000000, '2024-12-31', '2024-12-31', '2025-03-03 21:00:00.000', 2024, 'FY'),
    -- 7654392, a restated year: the 10-K for 2023 states Revenues; the 10-K for 2024 states 2023
    -- again under RevenueFromContract... with another value, and its operating income too
    (7654392, '0007654392-24-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 500000000, '2023-01-01', '2023-12-31', '2024-02-20 21:00:00.000', 2023, 'FY'),
    (7654392, '0007654392-24-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 450000000, '2022-01-01', '2022-12-31', '2024-02-20 21:00:00.000', 2023, 'FY'),
    (7654392, '0007654392-24-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 50000000, '2023-01-01', '2023-12-31', '2024-02-20 21:00:00.000', 2023, 'FY'),
    (7654392, '0007654392-24-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 45000000, '2022-01-01', '2022-12-31', '2024-02-20 21:00:00.000', 2023, 'FY'),
    (7654392, '0007654392-25-000001', '10-K', 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax', 'iso4217:USD', 600000000, '2024-01-01', '2024-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654392, '0007654392-25-000001', '10-K', 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax', 'iso4217:USD', 520000000, '2023-01-01', '2023-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654392, '0007654392-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 60000000, '2024-01-01', '2024-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654392, '0007654392-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 52000000, '2023-01-01', '2023-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    -- 7654393, negative equity: two years only, so one year of growth
    (7654393, '0007654393-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 300000000, '2024-01-01', '2024-12-31', '2025-02-24 21:00:00.000', 2024, 'FY'),
    (7654393, '0007654393-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 250000000, '2023-01-01', '2023-12-31', '2025-02-24 21:00:00.000', 2024, 'FY'),
    (7654393, '0007654393-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 30000000, '2024-01-01', '2024-12-31', '2025-02-24 21:00:00.000', 2024, 'FY'),
    (7654393, '0007654393-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 25000000, '2023-01-01', '2023-12-31', '2025-02-24 21:00:00.000', 2024, 'FY'),
    (7654393, '0007654393-25-000001', '10-K', 'us-gaap:LongTermDebt', 'iso4217:USD', 400000000, '2024-12-31', '2024-12-31', '2025-02-24 21:00:00.000', 2024, 'FY'),
    (7654393, '0007654393-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', -50000000, '2024-12-31', '2024-12-31', '2025-02-24 21:00:00.000', 2024, 'FY'),
    -- 7654394, the second items (each marked in the report), flat revenue; before it, a 10-Q's
    -- trailing twelve months and a 10-K's four-month stub, neither a fiscal year
    (7654394, '0007654394-24-000001', '10-Q', 'us-gaap:SalesRevenueNet', 'iso4217:USD', 999000000, '2023-10-01', '2024-09-30', '2024-11-05 21:00:00.000', 2024, 'Q3'),
    (7654394, '0007654394-24-000002', '10-K', 'us-gaap:SalesRevenueNet', 'iso4217:USD', 33000000, '2024-09-01', '2024-12-31', '2025-01-15 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:SalesRevenueNet', 'iso4217:USD', 100000000, '2024-01-01', '2024-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:SalesRevenueNet', 'iso4217:USD', 100000000, '2023-01-01', '2023-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:SalesRevenueNet', 'iso4217:USD', 100000000, '2022-01-01', '2022-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 10000000, '2024-01-01', '2024-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 10000000, '2023-01-01', '2023-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 10000000, '2022-01-01', '2022-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:ProfitLoss', 'iso4217:USD', 8000000, '2024-01-01', '2024-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations', 'iso4217:USD', 9000000, '2024-01-01', '2024-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents', 'iso4217:USD', 5000000, '2024-12-31', '2024-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:LongTermDebtNoncurrent', 'iso4217:USD', 20000000, '2024-12-31', '2024-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    (7654394, '0007654394-25-000001', '10-K', 'us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest', 'iso4217:USD', 40000000, '2024-12-31', '2024-12-31', '2025-02-26 21:00:00.000', 2024, 'FY'),
    -- 7654395, a hostile name (screen_cases_pg.sql): revenue only; a 10-K/A accepted later states
    -- 2024 again, unchanged, so the amendment is the source (the first real run was refused on one)
    (7654395, '0007654395-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 10000000, '2024-01-01', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654395, '0007654395-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 10000000, '2023-01-01', '2023-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654395, '0007654395-25-000002', '10-K/A', 'us-gaap:Revenues', 'iso4217:USD', 10000000, '2024-01-01', '2024-12-31', '2025-03-27 21:00:00.000', 2024, 'FY'),
    -- 7654397, still filing under an item not read yet (as a bank does): its revenue for 2022 under
    -- Revenues, for 2024 only under interest income. As known on 2025-12-31 its newest year read is
    -- too old but its 10-K is recent (items not read yet); today neither is (no 10-K either). In
    -- no table: it never passes
    (7654397, '0007654397-23-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 900000000, '2022-01-01', '2022-12-31', '2023-02-15 21:00:00.000', 2022, 'FY'),
    (7654397, '0007654397-25-000001', '10-K', 'us-gaap:InterestAndDividendIncomeOperating', 'iso4217:USD', 950000000, '2024-01-01', '2024-12-31', '2025-02-14 21:00:00.000', 2024, 'FY'),
    -- 7654398, flagged (decision 10): its 10-K states the fiscal period Q4 (form-period, a flag of
    -- the filing, beside each of its figures) and a negative cash balance (negative-value, beside
    -- the cash only). 7654394's two original 10-Ks for 2024 are flagged too (repeated-period)
    (7654398, '0007654398-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 500000000, '2024-01-01', '2024-12-31', '2025-02-14 21:00:00.000', 2024, 'Q4'),
    (7654398, '0007654398-25-000001', '10-K', 'us-gaap:OperatingIncomeLoss', 'iso4217:USD', 50000000, '2024-01-01', '2024-12-31', '2025-02-14 21:00:00.000', 2024, 'Q4'),
    (7654398, '0007654398-25-000001', '10-K', 'us-gaap:CashAndCashEquivalentsAtCarryingValue', 'iso4217:USD', -1000000, '2024-12-31', '2024-12-31', '2025-02-14 21:00:00.000', 2024, 'Q4'),
    -- 7654400, a bank (the house mapping, decision 12): revenue only net of interest expense, no
    -- operating income, long-term debt with finance leases; its gross interest income is not
    -- revenue. Its fiscal years come from revenue and net income; its revenue and debt are marked *,
    -- its margins "not reported", growth +11.1 %, net margin 25 %, debt to equity 0.25
    (7654400, '0007654400-25-000001', '10-K', 'us-gaap:RevenuesNetOfInterestExpense', 'iso4217:USD', 2000000000, '2024-01-01', '2024-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654400, '0007654400-25-000001', '10-K', 'us-gaap:RevenuesNetOfInterestExpense', 'iso4217:USD', 1800000000, '2023-01-01', '2023-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654400, '0007654400-25-000001', '10-K', 'us-gaap:InterestAndDividendIncomeOperating', 'iso4217:USD', 3000000000, '2024-01-01', '2024-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654400, '0007654400-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 500000000, '2024-01-01', '2024-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654400, '0007654400-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 450000000, '2023-01-01', '2023-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654400, '0007654400-25-000001', '10-K', 'us-gaap:CashAndCashEquivalentsAtCarryingValue', 'iso4217:USD', 300000000, '2024-12-31', '2024-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654400, '0007654400-25-000001', '10-K', 'us-gaap:LongTermDebtAndCapitalLeaseObligations', 'iso4217:USD', 1000000000, '2024-12-31', '2024-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    (7654400, '0007654400-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 4000000000, '2024-12-31', '2024-12-31', '2025-02-20 21:00:00.000', 2024, 'FY'),
    -- 7654401, an insurer: net income, but its revenue only as premiums, an item the mapping does
    -- not hold. Its fiscal years come from net income alone (decision 12), so it is in the report,
    -- its revenue "not reported"; gaps=only names the premiums
    (7654401, '0007654401-25-000001', '10-K', 'us-gaap:PremiumsEarnedNet', 'iso4217:USD', 5000000000, '2024-01-01', '2024-12-31', '2025-02-25 21:00:00.000', 2024, 'FY'),
    (7654401, '0007654401-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 300000000, '2024-01-01', '2024-12-31', '2025-02-25 21:00:00.000', 2024, 'FY'),
    (7654401, '0007654401-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 250000000, '2023-01-01', '2023-12-31', '2025-02-25 21:00:00.000', 2024, 'FY'),
    (7654401, '0007654401-25-000001', '10-K', 'us-gaap:LongTermDebt', 'iso4217:USD', 500000000, '2024-12-31', '2024-12-31', '2025-02-25 21:00:00.000', 2024, 'FY'),
    (7654401, '0007654401-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 2000000000, '2024-12-31', '2024-12-31', '2025-02-25 21:00:00.000', 2024, 'FY'),
    -- 7654402, a partnership (the house mapping's version 0007): its equity as partners' capital,
    -- without and with noncontrolling interests (the first is taken, marked *); its long-term debt
    -- only as senior notes, an item the mapping does not hold, beside debt securities it owns and
    -- its repayment schedule, which gaps=only does not list. Growth +12.0 %, net margin 10 %, no
    -- operating income, its debt and debt to equity "not reported"
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 700000000, '2024-01-01', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 625000000, '2023-01-01', '2023-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 70000000, '2024-01-01', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:PartnersCapital', 'iso4217:USD', 800000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:PartnersCapitalIncludingPortionAttributableToNoncontrollingInterest', 'iso4217:USD', 900000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:SeniorNotes', 'iso4217:USD', 400000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:AvailableForSaleSecuritiesDebtSecurities', 'iso4217:USD', 50000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo', 'iso4217:USD', 100000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    -- ... and (version 0008's leave-out list) its current debt, its unused credit line, its notes'
    -- unamortized discount and their fair value: none the debt's balance, none listed
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:DebtCurrent', 'iso4217:USD', 20000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:LineOfCreditFacilityRemainingBorrowingCapacity', 'iso4217:USD', 150000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:DebtInstrumentUnamortizedDiscountPremiumAndDebtIssuanceCostsNet', 'iso4217:USD', 3000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    (7654402, '0007654402-25-000001', '10-K', 'us-gaap:LongTermDebtFairValue', 'iso4217:USD', 390000000, '2024-12-31', '2024-12-31', '2025-02-27 21:00:00.000', 2024, 'FY'),
    -- 7654403 to 7654405 (the house mapping's version 0008): one company for each later debt
    -- balance, marked, giving debt to equity. 7654403 states long-term debt before its discount and
    -- costs and its total with short-term debt, and the first is taken (rank 4 before 5): growth
    -- +12.5 %, debt to equity 0.50. 7654404: total debt with short-term debt, 0.0 %, 0.25. 7654405:
    -- all debt with finance leases, -20.0 %, 0.75. None states operating or net income
    (7654403, '0007654403-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 450000000, '2024-01-01', '2024-12-31', '2025-03-04 21:00:00.000', 2024, 'FY'),
    (7654403, '0007654403-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 400000000, '2023-01-01', '2023-12-31', '2025-03-04 21:00:00.000', 2024, 'FY'),
    (7654403, '0007654403-25-000001', '10-K', 'us-gaap:DebtInstrumentCarryingAmount', 'iso4217:USD', 300000000, '2024-12-31', '2024-12-31', '2025-03-04 21:00:00.000', 2024, 'FY'),
    (7654403, '0007654403-25-000001', '10-K', 'us-gaap:DebtLongtermAndShorttermCombinedAmount', 'iso4217:USD', 350000000, '2024-12-31', '2024-12-31', '2025-03-04 21:00:00.000', 2024, 'FY'),
    (7654403, '0007654403-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 600000000, '2024-12-31', '2024-12-31', '2025-03-04 21:00:00.000', 2024, 'FY'),
    (7654404, '0007654404-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 350000000, '2024-01-01', '2024-12-31', '2025-03-05 21:00:00.000', 2024, 'FY'),
    (7654404, '0007654404-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 350000000, '2023-01-01', '2023-12-31', '2025-03-05 21:00:00.000', 2024, 'FY'),
    (7654404, '0007654404-25-000001', '10-K', 'us-gaap:DebtLongtermAndShorttermCombinedAmount', 'iso4217:USD', 250000000, '2024-12-31', '2024-12-31', '2025-03-05 21:00:00.000', 2024, 'FY'),
    (7654404, '0007654404-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 1000000000, '2024-12-31', '2024-12-31', '2025-03-05 21:00:00.000', 2024, 'FY'),
    (7654405, '0007654405-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 200000000, '2024-01-01', '2024-12-31', '2025-03-06 21:00:00.000', 2024, 'FY'),
    (7654405, '0007654405-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 250000000, '2023-01-01', '2023-12-31', '2025-03-06 21:00:00.000', 2024, 'FY'),
    (7654405, '0007654405-25-000001', '10-K', 'us-gaap:DebtAndCapitalLeaseObligations', 'iso4217:USD', 150000000, '2024-12-31', '2024-12-31', '2025-03-06 21:00:00.000', 2024, 'FY'),
    (7654405, '0007654405-25-000001', '10-K', 'us-gaap:StockholdersEquity', 'iso4217:USD', 200000000, '2024-12-31', '2024-12-31', '2025-03-06 21:00:00.000', 2024, 'FY'),
    -- Membership on the date (decision 11), the floats of two cases' 10-Ks: 7654390 is not a member
    -- by its 10-K for 2023 (USD 650 M), a member by its 10-K for 2024 (USD 900 M), so as known on
    -- 2024-12-31 not and on 2025-12-31 yes; 7654391 is not (USD 300 M); the others state none
    (7654390, '0007654390-24-000001', '10-K', 'dei:EntityPublicFloat', 'iso4217:USD', 650000000, '2023-06-30', '2023-06-30', '2024-02-12 21:00:00.000', 2023, 'FY'),
    (7654390, '0007654390-25-000001', '10-K', 'dei:EntityPublicFloat', 'iso4217:USD', 900000000, '2024-06-28', '2024-06-28', '2025-02-10 21:00:00.000', 2024, 'FY'),
    (7654391, '0007654391-25-000001', '10-K', 'dei:EntityPublicFloat', 'iso4217:USD', 300000000, '2024-06-28', '2024-06-28', '2025-03-03 21:00:00.000', 2024, 'FY'));
