"""tools/golden_excerpt.sh without Docker (data-plane.md, 5c choice 1): a stand-in `docker` plays
the container and writes into the scratch folder what a container taken over could write. Only
regular *.xml, *.xsd and SOURCE.json files of a case with a plain name reach tests/golden/<case>/;
links, other file types and odd names never do; tables go to .local.golden-work/; a case already in
tests/golden/ is refused; the container gets the pipeline service's hardening and no network."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="bash scripts run where the stack runs (Linux); CI runs these",
)

# `image inspect` succeeds; `run` records its arguments and, for an excerpt, writes into the folder
# mounted at /out what a misbehaving container might
FAKE_DOCKER = r"""#!/bin/bash
[ "$1" = image ] && exit 0
if [ "$1" = run ]; then
    printf '%s\n' "$@" > "$RUN_ARGS"
    out=$(printf '%s\n' "$@" | sed -n 's/^type=bind,src=\(.*\),dst=\/out$/\1/p')
    if [ -n "$out" ]; then
        mkdir -p "$out/c01-good" "$out/c01-good.work" "$out/bad name" "$out/c02-link"
        echo '<x/>' > "$out/c01-good/a_htm.xml"
        echo '<s/>' > "$out/c01-good/a.xsd"
        echo '{}' > "$out/c01-good/SOURCE.json"
        echo 'print(1)' > "$out/c01-good/conftest.py"
        echo 'x' > "$out/c01-good/notes.txt"
        ln -s /etc/hostname "$out/c01-good/linked.xml"
        echo 'tables' > "$out/c01-good.work/tables.txt"
        echo '{}' > "$out/bad name/SOURCE.json"
        ln -s /etc "$out/c03-dirlink"
        ln -s /etc/hostname "$out/c02-link/SOURCE.json"
        head -c 1048577 /dev/zero > "$out/c01-good/big.xml"
        echo '<x/>' > "$out/c01-good/we ird.xml"
        mkdir -p "$out/c09-unlisted"
        echo '{}' > "$out/c09-unlisted/SOURCE.json"
    fi
    echo "tool ran"
    exit 0
fi
exit 1
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    copy = tmp_path / "repo"
    (copy / "tools").mkdir(parents=True)
    (copy / "tests" / "golden").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "golden_excerpt.sh", copy / "tools")
    shutil.copy(ROOT / "tools" / "golden_excerpt.py", copy / "tools")
    (copy / "tests" / "golden" / "cases.json").write_text(
        '{"cases": {"c01-good": {}, "c02-link": {}}}', encoding="utf-8"
    )
    return copy


def _run(
    repo: Path, tmp_path: Path, *args: str, uid: str | None = None
) -> tuple[int, str, list[str]]:
    assert BASH is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "docker").write_text(FAKE_DOCKER, encoding="utf-8")
    (bin_dir / "docker").chmod(0o755)
    # Not every host has Python (the dev container has none; CI, PR #208): the wrapper must not
    # need it, so here it always fails
    (bin_dir / "python3").write_text("#!/bin/sh\nexit 127\n", encoding="utf-8")
    (bin_dir / "python3").chmod(0o755)
    raw = tmp_path / "raw"
    raw.mkdir(exist_ok=True)
    contracts = tmp_path / "contracts.jsonl"
    contracts.write_text("", encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "AETHERSPARK_RAW_DIR": str(raw),
        "RUN_ARGS": str(tmp_path / "run-args"),
    }
    if uid is not None:
        env["AETHERSPARK_UID"] = uid
    done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [
            BASH,
            str(repo / "tools" / "golden_excerpt.sh"),
            *[a.replace("CONTRACTS", str(contracts)) for a in args],
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    run_args = (
        (tmp_path / "run-args").read_text(encoding="utf-8").splitlines()
        if (tmp_path / "run-args").exists()
        else []
    )
    return done.returncode, done.stdout + done.stderr, run_args


def test_only_plain_regular_files_of_the_allowed_kinds_reach_the_repository(
    repo: Path, tmp_path: Path
) -> None:
    code, out, _ = _run(repo, tmp_path, "excerpt", "CONTRACTS")
    assert code == 1, out  # the oversized file is named and left behind
    assert "c01-good/big.xml is over 1 MB; not copied" in out
    case = repo / "tests" / "golden" / "c01-good"
    assert sorted(p.name for p in case.iterdir()) == ["SOURCE.json", "a.xsd", "a_htm.xml"]
    assert not any(p.is_symlink() for p in case.iterdir())
    assert sorted(p.name for p in (repo / "tests" / "golden").iterdir()) == [
        "c01-good",
        "cases.json",
    ]
    assert (repo / ".local.golden-work" / "c01-good" / "tables.txt").read_text(
        encoding="utf-8"
    ) == "tables\n"


def test_a_case_already_in_the_repository_is_refused(repo: Path, tmp_path: Path) -> None:
    (repo / "tests" / "golden" / "c01-good").mkdir()
    code, out, _ = _run(repo, tmp_path, "excerpt", "CONTRACTS")
    assert code == 1
    assert "c01-good is already in tests/golden/" in out
    assert list((repo / "tests" / "golden" / "c01-good").iterdir()) == []


def test_the_container_gets_the_pipeline_hardening_and_no_network(
    repo: Path, tmp_path: Path
) -> None:
    code, out, args = _run(repo, tmp_path, "survey")
    assert code == 0, out
    joined = " ".join(args)
    for flag in (
        "--network none",
        "--read-only",
        "--cap-drop ALL",
        "--security-opt no-new-privileges:true",
        "--memory 4g",
        "--pids-limit 64",
        "--tmpfs /tmp",
        "--env-file /dev/null",
    ):
        assert flag in joined
    assert any(a.endswith(",dst=/raw,readonly") for a in args)
    assert not any("/run/secrets" in a or "docker.sock" in a for a in args)


def test_no_case_names_read_is_refused(repo: Path, tmp_path: Path) -> None:
    (repo / "tests" / "golden" / "cases.json").write_text('{"cases": {}}', encoding="utf-8")
    code, out, run_args = _run(repo, tmp_path, "excerpt", "CONTRACTS")
    assert code == 2
    assert "no case names read" in out
    assert run_args == []


@pytest.mark.parametrize("uid", ["0", "00"])
def test_root_is_refused(repo: Path, tmp_path: Path, uid: str) -> None:
    code, out, run_args = _run(repo, tmp_path, "survey", uid=uid)
    assert code == 2
    assert "not as root" in out
    assert run_args == []


@pytest.mark.parametrize(
    "args", [(), ("excerpt",), ("unknown",), ("excerpt", "CONTRACTS", "bad name")]
)
def test_a_wrong_call_is_refused(repo: Path, tmp_path: Path, args: tuple[str, ...]) -> None:
    code, _, run_args = _run(repo, tmp_path, *args)
    assert code == 2
    assert run_args == []
