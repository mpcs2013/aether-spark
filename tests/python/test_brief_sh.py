"""deploy/compose/stack/brief.sh (research-brief.md, WP4b.1) without a stack: a stand-in `docker`
answers the container lookups, the data Postgres's company and job lines and ClickHouse's four
queries (the moment, the figures, the valuation, the flags), and records every call. The queries
themselves run in the stack test (made-up and golden companies, tests/stack/brief/). Here: each
wrong argument
refused before any store is asked; read-only ClickHouse calls with the interactive limits and the
query files sent unchanged, every value only as a query parameter; the CIK and ticker reaching
psql as arguments, never inside its command text; the refusals (an unknown company, a ticker with
no or several companies); a figures' query refused (exit 1) and a flags' query refused (the
figures printed, "flags: not checked", exit 1); what the stores print cleaned before it reaches
the terminal."""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "compose" / "stack" / "brief.sh"
QUERIES = ROOT / "deploy" / "compose" / "stack" / "clickhouse" / "queries"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="bash scripts run where the stack runs (Linux); CI runs these",
)

# Every call is recorded: one line "CALL", then each argument base64-encoded on its own line (the
# SQL spans lines), then "END". `compose ... ps -q <service>` names "<service>-id" (nothing when
# $NO_STORES is set). `exec postgres-data-id ...` prints $PG_REPLY. `exec clickhouse-id ...`
# answers by the query it is given: the moment ($CH_HEADER), the figures ($CH_FIGURES, or fails
# when $CH_FIGURES_FAIL is set), the valuation ($CH_VALUATION, or fails when $CH_VALUATION_FAIL is
# set), the flags ($CH_FLAGS, or fails when $CH_FLAGS_FAIL is set).
FAKE_DOCKER = r"""#!/bin/bash
{
    echo CALL
    for arg in "$@"; do printf '%s' "$arg" | base64 -w0; echo; done
    echo END
} >> "$DOCKER_LOG"
if [ "$1" = compose ]; then
    [ -n "$NO_STORES" ] && exit 0
    echo "${@: -1}-id"; exit 0
fi
if [ "$1" = exec ] && [ "$2" = postgres-data-id ]; then printf '%b' "$PG_REPLY"; exit 0; fi
if [ "$1" = exec ] && [ "$2" = clickhouse-id ]; then
    case "$*" in
        *valuation_as_of*)
            if [ -n "$CH_VALUATION_FAIL" ]; then
                echo "Code: 159. TIMEOUT_EXCEEDED" >&2; exit 159
            fi
            printf '%b' "$CH_VALUATION"; exit 0 ;;
        *company_anomalies_as_of*)
            if [ -n "$CH_FLAGS_FAIL" ]; then
                printf 'Code: 241. MEMORY_LIMIT_EXCEEDED\033[31m\n' >&2; exit 241
            fi
            printf '%b' "$CH_FLAGS"; exit 0 ;;
        *facts_as_of*)
            if [ -n "$CH_FIGURES_FAIL" ]; then echo "Code: 159. TIMEOUT_EXCEEDED" >&2; exit 159; fi
            printf '%b' "$CH_FIGURES"; exit 0 ;;
        *"AS t"*) printf '%b' "$CH_HEADER"; exit 0 ;;
    esac
fi
exit 1
"""

HASH = "a" * 64
ACC = "0007654370-25-000001"
LABEL = "revenue FY ending 2024-12-31 (from 2024-01-01)"
FIGURE = (
    f"11\trevenue\tFY ending 2024-12-31 (from 2024-01-01)\t1,000,000,000\tUSD\tRevenues\t\t\t"
    f"10-K\t{ACC}\t2025-02-10 21:00:00\t{HASH}\n"
    "20\toperating income\tFY ending 2024-12-31\t\t\t\tnot reported\t\t\t\t\t\n"
)
NOW = "2025-07-01 03:59:59.999\\t2025-06-30 23:59:59.999"
# Made-up valuation lines (label, value, source or reason), as brief-valuation.sql gives them
VALUATION = (
    "close\t30 USD\tas traded on 2025-06-30 (BRFA; Sharadar, batch b1)\n"
    "market value\t60,000,000 USD\tshares times the close\n"
    "P/E\t\tnot meaningful: a loss\n"
)


def _escaped(text: str) -> str:
    return text.replace("\t", "\\t").replace("\n", "\\n")


def _clickhouse(calls: list[list[str]]) -> list[list[str]]:
    return [c for c in calls if c[:2] == ["exec", "clickhouse-id"]]


