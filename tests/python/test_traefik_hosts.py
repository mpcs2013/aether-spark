"""Traefik's hosts entries (#251). Traefik is the only stack service on `ingress`, the one network
with a route out. For a name it does not know, such as that of a service that is stopped or
restarting, Docker's resolver forwards the query from Traefik's namespace to the upstream resolver,
and the host rules drop it (E14 failed on such drops in #240, #247 and #250; on the Spark each such
drop lands in the log NFR-SEC-01's check reads). With a hosts entry for every stack name it asks
for, Traefik sends no query at all (measured 2026-12-26 with the pinned Traefik image).

So, in deploy/compose/stack/compose.yaml and Traefik's dynamic files:
- every name Traefik asks for (route and forward-auth addresses, the ACME server) has an entry;
- every entry names a service's alias on a network Traefik shares, at that service's fixed address
  there, in the network's lower half (the upper half, `ip_range`, is what Docker hands out).
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "deploy" / "compose" / "stack"
COMPOSE = STACK / "compose.yaml"
DYNAMIC = [
    *sorted((STACK / "traefik" / "dynamic").glob("*.yml")),
    ROOT / "tests" / "stack" / "test-route.yml",
]
PLACE = "<place>"

_URL_HOST = re.compile(r"https?://([A-Za-z0-9.<>_-]+)")


def _place(text: str) -> str:
    """The place placeholder of either file kind as one token."""
    text = text.replace("${AETHERSPARK_PLACE:-localhost}", PLACE)
    return re.sub(r'\{\{\s*env\s+"AETHERSPARK_PLACE"\s*\}\}', PLACE, text)


def _section(text: str, name: str) -> list[str]:
    """The lines of a top-level section (services:, networks:)."""
    lines = text.splitlines()
    start = lines.index(f"{name}:") + 1
    end = next(
        (i for i in range(start, len(lines)) if re.match(r"^[A-Za-z]", lines[i])), len(lines)
    )
    return lines[start:end]


def _blocks(lines: list[str]) -> dict[str, list[str]]:
    """Two-space keys of a section, each with its lines."""
    blocks: dict[str, list[str]] = {}
    current = None
    for line in lines:
        m = re.match(r"^  ([a-z0-9][a-z0-9-]*):", line)
        if m:
            current = m.group(1)
            blocks[current] = [line]
        elif current is not None:
            blocks[current].append(line)
    return blocks


def _services() -> dict[str, list[str]]:
    return _blocks(_section(_place(COMPOSE.read_text(encoding="utf-8")), "services"))


@dataclass
class Member:
    """A service on one network: its fixed address there, if any, and its aliases."""

    address: str | None = None
    aliases: list[str] = field(default_factory=list)


def _memberships(service: list[str]) -> dict[str, Member]:
    """A service's networks, by name."""
    nets: dict[str, Member] = {}
    inside = False
    current = None
    in_aliases = False
    for line in service:
        if re.match(r"^    networks:", line):
            inside = True
            inline = re.match(r"^    networks:\s*\[(.*)\]", line)
            if inline:
                for n in inline.group(1).split(","):
                    nets[n.strip()] = Member()
                inside = False
            continue
        if not inside:
            continue
        if re.match(r"^    \S", line):
            break
        if re.match(r"^\s*#", line) or not line.strip():
            continue
        m = re.match(r"^      ([a-z0-9-]+):\s*(\{\})?\s*$", line)
        if m:
            current = m.group(1)
            nets[current] = Member()
            in_aliases = False
            continue
        assert current is not None, line
        a = re.match(r"^        ipv4_address:\s*(\S+)", line)
        if a:
            nets[current].address = a.group(1)
            in_aliases = False
            continue
        al = re.match(r"^        aliases:\s*(\[(.*)\])?\s*$", line)
        if al:
            if al.group(1):
                nets[current].aliases = [x.strip().strip('"') for x in al.group(2).split(",")]
                in_aliases = False
            else:
                in_aliases = True
            continue
        item = re.match(r'^          - "?([^"]+)"?\s*$', line)
        if item and in_aliases:
            nets[current].aliases.append(item.group(1))
    return nets


