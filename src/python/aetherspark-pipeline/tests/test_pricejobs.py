"""The price jobs (pricejobs.py; prices.md, sections 1 and 2): the contract checked, each file
copied without following a link and hashed again, a batch checked whole before any row is stored,
a batch run again adding only its missing parts, and every reason a code or a count. Made-up data
only."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

if sys.platform == "win32":
    pytest.skip("the price jobs need Linux (O_NOFOLLOW, dir_fd)", allow_module_level=True)

from aetherspark_pipeline.clickhouse import StoreRefused, StoreUnavailable
from aetherspark_pipeline.pricefiles import HEADERS, PriceRefused
from aetherspark_pipeline.pricejobs import PriceJobRow, process, read_contract
from aetherspark_pipeline.settings import Settings

BATCH = "20270104T050012Z-0a1b2c3d"
SEC = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK="
SENTINEL = "7777777.123"


def _csv(table: str, *rows: dict[str, str]) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADERS[table])
    for row in rows:
        writer.writerow([row[c] for c in HEADERS[table]])
    return out.getvalue().encode()


TICKERS = {
    "table": "stocks", "permaticker": "190001", "ticker": "MADE", "name": "Made Up Co",
    "category": "Domestic Common Stock", "isdelisted": "N", "siccode": "3571",
    "secfilings": SEC + "0007654390", "firstpricedate": "2015-01-02", "lastpricedate": "",
    "lastupdated": "2026-12-30",
}  # fmt: skip


def stock(day: str, close: str = "100.5") -> dict[str, str]:
    return {
        "ticker": "MADE", "date": day, "close": close, "volume": "1000", "closeadj": close,
        "closeunadj": close, "lastupdated": "2026-12-30",
    }  # fmt: skip


def contract(files: dict[str, tuple[str, bytes]], **change: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "version": 1,
        "batch_id": BATCH,
        "source": "sharadar",
        "fetched_at": "2027-01-04T05:00:12Z",
        "files": [
            {"table": t, "name": n, "sha256": hashlib.sha256(b).hexdigest(), "size": len(b)}
            for n, (t, b) in files.items()
        ],
    }
    doc.update(change)
    return doc


class FakeStore:
    """ClickHouse's price calls, in memory; `refuse` or `down` makes an insert fail."""

    def __init__(self) -> None:
        self.rows: dict[str, list[dict[str, Any]]] = {}
        self.refuse = False
        self.down = False

    def stored_parts(self, table: str, batch_id: str) -> set[int]:
        return {r["batch_part"] for r in self.rows.get(table, []) if r["batch_id"] == batch_id}

    def stored_securities(self, source: str) -> list[tuple[str, str, str | None, str | None]]:
        newest: dict[str, dict[str, Any]] = {}
        for row in self.rows.get("prices.securities", []):
            newest[row["security_id"]] = row
        return [
            (s, r["ticker"], r["first_price_date"], r["last_price_date"]) for s, r in newest.items()
        ]

    def insert_prices(self, table: str, rows: list[dict[str, Any]]) -> None:
        if self.down:
            raise StoreUnavailable("ClickHouse unreachable")
        if self.refuse:
            raise StoreRefused("ClickHouse refused (400): Cannot parse " + SENTINEL)
        self.rows.setdefault(table, []).extend(dict(r) for r in rows)


def setup(
    tmp_path: Path, files: dict[str, tuple[str, bytes]], **change: Any
) -> tuple[Settings, PriceJobRow]:
    prices = tmp_path / "prices"
    (prices / BATCH).mkdir(parents=True)
    for name, (_, data) in files.items():
        (prices / BATCH / name).write_bytes(data)
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    settings = Settings(database_host="x", prices_dir=prices, job_dir=jobs, price_part_rows=2)
    return settings, PriceJobRow(1, BATCH, contract(files, **change), 1)


def batch_files(*days: str) -> dict[str, tuple[str, bytes]]:
    return {
        "tickers.csv": ("tickers", _csv("tickers", TICKERS)),
        "stocks.csv": ("stocks", _csv("stocks", *[stock(d) for d in days])),
    }


