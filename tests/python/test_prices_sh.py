"""deploy/compose/stack/prices.sh with a stand-in `docker`. purge (prices.md, decision 3): what it
empties is the price folder and nothing else. The stack test of PR 2 found the log folder emptied
instead (the owner log's own local `dir` shadowed the script's), the prices left and "purged"
printed; these tests keep it from coming back. fetch (section 1, PR 3): the store's contents
decide the job's command, full or the increment's three dates. CI's stack test runs both for
real."""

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
empty='0\\t1970-01-01\\t1970-01-01\\t1970-01-01'
queued='price job: batch 20270104T050012Z-0000000a queued'
case "$*" in
    *"ps -q --status running pipeline"*) exit 0 ;;
    *"ps -q clickhouse"*) echo ch0123; exit 0 ;;
    *"config --format json"*) echo '{"name": "as-purge-test"}'; exit 0 ;;
    *"clickhouse-client"*"--readonly 1"*) printf "${STATE:-$empty}\\n"; exit 0 ;;
    *"run --rm"*"price-job"*) echo "$queued"; exit "${JOB_EXIT:-0}" ;;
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


# ---- fetch (prices.md, section 1; PR 3): what the store holds decides the job's command ----


def _fetch(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    return subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(SCRIPT), "fetch", *args],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
        check=False,
    )


def _with_key(env: dict[str, str]) -> dict[str, str]:
    secrets = Path(env["AETHERSPARK_SECRETS_DIR"])
    secrets.mkdir(parents=True)
    (secrets / "price-api-key").write_text("made-up-key-0001\n", encoding="utf-8")
    return env


def _job_call(tmp_path: Path) -> str:
    calls = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()
    runs = [c for c in calls if "run --rm" in c]
    assert len(runs) == 1, calls
    return runs[0]


def test_without_the_key_fetch_names_how_to_enter_it_and_runs_nothing(tmp_path: Path) -> None:
    done = _fetch(_setup(tmp_path))
    assert done.returncode == 2
    assert "just secrets enter price-api-key" in done.stderr
    calls = tmp_path / "calls"
    assert not calls.exists() or "run --rm" not in calls.read_text(encoding="utf-8")


def test_an_empty_store_fetches_the_full_history(tmp_path: Path) -> None:
    done = _fetch(_with_key(_setup(tmp_path)))
    assert done.returncode == 0, done.stdout + done.stderr
    assert _job_call(tmp_path).endswith("price-job fetch full")
    assert "the price store holds no prices: the full history" in done.stdout
    # The run's output went into the owner log too; the batch folder was left alone
    assert any(p.name.startswith("prices-fetch-") for p in (tmp_path / "logs").iterdir())
    assert (tmp_path / "prices" / "20270104T050012Z-00000001" / "stocks.csv").exists()


