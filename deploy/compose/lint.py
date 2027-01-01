"""Compose and allowlist lint for the egress design (docs/architecture/egress.md, L1 and L2).

    lint.py compose <rendered.json>   L1: a Compose project rendered with
                                      `docker compose -f ... --profile '*' config --format json`
    lint.py allowlists                L2: each allowlist file equals the design note's table, and
                                      the runtime proxy's clients and their lists (runtime.conf)
                                      match policy.json's fixed addresses; each proxy mounts the
                                      shared rules from its checkout

The rules for L1 come from policy.json (the network membership matrix and the Compose rules).
Standard library only. Exit 0 when clean, 1 with findings, 2 on a usage or input error.
"""

from __future__ import annotations

import ipaddress
import json
import posixpath
import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
POLICY = Path(__file__).with_name("policy.json")
DESIGN = ROOT / "docs" / "architecture" / "egress.md"
EGRESS = ROOT / "deploy" / "compose" / "egress"
# One list per runtime client (the runtime proxy's lists go by the client's address, runtime.conf),
# one for the ops proxy's clients; the names are the design note's "List" column
ALLOWLISTS = {
    "runtime-ingester": EGRESS / "runtime-ingester.allowlist",
    "runtime-price-job": EGRESS / "runtime-price-job.allowlist",
    "ops": EGRESS / "ops.allowlist",
}
RUNTIME_CONF = EGRESS / "runtime.conf"
EGRESS_COMPOSE = EGRESS / "compose.yaml"
RUNTIME_NET = "egress-runtime"
RUNTIME_PROXY = "runtime-proxy"

BRIDGE_NAME = "com.docker.network.bridge.name"
# Bridge options that would bypass layer 3: routed or unprotected gateway modes, masquerade changes
FORBIDDEN_DRIVER_OPTS = (
    "com.docker.network.bridge.gateway_mode_ipv4",
    "com.docker.network.bridge.enable_ip_masquerade",
)
DNS_KEYS = ("dns", "dns_search", "dns_opt")
# Namespaces a service keeps to itself: shared with the host or another container (`service:…`,
# `container:…`), enough capabilities reach that one's network namespace. The values allowed:
PRIVATE_NAMESPACES: dict[str, tuple[str, ...]] = {
    "pid": (),
    "ipc": ("private", "shareable"),
    "uts": (),
    "userns_mode": (),
    "cgroup": ("private",),
}
# security_opt values that switch a confinement layer off (seccomp, AppArmor, SELinux, /proc paths)
UNCONFINED = ("unconfined", "label=disable", "label:disable")
# Build settings that give build steps the host's network or extra privileges
BUILD_KEYS = ("network", "privileged", "entitlements")
# Named pipe and socket forms of the Docker API on Docker Desktop, matched anywhere in a source
DOCKER_API = ("docker.sock", "docker_engine")


def _cap(name: str) -> str:
    name = name.upper()
    return name.removeprefix("CAP_")


def _environment(service: dict[str, Any]) -> dict[str, str]:
    env = service.get("environment") or {}
    if isinstance(env, list):
        pairs = (item.split("=", 1) for item in env)
        return {p[0]: p[1] if len(p) > 1 else "" for p in pairs}
    return {str(k): str(v) for k, v in env.items()}


def _service_networks(service: dict[str, Any]) -> list[str]:
    nets = service.get("networks") or {}
    return list(nets) if isinstance(nets, (dict, list)) else []


def _address_findings(
    where: str, role: str | None, service: dict[str, Any], net: str, rule: dict[str, Any] | None
) -> list[str]:
    """On a network whose matrix row fixes addresses, each member has its role's one address: the
    runtime proxy's lists go by the client's address (runtime.conf), so a member with another
    address, or a role without one, would reach another client's hosts or none."""
    fixed: dict[str, str] = (rule or {}).get("fixed_addresses") or {}
    if not fixed:
        return []
    want = fixed.get(role or "")
    if want is None:
        return [f"{where}: role {role} has no fixed address on {net} (policy.json)"]
    nets = service.get("networks")
    got = ((nets.get(net) or {}) if isinstance(nets, dict) else {}).get("ipv4_address")
    if got != want:
        return [f"{where}: on {net} the address must be {want} (policy.json), not {got!r}"]
    return []


