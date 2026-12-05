"""deploy/compose/stack/images.sh: the image check up.sh runs on the Spark, and the base images
build.sh pulls first. On 2026-12-05, the Spark's first start reported every image "not built": per
service, `docker compose config --images` names the service's dependencies too, several lines that
the old check read as one image name. The stack tests run the other branch (the desktop builds), so
these tests cover the Spark's."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
IMAGES = ROOT / "deploy" / "compose" / "stack" / "images.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="bash scripts run where the stack runs (Linux); CI runs these",
)

# What `config --images` prints: one line per service, repeated images, a service's dependencies
CONFIG_IMAGES = """\
aetherspark/postgres-auth:local
aetherspark/step-ca:local
aetherspark/keycloak:local
aetherspark/step-ca:local
traefik:v3.8.0@sha256:00c9734983e74ae35a1fc18eaee9e9da13f3dde95c4e45b3b8c3b60e0dbd2d17
aetherspark/step-ca:local
"""


def _missing(present: list[str]) -> list[str]:
    # The function as up.sh calls it, with a stand-in Compose command and a stand-in `docker image
    # inspect` that knows only the images in `present`
    assert BASH is not None
    script = f"""
set -euo pipefail
. "{IMAGES}"
fake_dc() {{ [ "$1" = config ] && [ "$2" = --images ] && printf '%s' "$CONFIG_IMAGES"; }}
docker() {{
    [ "$1" = image ] && [ "$2" = inspect ] || return 9
    case " $PRESENT " in *" $3 "*) return 0 ;; *) return 1 ;; esac
}}
stack_missing_images fake_dc
"""
    done = subprocess.run(  # noqa: S603 - the test's own script, no input from outside
        [BASH, "-c", script],
        env={"PATH": "/usr/bin:/bin", "CONFIG_IMAGES": CONFIG_IMAGES, "PRESENT": " ".join(present)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


def test_every_image_present_reports_none() -> None:
    every = sorted(set(CONFIG_IMAGES.split()))
    assert _missing(every) == []


def test_each_missing_image_is_named_once_by_itself() -> None:
    # Traefik is pulled, not built: missing at boot all the same
    present = ["aetherspark/step-ca:local", "aetherspark/keycloak:local"]
    assert _missing(present) == [
        "aetherspark/postgres-auth:local",
        "traefik:v3.8.0@sha256:00c9734983e74ae35a1fc18eaee9e9da13f3dde95c4e45b3b8c3b60e0dbd2d17",
    ]


def test_base_images_are_the_pinned_from_lines_of_the_stacks_dockerfiles() -> None:
    assert BASH is not None
    done = subprocess.run(  # noqa: S603 - the test's own script
        [BASH, "-c", f'. "{IMAGES}"; stack_base_images "{ROOT}"'],
        capture_output=True,
        text=True,
        check=True,
    )
    bases = done.stdout.splitlines()
    assert bases == sorted(set(bases))
    assert all(re.fullmatch(r"[^ @]+@sha256:[0-9a-f]{64}", base) for base in bases)
    # Every FROM line with a registry image in the stack's Dockerfiles is among them
    froms: set[str] = set()
    dockerfiles = [*(ROOT / "deploy").rglob("Dockerfile"), *(ROOT / "src").rglob("Dockerfile")]
    for dockerfile in dockerfiles:
        for line in dockerfile.read_text(encoding="utf-8").splitlines():
            found = re.match(r"FROM ([^ ]+@sha256:[0-9a-f]{64})", line)
            if found:
                froms.add(found.group(1))
    assert set(bases) == froms
    # The runtime proxy's (Ubuntu) and the ingester's (.NET SDK) among them: one of each kind
    assert any(base.startswith("ubuntu:") for base in bases)
    assert any(base.startswith("mcr.microsoft.com/dotnet/sdk:") for base in bases)
