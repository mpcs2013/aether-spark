"""The price provider's files, read strictly (docs/architecture/prices.md, section 2): a zip holding
exactly one CSV, or a CSV; exactly the expected header; every field checked by its pattern; rows
in the store's shape, cut into parts. The files come from outside (threat T23), so nothing in them
is trusted, and they are licensed (T22): a refusal names a fixed code with at most the file's name,
a line and a column, never a value, ticker or date from the file (the security review's MUST 2).

Platform-neutral, so its tests run everywhere; copying the files (Linux only) is pricejobs.py's."""

from __future__ import annotations

import csv
import io
import re
import stat
import unicodedata
import zipfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import IO, Any

# The codes a refusal may carry; price_ops.job_runs' check accepts these only (migration 0008)
CODES = frozenset(
    {
        "contract", "file", "size", "hash", "zip", "header", "ticker", "date", "value",
        "action", "ratio", "text", "cik", "store",
    }
)  # fmt: skip

# The provider's 31 kinds of action (sharadar.com/docs/actions, read 2026-12-30)
ACTIONS = frozenset(
    {
        "acquisitionby", "acquisitioncash", "acquisitionelectcash", "acquisitionelectstock",
        "acquisitionof", "acquisitionstock", "adrratiosplit", "bankruptcyliquidation", "delisted",
        "dividend", "exchangefrom", "exchangeto", "initiated", "listed", "mergerfrom", "mergerto",
        "namechangefrom", "namechangeto", "regulatorydelisting", "relation", "sicchangefrom",
        "sicchangeto", "spacmerger", "spacunitseparation", "spinoff", "spinoffdividend", "split",
        "spunofffrom", "tickerchangefrom", "tickerchangeto", "voluntarydelisting",
    }
)  # fmt: skip

# The columns the price job asks for, in this order (PR 3 sets them with the API's `fields`); a
# file with any other header is refused whole
HEADERS: Mapping[str, tuple[str, ...]] = {
    # In the provider's own column order (docs/tickers), as the price job asks for them (its
    # fields), so the header is the same whether the API keeps the order asked or its own (PR 3)
    "tickers": (
        "table", "permaticker", "ticker", "name", "isdelisted", "category", "siccode",
        "lastupdated", "firstpricedate", "lastpricedate", "secfilings",
    ),
    "actions": ("date", "action", "ticker", "name", "value", "contraticker", "contraname"),
    "stocks": ("ticker", "date", "close", "volume", "closeadj", "closeunadj", "lastupdated"),
}  # fmt: skip

# Loaded in this order: the ticker list first, so the batch's own tickers resolve its rows
ORDER = ("tickers", "actions", "stocks")
SOURCE = "sharadar"

_TICKER = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,11}")
_PERMATICKER = re.compile(r"[1-9][0-9]{0,11}")
# The ticker list's `table` holds the modern names (stocks, fundamentals, holdings_investor; docs:
# "legacy codes such as SF1 and SEP are aliases on the data routes, this field uses the modern
# names"); SEP is still taken as the stocks table's alias
_PROVIDER_TABLE = re.compile(r"[A-Za-z0-9_]{1,24}")
STOCKS_TABLE = ("stocks", "SEP")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DECIMAL = re.compile(r"[0-9]{1,32}(\.[0-9]{1,6})?")
_SIC = re.compile(r"[0-9]{1,4}")
# The only form a CIK is taken from (the security review's SHOULD 7); never fetched or followed
_SECFILINGS = re.compile(
    r"https://www\.sec\.gov/cgi-bin/browse-edgar\?action=getcompany&CIK=([0-9]{1,10})"
)
_ENTRY = re.compile(r"[A-Za-z0-9_.-]{1,100}\.csv")
# Never in a name: control characters (Cc), format characters (Cf: the bidirectional controls,
# zero-width characters, the byte-order mark, the tag characters that can hide text), private-use,
# surrogate and unassigned code points, and line and paragraph separators (the review of PR 2)
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"})
MAX_TEXT = 200
MAX_FIELD = 300
# One line of the file, read at most this long, so a line without an end is never held whole
MAX_LINE = 4096
FIRST_YEAR, LAST_YEAR = 1990, 2100


