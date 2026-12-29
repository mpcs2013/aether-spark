"""deploy/compose/stack/screen.py, the screener's program (docs/architecture/screener.md; WP4b.2):
the fiscal years as the brief finds them, the derived values in decimal, the criteria (a figure not
reported never passes one), the order, the refusals of input screen.sh never sends, and a report
that escapes filer text and keeps research values out of the terminal. The stack test runs it on
real stores through screen.sh."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import os
import re
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "screen", ROOT / "deploy" / "compose" / "stack" / "screen.py"
)
assert _spec and _spec.loader
screen = importlib.util.module_from_spec(_spec)
sys.modules["screen"] = screen
_spec.loader.exec_module(screen)

# The cases' newest fiscal year ends 2024-12-31: the moment a year later, within the 18 months
MOMENT = "2025-12-31 12:00:00.000"
SINCE = "2024-06-30"  # recent_since(MOMENT)


def fy(cik: int, end: str, start: str) -> str:
    return "\t".join(["fy", str(cik), end, start] + [""] * 7)


TENK = "\t".join(["tenk", "1"] + [""] * 9)  # company 1 filed a 10-K in the recent months


def fact_hash(cik: int, figure: str, end: str) -> str:
    return hashlib.sha256(f"{cik} {figure} {end}".encode()).hexdigest()


def fact(cik: int, figure: str, start: str, end: str, item: str, value: str, acc: str = "") -> str:
    acc = acc or f"{cik:010d}-25-000001"
    accepted, h = "2025-02-10 21:00:00", fact_hash(cik, figure, end)
    return "\t".join(["fact", str(cik), figure, start, end, item, value, "10-K", acc, accepted, h])


ACC = "0000000001-25-000001"  # fact()'s accession number for company 1
CHECKED = b"checked\t1\n"  # screen.sh's answer for company 1: its flags looked for, none found


def item(figure: str, kind: str, rank: int, concept: str, note: str, version: str) -> str:
    """A house mapping line, as screen.sql sends research.standard_items' rows."""
    return "\t".join(["item", "0", figure, kind, str(rank), concept, note, version, "", "", ""])


# The house mapping's rows as the newest migration that replaces the view writes them (0006, then
# each later one whole), so these tests read the real mapping
_MAPPINGS = sorted(
    p
    for p in (ROOT / "deploy" / "compose" / "stack" / "clickhouse" / "migrations").glob("*.sql")
    if "CREATE OR REPLACE VIEW research.standard_items " in p.read_text(encoding="utf-8")
)
_MIGRATION = _MAPPINGS[-1].read_text(encoding="utf-8")
VERSION = re.search(r"'(\d{4})' AS version", _MIGRATION)[1]  # type: ignore[index]
ROWS = re.findall(
    r"\('([a-z -]+)', '(year|instant)', (\d+), 'us-gaap:([A-Za-z]+)', '([^']*)'\)", _MIGRATION
)
MAPPING = [item(f, k, int(r), c, n, VERSION) for f, k, r, c, n in ROWS]


def parse(lines: list[str]) -> Any:  # screen.parse_facts, after the mapping's lines
    return screen.parse_facts([*MAPPING, *lines])


def company(lines: list[str]) -> Any:  # screen.Company: loaded from its path, so mypy sees Any
    companies = parse(lines)
    assert len(companies) == 1
    return next(iter(companies.values()))


def pipe(data: bytes) -> int:
    """A file descriptor to read `data` from, as screen.sh's streams are (a temporary file, not a
    pipe: a pipe's buffer, 4 KB on Windows, would block on the mapping's lines and the figures)."""
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        f.seek(0)
        return os.dup(f.fileno())


def run_main(
    facts: bytes,
    names: bytes,
    as_of: str,
    out_dir: Path,
    *extra: str,
    flags: bytes | None = CHECKED,
    day: str = "",
) -> tuple[int, str]:
    """screen.py's second step (the report), with `flags` as its third stream; with flags=None,
    its first step (--flags-wanted). `day` is the moment's date in New York (default: its UTC
    date, which is also one in New York for the moments used here). The facts' stream starts with
    the house mapping's lines, as screen.sql's does."""
    out = io.StringIO()
    day = day or (as_of[:10] if as_of[:4].isdigit() else "2025-01-01")
    facts = ("\n".join(MAPPING) + "\n").encode() + facts
    args = ["--facts-fd", str(pipe(facts)), "--names-fd", str(pipe(names))]
    args += ["--as-of", as_of, "--day", day, "--out-dir", str(out_dir), *extra]
    args += ["--flags-wanted"] if flags is None else ["--flags-fd", str(pipe(flags))]
    return screen.main(args, out=out), out.getvalue()


GROWER = [
    fy(1, "2024-12-31", "2024-01-01"),
    fy(1, "2023-12-31", "2023-01-01"),
    fy(1, "2022-12-31", "2022-01-01"),
    fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "1440000000"),
    fact(1, "revenue", "2023-01-01", "2023-12-31", "Revenues", "1200000000"),
    fact(1, "revenue", "2022-01-01", "2022-12-31", "Revenues", "1000000000"),
    fact(1, "operating income", "2024-01-01", "2024-12-31", "OperatingIncomeLoss", "216000000"),
    fact(1, "operating income", "2023-01-01", "2023-12-31", "OperatingIncomeLoss", "180000000"),
    fact(1, "net income", "2024-01-01", "2024-12-31", "NetIncomeLoss", "150000000"),
    fact(1, "long-term debt", "2024-12-31", "2024-12-31", "LongTermDebt", "500000000"),
    fact(1, "equity", "2024-12-31", "2024-12-31", "StockholdersEquity", "1100000000"),
]


def test_the_newest_three_fiscal_years_never_overlap() -> None:
    c = company(
        [
            fy(1, "2024-12-31", "2024-01-01"),
            # a change of fiscal year: twelve months ending mid-2024 overlap the newest year
            fy(1, "2024-06-30", "2023-07-01"),
            fy(1, "2023-12-31", "2023-01-01"),
            fy(1, "2022-12-31", "2022-01-01"),
            fy(1, "2021-12-31", "2021-01-01"),
        ]
    )
    assert screen.fiscal_years(c) == ["2024-12-31", "2023-12-31", "2022-12-31"]


