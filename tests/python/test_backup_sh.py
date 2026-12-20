"""deploy/backup/backup.sh's Spark paths (cutover.md, stage 2, decisions 5 and 6; PR 2b), with a
stand-in `docker`: on the Spark the job runs over TLS by name (the TLS repository file, restic
trusting only the CA's root, the Spark's Compose overlay); run as root it hands its containers
copies of the sealed store and the package feed; and a run while the shared lock is held is refused
before anything starts. The desktop's path stays plain HTTP. CI's stack test runs the real job
(B1-B9); these run where its Spark paths cannot: without the Spark."""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "backup" / "backup.sh"
SPARK_OVERLAY = ROOT / "deploy" / "compose" / "stack" / "spark.yaml"
BASH = shutil.which("bash")
FLOCK = shutil.which("flock")
# The job's staging folder must be on a tmpfs (backup.sh refuses another); each test uses its own
SHM = Path("/dev/shm")  # noqa: S108 - a fresh, uniquely named folder per test, removed by the job

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None or FLOCK is None or not SHM.is_dir(),
    reason="bash scripts run where the stack runs (Linux, with flock and /dev/shm); CI runs these",
)

SNAPSHOT = "abcdef0123456789abcdef0123456789"
PATHS = ["/backup/ca", "/backup/keycloak", "/backup/sealed", "/backup/feed"]
DATA_PATHS = ["/backup/postgres-data", "/backup/clickhouse", "/backup/taxonomies"]
PIPELINE_ID = "aaaaaaaaaaaa"
INGESTER_ID = "bbbbbbbbbbbb"

# Records each call with the variables the job hands Compose, and answers as the stack would: the
# CA's root and the CA copy into the staging folder, a dump, a reachable target, a repository that
# opens, one snapshot with the paths the job uploaded. On the Spark also the data stores
# (cutover.md, stage 2, decision 8): the pipeline and the ingester running, the data Postgres's
# dump, size and checks, ClickHouse's size, tables, BACKUP and checks, the backup's metadata file.
# Knobs: NO_ROOT, CH_FAIL (BACKUP fails), PG_RLS (a table with row security), PG_KB (the data
# Postgres's size in KB)
FAKE_DOCKER = f"""#!/bin/bash
sealed_seen=no
[ -n "$(ls -A "$AETHERSPARK_SECRETS_STORE" 2>/dev/null)" ] && sealed_seen=yes
all="$*"
printf '%s\\t%s\\t%s\\t%s\\t%s\\n' "$AETHERSPARK_BACKUP_REPOSITORY" "$AETHERSPARK_SECRETS_STORE" \\
    "$AETHERSPARK_PACKAGE_FEED" "$sealed_seen" "${{all//$'\\n'/ }}" >> "$DOCKER_LOG"
case " $* " in
    *" backup-files /ca/certs/root_ca.crt /backup/tls/ "*)
        [ -n "$NO_ROOT" ] && exit 1
        echo root > "$AETHERSPARK_BACKUP_DIR/tls/root_ca.crt"; exit 0 ;;
    *" backup-files -a /ca/. /backup/ca/ "*)
        echo ca > "$AETHERSPARK_BACKUP_DIR/ca/ca.json"; exit 0 ;;
    *" cp -a /clickhouse-backup/snapshot/. "*)
        echo metadata > "$AETHERSPARK_BACKUP_DIR/clickhouse/backup/.backup"; exit 0 ;;
    *" exec -T postgres-auth "*) echo dump; exit 0 ;;
    *" exec -T postgres-data "*" pg_dump "*) echo data-dump; exit 0 ;;
    *" exec -T postgres-data "*"pg_database_size"*) echo "${{PG_KB:-100}}"; exit 0 ;;
    *" exec -T postgres-data "*)
        printf 'ref.filings\\ttable\\t3\\tabc\\n'
        printf 'row-security\\ttables\\t%s\\t\\n' "${{PG_RLS:-0}}"; exit 0 ;;
    *" exec -T clickhouse "*"bytes_on_disk"*) echo 200; exit 0 ;;
    *" exec -T clickhouse "*"system.tables"*) echo research.facts; exit 0 ;;
    *" exec -T clickhouse "*"BACKUP DATABASE"*) [ -n "$CH_FAIL" ] && exit 1; echo ok; exit 0 ;;
    *" exec -T clickhouse "*"cityHash64"*) printf 'research.facts\\trows\\t5\\t123\\n'; exit 0 ;;
    *" ps -q --status running pipeline "*) echo {PIPELINE_ID}; exit 0 ;;
    *" ps -q --status running ingester "*) echo {INGESTER_ID}; exit 0 ;;
    " inspect "*) echo healthy; exit 0 ;;
    *" backup --json "*)
        printf '%s\\n' "$@" | grep '^/backup/' | grep -v '^/backup/tls/' > "$DOCKER_LOG.paths"
        echo '{{"message_type": "summary", "snapshot_id": "{SNAPSHOT}"}}'; exit 0 ;;
    *" snapshots --json {SNAPSHOT} "*)
        printf '[{{"paths": ['
        sed 's/.*/"&"/' "$DOCKER_LOG.paths" | paste -sd, -
        printf ']}}]\\n'
        exit 0 ;;
esac
exit 0
"""


