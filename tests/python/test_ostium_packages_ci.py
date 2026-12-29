"""The early check's Ostium packages in CI (exchange O-060; docs/runbooks/ostium-packages.md): only
the job ostium-packages reads Ostium's feed for the stack test, in one step, and the stack jobs get
its folder through the cache with the same key, with no feed access of their own."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github" / "workflows" / "ci.yml"
CREDENTIAL = "NuGetPackageSourceCredentials_ostium"


def _job(text: str, name: str) -> str:
    found = re.search(rf"\n  {name}:\n(.*?)(?=\n  # |\n  [a-z-]+:\n|\Z)", text, re.DOTALL)
    assert found is not None, name
    return found.group(1)


def _steps(job: str) -> list[str]:
    return job.split("\n      - ")[1:]


def test_the_packages_job_has_the_credential_in_its_restore_step_only() -> None:
    job = _job(CI.read_text(encoding="utf-8"), "ostium-packages")
    assert "packages: read" in job
    with_credential = [s for s in _steps(job) if CREDENTIAL in s]
    assert len(with_credential) == 1
    # No build server outlives the step with the credential in its environment
    restore = "run: dotnet restore AetherSpark.slnx --locked-mode --disable-build-servers"
    assert restore in with_credential[0]
    assert "persist-credentials: false" in _steps(job)[0]


def test_the_stack_job_has_no_feed_access() -> None:
    job = _job(CI.read_text(encoding="utf-8"), "stack")
    assert "packages:" not in job
    assert CREDENTIAL not in job
    assert "needs: [changes, ostium-packages]" in job


def test_both_jobs_use_one_cache_key_and_the_stack_test_gets_the_folder() -> None:
    text = CI.read_text(encoding="utf-8")
    key = "key: ostium-feed-${{ hashFiles('**/packages.lock.json') }}"
    packages, stack = _job(text, "ostium-packages"), _job(text, "stack")
    assert key in packages and "actions/cache/save@" in packages
    restore = next(s for s in _steps(stack) if "path: ${{ runner.temp }}/ostium-feed" in s)
    assert restore.startswith("uses: actions/cache/restore@")
    assert key in restore and "fail-on-cache-miss: true" in restore
    layer3 = next(s for s in _steps(stack) if "tests/stack/layer3.sh" in s)
    assert "AETHERSPARK_OSTIUM_FEED: ${{ runner.temp }}/ostium-feed" in layer3
    assert _steps(stack).index(restore) < _steps(stack).index(layer3)
