-- The house mapping (docs/architecture/screener.md, decision 12; WP4b.2; data-plane.md, section 4):
-- which reported items count as each standard figure, in the order they are tried, each with what
-- it includes when that is not the plain figure (shown beside the value, marked *). The rules,
-- never the facts: facts stay stored as reported, and the screener (screen.sql, screen-gaps.sql)
-- and the company brief (brief.sql) read their items from here only, so the rule exists once.
-- - By item, for every company alike: no row names a company, and no figure is a sum of items, so
--   each figure is one stated value in one filing, with its link and its flags.
-- - kind: 'year' for an amount over the fiscal year (a duration), 'instant' for one at its end;
--   each item's period type in the US-GAAP taxonomy is the same (the stack test checks the stored
--   taxonomy files).
-- - Changed only by a later migration that replaces the whole view (CREATE OR REPLACE, the
--   migration owner's right), with its own number as `version`: the report names the version it
--   used, as a screen of an earlier date reads today's mapping.
-- The first rows (2026-12-29, the owner's approval "as recommended"): the brief's and the first
-- screener's lists, then three more: a bank's total revenue (net of interest expense), revenue
-- including taxes collected from customers, and long-term debt with finance leases (non-current,
-- as the taxonomy's separate current and including-current items show). Left out on purpose:
-- interest income as revenue (gross, before interest expense), income before tax as operating
-- income (a bank has none), cash and due from banks (a part of a bank's cash).
CREATE OR REPLACE VIEW research.standard_items SQL SECURITY INVOKER AS
SELECT figure, kind, rank, concept, note, '0006' AS version
FROM values('figure String, kind String, rank UInt8, concept String, note String',
    ('revenue', 'year', 1, 'us-gaap:Revenues', ''),
    ('revenue', 'year', 2, 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax', ''),
    ('revenue', 'year', 3, 'us-gaap:SalesRevenueNet', ''),
    ('revenue', 'year', 4, 'us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax', 'includes taxes collected from customers'),
    ('revenue', 'year', 5, 'us-gaap:RevenuesNetOfInterestExpense', 'net of interest expense'),
    ('operating income', 'year', 1, 'us-gaap:OperatingIncomeLoss', ''),
    ('net income', 'year', 1, 'us-gaap:NetIncomeLoss', ''),
    ('net income', 'year', 2, 'us-gaap:ProfitLoss', 'includes noncontrolling interests'),
    ('operating cash flow', 'year', 1, 'us-gaap:NetCashProvidedByUsedInOperatingActivities', ''),
    ('operating cash flow', 'year', 2, 'us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations', 'continuing operations only'),
    ('cash', 'instant', 1, 'us-gaap:CashAndCashEquivalentsAtCarryingValue', ''),
    ('cash', 'instant', 2, 'us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents', 'includes restricted cash'),
    ('long-term debt', 'instant', 1, 'us-gaap:LongTermDebt', ''),
    ('long-term debt', 'instant', 2, 'us-gaap:LongTermDebtNoncurrent', 'non-current only'),
    ('long-term debt', 'instant', 3, 'us-gaap:LongTermDebtAndCapitalLeaseObligations', 'non-current only, includes finance leases'),
    ('equity', 'instant', 1, 'us-gaap:StockholdersEquity', ''),
    ('equity', 'instant', 2, 'us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest', 'includes noncontrolling interests'));