def _range_findings(where: str, net: dict[str, Any], rule: dict[str, Any]) -> list[str]:
    """A network with fixed addresses: each in its subnet and outside the range Docker hands out
    (`ip_range`), so no other container can be given a client's address."""
    fixed: dict[str, str] = rule.get("fixed_addresses") or {}
    if not fixed:
        return []
    configs = (net.get("ipam") or {}).get("config") or []
    if len(configs) != 1 or not configs[0].get("subnet") or not configs[0].get("ip_range"):
        return [f"{where}: fixed addresses need one ipam config with a subnet and an ip_range"]
    subnet = ipaddress.ip_network(configs[0]["subnet"])
    handed_out = ipaddress.ip_network(configs[0]["ip_range"])
    findings: list[str] = []
    for role, address in sorted(fixed.items()):
        ip = ipaddress.ip_address(address)
        if ip not in subnet or ip in handed_out:
            findings.append(
                f"{where}: {role}'s fixed address {address} must be in {subnet} and outside "
                f"the range Docker hands out ({handed_out})"
            )
    return findings


def host_path_hit(source: str, forbidden: Iterable[str]) -> str | None:
    """The forbidden host path a mount source reaches (itself, a path below it or a parent)."""
    if any(api in source for api in DOCKER_API):
        return source
    if not source.startswith("/"):
        return None  # a relative or Windows path: the project's own files
    path = "/" + posixpath.normpath(source).lstrip("/")
    parent = path.rstrip("/") + "/"
    for item in forbidden:
        if path == item or path.startswith(item + "/") or item.startswith(parent):
            return item
    return None


# Host folders with writers and readers (policy.json): the raw folder (data-plane.md, decision 9),
# the taxonomy store (data-plane.md, section 4) and the price folder (prices.md, section 1), each
# bound exactly, by its roles only
STORES = (
    ("raw_dirs", "the raw folder"),
    ("taxonomy_dirs", "the taxonomy store"),
    ("price_dirs", "the price folder"),
)


def _raw_findings(
    where: str,
    role: str | None,
    source: str,
    raw_dir: str,
    volume: dict[str, Any],
    raw: dict[str, Any],
    what: str = "the raw folder",
) -> list[str]:
    """A bind mount that reaches a store folder: the folder itself, by its writers, or read-only by
    its readers."""
    if posixpath.normpath(source) != source or source != raw_dir:
        return [f"{where}: mount of {source} reaches {what} {raw_dir}; bind it exactly"]
    if role in raw["writers"]:
        return []
    if role in raw["readers"]:
        if volume.get("read_only"):
            return []
        return [f"{where}: role {role} mounts {what} read-only only"]
    return [f"{where}: role {role} may not mount {what}"]


def image_matches(image: str, bound: str) -> bool:
    """`bound` is an exact reference (a local build), or a repository alone: then any tag of that
    repository, pinned by digest, so a version bump needs no policy change."""
    if ":" in bound or "@" in bound:
        return image == bound
    name, _, digest = image.partition("@")
    return digest.startswith("sha256:") and name.rsplit(":", 1)[0] == bound


