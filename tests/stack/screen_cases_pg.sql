-- The screener (WP4b.2): the made-up companies of screen_cases.sql in the data Postgres, and their
-- tickers. Inserted and removed by tests/stack/run.sh as the owner. 7654395's name is filer text
-- that must reach the report escaped (markup and an escape character); 7654396 has no facts.
insert into ref.issuers (cik, name, first_seen_at, updated_at)
select cik, name, now(), now()
  from (values (7654390, 'Screen Grower Co'), (7654391, 'Screen Shrinker Co'),
               (7654392, 'Screen Restated Co'), (7654393, 'Screen Negative Equity Co'),
               (7654394, 'Screen Second Items Co'),
               (7654395, E'<script>alert(1)</script>\x1b[31m Co'),
               (7654396, 'Screen No Facts Co'), (7654398, 'Screen Flagged Co'),
               (7654400, 'Screen Bank Co'), (7654401, 'Screen Insurer Co'),
               (7654402, 'Screen Partners LP'), (7654403, 'Screen Gross Debt Co'),
               (7654404, 'Screen Total Debt Co'), (7654405, 'Screen Debt And Leases Co')) as c (cik, name);
insert into ref.tickers (cik, symbol, exchange, valid_from, valid_to) values
    (7654390, 'SCRG', 'Nasdaq', '2026-11-21', null),
    (7654392, 'SCRR', 'NYSE', '2026-11-21', null),
    (7654392, 'SCRX', 'NYSE', '2026-11-21', '2026-12-01');
