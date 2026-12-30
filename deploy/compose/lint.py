"""Compose and allowlist lint for the egress design (docs/architecture/egress.md, L1 and L2).

    lint.py compose <rendered.json>   L1: a Compose project rendered with
                                      `docker compose -f ... --profile '*' config --format json`
    lint.py allowlists                L2: each proxy's allowlist file equals the design note's table

The rules for L1 come from policy.json (the network membership matrix and the Compose rules).
Standard library only. Exit 0 when clean, 1 with findings, 2 on a usage or input error.
"""

from __future__ import annotations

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
ALLOWLISTS = {
    "runtime": ROOT / "deploy" / "compose" / "egress" / "runtime.allowlist",
    "ops": ROOT / "deploy" / "compose" / "egress" / "ops.allowlist",
}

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
    lists: dict[str, set[str]] = {"runtime": set(), "ops": set()}
    problems: list[str] = []
    if "## Literal allowlists" not in text:
        return lists, ["design note: section 'Literal allowlists' not found"]
    section = text.split("## Literal allowlists", 1)[1].split("\n## ", 1)[0]
    for number, line in enumerate(section.splitlines(), 1):
        if not line.startswith("|") or set(line) <= {"|", "-", " "}:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[0] == "Proxy":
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
