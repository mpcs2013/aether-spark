"""tools/golden_closure.py on a made-up taxonomy store (data-plane.md, 5c choice 7, control 1): the
closure follows imports and linkbase references transitively from the excerpts, every file matches
the store's manifest, and a missing or changed file is named and stops it. The wrapper's tests are
in test_golden_closure_sh.py (no lxml there, so they run on any Linux)."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _tool() -> ModuleType:
    path = ROOT / "tools" / "golden_closure.py"
    spec = importlib.util.spec_from_file_location("golden_closure", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _tool()

GAAP = "https://xbrl.fasb.org/us-gaap/2025/elts/us-gaap-2025.xsd"
DEI = "https://xbrl.sec.gov/dei/2025/dei-2025.xsd"
SPEC = "http://www.xbrl.org/2003/xbrl-instance-2003-12-31.xsd"
FILES = {
    GAAP: f'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
    f'<xs:import namespace="x" schemaLocation="{SPEC}"/>'
    '<xs:import namespace="y" schemaLocation="../../../us-gaap/2025/elts/us-gaap-lab.xml"/>'
    "</xs:schema>",
    DEI: f'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
    f'<xs:import namespace="x" schemaLocation="{SPEC}"/></xs:schema>',
    SPEC: '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>',
    "https://xbrl.fasb.org/us-gaap/2025/elts/us-gaap-lab.xml": "<linkbase/>",
}
EXCERPT_SCHEMA = (
    '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
    f'<xs:import namespace="g" schemaLocation="{GAAP}"/>'
    f'<xs:import namespace="d" schemaLocation="{DEI}"/></xs:schema>'
)


def _store(root: Path) -> Path:
    store = root / "taxonomies"
    lines = []
    for url, text in FILES.items():
        scheme, rest = url.split("://", 1)
        path = store / scheme / rest
        path.parent.mkdir(parents=True, exist_ok=True)
        data = text.encode("utf-8")
        path.write_bytes(data)
        lines.append(f"{hashlib.sha256(data).hexdigest()}  {scheme}/{rest}")
    (store / "MANIFEST.sha256").write_text("\n".join(sorted(lines)) + "\n", encoding="utf-8")
    return store


def _golden(root: Path) -> Path:
    golden = root / "golden"
    (golden / "c01-test").mkdir(parents=True)
    (golden / "c01-test" / "ex.xsd").write_bytes(EXCERPT_SCHEMA.encode("utf-8"))
    return golden


def test_the_closure_follows_every_reference_and_matches_the_manifest(tmp_path: Path) -> None:
    found, problems = tool.closure(_golden(tmp_path), _store(tmp_path))
    assert problems == []
    assert set(found) == set(FILES)
    text = tool.render(found)
    assert f"{DEI}\tdei 2025\t" in text and f"{SPEC}\txbrl.org 2003\t" in text
    assert "# 4 files, " in text and "# SEC-hosted: 1 files, " in text


def test_a_missing_or_changed_file_is_named(tmp_path: Path) -> None:
    store = _store(tmp_path)
    (store / "https" / "xbrl.sec.gov" / "dei" / "2025" / "dei-2025.xsd").write_bytes(b"<changed/>")
    (store / "http" / "www.xbrl.org" / "2003" / "xbrl-instance-2003-12-31.xsd").unlink()
    _, problems = tool.closure(_golden(tmp_path), store)
    assert any("not as the manifest records it" in p and "dei-2025" in p for p in problems)
    assert any("missing from the store" in p and "xbrl-instance" in p for p in problems)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://xbrl.fasb.org/us-gaap/2025/elts/x.xsd", "us-gaap 2025"),
        ("https://xbrl.sec.gov/dei/2023q4/dei.xsd", "dei 2023q4"),
        ("http://www.xbrl.org/2005/xbrldt-2005.xsd", "xbrl.org 2005"),
    ],
)
def test_the_family_and_version_come_from_the_address(url: str, expected: str) -> None:
    assert tool.family(url) == expected
