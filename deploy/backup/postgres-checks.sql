-- The data Postgres's checks.tsv in each Spark snapshot (deploy/backup/backup.sh; backup-job.md,
-- "The snapshot's contents"; cutover.md, stage 2, decision 8). Run by backup.sh as backup_reader
-- right after the dump, the writers stopped, and again by the restore (PR 3b) after it, so that
-- both sides compare line by line. Every line: name, kind, number, value (tab-separated; backup.sh
-- sorts them). Read-only.
--   table:  per table, its rows and an order-free checksum of their text (md5 of the sorted md5s)
--   rights: the database's, each schema's, each relation's and column's, and the default
--           privileges, each list sorted, so that PUBLIC and every role show as they stand
--   row-security: how many tables have row-level security (backup.sh wants 0)
SELECT format(
    'SELECT %L, ''table'', count(*), coalesce(md5(string_agg(md5(x::text), '''' ORDER BY md5(x::text))), '''') FROM %I.%I AS x',
    n.nspname || '.' || c.relname, n.nspname, c.relname)
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\_%'
ORDER BY n.nspname, c.relname \gexec

SELECT 'database', 'rights', 0, coalesce((SELECT string_agg(a::text, ',' ORDER BY a::text) FROM unnest(datacl) AS a), '')
FROM pg_database WHERE datname = current_database();

SELECT 'schema ' || nspname, 'rights', 0, coalesce((SELECT string_agg(a::text, ',' ORDER BY a::text) FROM unnest(nspacl) AS a), '')
FROM pg_namespace
WHERE nspname <> 'information_schema' AND nspname NOT LIKE 'pg\_%';

SELECT 'relation ' || n.nspname || '.' || c.relname, 'rights', 0,
       coalesce((SELECT string_agg(a::text, ',' ORDER BY a::text) FROM unnest(c.relacl) AS a), '')
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f') AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\_%';

SELECT 'column ' || n.nspname || '.' || c.relname || '.' || t.attname, 'rights', 0,
       (SELECT string_agg(a::text, ',' ORDER BY a::text) FROM unnest(t.attacl) AS a)
FROM pg_attribute AS t
JOIN pg_class AS c ON c.oid = t.attrelid
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE t.attacl IS NOT NULL AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\_%';

SELECT 'default ' || pg_get_userbyid(d.defaclrole) || ' ' || coalesce(n.nspname, '*') || ' ' || d.defaclobjtype::text, 'rights', 0,
       (SELECT string_agg(a::text, ',' ORDER BY a::text) FROM unnest(d.defaclacl) AS a)
FROM pg_default_acl AS d
LEFT JOIN pg_namespace AS n ON n.oid = d.defaclnamespace;

SELECT 'row-security', 'tables', count(*), ''
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relrowsecurity AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\_%';
