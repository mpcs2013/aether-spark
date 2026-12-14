"""tools/golden_taxonomies_ci.sh (data-plane.md, 5c1b and 5c2a): the one step text both CI jobs
run. With a stand-in tools/golden_taxonomies.py: its warnings reach the run's summary under the
architecture's heading, its failure fails the step (pipefail through tee) and writes no summary,
and a missing variable stops it. ci.yml: both jobs run it with the same cache key, the stack-test
job before layer 3 cuts the network, and hands the folder to the stack test. Standard library
only."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")
linux_only = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None, reason="bash; CI runs it on Linux"
)
WARNING = "::warning title=golden cache::https/xbrl.fasb.org/x.xsd was in the restored cache"


def _run(tmp_path: Path, output: str, code: int, **env: str) -> tuple[int, str, str]:
    assert BASH is not None
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "golden_taxonomies_ci.sh", repo / "tools")
    # The stand-in prints what the real tool would and ends with its exit code
    (repo / "tools" / "golden_taxonomies.py").write_text(
        f"import sys\nprint({output!r}, end='')\nsys.exit({code})\n", encoding="utf-8"
    )
    # The script runs python3; not every host has one on the system path (the dev container has
    # none; CI, PR #214, as #208), so it is this test's own interpreter, first on the path
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    (bin_dir / "python3").chmod(0o755)
    path = f"{bin_dir}:/usr/bin:/bin"
    assert shutil.which("python3", path=path) == str(bin_dir / "python3")
    temp = tmp_path / "temp"
    temp.mkdir()
    summary = tmp_path / "summary.md"
    summary.write_text("", encoding="utf-8")
    variables = {
        "PATH": path,
        "RUNNER_TEMP": str(temp),
        "GITHUB_STEP_SUMMARY": str(summary),
        "ARCH": "arm64",
    }
    done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in tool
        [BASH, "tools/golden_taxonomies_ci.sh"],
        cwd=repo,
        env={k: v for k, v in (variables | env).items() if v},
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout, summary.read_text(encoding="utf-8")


@linux_only
def test_a_clean_build_writes_no_summary(tmp_path: Path) -> None:
    code, out, summary = _run(tmp_path, "golden-taxonomies: 130 files\n", 0)
    assert (code, summary) == (0, "")
    assert "130 files" in out


@linux_only
def test_each_warning_reaches_the_summary_under_the_architectures_heading(tmp_path: Path) -> None:
    output = f"golden-taxonomies: 130 files\n{WARNING}\n{WARNING} 2\n"
    code, out, summary = _run(tmp_path, output, 0)
    assert code == 0
    assert out.count("::warning") == 2  # the annotations themselves, for GitHub
    assert summary == (
        "### Golden taxonomies: the cache (arm64)\n\n"
        "- https/xbrl.fasb.org/x.xsd was in the restored cache\n"
        "- https/xbrl.fasb.org/x.xsd was in the restored cache 2\n"
    )


@linux_only
def test_a_failed_build_fails_the_step_through_tee(tmp_path: Path) -> None:
    code, out, summary = _run(tmp_path, "golden-taxonomies: not fetched; no folder left\n", 1)
    # The tool's own failure (1, through tee), not a missing command (127)
    assert code == 1
    assert "no folder left" in out
    assert summary == ""


@linux_only
def test_a_missing_variable_stops_it_before_anything_runs(tmp_path: Path) -> None:
    code, out, _summary = _run(tmp_path, "ran\n", 0, ARCH="")
    assert code != 0
    assert "ran" not in out


def _job(text: str, name: str) -> str:
    found = re.search(rf"\n  {name}:\n(.*?)(?=\n  # |\n  [a-z-]+:\n|\Z)", text, re.DOTALL)
    assert found is not None, name
    return found.group(1)


def test_both_jobs_run_the_one_step_with_the_same_cache_key() -> None:
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    keys = re.findall(r"key: (golden-taxonomies-\$\{\{ hashFiles\([^)]*\) \}\})", text)
    assert len(keys) == 2 and keys[0] == keys[1]
    for name in ("golden", "stack"):
        job = _job(text, name)
        assert "run: bash tools/golden_taxonomies_ci.sh" in job, name
        assert "ARCH: ${{ matrix.arch }}" in job, name
    # Only the golden job saves the cache; the stack-test job reads it
    assert "actions/cache/save@" in _job(text, "golden")
    assert "actions/cache/save@" not in _job(text, "stack")


def test_the_stack_job_builds_the_folder_before_layer_3_and_hands_it_over() -> None:
    job = _job((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"), "stack")
    build, layer3 = job.index("golden_taxonomies_ci.sh"), job.index("tests/stack/layer3.sh")
    assert build < layer3
    step = job[layer3:].split("\n      - ")[0].rstrip()
    assert step.endswith("AETHERSPARK_GOLDEN_TAXONOMY_DIR: ${{ runner.temp }}/golden-taxonomies")
    # Workflow commands stopped with a random token in the same step, before the test prints
    # anything (the 5c2a review: failure output can quote a filing)
    start = job.rfind("\n      - ", 0, layer3)
    assert "echo \"::stop-commands::$(python3 -I -c 'import secrets;" in job[start:layer3]