def _run(
    tmp_path: Path, *args: str, **env: str
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    log = tmp_path / "docker.log"
    log.write_text("", encoding="utf-8")
    environment = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "DOCKER_LOG": str(log),
        "PG_REPLY": "company\\t7654370\\tBrief Plain Co\\t1\\njobs\\t0\\n",
        "CH_HEADER": f"{NOW}\\t50\\n",
        "CH_FIGURES": _escaped(FIGURE),
        "CH_FLAGS": "",
        "CH_VALUATION": _escaped(VALUATION),
        "NO_STORES": "",
        "CH_FIGURES_FAIL": "",
        "CH_FLAGS_FAIL": "",
        "CH_VALUATION_FAIL": "",
    }
    environment.update(env)
    result = subprocess.run(  # noqa: S603 - the script under test, with fixed arguments
        [BASH or "bash", str(SCRIPT), *args],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls: list[list[str]] = []
    current: list[str] | None = None
    for line in log.read_text(encoding="utf-8").splitlines():
        if line == "CALL":
            current = []
        elif line == "END" and current is not None:
            calls.append(current)
            current = None
        elif current is not None:
            current.append(base64.b64decode(line).decode("utf-8", "replace"))
    return result, calls


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["-x"],
        ["'"],
        ["$(id)"],
        [";"],
        ["AAPL\nB"],
        ["\u0663"],  # an Arabic-Indic digit
        ["0"],
        ["12345678901"],
        ["AAPL", "2026-02-30"],
        ["AAPL", "2026-02-03T12:00:00"],
        ["AAPL", "2026-02-03 12:00:00Z"],
        ["AAPL", "2026-1-3"],
        ["AAPL", "2026-02-03", "extra"],
    ],
)
def test_a_wrong_call_is_refused_before_any_store_is_asked(tmp_path: Path, args: list[str]) -> None:
    result, calls = _run(tmp_path, *args)
    assert result.returncode == 2, result.stderr
    assert calls == []


def test_a_store_not_running_is_exit_2(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "7654370", NO_STORES="1")
    assert result.returncode == 2
    assert "not running" in result.stderr


def test_a_brief_reads_read_only_with_limits_and_every_value_as_a_parameter(
    tmp_path: Path,
) -> None:
    result, calls = _run(tmp_path, "7654370", "2025-06-30")
    assert result.returncode == 0, result.stderr
    ch = _clickhouse(calls)
    assert len(ch) == 4  # the moment, the figures, the valuation, the flags
    limits = [
        ("--readonly", "1"),
        ("--max_execution_time", "60"),
        ("--max_memory_usage", "2000000000"),
        ("--max_result_rows", "1000"),
        ("--result_overflow_mode", "throw"),
        ("--join_use_nulls", "0"),
    ]
    for call in ch:
        assert "-i" not in call
        for flag, value in limits:
            assert call[call.index(flag) + 1] == value
    header, figures, valuation, flags = (c[c.index("-q") + 1] for c in ch)
    for param in ["--param_kind=date", "--param_when=2025-06-30", "--param_cik=7654370"]:
        assert param in ch[0]
    assert "2025-06-30" not in header and "7654370" not in header
    # The query files are sent as they are (their last newline dropped), with only the format
    for sent, name in [
        (figures, "brief.sql"),
        (valuation, "brief-valuation.sql"),
        (flags, "brief-flags.sql"),
    ]:
        assert sent == (QUERIES / name).read_text(encoding="utf-8").rstrip("\n") + " FORMAT TSV"
    assert "--param_as_of=2025-07-01 03:59:59.999" in ch[1]
    for param in ["--param_as_of=2025-07-01 03:59:59.999", "--param_cik=7654370"]:
        assert param in ch[2]
    shown = [a for a in ch[3] if a.startswith("--param_shown=")]
    assert shown == [f"--param_shown=[('{LABEL}','{HASH}','{ACC}')]"]


def test_the_cik_and_ticker_reach_psql_as_arguments_only(tmp_path: Path) -> None:
    result, calls = _run(tmp_path, "brfa", "2025-06-30")
    assert result.returncode == 0, result.stderr
    pg = next(c for c in calls if c[:2] == ["exec", "postgres-data-id"])
    assert "-i" not in pg  # the script's standard input never reaches psql
    assert pg[-4] == "_"  # bash -c '...' _ SQL cik ticker
    assert pg[-2:] == ["0", "BRFA"]  # upper-cased, after the SQL, as $2 and $3
    command, sql = pg[pg.index("-c") + 1], pg[pg.index("_") + 1]
    assert "BRFA" not in command and "BRFA" not in sql
    assert '-v cik="$2" -v ticker="$3"' in command
    assert ":'ticker'" in sql and "BEGIN READ ONLY;" in sql
    assert "statement_timeout = '10s'" in sql
    assert "ticker BRFA (today's)" in result.stdout


