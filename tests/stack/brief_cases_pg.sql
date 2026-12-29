-- The company brief (WP4b.1): the made-up companies of brief_cases.sql in the data Postgres, and
-- their tickers. Inserted and removed by tests/stack/run.sh as the owner. 7654381 has no row: a
-- company outside the universe with facts of its own. 7654379's name is filer text that must not
-- reach a terminal as it is (an escape, a carriage return, 10,000 characters).
insert into ref.issuers (cik, name, first_seen_at, updated_at)
select cik, name, now(), now()
  from (values (7654370, 'Brief Plain Co'), (7654371, 'Brief Fallbacks Co'),
               (7654372, 'Brief Restated Co'), (7654373, 'Brief Weeks Co'),
               (7654374, 'Brief Year Change Co'), (7654375, 'Brief Footnote Co'),
               (7654376, 'Brief Negative Co'), (7654377, 'Brief Form Period Co'),
               (7654378, 'Brief Euro Co'), (7654382, 'Brief Insurer Co'),
               (7654379, E'Hostile\x1b[31m Corp\r' || repeat('C', 10000))) as c (cik, name);
-- BRFA: one company on two exchanges (one candidate); BRFB: ended, so no company has it today;
-- BRFC: open for two companies (refused, naming both)
insert into ref.tickers (cik, symbol, exchange, valid_from, valid_to) values
    (7654370, 'BRFA', 'Nasdaq', '2026-11-21', null),
    (7654370, 'BRFA', 'NYSE', '2026-11-21', null),
    (7654371, 'BRFB', 'Nasdaq', '2026-11-21', '2026-12-01'),
    (7654372, 'BRFC', 'Nasdaq', '2026-11-21', null),
    (7654373, 'BRFC', 'NYSE', '2026-11-21', null);
