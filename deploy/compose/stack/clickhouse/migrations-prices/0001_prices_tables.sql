-- The price store's tables (docs/architecture/prices.md, decisions 2 and 4, section 2; ADR-0007 note
-- of 2026-12-30). The database `prices` has its own migrations (this folder) and its own log
-- (prices.migrations, made by migrate.sh), so it is created again at the next start after a restore
-- or a purge; it is never in a backup (the backup copies research and meta only, and the migration
-- owner has no BACKUP right on prices). Plain MergeTree, append-only: a row the provider changes is
-- stored again with its batch's fetch time, which orders versions only and is never a point-in-time
-- key. Each batch's rows are inserted in parts (batch_part) small enough to be one block each, so a
-- part is written whole or not at all and a batch run again adds only its missing parts.
-- The pipeline gets INSERT and SELECT on these three tables only (users.xml).

-- The provider's ticker list (TICKERS, rows of its SEP table): one row per security (permaticker)
-- and version. cik and sic_provider are 0 when the provider states none
CREATE TABLE IF NOT EXISTS prices.securities (
    source LowCardinality(String),
    security_id String,
    ticker String,
    name String,
    category String,
    is_delisted Bool,
    cik UInt32,
    sic_provider UInt16,
    first_price_date Nullable(Date),
    last_price_date Nullable(Date),
    last_updated Date,
    fetched_at DateTime64(3, 'UTC'),
    batch_id String,
    batch_part UInt32
) ENGINE = MergeTree
ORDER BY (source, security_id, fetched_at);

-- Daily prices (SEP): close_as_traded (closeunadj) is the only close a value uses (decision 4); the
-- provider's adjusted closes and its split-adjusted volume are kept, under names that say so, for
-- the proof of concept's comparison only
CREATE TABLE IF NOT EXISTS prices.daily (
    source LowCardinality(String),
    security_id String,
    trade_date Date,
    close_as_traded Decimal(38, 6),
    close_split_adjusted Decimal(38, 6),
    close_total_adjusted Decimal(38, 6),
    volume_split_adjusted Decimal(38, 6),
    last_updated Date,
    fetched_at DateTime64(3, 'UTC'),
    batch_id String,
    batch_part UInt32
) ENGINE = MergeTree
ORDER BY (source, security_id, trade_date, fetched_at);

-- Corporate actions (ACTIONS), as given: the date's meaning depends on the action (prices.md,
-- Facts); value is a split's shares after per share before, a dividend's amount, or empty. The
-- provider's table has no last-updated column
CREATE TABLE IF NOT EXISTS prices.actions (
    source LowCardinality(String),
    security_id String,
    action_date Date,
    action LowCardinality(String),
    value Nullable(Decimal(38, 6)),
    contra_ticker String,
    fetched_at DateTime64(3, 'UTC'),
    batch_id String,
    batch_part UInt32
) ENGINE = MergeTree
ORDER BY (source, security_id, action_date, action, fetched_at);
