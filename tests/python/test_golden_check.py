"""tests/python/golden_check.py's own parts (data-plane.md, 5c; test D7): the comparison is exact
(decimals as values, dimensions in any order) and names every missing and extra row; a case without
its expected files fails with counts only; the contract it builds is one the pipeline reads; the
taxonomy folder is checked against the closure first. The run through the pipeline itself is the
check (`just golden`); here worker.process is a stand-in (Linux only, as jobfiles.py)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from aetherspark_common.contracts.filing_job import FilingJob

ROOT = Path(__file__).resolve().parent


def _check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("golden_check", ROOT / "golden_check.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _check()

ROW: dict[str, Any] = {
    "cik": 29915,
    "accession_no": "0001751788-26-000018",
    "form": "10-K",
    "concept": "us-gaap:Revenues",
    "unit": "iso4217:USD",
    "value": "1500000000.000000",
    "decimals": -6,
    "period_start": "2025-01-01",
    "period_end": "2025-12-31",
    "dimensions": [
        {"axis": "us-gaap:StatementBusinessSegmentsAxis", "member": "dow:PackagingMember"},
        {"axis": "srt:ProductOrServiceAxis", "member": "dow:PlasticsMember"},
    ],
    "known_at": "2026-02-03 12:53:43.000",
    "filed_date": "2026-02-03",
    "fiscal_year": 2025,
    "fiscal_period": "FY",
    "fact_hash": "0" * 64,
}
CSV_ROW = (
    "29915,us-gaap:Revenues,iso4217:USD,1500000000,-6,2025-01-01,2025-12-31,"
    "srt:ProductOrServiceAxis=dow:PlasticsMember;"
    "us-gaap:StatementBusinessSegmentsAxis=dow:PackagingMember,2025,FY"
)
KEPT: dict[str, Any] = {
    "rule": "inconsistent-duplicates",
    "cik": 29915,
    "concept": "us-gaap:Assets",
    "unit": "iso4217:USD",
    "period_start": None,
    "period_end": "2025-12-31",
    "dimensions": [],
    "facts": [{"value": "12.500000", "decimals": 2}, {"value": "12.4", "decimals": None}],
    "more_values": 0,
    "anomaly_hash": "1" * 64,
}
KEPT_CSV_ROW = (
    "inconsistent-duplicates,29915,us-gaap:Assets,iso4217:USD,,2025-12-31,,12.4@INF|12.5@2,0"
)
SOURCE: dict[str, Any] = {
    "accession_no": "0001751788-26-000018",
    "cik": 29915,
    "form": "10-K",
    "known_at": "2026-02-03T12:53:43Z",
    "filed_date": "2026-02-03",
    "filers": [1751788, 29915],
    "source_files": [
        {"name": "dow-20251231.htm", "kind": "primary", "size": 9, "sha256": "a" * 64},
        {"name": "dow-20251231_htm.xml", "kind": "instance", "size": 9, "sha256": "b" * 64},
        {"name": "dow-20251231.xsd", "kind": "schema", "size": 9, "sha256": "c" * 64},
    ],
    "excerpt_files": [],
}


def _write(path: Path, columns: tuple[str, ...], lines: str) -> None:
    """An expected file: its header, then each line with the table it was checked against."""
    body = "".join(f"{line},table 1 line 1\n" for line in lines.splitlines() if line)
    header = ",".join((*columns, check.CHECKED))
    path.write_text(f"{header}\n{body}", encoding="utf-8", newline="")


def _case(tmp_path: Path, facts: str | None, kept: str | None) -> Path:
    case = tmp_path / "c01-test"
    case.mkdir()
    if facts is not None:
        _write(case / check.FACTS_FILE, check.FACT_COLUMNS, facts)
    if kept is not None:
        _write(case / check.KEPT_OUT_FILE, check.KEPT_OUT_COLUMNS, kept)
    return case


@pytest.mark.parametrize(
    ("written", "compared"),
    [
        ("1500000000.000000", "1500000000"),
        ("1.5E+9", "1500000000"),
        ("-0.250", "-0.25"),
        ("0.000000", "0"),
        ("-0", "0"),
        ("12", "12"),
    ],
)
def test_values_are_compared_as_exact_decimals(written: str, compared: str) -> None:
    assert check.number(written) == compared


@pytest.mark.parametrize("written", ["abc", "NaN", "Infinity", ""])
def test_a_value_that_is_no_number_never_equals_one(written: str) -> None:
    assert check.number(written).startswith("not a number")


def test_a_row_and_its_csv_line_compare_equal_whatever_the_dimension_order(
    tmp_path: Path,
) -> None:
    case = _case(tmp_path, CSV_ROW + "\n", KEPT_CSV_ROW + "\n")
    assert check.compare(case, [ROW], [KEPT]) == []


def test_every_missing_and_extra_row_is_named(tmp_path: Path) -> None:
    other = CSV_ROW.replace("1500000000", "1500000001")
    case = _case(tmp_path, f"{CSV_ROW}\n{other}\n", "")
    problems = check.compare(case, [ROW, ROW], [KEPT])
    assert len(problems) == 3
    assert problems[0].startswith(f"{check.FACTS_FILE}: missing 29915,us-gaap:Revenues")
    assert "1500000001" in problems[0]
    # The same row twice is a duplicate the expected file does not have
    assert problems[1].startswith(f"{check.FACTS_FILE}: extra 29915,us-gaap:Revenues")
    assert problems[2].startswith(f"{check.KEPT_OUT_FILE}: extra inconsistent-duplicates")


def test_another_decimals_or_fiscal_period_is_a_difference(tmp_path: Path) -> None:
    case = _case(tmp_path, CSV_ROW + "\n", "")
    for change in ({"decimals": -3}, {"decimals": None}, {"fiscal_period": "Q4"}):
        assert len(check.compare(case, [{**ROW, **change}], [])) == 2


def test_a_case_without_expected_files_fails_with_counts_only(tmp_path: Path) -> None:
    case = _case(tmp_path, None, None)
    problems = check.compare(case, [ROW], [KEPT])
    assert problems == [f"no {check.FACTS_FILE} yet", f"no {check.KEPT_OUT_FILE} yet"]
    assert not any("Revenues" in p for p in problems)


def test_wrong_columns_are_a_problem_not_a_crash(tmp_path: Path) -> None:
    case = _case(tmp_path, None, "")
    (case / check.FACTS_FILE).write_text("cik,concept\n1,x\n", encoding="utf-8")
    problems = check.compare(case, [], [])
    columns = ",".join((*check.FACT_COLUMNS, check.CHECKED))
    assert problems == [f"{check.FACTS_FILE}: the columns must be {columns}"]


def test_a_row_without_its_check_is_a_problem(tmp_path: Path) -> None:
    case = _case(tmp_path, CSV_ROW + "\n", "")
    text = (case / check.FACTS_FILE).read_text(encoding="utf-8")
    (case / check.FACTS_FILE).write_text(text.replace(",table 1 line 1", ", "), encoding="utf-8")
    assert check.compare(case, [ROW], []) == [
        f"{check.FACTS_FILE}: line 2 names no checked_against"
    ]


def test_the_contract_is_one_the_pipeline_reads() -> None:
    excerpt = [{"name": "dow-20251231_htm.xml", "size": 5, "sha256": "d" * 64}]
    job = FilingJob.model_validate(check.contract(SOURCE, excerpt))
    assert [(f.name, f.kind, f.size) for f in job.files] == [
        ("dow-20251231_htm.xml", "instance", 5)
    ]
    assert [f.cik for f in job.filers] == [1751788, 29915]
    assert job.version == 2


def test_shown_lines_are_printable_and_short() -> None:
    line = "x" + chr(0x1B) + "[2J" + chr(0x202E) + "y" * 400
    assert check.shown(line).startswith("x?[2J?y")
    assert len(check.shown(line)) == check.MAX_SHOWN


def _closure(tmp_path: Path, files: dict[str, bytes]) -> tuple[Path, Path]:
    store = tmp_path / "taxonomies"
    lines = ["# a closure"]
    for url, data in files.items():
        scheme, rest = url.split("://", 1)
        path = store / scheme / rest
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        lines.append(f"{url}\tfamily\t{len(data)}\t{hashlib.sha256(data).hexdigest()}")
    closure = tmp_path / "closure.txt"
    closure.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return closure, store


DEI = "https://xbrl.sec.gov/dei/2025/dei-2025.xsd"
GAAP = "https://xbrl.fasb.org/us-gaap/2025/elts/us-gaap-2025.xsd"


def test_a_taxonomy_folder_as_the_closure_passes(tmp_path: Path) -> None:
    closure, store = _closure(tmp_path, {DEI: b"<dei/>", GAAP: b"<gaap/>"})
    assert check.taxonomy_problems(closure, store) == []


@pytest.mark.parametrize("change", ["changed", "missing", "no-closure", "not-a-host"])
def test_a_taxonomy_folder_unlike_the_closure_is_named(tmp_path: Path, change: str) -> None:
    closure, store = _closure(tmp_path, {DEI: b"<dei/>", GAAP: b"<gaap/>"})
    gaap = store / "https" / "xbrl.fasb.org" / "us-gaap" / "2025" / "elts" / "us-gaap-2025.xsd"
    if change == "changed":
        gaap.write_bytes(b"<gaap />")
    if change == "missing":
        gaap.unlink()
    if change == "no-closure":
        closure.unlink()
    if change == "not-a-host":
        with closure.open("a", encoding="utf-8") as handle:
            handle.write(f"https://example.com/x.xsd\tx\t1\t{'0' * 64}\n")
    problems = check.taxonomy_problems(closure, store)
    assert len(problems) == 1
    assert {
        "changed": "us-gaap-2025.xsd: not the closure's",
        "missing": "not a regular file",
        "no-closure": "no closure.txt",
        "not-a-host": "not a taxonomy host",
    }[change] in problems[0]


linux_only = pytest.mark.skipif(sys.platform == "win32", reason="jobfiles.py needs Linux")


def _golden(tmp_path: Path) -> Path:
    golden = tmp_path / "golden"
    case = golden / "c01-test"
    case.mkdir(parents=True)
    data = b"<xbrl/>"
    excerpt = [
        {
            "name": "dow-20251231_htm.xml",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    ]
    (case / "dow-20251231_htm.xml").write_bytes(data)
    (case / "SOURCE.json").write_text(
        json.dumps({**SOURCE, "excerpt_files": excerpt}), encoding="utf-8"
    )
    (golden / "taxonomy").mkdir()
    (golden / "taxonomy" / "closure.txt").write_text("# empty\n", encoding="utf-8")
    (golden / "cases.json").write_text(json.dumps({"cases": {"c01-test": {}}}), encoding="utf-8")
    return golden


@linux_only
def test_each_case_runs_through_worker_process_with_its_files_staged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from aetherspark_pipeline import worker
    from aetherspark_pipeline.sandbox import Outcome

    seen: dict[str, Any] = {}

    def process(settings: Any, job: Any, store: Any) -> Outcome:
        staged = settings.raw_dir / "29915" / job.accession_no / "dow-20251231_htm.xml"
        seen["staged"] = staged.read_bytes()
        seen["taxonomies"] = settings.taxonomy_dir
        assert store.hashes({29915}, job.accession_no) == set()
        store.insert([ROW])
        return Outcome(True, "ok", {"anomalies": [KEPT]}, ())

    monkeypatch.setattr(worker, "process", process)
    monkeypatch.setattr(check, "RAW", tmp_path / "raw")
    golden = _golden(tmp_path)
    case = golden / "c01-test"
    _write(case / check.FACTS_FILE, check.FACT_COLUMNS, CSV_ROW)
    _write(case / check.KEPT_OUT_FILE, check.KEPT_OUT_COLUMNS, KEPT_CSV_ROW)
    assert check.main([str(golden), str(tmp_path / "taxonomies")]) == 0
    assert seen == {"staged": b"<xbrl/>", "taxonomies": tmp_path / "taxonomies"}
    assert capsys.readouterr().out.splitlines() == [
        "c01-test: ok (1 rows, 1 kept-out records)",
        "golden check: 1 ok, 0 failed",
    ]
    # The staged filing is removed after the case
    assert list((tmp_path / "raw").iterdir()) == []


@linux_only
def test_a_refused_case_fails_with_its_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from aetherspark_pipeline import worker
    from aetherspark_pipeline.sandbox import Outcome

    monkeypatch.setattr(worker, "process", lambda *_: Outcome(False, "no fiscal year"))
    monkeypatch.setattr(check, "RAW", tmp_path / "raw")
    assert check.main([str(_golden(tmp_path)), str(tmp_path)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [
        "c01-test: FAILED (0 rows, 0 kept-out records)",
        "  the pipeline refused it: no fiscal year",
    ]


@linux_only
def test_a_case_without_xbrl_is_its_contract_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    golden = _golden(tmp_path)
    case = golden / "c01-test"
    no_xbrl = {**SOURCE, "source_files": SOURCE["source_files"][:1], "excerpt_files": []}
    (case / "SOURCE.json").write_text(json.dumps(no_xbrl), encoding="utf-8")
    _write(case / check.FACTS_FILE, check.FACT_COLUMNS, "")
    _write(case / check.KEPT_OUT_FILE, check.KEPT_OUT_COLUMNS, "")
    assert check.main([str(golden), str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "c01-test: ok (0 rows, 0 kept-out records)"
    # An instance in its source files but none in the excerpt is a problem
    (case / "SOURCE.json").write_text(json.dumps(SOURCE), encoding="utf-8")
    assert check.main([str(golden), str(tmp_path)]) == 1


def test_a_wrong_call_or_an_unknown_case_is_refused(tmp_path: Path) -> None:
    assert check.main([]) == 2
    assert check.main([str(_golden(tmp_path)), str(tmp_path), "c99-none"]) == 2


@pytest.mark.parametrize("change", ["no-source", "no-folder", "no-cases"])
def test_a_listed_case_lost_or_no_case_at_all_fails(
    tmp_path: Path, change: str, capsys: pytest.CaptureFixture[str]
) -> None:
    golden = _golden(tmp_path)
    if change == "no-source":
        (golden / "c01-test" / "SOURCE.json").unlink()
    if change == "no-folder":
        shutil.rmtree(golden / "c01-test")
    if change == "no-cases":
        (golden / "cases.json").write_text('{"cases": {}}', encoding="utf-8")
    assert check.main([str(golden), str(tmp_path)]) == 1
    assert "cases.json's cases not all present" in capsys.readouterr().out
