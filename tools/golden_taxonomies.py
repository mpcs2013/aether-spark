"""The golden check's taxonomy folder in CI (docs/architecture/data-plane.md, 5c choice 7): the
closure's files laid out as the store is (<scheme>/<host>/<path>), built fresh in an empty folder.

  - The SEC-hosted files come from the repository (tests/golden/taxonomy/, committed).
  - The FASB and XBRL International files are fetched from their own hosts over HTTPS: no contact,
    no credential, no redirect to another host, at most the closure's size read.

Every file, from wherever it comes, is checked in memory before it is written: its address of plain
segments on one of the three taxonomy hosts, its size and SHA-256 as the closure records them, and
that SHA-256 the trusted manifest's (deploy/taxonomies/MANIFEST.sha256). A cache folder (CI's cache,
restored) is only a source of candidate bytes, checked the same way, and never written; a cached
file that does not hold is fetched again, and a warning counts it and any other file found there.
When there was no cache folder, the fetched files are written into a new one for CI to save.

Standard library only: it runs on the bare runner. Exit 0 when the folder is complete, 1 when a
file is missing or not as recorded (nothing usable is left in the output folder), 2 on a wrong call.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HOSTS = frozenset({"xbrl.sec.gov", "xbrl.fasb.org", "www.xbrl.org"})
FETCHED = frozenset({"xbrl.fasb.org", "www.xbrl.org"})
URL = re.compile(
    r"(https?)://(xbrl\.sec\.gov|xbrl\.fasb\.org|www\.xbrl\.org)/"
    r"((?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)*[A-Za-z0-9_-][A-Za-z0-9._-]*)"
)
SHA256 = re.compile(r"[0-9a-f]{64}")
MAX_FILE = 64 * 1024 * 1024
TIMEOUT = 60
ATTEMPTS = 3
USER_AGENT = "aetherspark-ci-golden/1"
MAX_NAMED = 20


class Refused(Exception):
    """A file or a record not as it must be; the message names it (never file content)."""


class Entry:
    """One closure line, checked: its address split into the store's path."""

    def __init__(self, line: str, manifest: dict[str, str]) -> None:
        parts = line.split("\t")
        if len(parts) != 4:
            raise Refused(f"a closure line of {len(parts)} fields")
        url, _family, size, sha256 = parts
        found = URL.fullmatch(url)
        if not found or not size.isdigit() or not SHA256.fullmatch(sha256):
            raise Refused(f"a closure line of the wrong shape: {url[:200]!r}")
        if any(s in (".", "..") for s in found.group(3).split("/")):
            raise Refused(f"not a plain taxonomy path: {url}")
        self.url = url
        self.scheme, self.host, self.path = found.group(1), found.group(2), found.group(3)
        self.relative = f"{self.scheme}/{self.host}/{self.path}"
        self.size = int(size)
        self.sha256 = sha256
        if self.size > MAX_FILE:
            raise Refused(f"{url}: over {MAX_FILE} bytes")
        if manifest.get(self.relative) != sha256:
            raise Refused(f"{url}: its SHA-256 is not the manifest's")

    def holds(self, data: bytes) -> bool:
        return len(data) == self.size and hashlib.sha256(data).hexdigest() == self.sha256


def read_manifest(path: Path) -> dict[str, str]:
    manifest = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        sha256, _, relative = line.partition("  ")
        if not SHA256.fullmatch(sha256) or not relative:
            raise Refused("a manifest line of the wrong shape")
        manifest[relative] = sha256
    return manifest


def read_closure(path: Path, manifest: dict[str, str]) -> list[Entry]:
    lines = path.read_text(encoding="utf-8").splitlines()
    entries = [Entry(line, manifest) for line in lines if line and not line.startswith("#")]
    if not entries:
        raise Refused("an empty closure")
    return entries


def read_regular(base: Path, relative: str, limit: int) -> bytes | None:
    """A regular file's bytes under `base`, never through a link (the file or a folder between),
    at most `limit` + 1 of them; None when it is not there."""
    path = base / relative
    between = [base.joinpath(*relative.split("/")[:n]) for n in range(1, relative.count("/") + 1)]
    if any(p.is_symlink() for p in [*between, path]):
        raise Refused(f"a link in {relative}")
    if not path.is_file():
        return None
    with path.open("rb") as handle:
        return handle.read(limit + 1)


class _SameHosts(urllib.request.HTTPRedirectHandler):
    """Redirects only over HTTPS to the hosts the files are fetched from."""

    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme != "https" or parts.hostname not in FETCHED or parts.port is not None:
            raise Refused(f"a redirect away from the taxonomy hosts ({code})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener() -> urllib.request.OpenerDirector:
    # No proxy from the environment, no cookies: the hosts' own HTTPS only
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _SameHosts())


