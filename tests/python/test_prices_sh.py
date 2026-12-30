"""deploy/compose/stack/prices.sh purge (prices.md, decision 3) with a stand-in `docker`: what it
empties is the price folder and nothing else. The stack test of PR 2 found the log folder emptied
instead (the owner log's own local `dir` shadowed the script's), the prices left and "purged"
printed; these tests keep it from coming back. CI's stack test runs the real command."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "compose" / "stack" / "prices.sh"
BASH = shutil.which("bash")
FLOCK = shutil.which("flock")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None or FLOCK is None,
    reason="bash scripts run where the stack runs (Linux, with flock); CI runs these",
)

# The stand-in answers the purge's calls: ClickHouse runs, the pipeline does not, no set-aside
# volume unless VOLUMES lists one; every call is recorded
DOCKER = """#!/usr/bin/env bash
echo "$*" >>"$CALLS"
case "$*" in
    *"ps -q --status running pipeline"*) exit 0 ;;
    *"ps -q clickhouse"*) echo ch0123; exit 0 ;;
    *"config --format json"*) echo '{"name": "as-purge-test"}'; exit 0 ;;
    "volume ls -q") printf '%s' "${VOLUMES:-}"; exit 0 ;;
    *) exit 0 ;;
esac
"""


def _setup(tmp_path: Path) -> dict[str, str]:
    (tmp_path / "bin").mkdir()
    docker = tmp_path / "bin" / "docker"
    docker.write_text(DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    batch = tmp_path / "prices" / "20270104T050012Z-00000001"
    batch.mkdir(parents=True)
    (batch / "stocks.csv").write_text("made-up\n", encoding="utf-8")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "reload-20261230T000000Z.log").write_text("earlier\n", encoding="utf-8")
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "valuation-a.html").write_text("x\n", encoding="utf-8")
    (tmp_path / "reports" / "screen-a.html").write_text("x\n", encoding="utf-8")
    return {
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "CALLS": str(tmp_path / "calls"),
        "AETHERSPARK_PRICES_DIR": str(tmp_path / "prices"),
        "AETHERSPARK_LOG_DIR": str(tmp_path / "logs"),
        "AETHERSPARK_REPORTS_DIR": str(tmp_path / "reports"),
        "AETHERSPARK_SECRETS_DIR": str(tmp_path / "run" / "secrets"),
    }


def _purge(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    return subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(SCRIPT), "purge", *args],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
        check=False,
    )


def test_the_purge_empties_the_price_folder_and_nothing_else(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    done = _purge(env, "--yes")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "prices: purged; keep this record" in done.stdout
    assert list((tmp_path / "prices").iterdir()) == []
    # The log folder keeps the earlier logs and gets the purge's record
    logs = sorted(p.name for p in (tmp_path / "logs").iterdir())
    assert "reload-20261230T000000Z.log" in logs
    assert any(n.startswith("prices-purge-") for n in logs)
    assert f"the price folder {tmp_path / 'prices'}:" in done.stdout
    # Only the report that shows prices goes
    assert sorted(p.name for p in (tmp_path / "reports").iterdir()) == ["screen-a.html"]
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    assert "DROP DATABASE IF EXISTS prices SYNC" in calls


def test_a_set_aside_store_is_removed_and_named(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    env["VOLUMES"] = "other\nas-purge-test_clickhouse-data-before-restore\n"
    done = _purge(env, "--yes")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "as-purge-test_clickhouse-data-before-restore: removed" in done.stdout
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    assert "volume rm as-purge-test_clickhouse-data-before-restore" in calls
    assert "volume rm other" not in calls


def test_without_yes_a_folder_outside_the_policy_is_left_alone(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    done = _purge(env)
    assert done.returncode == 1
    assert "nothing deleted" in done.stderr
    assert (tmp_path / "prices" / "20270104T050012Z-00000001" / "stocks.csv").exists()
    assert not (tmp_path / "calls").exists() or "DROP" not in (tmp_path / "calls").read_text(
        encoding="utf-8"
    )


def test_a_folder_not_named_prices_is_never_emptied(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    other = tmp_path / "logs"
    env["AETHERSPARK_PRICES_DIR"] = str(other)
    done = _purge(env, "--yes")
    assert done.returncode == 1
    assert (other / "reload-20261230T000000Z.log").exists()
