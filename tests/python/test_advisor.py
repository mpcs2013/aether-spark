"""deploy/compose/stack/advisor.py (docs/architecture/advisor-slice.md; WP4b.5) without a stack or a
model: the brief's records refused unless exactly right; the derived values computed in decimal
with their directions in words; the model's table naming no company; the number check, case by
case; the conversation's limits; at most two model calls per question, a withheld answer never
shown in part and never kept; the printed text cleaned and prefixed. The records' agreement with
the brief's table, and advisor.sh end to end with a stand-in engine, are in the stack test."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "compose" / "stack" / "advisor.py"


def _advisor() -> ModuleType:
    spec = importlib.util.spec_from_file_location("advisor_slice", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up while the module loads
    spec.loader.exec_module(module)
    return module


A = _advisor()
HASH = "a" * 64
ACC = "0007654370-25-000001"
ACC2 = "0007654370-25-000002"
HEADER = "header\tBrief Plain Co\t7654370\t-\t2025-07-01 03:59:59\t2025-06-30 23:59:59\t1\t0"
FY24 = "FY ending 2024-12-31 (from 2024-01-01)"
FY23 = "FY ending 2023-12-31 (from 2023-01-01)"
CASH = "CashAndCashEquivalentsAtCarryingValue"


def fact(
    order: str,
    figure: str,
    period: str,
    value: str = "",
    item: str = "Revenues",
    form: str = "10-K",
    acc: str = ACC,
    notes: tuple[str, str] = ("", ""),
) -> str:
    if not value:
        return "\t".join(
            [
                "fact",
                order,
                figure,
                period,
                "",
                "",
                "",
                notes[0] or "not reported",
                notes[1],
                "",
                "",
                "",
                "",
            ]
        )
    return "\t".join(
        [
            "fact",
            order,
            figure,
            period,
            value,
            "USD",
            item,
            notes[0],
            notes[1],
            form,
            acc,
            "2025-02-10 21:00:00",
            HASH,
        ]
    )


PLAIN = [
    fact("11", "revenue", FY24, "1,100,000,000"),
    fact("12", "revenue", FY23, "1,000,000,000"),
    fact("21", "operating income", FY24, "220,000,000", "OperatingIncomeLoss"),
    fact("22", "operating income", FY23, "200,000,000", "OperatingIncomeLoss"),
    fact("31", "cash", "at 2025-06-30", "50,000,000", CASH, "10-Q", ACC2),
    fact("32", "cash", "at 2024-12-31", "40,000,000", CASH),
    fact("41", "long-term debt", "at 2025-06-30", "300,000,000", "LongTermDebt", "10-Q", ACC2),
    fact("42", "long-term debt", "at 2024-12-31", "310,000,000", "LongTermDebt"),
]


def records(
    facts: list[str] | None = None,
    flags: list[str] | None = None,
    header: str = HEADER,
    end: str | None = None,
) -> bytes:
    facts = PLAIN if facts is None else facts
    flags = flags or []
    lines = [header, *facts, *flags, end if end is not None else f"end\t{len(facts)}\t{len(flags)}"]
    return ("\n".join(lines) + "\n").encode("ascii")


def brief_and_table(raw: bytes | None = None) -> tuple[Any, list[Any]]:
    brief = A.parse_records(raw or records())
    return brief, A.build_table(brief)


# --- the records -----------------------------------------------------------------------------


def test_good_records() -> None:
    brief = A.parse_records(records())
    assert brief.header.cik == "7654370" and brief.header.in_universe and brief.header.jobs == 0
    assert len(brief.facts) == 8
    assert brief.facts[0].value == Decimal("1100000000")


@pytest.mark.parametrize(
    "raw",
    [
        records(end="end\t7\t0"),  # the count does not match: cut off
        records(end=""),
        b"\n".join(records().split(b"\n")[:-2]) + b"\n",  # no end line
        records(facts=[*PLAIN, "fact\tonly\tthree"]),
        records(facts=[*PLAIN, "price\t1"]),
        records(facts=[PLAIN[0] + "\textra"]),
        records(header=HEADER.replace("\t1\t0", "\t2\t0")),
        records(header=HEADER.replace("7654370", "76x")),
        records(facts=[PLAIN[0].replace("1,100,000,000", "1100,000,000")]),
        records(facts=[PLAIN[0].replace("1,100,000,000", "1e9")]),
        records(facts=[PLAIN[0].replace(ACC, "?")]),
        records(facts=[PLAIN[0].replace(HASH, "z" * 64)]),
        records(facts=[PLAIN[0].replace("\t10-K\t", "\t8-K\t")]),
        records(facts=[PLAIN[0].replace("revenue", "price")]),
        records(facts=[PLAIN[0].replace("\tUSD\t", "\tEUR\t")]),
        records().replace(b"Brief Plain Co", b"Brief \xc3\xa9 Co"),  # non-ASCII
        records().replace(b"Brief Plain Co", b"Brief \x1b[31m Co"),  # a control byte
        records(flags=["flag\tcash at 2099-01-01\t1\tscale\t\tdetail"]),  # no such figure
        records() + b"fact\tafter\tend\n",
        (HEADER + "\n" + HEADER + "\nend\t0\t0\n").encode(),
        records(facts=[PLAIN[0]] * 301),
    ],
)
def test_records_refused(raw: bytes) -> None:
    with pytest.raises(A.Refused):
        A.parse_records(raw)


def test_not_reported_figure_has_no_source() -> None:
    brief = A.parse_records(records(facts=[fact("21", "operating income", FY24)]))
    assert brief.facts[0].value is None
    bad = fact("21", "operating income", FY24).split("\t")
    bad[10] = ACC
    with pytest.raises(A.Refused):
        A.parse_records(records(facts=["\t".join(bad)]))


# --- the derived values ----------------------------------------------------------------------


def _derived(lines: list[Any]) -> dict[str, Any]:
    return {f"{line.what} {line.period}": line for line in lines if line.label.startswith("D")}


def test_derived_values_and_their_words() -> None:
    _, lines = brief_and_table()
    d = _derived(lines)
    assert d["revenue change F2 to F1"].text == "an increase of USD 100,000,000"
    assert d["revenue change in per cent F2 to F1"].text == "an increase of 10.0 %"
    assert d["operating income change in per cent F4 to F3"].value == Decimal("10.0")
    assert d["operating margin (operating income / revenue) F3 / F1"].text == "20.0 %"
    assert d["operating margin (operating income / revenue) F4 / F2"].text == "20.0 %"
    assert d["cash change F6 to F5"].text == "an increase of USD 10,000,000"
    assert d["long-term debt change F8 to F7"].text == "a decrease of USD 10,000,000"
    minus = [line for line in lines if line.what.startswith("long-term debt minus cash")]
    assert [line.text for line in minus] == ["USD 250,000,000", "USD 270,000,000"]


def test_derived_not_computed() -> None:
    facts = [
        fact("11", "revenue", FY24, "0"),
        fact("12", "revenue", FY23),
        fact("21", "operating income", FY24, "-5,000,000", "OperatingIncomeLoss"),
        fact("22", "operating income", FY23, "-10,000,000", "OperatingIncomeLoss"),
    ]
    _, lines = brief_and_table(records(facts=facts))
    d = _derived(lines)
    assert d["revenue change F2 to F1"].text == "not computed: a value is not reported"
    assert d["operating income change F4 to F3"].text == "an increase of USD 5,000,000"
    assert d["operating income change in per cent F4 to F3"].text.startswith("not computed")
    assert (
        d["operating margin (operating income / revenue) F3 / F1"].text
        == "not computed: revenue is not positive"
    )
    assert (
        d["operating margin (operating income / revenue) F4 / F2"].text
        == "not computed: a value is not reported"
    )


def test_rounding_is_half_even_to_one_decimal() -> None:
    facts = [
        fact("11", "revenue", FY24, "1,000,500"),
        fact("12", "revenue", FY23, "1,000,000"),
        fact("21", "operating income", FY24, "125", "OperatingIncomeLoss"),
        fact("22", "operating income", FY23, "1", "OperatingIncomeLoss"),
    ]
    _, lines = brief_and_table(records(facts=facts))
    d = _derived(lines)
    assert d["revenue change in per cent F2 to F1"].value == Decimal("0.0")  # 0.05 rounds to even
    assert d["operating income change in per cent F4 to F3"].value == Decimal("12400.0")


def test_one_balance_sheet_date_gives_no_change_line() -> None:
    facts = [fact("31", "cash", "at 2024-12-31", "40", "CashAndCashEquivalentsAtCarryingValue")]
    _, lines = brief_and_table(records(facts=facts))
    assert not any(line.what == "cash change" for line in lines)


# The brief's seven figures (the screener's, WP4b.2), in brief.sql's order: F1 to F14
NI, OCF, EQ = "NetIncomeLoss", "NetCashProvidedByUsedInOperatingActivities", "StockholdersEquity"
SEVEN = [
    fact("11", "revenue", FY24, "1,100,000,000"),
    fact("12", "revenue", FY23, "1,000,000,000"),
    fact("21", "operating income", FY24, "220,000,000", "OperatingIncomeLoss"),
    fact("22", "operating income", FY23, "200,000,000", "OperatingIncomeLoss"),
    fact("31", "net income", FY24, "110,000,000", NI),
    fact("32", "net income", FY23, "80,000,000", NI),
    fact("41", "operating cash flow", FY24, "150,000,000", OCF),
    fact("42", "operating cash flow", FY23, "160,000,000", OCF),
    fact("51", "cash", "at 2025-06-30", "50,000,000", CASH, "10-Q", ACC2),
    fact("52", "cash", "at 2024-12-31", "40,000,000", CASH),
    fact("61", "long-term debt", "at 2025-06-30", "300,000,000", "LongTermDebt", "10-Q", ACC2),
    fact("62", "long-term debt", "at 2024-12-31", "310,000,000", "LongTermDebt"),
    fact("71", "equity", "at 2025-06-30", "1,250,000,000", EQ, "10-Q", ACC2),
    fact("72", "equity", "at 2024-12-31", "1,000,000,000", EQ),
]
DE = "long-term debt to equity (long-term debt / equity, a ratio)"


def test_the_screener_s_figures_and_their_derived_values() -> None:
    _, lines = brief_and_table(records(facts=SEVEN))
    labels = {line.label: line for line in lines}
    assert [labels[f"F{n}"].what for n in (5, 7, 13)] == [
        "net income",
        "operating cash flow",
        "equity",
    ]
    d = _derived(lines)
    # The first slice's lines first, with their labels (D1 to D10), then the new ones
    assert d["revenue change F2 to F1"].label == "D1"
    minus = "long-term debt minus cash (not net debt: short-term borrowings are not in it)"
    assert d[f"{minus} F12 - F10"].label == "D10"
    assert d["net income change F6 to F5"].text == "an increase of USD 30,000,000"
    assert d["net income change in per cent F6 to F5"].text == "an increase of 37.5 %"
    assert d["operating cash flow change F8 to F7"].text == "a decrease of USD 10,000,000"
    # 6.25 % rounds half-even to 6.2 %
    assert d["operating cash flow change in per cent F8 to F7"].text == "a decrease of 6.2 %"
    assert d["net margin (net income / revenue) F5 / F1"].text == "10.0 %"
    assert d["net margin (net income / revenue) F6 / F2"].text == "8.0 %"
    assert d["equity change F14 to F13"].text == "an increase of USD 250,000,000"
    first, second = d[f"{DE} F11 / F13"], d[f"{DE} F12 / F14"]
    assert (first.text, first.kind, first.value) == ("0.24", "ratio", Decimal("0.24"))
    assert (second.text, second.kind, second.value) == ("0.31", "ratio", Decimal("0.31"))
    assert (first.label, second.label) == ("D18", "D19")


def test_the_new_derived_values_not_computed() -> None:
    facts = [
        fact("11", "revenue", FY24, "0"),
        fact("31", "net income", FY24, "5,000,000", NI),
        fact("32", "net income", FY23, "-1,000,000", NI),
        fact("41", "operating cash flow", FY24, "1,000,000", OCF),
        fact("42", "operating cash flow", FY23),
        fact("61", "long-term debt", "at 2025-06-30", "300", "LongTermDebt", "10-Q", ACC2),
        fact("62", "long-term debt", "at 2024-12-31", "310", "LongTermDebt"),
        fact("71", "equity", "at 2025-06-30", "-50", EQ, "10-Q", ACC2),
        fact("72", "equity", "at 2024-12-31"),
    ]
    _, lines = brief_and_table(records(facts=facts))
    d = _derived(lines)
    assert d["net income change F3 to F2"].text == "an increase of USD 6,000,000"
    assert d["net income change in per cent F3 to F2"].text == (
        "not computed: the earlier value is not positive"
    )
    assert d["operating cash flow change F5 to F4"].text == "not computed: a value is not reported"
    assert d["net margin (net income / revenue) F2 / F1"].text == (
        "not computed: revenue is not positive"
    )
    assert d["equity change F9 to F8"].text == "not computed: a value is not reported"
    assert d[f"{DE} F6 / F8"].text == "not computed: equity is not positive"
    assert d[f"{DE} F7 / F9"].text == "not computed: a value is not reported"
    assert not any(line.kind == "ratio" for line in lines)


def test_the_rounding_steps_are_the_screener_s() -> None:
    path = ROOT / "deploy" / "compose" / "stack" / "screen.py"
    spec = importlib.util.spec_from_file_location("screen_for_advisor", path)
    assert spec is not None and spec.loader is not None
    screen = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = screen  # a dataclass looks its module up while the module loads
    spec.loader.exec_module(screen)
    assert A.RATIO_QUANTUM == screen.RATIO_Q and A.PCT_QUANTUM == screen.PCT_Q


def test_a_ratio_line_in_the_model_s_table() -> None:
    brief, lines = brief_and_table(records(facts=SEVEN))
    table = A.table_for_model(brief, lines)
    assert f"D18 | {DE} | F11 / F13 | 0.24 | computed" in table
    assert "ratios to two" in table


# --- the model's table -----------------------------------------------------------------------


def test_the_table_names_no_company() -> None:
    header = HEADER.replace("\t-\t", "\tBRFA\t")
    detail = "Brief Plain Co reported BRFA below 0"
    flags = [f"flag\trevenue {FY24}\t1\tnegative-value\t{ACC}\t{detail}"]
    brief, lines = brief_and_table(records(flags=flags, header=header))
    table = A.table_for_model(brief, lines)
    assert "Brief Plain Co" not in table and "BRFA" not in table and "7654370" not in table
    assert "the company reported the company below 0" in table
    assert f"F1 | revenue | {FY24} | USD 1,100,000,000 | Revenues, 10-K" in table


def test_a_short_name_is_replaced_only_as_a_word() -> None:
    header = HEADER.replace("Brief Plain Co", "GE")
    flags = [f"flag\trevenue {FY24}\t1\tscale\t{ACC}\tchange at GE"]
    brief, lines = brief_and_table(records(flags=flags, header=header))
    assert "change at the company" in A.table_for_model(brief, lines)


def test_incomplete_figures_are_a_line_of_the_table() -> None:
    brief, lines = brief_and_table(records(header=HEADER[:-1] + "3"))
    assert "figures may be incomplete" in A.table_for_model(brief, lines)


# --- the number check ------------------------------------------------------------------------


def _check(text: str) -> list[Any]:
    """As answer() checks: the model's own text, then the printed one."""
    brief, lines = brief_and_table()
    return list(A.hidden(text)) + list(A.check(A.printable(text), brief, lines))


