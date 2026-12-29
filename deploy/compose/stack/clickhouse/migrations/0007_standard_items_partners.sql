-- The house mapping, version 0007 (docs/architecture/screener.md, decision 12; WP4b.2): migration
-- 0006's rows, unchanged, and a partnership's equity. The whole view is replaced (CREATE OR REPLACE,
-- the migration owner's right), as 0006 says a change is made; its rules hold as written there.
-- Added on the owner's approval of 2026-12-29 ("as recommended"), from the first gaps=only count:
-- a partnership states its equity as partners' capital, the same figure under a partnership's
-- name, without and with noncontrolling interests (each an instant element of the stored US-GAAP
-- taxonomies), ranked after the stockholders' items: a company states one kind or the other.
-- Left out on purpose, from the same count: income before tax and its parts as operating income
-- (decision 12's reason); the general and the limited partners' accounts (parts of the capital);
-- total liabilities and equity, temporary equity (not equity).
CREATE OR REPLACE VIEW research.standard_items SQL SECURITY INVOKER AS
SELECT figure, kind, rank, concept, note, '0007' AS version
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
    ('equity', 'instant', 2, 'us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest', 'includes noncontrolling interests'),
    ('equity', 'instant', 3, 'us-gaap:PartnersCapital', 'partners capital'),
    ('equity', 'instant', 4, 'us-gaap:PartnersCapitalIncludingPortionAttributableToNoncontrollingInterest', 'partners capital, includes noncontrolling interests'));
