"""research.company_anomalies_as_of (ClickHouse migration 0005, research-brief.md) is 0004's
research.anomalies_as_of with the company chosen first. Its rules must never drift from 0004's: a
change to a rule is a new migration for both, so here the two texts below their CREATE lines must be
equal, except 0005's one line marked "the company"."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "deploy" / "compose" / "stack" / "clickhouse" / "migrations"
ALL = MIGRATIONS / "0004_anomalies_as_of.sql"
ONE = MIGRATIONS / "0005_company_anomalies_as_of.sql"
CREATE = "CREATE VIEW IF NOT EXISTS research.{} SQL SECURITY INVOKER AS"


def _body(path: Path) -> tuple[str, list[str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    create = [i for i, line in enumerate(lines) if line.startswith("CREATE VIEW")]
    assert len(create) == 1, f"{path.name}: one CREATE VIEW line"
    return lines[create[0]], lines[create[0] + 1 :]


def test_the_company_view_is_the_whole_view_with_one_filter() -> None:
    create_all, body_all = _body(ALL)
    create_one, body_one = _body(ONE)
    assert create_all == CREATE.format("anomalies_as_of")
    assert create_one == CREATE.format("company_anomalies_as_of")
    marked = [line for line in body_one if "-- the company" in line]
    assert marked == ["          AND cik = {cik:UInt32} -- the company"]
    assert [line for line in body_one if "-- the company" not in line] == body_all


def test_the_filter_is_in_the_one_selection_every_rule_reads() -> None:
    # Every rule reads `known` (directly or through filings, contexts and balances); research.facts
    # is read in exactly one place, so the company filter there reaches every rule
    _, body = _body(ONE)
    text = "\n".join(body)
    assert len(re.findall(r"\bFROM research\.facts\b", text)) == 1
    known = text.split("filings AS (")[0]
    assert "FROM research.facts" in known and "-- the company" in known
