"""The golden set's taxonomy closure (docs/architecture/data-plane.md, 5c choice 7, control 1).

Every taxonomy file the excerpts in tests/golden/ reach, transitively, by the pipeline's own
reference rules (aetherspark_pipeline.taxonomies: schema imports and includes, linkbase references,
locators, xsi:schemaLocation), read from the taxonomy store offline. Each file is hashed and must
match the store's MANIFEST.sha256, the trusted baseline. Runs in the pipeline image
(tools/golden_closure.sh), which holds those rules; it reaches no network.

Prints closure.txt: a line per file (URL, family and version, size, SHA-256), sorted, then the
count and total size, overall and for the SEC-hosted part. Exit 1, with the reasons on stderr, when
a file is missing from the store or differs from the manifest.
"""

from __future__ import annotations

import hashlib
import sys
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

from aetherspark_pipeline.taxonomies import HOSTS, Refused, references, store_path

SEC_HOST = "xbrl.sec.gov"
# The excerpts' own files resolve against this base, so only absolute taxonomy addresses remain
LOCAL_BASE = "http://golden.invalid/"


def family(url: str) -> str:
    """The taxonomy's family and version from its address: `us-gaap 2025`, `dei 2023q4` or
    `xbrl.org 2003` for XBRL International's specification schemas."""
    parts = urlsplit(url)
    segments = [s for s in parts.path.split("/") if s]
    if parts.hostname == "www.xbrl.org":
        return f"xbrl.org {segments[0] if segments else ''}".strip()
    return " ".join(segments[:2])


def entries(golden: Path) -> set[str]:
    """The taxonomy addresses the excerpts name (their schemas' imports, kept linkbases)."""
    found: set[str] = set()
    for path in sorted(golden.glob("c*/*")):
        if path.suffix not in (".xml", ".xsd"):
            continue
        base = f"{LOCAL_BASE}{path.parent.name}/{path.name}"
        for ref in references(path.read_bytes(), base):
            if urlsplit(ref).hostname in HOSTS:
                found.add(ref)
    return found


def read_manifest(store: Path) -> dict[str, str]:
    recorded = {}
    for line in (store / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines():
        sha, _, relative = line.partition("  ")
        if sha and relative:
            recorded[relative] = sha
    return recorded


def closure(golden: Path, store: Path) -> tuple[dict[str, tuple[int, str]], list[str]]:
    """Each reached URL with its size and SHA-256, and the problems found on the way."""
    manifest = read_manifest(store)
    found: dict[str, tuple[int, str]] = {}
    problems: list[str] = []
    queue = deque(sorted(entries(golden)))
    seen: set[str] = set()
    while queue:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        try:
            path = store_path(store, url)
        except Refused as refused:
            problems.append(f"refused: {refused}")
            continue
        if not path.is_file() or path.is_symlink():
            problems.append(f"missing from the store: {url}")
            continue
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        relative = path.relative_to(store).as_posix()
        if manifest.get(relative) != sha:
            problems.append(f"not as the manifest records it: {url}")
            continue
        found[url] = (len(data), sha)
        if path.suffix.lower() in (".xsd", ".xml"):
            for ref in sorted(references(data, url)):
                if urlsplit(ref).hostname in HOSTS and ref not in seen:
                    queue.append(ref)
    return found, problems


def render(found: dict[str, tuple[int, str]]) -> str:
    lines = [
        "# The taxonomy files the golden excerpts reach (data-plane.md, 5c choice 7), from the",
        "# store, checked against deploy/taxonomies/MANIFEST.sha256. Written by",
        "# tools/golden_closure.sh; the SEC-hosted files are committed in tests/golden/taxonomy/.",
        "# url\tfamily and version\tsize\tsha256",
    ]
    for url in sorted(found):
        size, sha = found[url]
        lines.append(f"{url}\t{family(url)}\t{size}\t{sha}")
    sec = {u: v for u, v in found.items() if urlsplit(u).hostname == SEC_HOST}
    lines.append(f"# {len(found)} files, {sum(s for s, _ in found.values())} bytes")
    lines.append(f"# SEC-hosted: {len(sec)} files, {sum(s for s, _ in sec.values())} bytes")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: golden_closure.py <golden folder> <taxonomy store>", file=sys.stderr)
        return 2
    found, problems = closure(Path(argv[0]), Path(argv[1]))
    for problem in problems:
        # plain printable ASCII only, cut to 200 characters
        print("".join(c if " " <= c <= "~" else "?" for c in problem)[:200], file=sys.stderr)
    if problems:
        return 1
    sys.stdout.write(render(found))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