def test_a_year_end_whose_start_is_a_day_later_still_chains() -> None:
    # 52/53-week years: the year ending 2023-12-30 starts on 2023-01-01, the one before ended on
    # 2022-12-31
    c = company(
        [
            fy(1, "2024-12-28", "2023-12-31"),
            fy(1, "2023-12-30", "2023-01-01"),
            fy(1, "2022-12-31", "2022-01-02"),
        ]
    )
    assert screen.fiscal_years(c) == ["2024-12-28", "2023-12-30", "2022-12-31"]


def test_the_derived_values() -> None:
    r = screen.derive(company(GROWER))
    assert r.years == ["2024-12-31", "2023-12-31", "2022-12-31"]
    assert r.growth == [Decimal("20.0"), Decimal("20.0")]
    # 2022's operating income is not stated: no margin for it, never a guess
    assert r.margin == [Decimal("15.0"), Decimal("15.0"), None]
    assert r.net_margin == Decimal("10.4")  # 10.4166...
    assert r.de == Decimal("0.45")  # 0.4545...


def test_growth_over_years_that_are_not_adjacent_has_no_value() -> None:
    # A change of fiscal year: the year ending mid-2023, then calendar 2024. The months between are
    # a transition period no 10-K states as a year, so 2024 against mid-2023 is not annual growth
    c = company(
        [
            fy(1, "2024-12-31", "2024-01-01"),
            fy(1, "2023-06-30", "2022-07-01"),
            fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "200"),
            fact(1, "revenue", "2022-07-01", "2023-06-30", "Revenues", "100"),
        ]
    )
    r = screen.derive(c)
    assert r.years == ["2024-12-31", "2023-06-30"]
    assert r.growth == [None, None]
    assert r.growth_notes[0] == "years not adjacent"
    assert screen.failures(r, screen.Criteria(growth=Decimal(-100)), SINCE) == ["growth"]
    assert "years not adjacent" in screen.report_html(
        [r], screen.Criteria(), MOMENT, "revenue", 1, SINCE
    )


def test_per_cents_round_half_to_even() -> None:
    c = company(
        [
            fy(1, "2024-12-31", "2024-01-01"),
            fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "800000000"),
            fact(1, "net income", "2024-01-01", "2024-12-31", "NetIncomeLoss", "10000000"),
        ]
    )
    assert screen.derive(c).net_margin == Decimal("1.2")  # 1.25


@pytest.mark.parametrize(
    ("debt", "equity", "note"),
    [
        ("400", "-50", "equity zero or negative"),
        ("400", "0", "equity zero or negative"),
        (None, "100", "long-term debt not reported"),
        ("400", None, "equity not reported"),
    ],
)
def test_debt_to_equity_only_with_both_figures_and_positive_equity(
    debt: str | None, equity: str | None, note: str
) -> None:
    lines = [
        fy(1, "2024-12-31", "2024-01-01"),
        fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "300"),
    ]
    if debt is not None:
        lines.append(fact(1, "long-term debt", "2024-12-31", "2024-12-31", "LongTermDebt", debt))
    if equity is not None:
        lines.append(fact(1, "equity", "2024-12-31", "2024-12-31", "StockholdersEquity", equity))
    r = screen.derive(company(lines))
    assert r.de is None
    assert r.de_note == note


def test_growth_and_margin_need_positive_revenue() -> None:
    c = company(
        [
            fy(1, "2024-12-31", "2024-01-01"),
            fy(1, "2023-12-31", "2023-01-01"),
            fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "100"),
            fact(1, "revenue", "2023-01-01", "2023-12-31", "Revenues", "0"),
            fact(1, "operating income", "2023-01-01", "2023-12-31", "OperatingIncomeLoss", "5"),
        ]
    )
    r = screen.derive(c)
    assert r.growth == [None, None]
    assert r.margin == [None, None, None]


def test_criteria_a_figure_not_reported_never_passes() -> None:
    r = screen.derive(company(GROWER))
    all_met = screen.Criteria(growth=Decimal(20), margin=Decimal(15), de=Decimal("0.45"))
    assert screen.failures(r, screen.Criteria(), SINCE) == []
    assert screen.failures(r, all_met, SINCE) == []
    assert screen.failures(r, screen.Criteria(growth=Decimal("20.1")), SINCE) == ["growth"]
    assert screen.failures(r, screen.Criteria(revenue=Decimal(1440000001)), SINCE) == ["revenue"]
    assert screen.failures(r, screen.Criteria(de=Decimal("0.44")), SINCE) == ["debt to equity"]
    two_years = screen.derive(company(GROWER[:2] + GROWER[3:5]))
    assert screen.failures(two_years, screen.Criteria(growth=Decimal(-100)), SINCE) == ["growth"]
    no_debt = screen.derive(company([line for line in GROWER if "LongTermDebt" not in line]))
    assert screen.failures(no_debt, screen.Criteria(de=Decimal(100)), SINCE) == ["debt to equity"]
    nothing = screen.derive(screen.Company(9))
    assert screen.failures(nothing, screen.Criteria(), SINCE) == ["no fiscal year known"]


@pytest.mark.parametrize(
    ("as_of", "since"),
    [
        ("2025-12-31 12:00:00.000", "2024-06-30"),
        ("2026-12-27 20:14:25.311", "2025-06-27"),
        ("2026-08-31 00:00:00", "2025-02-28"),  # the month is shorter: its last day
        ("2028-08-30 00:00:00", "2027-02-28"),
        ("2025-06-15 00:00:00", "2023-12-15"),  # back across a year's turn
    ],
)
def test_recent_since_is_18_months_before_the_moment(as_of: str, since: str) -> None:
    assert screen.recent_since(as_of) == since