@pytest.mark.parametrize(
    "answer",
    [
        "Revenue was USD 1,100,000,000 (F1).",
        "Revenue was 1,100 million in F1.",
        "Revenue was 1.10 billion (F1).",
        "Revenue was $1,100,000,000 (F1).",
        "Revenue grew by 10.0 % (D2).",
        "Revenue grew by 10% (D2).",
        "Operating income fell? No: per F3 it was (220 million).",
        "F1 covers the fiscal year ending 2024-12-31, FY2024 in short.",
        "The brief compares 2 fiscal years, 2024 and 2023 (F1, F2).",
        "Long-term debt fell by USD 10.0 million (D8).",
        "The figures do not show this.",
        "Margins held at 20.0 % in both years (D5, D6).",
        "F1 is from a 10-K.",
        "As known at 2025-06-30 23:59:59 New York time, F1 holds the revenue.",
        "Revenue was 1100000000 (F1).",
    ],
)
def test_check_passes(answer: str) -> None:
    assert _check(answer) == [], _check(answer)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ("Revenue was 1,200 million (F1).", "not the value"),
        ("Revenue was 1,100 billion (F1).", "not the value"),
        ("Revenue was 1 billion (F1).", "fewer than three"),
        ("Revenue grew by 10.1 % (D2).", "not the per cent"),
        ("Revenue grew by 1,100,000,000 % (F1).", "no label of its sentence has a value of"),
        ("Revenue was 220 million (F1).", "not the value"),  # F3's value, F1 named
        ("Revenue was 1,100 million.", "names no label"),
        ("Revenue was 1,100 million. That is F1.", "names no label"),
        ("Revenue was 1100000 (F1).", "bare number"),
        ("Revenue in 2019 was F1.", "bare number"),  # a year the table does not hold
        ("Revenue was 2,024 million (F1).", "not the value"),
        ("The debt is 1.2 times the cash (D7).", "ratio"),
        ("Revenue was 1.1x the year before (F1).", "ratio"),
        ("It moved 50 basis points (D2).", "basis points"),
        ("Revenue doubled (F1).", "words"),
        ("Revenue was two billion (F1).", "words"),
        ("A third of the revenue (F1).", "words"),
        ("Revenue was twice as high (F1).", "words"),
        ("Revenue rose tenfold (F1).", "words"),
        ("Revenue rose 10-fold (F1).", "words"),
        ("Revenue was a billion (F1).", "scale or unit without a number"),
        ("Revenue grew by ten percent (D2).", "words"),
        ("Revenue was \u0661\u0662 (F1).", "outside 0-9"),
        ("Revenue was Ⅻ (F1).", "outside 0-9"),
        ("There were 13 filings (F1).", "bare number"),
    ],
)
def test_check_withholds(answer: str, reason: str) -> None:
    findings = _check(answer)
    assert findings, answer
    assert any(reason in f.reason for f in findings), [f.reason for f in findings]


