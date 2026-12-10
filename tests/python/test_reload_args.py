"""deploy/compose/stack/reload.sh's list, before anything reaches a database: an empty list, a line
that is not an accession number and a filing named twice are refused with their own message, from a
list file and from `--all`. A stand-in `docker` answers the container lookups and, for `--all`, the
stored filings; it records any other call, and none may happen before the refusal. On 2026-12-10
(PR #201) `--all` read the list through a here-string, which made an empty list "line 1" and only
CI's stack test noticed."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "compose" / "stack" / "reload.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="bash scripts run where the stack runs (Linux); CI runs these",
)

# `compose ... ps -q <service>` names a container; `exec -i <pg> ...` reading SQL on stdin answers
# with $STORED (the `--all` query); every other call is recorded and fails
FAKE_DOCKER = """#!/bin/bash
if [ "$1" = compose ]; then
    for arg in "$@"; do [ "$arg" = -q ] && { echo container-id; exit 0; }; done
fi
if [ "$1" = exec ] && [ "$2" = -i ]; then
    cat >/dev/null
    printf '%s' "$STORED"
    exit 0
fi
printf '%s\\n' "$*" >> "$DOCKER_LOG"
exit 1
"""


def _run(tmp_path: Path, arg: str, stored: str = "") -> tuple[int, str, list[str]]:
    assert BASH is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    log = tmp_path / "docker.log"
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "DOCKER_LOG": str(log),
        "STORED": stored,
        "AETHERSPARK_LOG_DIR": str(tmp_path / "logs"),
        "AETHERSPARK_RAW_DIR": str(tmp_path / "raw"),
    }
    done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(SCRIPT), arg], env=env, capture_output=True, text=True, check=False
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done.returncode, done.stdout + done.stderr, calls


def _list(tmp_path: Path, content: str) -> str:
    path = tmp_path / "list.txt"
    path.write_text(content, encoding="utf-8")
    return str(path)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "the list is empty"),
        ("\n\n", "the list is empty"),  # only line ends
        ("\n0000320193-24-000123\n", "line 1 is not an accession number"),
        ("0000320193-24-000123 x\n", "line 1 is not an accession number"),
        ("0000320193-24-000123\n0000320193-24-000123\n", "the list names a filing twice"),
        ("0000320193-24-000123\n0000320193-24-000124", None),  # no end of line: both read
    ],
)
def test_a_list_file_is_checked_before_anything_else(
    tmp_path: Path, content: str, message: str | None
) -> None:
    status, out, calls = _run(tmp_path, _list(tmp_path, content))

    if message is None:
        assert "reload: 2 filings from" in out
    else:
        assert status == 1
        assert message in out
        assert calls == []


def test_all_with_nothing_stored_is_an_empty_list(tmp_path: Path) -> None:
    status, out, calls = _run(tmp_path, "--all", stored="")

    assert status == 1
    assert "the list is empty" in out
    assert calls == []


def test_all_reads_the_stored_filings(tmp_path: Path) -> None:
    _, out, _ = _run(tmp_path, "--all", stored="0000320193-24-000123\n0000320193-24-000124")

    assert "reload: 2 filings from every filing whose job has ended" in out