def _setup(tmp_path: Path, *, root: bool = False) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    # backup.sh calls python3; the dev container has none on PATH (#208, #214)
    (bin_dir / "python3").symlink_to(sys.executable)
    if root:  # `id -u` says 0: the job takes its root path (as the Spark's timer runs it)
        fake_id = bin_dir / "id"
        fake_id.write_text(
            '#!/bin/bash\n[ "$1" = -u ] && { echo 0; exit 0; }\nexec /usr/bin/id "$@"\n'
        )
        fake_id.chmod(0o755)
    secrets = tmp_path / "run" / "secrets"
    secrets.mkdir(parents=True)
    for name in ("backup-repository", "backup-repository-tls", "backup-key-password"):
        (secrets / name).write_text("value\n")
    store = tmp_path / "store"
    store.mkdir()
    (store / "keycloak-db-password.age").write_text("sealed\n")
    feed = tmp_path / "feed"
    feed.mkdir()
    (feed / "ostium.test.0.0.1.nupkg").write_text("package\n")
    # The machine's own swap must not decide a test: a stand-in with its header line only
    swaps = tmp_path / "swaps"
    swaps.write_text("Filename\tType\tSize\tUsed\tPriority\n")
    taxonomies = tmp_path / "taxonomies"
    taxonomies.mkdir()
    (taxonomies / "MANIFEST.sha256").write_text("0" * 64 + "  https/example/a.xsd\n")
    staging = SHM / f"aetherspark-backup-test-{uuid.uuid4().hex}" / "backup"
    if sys.platform == "win32":  # never runs there (pytestmark); mypy checks it there too
        uid, gid = 1000, 1000
    else:
        uid, gid = os.getuid(), os.getgid()
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "DOCKER_LOG": str(tmp_path / "docker.log"),
        "AETHERSPARK_SECRETS_DIR": str(secrets),
        "AETHERSPARK_SECRETS_STORE": str(store),
        "AETHERSPARK_PACKAGE_FEED": str(feed),
        "AETHERSPARK_BACKUP_DIR": str(staging),
        "AETHERSPARK_BACKUP_MARKER": str(tmp_path / "backup-last"),
        "AETHERSPARK_UID": str(uid),
        "AETHERSPARK_GID": str(gid),
        "AETHERSPARK_SWAPS_FILE": str(swaps),
        "AETHERSPARK_TAXONOMY_DIR": str(taxonomies),
        "AETHERSPARK_LOG_DIR": str(tmp_path / "logs"),
    }


def _run(env: dict[str, str], *args: str) -> tuple[int, str, list[dict[str, str]]]:
    assert BASH is not None
    done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(SCRIPT), *args], env=env, capture_output=True, text=True, check=False
    )
    log = Path(env["DOCKER_LOG"])
    keys = ("repository", "store", "feed", "sealed_seen", "args")
    lines = log.read_text().splitlines() if log.exists() else []
    calls = [dict(zip(keys, line.split("\t", 4), strict=True)) for line in lines]
    return done.returncode, done.stdout + done.stderr, calls


def _compose(calls: list[dict[str, str]]) -> list[dict[str, str]]:
    """The Compose calls (the plain `docker start` and `inspect` of the writers are not)."""
    return [c for c in calls if c["args"].startswith("compose ")]


