"""The price store kept apart (docs/architecture/prices.md, decision 2; ADR-0013 note of
2026-12-30): no migration of the backed-up databases ever names it, so no view or copy there can
carry a price into a backup, and the backup copies only the two backed-up databases."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLICKHOUSE = ROOT / "deploy" / "compose" / "stack" / "clickhouse"


def test_no_main_migration_names_the_price_store() -> None:
    # The review of PR 2's finding 8: data_owner may read prices and write research, so a main
    # migration could copy prices into a table that is backed up
    named = [
        f.name
        for f in sorted((CLICKHOUSE / "migrations").glob("*.sql"))
        if re.search(r"\bprices\s*\.", f.read_text(encoding="utf-8"), re.IGNORECASE)
    ]
    assert named == []


# What a statement creates or changes, and in which database; CREATE OR REPLACE included (PR 4a's
# views), which the first form of this pattern did not see, and the other ways of changing a table
TOUCHES = re.compile(
    r"\b(?:CREATE(?:\s+OR\s+REPLACE)?|ALTER|DROP|INSERT\s+INTO|TRUNCATE|RENAME|EXCHANGE|DELETE\s+FROM)"
    r"\s+(?:TEMPORARY\s+)?(?:TABLE|(?:MATERIALIZED\s+)?VIEW|DATABASE|DICTIONARY|TABLES)?\s*"
    r"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)\.",
    re.IGNORECASE,
)
# The only statements a price migration may hold (the security review of PR 4a): a price table, or a
# view in the price store with the caller's rights; never a materialized view and never a TO clause,
# which would copy prices into a backed-up table whatever database names the view
ALLOWED = re.compile(
    r"(?:CREATE TABLE IF NOT EXISTS prices\.[a-z_]+ \("
    r"|CREATE OR REPLACE VIEW prices\.[a-z_]+ SQL SECURITY INVOKER AS )",
    re.IGNORECASE,
)
FORBIDDEN = re.compile(r"\bMATERIALIZED\b|\bTO\s+[A-Za-z_][A-Za-z0-9_]*\s*\.", re.IGNORECASE)


def _statements(file: Path) -> list[str]:
    text = re.sub(r"--[^\n]*", "", file.read_text(encoding="utf-8"))
    return [" ".join(s.split()) for s in text.split(";") if s.strip()]


def test_every_price_migration_statement_is_a_price_table_or_an_invoker_view() -> None:
    files = sorted((CLICKHOUSE / "migrations-prices").glob("*.sql"))
    assert files
    for file in files:
        for statement in _statements(file):
            assert ALLOWED.match(statement), f"{file.name}: {statement[:80]}"
            assert not FORBIDDEN.search(statement), f"{file.name}: {statement[:80]}"


def test_the_allowlist_refuses_what_could_copy_prices_out() -> None:
    for statement in [
        "CREATE MATERIALIZED VIEW prices.mv TO research.t AS SELECT * FROM prices.daily",
        "CREATE OR REPLACE VIEW prices.v AS SELECT 1",  # definer's rights
        "CREATE OR REPLACE VIEW research.v SQL SECURITY INVOKER AS SELECT 1",
        "INSERT INTO research.facts SELECT * FROM prices.daily",
        "RENAME TABLE prices.daily TO research.daily",
    ]:
        assert not ALLOWED.match(statement) or FORBIDDEN.search(statement), statement


def test_every_price_migration_stays_in_the_price_store() -> None:
    # A price view may read research (the facts, the house mapping), never create or change there
    for file in sorted((CLICKHOUSE / "migrations-prices").glob("*.sql")):
        text = re.sub(r"--[^\n]*", "", file.read_text(encoding="utf-8"))
        for target in TOUCHES.findall(text):
            assert target == "prices", f"{file.name} touches {target}"


def test_the_pattern_sees_every_form_of_a_change() -> None:
    for statement in [
        "CREATE TABLE IF NOT EXISTS research.x (a UInt8)",
        "CREATE OR REPLACE VIEW research.x AS SELECT 1",
        "create or replace view meta.x as select 1",
        "ALTER TABLE research.facts DELETE WHERE 1",
        "DROP VIEW IF EXISTS research.x",
        "INSERT INTO meta.x SELECT 1",
        "CREATE MATERIALIZED VIEW research.mv AS SELECT 1",
        "TRUNCATE TABLE research.facts",
        "RENAME TABLE research.a TO research.b",
        "EXCHANGE TABLES meta.a AND meta.b",
        "DELETE FROM research.facts WHERE 1",
        "CREATE DICTIONARY research.d (a UInt8) PRIMARY KEY a",
    ]:
        assert TOUCHES.findall(statement) in (["research"], ["meta"]), statement
    # Reading another database is not a change
    assert TOUCHES.findall("CREATE OR REPLACE VIEW prices.v AS SELECT * FROM research.facts") == [
        "prices"
    ]


def test_the_backup_copies_research_and_meta_only() -> None:
    backup = (ROOT / "deploy" / "backup" / "backup.sh").read_text(encoding="utf-8")
    # The statements the job sends (`-q "BACKUP ..."`), not its comments
    statements = re.findall(r'-q "(BACKUP DATABASE [^"]*)"', backup)
    assert statements, "no BACKUP statement found"
    for statement in statements:
        assert "prices" not in statement
        assert re.match(r"BACKUP DATABASE research, DATABASE meta TO ", statement), statement


def test_the_migration_owner_has_no_backup_right_on_the_price_store() -> None:
    users = (CLICKHOUSE / "users.xml").read_text(encoding="utf-8")
    grants = re.findall(r"<query>(GRANT [^<]*ON prices\.[^<]*)</query>", users)
    assert grants, "no grant on prices"
    assert all("BACKUP" not in g for g in grants), grants
