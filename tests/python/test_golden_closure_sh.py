"""tools/golden_closure.sh without Docker (data-plane.md, 5c choice 7): a stand-in container prints
the closure the test gives it, and the wrapper writes closure.txt and copies only SEC-hosted files
whose path is plain and whose size and SHA-256 it checks again; anything else writes nothing.
Standard library only, so it runs on any Linux (CI runs it)."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None, reason="bash; CI runs it on Linux"
)

FAKE_DOCKER = """#!/bin/bash
[ "$1" = image ] && exit 0
[ "$1" = run ] && { cat "$CLOSURE"; exit 0; }
exit 1
"""
DEI = "https://xbrl.sec.gov/dei/2025/dei-2025.xsd"
GAAP = "https://xbrl.fasb.org/us-gaap/2025/elts/us-gaap-2025.xsd"


def _setup(tmp_path: Path) -> tuple[Path, Path, dict[str, tuple[int, str]]]:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "tests" / "golden").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "golden_closure.sh", repo / "tools")
    store = tmp_path / "taxonomies"
    found = {}
    for url, data in ((DEI, b"<dei/>"), (GAAP, b"<gaap/>")):
        scheme, rest = url.split("://", 1)
        path = store / scheme / rest
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        found[url] = (len(data), hashlib.sha256(data).hexdigest())
    (store / "MANIFEST.sha256").write_text("", encoding="utf-8")
    return repo, store, found


def _closure(found: dict[str, tuple[int, str]]) -> str:
    lines = ["# a closure"]
    lines += [f"{url}\tfamily\t{size}\t{sha}" for url, (size, sha) in sorted(found.items())]
    return "\n".join(lines) + "\n"


def _run(
    tmp_path: Path, repo: Path, store: Path, text: str, **extra: str
) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    (tmp_path / "closure.txt").write_text(text, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "docker").write_text(FAKE_DOCKER, encoding="utf-8")
    (bin_dir / "docker").chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "AETHERSPARK_TAXONOMY_DIR": str(store),
        "CLOSURE": str(tmp_path / "closure.txt"),
        **extra,
    }
    return subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(repo / "tools" / "golden_closure.sh")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_only_the_sec_files_are_copied_with_the_closure(tmp_path: Path) -> None:
    repo, store, found = _setup(tmp_path)
    done = _run(tmp_path, repo, store, _closure(found))
    assert done.returncode == 0, done.stdout + done.stderr
    target = repo / "tests" / "golden" / "taxonomy"
    present = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
    assert present == ["closure.txt", "https/xbrl.sec.gov/dei/2025/dei-2025.xsd"]
    assert "1 SEC-hosted files copied" in done.stdout


@pytest.mark.parametrize(
    "change",
    ["wrong-sha", "wrong-size", "traversal", "link"],
)
def test_anything_not_as_recorded_writes_nothing(tmp_path: Path, change: str) -> None:
    repo, store, found = _setup(tmp_path)
    text = _closure(found)
    size, sha = found[DEI]
    if change == "wrong-sha":
        text = text.replace(sha, "0" * 64)
    if change == "wrong-size":
        text = text.replace(f"\t{size}\t{sha}", f"\t{size + 1}\t{sha}")
    if change == "traversal":
        text += f"https://xbrl.sec.gov/dei/../../../etc/passwd\tx\t1\t{'0' * 64}\n"
    if change == "link":
        path = store / "https" / "xbrl.sec.gov" / "dei" / "2025" / "dei-2025.xsd"
        path.unlink()
        path.symlink_to("/etc/hostname")
    done = _run(tmp_path, repo, store, text)
    assert done.returncode == 1, done.stdout + done.stderr
    assert not (repo / "tests" / "golden" / "taxonomy").exists()


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"AETHERSPARK_UID": "0"}, "not as root"),
        ({"AETHERSPARK_UID": "00"}, "not as root"),
        ({"AETHERSPARK_UID": "1000", "AETHERSPARK_GID": "0"}, "not as root"),
        ({"AETHERSPARK_UID": "1000,x"}, "must be numbers"),
    ],
)
def test_root_or_a_user_not_a_number_is_refused(
    tmp_path: Path, env: dict[str, str], message: str
) -> None:
    repo, store, found = _setup(tmp_path)
    done = _run(tmp_path, repo, store, _closure(found), **env)
    assert done.returncode == 2
    assert message in done.stderr
    assert not (repo / "tests" / "golden" / "taxonomy").exists()


def test_an_existing_taxonomy_folder_is_refused(tmp_path: Path) -> None:
    repo, store, found = _setup(tmp_path)
    (repo / "tests" / "golden" / "taxonomy").mkdir()
    done = _run(tmp_path, repo, store, _closure(found))
    assert done.returncode == 2
    assert "exists; remove it" in done.stderr
