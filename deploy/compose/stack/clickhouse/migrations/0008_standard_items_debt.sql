-- The house mapping, version 0008 (docs/architecture/screener.md, decision 12; WP4b.2): version
-- 0007's rows, unchanged, and three more items for long-term debt. The whole view is replaced
-- (CREATE OR REPLACE, the migration owner's right), as 0006 says a change is made; its rules hold
-- as written there. Added on the owner's approval of 2026-12-29 ("as recommended"), from the
-- second gaps=only count, each an instant element of the stored US-GAAP taxonomies, its note from
-- the taxonomy's own definition (FASB's 2025 documentation), ranked after the three before them,
-- so a company that states one of those keeps its value:
-- - DebtInstrumentCarryingAmount: long-term debt before unamortized discount or premium and debt
--   issuance costs (LongTermDebt is after them);
-- - DebtLongtermAndShorttermCombinedAmount: long-term debt with its current maturities and
--   short-term debt;
-- - DebtAndCapitalLeaseObligations: short-term and long-term debt and lease obligations.
-- The last two are total debt in the long-term debt figure, marked: debt to equity on them is
-- higher than on long-term debt alone. Left out on purpose, from the same count: current amounts
-- only, unused borrowing capacity, unamortized discounts and costs, fair value, face amount,
-- securitized borrowings (none is the debt's balance), and secured, subordinated, senior or
-- convertible debt and notes payable (parts of it, never summed).
CREATE OR REPLACE VIEW research.standard_items SQL SECURITY INVOKER AS
SELECT figure, kind, rank, concept, note, '0008' AS version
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
    ('long-term debt', 'instant', 4, 'us-gaap:DebtInstrumentCarryingAmount', 'before discounts and issuance costs'),
    ('long-term debt', 'instant', 5, 'us-gaap:DebtLongtermAndShorttermCombinedAmount', 'includes short-term debt'),
    ('long-term debt', 'instant', 6, 'us-gaap:DebtAndCapitalLeaseObligations', 'includes short-term debt and finance leases'),
    ('equity', 'instant', 1, 'us-gaap:StockholdersEquity', ''),
    ('equity', 'instant', 2, 'us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest', 'includes noncontrolling interests'),
    ('equity', 'instant', 3, 'us-gaap:PartnersCapital', 'partners capital'),
    ('equity', 'instant', 4, 'us-gaap:PartnersCapitalIncludingPortionAttributableToNoncontrollingInterest', 'partners capital, includes noncontrolling interests'));