def _check7(text: str) -> list[Any]:
    """The check on the seven figures' table (SEVEN): D18 and D19 are ratios."""
    brief, lines = brief_and_table(records(facts=SEVEN))
    return list(A.hidden(text)) + list(A.check(A.printable(text), brief, lines))


@pytest.mark.parametrize(
    "answer",
    [
        "Long-term debt to equity was 0.24 at 2025-06-30 (D18).",
        "Long-term debt was 0.24 times equity (D18).",
        "Long-term debt was 0.24 x equity (D18).",
        "Long-term debt was 0.24 \u00d7 equity (D18).",
        "The ratio fell from 0.31 to 0.24 (D19, D18).",
        "Net margin was 10.0 % in the newer year (D15).",
        "Equity rose by USD 250,000,000 (D17).",
        "Net income was 110 million (F5), operating cash flow 150 million (F7).",
    ],
)
def test_check_passes_the_new_lines_and_a_ratio_as_the_table_gives_it(answer: str) -> None:
    assert _check7(answer) == [], _check7(answer)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ("Long-term debt to equity was 0.25 (D18).", "no label of its sentence has a value of"),
        ("Long-term debt to equity was 0.31 (D18).", "no label of its sentence has a value of"),
        ("Long-term debt to equity was 0.24.", "names no label"),
        ("Long-term debt was 0.24 of the debt line (F11).", "fewer than three"),
        ("Long-term debt to equity was 0.24 % (D18).", "no label of its sentence has a value of"),
        ("Long-term debt was 1.2 times equity (D18).", "ratio"),
        ("Long-term debt was 0.24 times equity (F11).", "ratio"),
        ("Long-term debt to equity was USD 0.24 (D18).", "no label of its sentence has a value of"),
        # Not as the table writes it (0.24, 0.31)
        ("Long-term debt to equity was 0.240 (D18).", "no label of its sentence has a value of"),
        ("At the year end it was 0.310 (D19).", "no label of its sentence has a value of"),
        # The security review of 2026-12-29: a unit or scale the number pattern does not know
        ("Equity was 0.24 bln (F13, D18).", ""),
        ("Long-term debt was 0.24 dollars (F11, D18).", ""),
        ("It was 0.24 USD (D18).", ""),
        ("It was 0.24 \u20ac (D18).", ""),
        ("It was 0.24$ (D18).", ""),
        ("Net margin rose 0.24 percentage points (D15, D18).", ""),
        ("It was 0.24 per share (D18).", ""),
        ("It was 0.24 mln (D18).", ""),
        ("It moved 0.24 pp (D18).", ""),
        ("It moved 0.24 bps (D18).", ""),
    ],
)
def test_check_withholds_a_ratio_that_is_not_the_table_s(answer: str, reason: str) -> None:
    findings = _check7(answer)
    assert findings, answer
    assert any(reason in f.reason for f in findings), [f.reason for f in findings]


