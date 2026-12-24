#!/usr/bin/env python3
"""E14's detail (tests/stack/run.sh, layer 3 only): which names were asked of resolvers outside the
stack, from which address, and which containers started or stopped just before.

E14 passes only when the host rules dropped nothing from the stack's networks. It failed twice
(#240 on 2026-12-20, #247 on 2026-12-23), both times on DNS queries from as-ingress, Traefik's
network and the only one with a route out, to the runner's resolver. The rules drop such queries,
as designed. The kernel's log names neither the name asked nor what was restarting at the time.
Docker's resolver forwards a name it does not know from the container's own network namespace,
so the query crosses the container's bridge, where this watcher sees it.

    dns_watch.py watch OUT IFACES PID
        As root: one line in OUT for every IPv4 UDP query to port 53 seen on an interface whose
        name fully matches the pattern IFACES, until process PID is gone (or on SIGTERM).
    dns_watch.py report DNS EVENTS
        The kernel's drop lines on stdin. Prints each drop's time, the queries seen within 2 s of
        it and the containers' events in the 30 s before it (EVENTS: `docker events` lines,
        "<nanoseconds> <action> <service>").

Standard library only: it runs on the CI runner's own Python, as root for the watch.
"""

from __future__ import annotations

import ctypes
import os
import re
import socket
import struct
import sys
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

ETH_P_ALL = 0x0003
SO_ATTACH_FILTER = 26
HEADER = "# watching"
NEAR = 2.0  # a drop and the query it logged are this close in time, at most
BEFORE = 30.0  # the containers' events this long before a drop are listed
MAX_NAME = 253
NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]")
QTYPES = {1: "A", 5: "CNAME", 12: "PTR", 15: "MX", 16: "TXT", 28: "AAAA", 33: "SRV", 65: "HTTPS"}

# Classic BPF for the kernel, so only these frames reach Python: IPv4, UDP, not a later fragment,
# destination port 53. The same program as `tcpdump -dd 'ip and udp dst port 53'`.
BPF: tuple[tuple[int, int, int, int], ...] = (
    (0x28, 0, 0, 12),  # ldh [12]                  EtherType
    (0x15, 0, 8, 0x0800),  # jeq IPv4, else drop
    (0x30, 0, 0, 23),  # ldb [23]                  IP protocol
    (0x15, 0, 6, 17),  # jeq UDP, else drop
    (0x28, 0, 0, 20),  # ldh [20]                  flags and fragment offset
    (0x45, 4, 0, 0x1FFF),  # jset offset: a later fragment, drop
    (0xB1, 0, 0, 14),  # ldxb 4*([14]&0xf)         IP header length
    (0x48, 0, 0, 16),  # ldh [x+16]                UDP destination port
    (0x15, 0, 1, 53),  # jeq 53, else drop
    (0x06, 0, 0, 0x40000),  # ret: keep the frame
    (0x06, 0, 0, 0),  # ret: drop it
)


@dataclass(frozen=True)
class Query:
    src: str
    sport: int
    dst: str
    dport: int
    qtype: str
    name: str


@dataclass(frozen=True)
class Seen:
    mono: float
    wall: float
    iface: str
    query: Query


@dataclass(frozen=True)
class Drop:
    mono: float
    fields: dict[str, str]


@dataclass(frozen=True)
class Event:
    wall: float
    action: str
    service: str


def question(dns: bytes) -> tuple[str, str]:
    """The first question's name and type; "?" for anything this reader does not take."""
    labels: list[str] = []
    i, size = 12, 0
    while True:
        if i >= len(dns):
            return "?", "?"
        n = dns[i]
        if n == 0:
            break
        if n & 0xC0 or i + 1 + n > len(dns):  # a pointer has no place in a question
            return "?", "?"
        label = dns[i + 1 : i + 1 + n].decode("ascii", "replace")
        labels.append(NAME_CHARS.sub("?", label))
        size += n + 1
        if size > MAX_NAME + 1:
            return "?", "?"
        i += 1 + n
    if i + 3 > len(dns):
        return ".".join(labels) or ".", "?"
    code = int.from_bytes(dns[i + 1 : i + 3])
    return ".".join(labels) or ".", QTYPES.get(code, str(code))


def parse(frame: bytes) -> Query | None:
    """The DNS query an Ethernet frame carries, or None."""
    if len(frame) < 14 + 20 or frame[12:14] != b"\x08\x00":
        return None
    ip = frame[14:]
    ihl = (ip[0] & 0x0F) * 4
    if ip[0] >> 4 != 4 or ihl < 20 or ip[9] != 17 or int.from_bytes(ip[6:8]) & 0x1FFF:
        return None
    udp = ip[ihl:]
    if len(udp) < 8 + 12:
        return None
    sport, dport = struct.unpack("!HH", udp[:4])
    dns = udp[8:]
    if dport != 53 or dns[2] & 0x80:  # a response, not a query
        return None
    name, qtype = question(dns) if int.from_bytes(dns[4:6]) else ("?", "?")
    return Query(
        socket.inet_ntoa(ip[12:16]), sport, socket.inet_ntoa(ip[16:20]), dport, qtype, name
    )


