-- The price job's queue for the pipeline (docs/architecture/prices.md, section 1; the architect's
-- MUST 2 and the security review's SHOULD 5 of 2026-12-30): a schema and table of their own, as
-- each program has rights in its own schema only (egress.md, the matrix). One row per batch, with
-- the job contract (contracts/price-job.schema.json): the batch id, per file its table, name and
-- SHA-256, never a price.
--   price_job: adds a batch (its id and contract), nothing else: no read, no update, no other schema
--   pipeline:  reads the batches and updates only their status columns, as for the filings' jobs
-- This database is in every backup, which can never be deleted (ADR-0013, note of 2026-12-30), so a
-- reason is a fixed code with at most a file name, a line and a column, never a value from a file
-- (the security review's MUST 2); the check below refuses anything else.
CREATE SCHEMA price_ops AUTHORIZATION data_owner;

CREATE TABLE price_ops.job_runs (
    id bigint GENERATED ALWAYS AS IDENTITY,
    batch_id text NOT NULL,
    contract jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    reason text,
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    CONSTRAINT pk_price_job_runs PRIMARY KEY (id),
    CONSTRAINT uq_price_job_runs_batch UNIQUE (batch_id),
    CONSTRAINT ck_price_job_runs_batch CHECK (batch_id ~ '^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$'),
    -- The contract's own keys only, and small: it is in every backup too (the review of PR 2)
    CONSTRAINT ck_price_job_runs_contract CHECK (
        jsonb_typeof(contract) = 'object'
        AND contract - ARRAY['version', 'batch_id', 'source', 'fetched_at', 'files'] = '{}'::jsonb
        AND octet_length(contract::text) <= 4096
    ),
    CONSTRAINT ck_price_job_runs_status CHECK (status IN ('queued', 'running', 'done', 'failed')),
    CONSTRAINT ck_price_job_runs_attempts CHECK (attempts >= 0),
    CONSTRAINT ck_price_job_runs_reason CHECK (
        reason IS NULL
        OR reason IN ('stuck', 'stuck twice', 'stopped', 'unavailable')
        -- The file part is a name of the contract's form only, so a number, a date or a ticker
        -- cannot pass as one (the review of PR 2)
        OR reason ~ '^(contract|file|size|hash|zip|header|ticker|date|value|action|ratio|text|cik|store)( [a-z0-9][a-z0-9-]{0,63}[.](csv|zip))?( line [0-9]{1,10})?( column [a-z]{1,20})?$'
        OR reason ~ '^loaded( (tickers|actions|stocks) [0-9]{1,10}){0,3}( other [0-9]{1,10})?( already [0-9]{1,6})?$'
    )
);

CREATE INDEX ix_price_job_runs_queue ON price_ops.job_runs (status, id);

GRANT USAGE ON SCHEMA price_ops TO price_job, pipeline;
GRANT INSERT (batch_id, contract) ON price_ops.job_runs TO price_job;
GRANT SELECT ON price_ops.job_runs TO pipeline;
GRANT UPDATE (status, reason, attempts, started_at, finished_at) ON price_ops.job_runs TO pipeline;
