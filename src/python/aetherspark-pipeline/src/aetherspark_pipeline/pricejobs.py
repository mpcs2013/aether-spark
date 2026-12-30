"""The price jobs (docs/architecture/prices.md, sections 1 and 2): the queue in price_ops.job_runs,
and one batch from its contract to the store.

Each of the batch's files is copied from the price raw folder into the job's in-memory folder and
hashed again on the way (the folder is writable from Windows on the desktop, so nothing in it is
trusted: no link is followed, only regular files are read). A batch is checked whole before any
row of it is stored: a first pass reads every file and stores nothing, a second pass copies each
file again (hashed again) and inserts its parts that the store does not hold yet. So a refused
file loads nothing, and a batch run again adds only what is missing.

The data Postgres is in every backup, which cannot be deleted, so every reason written here is a
fixed code (pricefiles.PriceRefused) or a count: never a value, ticker or date from a file, and
never ClickHouse's own message, which can quote one (the security review's MUST 2)."""

from __future__ import annotations

import sys

if sys.platform == "win32":
    raise ImportError("the price jobs need Linux (O_NOFOLLOW, dir_fd); their tests skip elsewhere")

import csv
import hashlib
import os
import re
import shutil
import stat
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from aetherspark_common.contracts.price_job import PriceFile, PriceJob
from pydantic import ValidationError

from .clickhouse import StoreRefused
from .pricefiles import (
    ORDER,
    SOURCE,
    PriceRefused,
    Read,
    Security,
    Tickers,
    clickhouse_time,
    open_text,
    parts,
    read_rows,
)
from .settings import Settings

if TYPE_CHECKING:
    import psycopg

TARGET = {"tickers": "prices.securities", "actions": "prices.actions", "stocks": "prices.daily"}
_BATCH = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}[.](csv|zip)")
_CHUNK = 1024 * 1024


class PriceStore(Protocol):
    """What a batch needs of the store (clickhouse.ClickHouse; a stand-in in the tests)."""

    def stored_parts(self, table: str, batch_id: str) -> set[int]: ...

    def stored_securities(self, source: str) -> list[tuple[str, str, str | None, str | None]]: ...

    def insert_prices(self, table: str, rows: list[dict[str, Any]]) -> None: ...


@dataclass(frozen=True)
class PriceJobRow:
    """One claimed batch: its row id, batch id, contract (as stored) and attempt count."""

    id: int
    batch_id: str
    contract: Any
    attempts: int


def read_contract(batch_id: str, contract: object) -> PriceJob:
    """The batch's contract, strictly; it must name the job row's own batch, each table once."""
    try:
        job = PriceJob.model_validate(contract)
    except ValidationError:
        raise PriceRefused("contract") from None
    if job.batch_id != batch_id or not _BATCH.fullmatch(job.batch_id):
        raise PriceRefused("contract")
    tables = [f.table for f in job.files]
    names = [f.name for f in job.files]
    if len(set(tables)) != len(tables) or len(set(names)) != len(names):
        raise PriceRefused("contract")
    if not all(_NAME.fullmatch(n) for n in names):
        raise PriceRefused("contract")
    return job


def _open_dir(name: str, parent: int) -> int:
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError:
        raise PriceRefused("file") from None