def test_a_per_cent_without_its_sign_never_passes_as_an_equal_ratio() -> None:
    # Net margin 2.4 % (24 / 1,000) and long-term debt to equity 2.40 (240 / 100) in one table
    facts = [
        fact("11", "revenue", FY24, "1,000"),
        fact("31", "net income", FY24, "24", NI),
        fact("61", "long-term debt", "at 2024-12-31", "240", "LongTermDebt"),
        fact("71", "equity", "at 2024-12-31", "100", EQ),
    ]
    brief, lines = brief_and_table(records(facts=facts))
    d = _derived(lines)
    margin, ratio = d["net margin (net income / revenue) F2 / F1"], d[f"{DE} F3 / F4"]
    assert (margin.text, ratio.text) == ("2.4 %", "2.40")
    assert A.check(f"Long-term debt to equity was 2.40 ({ratio.label}).", brief, lines) == []
    for answer in (
        f"Net margin was 2.4 ({margin.label}, {ratio.label}).",
        f"Net margin was 2.40 ({margin.label}, {ratio.label}).",
    ):
        assert A.check(answer, brief, lines), answer


def test_a_derived_line_carries_its_inputs_notes() -> None:
    # Long-term debt from an item that includes short-term debt (the house mapping's 0008)
    combined = "DebtLongtermAndShorttermCombinedAmount"
    note = ("includes short-term debt", "")
    facts = [
        fact("51", "cash", "at 2024-12-31", "40", CASH),
        fact("61", "long-term debt", "at 2024-12-31", "300", combined, notes=note),
        fact("71", "equity", "at 2024-12-31", "1,000", EQ),
    ]
    _, lines = brief_and_table(records(facts=facts))
    d = _derived(lines)
    minus = "long-term debt minus cash (not net debt) [F2: includes short-term debt] F2 - F1"
    assert d[minus].text == "USD 260"
    assert "short-term borrowings are not in it" not in " ".join(line.what for line in lines)
    assert d[f"{DE} [F2: includes short-term debt] F2 / F3"].text == "0.30"