def lint_compose(rendered: dict[str, Any], policy: dict[str, Any]) -> list[str]:
    """L1: every finding in a rendered Compose project, one line each."""
    findings: list[str] = []
    matrix: dict[str, Any] = policy["networks"]
    declared: dict[str, Any] = rendered.get("networks") or {}
    forbidden_paths: list[str] = policy["host_paths_forbidden"]

    for key, net in declared.items():
        net = net or {}
        where = f"network {key}"
        rule = matrix.get(key)
        if rule is None:
            findings.append(f"{where}: not in the membership matrix")
            continue
        if net.get("external"):
            findings.append(f"{where}: external networks are not allowed")
        # Compose names a network <project>_<key>; another name could be any network on the host
        own = f"{rendered.get('name')}_{key}"
        if net.get("name") not in (None, own):
            findings.append(f"{where}: name {net.get('name')!r}; only {own!r} is allowed")
        driver = net.get("driver") or "bridge"
        if driver != "bridge":
            findings.append(f"{where}: driver {driver}; only bridge is allowed")
        opts: dict[str, Any] = net.get("driver_opts") or {}
        bridge = opts.get(BRIDGE_NAME)
        if bridge != rule["bridge"]:
            findings.append(f"{where}: bridge name {bridge!r}; the matrix says {rule['bridge']!r}")
        findings.extend(
            f"{where}: driver option {opt} is not allowed"
            for opt in FORBIDDEN_DRIVER_OPTS
            if opt in opts
        )
        if net.get("enable_ipv6") is not False:
            findings.append(f"{where}: enable_ipv6 must be false")
        if bool(net.get("internal", False)) != rule["internal"]:
            findings.append(f"{where}: internal must be {str(rule['internal']).lower()}")
        findings.extend(_range_findings(where, net, rule))

    empty: dict[str, list[str]] = {"dirs": [], "writers": [], "readers": []}
    stores = [(policy.get(key) or empty, what) for key, what in STORES]
    # Host paths behind a named volume or a config are mounted like a bind mount
    for kind, field in (("volumes", "device"), ("configs", "file")):
        for key, item in (rendered.get(kind) or {}).items():
            item = item or {}
            holder = (item.get("driver_opts") or {}) if kind == "volumes" else item
            source = str(holder.get(field) or "")
            hit = host_path_hit(source, forbidden_paths)
            if hit:
                findings.append(f"{kind} {key}: host path {source} reaches {hit}")
            # A store folder only as a bind, where its roles are checked below
            for store, what in stores:
                store_hit = host_path_hit(source, store["dirs"])
                if store_hit:
                    findings.append(f"{kind} {key}: host path {source} reaches {what} {store_hit}")
    # A secret comes only from a file directly in the in-memory secrets folder (compose-base.md)
    source_dirs = [re.compile(p) for p in policy["secret_source_dirs"]]
    for key, item in (rendered.get("secrets") or {}).items():
        item = item or {}
        source = str(item.get("file") or "")
        if not source:
            findings.append(
                f"secrets {key}: only a file secret is allowed, not environment or content"
            )
            continue
        normal = posixpath.normpath(source)
        if normal != source or not any(d.fullmatch(posixpath.dirname(normal)) for d in source_dirs):
            findings.append(
                f"secrets {key}: file {source} is not directly in the in-memory secrets folder"
            )

    roles: set[str] = set(policy["roles"])
    label: str = policy["role_label"]
    model_store: dict[str, Any] = policy["model_store"]
    cap_add_allowed: set[str] = set(policy["cap_add_allowed"])
    build_host_network: set[str] = set(policy.get("build_network_host", []))
    role_images: dict[str, str] = policy["role_images"]
    members: dict[str, set[str]] = {}

    for name, service in (rendered.get("services") or {}).items():
        where = f"service {name}"
        role = (service.get("labels") or {}).get(label)
        if role not in roles:
            findings.append(f"{where}: label {label} missing or not a known role ({role!r})")
            role = None

        mode = service.get("network_mode")
        if mode not in (None, "none"):
            findings.append(f"{where}: network_mode {mode} is not allowed")
        if service.get("privileged"):
            findings.append(f"{where}: privileged is not allowed")
        for key, allowed in PRIVATE_NAMESPACES.items():
            value = service.get(key)
            if value and value not in allowed:
                findings.append(f"{where}: {key} {value} is not allowed")
        findings.extend(
            f"{where}: security_opt {opt} is not allowed"
            for opt in service.get("security_opt") or []
            if any(u in str(opt) for u in UNCONFINED)
        )
        if service.get("devices") or service.get("device_cgroup_rules"):
            findings.append(f"{where}: host devices are not allowed")
        build = service.get("build")
        if isinstance(build, dict):
            for key in BUILD_KEYS:
                value = build.get(key)
                if not value or (key == "network" and value in ("default", "none")):
                    continue
                # The Spark's session builds of the stack's own images (policy.json)
                if key == "network" and value == "host" and name in build_host_network:
                    continue
                findings.append(f"{where}: build {key} {value} is not allowed")
        findings.extend(
            f"{where}: cap_add {cap} is not allowed"
            for cap in service.get("cap_add") or []
            if _cap(cap) not in cap_add_allowed
        )
        if not {_cap(c) for c in service.get("cap_drop") or []} & {"ALL", "NET_RAW"}:
            findings.append(
                f"{where}: cap_drop must include ALL or NET_RAW (Docker grants NET_RAW)"
            )
        findings.extend(f"{where}: {key} is not allowed" for key in DNS_KEYS if service.get(key))
        if service.get("ports") and role not in policy["published_ports_roles"]:
            findings.append(f"{where}: published ports are not allowed for this role")
        # Every published port names its address; never all interfaces (compose-base.md, Names)
        for port in service.get("ports") or []:
            host_ip = str(port.get("host_ip") or "") if isinstance(port, dict) else ""
            if host_ip in ("", "0.0.0.0", "::", "[::]"):  # noqa: S104 - the values refused here
                published = port.get("published") if isinstance(port, dict) else port
                findings.append(
                    f"{where}: published port {published} must name its address (host_ip),"
                    " not all interfaces"
                )

        memory_bind = policy.get("memory_bind_dirs") or {"roles": [], "dirs": []}
        for volume in service.get("volumes") or []:
            source = str(volume.get("source", ""))
            hit = host_path_hit(source, forbidden_paths) if volume.get("type") != "volume" else None
            # The backup job's in-memory staging folder, exactly, for its roles (backup-job.md)
            if (
                hit
                and volume.get("type") == "bind"
                and role in memory_bind["roles"]
                and posixpath.normpath(source) == source
                and any(re.fullmatch(d, source) for d in memory_bind["dirs"])
            ):
                hit = None
            if hit:
                findings.append(f"{where}: mount of {source} reaches {hit}")
            if (
                volume.get("type") == "volume"
                and source == model_store["volume"]
                and not volume.get("read_only")
                and role not in model_store["writers"]
            ):
                findings.append(f"{where}: writable model-store mount outside a pull job")
            if volume.get("type") == "bind":
                for store, what in stores:
                    store_hit = host_path_hit(source, store["dirs"])
                    if store_hit:
                        findings.extend(
                            _raw_findings(where, role, source, store_hit, volume, store, what)
                        )

        if mode is None:
            nets = _service_networks(service)
            if not nets:
                findings.append(f"{where}: lists no network (it would join the default network)")
            for net in nets:
                if net not in declared:
                    findings.append(f"{where}: network {net} is not declared")
                elif net in matrix and role is not None and role not in matrix[net]["roles"]:
                    findings.append(f"{where}: role {role} may not join {net}")
                findings.extend(_address_findings(where, role, service, net, matrix.get(net)))
                if role is not None:
                    members.setdefault(net, set()).add(role)
            # A label alone does not make a proxy: roles with a way out are bound to an image
            open_nets = [n for n in nets if n in matrix and not matrix[n]["internal"]]
            if role is not None and open_nets:
                image = role_images.get(role)
                if image is None:
                    findings.append(
                        f"{where}: role {role} joins {open_nets[0]}, which has a way out;"
                        " policy.json binds no image to the role"
                    )
                elif not image_matches(str(service.get("image") or ""), image):
                    findings.append(
                        f"{where}: role {role} runs only {image}, not {service.get('image')!r}"
                    )

        env = _environment(service)
        for key, value in (policy["phone_home"].get(role) or {}).items():
            if env.get(key) != value:
                findings.append(f"{where}: phone-home setting {key}={value} missing")

    for pair in policy["never_share_a_network"]:
        for net, present in sorted(members.items()):
            left, right = present & set(pair["roles"]), present & set(pair["with"])
            if left and right:
                findings.append(f"network {net}: {sorted(left)} share it with {sorted(right)}")
    return findings