def test_a_batch_loads_its_tables_in_parts_and_says_how_many(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28", "2026-12-29", "2026-12-30"))
    store = FakeStore()
    assert process(settings, job, store) == (True, "loaded tickers 1 stocks 3")
    daily = store.rows["prices.daily"]
    assert [r["batch_part"] for r in daily] == [0, 0, 1]
    assert {r["security_id"] for r in daily} == {"190001"}
    assert daily[0]["fetched_at"] == "2027-01-04 05:00:12.000"
    assert list((tmp_path / "jobs").iterdir()) == []


def test_a_batch_run_again_adds_only_its_missing_parts(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28", "2026-12-29", "2026-12-30"))
    store = FakeStore()
    process(settings, job, store)
    store.rows["prices.daily"] = [r for r in store.rows["prices.daily"] if r["batch_part"] == 0]
    ok, reason = process(settings, job, store)
    assert ok and reason == "loaded tickers 1 stocks 3 already 2"
    assert len(store.rows["prices.daily"]) == 3 and len(store.rows["prices.securities"]) == 1


def test_a_bad_line_late_in_a_file_stores_nothing_of_the_batch(tmp_path: Path) -> None:
    files = batch_files("2026-12-28", "2026-12-29")
    bad = _csv(
        "stocks", stock("2026-12-28"), stock("2026-12-29"), stock("2026-12-30", "-" + SENTINEL)
    )
    files["stocks.csv"] = ("stocks", bad)
    settings, job = setup(tmp_path, files)
    store = FakeStore()
    ok, reason = process(settings, job, store)
    # The made-up row's every close is negative: the first column checked is named
    assert (ok, reason) == (False, "value stocks.csv line 4 column close")
    assert store.rows == {}


def test_a_file_changed_after_its_hash_was_taken_is_refused(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28"))
    changed = _csv("stocks", stock("2026-12-28", "9"))
    (settings.prices_dir / BATCH / "stocks.csv").write_bytes(changed)
    ok, reason = process(settings, job, FakeStore())
    assert not ok and reason in ("hash stocks.csv", "size stocks.csv")


def test_a_link_in_place_of_a_file_is_refused(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28"))
    target = settings.prices_dir / BATCH / "stocks.csv"
    real = tmp_path / "elsewhere.csv"
    real.write_bytes(target.read_bytes())
    target.unlink()
    os.symlink(real, target)
    assert process(settings, job, FakeStore()) == (False, "file stocks.csv")


def test_a_batch_folder_that_is_a_link_is_refused(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28"))
    folder = settings.prices_dir / BATCH
    moved = tmp_path / "moved"
    folder.rename(moved)
    os.symlink(moved, folder)
    assert process(settings, job, FakeStore()) == (False, "file")


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28"))
    (settings.prices_dir / BATCH / "stocks.csv").unlink()
    assert process(settings, job, FakeStore()) == (False, "file stocks.csv")


@pytest.mark.parametrize(
    "change",
    [
        {"batch_id": "20270104T050012Z-ffffffff"},  # another batch than the row's
        {"version": 2},
        {"source": "other"},
        {"extra": True},
    ],
)
def test_a_contract_that_does_not_hold_is_refused(tmp_path: Path, change: dict[str, Any]) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28"), **change)
    assert process(settings, job, FakeStore()) == (False, "contract")


def test_a_table_twice_in_one_contract_is_refused() -> None:
    doc = contract(
        {"a.csv": ("stocks", b"x"), "b.csv": ("stocks", b"y")},
    )
    with pytest.raises(PriceRefused) as caught:
        read_contract(BATCH, doc)
    assert caught.value.reason == "contract"


def test_a_store_refusal_never_passes_clickhouses_message_on(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28"))
    store = FakeStore()
    store.refuse = True
    assert process(settings, job, store) == (False, "store")


def test_a_store_that_does_not_answer_gives_the_batch_back(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28"))
    store = FakeStore()
    store.down = True
    with pytest.raises(StoreUnavailable):
        process(settings, job, store)
    assert list((tmp_path / "jobs").iterdir()) == []


def test_a_corrupt_zip_ends_with_a_code_never_a_crash(tmp_path: Path) -> None:
    # Rows that differ, so the deflate stream is long and its middle is past the first rows
    rows = [
        stock(f"20{10 + i // 300:02d}-0{1 + i % 9}-1{i % 10}", f"{i}.{i % 97}") for i in range(3000)
    ]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("stocks.csv", _csv("stocks", *rows))
    data = bytearray(out.getvalue())
    middle = len(data) // 2
    # The deflate stream broken, the central directory kept
    data[middle : middle + 64] = b"\xff" * 64
    files = {**batch_files(), "stocks.zip": ("stocks", bytes(data))}
    del files["stocks.csv"]
    settings, job = setup(tmp_path, files)
    ok, reason = process(settings, job, FakeStore())
    assert not ok and reason in ("zip stocks.zip", "file")


def test_the_worker_is_kept_alive_once_a_part(tmp_path: Path) -> None:
    settings, job = setup(tmp_path, batch_files("2026-12-28", "2026-12-29", "2026-12-30"))
    beats: list[int] = []
    assert process(settings, job, FakeStore(), alive=lambda: beats.append(1))[0]
    # parts of 2 rows: tickers 1 part, stocks 2 parts, in each of the two passes
    assert len(beats) == 6


def test_prices_of_a_ticker_known_from_an_earlier_batch_resolve(tmp_path: Path) -> None:
    store = FakeStore()
    store.rows["prices.securities"] = [
        {"security_id": "190001", "ticker": "MADE", "first_price_date": "2015-01-02",
         "last_price_date": None, "batch_id": "earlier", "batch_part": 0}
    ]  # fmt: skip
    files = {"stocks.csv": ("stocks", _csv("stocks", stock("2026-12-31")))}
    settings, job = setup(tmp_path, files)
    assert process(settings, job, store) == (True, "loaded stocks 1")
