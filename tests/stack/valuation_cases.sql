-- The valuation's cases (docs/architecture/prices.md, section 4 and Tests; WP4b.3 PR 4a): made-up
-- companies 7654410 to 7654419 and made-up prices only, never the provider's data. Inserted by the
-- owner in the stack test (tests/stack/run.sh); the facts are removed after the checks, the prices
-- with the purge. Each expected block (tests/stack/brief/valuation-*.txt) is written by hand from
-- these rows. The batch id is the cases' own (20250701T050000Z-0000c0de).
INSERT INTO research.facts (cik, accession_no, form, concept, unit, value, decimals, period_start, period_end, dimensions, known_at, filed_date, fiscal_year, fiscal_period, fact_hash) VALUES
-- 7654410: the cover page's 1,000,000 shares of 2025-02-01; a 2-for-1 split on 2025-04-01; FY2024
-- net income 5,000,000 and revenue 50,000,000
(7654410, '0007654410-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 1000000, 0, '2025-02-01', '2025-02-01', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('1', 64)),
(7654410, '0007654410-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 5000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('2', 64)),
(7654410, '0007654410-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 50000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('3', 64)),
-- 7654411: a loss
(7654411, '0007654411-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 2000000, 0, '2025-02-01', '2025-02-01', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('4', 64)),
(7654411, '0007654411-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', -1000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('5', 64)),
(7654411, '0007654411-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 8000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('6', 64)),
-- 7654412: two classes on the cover page, and a primary and a secondary listed class
(7654412, '0007654412-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 600000, 0, '2025-02-01', '2025-02-01', [('us-gaap:StatementClassOfStockAxis', 'us-gaap:CommonClassAMember')], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('7', 64)),
(7654412, '0007654412-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 400000, 0, '2025-02-01', '2025-02-01', [('us-gaap:StatementClassOfStockAxis', 'us-gaap:CommonClassBMember')], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('8', 64)),
(7654412, '0007654412-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 3000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('9', 64)),
-- 7654413: no close after 2025-06-10 (a halt longer than 5 market days)
(7654413, '0007654413-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 1000000, 0, '2025-02-01', '2025-02-01', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('a', 64)),
(7654413, '0007654413-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 1000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('b', 64)),
-- 7654414: its last cover page is of 2023
(7654414, '0007654414-23-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 1000000, 0, '2023-01-15', '2023-01-15', [], '2023-02-15 21:00:00.000', '2023-02-15', 2022, 'FY', repeat('c', 64)),
(7654414, '0007654414-23-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 1000000, 0, '2022-01-01', '2022-12-31', [], '2023-02-15 21:00:00.000', '2023-02-15', 2022, 'FY', repeat('d', 64)),
-- 7654415: no security at the provider
(7654415, '0007654415-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 1000000, 0, '2025-02-01', '2025-02-01', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('e', 64)),
-- 7654416: a 10-Q's cover page of 2025-03-04 states the count after a 2-for-1 split effective that
-- day; the last close, of 2025-03-03, is before it, so the count is halved for that close
(7654416, '0007654416-25-000002', '10-Q', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 1000000, 0, '2025-03-04', '2025-03-04', [], '2025-03-04 21:00:00.000', '2025-03-04', 2025, 'Q1', repeat('f', 64)),
(7654416, '0007654416-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 2500000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('0', 64)),
-- 7654417: one class member alone on the cover page; net income by the mapping's second item
(7654417, '0007654417-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 3000000, 0, '2025-02-01', '2025-02-01', [('us-gaap:StatementClassOfStockAxis', 'us-gaap:CommonStockMember')], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('1', 63) || '0'),
(7654417, '0007654417-25-000001', '10-K', 'us-gaap:ProfitLoss', 'iso4217:USD', 6000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('2', 63) || '0'),
(7654417, '0007654417-25-000001', '10-K', 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax', 'iso4217:USD', 30000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('3', 63) || '0'),
-- 7654418: revenue of zero
(7654418, '0007654418-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 1000000, 0, '2025-02-01', '2025-02-01', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('4', 63) || '0'),
(7654418, '0007654418-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 1000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('5', 63) || '0'),
(7654418, '0007654418-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 0, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('6', 63) || '0'),
-- 7654419: another entity's shares (a co-registrant's member) never count; the company's own do
(7654419, '0007654419-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 100, 0, '2025-02-01', '2025-02-01', [('dei:LegalEntityAxis', 'x:SubsidiaryMember')], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('7', 63) || '0'),
(7654419, '0007654419-25-000001', '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 4000000, 0, '2025-02-01', '2025-02-01', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('8', 63) || '0'),
(7654419, '0007654419-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 8000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('9', 63) || '0');

-- The reviews' cases (2027-01-02). Each has the cover page's 1,000,000 shares of 2025-02-01 (10-K
-- accepted 2025-02-15) unless its line says otherwise. 2025-06-19 is a market holiday (only a stray
-- close, the warrant's, that day), so it is no market day
INSERT INTO research.facts (cik, accession_no, form, concept, unit, value, decimals, period_start, period_end, dimensions, known_at, filed_date, fiscal_year, fiscal_period, fact_hash)
SELECT cik, concat('000', toString(cik), '-25-000001'), '10-K', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares',
       if(cik = 7654424, 1234500, 1000000), 0, '2025-02-01', '2025-02-01', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY',
       leftPad(lower(hex(cik)), 64, 'c')
FROM (SELECT arrayJoin([7654420, 7654421, 7654422, 7654423, 7654424, 7654425, 7654427, 7654428, 7654429]) AS cik);
INSERT INTO research.facts (cik, accession_no, form, concept, unit, value, decimals, period_start, period_end, dimensions, known_at, filed_date, fiscal_year, fiscal_period, fact_hash) VALUES
-- 7654420: its last close on 2025-06-23, 5 market days before 2025-06-30: recent
(7654420, '0007654420-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 2000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('d', 63) || '1'),
-- 7654421: its last close on 2025-06-20, 6 market days before 2025-06-30: not recent
(7654421, '0007654421-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 2000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('d', 63) || '2'),
-- 7654422: its last close on 2025-06-18; at 2025-06-26 the holiday between does not count: 5 days
(7654422, '0007654422-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 2000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('d', 63) || '3'),
-- 7654423: a 3-for-1 split before both dates (not applied), a 2-for-1 and a 1-for-4 after the count
(7654423, '0007654423-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 1000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('d', 63) || '4'),
(7654423, '0007654423-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 10000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('d', 63) || '5'),
-- 7654424: 1,234,500 shares at 10: 12,345,000 / 1,000,000 = 12.345, half-to-even 12.34
(7654424, '0007654424-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 1000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('d', 63) || '6'),
(7654424, '0007654424-25-000001', '10-K', 'us-gaap:Revenues', 'iso4217:USD', 10000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('d', 63) || '7'),
-- 7654425: a 10-K/A of 2025-04-10 changes the year's net income from 4,000,000 to 5,000,000
(7654425, '0007654425-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 4000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('d', 63) || '8'),
(7654425, '0007654425-25-000002', '10-K/A', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 5000000, 0, '2024-01-01', '2024-12-31', [], '2025-04-10 20:00:00.000', '2025-04-10', 2024, 'FY', repeat('d', 63) || '9'),
-- 7654426: shares from a 10-Q's cover page of 2024-11-01; the 10-K, accepted 2025-03-03 21:00 UTC,
-- the day of a close: at that day's end both count, a millisecond before the acceptance only the count
(7654426, '0007654426-24-000003', '10-Q', 'dei:EntityCommonStockSharesOutstanding', 'xbrli:shares', 1000000, 0, '2024-11-01', '2024-11-01', [], '2024-11-05 21:00:00.000', '2024-11-05', 2024, 'Q3', repeat('e', 63) || '1'),
(7654426, '0007654426-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 2000000, 0, '2024-01-01', '2024-12-31', [], '2025-03-03 21:00:00.000', '2025-03-03', 2024, 'FY', repeat('e', 63) || '2'),
-- 7654427: a secondary class whose first close is 2025-05-01
(7654427, '0007654427-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 1000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('e', 63) || '3'),
-- 7654428: a secondary class whose last close is 2025-01-31 (gone, say merged into the primary)
(7654428, '0007654428-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 1000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('e', 63) || '4'),
-- 7654429: reverse splits of 1:1000 and 1:2000, a factor too small for 6 places
(7654429, '0007654429-25-000001', '10-K', 'us-gaap:NetIncomeLoss', 'iso4217:USD', 1000000, 0, '2024-01-01', '2024-12-31', [], '2025-02-15 21:00:00.000', '2025-02-15', 2024, 'FY', repeat('e', 63) || '5');

INSERT INTO prices.securities (source, security_id, ticker, name, category, is_delisted, cik, sic_provider, first_price_date, last_price_date, last_updated, fetched_at, batch_id, batch_part) VALUES
('sharadar', '910010', 'VAA', 'Made-up A', 'Domestic Common Stock', false, 7654410, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910011', 'VBB', 'Made-up B', 'Domestic Common Stock', false, 7654411, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910012', 'VCA', 'Made-up C, class A', 'Domestic Common Stock Primary Class', false, 7654412, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910013', 'VCB', 'Made-up C, class B', 'Domestic Common Stock Secondary Class', false, 7654412, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910014', 'VDD', 'Made-up D', 'Domestic Common Stock', false, 7654413, 0, '2025-01-02', '2025-06-10', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910015', 'VEE', 'Made-up E', 'Domestic Common Stock', false, 7654414, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910016', 'VGG', 'Made-up G', 'Domestic Common Stock', true, 7654416, 0, '2025-01-02', '2025-03-03', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910017', 'VHH', 'Made-up H', 'Domestic Common Stock', false, 7654417, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910018', 'VII', 'Made-up I', 'Domestic Common Stock', false, 7654418, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910019', 'VJJ', 'Made-up J', 'Domestic Common Stock', false, 7654419, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910020', 'VJW', 'Made-up J, warrant', 'Domestic Stock Warrant', false, 7654419, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910030', 'VKA', 'Made-up K', 'Domestic Common Stock', false, 7654420, 0, '2025-01-02', '2025-06-23', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910031', 'VKB', 'Made-up L', 'Domestic Common Stock', false, 7654421, 0, '2025-01-02', '2025-06-20', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910032', 'VKC', 'Made-up M', 'Domestic Common Stock', false, 7654422, 0, '2025-01-02', '2025-06-18', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910033', 'VKD', 'Made-up N', 'Domestic Common Stock', false, 7654423, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910034', 'VKE', 'Made-up O', 'Domestic Common Stock', false, 7654424, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910035', 'VKF', 'Made-up P', 'Domestic Common Stock', false, 7654425, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910036', 'VKG', 'Made-up Q', 'Domestic Common Stock', false, 7654426, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910037', 'VKH', 'Made-up R, class A', 'Domestic Common Stock Primary Class', false, 7654427, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910038', 'VKI', 'Made-up R, class B', 'Domestic Common Stock Secondary Class', false, 7654427, 0, '2025-05-01', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910039', 'VKJ', 'Made-up S, class A', 'Domestic Common Stock Primary Class', false, 7654428, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910040', 'VKK', 'Made-up S, class B', 'Domestic Common Stock Secondary Class', true, 7654428, 0, '2025-01-02', '2025-01-31', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910041', 'VKL', 'Made-up T', 'Domestic Common Stock', false, 7654429, 0, '2025-01-02', '2025-06-30', '2025-06-30', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0);

-- Weekday closes 2025-01-02 to 2025-06-30, none on the holiday 2025-06-19: 7654410 at 60 before its
-- split (2025-04-01) and 30 after; 7654416 at 100, up to 2025-03-03 (before its split); the others at
-- 10. Stops: 7654413 on 2025-06-10, 7654420 on 06-23, 7654421 on 06-20, 7654422 on 06-18; the
-- secondary class of 7654427 starts on 2025-05-01, that of 7654428 stops on 2025-01-31
INSERT INTO prices.daily (source, security_id, trade_date, close_as_traded, close_split_adjusted, close_total_adjusted, volume_split_adjusted, last_updated, fetched_at, batch_id, batch_part)
SELECT 'sharadar', s.id, d, multiIf(s.id = '910010' AND d < '2025-04-01', 60, s.id = '910010', 30, s.id = '910016', 100, 10),
       0, 0, 0, d, '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0
FROM (SELECT arrayJoin(['910010', '910011', '910012', '910013', '910014', '910015', '910016', '910017', '910018', '910019', '910020',
                        '910030', '910031', '910032', '910033', '910034', '910035', '910036', '910037', '910038', '910039',
                        '910040', '910041']) AS id) AS s
CROSS JOIN (SELECT toDate('2025-01-02') + number AS d FROM numbers(180)) AS days
WHERE toDayOfWeek(d) <= 5 AND d <= '2025-06-30' AND d != '2025-06-19'
  AND NOT (s.id = '910014' AND d > '2025-06-10') AND NOT (s.id = '910016' AND d > '2025-03-03')
  AND NOT (s.id = '910030' AND d > '2025-06-23') AND NOT (s.id = '910031' AND d > '2025-06-20')
  AND NOT (s.id = '910032' AND d > '2025-06-18') AND NOT (s.id = '910038' AND d < '2025-05-01')
  AND NOT (s.id = '910040' AND d > '2025-01-31');
-- The stray close on the holiday: the warrant's alone, so the day is no market day
INSERT INTO prices.daily (source, security_id, trade_date, close_as_traded, close_split_adjusted, close_total_adjusted, volume_split_adjusted, last_updated, fetched_at, batch_id, batch_part) VALUES
('sharadar', '910020', '2025-06-19', 1, 0, 0, 0, '2025-06-19', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 2);
-- A corrected close: a second version of 7654410's 2025-06-27, fetched a day later (the newest counts)
INSERT INTO prices.daily (source, security_id, trade_date, close_as_traded, close_split_adjusted, close_total_adjusted, volume_split_adjusted, last_updated, fetched_at, batch_id, batch_part) VALUES
('sharadar', '910010', '2025-06-27', 31, 0, 0, 0, '2025-06-28', '2025-07-02 05:00:00.000', '20250701T050000Z-0000c0de', 1);

INSERT INTO prices.actions (source, security_id, action_date, action, value, contra_ticker, fetched_at, batch_id, batch_part) VALUES
('sharadar', '910010', '2025-04-01', 'split', 2, '', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910016', '2025-03-04', 'split', 2, '', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910010', '2025-05-15', 'dividend', 0.5, '', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910033', '2025-01-15', 'split', 3, '', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910033', '2025-03-03', 'split', 2, '', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910033', '2025-05-01', 'split', 0.25, '', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910041', '2025-03-03', 'split', 0.001, '', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0),
('sharadar', '910041', '2025-04-01', 'split', 0.0005, '', '2025-07-01 05:00:00.000', '20250701T050000Z-0000c0de', 0);
