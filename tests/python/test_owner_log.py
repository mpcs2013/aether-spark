"""deploy/compose/stack/owner-log.sh: the owner's one-off commands (filers-backfill.sh, later
`just reload`) show their output and keep it in a log file, with the command's exit status. On
2026-12-03 the backfill's 4 failures scrolled out of the terminal and their reasons were lost."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "deploy" / "compose" / "stack" / "owner-log.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="bash scripts run where the stack runs (Linux); CI runs these",
)


def _run(log_dir: Path, *command: str) -> subprocess.CompletedProcess[str]:
    # As the callers use it: strict mode, the helper sourced, its status the script's
    assert BASH is not None
    script = f'set -euo pipefail; . "{HELPER}"; owner_logged demo "$@"'
    return subprocess.run(  # noqa: S603 - the test's own commands, no shell input from outside
        [BASH, "-c", script, "owner-log-test", *command],
        env={**os.environ, "AETHERSPARK_LOG_DIR": str(log_dir)},
        capture_output=True,
        text=True,
        check=False,
    )


def _logs(log_dir: Path) -> list[Path]:
    return sorted(log_dir.glob("demo-*.log"))


def test_output_is_shown_and_kept_with_both_streams(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    done = _run(logs, "bash", "-c", "echo progress; echo 'a warning' >&2; echo 'the end line'")
    assert done.returncode == 0
    assert done.stdout.splitlines() == ["progress", "a warning", "the end line"]
    [log] = _logs(logs)
    assert log.read_text().splitlines() == ["progress", "a warning", "the end line"]
    assert done.stderr.strip() == f"demo: exit 0; the full output is in {log}"


def test_the_log_and_its_folder_are_the_owners_only(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    assert _run(logs, "true").returncode == 0
    [log] = _logs(logs)
    assert stat.S_IMODE(logs.stat().st_mode) == 0o700
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


@pytest.mark.parametrize("status", [1, 2])
def test_the_commands_exit_status_is_kept_and_the_log_written(tmp_path: Path, status: int) -> None:
    logs = tmp_path / "logs"
    done = _run(logs, "bash", "-c", f"echo 'left at version 1: x'; exit {status}")
    assert done.returncode == status
    [log] = _logs(logs)
    assert log.read_text() == "left at version 1: x\n"
    assert f"demo: exit {status}; the full output is in {log}" in done.stderr


def test_runs_within_one_second_each_keep_their_own_log(tmp_path: Path) -> None:
    # PR #186: the stack test's `just reload` runs followed each other within one second on CI,
    # and every run after the first was refused
    logs = tmp_path / "logs"
    for n in range(3):
        done = _run(logs, "echo", f"run {n}")
        assert done.returncode == 0, done.stderr
    found = _logs(logs)
    assert len(found) == 3
    assert sorted(log.read_text() for log in found) == ["run 0\n", "run 1\n", "run 2\n"]


def test_an_earlier_log_is_never_written_over(tmp_path: Path) -> None:
    # Logs already there for every second the helper may try: it refuses and keeps them
    logs = tmp_path / "logs"
    logs.mkdir(mode=0o700)
    now = datetime.now(UTC)
    taken = [logs / f"demo-{now + timedelta(seconds=s):%Y%m%dT%H%M%SZ}.log" for s in range(-1, 6)]
    for log in taken:
        log.write_text("an earlier run\n")
    marker = tmp_path / "ran"
    done = _run(logs, "touch", str(marker))
    assert done.returncode == 3
    assert not marker.exists()
    assert "(or it exists already); nothing was run" in done.stderr
    assert all(log.read_text() == "an earlier run\n" for log in taken)
    assert _logs(logs) == sorted(taken)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root writes anywhere")
def test_a_folder_it_cannot_write_runs_nothing(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    marker = tmp_path / "ran"
    done = _run(locked / "logs", "touch", str(marker))
    assert done.returncode == 3
    assert not marker.exists()
    assert "cannot write its log" in done.stderr
