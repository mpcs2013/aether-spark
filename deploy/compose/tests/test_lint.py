"""Fixture tests for the Compose and allowlist lint (L1, L2); each forbidden setting must fail."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

LINT = Path(__file__).resolve().parents[1] / "lint.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("compose_lint", LINT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["compose_lint"] = module
    spec.loader.exec_module(module)
    return module


lint = _load()
POLICY: dict[str, Any] = json.loads(lint.POLICY.read_text(encoding="utf-8"))
TRAEFIK = "traefik:v3.7.17@sha256:" + "0" * 64
PROJECT = "aetherspark"


def _net(key: str) -> dict[str, Any]:
    rule = POLICY["networks"][key]
    net: dict[str, Any] = {
        "name": f"{PROJECT}_{key}",
        "driver_opts": {lint.BRIDGE_NAME: rule["bridge"]},
        "enable_ipv6": False,
    }
    if rule["internal"]:
        net["internal"] = True
    if rule.get("fixed_addresses"):
        # As deploy/compose/egress/compose.yaml: Docker hands out the upper half only
        net["ipam"] = {"config": [RUNTIME_IPAM]}
    return net


RUNTIME_IPAM = {
    "subnet": "172.30.10.0/24",
    "gateway": "172.30.10.1",
    "ip_range": "172.30.10.128/25",
}


def _attach(role: str, net: str) -> dict[str, Any]:
    """A service's settings on a network: its role's fixed address where the matrix fixes one."""
    fixed = (POLICY["networks"].get(net) or {}).get("fixed_addresses") or {}
    return {"ipv4_address": fixed[role]} if role in fixed else {}


def _service(role: str, *nets: str, **extra: Any) -> dict[str, Any]:
    service: dict[str, Any] = {
        "labels": {POLICY["role_label"]: role},
        "cap_drop": ["ALL"],
        "networks": {n: _attach(role, n) for n in nets},
    }
    env = POLICY["phone_home"].get(role)
    if env:
        service["environment"] = dict(env)
    service.update(extra)
    return service


def _valid() -> dict[str, Any]:
    """A small project that follows every rule: one service per kind of case the rules cover."""
    services = {
        "traefik": _service(
            "traefik",
            "ingress",
            "edge",
            "pki",
            "auth-front",
            "auth-edge",
            image=TRAEFIK,
            ports=[{"target": 443, "published": "443", "host_ip": "127.0.0.1"}],
            cap_add=["NET_BIND_SERVICE"],
        ),
        "egress-runtime": _service(
            "runtime-proxy",
            "egress-runtime",
            "out-runtime",
            image=POLICY["role_images"]["runtime-proxy"],
            build={"context": "/src/deploy/compose/egress", "dockerfile": "Dockerfile"},
            security_opt=["no-new-privileges:true"],
            volumes=[
                {
                    "type": "bind",
                    "source": "C:\\src\\runtime.conf",
                    "target": "/etc/squid/squid.conf",
                }
            ],
        ),
        "ingester": _service(
            "ingester",
            "egress-runtime",
            "ingest",
            "auth-ingest",
            "obs-ingest",
            volumes=[{"type": "bind", "source": "/etc/localtime", "target": "/etc/localtime"}],
        ),
        "vllm": _service(
            "llm-serving",
            "llm",
            "auth-llm",
            "obs-llm",
            volumes=[
                {"type": "volume", "source": "model-store", "target": "/models", "read_only": True}
            ],
        ),
        "pull": _service(
            "pull-job",
            "egress-ops",
            volumes=[{"type": "volume", "source": "model-store", "target": "/models"}],
        ),
        "grafana": _service(
            "grafana", "edge", "auth-edge", "obs-edge", cap_add=["CHOWN", "SETUID", "SETGID"]
        ),
        # Keycloak behind Traefik only, with its own database (compose-base.md)
        "keycloak": _service("keycloak", "auth-front", "db-auth"),
        "postgres-auth": _service("postgres-auth", "db-auth"),
        "keycloak-cert": _service("cert-renewer", "pki"),
        # The data plane's stores and its parser of untrusted filings (data-plane.md)
        "postgres-data": _service("postgres-data", "ingest"),
        "clickhouse": _service("clickhouse", "ingest"),
        "pipeline": _service("pipeline", "ingest"),
    }
    used = sorted({n for s in services.values() for n in s["networks"]})
    return {
        "name": PROJECT,
        "services": services,
        "networks": {n: _net(n) for n in used},
        "volumes": {"model-store": {"name": f"{PROJECT}_model-store"}},
        # A secret from the in-memory folder: the WSL2 user's on the desktop (compose-base.md)
        "secrets": {"db-password": {"file": "/run/user/1000/aetherspark/secrets/db-password"}},
    }


def _findings(project: dict[str, Any], policy: dict[str, Any] | None = None) -> list[str]:
    result: list[str] = lint.lint_compose(project, policy or POLICY)
    return result


def test_valid_project_is_clean() -> None:
    assert _findings(_valid()) == []


Mutation = Callable[[dict[str, Any]], None]


def _svc(name: str, **changes: Any) -> Mutation:
    def apply(project: dict[str, Any]) -> None:
        project["services"][name].update(changes)

    return apply


def _netset(key: str, **changes: Any) -> Mutation:
    def apply(project: dict[str, Any]) -> None:
        project["networks"][key].update(changes)

    return apply


def _opts(key: str, **opts: str) -> Mutation:
    def apply(project: dict[str, Any]) -> None:
        project["networks"][key]["driver_opts"].update(opts)

    return apply


def _drop_key(path: tuple[str, ...]) -> Mutation:
    def apply(project: dict[str, Any]) -> None:
        node = project
        for part in path[:-1]:
            node = node[part]
        del node[path[-1]]

    return apply


def _join(service: str, net: str, declare: bool = True) -> Mutation:
    def apply(project: dict[str, Any]) -> None:
        project["services"][service]["networks"][net] = {}
        if declare and net in POLICY["networks"]:
            project["networks"].setdefault(net, _net(net))

    return apply


def _top(kind: str, key: str, item: dict[str, Any]) -> Mutation:
    def apply(project: dict[str, Any]) -> None:
        project.setdefault(kind, {})[key] = item

    return apply


def _mount(source: str, kind: str = "bind") -> Mutation:
    return _svc("grafana", volumes=[{"type": kind, "source": source, "target": "/mnt"}])


GAS = "com.docker.network.bridge.gateway_mode_ipv4"
MASQ = "com.docker.network.bridge.enable_ip_masquerade"

CASES: list[tuple[str, Mutation, str]] = [
    ("network_mode host", _svc("ingester", network_mode="host"), "network_mode host"),
    (
        "network_mode service",
        _svc("ingester", network_mode="service:egress-runtime"),
        "network_mode service:",
    ),
    (
        "network_mode container",
        _svc("ingester", network_mode="container:proxy"),
        "network_mode container:",
    ),
    ("network_mode bridge", _svc("ingester", network_mode="bridge"), "network_mode bridge"),
    ("privileged", _svc("ingester", privileged=True), "privileged"),
    ("cap_add NET_ADMIN", _svc("ingester", cap_add=["NET_ADMIN"]), "cap_add NET_ADMIN"),
    ("cap_add NET_RAW", _svc("ingester", cap_add=["NET_RAW"]), "cap_add NET_RAW"),
    ("cap_add CAP_NET_RAW", _svc("ingester", cap_add=["CAP_NET_RAW"]), "cap_add CAP_NET_RAW"),
    ("cap_add ALL", _svc("ingester", cap_add=["ALL"]), "cap_add ALL"),
    ("NET_RAW not dropped", _svc("ingester", cap_drop=["SYS_ADMIN"]), "cap_drop must include"),
    ("no cap_drop", _drop_key(("services", "ingester", "cap_drop")), "cap_drop must include"),
    ("cap_add SYS_ADMIN", _svc("ingester", cap_add=["SYS_ADMIN"]), "cap_add SYS_ADMIN"),
    ("cap_add SYS_PTRACE", _svc("ingester", cap_add=["sys_ptrace"]), "cap_add sys_ptrace"),
    ("cap_add BPF", _svc("ingester", cap_add=["BPF"]), "cap_add BPF"),
    ("pid host", _svc("ingester", pid="host"), "pid host"),
    ("pid of another service", _svc("ingester", pid="service:egress-runtime"), "pid service:"),
    ("ipc host", _svc("ingester", ipc="host"), "ipc host"),
    ("uts host", _svc("ingester", uts="host"), "uts host"),
    ("userns_mode host", _svc("ingester", userns_mode="host"), "userns_mode host"),
    ("cgroup host", _svc("ingester", cgroup="host"), "cgroup host"),
    ("seccomp off", _svc("ingester", security_opt=["seccomp=unconfined"]), "seccomp=unconfined"),
    ("apparmor off", _svc("ingester", security_opt=["apparmor:unconfined"]), "apparmor:unconfined"),
    ("selinux off", _svc("ingester", security_opt=["label=disable"]), "label=disable"),
    ("host devices", _svc("ingester", devices=[{"source": "/dev/net/tun"}]), "host devices"),
    ("device cgroup rules", _svc("ingester", device_cgroup_rules=["c 10:200 rwm"]), "host devices"),
    (
        "build network host, a service not on the Spark's build list",
        _svc("grafana", build={"context": ".", "network": "host"}),
        "build network host",
    ),
    (
        "build network bridge, a listed service (host only is allowed)",
        _svc("ingester", build={"context": ".", "network": "bridge"}),
        "build network bridge",
    ),
    (
        "build privileged",
        _svc("ingester", build={"context": ".", "privileged": True}),
        "build privileged",
    ),
    (
        "build entitlements",
        _svc("ingester", build={"context": ".", "entitlements": ["network.host"]}),
        "build entitlements",
    ),
    ("docker socket", _mount("/var/run/docker.sock"), "reaches"),
    ("docker socket, desktop form", _mount("//var/run/docker.sock"), "reaches"),
    ("docker named pipe", _mount("\\\\.\\pipe\\docker_engine", "npipe"), "reaches"),
    ("parent of the socket", _mount("/var/run"), "reaches /var/run"),
    ("parent of /var/run", _mount("/var"), "reaches"),
    ("host root", _mount("/"), "reaches"),
    ("host root, unnormalised", _mount("/etc/.."), "reaches"),
    ("containerd socket", _mount("/run/containerd/containerd.sock"), "reaches /run/containerd"),
    ("network namespaces", _mount("/run/netns"), "reaches /run/netns"),
    ("host proc", _mount("/proc/1/ns"), "reaches /proc"),
    (
        "host path behind a named volume",
        _top(
            "volumes",
            "sneaky",
            {"driver_opts": {"type": "none", "o": "bind", "device": "/var/run"}},
        ),
        "volumes sneaky: host path /var/run",
    ),
    ("host path as a config", _top("configs", "c", {"file": "/run/docker.sock"}), "configs c"),
    ("host path as a secret", _top("secrets", "s", {"file": "/proc/self/environ"}), "secrets s"),
    (
        "secret from a /run folder other than the secrets folder",
        _top("secrets", "s", {"file": "/run/other/s"}),
        "not directly in the in-memory secrets folder",
    ),
    (
        "secret from the project folder",
        _top("secrets", "s", {"file": "/src/deploy/s"}),
        "not directly in the in-memory secrets folder",
    ),
    (
        "secret below the secrets folder",
        _top("secrets", "s", {"file": "/run/aetherspark/secrets/sub/s"}),
        "not directly in the in-memory secrets folder",
    ),
    (
        "secret path that climbs out",
        _top("secrets", "s", {"file": "/run/aetherspark/secrets/../s"}),
        "not directly in the in-memory secrets folder",
    ),
    (
        "secret from a user folder that is not a uid",
        _top("secrets", "s", {"file": "/run/user/x/aetherspark/secrets/s"}),
        "not directly in the in-memory secrets folder",
    ),
    (
        "secret from the environment",
        _top("secrets", "s", {"environment": "S"}),
        "only a file secret",
    ),
    (
        "published port without an address",
        _svc("traefik", ports=[{"target": 443, "published": "443"}]),
        "must name its address",
    ),
    (
        "published port on all interfaces",
        _svc("traefik", ports=[{"target": 443, "published": "443", "host_ip": "0.0.0.0"}]),  # noqa: S104
        "must name its address",
    ),
    (
        "published port on all IPv6 interfaces",
        _svc("traefik", ports=[{"target": 443, "published": "443", "host_ip": "::"}]),
        "must name its address",
    ),
    (
        "network named after another one",
        _netset("edge", name="bridge"),
        "network edge: name 'bridge'",
    ),
    (
        "proxy role claimed by another image",
        _svc("egress-runtime", image="alpine:3"),
        "role runtime-proxy runs only aetherspark/egress-proxy:local",
    ),
    (
        "proxy role without an image",
        _drop_key(("services", "egress-runtime", "image")),
        "role runtime-proxy runs only",
    ),
    (
        "published port",
        _svc("grafana", ports=[{"target": 3000, "published": "3000"}]),
        "published ports",
    ),
    ("dns", _svc("ingester", dns=["1.1.1.1"]), "dns is not allowed"),
    ("dns_search", _svc("ingester", dns_search=["example.org"]), "dns_search is not allowed"),
    ("dns_opt", _svc("ingester", dns_opt=["ndots:1"]), "dns_opt is not allowed"),
    ("undeclared network", _join("ingester", "mcp", declare=False), "network mcp is not declared"),
    ("network outside the matrix", _join("grafana", "extra"), "not declared"),
    (
        "declared network outside the matrix",
        lambda p: p["networks"].update(extra=_net("edge")),
        "network extra: not in the membership matrix",
    ),
    (
        "missing bridge name",
        _drop_key(("networks", "edge", "driver_opts", lint.BRIDGE_NAME)),
        "bridge name None",
    ),
    ("wrong bridge name", _opts("edge", **{lint.BRIDGE_NAME: "br-edge"}), "bridge name 'br-edge'"),
    ("macvlan", _netset("edge", driver="macvlan"), "driver macvlan"),
    ("ipvlan", _netset("edge", driver="ipvlan"), "driver ipvlan"),
    ("gateway mode", _opts("out-runtime", **{GAS: "routed"}), GAS),
    ("masquerade option", _opts("out-runtime", **{MASQ: "false"}), MASQ),
    ("enable_ipv6 true", _netset("edge", enable_ipv6=True), "enable_ipv6 must be false"),
    (
        "enable_ipv6 unset",
        _drop_key(("networks", "edge", "enable_ipv6")),
        "enable_ipv6 must be false",
    ),
    (
        "internal network not internal",
        _netset("egress-runtime", internal=False),
        "network egress-runtime: internal must be true",
    ),
    (
        "outbound network internal",
        _netset("out-runtime", internal=True),
        "network out-runtime: internal must be false",
    ),
    ("external network", _netset("edge", external=True), "external networks"),
    (
        "role on a network outside its row",
        _join("ingester", "llm"),
        "role ingester may not join llm",
    ),
    (
        "a second container on out-*",
        _join("ingester", "out-runtime"),
        "role ingester may not join out-runtime",
    ),
    (
        "Keycloak reached directly from edge",
        _join("keycloak", "edge"),
        "role keycloak may not join edge",
    ),
    (
        "Keycloak on a group's back-channel network",
        _join("keycloak", "auth-ingest"),
        "role keycloak may not join auth-ingest",
    ),
    (
        "a renewer outside pki",
        _join("keycloak-cert", "db-auth"),
        "role cert-renewer may not join db-auth",
    ),
    (
        "the research data's Postgres on Keycloak's database network",
        _join("postgres-data", "db-auth"),
        "role postgres-data may not join db-auth",
    ),
    (
        "ClickHouse on Keycloak's database network",
        _join("clickhouse", "db-auth"),
        "role clickhouse may not join db-auth",
    ),
    (
        "ClickHouse on Keycloak's front network",
        _join("clickhouse", "auth-front"),
        "role clickhouse may not join auth-front",
    ),
    (
        "Keycloak's Postgres on the research data's network",
        _join("postgres-auth", "ingest"),
        "role postgres-auth may not join ingest",
    ),
    (
        "the pipeline on a back-channel network (no Keycloak in Python)",
        _join("pipeline", "auth-ingest"),
        "role pipeline may not join auth-ingest",
    ),
    (
        "the pipeline on the model network",
        _join("pipeline", "llm"),
        "role pipeline may not join llm",
    ),
    (
        "serving on a proxy network",
        _join("vllm", "egress-ops"),
        "role llm-serving may not join egress-ops",
    ),
    ("no role label", _svc("grafana", labels={}), "label aetherspark.role missing"),
    (
        "unknown role",
        _svc("grafana", labels={"aetherspark.role": "dashboard"}),
        "not a known role ('dashboard')",
    ),
    (
        "writable model store",
        _svc("vllm", volumes=[{"type": "volume", "source": "model-store", "target": "/models"}]),
        "writable model-store",
    ),
    (
        "phone-home setting missing",
        _svc("traefik", environment={}),
        "TRAEFIK_GLOBAL_CHECKNEWVERSION=false missing",
    ),
    (
        "phone-home setting wrong",
        _svc("vllm", environment={**POLICY["phone_home"]["llm-serving"], "HF_HUB_OFFLINE": "0"}),
        "HF_HUB_OFFLINE=1 missing",
    ),
    ("no network listed", _svc("grafana", networks={}), "lists no network"),
]


@pytest.mark.parametrize(
    ("mutate", "expected"), [(m, e) for _, m, e in CASES], ids=[c[0] for c in CASES]
)
def test_each_forbidden_setting_fails(mutate: Mutation, expected: str) -> None:
    project = _valid()
    mutate(project)
    findings = _findings(project)
    assert any(expected in f for f in findings), findings


def test_the_stacks_own_images_may_build_in_the_hosts_network() -> None:
    """The Spark's session builds (cutover.md, the owner's decision D4): host network for a listed
    service, and for nothing else on it."""
    project = _valid()
    _svc("ingester", build={"context": ".", "network": "host"})(project)
    assert _findings(project) == []


def test_the_build_list_is_the_stacks_image_list() -> None:
    """policy.json's build_network_host names exactly the images build.sh builds (images.sh)."""
    images = (lint.ROOT / "deploy" / "compose" / "stack" / "images.sh").read_text(encoding="utf-8")
    listed = re.search(r"^stack_images=\(([^)]*)\)$", images, re.M)
    assert listed is not None
    assert sorted(POLICY["build_network_host"]) == sorted(listed.group(1).split())