def test_a_balance_s_change_between_two_items_is_not_computed() -> None:
    differ = "items differ between the two dates"
    facts = [
        fact(
            "61",
            "long-term debt",
            "at 2025-06-30",
            "210",
            "LongTermDebt",
            "10-Q",
            ACC2,
            notes=("", differ),
        ),
        fact(
            "62",
            "long-term debt",
            "at 2024-12-31",
            "200",
            "LongTermDebtNoncurrent",
            notes=("non-current only", differ),
        ),
        fact("71", "equity", "at 2025-06-30", "1,250", EQ, "10-Q", ACC2),
        fact("72", "equity", "at 2024-12-31", "1,000", EQ),
    ]
    _, lines = brief_and_table(records(facts=facts))
    change = next(line for line in lines if line.what.startswith("long-term debt change"))
    assert change.text == f"not computed: the {differ}" and change.kind == ""
    assert "F2: non-current only; items differ between the two dates" in change.what
    # Each date's own ratio is still computed (both of its inputs are of that date)
    ratios = [line.text for line in lines if line.kind == "ratio"]
    assert ratios == ["0.17", "0.20"]


def test_rounding_needs_three_significant_digits() -> None:
    facts = [fact("11", "revenue", FY24, "1,104,000,000")]
    brief, lines = brief_and_table(records(facts=facts))

    def findings(answer: str) -> list[Any]:
        return list(A.check(A.printable(answer), brief, lines))

    assert findings("Revenue was 1.10 billion (F1).") == []
    assert findings("Revenue was 1,104 million (F1).") == []
    assert any("fewer than three" in f.reason for f in findings("Revenue was 1.1 billion (F1)."))
    assert any("not the value" in f.reason for f in findings("Revenue was 1.11 billion (F1)."))
    assert findings("Revenue was 1.1 billion (F1).") and findings("Revenue was 1,100 million (F1).")


