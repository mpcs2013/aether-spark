-- The company's industry code, the SEC's four-digit SIC code from its submissions index
-- (docs/architecture/prices.md, decision 6; WP4b.3 PR 4b): the valuation's peers are the companies
-- with the same code. The ingester writes it with the company's name at each walk; a company walked
-- before this migration gets it at its next walk. Four digits or none (the check), so nothing else
-- from the index reaches a peer group.
-- EF Core's migration 20270102113230_IssuersSic of src/dotnet/AetherSpark.Ingester, generated,
-- never edited:
--   dotnet ef migrations script FilingFilers IssuersSic --project src/dotnet/AetherSpark.Ingester --no-transactions
-- (migrate.sh runs the file in one transaction). Rights are the table's, from 0001's defaults for
-- ref; a new column needs none of its own.
ALTER TABLE ref.issuers ADD sic text;

ALTER TABLE ref.issuers ADD CONSTRAINT ck_issuers_sic CHECK (sic ~ '^[0-9]{4}$');

INSERT INTO meta.ef_migrations ("MigrationId", "ProductVersion")
VALUES ('20270102113230_IssuersSic', '10.0.16');