def test_pair_rule_holds_even_if_the_matrix_is_widened() -> None:
    """The ingester never shares a network with LLM serving, even after a matrix edit allows it."""
    policy = copy.deepcopy(POLICY)
    policy["networks"]["llm"]["roles"].append("ingester")
    project = _valid()
    _join("ingester", "llm")(project)
    findings = _findings(project, policy)
    assert findings == ["network llm: ['ingester'] share it with ['llm-serving']"]


def test_pipeline_never_meets_the_agent_side_even_if_the_matrix_is_widened() -> None:
    """The parser of untrusted filings never shares a network with LLM serving or the agent side,
    even after a matrix edit allows it (data-plane.md, decision 5)."""
    policy = copy.deepcopy(POLICY)
    policy["networks"]["llm"]["roles"].append("pipeline")
    project = _valid()
    _join("pipeline", "llm")(project)
    findings = _findings(project, policy)
    assert findings == ["network llm: ['pipeline'] share it with ['llm-serving']"]


def test_only_traefik_shares_a_network_with_keycloak_even_if_the_matrix_is_widened() -> None:
    """Traefik is the only way to Keycloak: no other role may meet it, even after a matrix edit."""
    policy = copy.deepcopy(POLICY)
    policy["networks"]["auth-front"]["roles"].append("ui-api")
    project = _valid()
    project["services"]["ui"] = _service("ui-api", "auth-front")
    findings = _findings(project, policy)
    assert findings == ["network auth-front: ['keycloak'] share it with ['ui-api']"]