def test_fullwidth_digits_and_numerals_withhold_even_when_their_value_is_right() -> None:
    fullwidth = "Revenue was \uff11,\uff11\uff10\uff10 million (F1)."
    circled = "Revenue was 1,100 million (F\u2460)."
    for answer in (fullwidth, circled):
        findings = _check(answer)
        assert any("outside 0-9" in f.reason for f in findings), answer


def test_a_hidden_character_inside_a_number_withholds() -> None:
    assert A.hidden("Revenue was 1\u200b0 % (D2).")
    assert A.hidden("Revenue rose in 2024?") == []
    assert A.hidden("Revenue \u202e(F1)") == []  # a direction control not next to a digit: cleaned


# The implementation review of 2026-12-26: wrong numbers in ordinary wording that passed before
@pytest.mark.parametrize(
    "answer",
    [
        # units the check does not know, after a bare count
        "The operating margin (D5, D6) rose by 3 percentage points.",
        "The margin (D5) widened by 11 bps.",
        "Revenue (F1) grew 9 per-cent.",
        "Revenue (F1) grew 9pc.",
        "Revenue (F1) was about 7 bln.",
        "Cash (F5) was 9 MM.",
        "Revenue (F1) grew 5\u066a.",
        # fractions, ratios and powers in digits
        "Operating income (F3) was about 1/5 of revenue (F1).",
        "Debt to cash is 3:1 (F7, F5).",
        "Revenue (F1) was about 1e9.",
        "Revenue (F1) was 3*10^9.",
        # one number in parts
        "Revenue rose by 1 100 million (D1).",
        "Revenue rose by 1\u2009100 million (D1).",
        "Revenue rose by 1\u202f100 million (D1).",
        "Revenue rose by 1\u034f100 million (D1).",
        "Revenue rose by 1\ufe0f100 million (D1).",
        # words
        "Operating income (F3) was one fifth of revenue (F1).",
        "Long-term debt (F7) fell to zero.",
        "Cash (F5) would halve.",
        "Revenue (F1) would quintuple.",
        "The fourth line (F4) holds it.",
        # dates the table does not hold
        "The 10-K (F1) was filed on 2025-11-03.",
        "The 10-K (F1) was filed on November 3, 2025.",
        # one sentence running into the next
        "Revenue was USD 1,100 million.Cash was USD 1,100 million (F1).",
        # a long made-up word ending in fold: withheld, its token capped
        "Revenue rose " + "x" * 200 + "fold (F1).",
    ],
)
def test_check_withholds_what_the_review_found(answer: str) -> None:
    findings = _check(answer)
    assert findings, answer
    assert all(len(f.token) <= A.TOKEN_CAP for f in findings)


def test_a_right_value_with_a_mark_glued_to_it_is_withheld() -> None:
    # Only the rule on what may stand beside a digit catches these: the value itself is F1's
    for answer in (
        "Revenue was USD 1,100,000,000\u034f (F1).",  # a combining mark, invisible
        "Revenue was USD 1,100,000,000\ufe0f (F1).",  # a variation selector
        "Revenue was USD 1,100,000,000k\u0301 (F1).",
        "Revenue was USD 1,100,000,000\u2033 (F1).",  # a double prime
    ):
        findings = _check(answer)
        assert any("beside" in f.reason for f in findings), (answer, findings)
    assert _check("Revenue was USD 1,100,000,000 (F1).") == []


