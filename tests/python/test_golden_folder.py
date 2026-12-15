"""The checks over tests/golden/ (data-plane.md, 5c choice 1; ADR-0015): what may be committed
there, written apart from tools/golden_excerpt.py so a mistake in the tool is not repeated here.

- Layout: cases.json, selection/ (the queries and their recorded answers), and one folder per case
  of cases.json holding only its excerpt (*.xml, *.xsd) and its SOURCE.json, all plainly named.
- Size: every file at most 1 MB (ADR-0015), the folder at most 20 MB (a public history keeps
  everything).
- Clean XML, parsed with the pipeline's hardened settings: no DOCTYPE, entity, processing
  instruction or comment; no xml:base; no xsi attribute but xsi:nil; every reference within the
  case or to a taxonomy host without a user, a port or a query; every namespace a plain http(s)
  address; no hidden character (control or format characters) in any file.
- Records: each SOURCE.json names its case and lists exactly the files beside it, with their sizes
  and SHA-256."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from lxml import etree

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests" / "golden"
MAX_FILE = 1024 * 1024
MAX_FOLDER = 20 * 1024 * 1024
PLAIN = re.compile(r"[A-Za-z0-9._-]+")
CASE = re.compile(r"c\d\d-[a-z0-9-]+")
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
NAMESPACE = re.compile(r"https?://[\x21-\x7e]{1,200}")
TAXONOMY_HOSTS = {"xbrl.fasb.org", "xbrl.sec.gov", "www.xbrl.org"}
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
XSI = "{http://www.w3.org/2001/XMLSchema-instance}"
XSD = "{http://www.w3.org/2001/XMLSchema}"
SCHEMA_REFS = {f"{XSD}{n}" for n in ("import", "include", "redefine", "override")}
# A case's own records beside its excerpt: its source, and its expected rows (golden_check.py)
# expected-flagged.csv (5c2a): only where a flagged rule (5b) applies, so not every case has one
RECORDS = {"SOURCE.json", "expected.csv", "expected-kept-out.csv", "expected-flagged.csv"}
DEI = re.compile(r"http://xbrl\.sec\.gov/dei/.+")


class _Nothing(etree.Resolver):  # type: ignore[misc] # lxml is untyped
    def resolve(self, url: str, public_id: str | None, context: object) -> object:
        return self.resolve_string("", context)


def _parse(data: bytes) -> etree._Element:
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=False,
        remove_comments=False,
        remove_pis=False,
    )
    parser.resolvers.add(_Nothing())
    return etree.fromstring(data, parser)


def _case_folders() -> list[Path]:
    return sorted(p for p in GOLDEN.iterdir() if p.is_dir() and CASE.fullmatch(p.name))


def _all_files() -> list[Path]:
    return sorted(p for p in GOLDEN.rglob("*") if p.is_file())


def _hidden(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\t\n\r" for c in text)


def _reference_problem(ref: str, local: set[str]) -> str | None:
    document = ref.split("#", 1)[0]
    if not document:
        return None
    parts = urlsplit(document)
    if parts.scheme in ("http", "https"):
        if parts.hostname not in TAXONOMY_HOSTS:
            return "a reference outside the taxonomy hosts"
        if parts.username is not None or parts.netloc.count(":") or parts.query:
            return "a taxonomy reference with a user, a port or a query"
        return None
    if parts.scheme or parts.netloc or document not in local:
        return "a reference that is neither the case's own file nor a taxonomy host"
    return None


def _xml_problems(path: Path, local: set[str]) -> list[str]:
    data = path.read_bytes()
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return ["a DOCTYPE or an entity declaration"]
    root = _parse(data)
    problems = []
    for node in root.iter():
        if not isinstance(node.tag, str):
            problems.append("a comment, a processing instruction or an entity")
            continue
        for namespace in (node.nsmap or {}).values():
            if not NAMESPACE.fullmatch(namespace or ""):
                problems.append("a namespace that is not a plain http(s) address")
        for attr, value in node.attrib.items():
            if attr == XML_BASE:
                problems.append("xml:base")
            elif attr.startswith(XSI) and attr != f"{XSI}nil":
                problems.append("an xsi attribute other than xsi:nil")
            elif attr == XLINK_HREF or (attr == "schemaLocation" and node.tag in SCHEMA_REFS):
                found = _reference_problem(value, local)
                if found:
                    problems.append(found)
    return problems


def test_the_folder_holds_only_what_may_be_committed() -> None:
    cases = json.loads((GOLDEN / "cases.json").read_text(encoding="utf-8"))["cases"]
    tops = sorted(p.name for p in GOLDEN.iterdir())
    known = {"cases.json", "selection", "taxonomy"}
    assert [n for n in tops if n not in known and not CASE.fullmatch(n)] == []
    for path in (GOLDEN / "selection").iterdir():
        assert path.suffix in (".sql", ".tsv"), path.name
    for folder in _case_folders():
        assert folder.name in cases, f"{folder.name}: not a case of cases.json"
        for path in folder.iterdir():
            assert path.is_file() and PLAIN.fullmatch(path.name), path
            assert path.suffix in (".xml", ".xsd") or path.name in RECORDS, path


def test_no_link_anywhere_in_the_folder() -> None:
    # A committed link would make these checks, and the golden check, read a file on the host
    links = [str(p.relative_to(GOLDEN)) for p in GOLDEN.rglob("*") if p.is_symlink()]
    assert links == []


def test_every_file_is_under_1_mb_and_the_folder_under_20_mb() -> None:
    sizes = {p: p.stat().st_size for p in _all_files()}
    assert [str(p.relative_to(GOLDEN)) for p, s in sizes.items() if s > MAX_FILE] == []
    assert sum(sizes.values()) <= MAX_FOLDER


def test_no_file_holds_a_hidden_character() -> None:
    hidden = [
        str(p.relative_to(GOLDEN))
        for p in _all_files()
        if _hidden(p.read_bytes().decode("utf-8", errors="replace"))
    ]
    assert hidden == []


@pytest.mark.parametrize("folder", _case_folders(), ids=lambda p: p.name)
def test_each_case_is_clean_xml_and_records_its_files(folder: Path) -> None:
    local = {p.name for p in folder.iterdir()}
    problems = {
        p.name: found
        for p in sorted(folder.iterdir())
        if p.suffix in (".xml", ".xsd") and (found := _xml_problems(p, local))
    }
    assert problems == {}
    source = json.loads((folder / "SOURCE.json").read_text(encoding="utf-8"))
    assert source["case"] == folder.name
    assert ACCESSION.fullmatch(source["accession_no"])
    recorded = {f["name"]: (f["size"], f["sha256"]) for f in source["excerpt_files"]}
    present = {
        p.name: (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in folder.iterdir()
        if p.name not in RECORDS
    }
    assert present == recorded


@pytest.mark.parametrize("folder", _case_folders(), ids=lambda p: p.name)
def test_each_instance_keeps_the_dei_facts_the_pipeline_needs(folder: Path) -> None:
    """The pipeline refuses a filing without its fiscal year and period (facts.prepare); the first
    golden run found eight excerpts without them (a dated dei namespace the excerpt tool missed)."""
    source = json.loads((folder / "SOURCE.json").read_text(encoding="utf-8"))
    kinds = {f["name"]: f["kind"] for f in source["source_files"]}
    for name in (f["name"] for f in source["excerpt_files"] if kinds[f["name"]] == "instance"):
        root = _parse((folder / name).read_bytes())
        found = {
            etree.QName(node).localname
            for node in root
            if isinstance(node.tag, str) and DEI.fullmatch(etree.QName(node).namespace or "")
        }
        assert {"DocumentFiscalYearFocus", "DocumentFiscalPeriodFocus"} <= found, name


def test_each_case_of_cases_json_has_its_folder() -> None:
    cases = json.loads((GOLDEN / "cases.json").read_text(encoding="utf-8"))["cases"]
    assert sorted(cases) == [p.name for p in _case_folders()]


def test_the_committed_taxonomy_files_are_exactly_the_closures_sec_files() -> None:
    """tests/golden/taxonomy/ (5c choice 7): closure.txt and the SEC-hosted files it lists, each
    byte for byte as listed; no FASB or XBRL International file is ever committed."""
    folder = GOLDEN / "taxonomy"
    if not folder.exists():
        pytest.skip("no closure yet")
    listed = {}
    for line in (folder / "closure.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            url, _family, size, sha = line.split("\t")
            if urlsplit(url).hostname == "xbrl.sec.gov":
                scheme, rest = url.split("://", 1)
                listed[f"{scheme}/{rest}"] = (int(size), sha)
    present = {
        p.relative_to(folder).as_posix(): (
            p.stat().st_size,
            hashlib.sha256(p.read_bytes()).hexdigest(),
        )
        for p in folder.rglob("*")
        if p.is_file() and p.name != "closure.txt"
    }
    assert present == listed


def test_every_closure_file_is_in_the_trusted_manifest() -> None:
    """closure.txt's hashes are the store's manifest's (deploy/taxonomies/MANIFEST.sha256, the
    trusted baseline, 5c choice 7, control 2): a closure cannot name a file the manifest lacks."""
    closure = GOLDEN / "taxonomy" / "closure.txt"
    if not closure.exists():
        pytest.skip("no closure yet")
    manifest = {}
    baseline = ROOT / "deploy" / "taxonomies" / "MANIFEST.sha256"
    for line in baseline.read_text(encoding="utf-8").splitlines():
        sha, _, relative = line.partition("  ")
        manifest[relative] = sha
    mismatched = []
    for line in closure.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            url, _family, _size, sha = line.split("\t")
            scheme, rest = url.split("://", 1)
            if manifest.get(f"{scheme}/{rest}") != sha:
                mismatched.append(url)
    assert mismatched == []


def test_the_lint_refuses_what_it_should(tmp_path: Path) -> None:
    local = {"a.xsd"}
    assert _reference_problem("https://evil.invalid/x.xsd", local)
    assert _reference_problem("https://xbrl.fasb.org:8443/x.xsd", local)
    assert _reference_problem("../a.xsd", local)
    assert _reference_problem("a.xsd#x", local) is None
    assert _reference_problem("https://xbrl.fasb.org/us-gaap/2025/x.xsd", local) is None
    assert _hidden("a" + chr(0x202E) + "b")
    sample = (
        b'<r xmlns:x="http://www.w3.org/1999/xlink" xml:base="https://e.invalid/"><!-- c --></r>'
    )
    path = tmp_path / "sample.xml"
    path.write_bytes(sample)
    found = _xml_problems(path, local)
    assert "xml:base" in found and "a comment, a processing instruction or an entity" in found
    path.write_bytes(b'<!DOCTYPE r [<!ENTITY e "x">]><r>&e;</r>')
    assert _xml_problems(path, local) == ["a DOCTYPE or an entity declaration"]