class PriceRefused(Exception):
    """A batch that cannot be loaded. Its reason is a code with at most a file name, a line and a
    column: nothing from the file's contents."""

    def __init__(
        self, code: str, file: str | None = None, line: int | None = None, column: str | None = None
    ) -> None:
        if code not in CODES:
            raise ValueError(f"not a refusal code: {code}")
        self.code, self.file, self.line, self.column = code, file, line, column
        super().__init__(self.reason)

    @property
    def reason(self) -> str:
        parts = [self.code]
        if self.file:
            parts.append(self.file)
        if self.line is not None:
            parts.append(f"line {self.line}")
        if self.column:
            parts.append(f"column {self.column}")
        return " ".join(parts)


@dataclass(frozen=True)
class Security:
    """A security as the ticker list states it: enough to resolve a ticker on a date."""

    security_id: str
    ticker: str
    first_price_date: date | None
    last_price_date: date | None


@dataclass
class Tickers:
    """Which security a ticker names: the stored list, then the batch's own rows over it."""

    by_id: dict[str, Security] = field(default_factory=dict)
    # Indexed by ticker, so a full history's 20 million rows never scan every security each
    by_ticker: dict[str, set[str]] = field(default_factory=dict)

    def add(self, security: Security) -> None:
        old = self.by_id.get(security.security_id)
        if old is not None:
            self.by_ticker[old.ticker].discard(old.security_id)
        self.by_id[security.security_id] = security
        self.by_ticker.setdefault(security.ticker, set()).add(security.security_id)

    def resolve(self, ticker: str, on: date) -> str | None:
        """The one security with this ticker on that date; None when there is none or more than
        one (a ticker reused by another company that the price dates cannot tell apart)."""
        named = [self.by_id[i] for i in self.by_ticker.get(ticker, ())]
        if len(named) > 1:
            named = [
                s
                for s in named
                if (s.first_price_date is None or s.first_price_date <= on)
                and (s.last_price_date is None or on <= s.last_price_date)
            ]
        return named[0].security_id if len(named) == 1 else None


class _Capped(io.RawIOBase):
    """A reader that refuses past `limit` bytes, counted as they are read (a zip bomb)."""

    def __init__(self, inner: IO[bytes], limit: int, name: str) -> None:
        self.inner, self.left, self.name = inner, limit, name

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        chunk = self.inner.read(min(len(buffer), self.left + 1))
        if len(chunk) > self.left:
            raise PriceRefused("size", self.name)
        self.left -= len(chunk)
        buffer[: len(chunk)] = chunk
        return len(chunk)


@contextmanager
def open_text(path: Path, name: str, max_unpacked: int) -> Iterator[IO[str]]:
    """The file's text: a CSV as it is, a zip's one CSV entry, at most `max_unpacked` bytes either
    way. A zip must hold exactly one plain CSV: no folder, link, encryption or other method."""
    if name.endswith(".zip"):
        try:
            archive = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError):
            raise PriceRefused("zip", name) from None
        with archive:
            entries = archive.infolist()
            if len(entries) != 1:
                raise PriceRefused("zip", name)
            entry = entries[0]
            mode = entry.external_attr >> 16
            if (
                not _ENTRY.fullmatch(entry.filename)
                or entry.is_dir()
                or entry.flag_bits & 0x1
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                # A Unix file type, when the zip states one (some writers state permissions only)
                or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
            ):
                raise PriceRefused("zip", name)
            if entry.file_size > max_unpacked:
                raise PriceRefused("size", name)
            try:
                with archive.open(entry) as raw:
                    capped = io.BufferedReader(_Capped(raw, max_unpacked, name))
                    yield io.TextIOWrapper(capped, encoding="utf-8", errors="strict", newline="")
            except (zipfile.BadZipFile, EOFError):
                raise PriceRefused("zip", name) from None
        return
    with path.open("rb") as raw:
        capped = io.BufferedReader(_Capped(raw, max_unpacked, name))
        yield io.TextIOWrapper(capped, encoding="utf-8", errors="strict", newline="")