def _extra_hosts(service: list[str]) -> dict[str, str]:
    hosts: dict[str, str] = {}
    inside = False
    for line in service:
        if re.match(r"^    extra_hosts:\s*$", line):
            inside = True
            continue
        if inside:
            item = re.match(r'^      - "([^"]+):([0-9.]+)"\s*$', line)
            if item:
                assert item.group(1) not in hosts, f"{item.group(1)} twice"
                hosts[item.group(1)] = item.group(2)
                continue
            if re.match(r"^\s*#", line):
                continue
            break
    return hosts


def _networks() -> dict[str, tuple[ipaddress.IPv4Network, ipaddress.IPv4Network | None]]:
    out = {}
    for name, block in _blocks(_section(COMPOSE.read_text(encoding="utf-8"), "networks")).items():
        text = "\n".join(block)
        subnet = re.search(r"subnet:\s*([0-9./]+)", text)
        if subnet is None:
            continue
        pool = re.search(r"ip_range:\s*([0-9./]+)", text)
        out[name] = (
            ipaddress.IPv4Network(subnet.group(1)),
            ipaddress.IPv4Network(pool.group(1)) if pool else None,
        )
    return out


def _asked_names() -> set[str]:
    """Every host name Traefik itself connects to: its routes' and forward-auth addresses, and any
    URL in its environment (the ACME server)."""
    names = set()
    for path in DYNAMIC:
        for line in _place(path.read_text(encoding="utf-8")).splitlines():
            if re.match(r"^\s*(-\s*)?(url|address):", line):
                names.update(_URL_HOST.findall(line))
    for line in _services()["traefik"]:
        if re.match(r"^      TRAEFIK_[A-Z_]+:", line):
            names.update(_URL_HOST.findall(line))
    return names


def test_traefik_asks_for_the_six_back_ends() -> None:
    # A guard on the parsing: if this changes, the entries must change with it
    assert _asked_names() == {
        f"{s}.svc.aether.{PLACE}"
        for s in ("step-ca", "keycloak", "forward-auth", "whoami", "ntfy", "ntfy-auth")
    }


def test_every_name_traefik_asks_for_has_a_hosts_entry() -> None:
    hosts = _extra_hosts(_services()["traefik"])
    assert sorted(_asked_names() - set(hosts)) == []
    assert sorted(set(hosts) - _asked_names()) == []


def test_each_entry_is_its_service_fixed_address_on_a_network_traefik_shares() -> None:
    services = _services()
    traefik_nets = _memberships(services["traefik"])
    networks = _networks()
    for name, address in _extra_hosts(services["traefik"]).items():
        owners = [
            (svc, net, member)
            for svc, block in services.items()
            for net, member in _memberships(block).items()
            if name in member.aliases
        ]
        assert len(owners) == 1, f"{name}: aliased by {[(s, n) for s, n, _ in owners]}"
        svc, net, member = owners[0]
        assert member.address == address, (
            f"{name}: {svc} is at {member.address} on {net}, entry {address}"
        )
        assert net in traefik_nets, f"{name}: Traefik is not on {net}"
        subnet, pool = networks[net]
        assert ipaddress.IPv4Address(address) in subnet, f"{name}: {address} outside {subnet}"
        assert pool is not None, (
            f"{net}: no ip_range, so Docker may hand {address} to another container"
        )
        assert ipaddress.IPv4Address(address) not in pool, (
            f"{name}: {address} inside {net}'s ip_range {pool}"
        )


def test_no_two_services_share_a_fixed_address() -> None:
    seen: dict[tuple[str, str], str] = {}
    for svc, block in _services().items():
        for net, member in _memberships(block).items():
            if member.address is None:
                continue
            key = (net, member.address)
            assert key not in seen, f"{member.address} on {net}: {seen[key]} and {svc}"
            seen[key] = svc
