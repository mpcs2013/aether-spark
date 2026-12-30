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


def test_every_price_migration_stays_in_the_price_store() -> None:
    for file in sorted((CLICKHOUSE / "migrations-prices").glob("*.sql")):
        text = re.sub(r"--[^\n]*", "", file.read_text(encoding="utf-8"))
        for target in re.findall(
            r"\b(?:CREATE|ALTER|DROP|INSERT\s+INTO)\s+(?:TABLE|VIEW|DATABASE)?\s*(?:IF\s+(?:NOT\s+)?EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)\.",
            text,
            re.IGNORECASE,
        ):
            assert target == "prices", f"{file.name} touches {target}"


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