def _text(value: str, name: str, line: int, column: str, *, empty: bool = True) -> str:
    if (
        (not value and not empty)
        or len(value) > MAX_TEXT
        or any(unicodedata.category(c) in _UNSAFE_CATEGORIES for c in value)
    ):
        raise PriceRefused("text", name, line, column)
    return value


def _lines(text: IO[str], name: str) -> Iterator[str]:
    """The file's lines, each read at most MAX_LINE long; a longer one refuses the file."""
    while True:
        line = text.readline(MAX_LINE + 1)
        if not line:
            return
        if len(line) > MAX_LINE:
            raise PriceRefused("size", name)
        yield line


def _date(value: str, name: str, line: int, column: str, *, empty: bool = False) -> date | None:
    if not value and empty:
        return None
    if not _DATE.fullmatch(value):
        raise PriceRefused("date", name, line, column)
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise PriceRefused("date", name, line, column) from None
    if not FIRST_YEAR <= day.year <= LAST_YEAR:
        raise PriceRefused("date", name, line, column)
    return day


def _day(value: str, name: str, line: int, column: str) -> date:
    """A date that must be stated."""
    day = _date(value, name, line, column)
    if day is None:
        raise PriceRefused("date", name, line, column)
    return day


def _decimal(value: str, name: str, line: int, column: str, *, empty: bool = False) -> str | None:
    """A value that is never negative, exactly as stated, at most six places (Decimal(38, 6))."""
    if not value and empty:
        return None
    if not _DECIMAL.fullmatch(value):
        raise PriceRefused("value", name, line, column)
    return value


def _ticker(value: str, name: str, line: int, column: str) -> str:
    if not _TICKER.fullmatch(value):
        raise PriceRefused("ticker", name, line, column)
    return value


