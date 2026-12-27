"""deploy/backup/backup.sh's restore-undo (cutover.md, stage 2, the session's step 5: the drill's
way back), with a stand-in `docker` that keeps each volume as a folder: what a `restore --replace`
kept aside comes back from its copy, what was empty is emptied again, and nothing changes while
the list is missing, a container of the stack exists, a copy is gone or the list holds a line the
job never writes. CI's stack test runs the real command after a real `restore --replace` (B10)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "backup" / "backup.sh"
BASH = shutil.which("bash")
FLOCK = shutil.which("flock")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None or FLOCK is None,
    reason="bash scripts run where the stack runs (Linux, with flock); CI runs these",
)

P = "aetherspark"

# Each volume is a folder under $VOLS; a file <name>.inuse makes its removal fail, as Docker refuses
# to remove a volume a container holds. LEFT: the stack's containers that `compose ps -a` lists.
# CP_FAIL: the copy back fails.
FAKE_DOCKER = """#!/bin/bash
echo "$*" >> "$DOCKER_LOG"
case "$1" in
    compose)
        case " $* " in
            *" config --format json "*) echo '{"name": "aetherspark"}' ;;
            *" ps -a --services "*) [ -n "$LEFT" ] && printf '%s\\n' $LEFT ;;
        esac
        exit 0 ;;
    volume)
        case "$2" in
            inspect) [ -d "$VOLS/$3" ]; exit $? ;;
            rm)
                [ -e "$VOLS/$3.inuse" ] && { echo "volume is in use" >&2; exit 1; }
                rm -rf "${VOLS:?}/$3"; exit 0 ;;
            create)
                name="${@: -1}"
                mkdir -p "$VOLS/$name"
                printf '%s\\n' "$@" | grep '^com.docker.compose' > "$VOLS/$name.labels"
                exit 0 ;;
        esac ;;
    run)
        from=""; to=""
        for a in "$@"; do
            case "$a" in *:/from:ro) from="${a%%:*}" ;; *:/to) to="${a%%:*}" ;; esac
        done
        [ -n "$CP_FAIL" ] && exit 1
        cp -a "$VOLS/$from/." "$VOLS/$to/"
        exit 0 ;;