def test_the_report_is_named_and_counted_by_the_date_in_new_york(tmp_path: Path) -> None:
    # asof=2024-12-31 is the end of that day in New York, 2025-01-01 in UTC (the owner's run of
    # 2026-12-28 named its report 2025-01-01, and counted the 18 months from that day)
    moment, day = "2025-01-01 04:59:59.999", "2024-12-31"
    # a newest year ending 2023-06-30 is exactly 18 months before 2024-12-31: it still counts
    lines = [
        fy(1, "2023-06-30", "2022-07-01"),
        fact(1, "revenue", "2022-07-01", "2023-06-30", "Revenues", "100"),
    ]
    facts = ("\n".join(lines) + "\n").encode()
    code, text = run_main(facts, b"", moment, tmp_path / "r", day=day)
    assert code == 0
    assert "screen: 1 companies known, 1 pass" in text
    page = next((tmp_path / "r").glob("*.html"))
    assert page.name.startswith("screen-2024-12-31-")
    html_text = page.read_text(encoding="utf-8")
    assert "the newest fiscal year ended on or after 2023-06-30" in html_text
    assert "as known on 2024-12-31 in New York (2025-01-01 04:59:59.999 UTC)" in html_text
    # counted from the UTC date, as before the fix, it would not have passed
    assert screen.recent_since("2025-01-01") == "2023-07-01"


@pytest.mark.parametrize(
    ("moment", "day", "ok"),
    [
        ("2025-01-01 04:59:59.999", "2024-12-31", True),  # the end of a day in New York
        ("2025-07-01 12:00:00", "2025-07-01", True),
        ("2025-01-01 04:59:59.999", "2024-12-30", False),  # two days behind
        ("2025-01-01 04:59:59.999", "2025-01-02", False),  # ahead of the moment
    ],
)
def test_the_date_must_be_the_moment_s_in_new_york(
    tmp_path: Path, moment: str, day: str, ok: bool
) -> None:
    assert screen.day_of(moment, day) is ok
    if not ok:
        assert run_main(b"", b"", moment, tmp_path / "r", day=day)[0] == 2
        assert not (tmp_path / "r").exists()


@pytest.mark.parametrize("day", ["2024-02-30", "2024-1-31", "today"])
def test_a_date_that_is_not_one_is_refused(tmp_path: Path, day: str) -> None:
    with pytest.raises(SystemExit):
        run_main(b"", b"", "2024-03-01 12:00:00", tmp_path / "r", day=day)


def test_a_company_whose_newest_year_is_older_than_18_months_never_passes() -> None:
    # a company that stopped filing (the owner's second run: one passed as if current)
    r = screen.derive(company(GROWER))
    assert screen.failures(r, screen.Criteria(), "2024-12-31") == []  # the day itself still counts
    stale = screen.failures(r, screen.Criteria(), "2025-01-01")
    assert stale == ["no fiscal year and no 10-K in the last 18 months"]
    # alone: the other criteria are not counted for it
    assert screen.failures(r, screen.Criteria(growth=Decimal(99)), "2025-01-01") == stale


def test_without_a_recent_year_a_recent_10k_means_items_not_read_yet() -> None:
    # a bank or a REIT still filing, its recent years under items the screener does not read yet
    r = screen.derive(company([TENK, *GROWER]))
    assert screen.failures(r, screen.Criteria(), "2025-01-01") == [
        "no fiscal year in the last 18 months, but a 10-K in them (items not read yet)"
    ]
    assert screen.failures(r, screen.Criteria(), "2024-12-31") == []  # a recent year: as before
    only = screen.derive(company([TENK]))
    assert only.company.recent_10k and not only.years
    assert screen.failures(only, screen.Criteria(), SINCE) == [
        "no fiscal year known, but a 10-K in the last 18 months (items not read yet)"
    ]


def test_main_counts_a_stale_company_and_writes_only_those_that_pass(tmp_path: Path) -> None:
    facts = ("\n".join(GROWER) + "\n" + TENK.replace("\t1\t", "\t2\t", 1) + "\n").encode()
    code, text = run_main(facts, b"", "2026-12-27 12:00:00", tmp_path / "r", flags=b"")
    assert code == 0
    assert "screen: 2 companies known, 0 pass" in text
    assert "screen: 1 do not pass on no fiscal year and no 10-K in the last 18 months" in text
    assert "screen: 1 do not pass on no fiscal year known, but a 10-K in the last 18 months" in text
    page = next((tmp_path / "r").glob("*.html")).read_text(encoding="utf-8")
    assert "the newest fiscal year ended on or after 2025-06-27 (18 months before)" in page


def test_in_wsl_the_page_s_link_is_the_one_firefox_on_windows_opens(tmp_path: Path) -> None:
    # five slashes: with two, Firefox drops the host (the owner's first run)
    page = Path("/home/x/aetherspark-reports/screen-2026-12-27-20261227T201458Z.html")
    assert screen.wsl_link("Ubuntu-24.04", page) == (
        "file://///wsl.localhost/Ubuntu-24.04/home/x/aetherspark-reports/"
        "screen-2026-12-27-20261227T201458Z.html"
    )
    assert (
        screen.wsl_link("U", Path("/home/a b/r.html"))
        == "file://///wsl.localhost/U/home/a%20b/r.html"
    )
    facts = ("\n".join(GROWER) + "\n").encode()
    _, text = run_main(facts, b"", MOMENT, tmp_path / "r", "--wsl-distro", "Ubuntu-24.04")
    link = text.splitlines()[-1]
    assert link.startswith("screen: in Firefox, open file://///wsl.localhost/Ubuntu-24.04")
    assert link.endswith(next((tmp_path / "r").glob("*.html")).name)
    _, text = run_main(facts, b"", MOMENT, tmp_path / "s")
    assert "in Firefox" not in text
    with pytest.raises(SystemExit):
        run_main(facts, b"", MOMENT, tmp_path / "t", "--wsl-distro", "x/../y")