@dataclass
class Read:
    """One file's rows in the store's shape, and how many provider rows it left aside."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    other: int = 0


def read_rows(
    table: str,
    text: IO[str],
    name: str,
    *,
    batch_id: str,
    fetched_at: str,
    tickers: Tickers,
    max_rows: int,
) -> Iterator[dict[str, Any]]:
    """The file's rows, checked one by one, in the store's columns (without batch_part). The ticker
    list's rows also go into `tickers`, so the batch's other files resolve against them; a ticker
    list row of another provider table than the stocks table is skipped (counted by the caller)."""
    reader = csv.reader(_lines(text, name), strict=True)
    try:
        header = next(reader, None)
    except (csv.Error, UnicodeDecodeError):
        # Text is decoded in blocks, so a bad byte anywhere in the first block shows up here
        raise PriceRefused("text", name) from None
    if header is None or tuple(header) != HEADERS[table]:
        raise PriceRefused("header", name)
    columns = HEADERS[table]
    line = 1
    try:
        for fields in reader:
            line += 1
            if line - 1 > max_rows:
                raise PriceRefused("size", name)
            if len(fields) != len(columns):
                raise PriceRefused("header", name, line)
            for column, value in zip(columns, fields, strict=True):
                if len(value) > MAX_FIELD:
                    raise PriceRefused("text", name, line, column)
            row = dict(zip(columns, fields, strict=True))
            common = {"source": SOURCE, "fetched_at": fetched_at, "batch_id": batch_id}
            if table == "tickers":
                out = _tickers_row(row, name, line, tickers)
            elif table == "actions":
                out = _actions_row(row, name, line, tickers)
            else:
                out = _stocks_row(row, name, line, tickers)
            yield {**out, **common} if out else {}
    except csv.Error:
        raise PriceRefused("text", name, line + 1) from None
    except UnicodeDecodeError:
        raise PriceRefused("text", name, line + 1) from None


def _tickers_row(
    row: Mapping[str, str], name: str, line: int, tickers: Tickers
) -> dict[str, Any] | None:
    if not _PROVIDER_TABLE.fullmatch(row["table"]):
        raise PriceRefused("text", name, line, "table")
    if not _PERMATICKER.fullmatch(row["permaticker"]):
        raise PriceRefused("ticker", name, line, "permaticker")
    ticker = _ticker(row["ticker"], name, line, "ticker")
    title = _text(row["name"], name, line, "name")
    category = _text(row["category"], name, line, "category")
    if row["isdelisted"] not in ("Y", "N"):
        raise PriceRefused("value", name, line, "isdelisted")
    sic = row["siccode"]
    if sic and not _SIC.fullmatch(sic):
        raise PriceRefused("value", name, line, "siccode")
    cik = 0
    if row["secfilings"]:
        found = _SECFILINGS.fullmatch(row["secfilings"])
        if not found or not 1 <= int(found.group(1)) <= 4294967295:
            raise PriceRefused("cik", name, line, "secfilings")
        cik = int(found.group(1))
    first = _date(row["firstpricedate"], name, line, "firstpricedate", empty=True)
    last = _date(row["lastpricedate"], name, line, "lastpricedate", empty=True)
    updated = _day(row["lastupdated"], name, line, "lastupdated")
    if row["table"] not in STOCKS_TABLE:
        return None
    tickers.add(Security(row["permaticker"], ticker, first, last))
    return {
        "security_id": row["permaticker"],
        "ticker": ticker,
        "name": title,
        "category": category,
        "is_delisted": row["isdelisted"] == "Y",
        "cik": cik,
        "sic_provider": int(sic) if sic else 0,
        "first_price_date": first.isoformat() if first else None,
        "last_price_date": last.isoformat() if last else None,
        "last_updated": updated.isoformat(),
    }


def _resolve(tickers: Tickers, ticker: str, on: date, name: str, line: int) -> str:
    found = tickers.resolve(ticker, on)
    if found is None:
        raise PriceRefused("ticker", name, line, "ticker")
    return found


def _actions_row(row: Mapping[str, str], name: str, line: int, tickers: Tickers) -> dict[str, Any]:
    day = _day(row["date"], name, line, "date")
    if row["action"] not in ACTIONS:
        raise PriceRefused("action", name, line, "action")
    ticker = _ticker(row["ticker"], name, line, "ticker")
    _text(row["name"], name, line, "name")
    value = _decimal(row["value"], name, line, "value", empty=True)
    if row["action"] == "split" and (value is None or Decimal(value) <= 0):
        raise PriceRefused("ratio", name, line, "value")
    if row["action"] == "dividend" and value is None:
        raise PriceRefused("value", name, line, "value")
    contra = row["contraticker"]
    if contra:
        _ticker(contra, name, line, "contraticker")
    _text(row["contraname"], name, line, "contraname")
    return {
        "security_id": _resolve(tickers, ticker, day, name, line),
        "action_date": day.isoformat(),
        "action": row["action"],
        "value": value,
        "contra_ticker": contra,
    }


def _stocks_row(row: Mapping[str, str], name: str, line: int, tickers: Tickers) -> dict[str, Any]:
    ticker = _ticker(row["ticker"], name, line, "ticker")
    day = _day(row["date"], name, line, "date")
    values = {
        c: _decimal(row[c], name, line, c) for c in ("close", "volume", "closeadj", "closeunadj")
    }
    updated = _day(row["lastupdated"], name, line, "lastupdated")
    return {
        "security_id": _resolve(tickers, ticker, day, name, line),
        "trade_date": day.isoformat(),
        "close_as_traded": values["closeunadj"],
        "close_split_adjusted": values["close"],
        "close_total_adjusted": values["closeadj"],
        "volume_split_adjusted": values["volume"],
        "last_updated": updated.isoformat(),
    }


def parts(rows: Iterator[dict[str, Any]], size: int, read: Read) -> Iterator[list[dict[str, Any]]]:
    """The rows in parts of `size`, in file order, so a batch run again cuts the same parts; the
    rows the ticker list leaves aside (other provider tables) are counted in `read.other`."""
    part: list[dict[str, Any]] = []
    for row in rows:
        if not row:
            read.other += 1
            continue
        part.append(row)
        if len(part) == size:
            yield part
            part = []
    if part:
        yield part


def clickhouse_time(fetched_at: str) -> str:
    """The contract's `2027-01-04T05:00:12Z` as ClickHouse's DateTime64 text, in UTC."""
    return fetched_at.replace("T", " ").removesuffix("Z") + ".000"