def test_a_count_needs_its_noun_and_forms_and_quarters_are_names() -> None:
    assert _check("The figures span 2 fiscal years (F1, F2).") == []
    assert _check("F1 comes from a 10-K and F5 from a 10-Q/A for Q2.") == []
    assert _check("The figures span 2 (F1, F2).")


@pytest.mark.parametrize("ticker", ["A", "CASH", "ON", "NET"])
def test_a_ticker_that_is_a_word_leaves_the_program_s_words_alone(ticker: str) -> None:
    header = HEADER.replace("\t-\t", f"\t{ticker}\t")
    brief, lines = brief_and_table(records(header=header))
    table = A.table_for_model(brief, lines)
    assert "a decrease of USD 10,000,000" in table
    assert "cash change" in table and "long-term debt minus cash" in table
    assert "the company decrease" not in table


# --- cleaning --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "\x1b[31m",
        "\r",
        "\x85",
        "\u202e",
        "\u200b",
        "\ufeff",
        "\ud800",
        "\u2028",
        "\U000e0041",
        "\U0010ffff",
    ],
)
def test_printable_replaces_controls(bad: str) -> None:
    assert A.printable(f"a{bad}b") == "a?" + ("[31m" if bad == "\x1b[31m" else "") + "b"


def test_printable_keeps_text() -> None:
    text = "Revenue: USD 1,000 \u2013 fine.\n\tF1 \u2713 \u20ac"  # an en dash, a check mark, a euro
    assert A.printable(text) == text


# --- the conversation ------------------------------------------------------------------------


class Engine:
    """A stand-in for `docker compose ... exec ... ask.py --json`: answers in turn, records
    calls."""

    def __init__(self, *answers: str, status: int = 0, timeout: bool = False) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []
        self.argv: list[list[str]] = []
        self.status = status
        self.timeout = timeout

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        self.argv.append(argv)
        if self.timeout:
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        self.calls.append(json.loads(kwargs["input"]))
        assert kwargs["timeout"] == A.CALL_SECONDS
        if self.status:
            refused = b"ask: refused by the server: HTTP 400\n"
            return subprocess.CompletedProcess(argv, self.status, b"", refused)
        reply = json.dumps({"content": self.answers.pop(0)}).encode()
        return subprocess.CompletedProcess(argv, 0, reply, b"")


def _talk(engine: Engine, *questions: str) -> tuple[int, list[str]]:
    brief, lines = brief_and_table()
    printed: list[str] = []
    pending = iter([*questions, "/exit"])
    status = A.conversation(brief, lines, lambda prompt: next(pending), printed.append, engine)
    return status, printed


def test_a_good_answer_is_shown_prefixed_with_the_checked_line_and_the_table() -> None:
    engine = Engine("Revenue was USD 1,100,000,000 (F1).\nIt grew (D1).")
    status, printed = _talk(engine, "How much revenue?")
    assert status == 0
    text = "\n".join(printed)
    assert "model| Revenue was USD 1,100,000,000 (F1).\nmodel| It grew (D1)." in text
    assert "checked: numbers only, not statements" in text
    assert "10-K 0007654370-25-000001, accepted 2025-02-10 21:00:00 UTC" in text
    assert engine.argv[0] == list(A.MODEL_CALL)
    # The question travels only on standard input, never in an argument
    assert all("How much revenue?" not in " ".join(argv) for argv in engine.argv)
    first = engine.calls[0]
    assert set(first) == {"messages", "think"} and first["think"] is False
    assert first["messages"][0] == {"role": "system", "content": A.INSTRUCTIONS}
    assert "Brief Plain Co" not in json.dumps(first)


def test_a_failing_answer_is_retried_once_then_withheld_and_not_kept() -> None:
    engine = Engine(
        "Revenue was 9,999 million (F1).", "Revenue was 8,888 million (F1).", "Revenue grew (D1)."
    )
    _, printed = _talk(engine, "How much revenue?", "Did it grow?")
    text = "\n".join(printed)
    assert len(engine.calls) == 3  # two for the first question, one for the second
    assert "answer withheld: 1 numbers" in text and "8,888 million" in text
    assert "9,999" not in text and "model| Revenue was" not in text
    assert "model| Revenue grew (D1)." in text
    # The withheld exchange is not part of what the next question sends
    sent = json.dumps(engine.calls[2])
    assert "9,999" not in sent and "8,888" not in sent and "How much revenue?" not in sent
    assert "not shown" in json.dumps(engine.calls[1]["messages"][-1])


def test_a_retry_that_passes_is_shown() -> None:
    engine = Engine("Revenue was 9,999 million (F1).", "Revenue was 1,100 million (F1).")
    _, printed = _talk(engine, "How much revenue?")
    assert "model| Revenue was 1,100 million (F1)." in "\n".join(printed)
    assert len(engine.calls) == 2


