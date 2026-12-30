"""The worker's loop (data-plane.md, section 4): one job at a time, from claim to `done` or
`failed`; stuck jobs recovered; a stop (SIGTERM) gives the job in hand back to the queue, and so
does a fact store that does not answer (the job is not the cause). When no filing waits, the
oldest price batch is taken (prices.md, section 2; pricejobs.py)."""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import facts, jobs, pricejobs
from .clickhouse import ClickHouse, StoreRefused, StoreUnavailable
from .jobfiles import JobRefused, copy_files, read_contract
from .sandbox import Limits, Outcome, parse_job
from .settings import Settings

if TYPE_CHECKING:
    import psycopg

log = logging.getLogger("pipeline")


class Stopping(Exception):
    """Raised from the SIGTERM handler: finish nothing, give the job back."""


def touch(path: Path) -> None:
    path.touch(exist_ok=True)


def process(settings: Settings, job: jobs.Job, store: facts.FactStore) -> Outcome:
    """One job: its contract, its files copied and hashed into an in-memory folder, the parse in a
    child process, then its new facts into the store. The folder is removed whatever happens.
    Raises StoreUnavailable when the store does not answer."""
    folder = settings.job_dir / str(job.id)
    home = settings.job_dir / f"{job.id}.home"
    try:
        contract = read_contract(job.accession_no, job.contract)
        folder.mkdir(mode=0o700)
        copied = copy_files(settings, contract, folder)
        instances = [f.name for f in contract.files if f.kind == "instance"]
        checked = f"checked: {len(copied)} files, hashes as in the contract"
        if not instances:
            return Outcome(True, f"{checked}; no XBRL instance, so no facts")
        if len(instances) > 1:
            return Outcome(False, f"{checked}; more than one instance: {', '.join(instances)}")
        limits = Limits(
            settings.child_memory_bytes, settings.child_cpu_seconds, settings.child_wall_seconds
        )
        parsed = parse_job(folder, instances[0], settings.taxonomy_dir, limits)
        if not parsed.ok:
            return parsed
        # A version-1 contract (its header could not be read, 4c1) keeps the stored-under company
        labelled = not (isinstance(job.contract, dict) and job.contract.get("version") == 1)
        prepared = facts.prepare(contract, parsed.report, parsed.rows, labelled=labelled)
        inserted, stored = facts.load(store, contract, prepared)
        loaded = f"{inserted} facts loaded, {stored} already stored"
        if prepared.duplicates:
            loaded += f", {prepared.duplicates} equal duplicates loaded once"
        if prepared.conflicting:
            loaded += f", {prepared.conflicting} left out (the same context, different values)"
        if prepared.anomalies:
            loaded += f"; {len(prepared.anomalies)} anomaly records"
        if prepared.not_filers:
            loaded += (
                f"; co-registrant CIK {', '.join(map(str, sorted(prepared.not_filers)))} not among"
                " the SEC's filers: its member kept as a dimension of the parent's facts"
            )
        report = {**parsed.report, "anomalies": prepared.anomalies}
        return Outcome(True, f"{checked}; {parsed.reason}; {loaded}", report, parsed.rows)
    except JobRefused as refused:
        return Outcome(False, str(refused))
    except facts.LoadRefused as refused:
        return Outcome(False, f"not loaded: {refused}")
    except StoreRefused as refused:
        return Outcome(False, str(refused))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)


def price_batch(settings: Settings, conn: psycopg.Connection[Any], store: ClickHouse) -> bool:
    """One price batch, if one waits: claimed, loaded (pricejobs.process), its end recorded.
    Returns whether there was one. Its log line carries the batch id and the reason only, which
    are codes and counts (pricejobs.py)."""
    requeued, failed = pricejobs.recover_stuck(conn, settings.stuck_after)
    if requeued or failed:
        log.warning("stuck price batches: %d queued again, %d failed", requeued, failed)
    batch = pricejobs.claim(conn)
    if batch is None:
        return False
    try:
        ok, reason = pricejobs.process(
            settings, batch, store, alive=lambda: touch(settings.heartbeat_file)
        )
    except Stopping:
        pricejobs.release(conn, batch, "stopped")
        log.info("price batch %s given back: the worker is stopping", batch.batch_id)
        raise
    except StoreUnavailable:
        pricejobs.release(conn, batch, "unavailable")
        log.warning("price batch %s given back: ClickHouse did not answer", batch.batch_id)
        time.sleep(settings.store_retry_seconds)
        return True
    pricejobs.finish(conn, batch, ok=ok, reason=reason)
    touch(settings.heartbeat_file)
    log.log(
        logging.INFO if ok else logging.WARNING,
        "price batch %s %s: %s",
        batch.batch_id,
        "done" if ok else "failed",
        reason,
    )
    return True


def run(settings: Settings, conn: psycopg.Connection[Any], store: facts.FactStore) -> None:
    """Works until stopped: recover stuck jobs, claim one, process it, record the outcome."""
    settings.job_dir.mkdir(mode=0o700, exist_ok=True)
    while True:
        requeued, failed = jobs.recover_stuck(conn, settings.stuck_after)
        if requeued or failed:
            log.warning("stuck jobs: %d queued again, %d failed", requeued, failed)
        job = jobs.claim(conn)
        touch(settings.heartbeat_file)
        if job is None:
            if isinstance(store, ClickHouse) and price_batch(settings, conn, store):
                continue
            time.sleep(settings.poll_seconds)
            continue
        try:
            outcome = process(settings, job, store)
        except Stopping:
            jobs.release(conn, job, "the worker was stopped during the job")
            log.info("job %d (%s) given back: the worker is stopping", job.id, job.accession_no)
            raise
        except StoreUnavailable as down:
            jobs.release(conn, job, str(down))
            log.warning("job %d (%s) given back: %s", job.id, job.accession_no, down)
            time.sleep(settings.store_retry_seconds)
            continue
        anomalies = outcome.report.get("anomalies") if outcome.ok else None
        jobs.finish(
            conn,
            job,
            ok=outcome.ok,
            reason=outcome.reason,
            anomalies=anomalies if isinstance(anomalies, list) else (),
        )
        touch(settings.heartbeat_file)
        level = logging.INFO if outcome.ok else logging.WARNING
        log.log(
            level,
            "job %d (%s) %s: %s",
            job.id,
            job.accession_no,
            "done" if outcome.ok else "failed",
            outcome.reason,
        )