def test_a_ticker_with_no_company_today_is_refused(tmp_path: Path) -> None:
    result, calls = _run(tmp_path, "BRFB", PG_REPLY="jobs\\t0\\n")
    assert result.returncode == 1
    assert "no company has the ticker BRFB today" in result.stderr
    assert not _clickhouse(calls)


def test_a_ticker_with_several_companies_is_refused_naming_them(tmp_path: Path) -> None:
    reply = "company\\t7654372\\tA\\t1\\ncompany\\t7654373\\tB\\t1\\njobs\\t0\\n"
    result, _ = _run(tmp_path, "BRFC", PG_REPLY=reply)
    assert result.returncode == 1
    assert "use one CIK: 7654372 7654373" in result.stderr


def test_an_unknown_cik_is_refused(tmp_path: Path) -> None:
    result, calls = _run(
        tmp_path,
        "7654389",
        PG_REPLY="company\\t7654389\\t-\\t0\\njobs\\t0\\n",
        CH_HEADER=f"{NOW}\\t0\\n",
    )
    assert result.returncode == 1
    assert "no company with CIK 7654389 is known" in result.stderr
    assert len(_clickhouse(calls)) == 1  # the moment only


def test_a_cik_outside_the_universe_with_facts_is_shown_so_labelled(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "7654381", PG_REPLY="company\\t7654381\\t-\\t0\\njobs\\t2\\n")
    assert result.returncode == 0, result.stderr
    assert "brief: (no name recorded) (CIK 7654381, not in the universe)" in result.stdout
    assert "2 jobs queued or running: figures may be incomplete" in result.stdout


def test_a_refused_figures_query_is_exit_1(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "7654370", CH_FIGURES_FAIL="1")
    assert result.returncode == 1
    assert "the figures' query was refused" in result.stderr


def test_a_refused_flags_query_still_prints_the_figures_and_says_so(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "7654370", CH_FLAGS_FAIL="1")
    assert result.returncode == 1
    assert "1,000,000,000 USD" in result.stdout
    assert "flags: not checked" in result.stdout
    assert "\x1b" not in result.stderr  # the store's message is cleaned too


def test_flags_are_listed_beside_their_figure(tmp_path: Path) -> None:
    flags = f"{LABEL}\\t1\\tnegative-value\\t{ACC}\\t\\n"
    result, _ = _run(tmp_path, "7654370", CH_FLAGS=flags)
    assert result.returncode == 0, result.stderr
    assert f"  {LABEL}: negative-value {ACC}" in result.stdout


# --- The valuation (prices.md, section 4; WP4b.3 PR 4a): in the table only, each line marked ---


def test_the_valuation_follows_the_figures_each_line_marked(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "7654370", "2025-06-30")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    marked = [line for line in lines if line.startswith("valuation ")]
    assert len(marked) == 3
    assert marked[0].split()[:4] == ["valuation", "close", "30", "USD"]
    assert marked[0].endswith("as traded on 2025-06-30 (BRFA; Sharadar, batch b1)")
    assert marked[2].endswith("not meaningful: a loss")
    figure = next(i for i, line in enumerate(lines) if "1,000,000,000 USD" in line)
    flags = next(i for i, line in enumerate(lines) if line.startswith("flags:"))
    assert figure < lines.index(marked[0]) and lines.index(marked[-1]) < flags


def test_a_refused_valuation_query_still_prints_the_rest_and_is_exit_1(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "7654370", CH_VALUATION_FAIL="1")
    assert result.returncode == 1
    assert "1,000,000,000 USD" in result.stdout
    assert "valuation: not computed (the query was refused, over its limits?)" in result.stdout
    assert "flags: none" in result.stdout


def test_a_refused_valuation_query_is_exit_1_with_no_figure_shown_too(tmp_path: Path) -> None:
    empty = "20\toperating income\tFY ending 2024-12-31\t\t\t\tnot reported\t\t\t\t\t\n"
    result, _ = _run(tmp_path, "7654370", CH_FIGURES=_escaped(empty), CH_VALUATION_FAIL="1")
    assert result.returncode == 1
    assert "flags: none (no figure shown)" in result.stdout