def test_limits_question_length_and_conversation_size() -> None:
    engine = Engine()
    _, printed = _talk(engine, "x" * (A.MAX_QUESTION + 1))
    assert engine.calls == []
    assert any("at most 2000 characters" in line for line in printed)
    brief, lines = brief_and_table()
    huge = "y" * (A.MAX_QUESTION - 10)
    pending = iter([huge] * 60 + ["/exit"])
    printed = []
    engine = Engine(*["F1 holds revenue."] * 60)
    A.conversation(brief, lines, lambda prompt: next(pending), printed.append, engine)
    assert any("near the model's limit" in line for line in printed)
    sizes = [A.estimated_tokens(call["messages"]) for call in engine.calls]
    assert max(sizes) <= A.MAX_CONTEXT_TOKENS


def test_a_retry_past_the_limit_is_not_sent_and_the_answer_is_withheld() -> None:
    brief, lines = brief_and_table()
    long_wrong = "Revenue was 9,999 million (F1). " + "z" * 30000
    engine = Engine(long_wrong)
    turn = A.answer("q", [{"role": "user", "content": "x" * 60000}], False, brief, lines, engine)
    assert turn.shown is None
    assert len(engine.calls) == 1


def test_a_refused_question_or_one_without_text_is_dropped_and_the_session_goes_on() -> None:
    engine = Engine(status=A.REFUSED_OR_NO_TEXT)
    status, printed = _talk(engine, "too long", "again")
    assert status == 0
    assert sum("the question is not kept" in line for line in printed) == 2


def test_the_size_estimate_counts_each_digit() -> None:
    assert A.estimated_tokens([{"role": "user", "content": "1234567890"}]) == 10
    assert A.estimated_tokens([{"role": "user", "content": "abcdef"}]) == 2


def test_new_starts_over_with_the_same_table() -> None:
    engine = Engine("F1 holds revenue.", "F1 holds revenue.")
    _talk(engine, "first", "/new", "second")
    assert "first" not in json.dumps(engine.calls[1])
    assert engine.calls[1]["messages"][:3] == engine.calls[0]["messages"][:3]


def test_think_switches_the_request() -> None:
    engine = Engine("F1 holds revenue.")
    _talk(engine, "/think", "q")
    assert engine.calls[0]["think"] is True


def test_no_answer_ends_with_the_start_hint() -> None:
    for engine in (Engine(status=1), Engine(timeout=True)):
        status, printed = _talk(engine, "q")
        assert status == 1
        assert any("start the model server first" in line for line in printed)


def test_server_check() -> None:
    def running(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert argv == list(A.SERVER_CHECK)
        return subprocess.CompletedProcess(argv, 0, b"abc\n", b"")

    def stopped(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    assert A.server_running(running) is True
    assert A.server_running(stopped) is False


def test_the_model_call_is_the_chat_program_in_its_container() -> None:
    assert list(A.MODEL_CALL) == [
        "docker",
        "compose",
        "-f",
        str(A.LLM_COMPOSE),
        "exec",
        "-T",
        "vllm",
        "python3",
        "-I",
        "/chat/ask.py",
        "--json",
    ]
    assert A.LLM_COMPOSE == ROOT / "deploy" / "compose" / "llm" / "compose.yaml"


def test_no_readline_and_no_history() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert "import readline" not in text
    assert "history" not in text.replace("no history is kept", "")


# --- end to end, through file descriptor 3 ---------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="file descriptor 3 is passed as on Linux")
@pytest.mark.parametrize(
    ("raw", "status", "message"),
    [
        (records(end="end\t1\t0"), 1, "does not count its records"),
        (b"", 1, "no header or no end line"),
    ],
)
def test_main_refuses_records_before_asking(
    tmp_path: Path, raw: bytes, status: int, message: str
) -> None:
    bash = shutil.which("bash")
    assert bash is not None
    read, write = os.pipe()
    os.write(write, raw)
    os.close(write)
    try:
        # bash puts the pipe on descriptor 3, as advisor.sh does; no docker on PATH, so nothing
        # could be asked of the model
        result = subprocess.run(  # noqa: S603 - the script under test, fixed arguments
            [
                bash,
                "-c",
                f'exec "$0" -I "$1" --records-fd 3 3<&{read}',
                sys.executable,
                str(SCRIPT),
            ],
            pass_fds=(read,),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env={"PATH": str(tmp_path)},
        )
    finally:
        os.close(read)
    assert result.returncode == status
    assert message in result.stderr and "nothing was asked of the model" in result.stderr


def test_main_refuses_other_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert A.main(["--records-fd", "4"]) == 2
    assert A.main([]) == 2
    assert "advisor.sh" in capsys.readouterr().err