def fetch(entry: Entry, opener: urllib.request.OpenerDirector) -> bytes:
    """The file over HTTPS from its own host (an http:// address too: the bytes are checked)."""
    url = f"https://{entry.host}/{entry.path}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last = ""
    for attempt in range(ATTEMPTS):
        try:
            with opener.open(request, timeout=TIMEOUT) as response:
                return bytes(response.read(entry.size + 1))
        except urllib.error.HTTPError as error:
            last = f"HTTP {error.code}"
            if error.code < 500 and error.code != 429:
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last = type(error).__name__
        time.sleep(2**attempt * 5)
    raise Refused(f"{entry.url}: not fetched ({last})")


def build(
    entries: list[Entry],
    committed: Path,
    cache: Path,
    out: Path,
    fetcher: Any,
    write_cache: bool = True,
    unused: list[str] | None = None,
) -> tuple[int, int, int]:
    """Writes every entry into `out`; returns (from the repository, from the cache, fetched).

    Fetched files go into the cache only when `write_cache` (CI: the restore missed, so the folder
    is the job's own); a cached file that does not hold is added to `unused` and fetched again.
    """
    counts = [0, 0, 0]
    for entry in entries:
        if entry.host not in FETCHED:
            data = read_regular(committed, entry.relative, entry.size)
            if data is None or not entry.holds(data):
                raise Refused(f"{entry.url}: not committed as the closure records it")
            counts[0] += 1
        else:
            try:
                data = read_regular(cache, entry.relative, entry.size)
                present = data is not None
            except Refused:
                data, present = None, True  # a link in the cache: never read; fetched again below
            if data is not None and entry.holds(data):
                counts[1] += 1
            else:
                if present and unused is not None:
                    unused.append(entry.url)
                data = fetcher(entry)
                if not entry.holds(data):
                    raise Refused(f"{entry.url}: fetched, but not the closure's size and SHA-256")
                if write_cache:
                    # A link in the cache: the file is not cached, the folder is still built
                    with contextlib.suppress(Refused):
                        _write(cache, entry.relative, data)
                counts[2] += 1
        _write(out, entry.relative, data)
    return counts[0], counts[1], counts[2]


def _write(base: Path, relative: str, data: bytes) -> None:
    """Writes under `base`, never through a link (a folder between, or the file itself)."""
    path = base / relative
    between = [base.joinpath(*relative.split("/")[:n]) for n in range(1, relative.count("/") + 1)]
    # Checked before the folders are made, so mkdir never follows a link
    if any(p.is_symlink() for p in [*between, path]):
        raise Refused(f"a link in {relative}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _other_files(cache: Path, known: set[str]) -> list[str]:
    """The entries of a restored cache that are not closure files, sorted (listed by name, never
    read; `**` does not follow links to folders)."""
    if cache.is_symlink() or not cache.is_dir():
        return []
    return sorted(
        name
        for p in cache.rglob("*")
        if (p.is_symlink() or not p.is_dir())
        and (name := p.relative_to(cache).as_posix()) not in known
    )


def _safe(name: str) -> str:
    """A name from the cache as plain text: anything but letters, digits and `._/-` becomes `?`,
    so it cannot end the workflow command or start another one (newlines, `%`, `::`)."""
    return "".join(c if c.isascii() and (c.isalnum() or c in "._/-") else "?" for c in name)[:200]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--closure", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--committed", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists() and any(args.out.iterdir()):
        print("golden-taxonomies: the output folder is not empty", file=sys.stderr)
        return 2
    # A cache folder there at the start was restored (CI): only read, never written through
    write_cache = not args.cache.exists() and not args.cache.is_symlink()
    unused: list[str] = []
    try:
        entries = read_closure(args.closure, read_manifest(args.manifest))
        opener = _opener()
        repo, cached, fetched = build(
            entries,
            args.committed,
            args.cache,
            args.out,
            lambda e: fetch(e, opener),
            write_cache=write_cache,
            unused=unused,
        )
        # The trusted manifest beside the files, as in the store: golden_check.sh compares it
        _write(args.out, "MANIFEST.sha256", args.manifest.read_bytes())
    except (Refused, OSError) as problem:
        shutil.rmtree(args.out, ignore_errors=True)
        text = str(problem) if isinstance(problem, Refused) else type(problem).__name__
        print(f"golden-taxonomies: {text}; no folder left", file=sys.stderr)
        return 1
    print(
        f"golden-taxonomies: {len(entries)} files: {repo} from the repository, {cached} from the"
        f" cache, {fetched} fetched; each checked against the closure and the manifest"
    )
    # A restored cache holding anything else is worth a look (5c1b, the cache is untrusted input):
    # its files were never used, but someone may have tried
    other = [] if write_cache else _other_files(args.cache, {e.relative for e in entries})
    # One warning per file (the owner's condition of 2026-12-13): CI shows them in the run's
    # summary. Closure addresses are the closure's own; other names are the cache's, made safe.
    for url in unused:
        print(
            f"::warning title=golden cache::{url} was in the restored cache but not as the closure"
            " records it; not used, fetched again and checked"
        )
    for name in other[:MAX_NAMED]:
        print(
            f"::warning title=golden cache::{_safe(name)} was in the restored cache but is not in"
            " the closure; not read"
        )
    if len(other) > MAX_NAMED:
        print(f"::warning title=golden cache::{len(other) - MAX_NAMED} more such files not named")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