def line(seen: Seen) -> str:
    q = seen.query
    cells = (f"{seen.mono:.6f}", f"{seen.wall:.6f}", seen.iface, q.src, str(q.sport), q.dst)
    return "\t".join((*cells, str(q.dport), q.qtype, q.name)) + "\n"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def watch(out: Path, ifaces: str, pid: int) -> int:
    if sys.platform != "linux":  # packet sockets are Linux's
        print("dns_watch.py: the watch runs on Linux only", file=sys.stderr)
        return 2
    pattern = re.compile(ifaces)
    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_ALL))
    program = b"".join(struct.pack("HBBI", *ins) for ins in BPF)
    buffer = ctypes.create_string_buffer(program)
    sock.setsockopt(
        socket.SOL_SOCKET, SO_ATTACH_FILTER, struct.pack("HL", len(BPF), ctypes.addressof(buffer))
    )
    sock.settimeout(1.0)
    with out.open("a", buffering=1) as f:  # a line at a time: a killed watcher loses nothing
        f.write(f"{HEADER}\t{time.monotonic():.6f}\t{time.time():.6f}\n")
        while alive(pid):
            try:
                frame, address = sock.recvfrom(65535)
            except TimeoutError:
                continue
            if not pattern.fullmatch(address[0]):
                continue
            query = parse(frame)
            if query is not None:
                f.write(line(Seen(time.monotonic(), time.time(), address[0], query)))
    return 0


def read_seen(path: Path) -> tuple[float | None, list[Seen]]:
    """The watcher's clock offset (wall minus monotonic) and its queries."""
    if not path.is_file():
        return None, []
    offset: float | None = None
    seen: list[Seen] = []
    for row in path.read_text(encoding="utf-8", errors="replace").splitlines():
        cells = row.split("\t")
        if cells[0] == HEADER and len(cells) == 3:
            offset = float(cells[2]) - float(cells[1])
        elif len(cells) == 9 and not row.startswith("#"):
            q = Query(cells[3], int(cells[4]), cells[5], int(cells[6]), cells[7], cells[8])
            seen.append(Seen(float(cells[0]), float(cells[1]), cells[2], q))
    return offset, seen


def read_drops(lines: Iterable[str]) -> list[Drop]:
    drops = []
    for row in lines:
        m = re.match(r"\[\s*(\d+(?:\.\d+)?)\]\s+(\S+)", row)
        if m:
            fields = dict(re.findall(r"([A-Z]+)=(\S*)", row))
            fields["RULE"] = m.group(2).split(":", 1)[0]
            drops.append(Drop(float(m.group(1)), fields))
    return drops


def read_events(path: Path) -> list[Event]:
    if not path.is_file():
        return []
    events = []
    for row in path.read_text(encoding="utf-8", errors="replace").splitlines():
        cells = row.split()
        if len(cells) >= 2 and cells[0].isdigit():
            service = NAME_CHARS.sub("?", cells[2]) if len(cells) > 2 else "?"
            events.append(Event(int(cells[0]) / 1e9, NAME_CHARS.sub("?", cells[1]), service))
    return events


def clock(wall: float) -> str:
    return datetime.fromtimestamp(wall, UTC).strftime("%H:%M:%S.%f")[:-3]


def asked(s: Seen) -> str:
    q = s.query
    return f"{q.name} {q.qtype} from {q.src} to {q.dst} on {s.iface}"


def report(dns: Path, events_file: Path, drop_lines: Iterable[str], out: TextIO) -> int:
    offset, seen = read_seen(dns)
    events = read_events(events_file)
    drops = read_drops(drop_lines)
    if offset is None:
        out.write("the DNS watcher wrote nothing: it did not start\n")
        offset = time.time() - time.monotonic()
    matched: set[int] = set()
    for d in drops:
        f = d.fields
        wall = offset + d.mono
        what = " ".join(f"{k}={f.get(k, '')}" for k in ("SRC", "DST", "PROTO", "SPT", "DPT"))
        out.write(f"drop at {clock(wall)} UTC ({f['RULE']}, IN={f.get('IN', '')}): {what}\n")
        near = [i for i, s in enumerate(seen) if abs(s.mono - d.mono) <= NEAR]
        matched.update(near)
        names = "; ".join(f"{clock(seen[i].wall)} {asked(seen[i])}" for i in near)
        out.write(f"  asked within {NEAR:.0f} s: {names or 'nothing seen'}\n")
        recent = [e for e in events if wall - BEFORE <= e.wall <= wall + 1]
        moves = ", ".join(f"{clock(e.wall)} {e.action} {e.service}" for e in recent)
        out.write(f"  containers in the {BEFORE:.0f} s before: {moves or 'no start or stop'}\n")
    rest = [s for i, s in enumerate(seen) if i not in matched]
    if rest:
        out.write(f"queries near no logged drop (the log is rate-limited): {len(rest)}\n")
        for s in rest[:10]:
            out.write(f"  {clock(s.wall)} {asked(s)}\n")
    return 0


def main(argv: Sequence[str]) -> int:
    if len(argv) == 4 and argv[0] == "watch":
        return watch(Path(argv[1]), argv[2], int(argv[3]))
    if len(argv) == 3 and argv[0] == "report":
        return report(Path(argv[1]), Path(argv[2]), sys.stdin, sys.stdout)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