def test_the_order() -> None:
    def row(cik: int, rev: str, growth: str | None) -> Any:
        lines = [
            fy(cik, "2024-12-31", "2024-01-01"),
            fy(cik, "2023-12-31", "2023-01-01"),
            fact(cik, "revenue", "2024-01-01", "2024-12-31", "Revenues", rev),
        ]
        if growth is not None:
            lines.append(fact(cik, "revenue", "2023-01-01", "2023-12-31", "Revenues", growth))
        return screen.derive(company(lines))

    rows = [row(3, "100", "50"), row(1, "300", None), row(2, "200", "100")]
    assert [r.company.cik for r in sorted(rows, key=screen.sort_key("revenue"))] == [1, 2, 3]
    # growth: 100 % for 3, 100 % for 2 (a tie: by CIK), none known for 1 (last)
    assert [r.company.cik for r in sorted(rows, key=screen.sort_key("growth"))] == [2, 3, 1]


@pytest.mark.parametrize(
    "line",
    [
        "fy\t1\t2024-12-31\t2024-01-01",  # too few fields
        fact(1, "revenue", "2024-01-01", "2024-12-31", "NetIncomeLoss", "1"),  # not the figure's
        fact(1, "price", "2024-01-01", "2024-12-31", "Revenues", "1"),  # not a figure
        fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "1e9"),  # not a plain number
        fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "1").replace("10-K", "8-K"),
        "drop table\t1",
        "tenk\t1",  # too few fields
        "\t".join(["tenk", "1", "x"] + [""] * 8),  # a value where none belongs
        fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "1") + "\textra",
        fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "1")[:-1] + "G",  # not hex
    ],
)
def test_input_screen_sh_never_sends_is_refused(line: str) -> None:
    with pytest.raises(screen.Refused):
        parse([line])


@pytest.mark.parametrize("form", ["10-K", "10-Q", "10-K/A", "10-Q/A", "?"])
def test_every_form_the_query_sends_is_read_the_amended_ones_too(form: str) -> None:
    # the first real run (2026-12-27) was refused on a 10-K/A: the pattern had no "A"
    line = fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "1").replace("10-K", form)
    assert company([line]).facts[("revenue", "2024-12-31")].form == form


@pytest.mark.parametrize(
    "value", ["99999999999999999999999999999999.999999", "-99999999999999999999999999999999.999999"]
)
def test_the_largest_values_the_store_holds_are_read(value: str) -> None:
    # Decimal(38, 6): 32 digits before the point, 6 after
    line = fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", value)
    assert company([line]).facts[("revenue", "2024-12-31")].value == Decimal(value)


