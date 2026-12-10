"""The loader (PR 4b2): fiscal year and period required, the same fact twice in one filing, six
decimal places never rounded, the hash, and D2 on the worker's side (a second load adds nothing);
5a: the anomaly records, their company and their stable key."""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Mapping
from typing import Any

import pytest
from aetherspark_common.contracts.filing_job import FilingJob
from aetherspark_pipeline.facts import LoadRefused, fact_hash, load, prepare, six_places

JOB = FilingJob.model_validate(
    {
        "version": 2,
        "accession_no": "0000320193-24-000123",
        "cik": 320193,
        "form": "10-K",
        "known_at": "2024-11-01T20:30:15Z",
        "filed_date": "2024-11-01",
        "files": [{"name": "a.htm", "kind": "primary", "sha256": "0" * 64, "size": 1}],
        "filers": [{"cik": 320193}],
    }
)
REPORT = {"ok": True, "facts": 0, "fiscal_year": 2024, "fiscal_period": "FY"}


def fact(value: str = "100", decimals: int | None = -6, **changes: Any) -> str:
    row = {
        "concept": "us-gaap:Revenues",
        "unit": "iso4217:USD",
        "value": value,
        "decimals": decimals,
        "period_start": "2023-10-01",
        "period_end": "2024-09-28",
        "dimensions": [],
        **changes,
    }
    return json.dumps(row)


class Store:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.inserts = 0

    def hashes(self, ciks: Collection[int], accession_no: str) -> set[str]:
        return {
            r["fact_hash"]
            for r in self.rows
            if r["cik"] in ciks and r["accession_no"] == accession_no
        }

    def insert(self, rows: Iterable[Mapping[str, Any]]) -> None:
        self.inserts += 1
        self.rows.extend(dict(r) for r in rows)


def test_a_row_carries_the_filings_columns() -> None:
    prepared = prepare(JOB, REPORT, [fact(dimensions=[["co:SegmentAxis", "co:EuropeMember"]])])

    (row,) = prepared.rows
    assert row == {
        "cik": 320193,
        "accession_no": "0000320193-24-000123",
        "form": "10-K",
        "concept": "us-gaap:Revenues",
        "unit": "iso4217:USD",
        "value": "100.000000",
        "decimals": -6,
        "period_start": "2023-10-01",
        "period_end": "2024-09-28",
        "dimensions": [{"axis": "co:SegmentAxis", "member": "co:EuropeMember"}],
        "known_at": "2024-11-01 20:30:15.000",
        "filed_date": "2024-11-01",
        "fiscal_year": 2024,
        "fiscal_period": "FY",
        "fact_hash": row["fact_hash"],
    }
    assert len(row["fact_hash"]) == 64


@pytest.mark.parametrize(
    ("report", "message"),
    [
        ({"fiscal_year": None, "fiscal_period": "FY"}, "no fiscal year in its dei facts (None)"),
        ({"fiscal_year": 24, "fiscal_period": "FY"}, "no fiscal year in its dei facts (24)"),
        ({"fiscal_year": 2024, "fiscal_period": None}, "fiscal period None is not FY or Q1-Q4"),
        ({"fiscal_year": 2024, "fiscal_period": "H1"}, "fiscal period 'H1' is not FY or Q1-Q4"),
    ],
)
def test_the_fiscal_year_and_period_are_required(report: dict[str, Any], message: str) -> None:
    with pytest.raises(LoadRefused, match=re.escape(message)):
        prepare(JOB, report, [fact()])


@pytest.mark.parametrize("period", ["FY", "Q1", "Q2", "Q3", "Q4"])
def test_every_measured_period_is_taken(period: str) -> None:
    assert prepare(JOB, {**REPORT, "fiscal_period": period}, [fact()]).rows


def test_equal_duplicates_load_once_with_the_most_precise_decimals() -> None:
    prepared = prepare(
        JOB,
        REPORT,
        [fact("100", -6), fact("100.0", None), fact("100", -3), fact("7", unit="shares")],
    )

    assert prepared.duplicates == 2
    assert prepared.conflicting == 0
    by_unit = {r["unit"]: r for r in prepared.rows}
    assert by_unit["iso4217:USD"]["decimals"] is None  # INF, the most precise
    assert len(prepared.rows) == 2


