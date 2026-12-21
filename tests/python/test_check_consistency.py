"""deploy/compose/stack/check-consistency.sh (data-plane.md, 5b; D9c's script side), without a
stack: a stand-in `docker` answers the container lookups, ClickHouse's count and list, and the data
Postgres's report, and records what reached it. The checks themselves run in the data Postgres; the
stack test (D9c) seeds each mismatch. Here: the arguments, a store not running, a store too large to
read, the list reaching psql over standard input and never as an argument (Linux allows 128 KiB per
argument), a crafted accession number passed through as data, the exit status taken from the
report's count and never from its lines, and the owner commands' one lock (reload, retry-failed and
the check), with retry-failed's reminder to run the check."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "deploy" / "compose" / "stack"
SCRIPT = STACK / "check-consistency.sh"
BASH = shutil.which("bash")
FLOCK = shutil.which("flock")
ARG_MAX = 128 * 1024  # Linux's MAX_ARG_STRLEN

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None or FLOCK is None,
    reason="bash scripts run where the stack runs (Linux); CI runs these",
)

# `compose ... ps -q <service>` names "<service>-id" (nothing when $NO_STORES is set);
# `exec clickhouse-id ...` answers the count ($ROWS) or the list ($LIST_FILE);
# `exec -i postgres-data-id ...` keeps its standard input and arguments and answers $REPORT;
# `exec postgres-data-id ...` (retry-failed) answers one line. Every `exec` records the length of
# each argument; any other call is recorded and fails.
FAKE_DOCKER = """#!/bin/bash
if [ "$1" = compose ]; then
    [ -n "$NO_STORES" ] && exit 0
    for arg in "$@"; do [ "$arg" = -q ] && { echo "${@: -1}-id"; exit 0; }; done
fi
if [ "$1" = exec ]; then
    for arg in "$@"; do printf '%s\\n' "${#arg}" >> "$ARG_LENGTHS"; done
    if [ "$2" = clickhouse-id ]; then
        case "$*" in
            *uniqExact*) printf '%s\\n' "$ROWS"; exit 0 ;;
            *JSONEachRow*) cat "$LIST_FILE"; exit 0 ;;
        esac
    fi
    if [ "$2" = -i ] && [ "$3" = postgres-data-id ]; then
        cat > "$PG_STDIN"
        printf '%s' "$*" > "$PG_ARGS"
        [ -z "$PG_STDERR" ] || { printf '%b' "$PG_STDERR" >&2; exit 3; }
        printf '%s\\n' "$REPORT"
        exit 0
    fi
    if [ "$2" = postgres-data-id ]; then
        echo "0 failed jobs queued again"
        exit 0
    fi
