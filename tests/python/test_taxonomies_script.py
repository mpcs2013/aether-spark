"""deploy/compose/stack/taxonomies.sh on the desktop and on the Spark. On 2026-12-09 the Spark's
first taxonomy session ran by hand: the script's `build -q pipeline` had neither the Spark overlay
(spark.yaml, the builder in the host's network) nor the ops proxy, so a build would have tried the
internet directly. On the Spark the script now builds nothing, checks that the images are there,
and adds the overlay to every Compose call. A stand-in `docker` records the calls."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "compose" / "stack" / "taxonomies.sh"
OVERLAY = str(ROOT / "deploy" / "compose" / "stack" / "spark.yaml")
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="bash scripts run where the stack runs (Linux); CI runs these",
)

IMAGES = ["aetherspark/pipeline:local", "aetherspark/egress-runtime:local"]

# Logs each call, one line; knows the images in $PRESENT; `compose ... config --images` names IMAGES
FAKE_DOCKER = """#!/bin/bash
printf '%s\\n' "$*" >> "$DOCKER_LOG"
if [ "$1" = image ] && [ "$2" = inspect ]; then
    case " $PRESENT " in *" $3 "*) exit 0 ;; *) exit 1 ;; esac
fi
if [ "$1" = compose ]; then
    for arg in "$@"; do
        [ "$arg" = --images ] && { printf '%s\\n' $CONFIG_IMAGES; exit 0; }
    done
fi
exit 0
"""


def _run(tmp_path: Path, *, place: str | None, present: list[str]) -> tuple[int, str, list[str]]:
    assert BASH is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    store = tmp_path / "taxonomies"
    store.mkdir()
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "sec-user-agent-contact").write_text("test contact\n", encoding="utf-8")
    log = tmp_path / "docker.log"
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "DOCKER_LOG": str(log),
        "PRESENT": " ".join(present),
        "CONFIG_IMAGES": " ".join(IMAGES),
        "AETHERSPARK_TAXONOMY_DIR": str(store),
        "AETHERSPARK_SECRETS_DIR": str(secrets),
    }
    if place is not None:
        env["AETHERSPARK_PLACE"] = place
    done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(SCRIPT)], env=env, capture_output=True, text=True, check=False
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done.returncode, done.stderr, calls


def test_the_desktop_builds_the_image_and_uses_no_overlay(tmp_path: Path) -> None:
    status, stderr, calls = _run(tmp_path, place=None, present=[])
    assert status == 0, stderr
    compose = [call for call in calls if call.startswith("compose ")]
    assert any(call.endswith(" build -q pipeline") for call in compose)
    assert any(call.endswith(" run --rm taxonomy-job") for call in compose)
    assert not any(OVERLAY in call for call in compose)


def test_the_spark_builds_nothing_and_adds_its_overlay_everywhere(tmp_path: Path) -> None:
    status, stderr, calls = _run(tmp_path, place="home.arpa", present=IMAGES)
    assert status == 0, stderr
    compose = [call for call in calls if call.startswith("compose ")]
    assert not any(" build" in call for call in compose)
    run = [call for call in compose if call.endswith(" run --rm taxonomy-job")]
    assert len(run) == 1
    assert "--profile egress-ops --profile taxonomies" in run[0]
    # The image check, the job and the proxy's removal afterwards: each with the Spark's overlay
    assert any(call.endswith(" rm -sf egress-ops") for call in compose)
    assert all(f"-f {OVERLAY}" in call for call in compose)


def test_the_spark_stops_before_the_job_when_an_image_is_missing(tmp_path: Path) -> None:
    status, stderr, calls = _run(tmp_path, place="home.arpa", present=IMAGES[1:])
    assert status == 2
    assert "not on this machine: aetherspark/pipeline:local;" in stderr
    assert "build.sh" in stderr
    assert not any(" run " in call or " build" in call for call in calls)