def test_different_values_for_one_context_are_all_left_out_as_one_anomaly() -> None:
    # The child groups duplicates by XBRL's rule first (xbrl.py); this is the loader's second line
    prepared = prepare(JOB, REPORT, [fact("100"), fact("101"), fact("5", period_end="2023-09-30")])

    assert prepared.conflicting == 2
    assert [r["value"] for r in prepared.rows] == ["5.000000"]
    (anomaly,) = prepared.anomalies
    assert anomaly["rule"] == "inconsistent-duplicates"
    assert anomaly["cik"] == JOB.cik
    assert anomaly["facts"] == [
        {"value": "100.000000", "decimals": -6},
        {"value": "101.000000", "decimals": -6},
    ]


def kept_out(rule: str = "too-precise", **changes: Any) -> dict[str, Any]:
    return {
        "rule": rule,
        "concept": "us-gaap:EarningsPerShareBasic",
        "unit": "iso4217:USD/xbrli:shares",
        "period_start": "2023-10-01",
        "period_end": "2024-09-28",
        "dimensions": [],
        "facts": [{"value": "6.1123456", "decimals": None}],
        **changes,
    }


def test_the_childs_kept_out_facts_become_anomaly_records_with_a_stable_key() -> None:
    report = {**REPORT, "kept_out": [kept_out(), kept_out("too-large", concept="us-gaap:Assets")]}

    first = prepare(JOB, report, [fact()]).anomalies
    again = prepare(JOB, report, [fact()]).anomalies

    assert [a["rule"] for a in first] == ["too-precise", "too-large"]
    assert all(a["cik"] == JOB.cik for a in first)
    assert all(re.fullmatch(r"[0-9a-f]{64}", a["anomaly_hash"]) for a in first)
    assert [a["anomaly_hash"] for a in first] == [a["anomaly_hash"] for a in again]  # D2
    assert len({a["anomaly_hash"] for a in first}) == 2


def test_the_same_anomaly_twice_in_a_filing_is_one_record() -> None:
    report = {**REPORT, "kept_out": [kept_out(), kept_out()]}

    assert len(prepare(JOB, report, [fact()]).anomalies) == 1


@pytest.mark.parametrize(
    "record",
    [
        "not a record",
        {**kept_out(), "rule": "made-up"},
        {**kept_out(), "concept": 7},
        {**kept_out(), "concept": "x" * 513},
        {**kept_out(), "period_start": "2024-13-01"},
        {**kept_out(), "period_end": None},
        {**kept_out(), "dimensions": "none"},
        {**kept_out(), "dimensions": [["co:SegmentAxis"]]},
        {**kept_out(), "dimensions": [["co:SegmentAxis", 5]]},
        {**kept_out(), "dimensions": [["co:SegmentAxis", "m" * 257]]},
        {**kept_out(), "facts": []},
        {**kept_out(), "facts": [{"value": "1"}]},
        {**kept_out(), "facts": [{"value": "1", "decimals": "2"}]},
        {**kept_out(), "facts": [{"value": "1" * 65, "decimals": None}]},
        {**kept_out(), "facts": [{"value": "1", "decimals": None, "x": 1}]},
        {**kept_out(), "facts": [{"value": str(i), "decimals": 0} for i in range(101)]},
        {**kept_out(), "more_values": -1},
        {**kept_out(), "more_values": "3"},
    ],
)
def test_a_kept_out_record_that_does_not_hold_refuses_the_filing(record: Any) -> None:
    # The child may be one a crafted filing took over (T20): its output refuses the filing, and
    # never crashes the worker (D6)
    with pytest.raises(LoadRefused, match="kept-out records do not hold"):
        prepare(JOB, {**REPORT, "kept_out": [record]}, [fact()])


def test_more_kept_out_records_than_the_child_may_send_refuse_the_filing() -> None:
    records = [kept_out(concept=f"us-gaap:C{i}") for i in range(2001)]
    with pytest.raises(LoadRefused, match="kept-out records do not hold"):
        prepare(JOB, {**REPORT, "kept_out": records}, [fact()])


def test_an_anomaly_keeps_at_most_a_hundred_values_and_counts_the_rest() -> None:
    lines = [fact(str(100 + i)) for i in range(130)]

    (anomaly,) = prepare(JOB, REPORT, lines).anomalies

    assert len(anomaly["facts"]) == 100
    assert anomaly["more_values"] == 30