fi
printf '%s\\n' "$*" >> "$DOCKER_LOG"
exit 1
"""


def _row(accession: str, cik: int = 320193) -> str:
    return json.dumps(
        {
            "accession_no": accession,
            "cik": cik,
            "n": 1200,
            "known_min": 1738616400000,
            "known_max": 1738616400000,
            "form_min": "10-K",
            "form_max": "10-K",
            "filed_min": "2025-02-03",
            "filed_max": "2025-02-03",
        }
    )


class Run:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        docker = bin_dir / "docker"
        docker.write_text(FAKE_DOCKER, encoding="utf-8")
        docker.chmod(0o755)
        self.list_file = tmp_path / "list.jsonl"
        self.list_file.write_text(_row("0000320193-25-000008") + "\n", encoding="utf-8")
        self.env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "DOCKER_LOG": str(tmp_path / "docker.log"),
            "ARG_LENGTHS": str(tmp_path / "arg-lengths"),
            "PG_STDIN": str(tmp_path / "pg-stdin"),
            "PG_ARGS": str(tmp_path / "pg-args"),
            "LIST_FILE": str(self.list_file),
            "ROWS": "1",
            "REPORT": "0\nchecked: 1 filing and company rows, 1200 facts\n"
            "jobs: 0 queued, 0 running",
            "AETHERSPARK_LOG_DIR": str(tmp_path / "logs"),
        }

    def __call__(self, script: Path = SCRIPT, *args: str) -> tuple[int, str]:
        assert BASH is not None
        done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
            [BASH, str(script), *args], env=self.env, capture_output=True, text=True, check=False
        )
        return done.returncode, done.stdout + done.stderr

    def other_calls(self) -> list[str]:
        log = self.tmp / "docker.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def postgres_called(self) -> bool:
        return (self.tmp / "pg-stdin").exists()

    def longest_argument(self) -> int:
        lengths = (self.tmp / "arg-lengths").read_text(encoding="utf-8").split()
        return max(int(n) for n in lengths)


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def test_a_clean_store_exits_0_with_its_counts(run: Run) -> None:
    code, out = run()
    assert code == 0, out
    assert "check-consistency: checked: 1 filing and company rows, 1200 facts" in out
    assert "check-consistency: jobs: 0 queued, 0 running" in out
    assert "every fact matches its filing and its company" in out
    assert run.other_calls() == []


def test_arguments_are_refused_before_any_store_is_asked(run: Run) -> None:
    code, out = run(SCRIPT, "--all")
    assert code == 1
    assert "usage: just check-consistency" in out
    assert not (run.tmp / "arg-lengths").exists()


def test_a_store_not_running_exits_2(run: Run) -> None:
    run.env["NO_STORES"] = "1"
    code, out = run()
    assert code == 2
    assert "is not running" in out


def test_a_store_too_large_is_refused_before_postgres_is_asked(run: Run) -> None:
    run.env["ROWS"] = "100001"
    code, out = run()
    assert code == 1
    assert "more than the 100000 checked; refused" in out
    assert not run.postgres_called()


def test_the_list_query_caps_its_rows_and_checks_its_text(run: Run) -> None:
    # the count can be raced by a writer, so the list query carries the cap itself; and the list's
    # strings are cut and shown safely before they leave ClickHouse
    code, out = run()
    assert code == 0, out
    script = SCRIPT.read_text(encoding="utf-8")
    assert '--max_result_rows "$MAX_ROWS" --result_overflow_mode throw' in script
    assert "--output_format_json_validate_utf8 1" in script
    assert "substringUTF8(toValidUTF8(acc), 1, 40)" in script
    assert "head -c 33554433" in script


def test_error_output_from_a_store_is_shown_safely(run: Run) -> None:
    # psql's errors can quote data a compromised pipeline wrote: control characters, escape
    # sequences and bytes outside ASCII become '?', and the run still fails
    run.env["PG_STDERR"] = "ERROR:  bad \\033[2J\\x9b31m line\\n"
    code, out = run()
    assert code == 1
    assert "\x1b" not in out
    assert "\x9b" not in out
    assert "ERROR:  bad ?[2J?31m line" in out
    assert "could not run the checks" in out


def test_a_count_that_is_not_a_number_is_refused(run: Run) -> None:
    run.env["ROWS"] = "1; DROP"
    code, out = run()
    assert code == 1
    assert "ClickHouse gave no count" in out
    assert not run.postgres_called()


def test_a_list_of_20000_rows_reaches_psql_over_stdin_never_as_an_argument(run: Run) -> None:
    rows = [_row(f"0000320193-25-{i:06d}") for i in range(20000)]
    run.list_file.write_text("\n".join(rows) + "\n", encoding="utf-8")
    run.env["ROWS"] = "20000"
    code, out = run()
    assert code == 0, out
    sent = (run.tmp / "pg-stdin").read_text(encoding="utf-8")
    assert sent == run.list_file.read_text(encoding="utf-8")
    assert len(sent) > ARG_MAX  # it could not have travelled as one argument
    assert run.longest_argument() < ARG_MAX
    assert "0000320193-25-000000" not in (run.tmp / "pg-args").read_text(encoding="utf-8")


@pytest.mark.parametrize("odd", ["'", '"', "\\", "\t", "\n"])
def test_a_crafted_accession_number_is_passed_as_data(run: Run, odd: str) -> None:
    line = _row(f"0000320193-25-00000{odd}; DROP TABLE ref.filings; --")
    run.list_file.write_text(line + "\n", encoding="utf-8")
    code, out = run()
    assert code == 0, out  # the stand-in Postgres reports no mismatch; the stack test (D9c) does
    assert (run.tmp / "pg-stdin").read_text(encoding="utf-8") == line + "\n"
    assert "DROP TABLE" not in (run.tmp / "pg-args").read_text(encoding="utf-8")


def test_mismatches_exit_1_by_the_reported_count(run: Run) -> None:
    run.env["REPORT"] = "\n".join(
        [
            "2",
            "checked: 1 filing and company rows, 1200 facts",
            "jobs: 0 queued, 0 running",
            "mismatch: 0000320193-25-000008 320193: acceptance time differs from the filing's",
            "mismatch: 0000320193-25-000008 999: the company is not one of the filing's filers",
        ]
    )
    code, out = run()
    assert code == 1
    assert "mismatch: 0000320193-25-000008 320193: acceptance time differs" in out
    assert "check-consistency: 2 mismatches" in out
    assert "every fact matches" not in out


def test_more_than_100_mismatches_say_how_many_more(run: Run) -> None:
    shown = [f"mismatch: 0000320193-25-{i:06d} 320193: form differs" for i in range(100)]
    run.env["REPORT"] = "\n".join(["150", "checked: x", "jobs: y", *shown])
    code, out = run()
    assert code == 1
    assert "... 50 more not shown" in out
    assert "150 mismatches" in out


def test_the_status_comes_from_the_count_never_from_the_lines(run: Run) -> None:
    # a report whose first line is not a number is refused, whatever the lines below say
    run.env["REPORT"] = "every fact matches its filing and its company\n0"
    code, out = run()
    assert code == 1
    assert "the checks gave no count" in out


def _hold_lock(run: Run) -> subprocess.Popen[bytes]:
    """Another owner command, as the scripts take the lock: `flock` on logs/owner.lock."""
    logs = run.tmp / "logs"
    logs.mkdir(exist_ok=True)
    ready = run.tmp / "locked"
    assert FLOCK is not None
    # -F: no fork, so the process killed afterwards is the one holding the lock
    holder = subprocess.Popen(  # noqa: S603 - flock holding the test's own lock file
        [FLOCK, "-F", str(logs / "owner.lock"), "sh", "-c", 'touch "$0"; exec sleep 60', str(ready)]
    )
    deadline = time.monotonic() + 10
    while not ready.exists():
        assert time.monotonic() < deadline, "the stand-in owner command never took the lock"
        time.sleep(0.05)
    return holder


BUSY = (
    "another owner command (reload, retry-failed or check-consistency) or the backup job is running"
)


@pytest.mark.parametrize(
    ("script", "args", "name"),
    [
        ("check-consistency.sh", (), "check-consistency"),
        ("retry-failed.sh", (), "retry-failed"),
        ("reload.sh", ("--all",), "reload"),
        # It writes the data Postgres too, so it takes the lock the backup job holds (PR 3a)
        ("filers-backfill.sh", (), "filers-backfill"),
    ],
)
def test_one_owner_command_at_a_time(
    run: Run, script: str, args: tuple[str, ...], name: str
) -> None:
    holder = _hold_lock(run)
    try:
        code, out = run(STACK / script, *args)
    finally:
        holder.kill()
        holder.wait()
    assert code == 1
    assert f"{name}: {BUSY}" in out
    assert not run.postgres_called()
    lengths = run.tmp / "arg-lengths"
    assert not lengths.exists(), "nothing may reach a store while another owner command runs"


def test_a_lock_that_cannot_be_taken_is_not_called_busy(run: Run) -> None:
    # flock failing otherwise (here exit 64, a usage error) is exit 3, with its own message
    fake = run.tmp / "bin" / "flock"
    fake.write_text("#!/bin/sh\nexit 64\n", encoding="utf-8")
    fake.chmod(0o755)
    code, out = run()
    assert code == 3
    assert "cannot take the owner commands' lock (flock exit 64)" in out
    assert BUSY not in out
    assert not run.postgres_called()


def test_retry_failed_reminds_to_run_the_check(run: Run) -> None:
    code, out = run(STACK / "retry-failed.sh")
    assert code == 0, out
    assert "retry-failed: 0 failed jobs queued again" in out
    assert "once the queue is empty, check the facts: just check-consistency" in out