def design_allowlists(text: str) -> tuple[dict[str, set[str]], list[str]]:
    """The hosts per proxy in the design note's 'Literal allowlists' table, and malformed rows."""
    lists: dict[str, set[str]] = {name: set() for name in ALLOWLISTS}
    problems: list[str] = []
    if "## Literal allowlists" not in text:
        return lists, ["design note: section 'Literal allowlists' not found"]
    section = text.split("## Literal allowlists", 1)[1].split("\n## ", 1)[0]
    for number, line in enumerate(section.splitlines(), 1):
        if not line.startswith("|") or set(line) <= {"|", "-", " "}:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[0] == "List":
            continue
        if len(cells) != 3 or cells[0] not in lists:
            problems.append(
                f"design note, allowlist table row {number}: malformed ({line.strip()[:80]})"
            )
            continue
        lists[cells[0]].update(re.findall(r"`([^`\s]+)`", cells[1]))
    return lists, problems


def file_allowlist(lines: Iterable[str]) -> set[str]:
    return {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}


def lint_allowlists(design_text: str, files: dict[str, set[str]]) -> list[str]:
    """L2: each proxy's file equals the design note; no host added or dropped on one side only."""
    design, findings = design_allowlists(design_text)
    for proxy, hosts in design.items():
        have = files.get(proxy, set())
        findings.extend(
            f"{proxy} allowlist: {h} is in the design note but not in the file"
            for h in sorted(hosts - have)
        )
        findings.extend(
            f"{proxy} allowlist: {h} is in the file but not in the design note"
            for h in sorted(have - hosts)
        )
    return findings


