"""tests/stack/dns_watch.py, E14's detail: reads the DNS queries out of raw frames, and puts each
drop the kernel logged next to the names asked and the containers' starts and stops around it.
E14 failed twice on dropped DNS queries from Traefik's network (#240, #247) that the kernel's log
could not explain. The watch itself needs root and a Linux socket: the stack test (CI) checks it
on Traefik's own probe lookups."""

from __future__ import annotations

import importlib.util
import io
import socket
import struct
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]


def _tool() -> ModuleType:
    path = ROOT / "tests" / "stack" / "dns_watch.py"
    spec = importlib.util.spec_from_file_location("dns_watch", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["dns_watch"] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


dw = _tool()


def dns_query(name: str, qtype: int = 1, flags: int = 0x0100) -> bytes:
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".") if p)
    return (
        struct.pack("!HHHHHH", 0x1234, flags, 1, 0, 0, 0)
        + labels
        + b"\x00"
        + struct.pack("!HH", qtype, 1)
    )


def frame(
    payload: bytes,
    *,
    src: str = "172.30.30.2",
    dst: str = "10.1.2.3",
    sport: int = 40000,
    dport: int = 53,
    proto: int = 17,
    frag: int = 0,
    options: bytes = b"",
    ethertype: bytes = b"\x08\x00",
) -> bytes:
    udp = struct.pack("!HHHH", sport, dport, 8 + len(payload), 0) + payload
    ihl = (20 + len(options)) // 4
    ip = struct.pack(
        "!BBHHHBBH4s4s",
        0x40 | ihl,
        0,
        ihl * 4 + len(udp),
        1,
        frag,
        64,
        proto,
        0,
        socket.inet_aton(src),
        socket.inet_aton(dst),
    )
    return b"\x02" * 6 + b"\x04" * 6 + ethertype + ip + options + udp


def test_a_query_is_read() -> None:
    q = dw.parse(frame(dns_query("forward-auth", 28)))
    assert q == dw.Query("172.30.30.2", 40000, "10.1.2.3", 53, "AAAA", "forward-auth")


def test_ip_options_are_skipped() -> None:
    q = dw.parse(frame(dns_query("www.sec.gov"), options=b"\x01" * 4))
    assert q is not None
    assert (q.name, q.qtype) == ("www.sec.gov", "A")


def test_what_is_no_query_is_left_out() -> None:
    assert dw.parse(frame(dns_query("x"), dport=54)) is None
    assert dw.parse(frame(dns_query("x"), proto=6)) is None
    assert dw.parse(frame(dns_query("x"), frag=0x0001)) is None  # a later fragment
    assert dw.parse(frame(dns_query("x"), ethertype=b"\x86\xdd")) is None
    assert dw.parse(frame(dns_query("x", flags=0x8180))) is None  # a response
    assert dw.parse(frame(b"\x00" * 4)) is None
    assert dw.parse(b"\x00" * 20) is None


def test_a_first_fragment_is_read() -> None:
    q = dw.parse(frame(dns_query("a.b"), frag=0x2000))  # more fragments, offset 0
    assert q is not None
    assert q.name == "a.b"


def test_odd_names_are_made_safe_to_print() -> None:
    q = dw.parse(frame(dns_query("bad\x1b[31m.name")))
    assert q is not None
    assert q.name == "bad??31m.name"
    pointer = struct.pack("!HHHHHH", 1, 0x0100, 1, 0, 0, 0) + b"\xc0\x0c" + b"\x00\x01\x00\x01"
    q = dw.parse(frame(pointer))
    assert q is not None
    assert (q.name, q.qtype) == ("?", "?")
    cut = dns_query("example.org")[:-6]
    q = dw.parse(frame(cut))
    assert q is not None
    assert q.name == "?"
    unknown = dw.parse(frame(dns_query("a", qtype=999)))
    assert unknown is not None
    assert unknown.qtype == "999"
    root = dw.parse(frame(dns_query("", qtype=2)))
    assert root is not None
    assert root.name == "."


