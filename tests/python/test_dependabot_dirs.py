""".github/dependabot.yml watches every folder that pins an image. On 2026-12-20, Dependabot's
curl 8.24.0 update (#229) changed the egress tests' two Compose files but not
deploy/compose/egress/compose.yaml, whose model-pull job (#75) pins the same image: that folder was
missing from the docker-compose block, and the image scan refused "curlimages/curl is pinned to two
references". These tests fail when a tracked Dockerfile or a Compose file with a digest-pinned image
sits in a folder its ecosystem does not list, and when a listed folder no longer exists.

The file is read line by line (PyYAML is not in the dev tools, and this file's shape is simple):
each `- package-ecosystem:` entry with its `directory:` or `directories:` list."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / ".github" / "dependabot.yml"

_ECOSYSTEM = re.compile(r"^\s*-\s+package-ecosystem:\s*(\S+)\s*$")
_DIRECTORY = re.compile(r"^\s+directory:\s*(\S+)\s*$")
_DIRECTORIES = re.compile(r"^\s+directories:\s*$")
_LIST_ITEM = re.compile(r"^\s+-\s+(/\S*)\s*$")
_DIGEST_IMAGE = re.compile(r"^\s*['\"]?image['\"]?:\s*\S+@sha256:[0-9a-f]{64}\s*$", re.MULTILINE)


def watched(text: str) -> dict[str, set[str]]:
    """Each ecosystem's folders, as repo-relative paths ("" for the root)."""
    result: dict[str, set[str]] = {}
    ecosystem: str | None = None
    in_list = False
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if m := _ECOSYSTEM.match(line):
            ecosystem, in_list = m.group(1), False
            result.setdefault(ecosystem, set())
            continue
        if ecosystem is None:
            continue
        if m := _DIRECTORY.match(line):
            result[ecosystem].add(m.group(1).strip("/"))
            in_list = False
        elif _DIRECTORIES.match(line):
            in_list = True
        elif in_list and (m := _LIST_ITEM.match(line)):
            result[ecosystem].add(m.group(1).strip("/"))
        else:
            in_list = False
    return result


def tracked() -> list[str]:
    git = shutil.which("git")
    assert git, "git is needed to list the tracked files"
    out = subprocess.run(  # noqa: S603 - git with fixed arguments
        [git, "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True
    ).stdout.decode("utf-8")
    return [p for p in out.split("\0") if p]


def folder(path: str) -> str:
    parent = str(PurePosixPath(path).parent)
    return "" if parent == "." else parent


def test_the_reader_finds_every_ecosystem_and_its_folders() -> None:
    text = """\
version: 2
updates:
  - package-ecosystem: nuget
    directory: /
    groups:
      nuget:
        patterns: ["*"]
  - package-ecosystem: docker
    directories:
      - /a
      - /b/c   # a comment
    ignore:
      - dependency-name: python
  - package-ecosystem: docker-compose
    directories:
      - /d
"""
    assert watched(text) == {"nuget": {""}, "docker": {"a", "b/c"}, "docker-compose": {"d"}}


def test_every_dockerfile_s_folder_is_watched() -> None:
    dirs = watched(CONFIG.read_text(encoding="utf-8"))["docker"]
    dockerfiles = [
        p for p in tracked() if PurePosixPath(p).name == "Dockerfile" or p.endswith(".Dockerfile")
    ]
    assert dockerfiles, "no tracked Dockerfile found"
    missing = sorted(p for p in dockerfiles if folder(p) not in dirs)
    assert not missing, f"add these folders to dependabot.yml's docker block: {missing}"


def test_every_compose_file_with_a_pinned_image_is_watched() -> None:
    dirs = watched(CONFIG.read_text(encoding="utf-8"))["docker-compose"]
    compose = [
        p
        for p in tracked()
        if re.fullmatch(r"(.*/)?[^/]*compose[^/]*\.ya?ml", p) and not p.startswith(".github/")
    ]
    pinned = [p for p in compose if _DIGEST_IMAGE.search((ROOT / p).read_text(encoding="utf-8"))]
    assert pinned, "no Compose file with a digest-pinned image found"
    missing = sorted(p for p in pinned if folder(p) not in dirs)
    assert not missing, f"add these folders to dependabot.yml's docker-compose block: {missing}"


def test_every_watched_folder_exists() -> None:
    for ecosystem, dirs in watched(CONFIG.read_text(encoding="utf-8")).items():
        for d in sorted(dirs):
            assert (ROOT / d).is_dir(), f"{ecosystem}: /{d} does not exist"
