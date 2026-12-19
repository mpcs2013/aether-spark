"""tools/pin_check.py, offline: which pins it reads from a Dockerfile, how it reads the
distributions' indexes, that a pin offered on one architecture only fails the check (#223:
busybox 1.37.0-r35 on Alpine's x86_64 mirror, aarch64 still at r32), how it orders versions for a
floor (ADR-0005 amendment 5; #232: krb5-libs 1.22.5-r0 on x86_64, 1.22.4-r0 on aarch64), and that
every tracked Dockerfile asks for floors. Every fetch is a stand-in."""

from __future__ import annotations

import gzip
import importlib.util
import io
import sys
import tarfile
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "pin_check.py"


def _tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("pin_check", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["pin_check"] = module
    spec.loader.exec_module(module)
    return module


tool = _tool()

MULTI_STAGE = """\
# syntax=docker/dockerfile:1
ARG GO_IMAGE=golang:1.27.5-alpine3.24@sha256:73cc
ARG SHARED_VERSION=9.9-r1
FROM ${GO_IMAGE} AS build
ARG RAISE="golang.org/x/net@v0.64.0 golang.org/x/text@v0.39.0"
ARG GIT_VERSION=2.52.0-r0
RUN go build -ldflags "-s -w -X=example.org/version.Version=${GIT_VERSION}" ./...
RUN apk add --no-cache "git=${GIT_VERSION}"

FROM build AS test
ARG SHARED_VERSION
RUN apk add --no-cache \\
    # the shared one, from the global default
    "shared=${SHARED_VERSION}" \\
    "literal=1.0-r3"

FROM alpine:3.24.4@sha256:f59a
ARG ZLIB_VERSION=1.4-r0
ARG KRB5_FLOOR=1.22.4-r0
RUN echo "zlib=${ZLIB_VERSION}" > /note
RUN apk add --no-cache "zlib=${ZLIB_VERSION}" "krb5-libs>=${KRB5_FLOOR}"

FROM mcr.microsoft.com/dotnet/sdk:10.0.405-noble@sha256:aff8
ARG LOGIN_VERSION=1:4.13+dfsg1-4ubuntu3.4
ARG SUDO_FLOOR=1.9.15p5-3ubuntu5.24.04.5
RUN apt-get update && apt-get install -y "login=${LOGIN_VERSION}"
RUN set -- "sudo>=${SUDO_FLOOR}"; apt-get install -y sudo; \\
    have="$(dpkg-query -W -f='${Version}' sudo)"; \\
    for f in "$@"; do dpkg --compare-versions "$have" ge "${f#*>=}"; done

FROM ubuntu:24.04@sha256:fe81
RUN apt-get install -y "socat=1.8.0.0-4ubuntu0.1"

FROM clickhouse/clickhouse-server:26.8.51.4-alpine@sha256:cd0a
RUN apk add --no-cache "libssl3=3.5.10-r0"

FROM scratch AS bin
COPY --from=build /out /out
"""


def test_pins_come_from_installs_with_each_stage_s_values_and_base() -> None:
    pins = tool.pins_in("Dockerfile", MULTI_STAGE)
    got = [(p.distro, p.release, p.name, p.op, p.version) for p in pins]
    assert got == [
        ("alpine", "v3.24", "git", "=", "2.52.0-r0"),
        ("alpine", "v3.24", "shared", "=", "9.9-r1"),
        ("alpine", "v3.24", "literal", "=", "1.0-r3"),
        ("alpine", "v3.24", "zlib", "=", "1.4-r0"),
        ("alpine", "v3.24", "krb5-libs", ">=", "1.22.4-r0"),
        ("ubuntu", "noble", "login", "=", "1:4.13+dfsg1-4ubuntu3.4"),
        ("ubuntu", "noble", "sudo", ">=", "1.9.15p5-3ubuntu5.24.04.5"),
        ("ubuntu", "noble", "socat", "=", "1.8.0.0-4ubuntu0.1"),
        ("alpine", "v3.24", "libssl3", "=", "3.5.10-r0"),
    ]
    assert {p.file for p in pins} == {"Dockerfile"}
    assert [p.name for p in pins if p.floor] == ["krb5-libs", "sudo"]


def test_an_apt_floor_without_its_dpkg_check_is_refused() -> None:
    text = 'FROM ubuntu:24.04\nRUN apt-get install -y "sudo>=1.9.15p5-3ubuntu5.24.04.5"\n'
    with pytest.raises(tool.PinError, match="dpkg --compare-versions"):
        tool.pins_in("Dockerfile", text)
    # apk installs "at least" itself
    assert tool.pins_in("Dockerfile", 'FROM alpine:3.24.4\nRUN apk add "zlib>=1.4-r0"\n')


@pytest.mark.parametrize(
    ("distro", "a", "b", "sign"),
    [
        ("alpine", "1.22.5-r0", "1.22.4-r0", 1),
        ("alpine", "1.22.4-r0", "1.22.4-r0", 0),
        ("alpine", "1.37.0-r32", "1.37.0-r35", -1),
        ("alpine", "1.37.0-r100", "1.37.0-r35", 1),
        ("alpine", "3.5.10-r0", "3.5.9-r1", 1),
        ("alpine", "2.13.9-r5", "2.13.10-r0", -1),
        ("alpine", "1.4", "1.4-r0", 0),
        ("alpine", "1.4.1-r0", "1.4-r9", 1),
        ("alpine", "2026f-r0", "2026e-r3", 1),
        ("alpine", "2026a-r0", "2026-r0", 1),
        ("alpine", "1.0_rc1-r0", "1.0-r0", -1),
        ("alpine", "1.0_p1-r0", "1.0-r0", 1),
        ("alpine", "1.0_alpha2", "1.0_beta1", -1),
        ("ubuntu", "1.9.15p5-3ubuntu5.24.04.5", "1.9.15p5-3ubuntu5.24.04.4", 1),
        ("ubuntu", "1:4.13+dfsg1-4ubuntu3.4", "1:4.13+dfsg1-4ubuntu3.2", 1),
        ("ubuntu", "1:2.43.0-1ubuntu7.5", "2.99-1", 1),
        ("ubuntu", "3.0.13-0ubuntu3.18", "3.0.13-0ubuntu3.9", 1),
        ("ubuntu", "2.39-0ubuntu8.13", "2.39-0ubuntu8.13", 0),
        ("ubuntu", "20261130ubuntu0.24.04.1", "20240203", 1),
        ("ubuntu", "2.8.4ubuntu0.1", "2.8.3", 1),
        ("ubuntu", "1.0~rc1-1", "1.0-1", -1),
        ("ubuntu", "1.0-1", "1.0", 1),
        ("ubuntu", "1.0a-1", "1.0-1", 1),
        ("ubuntu", "1.0+b1", "1.0", 1),
    ],
)
def test_versions_are_ordered_as_apk_and_dpkg_order_them(
    distro: str, a: str, b: str, sign: int
) -> None:
    result = tool.compare(distro, a, b)
    assert (result > 0) - (result < 0) == sign
    back = tool.compare(distro, b, a)
    assert (back > 0) - (back < 0) == -sign


def test_a_version_apk_cannot_read_is_refused() -> None:
    with pytest.raises(tool.PinError, match="Alpine version"):
        tool.compare("alpine", "1.0-beta", "1.0")


@pytest.mark.parametrize(
    ("image", "base"),
    [
        ("alpine:3.24.4@sha256:f59a", ("alpine", "v3.24")),
        ("docker.io/library/alpine:3.25.0", ("alpine", "v3.25")),
        ("python:3.12.16-alpine3.24@sha256:c5ba", ("alpine", "v3.24")),
        ("postgres:18.7-alpine3.24", ("alpine", "v3.24")),
        ("mcr.microsoft.com/dotnet/aspnet:10.0.16-alpine3.24", ("alpine", "v3.24")),
        ("ubuntu:24.04@sha256:fe81", ("ubuntu", "noble")),
        ("mcr.microsoft.com/dotnet/runtime-deps:10.0-noble@sha256:2994", ("ubuntu", "noble")),
        ("clickhouse/clickhouse-server:26.8.51.4-alpine@sha256:cd0a", ("alpine", "v3.24")),
        ("localhost:5000/alpine-ish:1.0", None),
        ("quay.io/keycloak/keycloak:26.8.2", None),
        ("scratch", None),
    ],
)
def test_the_base_s_distribution_comes_from_its_tag(image: str, base: object) -> None:
    assert tool.base_of(image) == base


def test_a_pin_on_an_unknown_base_is_refused_by_name() -> None:
    text = 'FROM quay.io/keycloak/keycloak:26.8.2\nRUN microdnf install -y x && apk add "x=1"\n'
    with pytest.raises(tool.PinError, match="UNTAGGED_BASES"):
        tool.pins_in("kc/Dockerfile", text)
    assert tool.pins_in("kc/Dockerfile", "FROM quay.io/keycloak/keycloak:26.8.2\nRUN ls\n") == []


def test_a_pin_whose_arg_has_no_value_in_its_stage_is_refused() -> None:
    text = 'ARG V=1-r0\nFROM alpine:3.24.4\nRUN apk add "x=${V}"\n'
    with pytest.raises(tool.PinError, match=r"\$\{V\} has no value"):
        tool.pins_in("Dockerfile", text)


def test_every_tracked_dockerfile_reads_and_names_its_distribution() -> None:
    files = tool.tracked_dockerfiles()
    assert files
    pins = [pin for path in files for pin in tool.pins_in(path.name, path.read_text("utf-8"))]
    assert pins
    for pin in pins:
        assert pin.distro in tool.ARCHES, pin
        assert "$" not in pin.version, pin
        # ADR-0005 amendment 5: a distribution's package is asked for as a floor, never exactly
        assert pin.floor, f"{pin.file}: {pin.name}={pin.version} is exact; use {pin.name}>="
        tool.compare(pin.distro, pin.version, pin.version)
    pinned = {(p.distro, p.name) for p in pins}
    for wanted in (
        ("alpine", "krb5-libs"),
        ("alpine", "libxml2"),
        ("alpine", "libssl3"),
        ("ubuntu", "login"),
        ("ubuntu", "squid-openssl"),
    ):
        assert wanted in pinned, wanted


def _apkindex(packages: list[tuple[str, str]]) -> bytes:
    """An APKINDEX.tar.gz as Alpine ships it: a gzip stream with the signature's tar part (no end
    blocks), then a second gzip stream with the index's tar."""
    sign = io.BytesIO()
    with tarfile.open(fileobj=sign, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        data = b"signature"
        info = tarfile.TarInfo(".SIGN.RSA.alpine-devel.rsa.pub")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    sign_part = sign.getvalue()[: 512 + 512]
    index = io.BytesIO()
    with tarfile.open(fileobj=index, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, body in (
            ("DESCRIPTION", b"v3.24.4\n"),
            (
                "APKINDEX",
                "".join(f"C:Q1x=\nP:{n}\nV:{v}\nA:x86_64\n\n" for n, v in packages).encode(),
            ),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
    return gzip.compress(sign_part) + gzip.compress(index.getvalue())


def _packages_gz(packages: list[tuple[str, str]]) -> bytes:
    text = "".join(
        f"Package: {n}\nArchitecture: amd64\nVersion: {v}\nPriority: optional\n\n"
        for n, v in packages
    )
    return gzip.compress(text.encode())


def test_the_indexes_are_read_as_apk_and_apt_read_them() -> None:
    assert tool.alpine_packages(_apkindex([("busybox", "1.37.0-r35"), ("zlib", "1.4-r0")])) == {
        ("busybox", "1.37.0-r35"),
        ("zlib", "1.4-r0"),
    }
    assert tool.ubuntu_packages(_packages_gz([("login", "1:4.13+dfsg1-4ubuntu3.4")])) == {
        ("login", "1:4.13+dfsg1-4ubuntu3.4")
    }
    with pytest.raises(tool.PinError):
        tool.alpine_packages(b"not an index")


class StandIn:
    """The mirrors: one index per address; every fetch recorded."""

    def __init__(self, indexes: dict[str, bytes]) -> None:
        self.indexes = indexes
        self.fetched: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.fetched.append(url)
        if url not in self.indexes:
            raise OSError(f"404 {url}")
        return self.indexes[url]


def _alpine(arch: str, repo: str = "main") -> str:
    return str(tool.ALPINE_INDEX.format(release="v3.24", repo=repo, arch=arch))


def _ubuntu(arch: str, pocket: str, component: str = "main") -> str:
    return str(
        tool.UBUNTU_INDEX.format(
            mirror=tool.UBUNTU_MIRRORS[arch],
            release="noble",
            pocket=pocket,
            component=component,
            arch=arch,
        )
    )


def _mirrors(x86: list[tuple[str, str]], arm: list[tuple[str, str]]) -> dict[str, bytes]:
    indexes = {
        _alpine("x86_64"): _apkindex(x86),
        _alpine("aarch64"): _apkindex(arm),
        _alpine("x86_64", "community"): _apkindex([]),
        _alpine("aarch64", "community"): _apkindex([]),
    }
    for arch in ("amd64", "arm64"):
        for pocket in tool.UBUNTU_POCKETS:
            for component in tool.UBUNTU_COMPONENTS:
                indexes[_ubuntu(arch, pocket, component)] = _packages_gz([])
        indexes[_ubuntu(arch, "-security")] = _packages_gz([("sudo", "1.9.15p5-3ubuntu5.24.04.5")])
    return indexes


def _dockerfile(tmp_path: Path, text: str) -> str:
    path = tmp_path / "Dockerfile"
    path.write_text(text, encoding="utf-8")
    return str(path)


BUSYBOX = (
    'FROM alpine:3.24.4\nARG BUSYBOX_VERSION=1.37.0-r35\nRUN apk add "busybox=${BUSYBOX_VERSION}"\n'
)


def test_a_pin_on_x86_64_only_fails_and_names_aarch64(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mirrors = StandIn(_mirrors(x86=[("busybox", "1.37.0-r35")], arm=[("busybox", "1.37.0-r32")]))
    assert tool.main([_dockerfile(tmp_path, BUSYBOX)], fetch=mirrors) == 1
    out = capsys.readouterr().out
    assert "MISSING  alpine v3.24  busybox=1.37.0-r35  on aarch64  (" in out
    assert "1 pins checked on amd64 and arm64: 1 missing" in out
    # community was asked too, on aarch64 only: main had the pin on x86_64
    assert _alpine("aarch64", "community") in mirrors.fetched
    assert _alpine("x86_64", "community") not in mirrors.fetched


def test_pins_offered_on_both_pass_and_each_index_is_fetched_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    both = [("busybox", "1.37.0-r35"), ("zlib", "1.4-r0")]
    mirrors = StandIn(_mirrors(x86=both, arm=both))
    text = BUSYBOX + 'RUN apk add "zlib=1.4-r0"\nFROM alpine:3.24.4\nRUN apk add "zlib=1.4-r0"\n'
    assert tool.main([_dockerfile(tmp_path, text)], fetch=mirrors) == 0
    out = capsys.readouterr().out
    assert "ok       alpine v3.24  zlib=1.4-r0  (1 file)" in out
    assert "2 pins checked on amd64 and arm64: 0 missing" in out
    assert sorted(mirrors.fetched) == sorted([_alpine("x86_64"), _alpine("aarch64")])


def test_ubuntu_reads_main_s_pockets_before_universe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mirrors = StandIn(_mirrors(x86=[], arm=[]))
    text = 'FROM ubuntu:24.04\nRUN apt-get install -y "sudo=1.9.15p5-3ubuntu5.24.04.5"\n'
    assert tool.main([_dockerfile(tmp_path, text)], fetch=mirrors) == 0
    assert not [url for url in mirrors.fetched if "/universe/" in url]
    assert _ubuntu("arm64", "-security").startswith("https://ports.ubuntu.com/ubuntu-ports/")

    gone = 'FROM ubuntu:24.04\nRUN apt-get install -y "sudo=1.9.15p5-3ubuntu5.24.04.4"\n'
    mirrors.fetched.clear()
    assert tool.main([_dockerfile(tmp_path, gone)], fetch=mirrors) == 1
    assert "sudo=1.9.15p5-3ubuntu5.24.04.4  on amd64, arm64" in capsys.readouterr().out
    assert len([url for url in mirrors.fetched if "/universe/" in url]) == 6


KRB5 = 'FROM alpine:3.24.4\nARG KRB5_FLOOR={floor}\nRUN apk add "krb5-libs>=${{KRB5_FLOOR}}"\n'


def test_a_floor_passes_while_both_mirrors_offer_a_release_at_or_above_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # #232: no exact version built on both; the floor does, and the line says what each installs
    mirrors = StandIn(_mirrors(x86=[("krb5-libs", "1.22.5-r0")], arm=[("krb5-libs", "1.22.4-r0")]))
    path = _dockerfile(tmp_path, KRB5.format(floor="1.22.4-r0"))
    assert tool.main([path], fetch=mirrors) == 0
    out = capsys.readouterr().out
    assert (
        "ok       alpine v3.24  krb5-libs>=1.22.4-r0  installs x86_64 1.22.5-r0, "
        "aarch64 1.22.4-r0  (1 file)"
    ) in out
    assert "1 pins checked on amd64 and arm64: 0 missing" in out
    assert not [url for url in mirrors.fetched if "/community/" in url]


def test_a_floor_above_one_mirror_s_newest_fails_and_names_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mirrors = StandIn(_mirrors(x86=[("krb5-libs", "1.22.5-r0")], arm=[("krb5-libs", "1.22.4-r0")]))
    assert tool.main([_dockerfile(tmp_path, KRB5.format(floor="1.22.5-r0"))], fetch=mirrors) == 1
    out = capsys.readouterr().out
    assert "MISSING  alpine v3.24  krb5-libs>=1.22.5-r0  on aarch64 (newest 1.22.4-r0)  (" in out

    # a package neither repository has: both architectures named, community asked on each
    mirrors.fetched.clear()
    gone = 'FROM alpine:3.24.4\nRUN apk add "nothing>=1-r0"\n'
    assert tool.main([_dockerfile(tmp_path, gone)], fetch=mirrors) == 1
    assert "on x86_64 (none), aarch64 (none)" in capsys.readouterr().out
    assert _alpine("aarch64", "community") in mirrors.fetched


def test_an_ubuntu_floor_takes_the_newest_of_main_s_pockets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    indexes = _mirrors(x86=[], arm=[])
    for arch in ("amd64", "arm64"):
        indexes[_ubuntu(arch, "")] = _packages_gz([("sudo", "1.9.15p5-3ubuntu5")])
    mirrors = StandIn(indexes)
    text = (
        "FROM ubuntu:24.04\n"
        'RUN set -- "sudo>=1.9.15p5-3ubuntu5.24.04.4"; apt-get install -y sudo; '
        'dpkg --compare-versions "$(dpkg-query -W -f=\'${Version}\' sudo)" ge "${1#*>=}"\n'
    )
    assert tool.main([_dockerfile(tmp_path, text)], fetch=mirrors) == 0
    out = capsys.readouterr().out
    assert (
        "sudo>=1.9.15p5-3ubuntu5.24.04.4  installs amd64 1.9.15p5-3ubuntu5.24.04.5, "
        "arm64 1.9.15p5-3ubuntu5.24.04.5"
    ) in out
    assert not [url for url in mirrors.fetched if "/universe/" in url]


def test_an_index_that_cannot_be_fetched_stops_the_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    indexes = _mirrors(x86=[("busybox", "1.37.0-r35")], arm=[])
    del indexes[_alpine("aarch64")]
    assert tool.main([_dockerfile(tmp_path, BUSYBOX)], fetch=StandIn(indexes)) == 2
    captured = capsys.readouterr()
    assert f"pin-check: cannot fetch {_alpine('aarch64')}" in captured.err
    assert "pins checked" not in captured.out


def test_only_https_addresses_are_fetched() -> None:
    with pytest.raises(tool.PinError, match="not an HTTPS address"):
        tool.fetch_https("http://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/APKINDEX.tar.gz")
    for url in (_alpine("aarch64"), _ubuntu("amd64", ""), _ubuntu("arm64", "-updates")):
        assert url.startswith("https://")