esac
exit 0
"""


def _setup(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    (bin_dir / "python3").symlink_to(sys.executable)
    (tmp_path / "vols").mkdir()
    secrets = tmp_path / "run" / "secrets"
    secrets.mkdir(parents=True)
    if sys.platform == "win32":  # never runs there (pytestmark); mypy checks it there too
        uid, gid = 1000, 1000
    else:
        uid, gid = os.getuid(), os.getgid()
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "DOCKER_LOG": str(tmp_path / "docker.log"),
        "VOLS": str(tmp_path / "vols"),
        "AETHERSPARK_SECRETS_DIR": str(secrets),
        "AETHERSPARK_SECRETS_STORE": str(tmp_path / "store"),
        "AETHERSPARK_PACKAGE_FEED": str(tmp_path / "feed"),
        "AETHERSPARK_BACKUP_DIR": str(tmp_path / "shm" / "backup"),
        "AETHERSPARK_BACKUP_MARKER": str(tmp_path / "markers" / "backup-last"),
        "AETHERSPARK_UID": str(uid),
        "AETHERSPARK_GID": str(gid),
    }


def _volume(env: dict[str, str], name: str, content: str | None) -> Path:
    path = Path(env["VOLS"]) / f"{P}_{name}"
    path.mkdir()
    if content is not None:
        (path / "data").write_text(content)
    return path


def _list(env: dict[str, str], text: str) -> Path:
    path = Path(env["AETHERSPARK_BACKUP_MARKER"]).parent / "restore-kept-aside"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _drill(env: dict[str, str]) -> Path:
    """As a `restore --replace` on the Spark leaves it: four volumes kept aside (their copies hold
    the live data), the restored volumes hold the snapshot's, clickhouse-backup was empty and holds
    a part a failed restore left in it."""
    for v in ("step-ca", "postgres-auth-data", "postgres-data-data", "clickhouse-data"):
        _volume(env, f"{v}-before-restore", f"live {v}")
        _volume(env, v, f"restored {v}")
    _volume(env, "clickhouse-backup", "a part of a restore")
    return _list(
        env,
        "kept step-ca\nkept postgres-auth-data\nkept postgres-data-data\nkept clickhouse-data\n"
        "empty clickhouse-backup\n",
    )


def _run(env: dict[str, str], **extra: str) -> tuple[int, str]:
    assert BASH is not None
    done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(SCRIPT), "restore-undo"],
        env={**env, **extra},
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


def _content(env: dict[str, str], name: str) -> str | None:
    path = Path(env["VOLS"]) / f"{P}_{name}" / "data"
    return path.read_text() if path.exists() else None


def test_the_kept_volumes_come_back_and_the_empty_one_is_emptied(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    kept_list = _drill(env)
    code, out = _run(env)
    assert code == 0, out
    for v in ("step-ca", "postgres-auth-data", "postgres-data-data", "clickhouse-data"):
        assert _content(env, v) == f"live {v}"
        assert f"{P}_{v} put back from {P}_{v}-before-restore" in out
        # Compose's labels, as ca.py makes the stack's volumes, so `just up` takes it as its own
        labels = (Path(env["VOLS"]) / f"{P}_{v}.labels").read_text().split()
        assert labels == [f"com.docker.compose.project={P}", f"com.docker.compose.volume={v}"]
        # The copies stay until the owner removes them
        assert _content(env, f"{v}-before-restore") == f"live {v}"
    assert not (Path(env["VOLS"]) / f"{P}_clickhouse-backup").exists()
    assert f"{P}_clickhouse-backup was empty before the restore: left empty" in out
    assert not kept_list.exists()
    assert "next: just up" in out


def test_without_the_list_nothing_is_touched(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    _volume(env, "step-ca", "live")
    code, out = _run(env)
    assert code == 1
    assert "nothing to undo" in out
    assert _content(env, "step-ca") == "live"
    log = Path(env["DOCKER_LOG"])
    assert not log.exists() or "volume" not in log.read_text()


def test_while_a_container_of_the_stack_exists_nothing_is_touched(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    kept_list = _drill(env)
    code, out = _run(env, LEFT="step-ca postgres-auth")
    assert code == 1
    assert "containers of the stack still exist (step-ca postgres-auth)" in out
    assert "down.sh" in out
    assert _content(env, "step-ca") == "restored step-ca"
    assert kept_list.exists()


def test_the_test_s_stand_in_backup_server_is_not_the_stack(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    _drill(env)
    code, out = _run(env, LEFT="backup-standin")
    assert code == 0, out


def test_a_missing_copy_stops_it_before_anything_changes(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    kept_list = _drill(env)
    shutil.rmtree(Path(env["VOLS"]) / f"{P}_clickhouse-data-before-restore")
    code, out = _run(env)
    assert code == 1
    assert f"the copy {P}_clickhouse-data-before-restore is gone: nothing put back" in out
    # Checked for every line first: not even the volumes listed before it changed
    assert _content(env, "step-ca") == "restored step-ca"
    assert _content(env, "clickhouse-backup") == "a part of a restore"
    assert kept_list.exists()


@pytest.mark.parametrize(
    "line", ["kept /etc", "kept ../step-ca", "removed step-ca", "kept ntfy-cache", "kept"]
)
def test_a_line_the_job_never_writes_stops_it(tmp_path: Path, line: str) -> None:
    env = _setup(tmp_path)
    _drill(env)
    _list(env, f"kept step-ca\n{line}\n")
    code, out = _run(env)
    assert code == 1
    assert "holds a line this job never writes: nothing put back" in out
    assert _content(env, "step-ca") == "restored step-ca"


def test_a_volume_still_in_use_stops_it_with_the_copies_untouched(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    kept_list = _drill(env)
    (Path(env["VOLS"]) / f"{P}_postgres-auth-data.inuse").touch()
    code, out = _run(env)
    assert code == 1
    assert f"{P}_postgres-auth-data cannot be removed: stopped there" in out
    assert _content(env, "postgres-auth-data-before-restore") == "live postgres-auth-data"
    assert _content(env, "postgres-auth-data") == "restored postgres-auth-data"
    # The list stays, so the undo can run again once the volume is free
    assert kept_list.exists()


def test_a_failed_copy_stops_it_with_its_copy_untouched(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    kept_list = _drill(env)
    code, out = _run(env, CP_FAIL="1")
    assert code == 1
    assert f"{P}_step-ca could not be put back: stopped there; its copy is untouched" in out
    assert _content(env, "step-ca-before-restore") == "live step-ca"
    assert kept_list.exists()


def test_a_restore_or_backup_holding_the_lock_stops_it(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    _drill(env)
    lock = Path(env["AETHERSPARK_SECRETS_DIR"]).parent / "stack.lock"
    assert FLOCK is not None
    holder = subprocess.Popen(  # noqa: S603 - holds the job's lock as a running backup would
        [FLOCK, str(lock), "sleep", "30"]
    )
    try:
        for _ in range(50):
            probe = subprocess.run(  # noqa: S603
                [FLOCK, "-n", str(lock), "true"], check=False, capture_output=True
            )
            if probe.returncode != 0:
                break  # the holder has it
            time.sleep(0.1)
        code, out = _run(env)
    finally:
        holder.kill()
        holder.wait()
    assert code == 1
    assert "another backup, restore or start of the stack is running" in out
    assert _content(env, "step-ca") == "restored step-ca"
