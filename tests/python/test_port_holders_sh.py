"""tests/egress/port-holders.sh, the diagnostic that layer3.sh prints when its test stack does not
start (#252): Docker says only "address already in use" for a published host port, never what holds
it, and this has failed CI's egress test 7 times since 2026-12-15 on both architectures. The script
names every socket on each port with its process, and every running container that publishes host
ports; a stand-in `docker` answers `docker ps`. layer3.sh must ask it for exactly the host ports
that web-ingress publishes."""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tests" / "egress" / "port-holders.sh"
LAYER3 = ROOT / "tests" / "egress" / "layer3.sh"
COMPOSE = ROOT / "tests" / "egress" / "compose.layer3.yaml"
BASH = shutil.which("bash")
SS = shutil.which("ss")

on_linux = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="bash scripts run where layer 3 runs (Linux); CI runs these",
)
with_ss = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None or SS is None,
    reason="needs ss (iproute2), as on CI's runners",
)

# `docker ps --format ...` prints $PS_OUT, or fails with $PS_FAIL as its message
FAKE_DOCKER = """#!/bin/bash
[ "$1" = ps ] || { echo "unexpected: $*" >&2; exit 1; }
[ -n "${PS_FAIL:-}" ] && { echo "$PS_FAIL" >&2; exit 1; }
printf '%s' "$PS_OUT"
"""


def _run(tmp_path: Path, *ports: str, ps_out: str = "", ps_fail: str = "") -> tuple[int, str]:
    assert BASH is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    path = f"{bin_dir}:/usr/sbin:/usr/bin:/sbin:/bin"
    done = subprocess.run(  # noqa: S603 - the repository's script, with a stand-in docker
        [BASH, str(SCRIPT), *ports],
        env={"PATH": path, "PS_OUT": ps_out, "PS_FAIL": ps_fail},
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


def _section(out: str, port: int) -> str:
    """The lines printed for one port: from its heading to the next heading."""
    head = f"host TCP port {port}, every socket on it:"
    assert head in out, out
    rest = out.split(head, 1)[1]
    return re.split(r"\n {6}\S", rest, maxsplit=1)[0]


@with_ss
def test_names_the_process_that_holds_the_port(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        code, out = _run(tmp_path, str(port))
    assert code == 0, out
    section = _section(out, port)
    assert "LISTEN" in section, out
    assert f"pid={os.getpid()}," in section, out  # ss -p: users:(("python3",pid=N,fd=M))


@with_ss
def test_a_free_port_says_none(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    code, out = _run(tmp_path, str(port))
    assert code == 0, out
    assert _section(out, port).strip() == "none", out


@with_ss
def test_every_port_asked_gets_its_section(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        held = holder.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        code, out = _run(tmp_path, str(held), str(free))
    assert code == 0, out
    assert f"pid={os.getpid()}," in _section(out, held), out
    assert _section(out, free).strip() == "none", out


@on_linux
def test_lists_only_the_containers_that_publish_ports(tmp_path: Path) -> None:
    ps_out = (
        "aetherspark-egress-web-ingress-1  Up 2 seconds  0.0.0.0:8080->8080/tcp\n"
        "aetherspark-egress-client-plain-1  Up 3 seconds  \n"
        "leftover-1  Up 2 minutes  0.0.0.0:443->443/tcp, [::]:443->443/tcp\n"
    )
    code, out = _run(tmp_path, "443", ps_out=ps_out)
    assert code == 0, out
    containers = out.split("running containers that publish host ports:", 1)[1]
    assert "web-ingress-1" in containers, out
    assert "leftover-1" in containers, out
    assert "0.0.0.0:443->443/tcp" in containers, out
    assert "client-plain-1" not in containers, out


@on_linux
def test_no_container_with_ports_says_none(tmp_path: Path) -> None:
    code, out = _run(tmp_path, "443", ps_out="aetherspark-egress-client-plain-1  Up 3 seconds  \n")
    assert code == 0, out
    assert out.split("running containers that publish host ports:", 1)[1].strip() == "none", out


@on_linux
def test_a_failing_docker_is_reported_and_the_script_still_exits_0(tmp_path: Path) -> None:
    code, out = _run(tmp_path, "443", ps_fail="Cannot connect to the Docker daemon")
    assert code == 0, out
    assert "(docker ps failed: Cannot connect to the Docker daemon)" in out, out


@on_linux
def test_no_port_is_a_usage_error(tmp_path: Path) -> None:
    code, out = _run(tmp_path)
    assert code == 2, out
    assert "usage: port-holders.sh PORT..." in out, out


def test_layer3_asks_for_web_ingress_host_ports_when_the_stack_does_not_start() -> None:
    compose = COMPOSE.read_text(encoding="utf-8")
    service = compose.split("\n  web-ingress:\n", 1)[1].split("\n\n", 1)[0]
    ports_line = re.search(r"^ {4}ports: \[(.*)\]$", service, re.MULTILINE)
    assert ports_line, service
    published = [p.strip().strip('"').split(":")[0] for p in ports_line.group(1).split(",")]
    assert published == ["443", "8080"], published

    script = LAYER3.read_text(encoding="utf-8")
    start = script.index("out=$(dc up -d --build --wait egress-runtime")
    block = script[start : script.index("\n}\n", start)]
    assert "web-ingress 2>&1) || {" in block, block
    call = re.search(r"^ {4}bash tests/egress/port-holders\.sh ((?:\d+ ?)+)$", block, re.MULTILINE)
    assert call, block
    assert call.group(1).split() == published, call.group(0)
    assert block.index("port-holders.sh") < block.index('echo "stack did not start"'), block