@pytest.mark.parametrize("value", ["1" * 33, "1.1234567"])
def test_a_value_the_store_cannot_hold_is_refused(value: str) -> None:
    with pytest.raises(screen.Refused):
        parse([fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", value)])


def test_a_figure_or_year_given_twice_is_refused() -> None:
    with pytest.raises(screen.Refused, match="twice"):
        parse([GROWER[3], GROWER[3]])
    with pytest.raises(screen.Refused, match="twice"):
        parse([GROWER[0], GROWER[0]])
    with pytest.raises(screen.Refused, match="twice"):
        parse([TENK, TENK])


def test_too_many_lines_are_refused_but_empty_ones_do_not_count() -> None:
    with pytest.raises(screen.Refused, match="more than"):
        parse(["x"] * (screen.MAX_LINES + 1))
    # the stream's last newline leaves an empty element: exactly the limit still passes the count
    assert parse([""] * (screen.MAX_LINES + 1)) == {}


def test_names_are_cleaned_and_unknown_companies_ignored() -> None:
    companies = parse(GROWER)
    screen.parse_names(["1\tA\x1b[31mB" + "x" * 200 + "\tABC,XYZ", "7\tNot Loaded\t"], companies)
    c = companies[1]
    assert c.name == "A?[31mB" + "x" * 73
    assert len(c.name) == screen.MAX_NAME
    assert c.tickers == "ABC,XYZ"
    assert 7 not in companies
    with pytest.raises(screen.Refused):
        screen.parse_names(["1\tname\tlower"], companies)


def test_the_report_escapes_filer_text_and_runs_nothing() -> None:
    companies = parse(GROWER)
    screen.parse_names(['1\t<script>alert("x")</script> & "Co"\t'], companies)
    rows = [screen.derive(companies[1])]
    page = screen.report_html(rows, screen.Criteria(), MOMENT, "revenue", 1, SINCE)
    assert "<script" not in page.lower()
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; &quot;Co&quot;" in page
    assert "default-src 'none'" in page  # no script, no request of its own
    assert "https://www.sec.gov/Archives/edgar/data/1/000000000125000001/" in page
    assert "1,440.0" in page  # USD millions


@pytest.mark.parametrize("name", ["=HYPERLINK(1)", "+1", "-1+1", "@SUM(1)"])
def test_a_name_a_spreadsheet_would_read_as_a_formula_is_text_in_the_csv(name: str) -> None:
    companies = parse(GROWER)
    screen.parse_names([f"1\t{name}\t"], companies)
    table = screen.report_csv([screen.derive(companies[1])])
    assert table.splitlines()[1].split(",")[1] == "'" + name


def test_main_writes_the_owner_s_files_and_prints_counts_only(tmp_path: Path) -> None:
    facts = ("\n".join(GROWER) + "\n").encode()
    code, text = run_main(facts, b"1\tGrower Co\tGRW\n", MOMENT, tmp_path / "r", "--growth", "10")
    assert code == 0
    assert "screen: 1 companies known, 1 pass" in text
    # The research values stay in the report: none reaches the terminal (the files' names, which
    # hold the time, aside)
    files_lines = ("screen: report", "screen: table")
    counts = "\n".join(line for line in text.splitlines() if not line.startswith(files_lines))
    for value in ("1440", "1,440", "20.0", "Grower", "GRW"):
        assert value not in counts
    files = sorted((tmp_path / "r").iterdir())
    assert [f.suffix for f in files] == [".csv", ".html"]
    if sys.platform != "win32":
        assert all(f.stat().st_mode & 0o777 == 0o600 for f in files)
    assert "1440000000" in files[0].read_text(encoding="utf-8")


def test_main_refuses_a_bad_moment_and_bad_input(tmp_path: Path) -> None:
    assert run_main(b"", b"", "now", tmp_path)[0] == 2
    assert run_main(b"not a line\n", b"", "2026-12-27 12:00:00", tmp_path / "x")[0] == 1
    assert not (tmp_path / "x").exists()


# The flags (decision 10)


def flag(label: str, rule: str, detail: str = "", rn: int = 1, acc: str = ACC) -> str:
    return "\t".join(["flag", "1", label, str(rn), rule, acc, detail])


def flagged(lines: list[str]) -> Any:  # GROWER's row, with these flags as screen.sh gives them
    r = screen.derive(company(GROWER))
    screen.parse_flags(["checked\t1", *lines], [r])
    return r


def test_the_flags_are_asked_for_the_figures_the_report_uses() -> None:
    r = screen.derive(company(GROWER))
    request = screen.flags_request(r)
    labels = [t.split("','")[0].lstrip("('[") for t in request.split("),(")]
    assert labels == [
        "revenue y0",
        "operating income y0",
        "revenue y1",
        "operating income y1",
        "revenue y2",
        "net income y0",
        "long-term debt y0",
        "equity y0",
    ]
    h = fact_hash(1, "revenue", "2024-12-31")
    assert request.startswith(f"[('revenue y0','{h}','{ACC}'),")
    assert request.endswith("')]")


def test_the_first_step_prints_the_requests_and_writes_nothing(tmp_path: Path) -> None:
    facts = ("\n".join(GROWER) + "\n").encode()
    code, text = run_main(facts, b"", MOMENT, tmp_path / "r", flags=None)
    assert code == 0
    cik, request = text.rstrip("\n").split("\t")
    assert cik == "1" and request == screen.flags_request(screen.derive(company(GROWER)))
    assert not (tmp_path / "r").exists()
    # a company that does not pass is not asked
    _, text = run_main(facts, b"", MOMENT, tmp_path / "r", "--growth", "21", flags=None)
    assert text == ""


def test_a_figure_s_flags_are_beside_it_in_the_page_and_the_table() -> None:
    r = flagged(
        [
            flag("revenue y0", "negative-value"),
            flag("revenue y0", "form-period", "10-K states Q4", rn=2),
            flag("operating income y0", "form-period", "10-K states Q4"),
        ]
    )
    page = screen.report_html([r], screen.Criteria(), MOMENT, "revenue", 1, SINCE)
    # the revenue's cell: marked, its tooltip names both
    assert "1,440.0</a>!</td>" in page
    assert "negative-value: a value that is never negative is negative, filing " + ACC in page
    assert "form-period: the filing&#x27;s form and fiscal period disagree (10-K states Q4)" in page
    # the operating income's, beside its margin; the others are not marked
    assert 'title="operating income flags: form-period' in page and "15.0 %!</td>" in page
    assert "1,200.0</a></td>" in page
    # the Flags column: two distinct flags
    assert ">2!</td>" in page
    row = next(csv.DictReader(io.StringIO(screen.report_csv([r]))))
    assert row["flags"] == (
        f"negative-value {ACC}: revenue y0; "
        f"form-period {ACC} (10-K states Q4): revenue y0, operating income y0"
    )


def test_without_flags_the_column_says_none() -> None:
    r = flagged([])
    assert '<td class="nr">none</td>' in screen.report_html(
        [r], screen.Criteria(), MOMENT, "revenue", 1, SINCE
    )
    row = next(csv.DictReader(io.StringIO(screen.report_csv([r]))))
    assert row["revenue_y0_source"] == "10-K " + ACC and row["flags"] == ""


def test_more_than_twenty_flags_end_in_one_line_that_counts_them() -> None:
    lines = [flag("revenue y0", "scale", f"x {n}", rn=n) for n in range(1, 21)]
    r = flagged([*lines, "flag\t1\trevenue y0\t21\tmore\t\t3 more"])
    assert screen.flag_text(r.flags["revenue y0"][-1]) == "3 more"
    assert len(r.flags["revenue y0"]) == 21


def test_a_flag_s_detail_is_unescaped_cleaned_and_escaped_in_the_page() -> None:
    # ClickHouse's TSV escapes a backslash and a quote; the query's detail is printable ASCII
    r = flagged([flag("revenue y0", "form-period", "10-K states <b>\\\\x\\'" + "y" * 200)])
    detail = r.flags["revenue y0"][0].detail
    assert detail.startswith("10-K states <b>\\x'y") and len(detail) == screen.MAX_DETAIL
    page = screen.report_html([r], screen.Criteria(), MOMENT, "revenue", 1, SINCE)
    assert "<b>" not in page and "&lt;b&gt;" in page


@pytest.mark.parametrize(
    "lines",
    [
        [],  # asked, not answered
        ["checked\t1", "checked\t1"],  # answered twice
        ["checked\t2"],  # not asked
        [flag("revenue y0", "scale"), "checked\t1"],  # a flag before its company's answer
        ["unchecked\t1", flag("revenue y0", "scale")],  # flags for one not checked
        ["checked\t1", flag("net income y1", "scale")],  # a figure not shown
        ["checked\t1", flag("revenue y0", "made-up-rule")],
        ["checked\t1", flag("revenue y0", "scale", acc="")],  # a flag without its filing
        ["checked\t1", flag("revenue y0", "more")],  # "more" with a filing
        ["checked\t1", flag("revenue y0", "scale", "a\tb")],  # a tab the query never sends
        ["checked\t1", flag("revenue y0", "scale", "\x1b[31m")],  # not printable
        ["checked\t1", "drop table"],
    ],
)
def test_flags_screen_sh_never_sends_are_refused(lines: list[str]) -> None:
    with pytest.raises(screen.Refused):
        screen.parse_flags(lines, [screen.derive(company(GROWER))])


def test_flags_not_checked_are_said_in_the_report_and_the_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    facts = ("\n".join(GROWER) + "\n").encode()
    code, _ = run_main(facts, b"", MOMENT, tmp_path / "r", flags=b"unchecked\t1\n")
    assert code == 1  # the report is written, and the exit says it is incomplete
    assert "screen: flags not checked for 1 of those that pass" in capsys.readouterr().err
    page = next((tmp_path / "r").glob("*.html")).read_text(encoding="utf-8")
    assert "not checked" in page
    table = next((tmp_path / "r").glob("*.csv")).read_text(encoding="utf-8")
    assert next(csv.DictReader(io.StringIO(table)))["flags"] == "not checked"
    # a figure whose fact hash has not its shape: never asked, so never silently without flags
    no_hash = [
        line.rsplit("\t", 1)[0] + "\t" if "\tRevenues\t1440" in line else line for line in GROWER
    ]
    r = screen.derive(company(no_hash))
    assert screen.flags_request(r) is None
    screen.parse_flags([], [r])
    assert not r.flags_checked


def test_the_terminal_counts_the_flagged_companies_without_their_flags(tmp_path: Path) -> None:
    facts = ("\n".join(GROWER) + "\n").encode()
    answer = ("checked\t1\n" + flag("revenue y0", "negative-value") + "\n").encode()
    code, text = run_main(facts, b"", MOMENT, tmp_path / "r", flags=answer)
    assert code == 0
    assert "screen: 1 of those that pass have flags" in text
    assert "negative-value" not in text and ACC not in text


# Membership on the date (decision 11)


def member(cik: int, flag: str, value: str = "900000000", acc: str = ACC) -> str:
    return "\t".join(["member", str(cik), "2024", value, flag, "2024-06-30", acc, "", "", "", ""])


def test_membership_is_read_and_attached_to_a_known_company_only() -> None:
    companies = parse([member(1, "1"), member(9, "1"), *GROWER])
    m = companies[1].member
    assert m == screen.Member("2024", Decimal(900000000), True, "2024-06-30", ACC)
    # a company named only by its float is not known: the counts do not change
    assert 9 not in companies
    assert parse(GROWER)[1].member is None


@pytest.mark.parametrize(
    "line",
    [
        member(1, "2"),  # neither 1 nor 0
        member(1, "1", value="1e9"),
        member(1, "1", acc="0000000001-25-00001"),
        member(1, "1").replace("2024-06-30", "2024-6-30"),
        member(1, "1") + "\t",
        member(1, "1")[:-1],
    ],
)
def test_a_membership_line_screen_sql_never_sends_is_refused(line: str) -> None:
    with pytest.raises(screen.Refused):
        parse([line, *GROWER])


def test_a_membership_given_twice_is_refused() -> None:
    with pytest.raises(screen.Refused, match="membership given twice"):
        parse([member(1, "1"), member(1, "0"), *GROWER])


def test_members_only_lets_through_members_on_the_date_only() -> None:
    k = screen.Criteria(members_only=True)
    assert screen.failures(screen.derive(company([member(1, "1"), *GROWER])), k, SINCE) == []
    not_member = screen.derive(company([member(1, "0", value="650000000"), *GROWER]))
    assert screen.failures(not_member, k, SINCE) == ["not a member on the date"]
    no_float = screen.derive(company(GROWER))
    assert screen.failures(no_float, k, SINCE) == ["not a member on the date"]
    # without the criterion, membership is shown only
    assert screen.failures(not_member, screen.Criteria(), SINCE) == []
    # a company that stopped filing is still counted alone
    assert screen.failures(not_member, k, "2025-01-01") == [
        "no fiscal year and no 10-K in the last 18 months"
    ]
    assert k.describe()[0].startswith("only members on the date (a public float of USD 700")


def test_the_member_column_in_the_page_and_the_table() -> None:
    rows = [
        screen.derive(company([member(1, "1"), *GROWER])),
        screen.derive(company([member(1, "0", value="650000000"), *GROWER])),
        screen.derive(company(GROWER)),
    ]
    page = screen.report_html(rows, screen.Criteria(), MOMENT, "revenue", 3, SINCE)
    assert "<th>FY end</th><th>Member</th>" in page
    assert (
        'title="public float USD 900,000,000 at 2024-06-30, fiscal year 2024, filing '
        f'{ACC}; a member with a public float of USD 700 million or more">'
        '<a href="https://www.sec.gov/Archives/edgar/data/1/000000000125000001/">yes</a></td>'
    ) in page
    assert ">no</a></td>" in page
    assert '<td class="nr">no float stated</td>' in page
    table = list(csv.DictReader(io.StringIO(screen.report_csv(rows))))
    assert [
        (t["member"], t["public_float"], t["float_date"], t["float_source"]) for t in table
    ] == [
        ("yes", "900000000", "2024-06-30", ACC),
        ("no", "650000000", "2024-06-30", ACC),
        ("no float stated", "", "", ""),
    ]


def test_main_takes_members_only_and_counts_the_members_that_pass(tmp_path: Path) -> None:
    facts = ("\n".join([member(1, "1"), *GROWER]) + "\n").encode()
    code, text = run_main(facts, b"", MOMENT, tmp_path / "r", "--members-only")
    assert code == 0
    assert "screen: 1 companies known, 1 pass" in text
    assert "screen: 1 of those that pass are members on the date" in text
    assert "900" not in text  # the float stays in the report
    facts = ("\n".join([member(1, "0", value="650000000"), *GROWER]) + "\n").encode()
    code, text = run_main(facts, b"", MOMENT, tmp_path / "s", "--members-only", flags=b"")
    assert code == 0
    assert "screen: 1 do not pass on not a member on the date" in text
    assert "screen: 0 of those that pass are members on the date" in text


# The house mapping (decision 12): the items and what they include come with the figures
BANK = [
    fy(1, "2024-12-31", "2024-01-01"),
    fy(1, "2023-12-31", "2023-01-01"),
    fact(1, "revenue", "2024-01-01", "2024-12-31", "RevenuesNetOfInterestExpense", "2000000000"),
    fact(1, "revenue", "2023-01-01", "2023-12-31", "RevenuesNetOfInterestExpense", "1800000000"),
    fact(1, "net income", "2024-01-01", "2024-12-31", "NetIncomeLoss", "500000000"),
    fact(
        1,
        "long-term debt",
        "2024-12-31",
        "2024-12-31",
        "LongTermDebtAndCapitalLeaseObligations",
        "1000000000",
    ),
    fact(1, "equity", "2024-12-31", "2024-12-31", "StockholdersEquity", "4000000000"),
]


def test_the_mapping_is_the_migration_s_and_starts_with_the_brief_s_lists() -> None:
    mapping = screen.parse_mapping(MAPPING)
    assert [p.name[:4] for p in _MAPPINGS] == ["0006", "0007", "0008"]
    assert mapping.version == VERSION == _MAPPINGS[-1].name[:4]  # each version its migration's
    assert set(mapping.items) == set(screen.FIGURES)
    assert [i for i, _ in mapping.items["revenue"]][:3] == [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
    ]
    assert mapping.note("revenue", "RevenuesNetOfInterestExpense") == "net of interest expense"
    assert mapping.note("revenue", "Revenues") == ""  # the plain figure
    assert mapping.note("revenue", "InterestAndDividendIncomeOperating") is None  # gross: never
    assert (
        mapping.note(
            "operating income",
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxes"
            "ExtraordinaryItemsNoncontrollingInterest",
        )
        is None
    )


def test_a_mapped_item_s_note_marks_its_value_and_says_what_it_includes() -> None:
    r = screen.derive(company(BANK))
    assert r.growth[0] == Decimal("11.1") and r.margin == [None] * 3  # no operating income
    assert r.net_margin == Decimal("25.0") and r.de == Decimal("0.25")
    page = screen.report_html([r], screen.Criteria(), MOMENT, "revenue", 1, SINCE, "", VERSION)
    assert (
        'title="RevenuesNetOfInterestExpense (net of interest expense); 2024-01-01 to 2024-12-31'
        in page
    )
    assert ">2,000.0</a>*</td>" in page
    assert (
        "LongTermDebtAndCapitalLeaseObligations (non-current only, includes finance leases)" in page
    )
    assert ">500.0</a></td>" in page  # NetIncomeLoss, the plain figure: no mark
    assert "the house mapping, version 0008" in page


# Version 0007: a partnership states its equity as partners' capital
PARTNERSHIP = [
    fy(1, "2024-12-31", "2024-01-01"),
    fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "700000000"),
    fact(1, "net income", "2024-01-01", "2024-12-31", "NetIncomeLoss", "70000000"),
    fact(1, "long-term debt", "2024-12-31", "2024-12-31", "LongTermDebt", "400000000"),
    fact(1, "equity", "2024-12-31", "2024-12-31", "PartnersCapital", "800000000"),
]


def test_a_partnership_s_capital_is_its_equity_marked_as_such() -> None:
    mapping = screen.parse_mapping(MAPPING)
    assert [i for i, _ in mapping.items["equity"]] == [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        "PartnersCapital",
        "PartnersCapitalIncludingPortionAttributableToNoncontrollingInterest",
    ]
    assert (
        mapping.note(
            "equity", "PartnersCapitalIncludingPortionAttributableToNoncontrollingInterest"
        )
        == "partners capital, includes noncontrolling interests"
    )
    assert mapping.note("equity", "LimitedPartnersCapitalAccount") is None  # a part: never
    r = screen.derive(company(PARTNERSHIP))
    assert r.de == Decimal("0.50") and r.net_margin == Decimal("10.0")
    page = screen.report_html([r], screen.Criteria(), MOMENT, "revenue", 1, SINCE, "", VERSION)
    assert 'title="PartnersCapital (partners capital); at 2024-12-31' in page
    assert ">800.0</a>*</td>" in page
    assert ">400.0</a></td>" in page  # LongTermDebt, the plain figure: no mark


# Version 0008: three more debt balances, after the three before them, each marked
def test_long_term_debt_s_six_items_in_order() -> None:
    mapping = screen.parse_mapping(MAPPING)
    assert [i for i, _ in mapping.items["long-term debt"]] == [
        "LongTermDebt",
        "LongTermDebtNoncurrent",
        "LongTermDebtAndCapitalLeaseObligations",
        "DebtInstrumentCarryingAmount",
        "DebtLongtermAndShorttermCombinedAmount",
        "DebtAndCapitalLeaseObligations",
    ]
    for never in ("DebtCurrent", "LongTermDebtFairValue", "SecuredDebt", "SeniorNotes"):
        assert mapping.note("long-term debt", never) is None  # not the balance, or a part


@pytest.mark.parametrize(
    ("debt_item", "note"),
    [
        ("DebtInstrumentCarryingAmount", "before discounts and issuance costs"),
        ("DebtLongtermAndShorttermCombinedAmount", "includes short-term debt"),
        ("DebtAndCapitalLeaseObligations", "includes short-term debt and finance leases"),
    ],
)
def test_a_debt_balance_of_version_0008_gives_debt_to_equity_marked(
    debt_item: str, note: str
) -> None:
    lines = [
        fy(1, "2024-12-31", "2024-01-01"),
        fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "450000000"),
        fact(1, "long-term debt", "2024-12-31", "2024-12-31", debt_item, "300000000"),
        fact(1, "equity", "2024-12-31", "2024-12-31", "StockholdersEquity", "600000000"),
    ]
    r = screen.derive(company(lines))
    assert r.de == Decimal("0.50")
    page = screen.report_html([r], screen.Criteria(), MOMENT, "revenue", 1, SINCE, "", VERSION)
    assert f'title="{debt_item} ({note}); at 2024-12-31' in page
    assert ">300.0</a>*</td>" in page