def test_a_store_with_prices_fetches_an_increment_from_its_dates(tmp_path: Path) -> None:
    env = _with_key(_setup(tmp_path))
    env["STATE"] = "12\\t2026-12-30\\t2026-12-29\\t2026-06-30"
    done = _fetch(env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert _job_call(tmp_path).endswith("price-job fetch since 2026-12-30 2026-12-29 2026-06-30")
    assert "--readonly 1" in (tmp_path / "calls").read_text(encoding="utf-8")


def test_an_empty_table_beside_stored_prices_asks_from_the_first_trade_date(tmp_path: Path) -> None:
    env = _with_key(_setup(tmp_path))
    env["STATE"] = "12\\t1970-01-01\\t2026-12-29\\t1970-01-01"
    done = _fetch(env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert _job_call(tmp_path).endswith("price-job fetch since 1997-12-31 2026-12-29 1997-12-31")


def test_a_refused_run_is_reported_with_the_jobs_status(tmp_path: Path) -> None:
    env = _with_key(_setup(tmp_path))
    env["JOB_EXIT"] = "1"
    done = _fetch(env)
    assert done.returncode == 1
    assert "prices: NOT fetched (the job's exit status 1)" in done.stdout


def test_the_stand_in_api_is_passed_only_through_its_switch(tmp_path: Path) -> None:
    env = _with_key(_setup(tmp_path))
    done = _fetch(env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Prices__ApiBase" not in _job_call(tmp_path)
    (tmp_path / "calls").unlink()
    root = tmp_path / "stand-in-root.crt"
    root.write_text("made-up root\n", encoding="utf-8")
    env["AETHERSPARK_PRICES_STAND_IN"] = "https://api.prices.test/v1.0/data/"
    env["AETHERSPARK_PRICES_STAND_IN_ROOT"] = str(root)
    done = _fetch(env)
    assert done.returncode == 0, done.stdout + done.stderr
    call = _job_call(tmp_path)
    # Through the proxy (the stack's own setting is kept), with the stand-in's root for .test only
    assert "-e Prices__ApiBase=https://api.prices.test/v1.0/data/ -e Prices__RowLimit=4" in call
    root_mount = f"-v {root}:/stand-in/root.crt:ro"
    assert f"-e Prices__ApiRootCertificateFile=/stand-in/root.crt {root_mount}" in call
    assert "Prices__Proxy" not in call


def test_the_stand_in_api_needs_its_root(tmp_path: Path) -> None:
    env = _with_key(_setup(tmp_path))
    env["AETHERSPARK_PRICES_STAND_IN"] = "https://api.prices.test/v1.0/data/"
    env["AETHERSPARK_PRICES_STAND_IN_ROOT"] = str(tmp_path / "missing.crt")
    done = _fetch(env)
    assert done.returncode == 1
    assert "a stand-in API needs its root" in done.stdout
    calls = tmp_path / "calls"
    assert not calls.exists() or "run --rm" not in calls.read_text(encoding="utf-8")


OVERLAY = ROOT / "tests" / "stack" / "compose.test.yaml"


@pytest.mark.parametrize("given", ["tests/stack/compose.test.yaml", str(OVERLAY)])
def test_an_overlay_is_added_to_every_compose_call(tmp_path: Path, given: str) -> None:
    # The stack test's overlay, so the job's run keeps the runtime proxy the test started (without
    # it, Compose recreated the proxy without the test's list: the stack test of PR 3's second part)
    done = _fetch(_with_key(_setup(tmp_path)), "-f", given)
    assert done.returncode == 0, done.stdout + done.stderr
    calls = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()
    compose = [c for c in calls if c.startswith("compose ")]
    assert any("run --rm" in c for c in compose), calls
    assert all(f"-f {OVERLAY} " in c for c in compose), compose


def test_the_purge_takes_the_overlay_after_yes(tmp_path: Path) -> None:
    done = _purge(_setup(tmp_path), "--yes", "-f", "tests/stack/compose.test.yaml")
    assert done.returncode == 0, done.stdout + done.stderr
    calls = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()
    compose = [c for c in calls if c.startswith("compose ")]
    assert compose, calls
    assert all(f"-f {OVERLAY} " in c for c in compose), compose


@pytest.mark.parametrize(
    "args",
    [
        ["--yes"],
        ["-f"],
        ["-f", "tests/stack/no-such-overlay.yaml"],
        ["-f", "tests/stack"],
        ["--profile", "prices"],
        ["-f", "tests/stack/compose.test.yaml", "extra"],
    ],
)
def test_any_other_argument_is_refused_before_docker_runs(tmp_path: Path, args: list[str]) -> None:
    done = _fetch(_with_key(_setup(tmp_path)), *args)
    assert done.returncode == 1
    assert "usage: just prices fetch | just prices purge" in done.stderr
    assert not (tmp_path / "calls").exists()


def test_the_stand_in_api_never_gets_the_default_secrets_folders_key(tmp_path: Path) -> None:
    # The owner's own secrets folder (no AETHERSPARK_SECRETS_DIR): the stand-in is refused, so the
    # real key never goes to it (the build's security review, finding 4)
    env = _setup(tmp_path)
    del env["AETHERSPARK_SECRETS_DIR"]
    env["XDG_RUNTIME_DIR"] = str(tmp_path / "xdg")
    _with_key({"AETHERSPARK_SECRETS_DIR": str(tmp_path / "xdg" / "aetherspark" / "secrets")})
    env["AETHERSPARK_PRICES_STAND_IN"] = "https://api.prices.test/v1.0/data/"
    done = _fetch(env)
    assert done.returncode == 1
    assert "needs the stack test's own secrets folder" in done.stdout
    calls = tmp_path / "calls"
    assert not calls.exists() or "run --rm" not in calls.read_text(encoding="utf-8")