@pytest.mark.parametrize(
    ("image", "ok"),
    [
        (TRAEFIK, True),
        ("traefik:v3.8.0@sha256:" + "1" * 64, True),
        ("traefik@sha256:" + "2" * 64, True),
        ("traefik:v3.7.17", False),  # a tag alone can move
        ("traefik", False),
        ("evil/traefik:v3@sha256:" + "3" * 64, False),
        ("traefikx:v3@sha256:" + "4" * 64, False),
    ],
)
def test_a_repository_binding_needs_that_repository_and_a_digest(image: str, ok: bool) -> None:
    project = _valid()
    project["services"]["traefik"]["image"] = image
    assert (_findings(project) == []) is ok, image


def test_an_exact_binding_needs_that_exact_image() -> None:
    bound = "aetherspark/egress-proxy:local"
    assert lint.image_matches(bound, bound)
    assert not lint.image_matches("aetherspark/egress-proxy:other", bound)


def test_role_with_a_way_out_needs_an_image_binding() -> None:
    """A role on a non-internal network that policy.json binds no image to is refused."""
    policy = copy.deepcopy(POLICY)
    del policy["role_images"]["traefik"]
    assert _findings(_valid(), policy) == [
        "service traefik: role traefik joins ingress, which has a way out;"
        " policy.json binds no image to the role"
    ]