def test_an_item_the_mapping_does_not_count_as_the_figure_is_refused() -> None:
    gross = fact(
        1, "revenue", "2024-01-01", "2024-12-31", "InterestAndDividendIncomeOperating", "1"
    )
    with pytest.raises(screen.Refused, match="house mapping does not count"):
        parse([gross])
    other = fact(1, "revenue", "2024-01-01", "2024-12-31", "LongTermDebt", "1")  # another figure's
    with pytest.raises(screen.Refused, match="house mapping does not count"):
        parse([other])


def _without(lines: list[str], figure: str) -> list[str]:
    return [line for line in lines if line.split("\t")[2] != figure]


@pytest.mark.parametrize(
    "lines",
    [
        [],  # no mapping at all
        _without(MAPPING, "equity"),  # a figure without items
        [*MAPPING, item("cash", "instant", 3, "Cash", "", "0099")],  # two versions
        [*MAPPING, item("cash", "instant", 4, "Cash", "", VERSION)],  # a gap in the ranks
        [*MAPPING, item("cash", "instant", 1, "Cash", "", VERSION)],  # a rank twice
        [
            *MAPPING,
            item("cash", "instant", 3, "CashAndCashEquivalentsAtCarryingValue", "", VERSION),
        ],
        [*_without(MAPPING, "cash"), item("cash", "year", 1, "Cash", "", VERSION)],  # wrong kind
        [*MAPPING, item("price", "year", 1, "Price", "", VERSION)],  # not a figure
        [*MAPPING, item("cash", "instant", 3, "Cash", "Includes <b>", VERSION)],  # not a note
        [*MAPPING, item("cash", "instant", 3, "Cash", "", "6")],  # not a version
        [*MAPPING, item("cash", "instant", 3, "Cash", "", VERSION).replace("item\t0", "item\t1")],
    ],
)
def test_a_mapping_screen_sql_never_sends_is_refused(lines: list[str]) -> None:
    with pytest.raises(screen.Refused):
        screen.parse_facts([*lines, *GROWER])