def test_the_kernel_filter_ends_in_both_returns() -> None:
    # every jump lands inside the program; the last two instructions keep and drop
    for at, (code, jt, jf, _) in enumerate(dw.BPF):
        if code & 0x07 == 0x05:  # a jump
            assert at + 1 + max(jt, jf) < len(dw.BPF)
    assert dw.BPF[-2] == (0x06, 0, 0, 0x40000)
    assert dw.BPF[-1] == (0x06, 0, 0, 0)
    assert all(code != 0x06 for code, *_ in dw.BPF[:-2])


def written(tmp_path: Path, seen: list[str], events: list[str]) -> tuple[Path, Path]:
    dns = tmp_path / "dns.log"
    dns.write_text(
        f"{dw.HEADER}\t100.000000\t1798020000.000000\n" + "".join(seen), encoding="utf-8"
    )
    ev = tmp_path / "events.log"
    ev.write_text("".join(events), encoding="utf-8")
    return dns, ev


def seen_line(mono: float, name: str, dst: str = "10.1.2.3", iface: str = "as-ingress") -> str:
    q = dw.Query("172.30.30.2", 40000, dst, 53, "A", name)
    return str(dw.line(dw.Seen(mono, 1798019900.0 + mono, iface, q)))


DROP = (
    "[  500.250000] aetherspark-drop:IN=as-ingress OUT=enp39s0 MAC=02:42 SRC=172.30.30.2 "
    "DST=10.1.2.3 LEN=60 TOS=0x00 PREC=0x00 TTL=63 ID=1 PROTO=UDP SPT=40000 DPT=53 LEN=40"
)


def run_report(dns: Path, ev: Path, drops: list[str]) -> str:
    out = io.StringIO()
    assert dw.report(dns, ev, drops, out) == 0
    return out.getvalue()


def test_a_drop_gets_its_name_and_the_restarts_before_it(tmp_path: Path) -> None:
    # the drop at monotonic 500.25 is wall 1798020400.25 (offset from the watcher's header)
    wall = 1798020400.25
    dns, ev = written(
        tmp_path,
        [seen_line(500.2, "forward-auth"), seen_line(470.0, "keycloak")],
        [
            f"{int((wall - 40) * 1e9)} die whoami\n",  # too early
            f"{int((wall - 5) * 1e9)} die forward-auth\n",
            f"{int((wall - 4) * 1e9)} start forward-auth\n",
            "not an event line\n",
        ],
    )
    text = run_report(dns, ev, [DROP])
    assert "drop at 10:06:40.250 UTC (aetherspark-drop, IN=as-ingress): SRC=172.30.30.2" in text
    assert "DPT=53" in text
    assert "asked within 2 s: 10:06:40.200 forward-auth A from 172.30.30.2 to 10.1.2.3" in text
    assert "10:06:35.250 die forward-auth, 10:06:36.250 start forward-auth" in text
    assert "whoami" not in text
    # the query far from any drop is listed apart
    assert "queries near no logged drop (the log is rate-limited): 1" in text
    assert "10:06:10.000 keycloak A" in text


def test_a_drop_with_nothing_around_it_says_so(tmp_path: Path) -> None:
    dns, ev = written(tmp_path, [], [])
    text = run_report(dns, ev, [DROP, "a line that is no drop"])
    assert text.count("drop at ") == 1
    assert "asked within 2 s: nothing seen" in text
    assert "no start or stop" in text
    assert "near no logged drop" not in text


def test_a_watcher_that_never_started_is_named(tmp_path: Path) -> None:
    text = run_report(tmp_path / "missing.log", tmp_path / "missing-events.log", [DROP])
    assert text.startswith("the DNS watcher wrote nothing: it did not start\n")
    assert "asked within 2 s: nothing seen" in text


def test_the_watch_line_reads_back(tmp_path: Path) -> None:
    dns, _ = written(tmp_path, [seen_line(1.5, "ntfy", iface="as-auth-front")], [])
    offset, seen = dw.read_seen(dns)
    assert offset == 1798020000.0 - 100.0
    assert seen == [
        dw.Seen(
            1.5,
            1798019901.5,
            "as-auth-front",
            dw.Query("172.30.30.2", 40000, "10.1.2.3", 53, "A", "ntfy"),
        )
    ]


def test_usage_without_a_command() -> None:
    assert dw.main([]) == 2
    assert dw.main(["watch", "only-one"]) == 2