def test_six_places_are_kept_and_more_are_refused_never_rounded() -> None:
    # ClickHouse would round 1.1234567 into Decimal(38, 6) without a word (measured 2026-11-21)
    assert six_places("1.123456") == "1.123456"
    assert six_places("-0.5") == "-0.500000"
    assert six_places("1E+3") == "1000.000000"
    with pytest.raises(LoadRefused, match="more than six decimal places"):
        six_places("1.1234567")
    with pytest.raises(LoadRefused, match="not a number"):
        six_places("NaN-ish")


def test_the_hash_names_the_filing_the_context_and_the_value() -> None:
    base = json.loads(fact())
    base["value"] = "100.000000"
    same = fact_hash(JOB.accession_no, base)
    assert fact_hash(JOB.accession_no, dict(base)) == same
    assert fact_hash("0000320193-25-000001", base) != same
    for change in (
        {"value": "100.000001"},
        {"decimals": -3},
        {"unit": "iso4217:EUR"},
        {"period_start": "2023-10-02"},
        {"dimensions": [["a", "b"]]},
    ):
        assert fact_hash(JOB.accession_no, {**base, **change}) != same, change


def test_a_second_load_of_the_same_filing_adds_nothing() -> None:
    store = Store()
    prepared = prepare(JOB, REPORT, [fact("100"), fact("7", unit="shares")])

    assert load(store, JOB, prepared) == (2, 0)
    assert load(store, JOB, prepared) == (0, 2)
    assert store.inserts == 1
    assert len(store.rows) == 2


def test_a_partly_stored_filing_gets_only_its_missing_rows() -> None:
    store = Store()
    prepared = prepare(JOB, REPORT, [fact("100"), fact("7", unit="shares")])
    store.rows.append(prepared.rows[0])

    assert load(store, JOB, prepared) == (1, 1)
    assert [r["unit"] for r in store.rows] == ["iso4217:USD", "shares"]


# Whose facts (4c2, D13): a combined filing of a made-up parent (1111111) and co-registrant
# (2222222), stored under the co-registrant as Dow Chemical's are; members modelled on Dow's
PARENT, SUB, OTHER = 1111111, 2222222, 3333333
SUB_PAIR = ["dei:LegalEntityAxis", "co:SubMember"]
NON_REGISTRANT = ["dei:LegalEntityAxis", "co:JointVentureMember"]
COMBINED = FilingJob.model_validate(
    {
        **JOB.model_dump(mode="json"),
        "accession_no": "0001111111-24-000010",
        "cik": SUB,
        "filers": [{"cik": PARENT}, {"cik": SUB}],
    }
)
STATED = {**REPORT, "default_ciks": [PARENT], "member_ciks": [[*SUB_PAIR, SUB]]}


def by_cik(prepared: Any) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = {}
    for row in prepared.rows:
        out.setdefault(row["cik"], []).append(row)
    return out


def test_each_fact_carries_the_company_it_describes() -> None:
    prepared = prepare(
        COMBINED,
        STATED,
        [
            fact("100"),  # the parent's
            fact("40", dimensions=[SUB_PAIR]),  # the co-registrant's
            fact("40", dimensions=[SUB_PAIR, ["co:SegmentAxis", "co:EuropeMember"]]),
            fact("5", dimensions=[NON_REGISTRANT]),  # a member that is not a registrant
        ],
    )

    rows = by_cik(prepared)
    assert sorted(rows) == [PARENT, SUB]
    parent = {r["value"]: r["dimensions"] for r in rows[PARENT]}
    assert parent == {
        "100.000000": [],
        "5.000000": [{"axis": "dei:LegalEntityAxis", "member": "co:JointVentureMember"}],
    }
    # The co-registrant's facts lose that one dimension, and only that one
    sub = sorted((r["dimensions"] for r in rows[SUB]), key=len)
    assert sub == [[], [{"axis": "co:SegmentAxis", "member": "co:EuropeMember"}]]
    assert prepared.not_filers == frozenset()


def test_an_anomaly_carries_the_company_it_describes_as_its_fact_would() -> None:
    report = {
        **STATED,
        "kept_out": [
            kept_out(dimensions=[SUB_PAIR]),
            kept_out(dimensions=[NON_REGISTRANT]),
        ],
    }

    anomalies = prepare(COMBINED, report, [fact("100")]).anomalies

    by = {a["cik"]: a["dimensions"] for a in anomalies}
    assert by == {SUB: [], PARENT: [NON_REGISTRANT]}