def test_the_queries_take_their_items_from_the_mapping_only() -> None:
    # The rule exists once (decision 12): no query names a figure's item but the brief's Assets,
    # which dates the balance sheet and is no figure
    queries = ROOT / "deploy" / "compose" / "stack" / "clickhouse" / "queries"
    named = {
        name: set(re.findall(r"'us-gaap:[A-Za-z]+'", (queries / name).read_text(encoding="utf-8")))
        for name in ("screen.sql", "brief.sql", "screen-gaps.sql")
    }
    assert named == {
        "screen.sql": set(),
        "brief.sql": {"'us-gaap:Assets'"},
        "screen-gaps.sql": set(),
    }
    for name in named:
        assert "research.standard_items" in (queries / name).read_text(encoding="utf-8")


# What the mapping misses (decision 13): screen-gaps.sql's counts, on the terminal only
def gaps_lines(missing: dict[str, int], candidates: list[tuple[str, str, int]]) -> list[str]:
    lines = ["\t".join(["filers", "20", VERSION, ""])]
    lines += ["\t".join(["missing", f, str(missing.get(f, 0)), ""]) for f in screen.FIGURES]
    lines += ["\t".join(["gap", f, str(n), i]) for f, i, n in candidates]
    return lines


GAPS = gaps_lines(
    {"revenue": 4, "operating income": 11},
    [("revenue", "PremiumsEarnedNet", 1), ("revenue", "InterestAndDividendIncomeOperating", 2)],
)


