"""The golden check (docs/architecture/data-plane.md, 5c; test D7): every golden excerpt through
the pipeline's own path, compared with its expected rows.

Runs inside the pipeline image (tools/golden_check.sh: the pipeline service's hardening, no network,
the excerpts and the taxonomy folder read-only). For each case of tests/golden/ it stages the
excerpt as a stored filing, builds the case's version-2 contract from SOURCE.json and calls
worker.process with a store that only records: the contract is read and checked, the files are
copied and hashed, Arelle parses them in the sandboxed child, facts.prepare labels and groups them,
and facts.load hands the rows over. The rows and the kept-out records are then compared, as exact
decimals, with expected.csv and expected-kept-out.csv: every missing and every extra row is named.

A case without an XBRL instance (its excerpt has no files) is checked as the contract it would be:
read by the pipeline's own reader, with no instance, so done with no facts (4b2).

A case without its expected files fails with counts only, never its rows: the check's own output
never becomes an expected row (5c choice 2). Exit 0 when every case matches, 1 otherwise, 2 on a
wrong call.
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

FACTS_FILE = "expected.csv"
KEPT_OUT_FILE = "expected-kept-out.csv"
FACT_COLUMNS = (
    "cik",
    "concept",
    "unit",
    "value",
    "decimals",
    "period_start",
    "period_end",
    "dimensions",
    "fiscal_year",
    "fiscal_period",
)
KEPT_OUT_COLUMNS = (
    "rule",
    "cik",
    "concept",
    "unit",
    "period_start",
    "period_end",
    "dimensions",
    "values",
    "more_values",
)
CHECKED = "checked_against"
# The container's own tmpfs (tools/golden_check.sh)
RAW = Path("/tmp/golden-raw")  # noqa: S108
MAX_SHOWN = 300


class Recorder:
    """A FactStore (facts.FactStore) that stores nothing and records what it is given."""

    def __init__(self) -> None:
        self.rows: list[Mapping[str, Any]] = []

    def hashes(self, ciks: object, accession_no: str) -> set[str]:
        return set()

    def insert(self, rows: Iterable[Mapping[str, Any]]) -> None:
        self.rows.extend(rows)


def text(value: object) -> str:
    """A cell: empty for none (an instant's period_start), else its text."""
    return "" if value is None else str(value)


def number(value: object) -> str:
    """A value compared exactly: its decimal value in plain notation, without trailing zeros."""
    try:
        exact = Decimal(str(value).strip())
    except InvalidOperation:
        return f"not a number: {value!r}"
    if not exact.is_finite():
        return f"not a number: {value!r}"
    return "0" if exact == 0 else format(exact.normalize(), "f")


def decimals(value: object) -> str:
    """decimals as an integer, or INF (none: the fact's value is exact)."""
    if value is None or text(value).strip() in ("", "INF"):
        return "INF"
    try:
        return str(int(str(value)))
    except ValueError:
        return f"not decimals: {value!r}"


def dims(pairs: object) -> str:
    """Dimensions as `axis=member` pairs, sorted, joined by `;` (empty for none). A row's are a
    list of {axis, member}, a kept-out record's a list of [axis, member], a CSV cell this text."""
    if isinstance(pairs, str):
        return ";".join(sorted(p for p in pairs.split(";") if p))
    flat = []
    for pair in pairs or []:  # type: ignore[attr-defined]
        axis, member = (pair["axis"], pair["member"]) if isinstance(pair, Mapping) else pair
        flat.append(f"{axis}={member}")
    return ";".join(sorted(flat))


def values(facts: object) -> str:
    """A kept-out record's values as `value@decimals`, sorted, joined by `|`."""
    if isinstance(facts, str):
        return "|".join(sorted(v for v in facts.split("|") if v))
    return "|".join(
        sorted(f"{number(v['value'])}@{decimals(v['decimals'])}" for v in facts)  # type: ignore[attr-defined]
    )


def fact_key(row: Mapping[str, Any]) -> tuple[str, ...]:
    return (
        text(row["cik"]),
        text(row["concept"]),
        text(row["unit"]),
        number(row["value"]),
        decimals(row["decimals"]),
        text(row["period_start"]),
        text(row["period_end"]),
        dims(row["dimensions"]),
        text(row["fiscal_year"]),
        text(row["fiscal_period"]),
    )


def kept_out_key(record: Mapping[str, Any]) -> tuple[str, ...]:
    return (
        text(record["rule"]),
        text(record["cik"]),
        text(record["concept"]),
        text(record["unit"]),
        text(record["period_start"]),
        text(record["period_end"]),
        dims(record["dimensions"]),
        values(record["values"] if "values" in record else record["facts"]),
        text(record.get("more_values") or 0),
    )


def expected(path: Path, columns: tuple[str, ...], key: Any) -> Counter[tuple[str, ...]] | None:
    """The expected rows of one file, or None when it does not exist yet. Each row names, in its
    last column, the statement table and line it was checked against by hand (5c choice 2); that
    column is the record of the check, not compared."""
    if not path.exists():
        return None
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != (*columns, CHECKED):
            raise ValueError(f"{path.name}: the columns must be {','.join((*columns, CHECKED))}")
        rows = list(reader)
    unchecked = [n for n, row in enumerate(rows, start=2) if not (row[CHECKED] or "").strip()]
    if unchecked:
        raise ValueError(f"{path.name}: line {unchecked[0]} names no {CHECKED}")
    return Counter(key(row) for row in rows)


def contract(source: Mapping[str, Any], files: list[Mapping[str, Any]]) -> dict[str, Any]:
    """The case's contract as the ingester would write it (contracts/filing-job.schema.json)."""
    kinds = {f["name"]: f["kind"] for f in source["source_files"]}
    return {
        "version": 2,
        "accession_no": source["accession_no"],
        "cik": source["cik"],
        "form": source["form"],
        "known_at": source["known_at"],
        "filed_date": source["filed_date"],
        "files": [
            {"name": f["name"], "kind": kinds[f["name"]], "sha256": f["sha256"], "size": f["size"]}
            for f in files
        ],
        "filers": [{"cik": cik} for cik in source["filers"]],
    }


def stage(case: Path, job: Mapping[str, Any], raw: Path) -> None:
    """The excerpt as a stored filing: <raw>/<cik>/<accession number>/<file>."""
    folder = raw / str(job["cik"]) / job["accession_no"]
    folder.mkdir(parents=True)
    for file in job["files"]:
        (folder / file["name"]).write_bytes((case / file["name"]).read_bytes())


def taxonomy_problems(closure: Path, taxonomies: Path) -> list[str]:
    """The taxonomy folder against the closure, before any case runs: every file the excerpts
    reach is there, a regular file, with the closure's size and SHA-256 (5c choice 7)."""
    from aetherspark_pipeline.taxonomies import Refused, store_path

    if not closure.is_file():
        return [f"no {closure.name}: compute it first (just golden-closure)"]
    problems = []
    for line in closure.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        url, _family, size, sha256 = line.split("\t")
        try:
            path = store_path(taxonomies, url)
        except Refused as refused:
            problems.append(str(refused))
            continue
        if path.is_symlink() or not path.is_file():
            problems.append(f"{url}: not a regular file in the taxonomy folder")
            continue
        data = path.read_bytes()
        if len(data) != int(size) or hashlib.sha256(data).hexdigest() != sha256:
            problems.append(f"{url}: not the closure's size and SHA-256")
    return problems


def produce(
    case: Path, number_: int, raw: Path, taxonomies: Path
) -> tuple[str | None, list[Any], list[Any]]:
    """What the pipeline makes of one case: (its refusal or None, rows, kept-out records)."""
    # The pipeline's modules need Linux (jobfiles.py); imported here so the comparisons are
    # testable anywhere
    from aetherspark_pipeline import jobs, worker
    from aetherspark_pipeline.jobfiles import JobRefused, read_contract
    from aetherspark_pipeline.settings import Settings

    source = json.loads((case / "SOURCE.json").read_text(encoding="utf-8"))
    if not source["excerpt_files"]:
        # No XBRL: the contract as stored, checked by the pipeline's reader; its files are not here
        whole = contract(source, source["source_files"])
        try:
            job = read_contract(whole["accession_no"], whole)
        except JobRefused as refused:
            return str(refused), [], []
        if any(f.kind == "instance" for f in job.files):
            return "SOURCE.json names an instance, but the excerpt has none", [], []
        return None, [], []
    job_contract = contract(source, source["excerpt_files"])
    stage(case, job_contract, raw)
    settings = replace(Settings(database_host="unused"), raw_dir=raw, taxonomy_dir=taxonomies)
    recorder = Recorder()
    outcome = worker.process(
        settings, jobs.Job(number_, job_contract["accession_no"], job_contract, 0), recorder
    )
    if not outcome.ok:
        return outcome.reason, [], []
    anomalies = (outcome.report or {}).get("anomalies", [])
    if not isinstance(anomalies, list):
        return "the report's anomalies are not a list", recorder.rows, []
    return None, recorder.rows, list(anomalies)


def compare(case: Path, rows: list[Any], kept: list[Any]) -> list[str]:
    """The differences from the case's expected files, each a line."""
    problems = []
    for name, columns, key, produced in (
        (FACTS_FILE, FACT_COLUMNS, fact_key, rows),
        (KEPT_OUT_FILE, KEPT_OUT_COLUMNS, kept_out_key, kept),
    ):
        try:
            want = expected(case / name, columns, key)
        except (ValueError, KeyError) as error:
            problems.append(str(error))
            continue
        if want is None:
            problems.append(f"no {name} yet")
            continue
        got = Counter(key(r) for r in produced)
        problems += [f"{name}: missing {','.join(r)}" for r in sorted((want - got).elements())]
        problems += [f"{name}: extra {','.join(r)}" for r in sorted((got - want).elements())]
    return problems


def shown(line: str) -> str:
    """Printable ASCII only, cut: filing text is data, never a terminal's instruction."""
    return "".join(c if " " <= c <= "~" else "?" for c in line)[:MAX_SHOWN]


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print("usage: golden_check.py <golden folder> <taxonomy folder> [case]", file=sys.stderr)
        return 2
    golden, taxonomies = Path(argv[0]), Path(argv[1])
    # cases.json is the list: every case it names is run, so a lost folder or SOURCE.json fails
    listed = sorted(json.loads((golden / "cases.json").read_text(encoding="utf-8"))["cases"])
    if len(argv) == 3:
        if argv[2] not in listed:
            print(f"golden check: no case {shown(argv[2])}", file=sys.stderr)
            return 2
        listed = [argv[2]]
    cases = [golden / name for name in listed]
    lost = [p.name for p in cases if not (p / "SOURCE.json").is_file()]
    if not cases or lost:
        print(f"golden check: cases.json's cases not all present ({len(lost)} without SOURCE.json)")
        for name in lost[:50]:
            print(f"  {shown(name)}")
        return 1
    problems = taxonomy_problems(golden / "taxonomy" / "closure.txt", taxonomies)
    if problems:
        print("golden check: the taxonomy folder is not the closure; no case run")
        for problem in problems[:50]:
            print(f"  {shown(problem)}")
        return 1
    failed = 0
    for n, case in enumerate(cases, start=1):
        raw = RAW / str(n)
        try:
            refused, rows, kept = produce(case, n, raw, taxonomies)
        finally:
            shutil.rmtree(raw, ignore_errors=True)
        problems = [f"the pipeline refused it: {refused}"] if refused else compare(case, rows, kept)
        counts = f"{len(rows)} rows, {len(kept)} kept-out records"
        if problems:
            failed += 1
            print(f"{case.name}: FAILED ({counts})")
            for problem in problems:
                print(f"  {shown(problem)}")
        else:
            print(f"{case.name}: ok ({counts})")
    print(f"golden check: {len(cases) - failed} ok, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