def test_ordinary_mounts_pass() -> None:
    forbidden = POLICY["host_paths_forbidden"]
    for source in ("/etc/localtime", "/srv/data", "/variable", "/runner", "./conf", "C:\\src\\x"):
        assert lint.host_path_hit(source, forbidden) is None, source


def test_environment_as_list() -> None:
    project = _valid()
    env = POLICY["phone_home"]["traefik"]
    project["services"]["traefik"]["environment"] = [f"{k}={v}" for k, v in env.items()]
    assert _findings(project) == []


# --- L2 ------------------------------------------------------------------------------------------

TABLE = """\
## Literal allowlists
| List | Host | Reason |
|---|---|---|
| runtime-ingester | `www.sec.gov` | filings |
| runtime-price-job | `prices.example` | prices |
| runtime-price-job | bulk host, *to confirm* | bulk prices |
| ops | `github.com`; release host, *to confirm* | releases |
| ops | `pypi.org`, `files.pythonhosted.org` | packages |

## Builds
"""
FILES = {
    "runtime-ingester": {"www.sec.gov"},
    "runtime-price-job": {"prices.example"},
    "ops": {"github.com", "pypi.org", "files.pythonhosted.org"},
}


def test_l2_table_and_files_agree() -> None:
    assert lint.lint_allowlists(TABLE, FILES) == []


