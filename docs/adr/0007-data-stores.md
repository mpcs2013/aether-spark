# ADR-0007: Data stores — Postgres 18 + pgvector, ClickHouse; Redis optional
- **Status:** Accepted (with changes 1–3, Redis optional) · **Date:** 2026-10-03

## In plain words
| Store | Think of it as | Holds |
|---|---|---|
| **Postgres 18 + pgvector** | Well-organised filing cabinet | Issuers, filings, lineage, app state, Keycloak DB, LiteLLM usage, filing text chunks + embeddings |
| **ClickHouse** | Huge, very fast spreadsheet | Every reported number (XBRL facts), prices, derived factors |
| **Redis / Valkey** *(optional)* | Sticky-note board | Only if needed later: LiteLLM rate limits and cache |

## Decision
### 1. Embeddings sized to fit the memory budget
- Sizing estimate: text tier of ADR-0020 (~1,000 companies per year, FY2011+) × ~370 chunks per company-year ≈ **6–8 M chunks**.
- 1024-dim float32 ≈ 26 GB with HNSW index → does not fit Postgres's 10 GB budget (c4.md).
- **Store `halfvec(512)`** (half precision, embedding truncated to 512 dims) ≈ 8 GB incl. index.
- Verified on the Spark (P5b): retrieval recall on the golden question set vs. full-size embeddings. Fallbacks, in order: (a) embed only 10-K + footnotes at full size; (b) raise Postgres to 16 GB, taking 6 GB from headroom.

### 2. Point-in-time key = SEC acceptance timestamp
- Every fact carries `known_at` = EDGAR **acceptance datetime**, stored in UTC — not the filing date (filings accepted after 17:30 ET carry the next business day's filing date).
- Every point-in-time query filters `known_at <= as_of`. Also kept: `period_end` (the period the number describes) and `accession_no`.

### 3. Restatements are never overwritten
- ClickHouse fact table: plain **`MergeTree`**, `ORDER BY (cik, concept, period_end, known_at)`, append-only.
- "Value as known on date D" = latest row with `known_at <= D` (e.g. `argMax(value, known_at)`).
- **Not** `ReplacingMergeTree` keyed on (cik, concept, period): it would silently merge a restatement into the original.
- Re-run duplicates are removed in the ingest staging step by `fact_hash` (includes `accession_no`), so re-ingest is idempotent (NFR-DQ-03).
- Reported values are `Decimal(38, s)` (ADR-0002 rule 4).

### 4. Redis optional
Nothing in the design requires it (Wolverine keeps durable state in Postgres). Added only when a concrete need appears (LiteLLM rate limiting/cache), as **Valkey** drop-in, consistent with Decisya ADR-0007.

*Note (2026-11-19, accepted 2026-11-19 with P4a's design, #112, [data-plane.md](../architecture/data-plane.md) section 2):* "latest row" in change 3 is per **full context**: `(cik, concept, unit, period_start, period_end, dimensions)`. Per `period_end` alone, a 10-Q's three-month and year-to-date values, two units or two segments would replace each other. The table's sort key is unchanged.

*Note (2026-12-03, the owner's choice; [data-plane.md](../architecture/data-plane.md), 4c):* "append-only" protects versions, not mistakes. A row whose **label** is wrong is removed, not kept beside its correction: the facts of the combined filings loaded before 4c (291 filings) carried the company they were stored under, or a dimension of it, rather than the company they describe. The removal is limited:
- whole filings only, named in a reviewed list and in data-plane.md with the date and count;
- only by the migration owner (`just reload`);
- only after the filing's stored files match their recorded SHA-256;
- the same files are then loaded again.
No value changes, a restatement is still never an overwrite, and no running program may delete. Any other use needs a new dated note.

*Note (2026-12-30, accepted 2026-12-30 with WP4b.3's design, [prices.md](../architecture/prices.md), decision 2):* licensed prices, corporate actions and the provider's security list live in a ClickHouse database of their own, **`prices`**, with every view that reads them; append-only like the facts, each row with the time it was fetched. A price's point-in-time key is the end of its trading day in New York, an action's the end of its date; the fetch time only orders versions. The facts stay in `research`. The database keeps its own migration log, so its empty tables and views come back at the next start after a restore or a deletion, and `meta.migrations` is untouched; no view in `research` or `meta` names a `prices` object. A separate database keeps the prices out of the backup (ADR-0013 note of the same date) and lets the owner delete them all at once when the licence ends: the migration owner may drop this database only (`just prices purge`, the only deletion besides 2026-12-03's).

### Migrations
EF Core 10 migrations (Postgres); versioned SQL scripts (ClickHouse).

## Consequences
- Good: all stores fit the 128 GB budget; backtests are free of filing-date look-ahead; full restatement history.
- Bad: truncated half-precision embeddings may lose some retrieval quality (measured, with fallbacks); append-only tables grow (small for this universe: tens of GB).

## Alternatives considered
Qdrant (better beyond ~50 M vectors; extra service and memory); DuckDB instead of ClickHouse (excellent embedded, weaker for concurrent service access); `ReplacingMergeTree` for facts (rejected, change 3).

## Revisit trigger
Recall test fails both fallbacks, or NFR-PERF-06 missed at target scale → evaluate Qdrant.