def test_the_records_hold_no_valuation_and_ask_for_none(tmp_path: Path) -> None:
    # The advisor refuses a record it does not know; it gets the ratios alone with PR 4c, never
    # the close or the market value (T13)
    result, calls = _run(tmp_path, "--tsv", "7654370", "2025-06-30")
    assert result.returncode == 0, result.stderr
    assert not any("valuation_as_of" in " ".join(c) for c in _clickhouse(calls))
    assert "valuation" not in result.stdout and "Sharadar" not in result.stdout


def test_the_valuation_lines_are_cleaned(tmp_path: Path) -> None:
    hostile = "close\t30 USD\tas traded (\\033[31mX\\r)\n"
    result, _ = _run(tmp_path, "7654370", CH_VALUATION=_escaped(hostile))
    assert result.returncode == 0, result.stderr
    assert "\x1b" not in result.stdout and "\r" not in result.stdout
    assert "as traded (?[31mX?)" in result.stdout


def test_what_the_stores_print_is_cleaned(tmp_path: Path) -> None:
    hostile = "Brief\\033[31m Co\\r"
    figures = _escaped(FIGURE.replace("Revenues", "Rev\x1b]0;x\x07enues"))
    reply = f"company\\t7654370\\t{hostile}\\t1\\njobs\\t0\\n"
    result, _ = _run(tmp_path, "7654370", PG_REPLY=reply, CH_FIGURES=figures)
    assert result.returncode == 0, result.stderr
    for control in ["\x1b", "\r", "\x07"]:
        assert control not in result.stdout
    assert "Brief?[31m Co?" in result.stdout
    assert "Rev?]0;x?enues" in result.stdout


def test_a_figure_of_the_wrong_shape_is_never_sent_back_and_never_silently_unchecked(
    tmp_path: Path,
) -> None:
    figures = _escaped(FIGURE.replace(HASH, "z" * 64))
    result, calls = _run(tmp_path, "7654370", CH_FIGURES=figures)
    assert result.returncode == 1
    assert "1,000,000,000 USD" in result.stdout
    assert "flags: not checked for 1 figures (an unexpected accession number or fact hash)" in (
        result.stdout
    )
    assert len(_clickhouse(calls)) == 3  # no flags query: nothing well shaped to send


def test_one_figure_of_the_wrong_shape_beside_a_good_one(tmp_path: Path) -> None:
    second = FIGURE.splitlines()[0].replace("11\t", "12\t").replace("2024-12-31", "2023-12-31")
    figures = _escaped(FIGURE + second.replace(ACC, "0007654370-25-00000?") + "\n")
    result, calls = _run(tmp_path, "7654370", CH_FIGURES=figures)
    assert result.returncode == 1
    assert "flags: none" in result.stdout  # the good one was checked
    assert "flags: not checked for 1 figures" in result.stdout
    assert len(_clickhouse(calls)) == 4


def test_a_moment_is_passed_as_given(tmp_path: Path) -> None:
    result, calls = _run(tmp_path, "7654370", "2025-06-30T21:00:00.5Z")
    assert result.returncode == 0, result.stderr
    first = _clickhouse(calls)[0]
    assert "--param_kind=moment" in first
    assert "--param_when=2025-06-30T21:00:00.5Z" in first


def test_no_date_means_now(tmp_path: Path) -> None:
    result, calls = _run(tmp_path, "7654370")
    assert result.returncode == 0, result.stderr
    first = _clickhouse(calls)[0]
    assert "--param_kind=now" in first and "--param_when=" in first


def test_nothing_is_logged() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    for name in ["owner-log.sh", "owner_logged", "logs/"]:
        assert name not in text


# --tsv, the advisor's machine mode (advisor-slice.md): typed records on standard output only


def _records(stdout: str) -> list[list[str]]:
    return [line.split("\t") for line in stdout.splitlines()]