def test_l2_host_added_to_a_file_fails() -> None:
    files = {**FILES, "runtime-ingester": {"www.sec.gov", "example.com"}}
    assert lint.lint_allowlists(TABLE, files) == [
        "runtime-ingester allowlist: example.com is in the file but not in the design note"
    ]


def test_l2_a_host_in_the_other_clients_list_fails() -> None:
    # The price job's host in the ingester's file: each list is compared on its own
    files = {**FILES, "runtime-ingester": {"www.sec.gov", "prices.example"}}
    assert lint.lint_allowlists(TABLE, files) == [
        "runtime-ingester allowlist: prices.example is in the file but not in the design note"
    ]


def test_l2_the_old_single_runtime_list_is_malformed() -> None:
    table = TABLE.replace("| runtime-ingester |", "| runtime |")
    assert any("malformed" in f for f in lint.lint_allowlists(table, FILES))


def test_l2_host_dropped_from_a_file_fails() -> None:
    files = {**FILES, "ops": {"github.com", "pypi.org"}}
    assert lint.lint_allowlists(TABLE, files) == [
        "ops allowlist: files.pythonhosted.org is in the design note but not in the file"
    ]


def test_l2_malformed_row_fails() -> None:
    merged = TABLE.replace("| releases |\n| ops |", "| releases || ops |")
    findings = lint.lint_allowlists(merged, FILES)
    assert any("malformed" in f for f in findings), findings


def test_l2_missing_section_fails() -> None:
    assert lint.lint_allowlists("# nothing here\n", FILES)[0].startswith("design note: section")


def test_l2_comments_and_blank_lines_are_ignored() -> None:
    assert lint.file_allowlist(["# note", "", "  www.sec.gov  "]) == {"www.sec.gov"}


def test_l2_real_files_match_the_design_note() -> None:
    files = {
        p: lint.file_allowlist(f.read_text(encoding="utf-8").splitlines())
        for p, f in lint.ALLOWLISTS.items()
    }
    assert lint.lint_allowlists(lint.DESIGN.read_text(encoding="utf-8"), files) == []


# --- L2: the runtime proxy's clients --------------------------------------------------------------

RUNTIME_CONF = lint.RUNTIME_CONF.read_text(encoding="utf-8")
EGRESS_COMPOSE = lint.EGRESS_COMPOSE.read_text(encoding="utf-8")
COMMON = lint.SQUID_COMMON.read_text(encoding="utf-8")
PRICE_SNI = 'acl price_job_sni ssl::server_name --client-requested "/etc/squid/price-job.allowlist"'


def _clients(
    conf: str = RUNTIME_CONF, compose: str = EGRESS_COMPOSE, common: str = COMMON
) -> list[str]:
    findings: list[str] = lint.lint_runtime_clients(conf, compose, POLICY, common)
    return findings


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        # Squid merges an ACL named twice: a /24 before the /32 makes the whole network the ingester
        (
            "acl ingester src 172.30.10.10/32",
            "acl ingester src 172.30.10.0/24\nacl ingester src 172.30.10.10/32",
            "acl ingester (src 172.30.10.0/24; src 172.30.10.10/32) is not one client's",
        ),
        # A host beside the list file, or a list ACL named twice
        (
            'acl ingester_host dstdomain -n "/etc/squid/ingester.allowlist"',
            'acl ingester_host dstdomain -n api.other.example "/etc/squid/ingester.allowlist"',
            "ingester's CONNECT hosts are not",
        ),
        (
            PRICE_SNI,
            PRICE_SNI + "\nacl price_job_sni ssl::server_name --client-requested www.sec.gov",
            "price_job's TLS names are not",
        ),
        # The checks every tunnel needs, widened in the proxy's own file
        (
            "include /etc/squid/common.conf",
            "include /etc/squid/common.conf\nacl tunnel all-of all",
            "acl tunnel must be exactly",
        ),
        ("include /etc/squid/common.conf\n", "", "is missing"),
    ],
)
def test_l2_runtime_clients_refuse_merged_or_widened_acls(
    old: str, new: str, expected: str
) -> None:
    assert old in RUNTIME_CONF, old
    findings = _clients(RUNTIME_CONF.replace(old, new))
    assert any(expected in f for f in findings), findings


