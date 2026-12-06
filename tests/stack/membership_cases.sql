-- D14 (4c2b): made-up float facts for research.membership_as_of, one company per case, CIKs 7654330
-- to 7654342, modelled on the cases measured on 2026-12-03 and 2026-12-06 (docs/architecture/
-- data-plane.md, 4c). Inserted and removed by tests/stack/run.sh as the migration owner; the
-- expected answers are there.
INSERT INTO research.facts
    (cik, accession_no, form, concept, unit, value, decimals, period_start, period_end, dimensions,
     known_at, filed_date, fiscal_year, fiscal_period, fact_hash)
SELECT cik, accession_no, form, concept, 'USD', value, -6, period_end, period_end, dimensions,
       known_at, toDate(known_at), fiscal_year, if(form = '10-Q', 'Q1', 'FY'), repeat('0', 64)
FROM values(
    'cik UInt32, accession_no String, form String, concept String, value Decimal(38, 6), period_end Date,
     dimensions Array(Tuple(String, String)), known_at DateTime64(3, \'UTC\'), fiscal_year UInt16',
    -- one float: a member and a non-member
    (7654330, '0007654330-26-000001', '10-K', 'dei:EntityPublicFloat', 900000000, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    (7654331, '0007654331-26-000001', '10-K', 'dei:EntityPublicFloat', 500000000, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    -- two values in one 10-K: the earliest counts (3M)
    (7654332, '0007654332-26-000001', '10-K', 'dei:EntityPublicFloat', 800000000, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    (7654332, '0007654332-26-000001', '10-K', 'dei:EntityPublicFloat', 600000000, '2026-01-30', [], '2026-02-02 21:00:00.000', 2025),
    -- per share class only: the sum at the earliest date (Fox, Under Armour)
    (7654333, '0007654333-26-000001', '10-K', 'dei:EntityPublicFloat', 400000000, '2025-06-30', [('us-gaap:StatementClassOfStockAxis', 'us-gaap:CommonClassAMember')], '2026-02-02 21:00:00.000', 2025),
    (7654333, '0007654333-26-000001', '10-K', 'dei:EntityPublicFloat', 350000000, '2025-06-30', [('us-gaap:StatementClassOfStockAxis', 'us-gaap:CommonClassBMember')], '2026-02-02 21:00:00.000', 2025),
    (7654333, '0007654333-26-000001', '10-K', 'dei:EntityPublicFloat', 100000000, '2026-01-30', [('us-gaap:StatementClassOfStockAxis', 'us-gaap:CommonClassAMember')], '2026-02-02 21:00:00.000', 2025),
    -- a total of 0 beside per-class values: their sum counts
    (7654334, '0007654334-26-000001', '10-K', 'dei:EntityPublicFloat', 0, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    (7654334, '0007654334-26-000001', '10-K', 'dei:EntityPublicFloat', 500000000, '2025-06-30', [('us-gaap:StatementClassOfStockAxis', 'us-gaap:CommonClassAMember')], '2026-02-02 21:00:00.000', 2025),
    (7654334, '0007654334-26-000001', '10-K', 'dei:EntityPublicFloat', 300000000, '2025-06-30', [('us-gaap:StatementClassOfStockAxis', 'us-gaap:CommonClassBMember')], '2026-02-02 21:00:00.000', 2025),
    -- 0 in a spin-off's first year: not a member
    (7654335, '0007654335-26-000001', '10-K', 'dei:EntityPublicFloat', 0, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    -- a 10-K/A that crosses USD 700 M, then a later 10-K/A without a float (a Part III amendment)
    (7654336, '0007654336-26-000001', '10-K', 'dei:EntityPublicFloat', 650000000, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    (7654336, '0007654336-26-000002', '10-K/A', 'dei:EntityPublicFloat', 720000000, '2025-06-30', [], '2026-04-01 20:00:00.000', 2025),
    (7654336, '0007654336-26-000003', '10-K/A', 'us-gaap:Revenues', 5000000000, '2025-12-31', [], '2026-04-30 20:00:00.000', 2025),
    -- a combined 10-K after the labelling (4c2a): each registrant its own float (Alphabet and Google 2015)
    (7654337, '0007654337-26-000001', '10-K', 'dei:EntityPublicFloat', 0, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    (7654338, '0007654337-26-000001', '10-K', 'dei:EntityPublicFloat', 311000000000, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    -- two 10-Ks stating one fiscal year (Honeywell, the owner's choice A of 2026-12-06): the later counts for it
    (7654339, '0007654339-25-000001', '10-K', 'dei:EntityPublicFloat', 900000000, '2024-06-28', [], '2025-02-03 21:00:00.000', 2024),
    (7654339, '0007654339-26-000001', '10-K', 'dei:EntityPublicFloat', 1500000000, '2025-06-30', [], '2026-02-02 21:00:00.000', 2024),
    -- a 10-Q's float never counts
    (7654340, '0007654340-26-000001', '10-K', 'dei:EntityPublicFloat', 500000000, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    (7654340, '0007654340-26-000002', '10-Q', 'dei:EntityPublicFloat', 900000000, '2026-03-31', [], '2026-04-30 20:00:00.000', 2026),
    -- another member's float (a joint venture) neither adds nor moves the date
    (7654341, '0007654341-26-000001', '10-K', 'dei:EntityPublicFloat', 2000000000, '2025-03-31', [('dei:LegalEntityAxis', 'q:JointVentureMember')], '2026-02-02 21:00:00.000', 2025),
    (7654341, '0007654341-26-000001', '10-K', 'dei:EntityPublicFloat', 650000000, '2025-06-30', [], '2026-02-02 21:00:00.000', 2025),
    -- two amendments accepted the same millisecond: the later accession number
    (7654342, '0007654342-26-000002', '10-K/A', 'dei:EntityPublicFloat', 760000000, '2025-06-30', [], '2026-03-02 21:00:00.000', 2025),
    (7654342, '0007654342-26-000003', '10-K/A', 'dei:EntityPublicFloat', 640000000, '2025-06-30', [], '2026-03-02 21:00:00.000', 2025)
);
