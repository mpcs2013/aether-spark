"""Every exact package pin in the tracked Dockerfiles, checked against the distribution's package
indexes for both architectures the images are built for (amd64 and arm64), before a push.

A pin such as `apk add "krb5-libs=${KRB5_VERSION}"` or `apt-get install "login=${SHADOW_VERSION}"`
breaks the build once the distribution stops offering that exact version, and one architecture's
mirror can lag the other's: in #223, busybox 1.37.0-r35 was on Alpine's x86_64 mirror while
aarch64 still had r32, and only CI's arm64 builds failed. A local image build or scan covers the
machine's own architecture only, so run this before pushing a pin (docs/runbooks/dev-setup.md,
"Package pins").

    just pin-check                        every tracked Dockerfile
    just pin-check path/to/Dockerfile...  only these files

It reads the indexes apk and apt read, over HTTPS: Alpine's APKINDEX (main, then community) and
Ubuntu's Packages for the release and its -updates and -security pockets (main, then universe; the
universe index is about 19 MB per architecture and is fetched only for a pin main does not have).
Exit 0 when every pin is offered on both architectures, 1 when one is missing, 2 when a Dockerfile
cannot be read or an index cannot be fetched. It needs the network, so `just ci` does not run it;
tests/python/test_pin_check.py tests it offline.
"""

from __future__ import annotations

import gzip
import io
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

Fetch = Callable[[str], bytes]
Index = set[tuple[str, str]]

# The architectures in each distribution's own names, amd64 first
ARCHES = {"alpine": ("x86_64", "aarch64"), "ubuntu": ("amd64", "arm64")}
ALPINE_INDEX = "https://dl-cdn.alpinelinux.org/alpine/{release}/{repo}/{arch}/APKINDEX.tar.gz"
ALPINE_REPOS = ("main", "community")
UBUNTU_MIRRORS = {
    "amd64": "https://archive.ubuntu.com/ubuntu",
    "arm64": "https://ports.ubuntu.com/ubuntu-ports",
}
UBUNTU_INDEX = "{mirror}/dists/{release}{pocket}/{component}/binary-{arch}/Packages.gz"
UBUNTU_POCKETS = ("", "-updates", "-security")
UBUNTU_COMPONENTS = ("main", "universe")
UBUNTU_RELEASES = {"24.04": "noble"}

# Bases whose tag names no Alpine or Ubuntu release, with the release their packages come from.
# Check it again when the base is bumped:
#   docker run --rm --entrypoint cat IMAGE@DIGEST /etc/alpine-release
UNTAGGED_BASES = {
    # 26.8.51.4-alpine runs Alpine 3.24.4 (checked 2026-12-19)
    "clickhouse/clickhouse-server": ("alpine", "v3.24"),
}

_FROM = re.compile(r"^FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?\s*$", re.IGNORECASE)
_ARG = re.compile(r"^ARG\s+(\w+)(?:=(\"[^\"]*\"|'[^']*'|\S*))?\s*$", re.IGNORECASE)
_PIN = re.compile(r'"([a-z0-9][a-z0-9_.+-]*)=([^"\s]+)"')
_VAR = re.compile(r"\$\{(\w+)\}|\$(\w+)")
_INSTALL = re.compile(r"\bapk\s+add\b|\bapt-get\s+install\b")


class PinError(Exception):
    """A Dockerfile this check cannot read, or an index it cannot fetch."""


@dataclass(frozen=True)
class Pin:
    file: str
    distro: str
    release: str
    name: str
    version: str


def instructions(text: str) -> list[str]:
    """The Dockerfile's instructions, each on one line: continuations joined, comments dropped."""
    result: list[str] = []
    current = ""
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if stripped.startswith("#") or (not stripped and not current):
            continue
        if stripped.endswith("\\"):
            current += stripped[:-1] + " "
            continue
        current += stripped
        if current.strip():
            result.append(current.strip())
        current = ""
    if current.strip():
        result.append(current.strip())
    return result