@pytest.mark.parametrize(
    ("added", "expected"),
    [
        # The include comes before the clients' rules, so a rule there would win
        ("http_access allow tunnel", "'http_access allow tunnel': only runtime.conf"),
        ("ssl_bump splice all", "'ssl_bump splice all': only runtime.conf"),
        ("acl ingester src 172.30.10.0/24", "acl ingester src: clients only in runtime.conf"),
    ],
)
def test_l2_the_common_file_holds_no_client_or_rule(added: str, expected: str) -> None:
    findings = _clients(common=COMMON + added + "\n")
    assert any(expected in f for f in findings), findings


def test_l2_the_real_common_file_is_read() -> None:
    # Without it the tunnel ACL is not defined at all: the check is not vacuous
    assert any("acl tunnel must be exactly" in f for f in _clients(common=""))


@pytest.mark.parametrize(
    ("ipam", "expected"),
    [
        ({"subnet": "172.30.10.0/24", "ip_range": "172.30.10.0/25"}, "outside the range"),
        ({"subnet": "172.30.10.0/24"}, "need one ipam config"),
        ({"subnet": "172.30.11.0/24", "ip_range": "172.30.11.128/25"}, "must be in 172.30.11.0/24"),
    ],
)
def test_l1_fixed_addresses_are_never_handed_out(ipam: dict[str, str], expected: str) -> None:
    project = _valid()
    project["networks"]["egress-runtime"]["ipam"] = {"config": [ipam]}
    findings = _findings(project)
    assert any(expected in f for f in findings), findings


def test_the_stack_tests_price_list_holds_only_test_names() -> None:
    # tests/stack/price-job-test.allowlist replaces the real list in the stack test only: a name
    # outside the reserved .test name could reach a real host
    listed = lint.ROOT / "tests" / "stack" / "price-job-test.allowlist"
    names = lint.file_allowlist(listed.read_text(encoding="utf-8").splitlines())
    assert names and all(n.endswith(".test") for n in names), names


def test_l2_the_real_runtime_clients_match_policy() -> None:
    assert _clients() == []


def test_l2_the_real_price_job_list_holds_no_host_yet() -> None:
    # The provider's host goes on only after the owner's observe run (prices.md, decision 9)
    text = lint.ALLOWLISTS["runtime-price-job"].read_text(encoding="utf-8")
    assert lint.file_allowlist(text.splitlines()) == set()


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        # A whole subnet as a client: every container on the network would reach the SEC
        ("src 172.30.10.10/32", "src 172.30.10.0/24", "(src 172.30.10.0/24) is not one client"),
        ("src 172.30.10.11/32", "src 172.30.10.12/32", "(src 172.30.10.12/32) is not one client"),
        # The lists swapped: the ingester would reach the provider, the price job the SEC
        (
            "allow ingester tunnel ingester_host",
            "allow ingester tunnel price_job_host",
            "ingester's CONNECT hosts are not /etc/squid/ingester.allowlist",
        ),
        (
            "splice price_job price_job_sni",
            "splice price_job ingester_sni",
            "price_job's TLS names are not /etc/squid/price-job.allowlist",
        ),
        # The TLS name checked against a list other than the CONNECT's
        (
            'ingester_sni ssl::server_name --client-requested "/etc/squid/ingester.allowlist"',
            'ingester_sni ssl::server_name --client-requested "/etc/squid/price-job.allowlist"',
            "ingester's TLS names are not",
        ),
        # A splice of any name for a client, or an allow without the common tunnel rules
        ("splice ingester ingester_sni", "splice ingester all", "ingester's TLS names are not"),
        (
            "allow price_job tunnel price_job_host",
            "allow price_job price_job_host",
            "price_job needs one",
        ),
        # A rule for every client at once
        (
            "http_access deny all",
            "http_access allow tunnel\nhttp_access deny all",
            "names no client",
        ),
    ],
)
def test_l2_runtime_clients_refuse(old: str, new: str, expected: str) -> None:
    assert old in RUNTIME_CONF, old
    findings = _clients(RUNTIME_CONF.replace(old, new))
    assert any(expected in f for f in findings), findings


def test_l2_a_client_without_an_acl_fails() -> None:
    conf = RUNTIME_CONF.replace("acl price_job src 172.30.10.11/32\n", "")
    assert any("role price-job (172.30.10.11) has no src acl" in f for f in _clients(conf))


def test_l2_a_list_mounted_under_the_other_clients_name_fails() -> None:
    swapped = EGRESS_COMPOSE.replace(
        "./runtime-price-job.allowlist:/etc/squid/price-job.allowlist",
        "./runtime-price-job.allowlist:/etc/squid/ingester.allowlist",
    )
    assert swapped != EGRESS_COMPOSE
    findings = _clients(compose=swapped)
    assert "compose.yaml: runtime-price-job.allowlist is mounted as ingester.allowlist" in findings
    assert "compose.yaml: the list of price-job is not mounted" in findings