ACL_LINE = re.compile(r"^acl\s+(\S+)\s+(\S+)\s+(.*)$")
LIST_MOUNT = re.compile(r"\./runtime-([a-z-]+)\.allowlist:/etc/squid/([a-z-]+)\.allowlist:ro")
SQUID_COMMON = EGRESS / "squid-common.conf"
COMMON_INCLUDE = "include /etc/squid/common.conf"
# The exact forms of a list's ACLs: the file alone, nothing added beside it
LIST_FORMS = {"dstdomain": '-n "{}"', "ssl::server_name": '--client-requested "{}"'}
TUNNEL_RULES = "CONNECT SSL_port !ip_literal !odd_name"


def lint_runtime_clients(
    conf: str, compose: str, policy: dict[str, Any], common: str = ""
) -> list[str]:
    """L2: the runtime proxy's clients are exactly the fixed addresses of policy.json (one /32 each,
    nothing wider), and each client is allowed its own list, and only it, in the CONNECT and in the
    TLS name; each list file is mounted under its own role's name. The included common file is read
    in its place (Squid reads it there) and may hold no client, allow or splice. Squid merges the
    lines of an ACL named twice, so every line counts, and a client's or a list's ACL has one."""
    fixed = dict(policy["networks"][RUNTIME_NET].get("fixed_addresses") or {})
    fixed.pop(RUNTIME_PROXY, None)
    by_address = {address: role for role, address in fixed.items()}
    findings: list[str] = []
    lines: list[tuple[str, str]] = []
    for raw in conf.splitlines():
        line = raw.strip()
        if line == COMMON_INCLUDE:
            lines.extend(("squid-common.conf", c.strip()) for c in common.splitlines())
        else:
            lines.append(("runtime.conf", line))
    acls: dict[str, list[tuple[str, str]]] = {}
    rules: list[list[str]] = []
    for where, line in lines:
        match = ACL_LINE.match(line)
        if match:
            acls.setdefault(match.group(1), []).append((match.group(2), match.group(3)))
            if where != "runtime.conf" and match.group(2) == "src":
                findings.append(f"{where}: acl {match.group(1)} src: clients only in runtime.conf")
        elif line.startswith(("http_access ", "ssl_bump ")):
            rules.append(line.split())
            if where != "runtime.conf" and line != "http_access deny manager":
                findings.append(f"{where}: '{line}': only runtime.conf gives the proxy's rules")
    if (where_common := [w for w, _ in lines if w == "squid-common.conf"]) == [] and common:
        findings.append(f"runtime.conf: '{COMMON_INCLUDE}' is missing")
    del where_common
    # The checks every tunnel needs, defined once in the common file and never widened
    if acls.get("tunnel") != [("all-of", TUNNEL_RULES)]:
        findings.append(f"acl tunnel must be exactly 'all-of {TUNNEL_RULES}', defined once")
    clients: dict[str, str] = {}
    for name, defs in acls.items():
        values = [value for kind, value in defs if kind == "src"]
        if not values:
            continue
        roles = {
            by_address.get(v.removesuffix("/32")) if v.endswith("/32") else None for v in values
        }
        if len(defs) != 1 or None in roles:
            shown = "; ".join(f"{kind} {value}" for kind, value in defs)
            findings.append(f"runtime.conf: acl {name} ({shown}) is not one client's fixed address")
        else:
            clients[name] = roles.pop() or ""
    findings.extend(
        f"runtime.conf: role {role} ({address}) has no src acl"
        for role, address in sorted(fixed.items())
        if role not in clients.values()
    )

    def list_of(acl: str, kind: str) -> str | None:
        defs = acls.get(acl) or []
        if len(defs) != 1 or defs[0][0] != kind:
            return None
        match = re.fullmatch(LIST_FORMS[kind].format('([^"]+)'), defs[0][1])
        return match.group(1) if match else None

    for name, role in sorted(clients.items()):
        want = f"/etc/squid/{role}.allowlist"
        allows = [r for r in rules if r[:3] == ["http_access", "allow", name]]
        splices = [r for r in rules if r[:3] == ["ssl_bump", "splice", name]]
        if len(allows) != 1 or len(allows[0]) != 5 or allows[0][3] != "tunnel":
            findings.append(
                f"runtime.conf: {name} needs one 'http_access allow {name} tunnel <hosts>'"
            )
        elif list_of(allows[0][4], "dstdomain") != want:
            findings.append(f"runtime.conf: {name}'s CONNECT hosts are not {want}")
        if len(splices) != 1 or len(splices[0]) != 4:
            findings.append(f"runtime.conf: {name} needs one 'ssl_bump splice {name} <names>'")
        elif list_of(splices[0][3], "ssl::server_name") != want:
            findings.append(f"runtime.conf: {name}'s TLS names are not {want}")
    # Every other allow or splice is a client the lists do not know
    findings.extend(
        f"runtime.conf: rule '{' '.join(r)}' names no client"
        for r in rules
        if r[:2] in (["http_access", "allow"], ["ssl_bump", "splice"]) and r[2] not in clients
    )
    mounts = LIST_MOUNT.findall(compose)
    findings.extend(
        f"compose.yaml: runtime-{src}.allowlist is mounted as {dst}.allowlist"
        for src, dst in mounts
        if src != dst
    )
    findings.extend(
        f"compose.yaml: the list of {role} is not mounted"
        for role in sorted(fixed)
        if (role, role) not in mounts
    )
    return findings