def test_the_hash_is_of_the_context_as_reported_member_included() -> None:
    (row,) = prepare(COMBINED, STATED, [fact("40", dimensions=[SUB_PAIR])]).rows
    reported = {**json.loads(fact("40", dimensions=[SUB_PAIR])), "value": "40.000000"}

    assert row["dimensions"] == []
    assert row["fact_hash"] == fact_hash(COMBINED.accession_no, reported)


def test_a_parents_and_a_co_registrants_fact_for_one_line_stay_two_rows() -> None:
    for sub_value in ("100", "40"):  # equal and different
        prepared = prepare(COMBINED, STATED, [fact("100"), fact(sub_value, dimensions=[SUB_PAIR])])
        assert (prepared.duplicates, prepared.conflicting) == (0, 0)
        assert sorted(r["cik"] for r in prepared.rows) == [PARENT, SUB]
        assert len({r["fact_hash"] for r in prepared.rows}) == 2


def test_a_co_registrant_the_sec_does_not_list_stays_a_dimension_of_the_parent() -> None:
    # Revlon's combined filings of 2019-2021 name Revlon Consumer Products; their SEC headers list
    # only Revlon, Inc. (the owner's choice of 2026-12-06)
    only_parent = COMBINED.model_copy(update={"filers": COMBINED.filers[:1], "cik": PARENT})
    prepared = prepare(only_parent, STATED, [fact("100"), fact("40", dimensions=[SUB_PAIR])])

    assert [r["cik"] for r in prepared.rows] == [PARENT, PARENT]
    kept = [r["dimensions"] for r in prepared.rows if r["value"] == "40.000000"]
    assert kept == [[{"axis": "dei:LegalEntityAxis", "member": "co:SubMember"}]]
    assert prepared.not_filers == frozenset({SUB})


@pytest.mark.parametrize(
    ("report", "message"),
    [
        ({"default_ciks": [OTHER]}, "its CIK 3333333 is not one of the filers in the SEC's header"),
        (
            {"default_ciks": [PARENT, SUB]},
            "its contexts without dimensions state different CIKs: 1111111, 2222222",
        ),
        ({"default_ciks": ["1111111"]}, "the child's CIKs of the contexts without dimensions"),
        ({"member_ciks": [[*SUB_PAIR, "2222222"]]}, "the child's co-registrant CIKs do not hold"),
    ],
)
def test_no_fact_is_given_to_a_company_that_did_not_file(
    report: dict[str, Any], message: str
) -> None:
    with pytest.raises(LoadRefused, match=re.escape(message)):
        prepare(COMBINED, {**STATED, **report}, [fact("100")])


def test_a_fact_naming_two_co_registrants_fails_the_job() -> None:
    three = COMBINED.model_copy(update={"filers": [*COMBINED.filers, *JOB.filers]})
    other_pair = ["co:OtherAxis", "co:OtherSubMember"]
    report = {**STATED, "member_ciks": [[*SUB_PAIR, SUB], [*other_pair, JOB.cik]]}

    with pytest.raises(LoadRefused, match="a fact names two co-registrants' members"):
        prepare(three, report, [fact("1", dimensions=[other_pair, SUB_PAIR])])


def test_a_filing_that_states_no_cik_keeps_the_stored_under_company() -> None:
    (row,) = prepare(COMBINED, REPORT, [fact("100")]).rows

    assert row["cik"] == SUB


def test_a_version_1_contract_keeps_the_stored_under_company_for_every_fact() -> None:
    prepared = prepare(
        COMBINED, STATED, [fact("100"), fact("40", dimensions=[SUB_PAIR])], labelled=False
    )

    assert [r["cik"] for r in prepared.rows] == [SUB, SUB]
    assert prepared.rows[1]["dimensions"] == [
        {"axis": "dei:LegalEntityAxis", "member": "co:SubMember"}
    ]


def test_a_second_load_of_a_combined_filing_adds_nothing_under_either_company() -> None:
    store = Store()
    prepared = prepare(COMBINED, STATED, [fact("100"), fact("40", dimensions=[SUB_PAIR])])

    assert load(store, COMBINED, prepared) == (2, 0)
    assert load(store, COMBINED, prepared) == (0, 2)
    assert {r["cik"] for r in store.rows} == {PARENT, SUB}
