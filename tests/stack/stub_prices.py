"""The stack test's stand-in for the price provider's API (tests/stack/run.sh; prices.md, section
1): made-up securities, actions and prices only, never the provider's. HTTPS on port 443 of
egress-runtime under the reserved name api.prices.test, with a certificate from the test's own root
(/tls), reached by the price job through the runtime proxy and its test list, as the provider will
be. Standard library only.

It answers `GET /v1.0/data/<tickers|actions|stocks>` as the provider's pages describe: CSV with the
columns asked for (`fields`), the rows of the window `from`..`to` (the trade date; the last price
date for the tickers), `lastupdated.gte` for the tickers and the prices, at most `limit` rows. It
refuses (400) a request that lacks the format, the exact columns, an explicit window, the limit or
the tickers' `table=stocks`, or whose key is not the test's (its SHA-256 in STUB_KEY_SHA256, so the
key itself is in no environment). Each request is written to /log/requests.jsonl without the key
(only whether it matched). With /log/mode holding `free-tier`, every answer is the provider's
"Exceeds free tier" text instead."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import ssl
import sys
import urllib.parse
from pathlib import Path

LOG = Path("/log")
FIELDS = {
    "tickers": "table,permaticker,ticker,name,isdelisted,category,siccode,lastupdated,"
    "firstpricedate,lastpricedate,secfilings",
    "actions": "date,action,ticker,name,value,contraticker,contraname",
    "stocks": "ticker,date,close,volume,closeadj,closeunadj,lastupdated",
}
SEC = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK="
# (window date, last update, the row); the window date is the first column the request filters on
ROWS: dict[str, list[tuple[str, str, str]]] = {
    "tickers": [
        ("2026-12-30", "2026-12-30", "stocks,903001,STKJ,Stack Test Job Co,N,"
         f"Domestic Common Stock,3571,2026-12-30,2024-06-03,2026-12-30,{SEC}0007654410"),
        ("2026-12-30", "2026-12-30", "fundamentals,903001,STKJ,Stack Test Job Co,N,"
         "Domestic Common Stock,3571,2026-12-30,2024-06-03,2026-12-30,"),
    ],
    "actions": [
        ("2026-12-21", "", "2026-12-21,dividend,STKJ,Stack Test Job Co,0.25,,"),
    ],
    "stocks": [
        (day, "2026-12-30", f"STKJ,{day},{close},1000,{close},{close},2026-12-30")
        for day, close in (
            ("2026-12-21", "61.50"), ("2026-12-22", "61.75"), ("2026-12-23", "62.00"),
            ("2026-12-24", "62.25"), ("2026-12-28", "62.50"), ("2026-12-29", "62.75"),
            ("2026-12-30", "63.00"),
        )
    ],
}  # fmt: skip


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass  # the request line holds the key: nothing is printed

    def do_GET(self) -> None:
        url = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(url.query, keep_blank_values=True))
        table = url.path.removeprefix("/v1.0/data/")
        key = query.pop("api_key", "")
        matched = hashlib.sha256(key.encode()).hexdigest() == os.environ["STUB_KEY_SHA256"]
        # The path's table under its own name: the tickers' query has a `table` parameter of its own
        seen = {**query, "path": table, "key_ok": matched}
        with (LOG / "requests.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(seen, sort_keys=True) + "\n")
        mode = (LOG / "mode").read_text(encoding="utf-8").strip() if (LOG / "mode").exists() else ""
        if mode == "free-tier":
            return self.answer(200, "Exceeds free tier\n")
        well_formed = (
            table in FIELDS
            and matched
            and query.get("format") == "csv"
            and query.get("fields") == FIELDS[table]
            and len(query.get("from", "")) == 10
            and len(query.get("to", "")) == 10
            and query.get("limit", "").isdigit()
            and (table != "tickers" or query.get("table") == "stocks")
            and (table != "actions" or "lastupdated.gte" not in query)
        )
        if not well_formed:
            return self.answer(400, "bad request\n")
        updated = query.get("lastupdated.gte", "")
        rows = [
            row
            for day, last, row in ROWS[table]
            if query["from"] <= day <= query["to"] and (not updated or last >= updated)
        ]
        body = FIELDS[table] + "\n" + "".join(r + "\n" for r in rows[: int(query["limit"])])
        return self.answer(200, body)

    def answer(self, status: int, body: str) -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/csv")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> int:
    # Port 443, the only one the runtime proxy tunnels to; TLS 1.2 or newer with the test's own
    # certificate for the stand-in's name
    server = http.server.ThreadingHTTPServer(("0.0.0.0", 443), Handler)  # noqa: S104
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain("/tls/tls.crt", "/tls/tls.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    print("price-stub listening", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
