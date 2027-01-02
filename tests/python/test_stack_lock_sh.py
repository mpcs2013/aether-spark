"""deploy/compose/stack/images.sh's stack_lock_ready: the stack lock's folder made ready before
up.sh, backup.sh and the price purge take the lock. After a restart of WSL on 2027-01-02, Docker had
made the in-memory folder as root, with an empty folder for each secret file, and `just up` stopped
at the lock with a bare "Permission denied". Now the folder is named, with the command that removes
it."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None or shutil.which("python3") is None,
    reason="bash scripts run where the stack runs (Linux); CI runs these",
)


def _ready(lock_dir: Path, runtime: Path, distro: str = "") -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    env = {
        "PATH": os.environ["PATH"],
        "XDG_RUNTIME_DIR": str(runtime),
        "AETHERSPARK_SECRETS_DIR": str(lock_dir / "secrets"),
        "WSL_DISTRO_NAME": distro,
    }
    script = '. "$1/deploy/compose/stack/images.sh" && stack_lock_ready "$1" "$2"'
    return subprocess.run(  # noqa: S603 - the repository's own function, with fixed arguments
        [BASH, "-c", script, "_", str(ROOT), str(lock_dir)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_a_missing_folder_is_made(tmp_path: Path) -> None:
    lock_dir = tmp_path / "aetherspark"
    done = _ready(lock_dir, tmp_path)
    assert done.returncode == 0, done.stderr
    assert lock_dir.is_dir()
    assert done.stderr == ""


def test_docker_s_folders_are_named_with_the_command(tmp_path: Path) -> None:
    lock_dir = tmp_path / "aetherspark"
    (lock_dir / "secrets" / "step-ca-password").mkdir(parents=True)
    done = _ready(lock_dir, tmp_path, distro="Ubuntu-24.04")
    assert done.returncode == 1
    assert "Docker created" in done.stderr
    assert "wsl -d Ubuntu-24.04 -u root -- rm -r '" in done.stderr
    assert (lock_dir / "secrets" / "step-ca-password").is_dir()  # nothing removed


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root writes any folder")
@pytest.mark.parametrize(
    ("distro", "command"),
    [
        ("Ubuntu-24.04", "from PowerShell, wsl -d Ubuntu-24.04 -u root -- rm -r '{}'"),
        ("", "sudo rm -r '{}'"),
    ],
)
def test_a_folder_this_account_cannot_write_is_named_with_the_command(
    tmp_path: Path, distro: str, command: str
) -> None:
    # The folder without the secrets folder inside: the secret store has nothing to name, so the
    # helper names the folder itself (a bare "Permission denied" from the lock before)
    lock_dir = tmp_path / "aetherspark"
    lock_dir.mkdir()
    lock_dir.chmod(0o555)
    try:
        done = _ready(lock_dir, tmp_path, distro=distro)
    finally:
        lock_dir.chmod(0o755)
    assert done.returncode == 1
    assert f"{lock_dir} cannot be made or written by" in done.stderr
    assert command.format(lock_dir) in done.stderr
    assert "Permission denied" not in done.stderr