def _restic(calls: list[dict[str, str]]) -> list[str]:
    """The calls that run restic in the job's container (service `backup`, no other entrypoint)."""
    return [
        c["args"]
        for c in calls
        if " backup " in f" {c['args']} " and "--entrypoint" not in c["args"]
    ]


def test_on_the_spark_the_job_runs_over_tls_by_name(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa"}
    rc, out, calls = _run(env, "run")
    assert rc == 0, out
    assert f"snapshot {SNAPSHOT[:8]}" in out
    restic = _restic(calls)
    assert restic and all("--cacert /backup/tls/root_ca.crt" in c for c in restic), restic
    assert {c["repository"] for c in calls} == {"backup-repository-tls"}
    # Every Compose call with the Spark's overlay, as up.sh makes them
    assert all(f"-f {SPARK_OVERLAY}" in c["args"] for c in _compose(calls)), calls[0]["args"]
    assert not Path(env["AETHERSPARK_BACKUP_DIR"]).exists()  # the staging folder is gone
    assert Path(env["AETHERSPARK_BACKUP_MARKER"]).read_text().strip()


def test_on_the_desktop_the_job_stays_plain_http(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    rc, out, calls = _run(env, "run")
    assert rc == 0, out
    assert all("--cacert" not in c for c in _restic(calls))
    assert {c["repository"] for c in calls} == {"backup-repository"}
    assert not any("spark.yaml" in c["args"] for c in calls)
    assert not any("/backup/tls/" in c["args"] for c in calls)  # no root copied for plain HTTP


def test_run_as_root_the_containers_read_copies_in_the_staging_folder(tmp_path: Path) -> None:
    env = {**_setup(tmp_path, root=True), "AETHERSPARK_PLACE": "home.arpa"}
    staging = env["AETHERSPARK_BACKUP_DIR"]
    rc, out, calls = _run(env, "run")
    assert rc == 0, out
    assert {c["store"] for c in _compose(calls)} == {f"{staging}/sealed"}
    assert {c["feed"] for c in _compose(calls)} == {f"{staging}/feed"}
    # restic saw the store's copy; the store itself is untouched
    upload = next(c for c in calls if " backup --json " in f" {c['args']} ")
    assert upload["sealed_seen"] == "yes"
    assert (Path(env["AETHERSPARK_SECRETS_STORE"]) / "keycloak-db-password.age").is_file()
    assert not Path(staging).exists()


def test_run_as_root_with_an_empty_store_makes_no_snapshot(tmp_path: Path) -> None:
    env = {**_setup(tmp_path, root=True), "AETHERSPARK_PLACE": "home.arpa"}
    for f in Path(env["AETHERSPARK_SECRETS_STORE"]).iterdir():
        f.unlink()
    rc, out, calls = _run(env, "run")
    assert rc == 1
    assert "the sealed store is empty or missing" in out
    assert not _restic(calls)


def test_without_the_ca_s_root_the_spark_s_job_stops(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa", "NO_ROOT": "1"}
    rc, out, calls = _run(env, "run")
    assert rc == 1
    assert "no CA root for TLS to the target" in out and "AETHERSPARK_BACKUP_ROOT_FILE" in out
    assert not _restic(calls)
    # A machine without its CA: the owner's root certificate instead, with its fingerprint shown
    der = b"a stand-in certificate's bytes"
    root_file = tmp_path / "root.crt"
    root_file.write_bytes(
        b"-----BEGIN CERTIFICATE-----\n" + base64.encodebytes(der) + b"-----END CERTIFICATE-----\n"
    )
    rc, out, _ = _run({**env, "AETHERSPARK_BACKUP_ROOT_FILE": str(root_file)}, "run")
    assert rc == 0, out
    assert f"fingerprint {hashlib.sha256(der).hexdigest()}" in out
    # ... and never a file that is no certificate
    root_file.write_text("not a certificate\n")
    rc, out, _ = _run({**env, "AETHERSPARK_BACKUP_ROOT_FILE": str(root_file)}, "run")
    assert rc == 1 and "is not a certificate" in out


def test_on_the_spark_tls_cannot_be_switched_off(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa", "AETHERSPARK_BACKUP_TLS": "0"}
    rc, out, calls = _run(env, "run")
    assert rc == 0, out
    assert {c["repository"] for c in calls} == {"backup-repository-tls"}
    assert all("--cacert /backup/tls/root_ca.crt" in c for c in _restic(calls))


def test_as_root_the_stack_s_account_must_be_named_and_not_root(tmp_path: Path) -> None:
    base = {**_setup(tmp_path, root=True), "AETHERSPARK_PLACE": "home.arpa"}
    for uid, gid in (("0", "0"), ("1000", "0"), ("", "1000")):
        rc, out, calls = _run({**base, "AETHERSPARK_UID": uid, "AETHERSPARK_GID": gid}, "run")
        assert rc == 2, (uid, gid, out)
        assert "set AETHERSPARK_UID and AETHERSPARK_GID to the stack's account" in out
        assert calls == []


def test_as_root_on_the_spark_no_run_while_swap_is_on(tmp_path: Path) -> None:
    env = {**_setup(tmp_path, root=True), "AETHERSPARK_PLACE": "home.arpa"}
    with Path(env["AETHERSPARK_SWAPS_FILE"]).open("a") as swaps:
        swaps.write("/swap.img\tfile\t16777212\t88\t-2\n")
    rc, out, calls = _run(env, "run")
    assert rc == 1
    assert "swap is on" in out
    assert not _restic(calls)


def test_a_run_while_the_lock_is_held_is_refused_before_anything_starts(tmp_path: Path) -> None:
    assert FLOCK is not None
    env = _setup(tmp_path)
    lock = Path(env["AETHERSPARK_SECRETS_DIR"]).parent / "stack.lock"
    holder = subprocess.Popen([FLOCK, str(lock), "sleep", "30"])  # noqa: S603
    try:
        for _ in range(50):
            probe = subprocess.run(  # noqa: S603
                [FLOCK, "-n", str(lock), "true"], check=False, capture_output=True
            )
            if probe.returncode != 0:
                break  # the holder has it
            time.sleep(0.1)
        rc, out, calls = _run(env, "run")
    finally:
        holder.kill()
        holder.wait()
    assert rc == 1
    assert "another backup, restore or start of the stack is running" in out
    assert calls == []
    assert not Path(env["AETHERSPARK_BACKUP_DIR"]).exists()
    # The setting alone does not skip the lock: only with up.sh's own lock open as fd 9
    holder = subprocess.Popen([FLOCK, str(lock), "sleep", "30"])  # noqa: S603
    try:
        time.sleep(0.3)
        rc, out, calls = _run({**env, "AETHERSPARK_STACK_LOCK_HELD": "1"}, "run")
        assert rc == 1 and calls == [], out
        assert BASH is not None
        # As up.sh calls it: the lock file open on fd 9 (up.sh holds it; here the holder does)
        done = subprocess.run(  # noqa: S603
            [
                BASH,
                "-c",
                'exec 9>"$1"; shift; exec "$@"',
                "up",
                str(lock),
                BASH,
                str(SCRIPT),
                "run",
            ],
            env={**env, "AETHERSPARK_STACK_LOCK_HELD": "1"},
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        holder.kill()
        holder.wait()
    assert done.returncode == 0, done.stdout + done.stderr


# --- the data stores (cutover.md, stage 2, decision 8; PR 3a) -------------------------------------


def _index(calls: list[dict[str, str]], needle: str) -> int:
    """The position of the first call whose arguments hold `needle`."""
    return next(i for i, c in enumerate(calls) if needle in c["args"])


def _started(calls: list[dict[str, str]]) -> list[str]:
    return [c["args"].split()[1] for c in calls if c["args"].startswith("start ")]


def test_on_the_spark_the_snapshot_holds_the_data_stores(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa"}
    rc, out, calls = _run(env, "run")
    assert rc == 0, out
    upload = next(c for c in calls if " backup --json " in f" {c['args']} ")
    assert upload["args"].split()[-7:] == PATHS + DATA_PATHS
    # The writers stop before the first dump and are back, the same containers, after the last check
    stop = _index(calls, " stop pipeline")
    assert stop < _index(calls, " sh pg_dump ") < _index(calls, "BACKUP DATABASE")
    assert _index(calls, "cityHash64") < _index(calls, f"start {PIPELINE_ID}") < calls.index(upload)
    assert _started(calls) == [PIPELINE_ID, INGESTER_ID]
    # ClickHouse's volume is emptied first (a killed job's leftovers) and by the copy that moves it
    empties = [i for i, c in enumerate(calls) if "find /clickhouse-backup -mindepth 1" in c["args"]]
    assert empties and empties[0] < stop
    assert "the staging folder held" in out
    assert not (Path(env["AETHERSPARK_SECRETS_DIR"]).parent / "backup-stopped").exists()


def test_on_the_desktop_the_data_stores_stay_out(tmp_path: Path) -> None:
    rc, out, calls = _run(_setup(tmp_path), "run")
    assert rc == 0, out
    upload = next(c for c in calls if " backup --json " in f" {c['args']} ")
    assert upload["args"].split()[-4:] == PATHS
    data = ("postgres-data", "exec -T clickhouse", " stop pipeline", " stop ingester", "start ")
    assert [c for c in calls if any(s in c["args"] for s in data)] == []


def test_a_failed_clickhouse_backup_brings_the_writers_back(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa", "CH_FAIL": "1"}
    rc, out, calls = _run(env, "run")
    assert rc == 1
    assert "the ClickHouse backup failed" in out
    assert all(" backup --json " not in f" {c} " for c in _restic(calls))
    # ... and empties ClickHouse's volume after the BACKUP that may have left files there
    assert _started(calls) == [PIPELINE_ID, INGESTER_ID]
    assert _index(calls, "BACKUP DATABASE") < max(
        i for i, c in enumerate(calls) if "find /clickhouse-backup -mindepth 1" in c["args"]
    )
    assert not Path(env["AETHERSPARK_BACKUP_DIR"]).exists()
    assert not (Path(env["AETHERSPARK_SECRETS_DIR"]).parent / "backup-stopped").exists()


def test_a_killed_job_s_writers_are_started_before_anything_else(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa"}
    left = Path(env["AETHERSPARK_SECRETS_DIR"]).parent / "backup-stopped"
    left.write_text("cccccccccccc\n")
    rc, out, calls = _run(env, "run")
    assert rc == 0, out
    assert _started(calls)[0] == "cccccccccccc"
    assert _index(calls, "start cccccccccccc") < _index(calls, " stop pipeline")
    assert not left.exists()


def test_row_level_security_stops_the_snapshot(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa", "PG_RLS": "1"}
    rc, out, calls = _run(env, "run")
    assert rc == 1
    assert "row-level security" in out
    assert all(" backup --json " not in f" {c} " for c in _restic(calls))
    assert _started(calls) == [PIPELINE_ID, INGESTER_ID]


def test_without_room_in_memory_for_the_dumps_nothing_stops(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa", "PG_KB": str(10**12)}
    rc, out, calls = _run(env, "run")
    assert rc == 1
    assert "the in-memory folder has" in out
    assert not any(" stop pipeline" in c["args"] for c in calls)


def test_without_the_taxonomy_manifest_no_snapshot(tmp_path: Path) -> None:
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa"}
    (Path(env["AETHERSPARK_TAXONOMY_DIR"]) / "MANIFEST.sha256").unlink()
    rc, out, calls = _run(env, "run")
    assert rc == 1
    assert "has no MANIFEST.sha256" in out
    assert all(" backup --json " not in f" {c} " for c in _restic(calls))
    assert _started(calls) == [PIPELINE_ID, INGESTER_ID]


def test_an_owner_command_running_stops_the_spark_s_run_before_any_writer(tmp_path: Path) -> None:
    assert FLOCK is not None
    env = {**_setup(tmp_path), "AETHERSPARK_PLACE": "home.arpa"}
    logs = Path(env["AETHERSPARK_LOG_DIR"])
    logs.mkdir()
    holder = subprocess.Popen([FLOCK, str(logs / "owner.lock"), "sleep", "30"])  # noqa: S603
    try:
        for _ in range(50):
            probe = subprocess.run(  # noqa: S603
                [FLOCK, "-n", str(logs / "owner.lock"), "true"], check=False, capture_output=True
            )
            if probe.returncode != 0:
                break
            time.sleep(0.1)
        rc, out, calls = _run(env, "run")
    finally:
        holder.kill()
        holder.wait()
    assert rc == 1
    assert "an owner command" in out and "is running" in out
    assert not any(" stop " in c["args"] or "postgres-data" in c["args"] for c in calls)
