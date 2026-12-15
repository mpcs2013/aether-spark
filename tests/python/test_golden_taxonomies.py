"""tools/golden_taxonomies.py (data-plane.md, 5c choice 7): CI's taxonomy folder is the closure,
every file checked against the closure and the trusted manifest before it is written, whether it
comes from the repository, the cache or the network; nothing else is fetched, and a failure leaves
no folder behind. Fetching is a stand-in here; CI's golden job fetches for real."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import re
import sys
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _tool() -> ModuleType:
    path = ROOT / "tools" / "golden_taxonomies.py"
    spec = importlib.util.spec_from_file_location("golden_taxonomies", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _tool()

DEI = "https://xbrl.sec.gov/dei/2025/dei-2025.xsd"
GAAP = "https://xbrl.fasb.org/us-gaap/2025/elts/us-gaap-2025.xsd"
SPEC = "http://www.xbrl.org/2003/xbrl-instance-2003-12-31.xsd"
FILES = {DEI: b"<dei/>", GAAP: b"<gaap/>", SPEC: b"<spec/>"}


def _relative(url: str) -> str:
    scheme, rest = url.split("://", 1)
    return f"{scheme}/{rest}"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _setup(tmp_path: Path, files: dict[str, bytes] = FILES) -> dict[str, Path]:
    committed = tmp_path / "committed"
    lines, manifest = ["# a closure"], []
    for url, data in files.items():
        lines.append(f"{url}\tfamily\t{len(data)}\t{_sha(data)}")
        manifest.append(f"{_sha(data)}  {_relative(url)}")
        if "://xbrl.sec.gov/" in url:
            path = committed / _relative(url)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    (tmp_path / "closure.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (tmp_path / "MANIFEST.sha256").write_text("\n".join(manifest) + "\n", encoding="utf-8")
    return {
        "closure": tmp_path / "closure.txt",
        "manifest": tmp_path / "MANIFEST.sha256",
        "committed": committed,
        "cache": tmp_path / "cache",
        "out": tmp_path / "out",
    }


class _Fetcher:
    def __init__(self, files: dict[str, bytes] = FILES) -> None:
        self.files = files
        self.asked: list[str] = []

    def __call__(self, entry: Any) -> bytes:
        self.asked.append(entry.url)
        return self.files[entry.url]


def _build(ws: dict[str, Path], fetcher: Any) -> tuple[int, int, int]:
    entries = tool.read_closure(ws["closure"], tool.read_manifest(ws["manifest"]))
    return tool.build(entries, ws["committed"], ws["cache"], ws["out"], fetcher)  # type: ignore[no-any-return]


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


def test_the_folder_is_the_closure_sec_files_from_the_repository_others_fetched(
    tmp_path: Path,
) -> None:
    ws = _setup(tmp_path)
    fetcher = _Fetcher()
    assert _build(ws, fetcher) == (1, 0, 2)
    assert sorted(fetcher.asked) == sorted([GAAP, SPEC])
    assert _tree(ws["out"]) == {_relative(u): d for u, d in FILES.items()}
    assert _tree(ws["cache"]) == {_relative(GAAP): FILES[GAAP], _relative(SPEC): FILES[SPEC]}


def test_a_cached_file_is_used_only_when_it_is_the_closures(tmp_path: Path) -> None:
    ws = _setup(tmp_path)
    _build(ws, _Fetcher())
    (ws["cache"] / _relative(SPEC)).write_bytes(b"<poisoned/>")
    for path in ws["out"].rglob("*"):
        if path.is_file():
            path.unlink()
    fetcher = _Fetcher()
    assert _build(ws, fetcher) == (1, 1, 1)
    assert fetcher.asked == [SPEC]
    assert (ws["out"] / _relative(SPEC)).read_bytes() == FILES[SPEC]
    assert (ws["cache"] / _relative(SPEC)).read_bytes() == FILES[SPEC]


def test_a_fetched_file_not_the_closures_is_refused(tmp_path: Path) -> None:
    ws = _setup(tmp_path)
    with pytest.raises(tool.Refused, match="fetched, but not the closure's"):
        _build(ws, _Fetcher({**FILES, GAAP: b"<gaap />"}))


def test_a_committed_sec_file_not_the_closures_is_refused_never_fetched(tmp_path: Path) -> None:
    ws = _setup(tmp_path)
    (ws["committed"] / _relative(DEI)).write_bytes(b"<dei />")
    fetcher = _Fetcher()
    with pytest.raises(tool.Refused, match="not committed as the closure records it"):
        _build(ws, fetcher)
    assert DEI not in fetcher.asked


def test_a_closure_line_unlike_the_manifest_is_refused(tmp_path: Path) -> None:
    ws = _setup(tmp_path)
    ws["manifest"].write_text(
        ws["manifest"].read_text(encoding="utf-8").replace(_sha(FILES[GAAP]), "0" * 64),
        encoding="utf-8",
    )
    with pytest.raises(tool.Refused, match="not the manifest's"):
        tool.read_closure(ws["closure"], tool.read_manifest(ws["manifest"]))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/us-gaap/2025/x.xsd",
        "https://xbrl.fasb.org/us-gaap/../../etc/passwd",
        "https://xbrl.fasb.org/us-gaap/2025/x.xsd?x=1",
        "https://xbrl.fasb.org:8443/us-gaap/2025/x.xsd",
        "https://user@xbrl.fasb.org/us-gaap/2025/x.xsd",
        "ftp://xbrl.fasb.org/us-gaap/2025/x.xsd",
        "https://xbrl.fasb.org/",
    ],
)
def test_only_plain_addresses_on_the_three_hosts_are_read(url: str) -> None:
    # The manifest holds the address's naive path with the line's hash, so only the address
    # itself can be what is refused
    manifest = {_relative(url): "0" * 64}
    with pytest.raises(tool.Refused, match="wrong shape"):
        tool.Entry(f"{url}\tfamily\t1\t{'0' * 64}", manifest)


def test_a_plain_address_in_the_manifest_is_read() -> None:
    # The control for the test above: the same construction, a plain address
    entry = tool.Entry(f"{GAAP}\tfamily\t1\t{'0' * 64}", {_relative(GAAP): "0" * 64})
    assert entry.relative == "https/xbrl.fasb.org/us-gaap/2025/elts/us-gaap-2025.xsd"


@pytest.mark.parametrize(
    ("target", "allowed"),
    [
        ("https://xbrl.fasb.org/us-gaap/2025/elts/x.xsd", True),
        ("https://www.xbrl.org/2003/x.xsd", True),
        ("http://xbrl.fasb.org/us-gaap/2025/elts/x.xsd", False),
        ("https://example.com/x.xsd", False),
        ("https://xbrl.sec.gov/dei/2025/x.xsd", False),
        ("https://xbrl.fasb.org:444/x.xsd", False),
    ],
)
def test_redirects_stay_on_the_fetched_hosts_over_https(target: str, allowed: bool) -> None:
    handler = tool._SameHosts()
    request = urllib.request.Request("https://xbrl.fasb.org/a.xsd")
    if allowed:
        assert handler.redirect_request(request, None, 301, "", {}, target) is not None
    else:
        with pytest.raises(tool.Refused, match="redirect away"):
            handler.redirect_request(request, None, 301, "", {}, target)


def test_a_failure_leaves_no_folder_and_a_full_folder_is_refused(tmp_path: Path) -> None:
    ws = _setup(tmp_path, {DEI: FILES[DEI]})
    argv = [f"--{k}={v}" for k, v in ws.items()]
    assert tool.main(argv) == 0
    # The trusted manifest beside the files, as in the store (golden_check.sh compares it)
    assert _tree(ws["out"]) == {
        _relative(DEI): FILES[DEI],
        "MANIFEST.sha256": ws["manifest"].read_bytes(),
    }
    assert tool.main(argv) == 2
    (ws["committed"] / _relative(DEI)).write_bytes(b"<dei />")
    for path in sorted(ws["out"].rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
        else:
            path.rmdir()
    assert tool.main(argv) == 1
    assert not ws["out"].exists()


def test_a_restored_cache_is_never_written_and_anything_odd_in_it_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = _setup(tmp_path)
    fetcher = _Fetcher()
    monkeypatch.setattr(tool, "fetch", lambda entry, _opener: fetcher(entry))
    # A cache restored by CI: one closure file changed, one file the closure does not name
    (ws["cache"] / _relative(SPEC)).parent.mkdir(parents=True)
    (ws["cache"] / _relative(SPEC)).write_bytes(b"<poisoned/>")
    (ws["cache"] / "planted.sh").write_bytes(b"echo")
    # A name that tries to end the warning and start a workflow command of its own
    # (Windows names hold no newline or colon: the runner's escapes instead)
    hostile = "x%0Ay%25" if sys.platform == "win32" else "x\n::add-mask::y%"
    (ws["cache"] / hostile).write_bytes(b"")
    before = _tree(ws["cache"])
    assert tool.main([f"--{k}={v}" for k, v in ws.items()]) == 0
    assert _tree(ws["cache"]) == before
    assert sorted(fetcher.asked) == sorted([GAAP, SPEC])
    assert (ws["out"] / _relative(SPEC)).read_bytes() == FILES[SPEC]
    warnings = [line for line in capsys.readouterr().out.splitlines() if line.startswith("::")]
    assert warnings == [
        f"::warning title=golden cache::{SPEC} was in the restored cache but not as the closure"
        " records it; not used, fetched again and checked",
        "::warning title=golden cache::planted.sh was in the restored cache but is not in the"
        " closure; not read",
        "::warning title=golden cache::"
        + ("x?0Ay?25" if sys.platform == "win32" else "x???add-mask??y?")
        + " was in the restored cache but is not in the closure; not read",
    ]


def test_a_replacement_not_fetched_or_not_the_closures_fails_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The owner's condition of 2026-12-13: a cached file that does not hold is replaced only by a
    # fetched file that does; a failed fetch, a wrong file or a redirect away fails the job
    for reply in ("refused", "wrong"):
        (tmp_path / reply).mkdir()
        ws = _setup(tmp_path / reply)
        # GAAP cached as recorded, so the only fetch is SPEC's replacement
        for url, data in ((GAAP, FILES[GAAP]), (SPEC, b"<poisoned/>")):
            (ws["cache"] / _relative(url)).parent.mkdir(parents=True)
            (ws["cache"] / _relative(url)).write_bytes(data)

        def fetch(entry: Any, _opener: Any, reply: str = reply) -> bytes:
            if reply == "refused":
                raise tool.Refused("a redirect away from the taxonomy hosts (302)")
            return b"<not the closure's/>"

        monkeypatch.setattr(tool, "fetch", fetch)
        assert tool.main([f"--{k}={v}" for k, v in ws.items()]) == 1
        assert not ws["out"].exists()
        assert (ws["cache"] / _relative(SPEC)).read_bytes() == b"<poisoned/>"


def test_a_redirect_away_is_not_retried_and_reaches_the_caller() -> None:
    class Opener:
        calls = 0

        def open(self, *_args: Any, **_kwargs: Any) -> Any:
            Opener.calls += 1
            raise tool.Refused("a redirect away from the taxonomy hosts (302)")

    entry = tool.Entry(f"{GAAP}\tfamily\t1\t{'0' * 64}", {_relative(GAAP): "0" * 64})
    with pytest.raises(tool.Refused, match="redirect away"):
        tool.fetch(entry, Opener())
    assert Opener.calls == 1


def test_without_a_cache_the_fetched_files_go_into_a_new_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = _setup(tmp_path)
    monkeypatch.setattr(tool, "fetch", lambda entry, _opener: FILES[entry.url])
    assert tool.main([f"--{k}={v}" for k, v in ws.items()]) == 0
    assert _tree(ws["cache"]) == {_relative(GAAP): FILES[GAAP], _relative(SPEC): FILES[SPEC]}
    assert "::warning::" not in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="links need privileges on Windows")
def test_a_link_in_the_cache_is_never_followed(tmp_path: Path) -> None:
    ws = _setup(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "us-gaap-2025.xsd").write_bytes(FILES[GAAP])
    elts = ws["cache"] / "https" / "xbrl.fasb.org" / "us-gaap" / "2025"
    elts.mkdir(parents=True)
    (elts / "elts").symlink_to(outside)
    fetcher = _Fetcher()
    _build(ws, fetcher)
    assert GAAP in fetcher.asked
    # Not cached through the link either
    assert (outside / "us-gaap-2025.xsd").read_bytes() == FILES[GAAP]
    assert sorted(p.name for p in outside.iterdir()) == ["us-gaap-2025.xsd"]


def test_it_takes_no_contact_and_reads_no_secret_store() -> None:
    # 5c choice 7: no SEC contact in CI. The step's only inputs are its five paths; it imports
    # nothing that reads the environment or starts a program, names no secret store, and its
    # User-Agent names the project with no address in it.
    source = (ROOT / "tools" / "golden_taxonomies.py").read_text(encoding="utf-8")
    nodes = list(ast.walk(ast.parse(source)))
    imported: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        if isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported.isdisjoint({"os", "subprocess", "getpass", "configparser", "json", "netrc"})
    attributes = {node.attr for node in nodes if isinstance(node, ast.Attribute)}
    assert attributes.isdisjoint({"environ", "getenv", "home", "expanduser"})
    strings = [
        n.value.lower() for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    assert not any("secret" in s or "sec-contact" in s or "@" in s for s in strings)
    options = re.findall(r'add_argument\("--([a-z]+)"', source)
    assert sorted(options) == ["cache", "closure", "committed", "manifest", "out"]
    assert tool.USER_AGENT.startswith("aetherspark-")


def test_the_real_closure_holds_and_its_sec_files_are_committed(tmp_path: Path) -> None:
    golden = ROOT / "tests" / "golden" / "taxonomy"
    entries = tool.read_closure(
        golden / "closure.txt",
        tool.read_manifest(ROOT / "deploy" / "taxonomies" / "MANIFEST.sha256"),
    )
    sec = [e for e in entries if e.host == "xbrl.sec.gov"]
    assert len(sec) > 0 and len(entries) - len(sec) > 0

    def never(entry: Any) -> bytes:
        raise AssertionError(f"fetched {entry.url}")

    assert tool.build(sec, golden, tmp_path / "cache", tmp_path / "out", never) == (len(sec), 0, 0)