def copy_file(settings: Settings, batch_id: str, file: PriceFile, target: Path) -> None:
    """Copies `<prices>/<batch_id>/<name>` to `target`, hashing it; any difference from the
    contract refuses the batch."""
    root = os.open(settings.prices_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        folder = _open_dir(batch_id, root)
        try:
            try:
                source = os.open(
                    file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder
                )
            except OSError:
                raise PriceRefused("file", file.name) from None
            try:
                if not stat.S_ISREG(os.fstat(source).st_mode):
                    raise PriceRefused("file", file.name)
                digest = hashlib.sha256()
                size = 0
                out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                try:
                    while chunk := os.read(source, _CHUNK):
                        size += len(chunk)
                        if size > file.size:
                            raise PriceRefused("size", file.name)
                        digest.update(chunk)
                        os.write(out, chunk)
                finally:
                    os.close(out)
            finally:
                os.close(source)
        finally:
            os.close(folder)
    finally:
        os.close(root)
    if size != file.size:
        raise PriceRefused("size", file.name)
    if digest.hexdigest() != file.sha256:
        raise PriceRefused("hash", file.name)


def _stored_tickers(store: PriceStore) -> Tickers:
    tickers = Tickers()
    for security, ticker, first, last in store.stored_securities(SOURCE):
        tickers.add(
            Security(
                security,
                ticker,
                date.fromisoformat(first) if first else None,
                date.fromisoformat(last) if last else None,
            )
        )
    return tickers


def _pass(
    settings: Settings,
    job: PriceJob,
    store: PriceStore,
    folder: Path,
    *,
    insert: bool,
    alive: Callable[[], None],
) -> tuple[dict[str, int], int, int]:
    """One pass over the batch's files in their order. Returns the rows per table, the ticker
    list's rows of other provider tables, and the parts already stored."""
    tickers = _stored_tickers(store)
    by_table: dict[str, PriceFile] = {f.table: f for f in job.files}
    counts: dict[str, int] = {}
    other = already = 0
    fetched_at = clickhouse_time(job.fetched_at)
    for table in ORDER:
        file = by_table.get(table)
        if file is None:
            continue
        copy = folder / file.name
        copy_file(settings, job.batch_id, file, copy)
        try:
            stored = store.stored_parts(TARGET[table], job.batch_id) if insert else set()
            read = Read()
            rows = 0
            with open_text(copy, file.name, settings.price_max_unpacked_bytes) as text:
                checked = read_rows(
                    table,
                    text,
                    file.name,
                    batch_id=job.batch_id,
                    fetched_at=fetched_at,
                    tickers=tickers,
                    max_rows=settings.price_max_rows,
                )
                for index, part in enumerate(parts(checked, settings.price_part_rows, read)):
                    rows += len(part)
                    alive()
                    if not insert:
                        continue
                    if index in stored:
                        already += 1
                        continue
                    for row in part:
                        row["batch_part"] = index
                    store.insert_prices(TARGET[table], part)
            counts[table] = rows
            other += read.other
        finally:
            copy.unlink(missing_ok=True)
    return counts, other, already


def _nothing() -> None:
    return None


def process(
    settings: Settings,
    job: PriceJobRow,
    store: PriceStore,
    alive: Callable[[], None] = _nothing,
) -> tuple[bool, str]:
    """One batch: checked whole, then stored. Returns (done, reason). `alive` is called once a part
    (the worker's heartbeat). Raises StoreUnavailable when the store does not answer (the batch
    goes back to the queue)."""
    folder = settings.job_dir / f"price-{job.id}"
    try:
        contract = read_contract(job.batch_id, job.contract)
        folder.mkdir(mode=0o700)
        _pass(settings, contract, store, folder, insert=False, alive=alive)
        counts, other, already = _pass(settings, contract, store, folder, insert=True, alive=alive)
    except PriceRefused as refused:
        return False, refused.reason
    except StoreRefused:
        return False, "store"
    except (OSError, EOFError, ValueError, MemoryError, zlib.error, zipfile.BadZipFile, csv.Error):
        # A corrupt stream, a full job folder, memory: the file cannot be read as it stands. Its
        # message is never kept (it can quote the file); the reason is the code alone
        return False, "file"
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    reason = "loaded" + "".join(f" {t} {counts[t]}" for t in ORDER if t in counts)
    if other:
        reason += f" other {other}"
    if already:
        reason += f" already {already}"
    return True, reason


# --- the queue (price_ops.job_runs; the pipeline may read it and update its status columns only)


def recover_stuck(conn: psycopg.Connection[Any], stuck_after: timedelta) -> tuple[int, int]:
    """A batch left in `running` past `stuck_after` goes back to the queue once, then fails."""
    with conn.transaction():
        rows = conn.execute(
            """
            UPDATE price_ops.job_runs
               SET status      = CASE WHEN attempts >= 2 THEN 'failed' ELSE 'queued' END,
                   reason      = CASE WHEN attempts >= 2 THEN 'stuck twice' ELSE 'stuck' END,
                   started_at  = CASE WHEN attempts >= 2 THEN started_at END,
                   finished_at = CASE WHEN attempts >= 2 THEN now() END
             WHERE status = 'running' AND started_at < now() - %s
            RETURNING status
            """,
            (stuck_after,),
        ).fetchall()
    failed = sum(1 for (status,) in rows if status == "failed")
    return len(rows) - failed, failed


def claim(conn: psycopg.Connection[Any]) -> PriceJobRow | None:
    """The oldest queued batch, marked `running` with one more attempt; None when there is none."""
    with conn.transaction():
        row = conn.execute(
            """
            WITH next AS (
                SELECT id FROM price_ops.job_runs
                 WHERE status = 'queued'
                 ORDER BY id
                 LIMIT 1
                   FOR UPDATE SKIP LOCKED
            )
            UPDATE price_ops.job_runs AS j
               SET status = 'running', attempts = j.attempts + 1,
                   started_at = now(), finished_at = NULL, reason = NULL
              FROM next
             WHERE j.id = next.id
            RETURNING j.id, j.batch_id, j.contract, j.attempts
            """
        ).fetchone()
    if row is None:
        return None
    return PriceJobRow(id=row[0], batch_id=row[1], contract=row[2], attempts=row[3])


def finish(conn: psycopg.Connection[Any], job: PriceJobRow, *, ok: bool, reason: str) -> None:
    """The batch's end, `done` or `failed`, with its code or counts."""
    with conn.transaction():
        conn.execute(
            """
            UPDATE price_ops.job_runs
               SET status = %s, reason = %s, finished_at = now()
             WHERE id = %s AND status = 'running'
            """,
            ("done" if ok else "failed", reason, job.id),
        )


def release(conn: psycopg.Connection[Any], job: PriceJobRow, reason: str) -> None:
    """A batch given back (the worker stopping, or the store not answering): queued again, the
    attempt not counted. `reason` is `stopped` or `unavailable`."""
    with conn.transaction():
        conn.execute(
            """
            UPDATE price_ops.job_runs
               SET status = 'queued', reason = %s, started_at = NULL,
                   attempts = GREATEST(attempts - 1, 0)
             WHERE id = %s AND status = 'running'
            """,
            (reason, job.id),
        )
