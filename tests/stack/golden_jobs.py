"""The stack test's golden phase (tests/stack/run.sh; data-plane.md, 5c2a): the golden cases'
excerpts loaded as real jobs through the worker, with the closure as the only taxonomy store, and
what the stores answer then compared with the cases' expected files: the rows and kept-out records
(D7 through the stack), the view every reader uses at many moments (D1), and the flagged rules
(`research.anomalies_as_of`, 5b) against expected-flagged.csv. Standard library only; the contract,
the staging and the comparisons are golden_check.py's, imported by path, so both checks read the
expected files the same way.

    golden_jobs.py prepare GOLDEN RAW       stages each loaded case's excerpt under RAW and prints
                                            the SQL for its companies, filing, filers, files and job
                                            (run by the migration owner)
    golden_jobs.py accessions GOLDEN        the loaded filings' accession numbers, quoted, for SQL
    golden_jobs.py folders GOLDEN           their raw folders (<cik>/<accession number>), one a line
    golden_jobs.py ciks GOLDEN              the companies of their expected rows, for SQL
    golden_jobs.py moments GOLDEN           the moments D1 and the flagged rules are asked at
    golden_jobs.py store GOLDEN STORE       the taxonomy store against the closure: no link, every
                                            file with its size and SHA-256, nothing else but the
                                            manifest
    golden_jobs.py facts GOLDEN ROWS KEPT   research.facts and pipeline.anomalies (JSON lines)
                                            against expected.csv and expected-kept-out.csv
    golden_jobs.py as-of GOLDEN DIR         research.facts_as_of at moment n (DIR/<n>.jsonl, in the
                                            order `moments` prints) against each context's latest
                                            expected version
    golden_jobs.py flagged GOLDEN DIR       research.anomalies_as_of at moment n against the rows
                                            of expected-flagged.csv in force then

Exit 0 when everything matches, 1 when not (each difference named), 2 on a wrong call.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import re
import sys
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
# Loaded: every case but these (5c2a, the owner's decision 2 of 2026-12-13)
SKIPPED = {
    "c32-amendment-without-xbrl": "no XBRL, so nothing to stage (the made-up phase and D7 do)",
    "c33-after-1730-et": "the same filing as c19-scale, which is loaded",
}
FLAGGED_FILE = "expected-flagged.csv"
FLAGGED_COLUMNS = (
    "rule",
    "cik",
    "accession_no",
    "concept",
    "unit",
    "period_start",
    "period_end",
    "dimensions",
    "value",
    "other_accession_no",
    "other_value",
    "detail",
    "from",
    "until",
)
# Fixed moments besides each filing's acceptance and the millisecond before it
FIXED_MOMENTS = ("2000-01-01 00:00:00.000", "2099-01-01 00:00:00.000")
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
FORM = re.compile(r"10-[KQ](/A)?")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
SHA256 = re.compile(r"[0-9a-f]{64}")
KINDS = {"primary", "instance", "schema", "linkbase"}
MOMENT = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}")
MAX_SHOWN = 50


def _golden_check() -> ModuleType:
    path = ROOT / "tests" / "python" / "golden_check.py"
    spec = importlib.util.spec_from_file_location("golden_check", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _golden_check()


class Refused(Exception):
    """A case whose record does not have the shape the SQL needs; the message names it."""


def moment(text: str) -> str:
    """An acceptance time (`2026-01-29T21:16:47Z`) as a ClickHouse DateTime64(3) literal."""
    at = datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
    return at.strftime("%Y-%m-%d %H:%M:%S.") + f"{at.microsecond // 1000:03d}"


def _earlier(text: str) -> str:
    at = datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f") - timedelta(milliseconds=1)
    return at.strftime("%Y-%m-%d %H:%M:%S.") + f"{at.microsecond // 1000:03d}"


def cases(golden: Path) -> list[tuple[Path, dict[str, Any]]]:
    """The loaded cases with their SOURCE.json, each checked for what the SQL takes from it."""
    listed = sorted(json.loads((golden / "cases.json").read_text(encoding="utf-8"))["cases"])
    found = []
    seen: dict[str, str] = {}
    for name in listed:
        if name in SKIPPED:
            continue
        source = json.loads((golden / name / "SOURCE.json").read_text(encoding="utf-8"))
        acc = str(source["accession_no"])
        if not ACCESSION.fullmatch(acc) or not FORM.fullmatch(str(source["form"])):
            raise Refused(f"{name}: an accession number or form of the wrong shape")
        if not all(
            isinstance(c, int) and 0 < c < 10**10 for c in [source["cik"], *source["filers"]]
        ):
            raise Refused(f"{name}: a CIK that is not a number")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(source["filed_date"])):
            raise Refused(f"{name}: a filing date of the wrong shape")
        try:
            moment(str(source["known_at"]))
        except ValueError:
            raise Refused(f"{name}: an acceptance time of the wrong shape") from None
        for f in source["excerpt_files"]:
            if not NAME.fullmatch(str(f["name"])) or not SHA256.fullmatch(str(f["sha256"])):
                raise Refused(f"{name}: a file name or SHA-256 of the wrong shape")
            if not isinstance(f["size"], int):
                raise Refused(f"{name}: a file size that is not a number")
        if not {str(f["kind"]) for f in source["source_files"]} <= KINDS:
            raise Refused(f"{name}: a file kind the contract does not know")
        if acc in seen:
            raise Refused(f"{name}: the same filing as {seen[acc]}; skip one of them (SKIPPED)")
        if not source["excerpt_files"]:
            raise Refused(f"{name}: no excerpt files to stage; skip it (SKIPPED)")
        seen[acc] = name
        found.append((golden / name, source))
    return found


def prepare(golden: Path, raw: Path) -> str:
    """Stages each excerpt as a stored filing and returns the SQL that records it and queues it,
    as the ingester would have (every value checked by cases())."""
    sql = [
        f"insert into ref.issuers values ({cik},"  # noqa: S608 - a checked number
        " 'golden case', now(), now()) on conflict do nothing;"
        for cik in sorted({s["cik"] for _, s in cases(golden)})
    ]
    for case, source in cases(golden):
        job = check.contract(source, source["excerpt_files"])
        check.stage(case, job, raw)
        acc = job["accession_no"]
        sql.append(
            f"insert into ref.filings values ('{acc}', {job['cik']}, '{job['form']}', "  # noqa: S608
            f"'{moment(job['known_at'])}+00', '{job['filed_date']}', null, now());"
        )
        sql.extend(
            f"insert into ref.filing_filers values ('{acc}', {f['cik']});"  # noqa: S608
            for f in job["filers"]
        )
        sql.extend(
            "insert into ref.filing_files values"  # noqa: S608
            f" ('{acc}', '{f['name']}', '{f['kind']}', '{f['sha256']}', {f['size']});"
            for f in job["files"]
        )
        sql.append(
            "insert into ingest_ops.job_runs"  # noqa: S608
            " (accession_no, contract, status, attempts, created_at, started_at)"
            f" values ('{acc}', $j${json.dumps(job)}$j$::jsonb, 'queued', 0, now(), null);"
        )
    return "\n".join(sql)


def _expected_rows(golden: Path) -> list[tuple[str, str, dict[str, str]]]:
    """(acceptance moment, accession number, expected row) for every loaded case's expected row."""
    rows = []
    for case, source in cases(golden):
        with (case / check.FACTS_FILE).open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                rows.append((moment(source["known_at"]), source["accession_no"], row))
    return rows