def test_tsv_gives_typed_records_and_their_count(tmp_path: Path) -> None:
    flags = f"{LABEL}\\t1\\tnegative-value\\t{ACC}\\tbelow 0\\n"
    result, calls = _run(tmp_path, "--tsv", "7654370", "2025-06-30", CH_FLAGS=flags)
    assert result.returncode == 0, result.stderr
    records = _records(result.stdout)
    assert [r[0] for r in records] == ["header", "fact", "fact", "flag", "end"]
    assert records[0] == [
        "header",
        "Brief Plain Co",
        "7654370",
        "-",
        "2025-07-01 03:59:59",
        "2025-06-30 23:59:59",
        "1",
        "0",
    ]
    assert records[1][1:] == FIGURE.splitlines()[0].split("\t")
    assert len(records[2]) == 13
    assert records[3] == ["flag", LABEL, "1", "negative-value", ACC, "below 0"]
    assert records[4] == ["end", "2", "1"]
    assert result.stderr == ""
    # The same reads as the table: read-only, limits, values as parameters
    assert all("--readonly" in c for c in _clickhouse(calls))


def test_tsv_header_with_a_ticker_and_outside_the_universe(tmp_path: Path) -> None:
    reply = "company\\t7654370\\tBrief Plain Co\\t0\\njobs\\t4\\n"
    result, _ = _run(tmp_path, "--tsv", "brfa", PG_REPLY=reply)
    assert result.returncode == 0, result.stderr
    header = _records(result.stdout)[0]
    assert header[3] == "BRFA" and header[6] == "0" and header[7] == "4"


def test_tsv_without_flags_still_ends_with_its_count(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "--tsv", "7654370")
    assert result.returncode == 0, result.stderr
    assert _records(result.stdout)[-1] == ["end", "2", "0"]


def test_tsv_with_no_figure_valued_ends_with_its_count(tmp_path: Path) -> None:
    empty = "20\toperating income\tno fiscal year known\t\t\t\tnot reported\t\t\t\t\t\n"
    result, calls = _run(tmp_path, "--tsv", "7654370", CH_FIGURES=_escaped(empty))
    assert result.returncode == 0, result.stderr
    assert _records(result.stdout)[-1] == ["end", "1", "0"]
    assert len(_clickhouse(calls)) == 2


def test_tsv_refuses_a_figures_line_of_the_wrong_shape(tmp_path: Path) -> None:
    short = FIGURE.splitlines()[0].rsplit("\t", 1)[0] + "\n"
    result, _ = _run(tmp_path, "--tsv", "7654370", CH_FIGURES=_escaped(short))
    assert result.returncode == 1
    assert result.stdout == ""
    assert "the figures' query gave a line of the wrong shape" in result.stderr


def test_tsv_refuses_a_flags_line_of_the_wrong_shape(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "--tsv", "7654370", CH_FLAGS=f"{LABEL}\\t1\\tscale\\n")
    assert result.returncode == 1
    assert "end\t" not in result.stdout
    assert "the flags' query gave a line of the wrong shape" in result.stderr


def test_tsv_a_refused_flags_query_gives_no_end_line_and_says_so_on_stderr(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "--tsv", "7654370", CH_FLAGS_FAIL="1")
    assert result.returncode == 1
    assert "end\t" not in result.stdout and "flags:" not in result.stdout
    assert "flags: not checked" in result.stderr


def test_tsv_an_unchecked_figure_gives_no_end_line(tmp_path: Path) -> None:
    figures = _escaped(FIGURE.replace(HASH, "z" * 64))
    result, _ = _run(tmp_path, "--tsv", "7654370", CH_FIGURES=figures)
    assert result.returncode == 1
    assert "end\t" not in result.stdout
    assert "not checked for 1 figures" in result.stderr


def test_tsv_refusals_keep_their_status_and_give_no_record(tmp_path: Path) -> None:
    unknown = "company\\t7654389\\t-\\t0\\njobs\\t0\\n"
    result, _ = _run(tmp_path, "--tsv", "7654389", PG_REPLY=unknown, CH_HEADER=f"{NOW}\\t0\\n")
    assert result.returncode == 1 and result.stdout == ""
    for args in (["--tsv"], ["--tsv", "--tsv", "7654370"], ["--tsv", "7654370", "2026-02-30"]):
        result, calls = _run(tmp_path, *args)
        assert result.returncode == 2 and result.stdout == "", args
        assert not calls


def test_tsv_records_are_cleaned(tmp_path: Path) -> None:
    reply = "company\\t7654370\\tBrief\\033[31m Co\\r\\t1\\njobs\\t0\\n"
    result, _ = _run(tmp_path, "--tsv", "7654370", PG_REPLY=reply)
    assert result.returncode == 0, result.stderr
    assert "\x1b" not in result.stdout and "\r" not in result.stdout
    assert _records(result.stdout)[0][1] == "Brief?[31m Co?"
