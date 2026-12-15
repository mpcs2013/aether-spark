"""tools/golden_check.sh without Docker (data-plane.md, 5c; test D7): a stand-in docker records the
call, so the test sees the hardening the check runs under (the pipeline service's limits, no
network, everything it reads mounted read-only) and the calls the wrapper refuses. Standard library
only, so it runs on any Linux (CI runs it)."""

from __future__ import annotations

import re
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
printf '%s\\n' "$@" >"$CALL"
exit "${EXIT:-0}"
"""

MANIFEST = b"0" * 64 + b"  xbrl.fasb.org/us-gaap/2025/elts/us-gaap-2025.xsd\n"


def _setup(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "tests" / "golden" / "taxonomy").mkdir(parents=True)
    (repo / "tests" / "golden" / "taxonomy" / "closure.txt").write_text("# x\n", encoding="utf-8")
    shutil.copy(ROOT / "tools" / "golden_check.sh", repo / "tools")
    (repo / "deploy" / "taxonomies").mkdir(parents=True)
    (repo / "deploy" / "taxonomies" / "MANIFEST.sha256").write_bytes(MANIFEST)
    store = tmp_path / "taxonomies"
    store.mkdir()
    (store / "MANIFEST.sha256").write_bytes(MANIFEST)
    return repo, store


def _run(
    tmp_path: Path, repo: Path, store: Path, *args: str, **env: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    assert BASH is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "docker").write_text(FAKE_DOCKER, encoding="utf-8")
    (bin_dir / "docker").chmod(0o755)
    call = tmp_path / "call.txt"
    call.unlink(missing_ok=True)
    done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(repo / "tools" / "golden_check.sh"), *args],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "AETHERSPARK_TAXONOMY_DIR": str(store),
            "AETHERSPARK_UID": "1000",
            "AETHERSPARK_GID": "1000",
            "CALL": str(call),
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return done, call.read_text(encoding="utf-8").splitlines() if call.exists() else []


def _pipeline_service() -> str:
    compose = (ROOT / "deploy" / "compose" / "stack" / "compose.yaml").read_text(encoding="utf-8")
    found = re.search(r"\n  pipeline:\n(.*?)\n\n", compose, re.DOTALL)
    assert found is not None
    return found.group(1)


def test_the_check_runs_hardened_with_everything_it_reads_read_only(tmp_path: Path) -> None:
    repo, store = _setup(tmp_path)
    done, call = _run(tmp_path, repo, store)
    assert done.returncode == 0, done.stderr
    joined = " ".join(call)
    for flag in (
        "--rm --network none --read-only --cap-drop ALL",
        "--security-opt no-new-privileges:true --user 1000:1000",
        "--env-file /dev/null",
    ):
        assert flag in joined
    mounts = [call[i + 1] for i, arg in enumerate(call) if arg == "--mount"]
    assert mounts == [
        f"type=bind,src={repo}/tests/golden,dst=/golden,readonly",
        f"type=bind,src={store},dst=/taxonomies,readonly",
        f"type=bind,src={repo}/tests/python/golden_check.py,dst=/t/golden_check.py,readonly",
    ]
    assert call[call.index("--entrypoint") :] == [
        "--entrypoint",
        "python",
        "aetherspark/pipeline:local",
        "-I",
        "-B",
        "/t/golden_check.py",
        "/golden",
        "/taxonomies",
    ]


def test_the_limits_are_the_pipeline_services(tmp_path: Path) -> None:
    service = _pipeline_service()
    repo, store = _setup(tmp_path)
    _done, call = _run(tmp_path, repo, store)
    memory = re.search(r"mem_limit: (\S+)", service)
    pids = re.search(r"pids_limit: (\d+)", service)
    jobs = re.search(r'"/jobs:size=(\d+m),', service)
    assert memory is not None
    assert pids is not None
    assert jobs is not None
    assert call[call.index("--memory") + 1] == memory.group(1)
    assert call[call.index("--pids-limit") + 1] == pids.group(1)
    tmpfs = [call[i + 1] for i, arg in enumerate(call) if arg == "--tmpfs"]
    # The container's own /tmp, a tmpfs
    assert tmpfs == ["/tmp", f"/jobs:size={jobs.group(1)},uid=1000,gid=1000,mode=0700"]  # noqa: S108


def test_every_hardening_key_of_the_stack_is_a_flag_of_the_wrapper(tmp_path: Path) -> None:
    # compose.yaml's x-hardening anchor and the pipeline service's own keys: each one known here,
    # so a key added there (ulimits, a seccomp profile) fails this test until the wrapper has it
    compose = (ROOT / "deploy" / "compose" / "stack" / "compose.yaml").read_text(encoding="utf-8")
    anchor = re.search(r"\nx-hardening: &hardening\n(.*?)\n\n", compose, re.DOTALL)
    assert anchor is not None
    flags = {
        "read_only": "--read-only",
        "cap_drop": "--cap-drop ALL",
        "security_opt": "--security-opt no-new-privileges:true",
        "user": "--user 1000:1000",
        "restart": "--rm",  # a one-off run, removed when it ends
    }
    repo, store = _setup(tmp_path)
    _done, call = _run(tmp_path, repo, store)
    joined = " ".join(call)
    for key, value in re.findall(r"^  ([a-z_]+): (.+)$", anchor.group(1), re.MULTILINE):
        assert key in flags, f"x-hardening's {key}: not known to the wrapper's test"
        assert flags[key] in joined, key
        if key == "cap_drop":
            assert value == "[ALL]"
        if key == "security_opt":
            assert value == '["no-new-privileges:true"]'
    # The pipeline service's keys: covered by a flag, or not hardening (what the golden run does
    # instead: no environment, no secrets, no network, its own read-only mounts, one-off)
    covered = {"<<", "tmpfs", "mem_limit", "pids_limit"}
    not_hardening = {"build", "image", "labels", "environment", "secrets", "volumes", "networks"}
    not_hardening |= {"depends_on", "healthcheck"}
    keys = re.findall(r"^    (<<|[a-z_]+):", _pipeline_service(), re.MULTILINE)
    assert [k for k in keys if k not in covered | not_hardening] == []
    assert "--network none" in joined
    assert "--env-file /dev/null" in joined
    assert not any("secret" in a for a in call)


def test_one_case_is_passed_on_and_the_checks_exit_code_kept(tmp_path: Path) -> None:
    repo, store = _setup(tmp_path)
    done, call = _run(tmp_path, repo, store, "c07-some-case", EXIT="1")
    assert done.returncode == 1
    assert call[-3:] == ["/golden", "/taxonomies", "c07-some-case"]


@pytest.mark.parametrize(
    ("args", "env", "change", "message"),
    [
        (("c07; rm -rf /",), {}, None, "not a case name"),
        (("../c07-x",), {}, None, "not a case name"),
        (("c07-a", "c08-b"), {}, None, "usage"),
        ((), {"AETHERSPARK_UID": "0"}, None, "not as root"),
        ((), {"AETHERSPARK_UID": "00"}, None, "not as root"),
        ((), {"AETHERSPARK_GID": "0"}, None, "not as root"),
        ((), {"AETHERSPARK_GID": "1000,x"}, None, "must be numbers"),
        ((), {}, "no-store", "no taxonomy folder"),
        ((), {}, "no-closure", "no tests/golden/taxonomy/closure.txt"),
    ],
)
def test_a_wrong_call_runs_nothing(
    tmp_path: Path, args: tuple[str, ...], env: dict[str, str], change: str | None, message: str
) -> None:
    repo, store = _setup(tmp_path)
    if change == "no-store":
        shutil.rmtree(store)
    if change == "no-closure":
        (repo / "tests" / "golden" / "taxonomy" / "closure.txt").unlink()
    done, call = _run(tmp_path, repo, store, *args, **env)
    assert done.returncode == 2
    assert message in done.stderr
    assert call == []


@pytest.mark.parametrize("change", ["missing", "changed", "one-byte-more", "a-link", "a-folder"])
def test_a_store_whose_manifest_is_not_the_committed_one_runs_nothing(
    tmp_path: Path, change: str
) -> None:
    repo, store = _setup(tmp_path)
    manifest = store / "MANIFEST.sha256"
    manifest.unlink()
    if change == "changed":
        manifest.write_bytes(MANIFEST.replace(b"0", b"1", 1))
    if change == "one-byte-more":
        manifest.write_bytes(MANIFEST + b"\n")
    if change == "a-link":
        # Its content is the committed one; a link is refused all the same
        manifest.symlink_to(repo / "deploy" / "taxonomies" / "MANIFEST.sha256")
    if change == "a-folder":
        manifest.mkdir()
    done, call = _run(tmp_path, repo, store)
    assert done.returncode == 1
    assert "MANIFEST.sha256 is missing or not deploy/taxonomies/MANIFEST.sha256" in done.stderr
    assert call == []
