"""The stack test's price batches for the pipeline worker (tests/stack/run.sh; prices.md, section 2,
tests B-P1 and the loader's): made-up securities and prices only, never the provider's. Standard
library only.

    price_jobs.py prepare PRICES   writes each case's batch under PRICES and prints the SQL for
                                   their jobs (run by the migration owner)
    price_jobs.py check RESULTS    compares the batches' end states (batch|status|reason per line)
                                   with each case's expected end
    price_jobs.py sentinel         prints the value planted in every refused row, which must never
                                   appear in the dump, a table or a log

Every bad row carries SENTINEL, so a reason, a log line or a stored row that quoted it is found."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

SENTINEL = "4242424242.424242"
SEC = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK="
# As pricefiles.py's HEADERS, in the provider's column order (the price job asks for them so)
HEADERS = {
    "tickers": (
        "table", "permaticker", "ticker", "name", "isdelisted", "category", "siccode",
        "lastupdated", "firstpricedate", "lastpricedate", "secfilings",
    ),
    "actions": ("date", "action", "ticker", "name", "value", "contraticker", "contraname"),
    "stocks": ("ticker", "date", "close", "volume", "closeadj", "closeunadj", "lastupdated"),
}  # fmt: skip


def _csv(table: str, rows: list[dict[str, str]]) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADERS[table])
    for row in rows:
        writer.writerow([row[c] for c in HEADERS[table]])
    return out.getvalue().encode()


def _zip(entries: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return out.getvalue()


def security(permaticker: str, ticker: str, cik: int, **change: str) -> dict[str, str]:
    row = {
        "table": "stocks", "permaticker": permaticker, "ticker": ticker,
        "name": f"Stack Test {ticker}", "category": "Domestic Common Stock", "isdelisted": "N",
        "siccode": "3571",
        "secfilings": f"{SEC}{cik:010d}", "firstpricedate": "2020-01-02", "lastpricedate": "",
        "lastupdated": "2026-12-30",
    }  # fmt: skip
    row.update(change)
    return row


def price(ticker: str, day: str, close: str) -> dict[str, str]:
    return {
        "ticker": ticker, "date": day, "close": close, "volume": "1000", "closeadj": close,
        "closeunadj": close, "lastupdated": "2026-12-30",
    }  # fmt: skip


TICKERS = [
    security("901001", "STKA", 7654390),
    security("901002", "STKB", 7654391, isdelisted="Y", lastpricedate="2025-06-30"),
    # Another provider table's row: checked, then left aside
    {**security("901001", "STKA", 7654390), "table": "fundamentals"},
]


def action(day: str, kind: str, ticker: str, value: str) -> dict[str, str]:
    return {
        "date": day, "action": kind, "ticker": ticker, "name": f"Stack Test {ticker}",
        "value": value, "contraticker": "", "contraname": "",
    }  # fmt: skip


ACTIONS = [action("2024-06-03", "split", "STKA", "2"), action("2025-06-30", "delisted", "STKB", "")]
PRICES = [
    price("STKA", "2024-05-31", "200.5"),
    price("STKA", "2024-06-03", "100.25"),
    price("STKB", "2025-06-30", "3.1"),
]
FULL = {
    "tickers.zip": ("tickers", _zip({"SHARADAR_TICKERS.csv": _csv("tickers", TICKERS)})),
    "actions.zip": ("actions", _zip({"SHARADAR_ACTIONS.csv": _csv("actions", ACTIONS)})),
    "stocks.zip": ("stocks", _zip({"SHARADAR_SEP.csv": _csv("stocks", PRICES)})),
}
NEGATIVE = [price("STKA", "2026-12-30", "119"), price("STKA", "2026-12-31", "-" + SENTINEL)]
UNKNOWN = [price("NOPE" + SENTINEL[:4], "2026-12-31", SENTINEL)]


@dataclass(frozen=True)
class Case:
    """One batch: its files (name -> (table, bytes)), what is done to them on disk, its expected
    end (status and reason) and how many rows each table must hold for it."""

    batch: str
    files: dict[str, tuple[str, bytes]]
    status: str
    reason: str
    stored: dict[str, int]
    disk: str = ""  # "changed": the file on disk differs from its hash; "link": a link stands in


CASES = [
    Case(
        "20270104T050012Z-00000001",
        FULL,
        "done",
        "loaded tickers 2 actions 2 stocks 3 other 1",
        {"prices.securities": 2, "prices.actions": 2, "prices.daily": 3},
    ),
    Case(
        "20270105T050003Z-00000002",
        {"stocks-page-1.csv": ("stocks", _csv("stocks", [price("STKA", "2026-12-31", "120")]))},
        "done",
        "loaded stocks 1",
        {"prices.daily": 1},
    ),
    Case(
        "20270105T050003Z-00000003",
        {"stocks.csv": ("stocks", _csv("stocks", NEGATIVE))},
        "failed",
        # Every close of the row is negative: the first column checked is named
        "value stocks.csv line 3 column close",
        {"prices.daily": 0},
    ),
    Case(
        "20270105T050003Z-00000004",
        {"stocks.csv": ("stocks", _csv("stocks", [price("STKA", "2026-12-31", SENTINEL)]))},
        "failed",
        "hash stocks.csv",
        {"prices.daily": 0},
        disk="changed",
    ),
    Case(
        "20270105T050003Z-00000005",
        {"stocks.zip": ("stocks", _zip({"a.csv": b"x", "b.csv": SENTINEL.encode()}))},
        "failed",
        "zip stocks.zip",
        {"prices.daily": 0},
    ),
    Case(
        "20270105T050003Z-00000006",
        {"stocks.csv": ("stocks", _csv("stocks", [price("STKA", "2026-12-31", "1")]))},
        "failed",
        "file stocks.csv",
        {"prices.daily": 0},
        disk="link",
    ),
    Case(
        "20270105T050003Z-00000007",
        {"stocks.csv": ("stocks", _csv("stocks", UNKNOWN))},
        "failed",
        "ticker stocks.csv line 2 column ticker",
        {"prices.daily": 0},
    ),
]


def contract(case: Case) -> dict[str, object]:
    b = case.batch
    return {
        "version": 1,
        "batch_id": b,
        "source": "sharadar",
        "fetched_at": f"{b[0:4]}-{b[4:6]}-{b[6:8]}T{b[9:11]}:{b[11:13]}:{b[13:15]}Z",
        "files": [
            {"table": t, "name": n, "sha256": hashlib.sha256(b).hexdigest(), "size": len(b)}
            for n, (t, b) in case.files.items()
        ],
    }


def prepare(root: Path) -> str:
    statements = []
    for case in CASES:
        folder = root / case.batch
        folder.mkdir(parents=True, exist_ok=True)
        for name, (_, data) in case.files.items():
            path = folder / name
            if case.disk == "changed":
                # The same size, one byte different: its hash, not its size, gives it away
                path.write_bytes(data[:-1] + b"0")
            elif case.disk == "link":
                os.symlink("/etc/passwd", path)
            else:
                path.write_bytes(data)
        doc = json.dumps(contract(case)).replace("'", "''")
        # Made-up values of this file only, quotes doubled; run by the test's migration owner
        statements.append(
            "INSERT INTO price_ops.job_runs (batch_id, contract)"  # noqa: S608
            f" VALUES ('{case.batch}', '{doc}');"
        )
    return "\n".join(statements)


def check(results: Path) -> int:
    got = {}
    for line in results.read_text(encoding="utf-8").splitlines():
        batch, status, reason = line.split("|", 2)
        got[batch] = (status, reason)
    failed = 0
    for case in CASES:
        want = (case.status, case.reason)
        if got.get(case.batch) != want:
            print(f"{case.batch}: {got.get(case.batch)} instead of {want}")
            failed += 1
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "prepare":
        print(prepare(Path(argv[1])))
        return 0
    if len(argv) == 2 and argv[0] == "check":
        return check(Path(argv[1]))
    if argv == ["sentinel"]:
        print(SENTINEL)
        return 0
    if argv == ["stored"]:
        # batch|table|rows expected, for the store's counts
        for case in CASES:
            for table, rows in case.stored.items():
                print(f"{case.batch}|{table}|{rows}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