def ciks(golden: Path) -> list[int]:
    return sorted({int(row["cik"]) for _, _, row in _expected_rows(golden)})


def flagged_rows(golden: Path) -> list[dict[str, str]]:
    """Every loaded case's expected-flagged.csv rows (a case without the file flags nothing)."""
    rows = []
    for case, _source in cases(golden):
        path = case / FLAGGED_FILE
        if not path.exists():
            continue
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if tuple(reader.fieldnames or ()) != (*FLAGGED_COLUMNS, check.CHECKED):
                raise Refused(f"{case.name}/{FLAGGED_FILE}: the columns must be the flagged ones")
            for n, row in enumerate(reader, start=2):
                if not (row[check.CHECKED] or "").strip():
                    raise Refused(f"{case.name}/{FLAGGED_FILE}: line {n} names no checked_against")
                if not MOMENT.fullmatch(row["from"]) or (
                    row["until"] and not MOMENT.fullmatch(row["until"])
                ):
                    raise Refused(
                        f"{case.name}/{FLAGGED_FILE}: line {n}: from or until not a moment"
                    )
                rows.append(row)
    return rows


def moments(golden: Path) -> list[str]:
    found = set(FIXED_MOMENTS)
    for at, _acc, _row in _expected_rows(golden):
        found |= {at, _earlier(at)}
    for row in flagged_rows(golden):
        for at in (row["from"], row["until"]):
            if at:
                found |= {at, _earlier(at)}
    return sorted(found)


def store(golden: Path, folder: Path) -> list[str]:
    """The taxonomy store against the closure (tests/golden/taxonomy/closure.txt): no link
    anywhere, every closure file there with its size and SHA-256, and nothing else but the
    manifest, so D7 and D1 here run against the taxonomy CI's golden check uses."""
    problems = []
    want = {"MANIFEST.sha256"}
    for line in (golden / "taxonomy" / "closure.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        url, _family, size, sha256 = line.split("\t")
        scheme, rest = url.split("://", 1)
        relative = f"{scheme}/{rest}"
        want.add(relative)
        path = folder / relative
        if path.is_symlink() or not path.is_file():
            problems.append(f"{relative}: not a regular file in the store")
            continue
        data = path.read_bytes()
        if len(data) != int(size) or hashlib.sha256(data).hexdigest() != sha256:
            problems.append(f"{relative}: not the closure's size and SHA-256")
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder).as_posix()
        if path.is_symlink():
            problems.append(f"{relative}: a link")
        elif path.is_file() and relative not in want:
            problems.append(f"{relative}: not in the closure")
    return problems