# --- L2: the shared rules mounted from the checkout (release v0.2.9) ------------------------------


def test_l2_both_proxies_mount_the_shared_rules() -> None:
    assert lint.lint_common_mounts(EGRESS_COMPOSE) == []


@pytest.mark.parametrize("service", lint.PROXY_SERVICES)
def test_l2_a_proxy_without_the_shared_rules_mounted_fails(service: str) -> None:
    # Without it an older image's copy is read: v0.2.8's lacks `tunnel`, and the ops proxy that the
    # Spark's build.sh starts before it can rebuild the image stops at start
    services, networks = EGRESS_COMPOSE.split("\nnetworks:\n", 1)
    head, block = services.split(f"\n  {service}:\n", 1)
    block = block.replace(f"      - {lint.COMMON_MOUNT}\n", "", 1)
    compose = f"{head}\n  {service}:\n{block}\nnetworks:\n{networks}"
    assert compose != EGRESS_COMPOSE
    assert lint.lint_common_mounts(compose) == [
        f"compose.yaml: {service} does not mount {lint.COMMON_MOUNT}"
    ]


def test_l2_the_shared_rules_mounted_writable_fail() -> None:
    compose = EGRESS_COMPOSE.replace(lint.COMMON_MOUNT, lint.COMMON_MOUNT.removesuffix(":ro"))
    assert len(lint.lint_common_mounts(compose)) == 2


def test_l2_the_mount_under_a_network_of_the_same_name_does_not_count() -> None:
    # The top-level networks share the proxies' names; only the services' blocks count
    services, networks = EGRESS_COMPOSE.split("\nnetworks:\n", 1)
    no_runtime = services.replace(f"      - {lint.COMMON_MOUNT}\n", "", 1)
    mount_line = f"      - {lint.COMMON_MOUNT}"
    networks = networks.replace("    internal: true", "    internal: true\n" + mount_line, 1)
    findings = lint.lint_common_mounts(no_runtime + "\nnetworks:\n" + networks)
    assert findings == [f"compose.yaml: egress-runtime does not mount {lint.COMMON_MOUNT}"]


# --- L1: fixed addresses on egress-runtime --------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "ok"),
    [
        ("172.30.10.10", True),
        ("172.30.10.11", False),  # the price job's: the ingester would reach the provider
        (None, False),  # Docker's choice: a client the proxy does not know
    ],
)
def test_l1_the_ingester_has_its_fixed_address(address: str | None, ok: bool) -> None:
    project = _valid()
    nets = project["services"]["ingester"]["networks"]
    nets["egress-runtime"] = {"ipv4_address": address} if address else {}
    findings = _findings(project)
    assert (findings == []) is ok, findings
    if not ok:
        assert any("on egress-runtime the address must be 172.30.10.10" in f for f in findings)


def test_l1_a_list_of_networks_has_no_address() -> None:
    project = _valid()
    nets = ["egress-runtime", "ingest", "auth-ingest", "obs-ingest"]
    project["services"]["ingester"]["networks"] = nets
    assert any("the address must be 172.30.10.10" in f for f in _findings(project))


def test_main_exit_codes(tmp_path: Path) -> None:
    """main() reads the real policy.json, which binds no Traefik image yet: Traefik is left out."""
    clean = tmp_path / "clean.json"
    project = _valid()
    del project["services"]["traefik"]
    clean.write_text(json.dumps(project), encoding="utf-8")
    dirty = tmp_path / "dirty.json"
    project["services"]["ingester"]["privileged"] = True
    dirty.write_text(json.dumps(project), encoding="utf-8")
    assert lint.main(["lint.py", "compose", str(clean)]) == 0
    assert lint.main(["lint.py", "compose", str(dirty)]) == 1
    assert lint.main(["lint.py", "compose", str(tmp_path / "missing.json")]) == 2
    assert lint.main(["lint.py"]) == 2


# The backup job's in-memory staging folder: the one exception to /run (backup-job.md)
RESTIC = "aetherspark/restic:local"


@pytest.mark.parametrize(
    ("role", "source", "ok"),
    [
        ("restic", "/run/user/1000/aetherspark/backup", True),
        ("restic", "/run/aetherspark/backup", True),
        ("restic", "/run/aetherspark", False),  # a folder above
        ("restic", "/run/user/1000/aetherspark/backup/ca", False),  # a folder below
        ("restic", "/run/user/1000/aetherspark/secrets", False),  # the secrets folder
        ("restic", "/run/aetherspark/../aetherspark/backup", False),  # not normalised
        ("ingester", "/run/aetherspark/backup", False),  # another role
    ],
)
def test_only_the_backup_job_mounts_only_its_staging_folder(
    role: str, source: str, ok: bool
) -> None:
    project = _valid()
    nets = ("backup",) if role == "restic" else ("ingest",)
    extra: dict[str, Any] = {"image": RESTIC} if role == "restic" else {}
    project["networks"]["backup"] = _net("backup")
    project["services"]["job"] = _service(
        role, *nets, volumes=[{"type": "bind", "source": source, "target": "/backup"}], **extra
    )
    findings = _findings(project)
    assert (findings == []) is ok, findings


