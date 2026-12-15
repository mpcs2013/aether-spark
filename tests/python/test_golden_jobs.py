"""tests/stack/golden_jobs.py (data-plane.md, 5c2a): the stack test's golden phase. The loaded
cases and their SQL come from the real golden folder; the comparisons (the stored rows, D1 at each
moment, the flagged rows in force) are checked on small made-up stores' answers, each wrong answer
named. Standard library only."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests" / "golden"


def _tool() -> ModuleType:
    path = ROOT / "tests" / "stack" / "golden_jobs.py"
    spec = importlib.util.spec_from_file_location("golden_jobs", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


jobs = _tool()
FACT_HEADER = [*jobs.check.FACT_COLUMNS, "checked_against"]


def test_every_listed_case_but_the_two_skipped_is_loaded_once() -> None:
    listed = json.loads((GOLDEN / "cases.json").read_text(encoding="utf-8"))["cases"]
    assert set(jobs.SKIPPED) <= set(listed)
    loaded = jobs.cases(GOLDEN)
    assert len(loaded) == len(listed) - len(jobs.SKIPPED) == 34
    assert len({s["accession_no"] for _, s in loaded}) == 34


def test_the_sql_queues_each_staged_excerpt_with_its_own_hashes(tmp_path: Path) -> None:
    sql = jobs.prepare(GOLDEN, tmp_path)
    assert sql.count("insert into ingest_ops.job_runs") == 34
    for _case, source in jobs.cases(GOLDEN):
        folder = tmp_path / str(source["cik"]) / source["accession_no"]
        for file in source["excerpt_files"]:
            data = (folder / file["name"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == file["sha256"]
            assert f"'{file['sha256']}', {file['size']});" in sql
    # Every acceptance time as the stores keep it, in UTC
    assert "'2019-12-12 22:49:10.000+00'" in sql


def _golden(tmp_path: Path, *filings: tuple[str, str, str, list[str]]) -> Path:
    """A made-up golden folder: (case, accession number, acceptance, expected rows)."""
    golden = tmp_path / "golden"
    golden.mkdir()
    listed: dict[str, dict[str, str]] = {}
    for name, acc, known, rows in filings:
        case = golden / name
        case.mkdir()
        listed[name] = {}
        data = b"<xbrl/>"
        source = {
            "accession_no": acc,
            "cik": 7654300,
            "form": "10-K",
            "known_at": known,
            "filed_date": known[:10],
            "filers": [7654300],
            "source_files": [{"name": "q_htm.xml", "kind": "instance"}],
            "excerpt_files": [
                {"name": "q_htm.xml", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            ],
        }
        (case / "SOURCE.json").write_text(json.dumps(source), encoding="utf-8")
        (case / "q_htm.xml").write_bytes(data)
        (case / "expected.csv").write_text(
            ",".join(FACT_HEADER) + "\n" + "".join(f"{r},checked\n" for r in rows), encoding="utf-8"
        )
    (golden / "cases.json").write_text(json.dumps({"cases": listed}), encoding="utf-8")
    return golden


ORIGINAL = ("c01-original", "0007654300-25-000001", "2025-02-25T22:03:34Z")
RESTATED = ("c02-restated", "0007654300-25-000002", "2025-08-07T11:01:03Z")
ROW_2024 = "7654300,us-gaap:Revenues,iso4217:USD,{},-6,2024-01-01,2024-12-31,,2024,FY"


def _store_row(acc: str, csv_row: str) -> dict[str, Any]:
    values = next(csv.reader([csv_row]))
    row: dict[str, Any] = dict(zip(jobs.check.FACT_COLUMNS, values, strict=True))
    row["accession_no"] = acc
    row["decimals"] = None if row["decimals"] == "INF" else int(row["decimals"])
    row["dimensions"] = []
    return row


def _answers(folder: Path, golden: Path, answer: Any) -> None:
    folder.mkdir()
    for n, at in enumerate(jobs.moments(golden)):
        (folder / f"{n}.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in answer(at)), encoding="utf-8"
        )


def test_d1_wants_each_contexts_latest_version_at_each_moment(tmp_path: Path) -> None:
    golden = _golden(
        tmp_path,
        (*ORIGINAL, [ROW_2024.format(100000000)]),
        (*RESTATED, [ROW_2024.format(110000000)]),
    )
    original = _store_row(ORIGINAL[1], ROW_2024.format(100000000))
    restated = _store_row(RESTATED[1], ROW_2024.format(110000000))

    def right(at: str) -> list[dict[str, Any]]:
        if at >= "2025-08-07 11:01:03.000":
            return [restated]
        return [original] if at >= "2025-02-25 22:03:34.000" else []

    _answers(tmp_path / "right", golden, right)
    assert jobs.as_of(golden, tmp_path / "right") == []

    def late(at: str) -> list[dict[str, Any]]:
        # The restatement a millisecond before its acceptance: a look into the future
        return [restated] if at >= "2025-08-07 11:01:02.999" else right(at)

    _answers(tmp_path / "late", golden, late)
    problems = jobs.as_of(golden, tmp_path / "late")
    assert len(problems) == 2
    assert problems[0].startswith("as of 2025-08-07 11:01:02.999: missing 0007654300-25-000001,")
    assert problems[1].startswith("as of 2025-08-07 11:01:02.999: extra 0007654300-25-000002,")


def test_the_moments_are_each_acceptance_the_millisecond_before_and_the_fixed_ones(
    tmp_path: Path,
) -> None:
    golden = _golden(tmp_path, (*ORIGINAL, [ROW_2024.format(1)]))
    assert jobs.moments(golden) == [
        "2000-01-01 00:00:00.000",
        "2025-02-25 22:03:33.999",
        "2025-02-25 22:03:34.000",
        "2099-01-01 00:00:00.000",
    ]


FLAG_HEADER = ",".join((*jobs.FLAGGED_COLUMNS, "checked_against"))


def _flag(until: str = "") -> str:
    return (
        "negative-value,7654300,0007654300-25-000001,us-gaap:Revenues,iso4217:USD,2024-01-01,"
        f"2024-12-31,,-100000000,,,,2025-02-25 22:03:34.000,{until},checked"
    )


def test_the_flagged_rows_in_force_at_each_moment_exactly(tmp_path: Path) -> None:
    golden = _golden(tmp_path, (*ORIGINAL, [ROW_2024.format(-100000000)]), (*RESTATED, []))
    (golden / ORIGINAL[0] / jobs.FLAGGED_FILE).write_text(
        f"{FLAG_HEADER}\n{_flag('2025-08-07 11:01:03.000')}\n", encoding="utf-8"
    )
    flag: dict[str, Any] = {
        "rule": "negative-value", "cik": "7654300", "accession_no": ORIGINAL[1],
        "concept": "us-gaap:Revenues", "unit": "iso4217:USD", "period_start": "2024-01-01",
        "period_end": "2024-12-31", "dimensions": [], "value": "-100000000.000000",
        "other_accession_no": "", "other_value": None, "detail": "",
    }  # fmt: skip

    def right(at: str) -> list[dict[str, Any]]:
        return [flag] if "2025-02-25 22:03:34.000" <= at < "2025-08-07 11:01:03.000" else []

    _answers(tmp_path / "right", golden, right)
    assert jobs.flagged(golden, tmp_path / "right") == []
    # Flagged from 2025 on: a millisecond before the filing's acceptance (a look ahead) and after
    # its until are both extra
    _answers(tmp_path / "always", golden, lambda at: [flag] if at >= "2025" else [])
    row = "us-gaap:Revenues,iso4217:USD,2024-01-01,2024-12-31,,-100000000,,,"
    assert jobs.flagged(golden, tmp_path / "always") == [
        f"as of {at}: extra negative-value,7654300,0007654300-25-000001,{row}"
        for at in ("2025-02-25 22:03:33.999", "2025-08-07 11:01:03.000", "2099-01-01 00:00:00.000")
    ]


def test_the_real_flagged_files_read_and_the_five_rows_they_hold() -> None:
    rows = jobs.flagged_rows(GOLDEN)
    assert sorted((r["rule"], r["accession_no"]) for r in rows) == [
        ("balance-identity", "0001645590-19-000044"),
        ("form-period", "0000909832-19-000019"),
        ("negative-value", "0001685040-24-000007"),
        ("scale", "0001099219-26-000062"),
        ("scale", "0001099219-26-000062"),
    ]


def test_the_stored_rows_their_time_and_form_are_compared(tmp_path: Path) -> None:
    golden = _golden(tmp_path, (*ORIGINAL, [ROW_2024.format(1)]))
    (golden / ORIGINAL[0] / jobs.check.KEPT_OUT_FILE).write_text(
        ",".join((*jobs.check.KEPT_OUT_COLUMNS, "checked_against")) + "\n", encoding="utf-8"
    )
    row = _store_row(ORIGINAL[1], ROW_2024.format(1))
    row |= {"known_at": "2025-02-25 22:03:34.000", "form": "10-K"}
    rows, kept = tmp_path / "rows.jsonl", tmp_path / "kept.jsonl"
    kept.write_text("", encoding="utf-8")
    rows.write_text(json.dumps(row) + "\n", encoding="utf-8")
    assert jobs.facts(golden, rows, kept) == []
    stray = row | {"accession_no": "0007654300-25-000009"}
    late = row | {"known_at": "2025-02-25 22:03:35.000"}
    rows.write_text(json.dumps(late) + "\n" + json.dumps(stray) + "\n", encoding="utf-8")
    assert jobs.facts(golden, rows, kept) == [
        "c01-original: a row accepted 2025-02-25 22:03:35.000 as a 10-K",
        "rows of a filing not loaded here: 0007654300-25-000009",
    ]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"accession_no": "0007654300-25-00000'"}, "wrong shape"),
        ({"form": "10-K'; drop table x; --"}, "wrong shape"),
        ({"filers": ["7654300"]}, "not a number"),
        ({"filed_date": "2025-02-25'"}, "wrong shape"),
        ({"cik": "7654300); drop table ref.filings; --"}, "not a number"),
        ({"known_at": "2025-02-25T22:03:34Z'"}, "acceptance time of the wrong shape"),
        ({"excerpt_files": [{"name": "q_htm.xml", "size": 1, "sha256": "0" * 63}]}, "wrong shape"),
        ({"excerpt_files": [{"name": "q_htm.xml", "size": "1", "sha256": "0" * 64}]}, "size"),
        ({"excerpt_files": [{"name": "../x", "size": 1, "sha256": "0" * 64}]}, "wrong shape"),
        ({"source_files": [{"name": "q_htm.xml", "kind": "script"}]}, "kind"),
        ({"excerpt_files": []}, "no excerpt files"),
    ],
)
def test_a_record_that_could_change_the_sql_is_refused(
    tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    golden = _golden(tmp_path, (*ORIGINAL, []))
    path = golden / ORIGINAL[0] / "SOURCE.json"
    source = json.loads(path.read_text(encoding="utf-8")) | change
    path.write_text(json.dumps(source), encoding="utf-8")
    with pytest.raises(jobs.Refused, match=message):
        jobs.prepare(golden, tmp_path / "raw")


def test_two_cases_of_one_filing_are_refused(tmp_path: Path) -> None:
    golden = _golden(tmp_path, (*ORIGINAL, []), ("c03-same", ORIGINAL[1], ORIGINAL[2], []))
    with pytest.raises(jobs.Refused, match="the same filing as c01-original"):
        jobs.cases(golden)


def test_a_flagged_row_without_its_check_or_moment_is_refused(tmp_path: Path) -> None:
    golden = _golden(tmp_path, (*ORIGINAL, []))
    path = golden / ORIGINAL[0] / jobs.FLAGGED_FILE
    path.write_text(f"{FLAG_HEADER}\n{_flag()[: -len('checked')]}\n", encoding="utf-8")
    with pytest.raises(jobs.Refused, match="line 2 names no checked_against"):
        jobs.flagged_rows(golden)
    path.write_text(f"{FLAG_HEADER}\n{_flag('2025-08-07')}\n", encoding="utf-8")
    with pytest.raises(jobs.Refused, match="from or until not a moment"):
        jobs.flagged_rows(golden)


TAXONOMY = {"https/xbrl.sec.gov/dei/2025/dei.xsd": b"<dei/>", "http/www.xbrl.org/x.xsd": b"<x/>"}


def _store(tmp_path: Path) -> tuple[Path, Path]:
    golden = tmp_path / "golden"
    (golden / "taxonomy").mkdir(parents=True)
    lines = ["# a closure"]
    for relative, data in TAXONOMY.items():
        scheme, rest = relative.split("/", 1)
        lines.append(f"{scheme}://{rest}\tfamily\t{len(data)}\t{hashlib.sha256(data).hexdigest()}")
    (golden / "taxonomy" / "closure.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    store = tmp_path / "store"
    for relative, data in TAXONOMY.items():
        (store / relative).parent.mkdir(parents=True, exist_ok=True)
        (store / relative).write_bytes(data)
    (store / "MANIFEST.sha256").write_text("x\n", encoding="utf-8")
    return golden, store


def test_the_store_is_the_closure_file_by_file(tmp_path: Path) -> None:
    golden, store = _store(tmp_path)
    assert jobs.store(golden, store) == []
    (store / "http/www.xbrl.org/x.xsd").write_bytes(b"<y/>")
    (store / "https/xbrl.sec.gov/dei/2025/dei.xsd").unlink()
    (store / "https/extra.xsd").write_bytes(b"")
    assert jobs.store(golden, store) == [
        "https/xbrl.sec.gov/dei/2025/dei.xsd: not a regular file in the store",
        "http/www.xbrl.org/x.xsd: not the closure's size and SHA-256",
        "https/extra.xsd: not in the closure",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="links need privileges on Windows")
def test_a_link_in_the_store_is_named(tmp_path: Path) -> None:
    golden, store = _store(tmp_path)
    outside = tmp_path / "outside.xsd"
    outside.write_bytes(b"<x/>")
    (store / "http/www.xbrl.org/x.xsd").unlink()
    (store / "http/www.xbrl.org/x.xsd").symlink_to(outside)
    assert jobs.store(golden, store) == [
        "http/www.xbrl.org/x.xsd: not a regular file in the store",
        "http/www.xbrl.org/x.xsd: a link",
    ]


def test_a_wrong_call_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert jobs.main([]) == 2
    assert jobs.main(["prepare"]) == 2
    assert "golden_jobs.py prepare GOLDEN RAW" in capsys.readouterr().err


def test_the_folders_are_each_loaded_filings_raw_path(capsys: pytest.CaptureFixture[str]) -> None:
    assert jobs.main(["folders", str(GOLDEN)]) == 0
    folders = capsys.readouterr().out.split()
    assert len(folders) == 34
    assert "1645590/0001645590-19-000044" in folders
    assert not any(".." in f or f.startswith("/") for f in folders)
