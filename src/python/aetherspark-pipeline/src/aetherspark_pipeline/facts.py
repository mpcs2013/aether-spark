"""A filing's facts into research.facts (data-plane.md, section 4 "Loading"; PR 4b2, the owner's
choices of 2026-11-21).

- **Fiscal year and period** come from the filing's dei facts, as reported, and are required: a
  filing without them, or with a period other than FY or Q1-Q4, is refused (all 3,607 stored
  filings had them, measured 2026-11-21).
- **The same fact twice in one filing** (the same concept, unit, period and dimensions): equal
  values are loaded once, with the most precise `decimals`; different values are left out, all of
  them, and counted (PR 5 records them as anomalies).
- **Whose facts (4c2, D13)**: each fact carries the company it describes, from the filing's own
  `dei:EntityCentralIndexKey` statements (the child reads them, xbrl.py) checked against the SEC's
  list of filers in the job's contract:
  - a fact without a co-registrant's member gets the CIK of the contexts without dimensions, or
    the contract's (the stored-under company) when the filing states none;
  - a fact with a co-registrant's member (a member whose own context states a CIK) gets that CIK
    and loses that one dimension, so its series lines up with the company's years as a single
    filer;
  - that member's CIK not among the filers: the fact stays the parent's, the member kept as a
    dimension, and the job's reason names the CIK (the owner's choice of 2026-12-06: Revlon's
    combined filings of 2019-2021 name Revlon Consumer Products, whose CIK their SEC headers do
    not list);
  - the parent's CIK not among the filers, or two different ones, fail the job: no fact is given
    to a company that did not file it;
  - a version-1 contract (a header that could not be read) keeps the stored-under CIK for every
    fact, as before 4c.
- **The same fact twice in one filing** is judged by the CIK and the context as reported, member
  included, so a parent's fact and its co-registrant's for the same line stay two rows.
- **`fact_hash`**: the SHA-256 of the accession number, the full context as reported (member
  included, so computed before the member is dropped), the value (six places) and `decimals`; the
  formula is unchanged, so filings that are not reloaded keep their hashes. Before the insert the
  loader reads the hashes already stored for the filing under any of its filers and inserts only
  the others, in one insert, which ClickHouse writes whole or not at all. So a job run again, or one
  whose worker died after the insert, adds nothing (D2). This holds because one worker handles a
  filing at a time (the job claim, jobs.py); a second worker on the same filing could load it twice.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from aetherspark_common.contracts.filing_job import FilingJob

PERIODS = frozenset({"FY", "Q1", "Q2", "Q3", "Q4"})
SIX_PLACES = Decimal("0.000001")


class LoadRefused(Exception):
    """The filing's facts cannot be loaded as they are; the message says why."""


class FactStore(Protocol):
    def hashes(self, ciks: Collection[int], accession_no: str) -> set[str]: ...

    def insert(self, rows: Iterable[Mapping[str, Any]]) -> None: ...


@dataclass(frozen=True)
class Prepared:
    rows: list[dict[str, Any]]
    duplicates: int  # equal facts loaded once
    conflicting: int  # facts left out: the same context with different values
    # Co-registrants' CIKs the SEC's header does not list: their members stayed dimensions
    not_filers: frozenset[int] = frozenset()


def filer_ciks(job: FilingJob) -> frozenset[int]:
    """The SEC's filers in the contract, the stored-under company always among them."""
    return frozenset({job.cik, *(f.cik for f in job.filers)})


def _ciks(report: Mapping[str, Any]) -> tuple[list[int], dict[tuple[str, str], int]]:
    """The child's statements: the CIKs of the contexts without dimensions, and each co-registrant
    member's CIK (xbrl.py checked their form)."""
    defaults = report.get("default_ciks") or []
    members = report.get("member_ciks") or []
    if not isinstance(defaults, list) or not all(type(c) is int for c in defaults):
        raise LoadRefused("the child's CIKs of the contexts without dimensions do not hold")
    mapping: dict[tuple[str, str], int] = {}
    for entry in members if isinstance(members, list) else [None]:
        if (
            not isinstance(entry, list)
            or len(entry) != 3
            or not all(isinstance(p, str) for p in entry[:2])
            or type(entry[2]) is not int
        ):
            raise LoadRefused("the child's co-registrant CIKs do not hold")
        mapping[(entry[0], entry[1])] = entry[2]
    return sorted(set(defaults)), mapping