COMMON_MOUNT = "./squid-common.conf:/etc/squid/common.conf:ro"
PROXY_SERVICES = ("egress-runtime", "egress-ops")


def lint_common_mounts(compose: str) -> list[str]:
    """L2: each proxy mounts the shared rules from its own checkout, read-only, over the image's
    copy, so an image older than the checkout still starts with rules that match the proxy's own
    file (the Spark's build.sh starts the ops proxy before it can rebuild the image: v0.2.8's copy
    lacks the `tunnel` ACL that ops.conf needs, and Squid stops at start)."""
    services = compose.split("\nservices:\n", 1)[-1].split("\nnetworks:\n", 1)[0]
    findings: list[str] = []
    for service in PROXY_SERVICES:
        block = re.search(rf"^  {re.escape(service)}:\n((?:    .*\n|[ \t]*\n)*)", services, re.M)
        if block is None:
            findings.append(f"compose.yaml: service {service} not found")
        elif not re.search(rf"^\s+- {re.escape(COMMON_MOUNT)}[ \t]*$", block.group(1), re.M):
            findings.append(f"compose.yaml: {service} does not mount {COMMON_MOUNT}")
    return findings


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "compose":
        try:
            text = sys.stdin.read() if argv[2] == "-" else Path(argv[2]).read_text(encoding="utf-8")
            rendered = json.loads(text)
        except (OSError, json.JSONDecodeError) as error:
            print(f"L1: cannot read the rendered Compose project: {error}", file=sys.stderr)
            return 2
        findings = lint_compose(rendered, json.loads(POLICY.read_text(encoding="utf-8")))
        services, networks = rendered.get("services") or {}, rendered.get("networks") or {}
        prefix, summary = "L1", f"{len(services)} services, {len(networks)} networks"
    elif len(argv) == 2 and argv[1] == "allowlists":
        files = {
            p: file_allowlist(f.read_text(encoding="utf-8").splitlines())
            for p, f in ALLOWLISTS.items()
        }
        findings = lint_allowlists(DESIGN.read_text(encoding="utf-8"), files)
        findings += lint_runtime_clients(
            RUNTIME_CONF.read_text(encoding="utf-8"),
            EGRESS_COMPOSE.read_text(encoding="utf-8"),
            json.loads(POLICY.read_text(encoding="utf-8")),
            SQUID_COMMON.read_text(encoding="utf-8"),
        )
        findings += lint_common_mounts(EGRESS_COMPOSE.read_text(encoding="utf-8"))
        prefix, summary = "L2", ", ".join(f"{p} {len(h)} hosts" for p, h in files.items())
    else:
        print(__doc__, file=sys.stderr)
        return 2
    for finding in findings:
        print(f"{prefix} {finding}")
    print(f"{prefix}: {'clean' if not findings else f'{len(findings)} findings'} ({summary})")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
