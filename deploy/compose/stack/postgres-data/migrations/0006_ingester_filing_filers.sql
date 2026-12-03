-- The companies that filed a filing, as the SEC's header lists them (docs/architecture/data-plane.md,
-- 4c; owner, 2026-12-03): one row per <FILER> block, a combined filing's co-registrants included,
-- also those outside the universe (so no foreign key to ref.issuers). The pipeline attributes a
-- fact only to one of these (job contract version 2). The ingester writes them with each new filing;
-- the filings stored before are filled once by `just filers-backfill`.
-- EF Core's migration 20261203104051_FilingFilers of src/dotnet/AetherSpark.Ingester, generated,
-- never edited:
--   dotnet ef migrations script FilingCompanies FilingFilers --project src/dotnet/AetherSpark.Ingester --no-transactions
-- (migrate.sh runs the file in one transaction). Rights come from 0001's defaults for ref: the
-- ingester reads and writes rows, the pipeline has none.
CREATE TABLE ref.filing_filers (
    accession_no text NOT NULL,
    cik bigint NOT NULL,
    CONSTRAINT "PK_filing_filers" PRIMARY KEY (accession_no, cik),
    CONSTRAINT ck_filing_filers_cik CHECK (cik BETWEEN 1 AND 9999999999),
    CONSTRAINT "FK_filing_filers_filings_accession_no" FOREIGN KEY (accession_no) REFERENCES ref.filings (accession_no) ON DELETE RESTRICT
);

CREATE INDEX "IX_filing_filers_cik" ON ref.filing_filers (cik);

INSERT INTO meta.ef_migrations ("MigrationId", "ProductVersion")
VALUES ('20261203104051_FilingFilers', '10.0.15');
