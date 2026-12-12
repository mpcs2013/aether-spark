"""tests/stack/pipeline_jobs.py's SQL records every test filing's filers, as the ingester records
every filing's from its header (4c1): the contract's filers, or the company alone for a version-1
contract. On 2026-12-12 (PR #206) the stack test's consistency check (D9c) found no filers for any
test filing, because the generator wrote none, and only CI's stack tests noticed."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the generator writes symbolic links in its raw folder; CI runs this on Linux",
)


def _generator() -> ModuleType:
    path = ROOT / "tests" / "stack" / "pipeline_jobs.py"
    spec = importlib.util.spec_from_file_location("pipeline_jobs", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


def test_every_filing_has_its_contracts_filers(tmp_path: Path) -> None:
    sql = _generator().prepare(tmp_path / "raw")
    filings = set(re.findall(r"insert into ref\.filings values \('([0-9-]+)', (\d+),", sql))
    recorded: dict[str, set[int]] = {}
    filer_rows = r"insert into ref\.filing_filers values \('([0-9-]+)', (\d+)\);"
    for acc, cik in re.findall(filer_rows, sql):
        recorded.setdefault(acc, set()).add(int(cik))
    contracts = {
        c["accession_no"]: c for c in (json.loads(j) for j in re.findall(r"\$j\$(.*?)\$j\$", sql))
    }
    assert filings, "no filing generated"
    for acc, cik in filings:
        contract = contracts[acc]
        want = {f["cik"] for f in contract.get("filers", [])} or {int(cik)}
        assert recorded.get(acc) == want, acc
