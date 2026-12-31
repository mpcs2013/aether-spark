"""The price provider's files read strictly (pricefiles.py; prices.md, section 2). Made-up rows
only: no provider data enters the repository (prices.md, decision 7)."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from aetherspark_pipeline.pricefiles import (
    CODES,
    HEADERS,
    PriceRefused,
    Read,
    Security,
    Tickers,
    clickhouse_time,
    open_text,
    parts,
    read_rows,
)

SEC = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK="
# A value no check may ever repeat in a reason (the security review's MUST 2)
SENTINEL = "7777777.123"


def _csv(table: str, *rows: list[str]) -> str:
    out = io.StringIO(newline="")
    import csv

    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADERS[table])
    for row in rows:
        writer.writerow(row)
    return out.getvalue()


def ticker_row(**change: str) -> list[str]:
    row = {
        "table": "stocks", "permaticker": "190001", "ticker": "MADE", "name": "Made Up Co",
        "category": "Domestic Common Stock", "isdelisted": "N", "siccode": "3571",
        "secfilings": SEC + "0007654390", "firstpricedate": "2015-01-02", "lastpricedate": "",
        "lastupdated": "2026-12-30",
    }  # fmt: skip
    row.update(change)
    return [row[c] for c in HEADERS["tickers"]]


def stock_row(**change: str) -> list[str]:
    row = {
        "ticker": "MADE", "date": "2026-12-29", "close": "50.25", "volume": "1200300",
        "closeadj": "49.9", "closeunadj": "100.5", "lastupdated": "2026-12-30",
    }  # fmt: skip
    row.update(change)
    return [row[c] for c in HEADERS["stocks"]]


def action_row(**change: str) -> list[str]:
    row = {
        "date": "2025-06-02", "action": "split", "ticker": "MADE", "name": "Made Up Co",
        "value": "2", "contraticker": "", "contraname": "",
    }  # fmt: skip
    row.update(change)
    return [row[c] for c in HEADERS["actions"]]


def read(table: str, text: str, tickers: Tickers | None = None) -> list[dict[str, Any]]:
    known = tickers if tickers is not None else made_tickers()
    rows = read_rows(
        table,
        io.StringIO(text, newline=""),
        f"{table}.csv",
        batch_id="20270104T050012Z-0a1b2c3d",
        fetched_at="2027-01-04 05:00:12.000",
        tickers=known,
        max_rows=1000,
    )
    return list(rows)


def made_tickers() -> Tickers:
    tickers = Tickers()
    tickers.add(Security("190001", "MADE", date(2015, 1, 2), None))
    return tickers


def refused(table: str, text: str) -> PriceRefused:
    with pytest.raises(PriceRefused) as caught:
        read(table, text)
    return caught.value


# --- the three tables, as the store takes them


def test_a_ticker_list_row_becomes_a_security_with_its_cik_and_sic() -> None:
    tickers = Tickers()
    (row,) = read("tickers", _csv("tickers", ticker_row()), tickers)
    assert row["security_id"] == "190001" and row["cik"] == 7654390 and row["sic_provider"] == 3571
    assert row["is_delisted"] is False and row["last_price_date"] is None
    assert row["source"] == "sharadar" and row["batch_id"] == "20270104T050012Z-0a1b2c3d"
    assert tickers.resolve("MADE", date(2026, 1, 2)) == "190001"


@pytest.mark.parametrize("table", ["fundamentals", "holdings_investor", "SF1"])
def test_a_ticker_list_row_of_another_provider_table_is_checked_then_left_aside(table: str) -> None:
    tickers = Tickers()
    rows = read("tickers", _csv("tickers", ticker_row(table=table)), tickers)
    assert rows == [{}]
    assert tickers.resolve("MADE", date(2026, 1, 2)) is None


def test_the_stocks_tables_legacy_name_is_its_alias() -> None:
    # The list uses the modern name (stocks); SEP, the data route's alias, is taken too
    tickers = Tickers()
    read("tickers", _csv("tickers", ticker_row(table="SEP")), tickers)
    assert tickers.resolve("MADE", date(2026, 1, 2)) == "190001"


def test_the_ticker_list_is_read_in_the_providers_column_order() -> None:
    assert HEADERS["tickers"] == (
        "table", "permaticker", "ticker", "name", "isdelisted", "category", "siccode",
        "lastupdated", "firstpricedate", "lastpricedate", "secfilings",
    )  # fmt: skip


def test_no_cik_stated_is_zero() -> None:
    (row,) = read("tickers", _csv("tickers", ticker_row(secfilings="", siccode="")), Tickers())
    assert row["cik"] == 0 and row["sic_provider"] == 0


def test_a_price_row_keeps_the_close_as_traded_apart_from_the_adjusted_ones() -> None:
    (row,) = read("stocks", _csv("stocks", stock_row()))
    assert row["close_as_traded"] == "100.5"
    assert row["close_split_adjusted"] == "50.25" and row["close_total_adjusted"] == "49.9"
    assert row["volume_split_adjusted"] == "1200300" and row["security_id"] == "190001"


def test_a_split_and_a_dividend_and_an_action_without_value() -> None:
    rows = read(
        "actions",
        _csv(
            "actions",
            action_row(),
            action_row(action="dividend", value="0.24", date="2025-08-11"),
            action_row(action="listed", value="", date="2015-01-02"),
        ),
    )
    assert [(r["action"], r["value"]) for r in rows] == [
        ("split", "2"),
        ("dividend", "0.24"),
        ("listed", None),
    ]


# --- every check refuses with its code, never with the file's contents


@pytest.mark.parametrize(
    ("table", "row", "code", "column"),
    [
        ("tickers", ticker_row(permaticker="0" + SENTINEL), "ticker", "permaticker"),
        ("tickers", ticker_row(ticker="made" + SENTINEL), "ticker", "ticker"),
        ("tickers", ticker_row(name="Made\x1b[31m" + SENTINEL), "text", "name"),
        ("tickers", ticker_row(name="Made\u202e" + SENTINEL), "text", "name"),
        ("tickers", ticker_row(name="M" * 201), "text", "name"),
        ("tickers", ticker_row(name="Made\u200b" + SENTINEL), "text", "name"),  # zero-width
        ("tickers", ticker_row(name="Made\ufeff"), "text", "name"),  # byte-order mark
        ("tickers", ticker_row(name="Made\U000e0041\U000e0042"), "text", "name"),  # tag characters
        ("tickers", ticker_row(name="Made\u2028Co"), "text", "name"),  # line separator
        ("tickers", ticker_row(isdelisted="Yes" + SENTINEL), "value", "isdelisted"),
        ("tickers", ticker_row(siccode=SENTINEL), "value", "siccode"),
        ("tickers", ticker_row(secfilings="https://x.test/?CIK=" + SENTINEL), "cik", "secfilings"),
        ("tickers", ticker_row(secfilings=SEC + "99999999999"), "cik", "secfilings"),
        ("tickers", ticker_row(secfilings=SEC + "0"), "cik", "secfilings"),
        ("tickers", ticker_row(lastupdated="2026-02-30"), "date", "lastupdated"),
        ("tickers", ticker_row(firstpricedate="1899-12-31"), "date", "firstpricedate"),
        ("tickers", ticker_row(table="sep" + SENTINEL), "text", "table"),
        ("stocks", stock_row(closeunadj="-" + SENTINEL), "value", "closeunadj"),
        ("stocks", stock_row(closeunadj="1e5"), "value", "closeunadj"),
        ("stocks", stock_row(closeunadj="1.1234567"), "value", "closeunadj"),
        ("stocks", stock_row(closeunadj=""), "value", "closeunadj"),
        ("stocks", stock_row(volume=SENTINEL + "x"), "value", "volume"),
        ("stocks", stock_row(date="2026/12/29"), "date", "date"),
        ("stocks", stock_row(ticker="OTHER"), "ticker", "ticker"),
        ("actions", action_row(action="split", value="0"), "ratio", "value"),
        ("actions", action_row(action="split", value=""), "ratio", "value"),
        ("actions", action_row(action="dividend", value=""), "value", "value"),
        ("actions", action_row(action="buyback" + SENTINEL), "action", "action"),
        ("actions", action_row(contraticker="x" + SENTINEL), "ticker", "contraticker"),
        ("actions", action_row(contraname="\x00" + SENTINEL), "text", "contraname"),
    ],
)
def test_each_check_refuses_with_its_code_and_place_only(
    table: str, row: list[str], code: str, column: str
) -> None:
    good = {"tickers": ticker_row, "stocks": stock_row, "actions": action_row}[table]()
    error = refused(table, _csv(table, good, row))
    assert (error.code, error.line, error.column) == (code, 3, column)
    assert error.reason == f"{code} {table}.csv line 3 column {column}"
    assert SENTINEL not in error.reason and "\x1b" not in error.reason


def test_a_one_day_old_ticker_resolves_only_within_its_price_dates() -> None:
    # A ticker reused by another company: the price dates tell the two apart, else it is refused
    tickers = Tickers()
    tickers.add(Security("100", "REUSE", date(2000, 1, 3), date(2009, 12, 31)))
    tickers.add(Security("200", "REUSE", date(2015, 1, 2), None))
    assert tickers.resolve("REUSE", date(2005, 6, 1)) == "100"
    assert tickers.resolve("REUSE", date(2020, 6, 1)) == "200"
    assert tickers.resolve("REUSE", date(2012, 6, 1)) is None
    tickers.add(Security("300", "REUSE", None, None))
    assert tickers.resolve("REUSE", date(2020, 6, 1)) is None


@pytest.mark.parametrize(
    "header",
    [
        list(HEADERS["stocks"])[:-1],
        [*HEADERS["stocks"], "extra"],
        ["Ticker", *list(HEADERS["stocks"])[1:]],
        list(reversed(HEADERS["stocks"])),
    ],
)
def test_any_other_header_refuses_the_whole_file(header: list[str]) -> None:
    text = ",".join(header) + "\n" + ",".join(stock_row()) + "\n"
    error = refused("stocks", text)
    assert error.reason == "header stocks.csv"


def test_a_row_with_a_field_too_many_is_refused() -> None:
    error = refused("stocks", _csv("stocks", stock_row(), [*stock_row(), "x"]))
    assert error.reason == "header stocks.csv line 3"


def test_an_unterminated_quote_is_refused_without_its_text() -> None:
    text = _csv("stocks", stock_row()) + '"MADE,2026-12-30,' + SENTINEL + "\n"
    error = refused("stocks", text)
    assert error.code == "text" and SENTINEL not in error.reason


def test_more_rows_than_allowed_are_refused() -> None:
    text = _csv("stocks", *[stock_row(date=f"2026-12-{d:02d}") for d in range(1, 12)])
    rows = read_rows(
        "stocks",
        io.StringIO(text, newline=""),
        "stocks.csv",
        batch_id="b",
        fetched_at="t",
        tickers=made_tickers(),
        max_rows=10,
    )
    with pytest.raises(PriceRefused) as caught:
        list(rows)
    assert caught.value.reason == "size stocks.csv"


def test_a_refusal_code_outside_the_list_is_a_programming_error() -> None:
    with pytest.raises(ValueError):
        PriceRefused("bad close " + SENTINEL)
    assert "store" in CODES and "contract" in CODES


# --- zips: one plain CSV, within its limits


def _zip(path: Path, entries: list[tuple[zipfile.ZipInfo | str, bytes]]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for info, data in entries:
            archive.writestr(info, data)
    return path


def test_a_zip_with_one_csv_is_read_as_text(tmp_path: Path) -> None:
    data = _csv("stocks", stock_row()).encode()
    path = _zip(tmp_path / "stocks.zip", [("SHARADAR_SEP.csv", data)])
    with open_text(path, "stocks.zip", 10_000) as text:
        assert len(read("stocks", text.read())) == 1


def _info(name: str, **attrs: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_DEFLATED
    for key, value in attrs.items():
        setattr(info, key, value)
    return info


@pytest.mark.parametrize(
    "entries",
    [
        [("a.csv", b"x"), ("b.csv", b"y")],  # two entries
        [("data/", b"")],  # a folder
        [("../stocks.csv", b"x")],  # a path
        [("stocks.txt", b"x")],  # not a CSV
        [(_info("stocks.csv", external_attr=0o120777 << 16), b"/etc/passwd")],  # a link
    ],
)
def test_a_zip_holding_anything_but_one_plain_csv_is_refused(
    tmp_path: Path, entries: list[tuple[Any, bytes]]
) -> None:
    path = _zip(tmp_path / "stocks.zip", entries)
    with pytest.raises(PriceRefused) as caught, open_text(path, "stocks.zip", 10_000):
        pass
    assert caught.value.reason == "zip stocks.zip"


def test_another_compression_method_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "stocks.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_BZIP2) as archive:
        archive.writestr("stocks.csv", b"x")
    with pytest.raises(PriceRefused) as caught, open_text(path, "stocks.zip", 10_000):
        pass
    assert caught.value.code == "zip"


def test_not_a_zip_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "stocks.zip"
    path.write_bytes(b"PK not really")
    with pytest.raises(PriceRefused) as caught, open_text(path, "stocks.zip", 10_000):
        pass
    assert caught.value.reason == "zip stocks.zip"


def test_a_zip_entry_larger_than_allowed_is_refused_before_reading(tmp_path: Path) -> None:
    path = _zip(tmp_path / "stocks.zip", [("stocks.csv", b"a" * 5000)])
    with pytest.raises(PriceRefused) as caught, open_text(path, "stocks.zip", 4999):
        pass
    assert caught.value.reason == "size stocks.zip"


def test_the_unpacked_bytes_are_counted_while_streaming(tmp_path: Path) -> None:
    # The stated size is checked first, the stream is counted too (a bomb whose header lies);
    # exactly at the cap the whole entry reads
    path = _zip(tmp_path / "stocks.zip", [("stocks.csv", b"a" * 50_000)])
    with open_text(path, "stocks.zip", 50_000) as text:
        assert len(text.read()) == 50_000
    with pytest.raises(PriceRefused) as caught, open_text(path, "stocks.zip", 49_999) as text:
        text.read()
    assert caught.value.reason == "size stocks.zip"


def test_a_plain_csv_larger_than_allowed_is_refused_while_reading(tmp_path: Path) -> None:
    path = tmp_path / "stocks.csv"
    path.write_text(_csv("stocks", *[stock_row()] * 50), encoding="utf-8", newline="")
    with pytest.raises(PriceRefused) as caught, open_text(path, "stocks.csv", 100) as text:
        text.read()
    assert caught.value.reason == "size stocks.csv"


def test_a_line_without_an_end_is_never_held_whole(tmp_path: Path) -> None:
    # A zip of a few hundred KiB unpacking to one 64 MiB line: refused at 4 KiB, never read whole
    path = _zip(tmp_path / "stocks.zip", [("stocks.csv", b"a" * (64 * 1024 * 1024))])
    assert path.stat().st_size < 1024 * 1024
    with (
        open_text(path, "stocks.zip", 128 * 1024 * 1024) as text,
        pytest.raises(PriceRefused) as caught,
    ):
        list(
            read_rows(
                "stocks", text, "stocks.zip", batch_id="b", fetched_at="t",
                tickers=made_tickers(), max_rows=10,
            )
        )  # fmt: skip
    assert caught.value.reason == "size stocks.zip"


def test_a_row_of_many_empty_fields_is_refused() -> None:
    text = _csv("stocks", stock_row()) + "," * 4000 + "\n"
    assert refused("stocks", text).reason == "header stocks.csv line 3"


def test_invalid_utf8_is_refused_as_text(tmp_path: Path) -> None:
    path = tmp_path / "tickers.csv"
    path.write_bytes(_csv("tickers", ticker_row()).encode() + b"\xff\xfe,bad\n")
    with open_text(path, "tickers.csv", 100_000) as text, pytest.raises(PriceRefused) as caught:
        list(
            read_rows(
                "tickers", text, "tickers.csv", batch_id="b", fetched_at="t",
                tickers=Tickers(), max_rows=10,
            )
        )  # fmt: skip
    assert caught.value.code == "text"


# --- parts and times


def test_rows_go_into_parts_in_file_order_and_aside_rows_are_counted() -> None:
    rows = iter([{"n": 1}, {}, {"n": 2}, {"n": 3}, {}, {"n": 4}, {"n": 5}])
    counted = Read()
    assert list(parts(rows, 2, counted)) == [
        [{"n": 1}, {"n": 2}],
        [{"n": 3}, {"n": 4}],
        [{"n": 5}],
    ]
    assert counted.other == 2


def test_the_contract_time_becomes_clickhouses() -> None:
    assert clickhouse_time("2027-01-04T05:00:12Z") == "2027-01-04 05:00:12.000"