def test_the_gaps_are_counted_by_figure_with_item_names_only() -> None:
    report = screen.gaps_report(screen.parse_gaps(GAPS), "2025-12-31")
    assert report == [
        "screen: as known on 2025-12-31 in New York, 20 companies filed a 10-K or 10-K/A in the "
        "last 18 months (house mapping 0008)",
        "screen: revenue: the newest of 4 states none of its items",
        "screen:   InterestAndDividendIncomeOperating: stated by 2 of them",  # the most first
        "screen:   PremiumsEarnedNet: stated by 1 of them",
        "screen: operating income: the newest of 11 states none of its items",
        "screen:   no other item by a name like it",
        "screen: net income: the newest of each states one of its items",
        "screen: operating cash flow: the newest of each states one of its items",
        "screen: cash: the newest of each states one of its items",
        "screen: long-term debt: the newest of each states one of its items",
        "screen: equity: the newest of each states one of its items",
    ]


def test_main_with_gaps_prints_the_counts_and_writes_nothing(tmp_path: Path) -> None:
    out = io.StringIO()
    data = ("\n".join(GAPS) + "\n").encode()
    args = ["--gaps-fd", str(pipe(data)), "--as-of", "2026-01-01 04:59:59.999"]
    assert screen.main([*args, "--day", "2025-12-31"], out=out) == 0
    assert (
        out.getvalue().splitlines()[1]
        == "screen: revenue: the newest of 4 states none of its items"
    )
    assert list(tmp_path.iterdir()) == []
    bad = ("\n".join(GAPS[1:]) + "\n").encode()  # no filers line
    args = [
        "--gaps-fd",
        str(pipe(bad)),
        "--as-of",
        "2026-01-01 04:59:59.999",
        "--day",
        "2025-12-31",
    ]
    assert screen.main(args, out=io.StringIO()) == 1


def test_the_report_s_steps_still_need_their_streams(tmp_path: Path) -> None:
    args = ["--as-of", MOMENT, "--day", MOMENT[:10], "--flags-wanted"]
    assert screen.main(args, out=io.StringIO()) == 2


@pytest.mark.parametrize(
    "lines",
    [
        GAPS[1:],  # no filers
        [GAPS[0], *GAPS],  # the filers twice
        [line for line in GAPS if not line.startswith("missing\tcash")],  # a figure not counted
        [*GAPS, GAPS[-1]],  # an item twice
        [*GAPS, *[f"gap\tcash\t0\tCash{c}" for c in "ABCDEFGHIJKLMNOPQRSTU"]],  # more than 20
        gaps_lines({"revenue": 1}, [("revenue", "PremiumsEarnedNet", 2)]),  # more than miss it
        gaps_lines({"revenue": 21}, []),  # more miss it than filed
        [*GAPS, "gap\trevenue\t1\tPremiums Earned"],  # not an item's name
        [*GAPS, "gap\tprice\t1\tPrice"],  # not a figure
        [*GAPS, "gap\trevenue\t1\tPremiums\tSCREEN BANK CO"],  # a company's name where none belongs
    ],
)
def test_gaps_screen_gaps_sql_never_sends_are_refused(lines: list[str]) -> None:
    with pytest.raises(screen.Refused):
        screen.parse_gaps(lines)