def whose(
    job: FilingJob, report: Mapping[str, Any], *, labelled: bool
) -> tuple[int, dict[tuple[str, str], int], frozenset[int]]:
    """The parent's CIK, the co-registrant members whose CIK is a filer (to relabel), and the
    co-registrants' CIKs that are not filers (their members stay dimensions)."""
    if not labelled:
        return job.cik, {}, frozenset()
    filers = filer_ciks(job)
    defaults, members = _ciks(report)
    if len(defaults) > 1:
        raise LoadRefused(
            "its contexts without dimensions state different CIKs: " + ", ".join(map(str, defaults))
        )
    parent = defaults[0] if defaults else job.cik
    if parent not in filers:
        raise LoadRefused(f"its CIK {parent} is not one of the filers in the SEC's header")
    relabel = {pair: cik for pair, cik in members.items() if cik in filers}
    not_filers = frozenset(cik for cik in members.values() if cik not in filers)
    return parent, relabel, not_filers


def six_places(value: str) -> str:
    """The value with exactly six decimal places, never rounded: more places are refused."""
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise LoadRefused(f"not a number: {value[:40]!r}") from None
    exponent = number.as_tuple().exponent
    if not isinstance(exponent, int) or (exponent < 0 and -exponent > 6):
        raise LoadRefused(f"more than six decimal places: {value[:40]!r}")
    return format(number.quantize(SIX_PLACES), "f")


def _precision(decimals: int | None) -> float:
    return float("inf") if decimals is None else float(decimals)


def fact_hash(accession_no: str, row: Mapping[str, Any]) -> str:
    identity = [
        accession_no,
        row["concept"],
        row["unit"],
        row["period_start"],
        row["period_end"],
        [list(pair) for pair in row["dimensions"]],
        row["value"],
        row["decimals"],
    ]
    canonical = json.dumps(identity, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def prepare(
    job: FilingJob, report: Mapping[str, Any], lines: Iterable[str], *, labelled: bool = True
) -> Prepared:
    """The rows for research.facts: the child's facts with the filing's own columns and the company
    each describes. `labelled` is False for a version-1 contract (no filers from the SEC)."""
    fiscal_year, fiscal_period = report.get("fiscal_year"), report.get("fiscal_period")
    if not isinstance(fiscal_year, int) or not 1900 <= fiscal_year <= 2100:
        raise LoadRefused(f"no fiscal year in its dei facts ({fiscal_year!r})")
    if fiscal_period not in PERIODS:
        raise LoadRefused(f"fiscal period {fiscal_period!r} is not FY or Q1-Q4")
    parent, relabel, not_filers = whose(job, report, labelled=labelled)
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for line in lines:
        fact = json.loads(line)
        fact["value"] = six_places(fact["value"])
        dims = tuple(tuple(pair) for pair in fact["dimensions"])
        hits = [pair for pair in dims if pair in relabel]
        if len(hits) > 1:
            raise LoadRefused(
                f"a fact names two co-registrants' members: {hits[0][1]}, {hits[1][1]}"
            )
        fact["cik"] = relabel[hits[0]] if hits else parent
        fact["labelled"] = [list(p) for p in dims if not hits or p != hits[0]]
        # The CIK and the context as reported, member included (the reviewers' blocker, 4c)
        key = (
            fact["cik"],
            fact["concept"],
            fact["unit"],
            fact["period_start"],
            fact["period_end"],
            dims,
        )
        groups.setdefault(key, []).append(fact)
    known_at = job.known_at.replace("T", " ").removesuffix("Z") + ".000"
    rows: list[dict[str, Any]] = []
    duplicates = conflicting = 0
    for same in groups.values():
        if len({f["value"] for f in same}) > 1:
            conflicting += len(same)
            continue
        duplicates += len(same) - 1
        fact = max(same, key=lambda f: _precision(f["decimals"]))
        rows.append(
            {
                "cik": fact["cik"],
                "accession_no": job.accession_no,
                "form": job.form,
                "concept": fact["concept"],
                "unit": fact["unit"],
                "value": fact["value"],
                "decimals": fact["decimals"],
                "period_start": fact["period_start"],
                "period_end": fact["period_end"],
                "dimensions": [{"axis": a, "member": m} for a, m in fact["labelled"]],
                "known_at": known_at,
                "filed_date": job.filed_date,
                "fiscal_year": fiscal_year,
                "fiscal_period": fiscal_period,
                # The context as reported, member included: computed before it is dropped
                "fact_hash": fact_hash(job.accession_no, fact),
            }
        )
    return Prepared(rows, duplicates, conflicting, not_filers)


def load(store: FactStore, job: FilingJob, prepared: Prepared) -> tuple[int, int]:
    """Inserts the rows not stored yet; returns (inserted, already stored)."""
    stored = store.hashes(filer_ciks(job), job.accession_no)
    new = [row for row in prepared.rows if row["fact_hash"] not in stored]
    if new:
        store.insert(new)
    return len(new), len(prepared.rows) - len(new)