def substitute(value: str, args: dict[str, str | None], where: str) -> str:
    def value_of(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        found = args.get(name)
        if found is None:
            raise PinError(f"{where}: ${{{name}}} has no value in its stage")
        return found

    return _VAR.sub(value_of, value)


def base_of(image: str) -> tuple[str, str] | None:
    """(distribution, release) of a base image reference, from its tag; None when unknown."""
    ref = image.split("@", 1)[0]
    name, tag = ref.rsplit(":", 1) if ":" in ref.rsplit("/", 1)[-1] else (ref, "")
    short = name.removeprefix("docker.io/").removeprefix("library/")
    if m := re.search(r"alpine(\d+\.\d+)", tag):
        return ("alpine", f"v{m.group(1)}")
    if short == "alpine" and (m := re.match(r"(\d+\.\d+)", tag)):
        return ("alpine", f"v{m.group(1)}")
    if short == "ubuntu" and (m := re.match(r"(\d+\.\d+)", tag)) and m.group(1) in UBUNTU_RELEASES:
        return ("ubuntu", UBUNTU_RELEASES[m.group(1)])
    for codename in UBUNTU_RELEASES.values():
        if re.search(rf"(^|-){codename}($|-)", tag):
            return ("ubuntu", codename)
    return UNTAGGED_BASES.get(short)


def _unquoted(value: str | None) -> str | None:
    if value is not None and len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def pins_in(label: str, text: str) -> list[Pin]:
    """Every quoted `name=version` in an `apk add` or `apt-get install` of the Dockerfile, with the
    stage's ARG values filled in and the distribution of the stage's base."""
    global_args: dict[str, str | None] = {}
    stage_args: dict[str, str | None] = {}
    stages: dict[str, tuple[str, str] | None] = {}
    base: tuple[str, str] | None = None
    image = ""
    in_stage = False
    pins: list[Pin] = []
    for instruction in instructions(text):
        keyword = instruction.split(None, 1)[0].upper()
        if keyword == "FROM":
            m = _FROM.match(instruction)
            if not m:
                raise PinError(f"{label}: cannot read {instruction!r}")
            image = substitute(m.group(1), global_args, label)
            base = stages[image.lower()] if image.lower() in stages else base_of(image)
            if m.group(2):
                stages[m.group(2).lower()] = base
            stage_args = {}
            in_stage = True
        elif keyword == "ARG":
            m = _ARG.match(instruction)
            if not m:
                raise PinError(f"{label}: cannot read {instruction!r}")
            name, value = m.group(1), _unquoted(m.group(2))
            if in_stage:
                stage_args[name] = (
                    global_args.get(name) if value is None else substitute(value, stage_args, label)
                )
            else:
                global_args[name] = None if value is None else substitute(value, global_args, label)
        elif keyword == "RUN" and in_stage and _INSTALL.search(instruction):
            found = _PIN.findall(instruction)
            if not found:
                continue
            if base is None:
                raise PinError(
                    f"{label}: cannot tell which distribution {image} is built on; "
                    "add it to UNTAGGED_BASES in tools/pin_check.py"
                )
            distro, release = base
            for name, raw in found:
                version = substitute(raw, stage_args, label)
                pins.append(Pin(label, distro, release, name, version))
    return pins


def _pairs(text: str, name_key: str, version_key: str) -> Index:
    pairs: Index = set()
    name: str | None = None
    for line in text.splitlines():
        if not line.strip():
            name = None
        elif line.startswith(name_key):
            name = line[len(name_key) :].strip()
        elif line.startswith(version_key) and name is not None:
            pairs.add((name, line[len(version_key) :].strip()))
    return pairs


def alpine_packages(blob: bytes) -> Index:
    """(name, version) of every package in an APKINDEX.tar.gz."""
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
            member = archive.extractfile("APKINDEX")
            if member is None:
                raise PinError("the index has no APKINDEX file")
            text = member.read().decode("utf-8", "replace")
    except (tarfile.TarError, KeyError, EOFError, OSError) as error:
        raise PinError(f"cannot read the index: {error}") from error
    return _pairs(text, "P:", "V:")


def ubuntu_packages(blob: bytes) -> Index:
    """(name, version) of every package in a Packages.gz, the version with its epoch."""
    try:
        text = gzip.decompress(blob).decode("utf-8", "replace")
    except (OSError, EOFError) as error:
        raise PinError(f"cannot read the index: {error}") from error
    return _pairs(text, "Package:", "Version:")


class Indexes:
    """The distributions' indexes, each fetched at most once and only when a pin needs it."""

    def __init__(self, fetch: Fetch) -> None:
        self._fetch = fetch
        self._cache: dict[str, Index] = {}

    def _get(self, url: str, parse: Callable[[bytes], Index]) -> Index:
        if url not in self._cache:
            try:
                blob = self._fetch(url)
            except OSError as error:
                raise PinError(f"cannot fetch {url}: {error}") from error
            try:
                self._cache[url] = parse(blob)
            except PinError as error:
                raise PinError(f"{url}: {error}") from error
        return self._cache[url]

    def offered(self, pin: Pin, arch: str) -> bool:
        """Whether an index of the pin's release offers it on the architecture; the next index
        (community; -updates, -security, then universe) is fetched only while none has."""
        parse: Callable[[bytes], Index]
        if pin.distro == "alpine":
            urls: Iterable[str] = (
                ALPINE_INDEX.format(release=pin.release, repo=repo, arch=arch)
                for repo in ALPINE_REPOS
            )
            parse = alpine_packages
        else:
            urls = (
                UBUNTU_INDEX.format(
                    mirror=UBUNTU_MIRRORS[arch],
                    release=pin.release,
                    pocket=pocket,
                    component=component,
                    arch=arch,
                )
                for component in UBUNTU_COMPONENTS
                for pocket in UBUNTU_POCKETS
            )
            parse = ubuntu_packages
        return any((pin.name, pin.version) in self._get(url, parse) for url in urls)


def report(pins: Iterable[Pin], indexes: Indexes) -> tuple[list[str], int]:
    """One line per distinct pin, and the number missing on at least one architecture."""
    files: dict[tuple[str, str, str, str], list[str]] = {}
    for pin in pins:
        files.setdefault((pin.distro, pin.release, pin.name, pin.version), []).append(pin.file)
    lines: list[str] = []
    missing = 0
    for (distro, release, name, version), where in sorted(files.items()):
        pin = Pin(where[0], distro, release, name, version)
        absent = [arch for arch in ARCHES[distro] if not indexes.offered(pin, arch)]
        label = f"{distro} {release}  {name}={version}"
        if absent:
            missing += 1
            places = ", ".join(sorted(set(where)))
            lines.append(f"MISSING  {label}  on {', '.join(absent)}  ({places})")
        else:
            count = len(set(where))
            lines.append(f"ok       {label}  ({count} file{'s' if count != 1 else ''})")
    lines.append(f"{len(files)} pins checked on amd64 and arm64: {missing} missing")
    return lines, missing


def fetch_https(url: str) -> bytes:
    if not url.startswith("https://"):
        raise PinError(f"not an HTTPS address: {url}")
    headers = {"User-Agent": "aetherspark-pin-check"}
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 - HTTPS only, checked above
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - as above
        return bytes(response.read())


def tracked_dockerfiles() -> list[Path]:
    git = shutil.which("git")
    if not git:
        raise PinError("git is needed to list the tracked Dockerfiles")
    listed = subprocess.run(  # noqa: S603 - git with fixed arguments
        [git, "ls-files", "-z", "--", "*Dockerfile", "*.Dockerfile"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    return [ROOT / name for name in sorted(listed.split("\0")) if name]


def _label(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def main(argv: list[str], fetch: Fetch = fetch_https) -> int:
    try:
        paths = [Path(arg) for arg in argv] if argv else tracked_dockerfiles()
        pins: list[Pin] = []
        for path in paths:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as error:
                raise PinError(f"cannot read {path}: {error}") from error
            pins += pins_in(_label(path), text)
        lines, missing = report(pins, Indexes(fetch))
    except PinError as error:
        print(f"pin-check: {error}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
