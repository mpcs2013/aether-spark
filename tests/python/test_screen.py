"""deploy/compose/stack/screen.py, the screener's program (docs/architecture/screener.md; WP4b.2):
the fiscal years as the brief finds them, the derived values in decimal, the criteria (a figure not
reported never passes one), the order, the refusals of input screen.sh never sends, and a report
that escapes filer text and keeps research values out of the terminal. The stack test runs it on
real stores through screen.sh."""

from __future__ import annotations

import importlib.util
import io
import os
import sys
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
    return "\t".join(["fy", str(cik), end, start] + [""] * 6)


TENK = "\t".join(["tenk", "1"] + [""] * 8)  # company 1 filed a 10-K in the recent months


def fact(cik: int, figure: str, start: str, end: str, item: str, value: str, acc: str = "") -> str:
    acc = acc or f"{cik:010d}-25-000001"
    return "\t".join(
        ["fact", str(cik), figure, start, end, item, value, "10-K", acc, "2025-02-10 21:00:00"]
    )


def company(lines: list[str]) -> Any:  # screen.Company: loaded from its path, so mypy sees Any
    companies = screen.parse_facts(lines)
    assert len(companies) == 1
    return next(iter(companies.values()))


def pipe(data: bytes) -> int:
    r, w = os.pipe()
    os.write(w, data)
    os.close(w)
    return r


def run_main(facts: bytes, names: bytes, as_of: str, out_dir: Path, *extra: str) -> tuple[int, str]:
    out = io.StringIO()
    args = ["--facts-fd", str(pipe(facts)), "--names-fd", str(pipe(names))]
    args += ["--as-of", as_of, "--out-dir", str(out_dir), *extra]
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
    code, text = run_main(facts, b"", "2026-12-27 12:00:00", tmp_path / "r")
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
        "\t".join(["tenk", "1", "x"] + [""] * 7),  # a value where none belongs
        fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", "1") + "\textra",
    ],
)
def test_input_screen_sh_never_sends_is_refused(line: str) -> None:
    with pytest.raises(screen.Refused):
        screen.parse_facts([line])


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
        screen.parse_facts([fact(1, "revenue", "2024-01-01", "2024-12-31", "Revenues", value)])


def test_a_figure_or_year_given_twice_is_refused() -> None:
    with pytest.raises(screen.Refused, match="twice"):
        screen.parse_facts([GROWER[3], GROWER[3]])
    with pytest.raises(screen.Refused, match="twice"):
        screen.parse_facts([GROWER[0], GROWER[0]])
    with pytest.raises(screen.Refused, match="twice"):
        screen.parse_facts([TENK, TENK])


def test_too_many_lines_are_refused_but_empty_ones_do_not_count() -> None:
    with pytest.raises(screen.Refused, match="more than"):
        screen.parse_facts(["x"] * (screen.MAX_LINES + 1))
    # the stream's last newline leaves an empty element: exactly the limit still passes the count
    assert screen.parse_facts([""] * (screen.MAX_LINES + 1)) == {}


def test_names_are_cleaned_and_unknown_companies_ignored() -> None:
    companies = screen.parse_facts(GROWER)
    screen.parse_names(["1\tA\x1b[31mB" + "x" * 200 + "\tABC,XYZ", "7\tNot Loaded\t"], companies)
    c = companies[1]
    assert c.name == "A?[31mB" + "x" * 73
    assert len(c.name) == screen.MAX_NAME
    assert c.tickers == "ABC,XYZ"
    assert 7 not in companies
    with pytest.raises(screen.Refused):
        screen.parse_names(["1\tname\tlower"], companies)


def test_the_report_escapes_filer_text_and_runs_nothing() -> None:
    companies = screen.parse_facts(GROWER)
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
    companies = screen.parse_facts(GROWER)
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
