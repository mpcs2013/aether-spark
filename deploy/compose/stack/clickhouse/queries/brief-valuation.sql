-- The brief's valuation (docs/architecture/prices.md, section 4; WP4b.3 PR 4a): for one company and
-- one moment, the close as traded and its day, the shares with their filing and split factor,
-- market value, P/E and P/S, each with its source or the reason it is not computed. The rules are
-- prices.valuation_as_of's (migrations-prices 0002); this file only words them. It holds the
-- provider's licensed data (a close, and a ratio beside what it was computed from), so its output is
-- the owner's only (prices.md, decision 7). Run by deploy/compose/stack/brief.sh, not in --tsv.
-- Parameters: {cik:UInt32}, {as_of:DateTime64(3, 'UTC')}. One line per value, tab-separated: label,
-- value, source (or the reason it is not computed). Strings from the provider (ticker, batch id) are
-- checked by the loader and cut and cleaned here; an accession number or form only in its exact shape.
WITH
    x -> concat(if(x < 0, '-', ''),
                reverse(arrayStringConcat(arrayMap(i -> substring(reverse(splitByChar('.', toString(abs(x)))[1]), i, 3),
                                                   range(1, length(splitByChar('.', toString(abs(x)))[1]) + 1, 3)), ',')),
                if(length(splitByChar('.', toString(abs(x)))) > 1, concat('.', splitByChar('.', toString(abs(x)))[2]), '')) AS grouped,
    s -> replaceRegexpAll(substringUTF8(toValidUTF8(s), 1, 40), '[^ -~]', '?') AS cleaned,
    (form, accession, known_at) -> concat(if(form IN ('10-K', '10-Q', '10-K/A', '10-Q/A'), form, '?'), ' ',
                                          if(match(accession, '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'), accession, '?'),
                                          ', accepted ', formatDateTime(known_at, '%Y-%m-%d %H:%i:%S', 'UTC'), ' UTC') AS filing,
    v AS (SELECT * FROM prices.valuation_as_of(as_of = {as_of:DateTime64(3, 'UTC')}, issuers = [{cik:UInt32}]))
SELECT label, value, source FROM (
    -- One class's close would read as the company's, so with several classes none is shown
    SELECT 1 AS n, 'close' AS label,
           if(close_date = toDate(0) OR value_reason = 'not computed: several share classes', '',
              concat(toString(close_as_traded), ' USD')) AS value,
           multiIf(close_date = toDate(0), 'no price for this company',
                   value_reason = 'not computed: several share classes', 'not shown: several share classes',
                   concat('as traded on ', toString(close_date), ' (', cleaned(ticker), '; Sharadar, batch ',
                          cleaned(close_batch), ')')) AS source
    FROM v
    UNION ALL
    -- With several classes the count is stated by class, and none is the company's
    SELECT 2, 'shares',
           if(shares_accession = '' OR value_reason = 'not computed: several share classes', '',
              grouped(if(value_reason = '', shares_at_close, shares))),
           multiIf(shares_accession = '', 'no share count on a cover page',
                   value_reason = 'not computed: several share classes',
                   concat('not shown: several share classes (the cover page of ',
                          filing(shares_form, shares_accession, shares_known_at), ')'),
                   concat('stated at ', toString(shares_date), ' on the cover page of ',
                          filing(shares_form, shares_accession, shares_known_at),
                          if(value_reason = '' AND split_factor != 1,
                             concat('; times ', toString(split_factor), ' for the splits between that date and the close'), '')))
    FROM v
    UNION ALL
    SELECT 3, 'market value',
           if(value_reason = '', concat(grouped(roundBankers(market_value, 0)), ' USD'), ''),
           if(value_reason = '', 'shares times the close', value_reason)
    FROM v
    UNION ALL
    SELECT 4, 'P/E',
           if(pe_reason = '', toDecimalString(pe, 2), ''),
           if(pe_reason = '',
              concat('market value / net income of the FY ending ', toString(fiscal_year_end), ' (',
                     replaceOne(net_income_item, 'us-gaap:', ''), if(net_income_note = '', '', concat(' [', net_income_note, ']')),
                     ', ', grouped(net_income), ' USD, ', filing(net_income_form, net_income_accession, net_income_known_at), ')'),
              pe_reason)
    FROM v
    UNION ALL
    SELECT 5, 'P/S',
           if(ps_reason = '', toDecimalString(ps, 2), ''),
           if(ps_reason = '',
              concat('market value / revenue of the FY ending ', toString(fiscal_year_end), ' (',
                     replaceOne(revenue_item, 'us-gaap:', ''), if(revenue_note = '', '', concat(' [', revenue_note, ']')),
                     ', ', grouped(revenue), ' USD, ', filing(revenue_form, revenue_accession, revenue_known_at), ')'),
              ps_reason)
    FROM v
)
ORDER BY n