def _lines(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def facts(golden: Path, rows_file: Path, kept_file: Path) -> list[str]:
    """The stored rows and kept-out records per filing against its expected files, and each row's
    acceptance time and form against the filing's."""
    by_acc: dict[str, list[dict[str, Any]]] = {}
    for row in _lines(rows_file):
        by_acc.setdefault(str(row["accession_no"]), []).append(row)
    kept_by_acc: dict[str, list[dict[str, Any]]] = {}
    for record in _lines(kept_file):
        kept_by_acc.setdefault(str(record["accession_no"]), []).append(record)
    problems = []
    loaded = set()
    for case, source in cases(golden):
        acc = source["accession_no"]
        loaded.add(acc)
        rows = by_acc.get(acc, [])
        problems += [
            f"{case.name}: {p}" for p in check.compare(case, rows, kept_by_acc.get(acc, []))
        ]
        wrong = {
            (r["known_at"], r["form"])
            for r in rows
            if (r["known_at"], r["form"]) != (moment(source["known_at"]), source["form"])
        }
        problems += [f"{case.name}: a row accepted {k} as a {f}" for k, f in sorted(wrong)]
    problems += [f"rows of a filing not loaded here: {a}" for a in sorted(set(by_acc) - loaded)]
    return problems


def _context(row: Mapping[str, Any]) -> tuple[str, ...]:
    key = check.fact_key(row)
    # cik, concept, unit, period_start, period_end, dimensions
    return (key[0], key[1], key[2], key[5], key[6], key[7])


def as_of(golden: Path, folder: Path) -> list[str]:
    """At each moment: per full context, the latest version accepted by then (ties to the later
    accession number), exactly; nothing accepted later."""
    rows = _expected_rows(golden)
    problems = []
    for n, at in enumerate(moments(golden)):
        latest: dict[tuple[str, ...], tuple[str, str, dict[str, str]]] = {}
        for known, acc, row in rows:
            if known <= at:
                context = _context(row)
                if context not in latest or (known, acc) > latest[context][:2]:
                    latest[context] = (known, acc, row)
        want = Counter((acc, *check.fact_key(row)) for _k, acc, row in latest.values())
        got = Counter(
            (str(r["accession_no"]), *check.fact_key(r)) for r in _lines(folder / f"{n}.jsonl")
        )
        problems += [f"as of {at}: missing {','.join(r)}" for r in sorted((want - got).elements())]
        problems += [f"as of {at}: extra {','.join(r)}" for r in sorted((got - want).elements())]
    return problems


def _flag_key(row: Mapping[str, Any]) -> tuple[str, ...]:
    def maybe(value: object) -> str:
        return "" if value in (None, "") else check.number(value)

    return (
        check.text(row["rule"]),
        check.text(row["cik"]),
        check.text(row["accession_no"]),
        check.text(row["concept"]),
        check.text(row["unit"]),
        check.text(row["period_start"]),
        check.text(row["period_end"]),
        check.dims(row["dimensions"]),
        maybe(row["value"]),
        check.text(row["other_accession_no"]),
        maybe(row["other_value"]),
        check.text(row["detail"]),
    )


def flagged(golden: Path, folder: Path) -> list[str]:
    """At each moment: exactly the expected-flagged rows in force (from <= moment < until)."""
    expected = flagged_rows(golden)
    problems = []
    for n, at in enumerate(moments(golden)):
        want = Counter(
            _flag_key(r)
            for r in expected
            if r["from"] <= at and (not r["until"] or at < r["until"])
        )
        got = Counter(_flag_key(r) for r in _lines(folder / f"{n}.jsonl"))
        problems += [f"as of {at}: missing {','.join(r)}" for r in sorted((want - got).elements())]
        problems += [f"as of {at}: extra {','.join(r)}" for r in sorted((got - want).elements())]
    return problems


def _report(problems: list[str]) -> int:
    for problem in problems[:MAX_SHOWN]:
        print(check.shown(problem))
    if len(problems) > MAX_SHOWN:
        print(f"... and {len(problems) - MAX_SHOWN} more")
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    try:
        match argv:
            case ["prepare", golden, raw]:
                print(prepare(Path(golden), Path(raw)))
                return 0
            case ["accessions", golden]:
                print(",".join(f"'{s['accession_no']}'" for _, s in cases(Path(golden))))
                return 0
            case ["folders", golden]:
                print("\n".join(f"{s['cik']}/{s['accession_no']}" for _, s in cases(Path(golden))))
                return 0
            case ["ciks", golden]:
                print(",".join(str(c) for c in ciks(Path(golden))))
                return 0
            case ["moments", golden]:
                print("\n".join(moments(Path(golden))))
                return 0
            case ["store", golden, folder]:
                return _report(store(Path(golden), Path(folder)))
            case ["facts", golden, rows, kept]:
                return _report(facts(Path(golden), Path(rows), Path(kept)))
            case ["as-of", golden, folder]:
                return _report(as_of(Path(golden), Path(folder)))
            case ["flagged", golden, folder]:
                return _report(flagged(Path(golden), Path(folder)))
    except Refused as refused:
        print(f"golden-jobs: {check.shown(str(refused))}", file=sys.stderr)
        return 1
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