# The raw SEC downloads' host folder: the ingester writes, the pipeline reads (data-plane.md, 9)
@pytest.mark.parametrize(
    ("service", "source", "read_only", "ok"),
    [
        ("ingester", "/mnt/e/aetherspark/raw", False, True),
        ("ingester", "/srv/raw", True, True),
        ("pipeline", "/srv/raw", True, True),
        ("pipeline", "/mnt/e/aetherspark/raw", False, False),  # the reader writable
        ("clickhouse", "/srv/raw", True, False),  # another role, even read-only
        ("ingester", "/mnt/e", False, False),  # a folder above
        ("ingester", "/srv", True, False),  # a folder above
        ("ingester", "/srv/raw/0000320193", False, False),  # a folder below
        ("ingester", "/srv/models/../raw", False, False),  # not normalised
        ("pipeline", "/srv/rawer", True, True),  # another folder that only starts alike
    ],
)
def test_only_the_ingester_writes_and_the_pipeline_reads_the_raw_folder(
    service: str, source: str, read_only: bool, ok: bool
) -> None:
    project = _valid()
    project["services"][service]["volumes"] = [
        {"type": "bind", "source": source, "target": "/raw", "read_only": read_only}
    ]
    findings = _findings(project)
    assert (findings == []) is ok, findings


@pytest.mark.parametrize(
    ("role", "source", "read_only", "ok"),
    [
        ("taxonomy-job", "/mnt/e/aetherspark/taxonomies", False, True),
        ("taxonomy-job", "/srv/taxonomies", False, True),
        ("pipeline", "/srv/taxonomies", True, True),
        ("pipeline", "/srv/taxonomies", False, False),  # the reader writable
        ("pull-job", "/srv/taxonomies", False, False),  # another ops job
        ("ingester", "/srv/taxonomies", True, False),  # another role, even read-only
        ("taxonomy-job", "/srv", False, False),  # a folder above
        ("taxonomy-job", "/srv/taxonomies/https", False, False),  # a folder below
    ],
)
def test_only_the_taxonomy_job_writes_and_the_pipeline_reads_the_taxonomy_store(
    role: str, source: str, read_only: bool, ok: bool
) -> None:
    project = _valid()
    network = "egress-ops" if role in ("taxonomy-job", "pull-job") else "ingest"
    project["services"]["probe"] = _service(
        role,
        network,
        volumes=[
            {"type": "bind", "source": source, "target": "/taxonomies", "read_only": read_only}
        ],
    )
    findings = _findings(project)
    assert (findings == []) is ok, findings
    if not ok:
        assert any("the taxonomy store" in f for f in findings), findings


@pytest.mark.parametrize(
    ("role", "source", "read_only", "ok"),
    [
        ("price-job", "/srv/prices", False, True),
        ("price-job", "/var/lib/aetherspark/prices", False, True),
        ("pipeline", "/srv/prices", True, True),
        ("pipeline", "/var/lib/aetherspark/prices", False, False),  # the reader writable
        ("ingester", "/srv/prices", True, False),  # another role, even read-only
        ("clickhouse", "/var/lib/aetherspark/prices", True, False),
        ("price-job", "/var/lib/aetherspark", False, False),  # a folder above
        ("price-job", "/srv/prices/20270104T050012Z-0a1b2c3d", False, False),  # a folder below
    ],
)
def test_only_the_price_job_writes_and_the_pipeline_reads_the_price_folder(
    role: str, source: str, read_only: bool, ok: bool
) -> None:
    project = _valid()
    network = "egress-runtime" if role == "price-job" else "ingest"
    project["services"]["probe"] = _service(
        role,
        network,
        volumes=[{"type": "bind", "source": source, "target": "/prices", "read_only": read_only}],
    )
    findings = _findings(project)
    assert (findings == []) is ok, findings
    if not ok:
        assert any("the price folder" in f or "reaches" in f for f in findings), findings


def test_the_price_job_has_no_place_on_auth_ingest() -> None:
    # prices.md, section 1: it calls no internal API, so it stays off Traefik's back channel
    project = _valid()
    project["networks"]["auth-ingest"] = _net("auth-ingest")
    project["services"]["probe"] = _service("price-job", "auth-ingest")
    assert any("auth-ingest" in f for f in _findings(project))


def test_the_raw_folder_is_never_behind_a_named_volume() -> None:
    project = _valid()
    project["volumes"]["raw"] = {"driver_opts": {"type": "none", "o": "bind", "device": "/srv/raw"}}
    project["services"]["ingester"]["volumes"] = [
        {"type": "volume", "source": "raw", "target": "/raw"}
    ]
    assert any("reaches the raw folder" in f for f in _findings(project))


def test_the_staging_exception_is_for_binds_only() -> None:
    project = _valid()
    project["networks"]["backup"] = _net("backup")
    project["volumes"] = {"staging": {"driver_opts": {"device": "/run/aetherspark"}}}
    project["services"]["job"] = _service("restic", "backup", image=RESTIC)
    assert any("reaches" in f for f in _findings(project))


def test_the_backup_role_runs_only_restics_image() -> None:
    project = _valid()
    project["networks"]["backup"] = _net("backup")
    project["services"]["job"] = _service("restic", "backup", image="alpine:3@sha256:" + "0" * 64)
    assert any("runs only aetherspark/restic:local" in f for f in _findings(project))
