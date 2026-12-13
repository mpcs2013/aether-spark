"""The golden set's excerpt tool (docs/architecture/data-plane.md, 5c choices 1 and 8).

Runs only inside the hardened pipeline image (tools/golden_excerpt.sh starts it: no network, a
read-only root, the raw folder read-only, an empty scratch folder its only writable path), because
it parses untrusted filings. Three commands:

  survey   the raw-file cases (c18, c22-c25): for each, the latest filing whose instance shows the
           case's property; prints the case and the accession number only, never a value
  excerpt  one case from tests/golden/cases.json: the facts its selectors name, every dei fact, and
           exactly the contexts and units they use, rewritten clean (no DOCTYPE, entities,
           processing instructions or comments; references only within the case or to a taxonomy
           host), the filing's own schema cleaned the same way, its SOURCE.json, and the filing's
           visible financial-statement tables as plain text in a work folder that is never committed

Every source file is hashed against the filing's contract (ingest_ops.job_runs.contract, exported
by the owner) before it is read. Any file over 1 MB, any refused reference and any missing table
fails the case with its reason.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from lxml import etree, html

XBRLI = "http://www.xbrl.org/2003/instance"
LINK = "http://www.xbrl.org/2003/linkbase"
XLINK = "http://www.w3.org/1999/xlink"
XBRLDI = "http://xbrl.org/2006/xbrldi"
XSD = "http://www.w3.org/2001/XMLSchema"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
UTR = "http://www.xbrl.org/2009/utr"
XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
TAXONOMY_HOSTS = frozenset({"xbrl.fasb.org", "xbrl.sec.gov", "www.xbrl.org"})
PLAIN = re.compile(r"[A-Za-z0-9._-]+")
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
# dei's namespaces: a year (`dei/2025`), a quarterly release (`dei/2021q4`) or, before 2021, a date
# (`dei/2019-01-31`); the pipeline reads them all (xbrl.py, DEI)
DEI = re.compile(r"http://xbrl\.sec\.gov/dei/\d{4}(q\d|-\d{2}-\d{2})?")
NAMESPACE = re.compile(r"https?://[\x21-\x7e]{1,200}")
FORM = re.compile(r"[A-Z0-9/-]{1,12}")
KNOWN_AT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
SHA256 = re.compile(r"[0-9a-f]{64}")
KINDS = frozenset({"primary", "instance", "schema", "linkbase"})
MAX_SOURCE_BYTES = 64 * 1024 * 1024  # the child's limit (child.py)
MAX_OUT_BYTES = 1024 * 1024  # ADR-0015's limit per file under tests/golden/
MAX_TABLES_BYTES = 256 * 1024
MAX_CELL = 120
MAX_DEI_TEXT = 2000
MAX_DEPTH = 256
DEFAULT_CAP = 40
LINKBASE = re.compile(r".*_(cal|def|lab|pre|ref)\.xml$")
# The anchors every excerpt keeps when asked: a few statement lines without dimensions
# The dei text facts the pipeline reads (xbrl.py) and the document type; other dei text (cover-page
# notes, addresses, an amendment's explanation) is dropped and counted, while numeric dei facts
# (the float, the shares outstanding) are kept like any number
DEI_READ = frozenset(
    {
        "DocumentFiscalYearFocus",
        "DocumentFiscalPeriodFocus",
        "EntityCentralIndexKey",
        "DocumentType",
    }
)
ANCHORS = (
    "us-gaap:Assets",
    "us-gaap:LiabilitiesAndStockholdersEquity",
    "us-gaap:Revenues",
    "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
    "us-gaap:NetIncomeLoss",
    "us-gaap:CashAndCashEquivalentsAtCarryingValue",
)
STATEMENT_WORDS = {
    "balance sheet": ("total assets", "total liabilities"),
    "income statement": ("net income", "net loss", "total revenue", "revenues", "net sales"),
    "cash flows": ("operating activities", "investing activities"),
    # the second spelling with a typographic apostrophe, as many filings write it
    "equity": (
        "stockholders' equity",
        "shareholders' equity",
        "stockholders" + chr(0x2019) + " equity",
    ),
}


class Refused(Exception):
    """The case cannot be cut safely or as asked; nothing is written for it."""


def shown(text: str) -> str:
    """A message safe to print: every character outside plain printable ASCII becomes '?', cut to
    200 characters. Only the tool's own messages (Refused) are printed this way; other errors are
    named by their type and line, never by their text, which can quote the filing."""
    return re.sub(r"[^\x20-\x7e]", "?", text)[:200]


def problem(error: Exception) -> str:
    if isinstance(error, Refused):
        return shown(str(error))
    line = getattr(error, "lineno", None)
    return type(error).__name__ + (f" at line {line}" if isinstance(line, int) else "")


def hidden_characters(text: str) -> bool:
    """Control characters (other than tab and line ends) and format characters (bidi overrides,
    zero-width and tag characters), which can hide or reorder what a reader sees."""
    return any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\t\n\r" for c in text)


def limit_process() -> None:
    """The pipeline child's limits (sandbox.py), soft equal to hard so they cannot be raised."""
    if sys.platform == "win32":
        return
    import resource  # Linux only, like the container the tool runs in

    for which, value in (
        (resource.RLIMIT_AS, 3 * 1024**3),
        (resource.RLIMIT_CPU, 1800),
        (resource.RLIMIT_FSIZE, 2 * 1024**2),
        (resource.RLIMIT_NOFILE, 64),
    ):
        resource.setrlimit(which, (value, value))


# --- parsing, as the pipeline's child parses -----------------------------------------------------


class _Nothing(etree.Resolver):  # type: ignore[misc] # lxml is untyped
    def resolve(self, url: str, public_id: str | None, context: object) -> object:
        return self.resolve_string("", context)


def _parser() -> etree.XMLParser:
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=True,
        collect_ids=False,
        remove_comments=False,
        remove_pis=False,
    )
    parser.resolvers.add(_Nothing())
    return parser


def _depth(root: etree._Element) -> int:
    depth = deepest = 0
    for event, _ in etree.iterwalk(root, events=("start", "end")):
        depth += 1 if event == "start" else -1
        deepest = max(deepest, depth)
    return deepest


def read_bounded(path: Path) -> bytes:
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise Refused(f"{path.name}: larger than {MAX_SOURCE_BYTES} bytes")
    return path.read_bytes()


def parse_xml(name: str, data: bytes) -> etree._ElementTree:
    """From the bytes, never the file name: given a name, lxml asks the resolver for the document
    itself, and the resolver answers every request with nothing. A DOCTYPE, an entity declaration
    or a UTF-16 file is refused before the parser sees it."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise Refused(f"{name}: holds a DOCTYPE or an entity declaration")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise Refused(f"{name}: UTF-16, not read")
    tree = etree.fromstring(data, _parser()).getroottree()
    if _depth(tree.getroot()) > MAX_DEPTH:
        raise Refused(f"{name}: nested deeper than {MAX_DEPTH}")
    return tree


# --- facts, contexts and units --------------------------------------------------------------------


@dataclass(frozen=True)
class Fact:
    element: etree._Element
    name: str  # prefix:local as written in the instance's own declarations
    namespace: str
    context: str
    unit: str | None
    decimals: str | None
    value: str
    nil: bool

    @property
    def is_dei(self) -> bool:
        """By its namespace, which the SEC fixes, never by the prefix the filing chooses."""
        return bool(DEI.fullmatch(self.namespace))


def _prefixed(element: etree._Element) -> str:
    qname = etree.QName(element)
    prefix = next(
        (p for p, ns in (element.nsmap or {}).items() if ns == qname.namespace and p), None
    )
    return f"{prefix}:{qname.localname}" if prefix else qname.localname


def facts_of(root: etree._Element) -> list[Fact]:
    found = []
    for element in root:
        if not isinstance(element.tag, str) or element.get("contextRef") is None:
            continue
        found.append(
            Fact(
                element=element,
                name=_prefixed(element),
                namespace=etree.QName(element).namespace or "",
                context=element.get("contextRef"),
                unit=element.get("unitRef"),
                decimals=element.get("decimals"),
                value=(element.text or "").strip(),
                nil=element.get(f"{{{XSI}}}nil") == "true",
            )
        )
    return found


def contexts_of(root: etree._Element) -> dict[str, etree._Element]:
    return {c.get("id"): c for c in root.iter(f"{{{XBRLI}}}context") if c.get("id")}


def units_of(root: etree._Element) -> dict[str, etree._Element]:
    return {u.get("id"): u for u in root.iter(f"{{{XBRLI}}}unit") if u.get("id")}


def context_key(context: etree._Element) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    """A context's period and dimensions, comparable across filings (not its id)."""
    period = context.find(f"{{{XBRLI}}}period")
    texts = (
        [(etree.QName(p).localname, (p.text or "").strip()) for p in period]
        if period is not None
        else []
    )
    start = next((t for n, t in texts if n in ("startDate", "instant")), "")
    end = next((t for n, t in texts if n in ("endDate", "instant")), "")
    dims = sorted(
        (m.get("dimension") or "", (m.text or "").strip())
        for m in context.iter(f"{{{XBRLDI}}}explicitMember", f"{{{XBRLDI}}}typedMember")
    )
    return start, end, tuple(dims)


def has_dimensions(context: etree._Element | None) -> bool:
    return context is not None and any(
        True for _ in context.iter(f"{{{XBRLDI}}}explicitMember", f"{{{XBRLDI}}}typedMember")
    )


def _number(value: str) -> Decimal | None:
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _rounded(value: Decimal, decimals: str | None) -> Decimal:
    if decimals in (None, "INF"):
        return value
    return value.quantize(Decimal(1).scaleb(-int(decimals)), rounding=ROUND_HALF_EVEN)


def duplicate_groups(facts: list[Fact]) -> dict[tuple[str, str, str | None], list[Fact]]:
    groups: dict[tuple[str, str, str | None], list[Fact]] = {}
    for fact in facts:
        if fact.unit is not None and not fact.nil:
            groups.setdefault((fact.name, fact.context, fact.unit), []).append(fact)
    return {k: v for k, v in groups.items() if len(v) > 1}


def consistent(group: list[Fact]) -> bool:
    """XBRL's duplicate rule, simply: equal once each is rounded to the coarsest decimals."""
    numbers = [_number(f.value) for f in group]
    if any(n is None for n in numbers):
        return False
    coarsest = min(
        (int(f.decimals) for f in group if f.decimals not in (None, "INF")), default=None
    )
    places = None if coarsest is None else str(coarsest)
    return len({_rounded(n, places) for n in numbers if n is not None}) == 1


def too_precise(fact: Fact) -> bool:
    return fact.unit is not None and "." in fact.value and len(fact.value.split(".", 1)[1]) > 6


# --- survey ---------------------------------------------------------------------------------------


def _instances(raw: Path) -> Iterator[tuple[str, Path]]:
    """Every stored instance, the latest accession numbers first (their year, then the rest)."""
    found = []
    for cik in raw.iterdir():
        if not cik.is_dir() or not cik.name.isdigit():
            continue
        for acc in cik.iterdir():
            if not acc.is_dir() or not ACCESSION.fullmatch(acc.name):
                continue
            for f in acc.iterdir():
                if (
                    f.suffix == ".xml"
                    and not LINKBASE.match(f.name)
                    and f.name != "FilingSummary.xml"
                ):
                    found.append((acc.name, f))
    found.sort(key=lambda item: (item[0][11:13], item[0]), reverse=True)
    yield from found


def _survey_tests(root: etree._Element) -> set[str]:
    hits = set()
    facts = facts_of(root)
    groups = duplicate_groups(facts)
    if any(
        consistent(g) and len({f.decimals for f in g}) > 1 and len({f.value for f in g}) > 1
        for g in groups.values()
    ):
        hits.add("c18-consistent-pair")
    for measure in root.iter(f"{{{XBRLI}}}measure"):
        text = (measure.text or "").strip()
        prefix = text.partition(":")[0]
        namespace = (measure.nsmap or {}).get(prefix)
        if text == "xbrli:shares":
            hits.add("c22-xbrli-shares")
        if prefix == "utreg" and namespace == UTR:
            hits.add("c23-utreg")
    namespaces = {
        ns for el in root.iter() if isinstance(el.tag, str) for ns in (el.nsmap or {}).values()
    }
    if any(re.fullmatch(r"http://xbrl\.sec\.gov/dei/\d{4}q\d", ns) for ns in namespaces):
        hits.add("c24-dei-quarterly")
    if any(f.nil and f.unit is not None for f in facts):
        hits.add("c25-nil")
    return hits


def survey(raw: Path, wanted: Iterable[str]) -> dict[str, str]:
    left = set(wanted)
    found: dict[str, str] = {}
    for accession, path in _instances(raw):
        if not left:
            break
        # Any failure skips the file without a word: the survey prints identifiers only, and one
        # crafted file must not end it
        try:
            hits = _survey_tests(parse_xml(path.name, read_bounded(path)).getroot())
        except Exception:  # noqa: S112 - see above
            continue
        for case in hits & left:
            found[case] = accession
            left.discard(case)
    return found


# --- the excerpt ----------------------------------------------------------------------------------


@dataclass
class Selection:
    facts: list[Fact] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    dei_text_dropped: int = 0


def _anchor_facts(facts: list[Fact], contexts: dict[str, etree._Element]) -> list[Fact]:
    """The anchor items without dimensions at their own latest period end; if the filing states
    none of them, up to ten items without dimensions at its latest period end."""

    def plain(f: Fact) -> bool:
        return f.context in contexts and not has_dimensions(contexts[f.context]) and not f.is_dei

    anchors = [f for f in facts if f.name in ANCHORS and plain(f) and f.unit is not None]
    pool = anchors or [f for f in facts if plain(f) and f.unit is not None and not f.nil]
    if not pool:
        return []
    latest = max(context_key(contexts[f.context])[1] for f in pool)
    picked = [f for f in pool if context_key(contexts[f.context])[1] == latest]
    return picked if anchors else picked[:10]


def select(
    selectors: list[dict[str, Any]],
    facts: list[Fact],
    contexts: dict[str, etree._Element],
    other: list[Fact] | None,
    other_contexts: dict[str, etree._Element] | None,
) -> Selection:
    chosen: dict[int, Fact] = {}
    names = []
    for selector in selectors:
        kind, cap = selector["kind"], int(selector.get("cap", DEFAULT_CAP))
        picked: list[Fact] = []
        if kind == "anchors":
            picked = _anchor_facts(facts, contexts)
        elif kind == "concept":
            picked = [
                f
                for f in facts
                if f.name == selector["name"]
                and (not selector.get("nodims") or not has_dimensions(contexts.get(f.context)))
            ]
        elif kind == "axis":
            picked = [
                f
                for f in facts
                if f.context in contexts
                and any(d == selector["name"] for d, _ in context_key(contexts[f.context])[2])
            ]
        elif kind == "nil":
            picked = [f for f in facts if f.nil and f.unit is not None]
        elif kind == "too-precise":
            picked = [f for f in facts if too_precise(f)]
        elif kind in ("consistent-duplicates", "inconsistent-duplicates"):
            want = kind == "consistent-duplicates"
            for group in duplicate_groups(facts).values():
                if consistent(group) == want and (not want or len({f.value for f in group}) > 1):
                    picked.extend(group)
        elif kind == "unit-prefix":
            prefix = selector["name"] + ":"
            units = {
                u
                for u, el in units_of(facts[0].element.getparent()).items()
                if any(
                    (m.text or "").strip().startswith(prefix)
                    for m in el.iter(f"{{{XBRLI}}}measure")
                )
            }
            picked = [f for f in facts if f.unit in units]
        elif kind == "differs-from":
            if other is None or other_contexts is None:
                raise Refused("differs-from needs the other filing (compare)")
            theirs = {
                (f.name, context_key(other_contexts[f.context]), f.unit): f.value
                for f in other
                if f.context in other_contexts
            }
            picked = [
                f
                for f in facts
                if f.context in contexts
                and theirs.get((f.name, context_key(contexts[f.context]), f.unit), f.value)
                != f.value
            ]
        elif kind == "scale-against":
            # 5b's scale rule: the same context in the other filing, 1,000 or 1,000,000 times apart
            if other is None or other_contexts is None:
                raise Refused("scale-against needs the other filing (compare)")
            theirs = {
                (f.name, context_key(other_contexts[f.context]), f.unit): _number(f.value)
                for f in other
                if f.context in other_contexts and not f.nil
            }
            for f in facts:
                mine = _number(f.value)
                ref = (
                    theirs.get((f.name, context_key(contexts[f.context]), f.unit))
                    if f.context in contexts
                    else None
                )
                if mine and ref:
                    ratio = abs(mine) / abs(ref)
                    if any(
                        Decimal("0.999") * k <= ratio <= Decimal("1.001") * k
                        for k in (
                            Decimal(1000),
                            Decimal(1000000),
                            Decimal("0.001"),
                            Decimal("0.000001"),
                        )
                    ):
                        picked.append(f)
        else:
            raise Refused(f"unknown selector {kind}")
        if not picked and not selector.get("optional"):
            raise Refused(f"selector {kind} {selector.get('name', '')} found nothing")
        for fact in picked[:cap]:
            chosen[id(fact.element)] = fact
        label = f"{kind}:{selector['name']}" if "name" in selector else kind
        names.append(f"{label} ({min(len(picked), cap)} of {len(picked)})")
    dropped = 0
    for fact in facts:
        if not fact.is_dei:
            continue
        if fact.unit is None and etree.QName(fact.element).localname not in DEI_READ:
            dropped += 1
            continue
        if len(fact.value) > MAX_DEI_TEXT:
            raise Refused(f"a dei fact longer than {MAX_DEI_TEXT} characters")
        chosen[id(fact.element)] = fact
    position = {id(f.element): i for i, f in enumerate(facts)}
    ordered = sorted(chosen.values(), key=lambda f: position[id(f.element)])
    return Selection(ordered, names, dropped)


def _check_reference(ref: str, local: set[str], where: str) -> None:
    parts = urlsplit(ref)
    if parts.scheme in ("http", "https"):
        try:
            port = parts.port
        except ValueError:
            port = -1
        if parts.hostname not in TAXONOMY_HOSTS:
            raise Refused(f"{where}: a reference outside the taxonomy hosts")
        if parts.username is not None or port is not None or parts.query:
            raise Refused(f"{where}: a taxonomy reference with a user, a port or a query")
        return
    if parts.scheme or parts.netloc or ref not in local or not PLAIN.fullmatch(ref):
        raise Refused(
            f"{where}: a reference that is neither the case's own file nor a taxonomy host"
        )


def _no_dtd_or_entities(tree: etree._ElementTree, name: str) -> None:
    if tree.docinfo.doctype or tree.docinfo.internalDTD is not None:
        raise Refused(f"{name}: holds a DOCTYPE")
    if any(True for _ in tree.getroot().iter(etree.Entity)):
        raise Refused(f"{name}: holds an entity")


SCHEMA_LOCATIONS = frozenset(f"{{{XSD}}}{n}" for n in ("import", "include", "redefine", "override"))


def _vet(root: etree._Element, local: set[str]) -> None:
    """The last check before a tree is written to the repository: no xml:base, no xsi attribute
    but xsi:nil, every xlink:href and schemaLocation within the case or to a taxonomy host, every
    namespace a plain http(s) address, and no hidden characters in any text or attribute."""
    for element in root.iter():
        if not isinstance(element.tag, str):
            raise Refused("a node that is not an element (an entity, a comment or an instruction)")
        for namespace in (element.nsmap or {}).values():
            if not NAMESPACE.fullmatch(namespace or ""):
                raise Refused("a namespace that is not a plain http(s) address")
        for attr, value in element.attrib.items():
            if attr == XML_BASE:
                raise Refused("an xml:base attribute")
            if attr.startswith(f"{{{XSI}}}") and attr != f"{{{XSI}}}nil":
                raise Refused("an xsi attribute other than xsi:nil")
            if hidden_characters(value):
                raise Refused("an attribute holding hidden characters")
            if attr == f"{{{XLINK}}}href":
                document = value.split("#", 1)[0]
                if document:  # an href within the same file has no document part
                    _check_reference(document, local, "an xlink:href")
            if attr == "schemaLocation" and element.tag in SCHEMA_LOCATIONS:
                _check_reference(value, local, "a schemaLocation")
        for text in (element.text, element.tail):
            if text and hidden_characters(text):
                raise Refused("text holding hidden characters")


def _strip_comments_and_pis(root: etree._Element) -> None:
    for node in list(root.iter(etree.Comment, etree.ProcessingInstruction)):
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)


def _serialise(root: etree._Element) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def cut_instance(
    tree: etree._ElementTree, selection: Selection, schema_names: set[str]
) -> tuple[bytes, dict[str, int]]:
    old = tree.getroot()
    _no_dtd_or_entities(tree, "the instance")
    contexts, units = contexts_of(old), units_of(old)
    used_contexts = {f.context for f in selection.facts}
    used_units = {f.unit for f in selection.facts if f.unit}
    missing = (used_contexts - contexts.keys()) | (used_units - units.keys())
    if missing:
        raise Refused("a kept fact names a context or unit the instance lacks")
    new = etree.Element(old.tag, nsmap=old.nsmap)
    lang = old.get("{http://www.w3.org/XML/1998/namespace}lang")
    if lang:
        new.set("{http://www.w3.org/XML/1998/namespace}lang", lang)
    refs = list(old.iter(f"{{{LINK}}}schemaRef"))
    if not refs:
        raise Refused("the instance has no schemaRef")
    for ref in refs:
        _check_reference(ref.get(f"{{{XLINK}}}href") or "", schema_names, "schemaRef")
        new.append(_clean_copy(ref))
    # Contexts and units get short names (c1, u1, ...), and facts lose their id attributes: the
    # filing software's long random names mean nothing to the pipeline, which reads a context's
    # content, and they look like keys to a secret scanner
    context_names = {cid: f"c{n}" for n, cid in enumerate(sorted(used_contexts), start=1)}
    unit_names = {uid: f"u{n}" for n, uid in enumerate(sorted(used_units), start=1)}
    for cid, short in context_names.items():
        copy = _clean_copy(contexts[cid])
        copy.set("id", short)
        new.append(copy)
    for uid, short in unit_names.items():
        copy = _clean_copy(units[uid])
        copy.set("id", short)
        new.append(copy)
    for fact in selection.facts:
        copy = _clean_copy(fact.element)
        copy.set("contextRef", context_names[fact.context])
        if fact.unit:
            copy.set("unitRef", unit_names[fact.unit])
        copy.attrib.pop("id", None)
        new.append(copy)
    counts = {
        "facts_kept": len(selection.facts),
        "facts_total": len(facts_of(old)),
        "contexts_kept": len(used_contexts),
        "contexts_total": len(contexts),
        "units_kept": len(used_units),
        "units_total": len(units),
    }
    _vet(new, schema_names)
    return _serialise(new), counts


def _clean_copy(element: etree._Element) -> etree._Element:
    copy = etree.fromstring(etree.tostring(element), _parser())
    copy.tail = None
    _strip_comments_and_pis(copy)
    return copy


def clean_schema(
    tree: etree._ElementTree, local: set[str], keep_linkbases: bool
) -> tuple[bytes, list[str]]:
    _no_dtd_or_entities(tree, "the schema")
    root = tree.getroot()
    _strip_comments_and_pis(root)
    removed = []
    for ref in list(root.iter(f"{{{LINK}}}linkbaseRef")):
        href = ref.get(f"{{{XLINK}}}href") or ""
        if keep_linkbases and href in local:
            _check_reference(href, local, "linkbaseRef")
            continue
        removed.append(href if PLAIN.fullmatch(href) else "(a reference)")
        ref.getparent().remove(ref)
    removed.extend(_trim_embedded_linkbases(root, keep_linkbases))
    if root.get(f"{{{XSI}}}schemaLocation") is not None:
        del root.attrib[f"{{{XSI}}}schemaLocation"]
    _vet(root, local)
    return _serialise(root), removed


EMBEDDED_KEEP = 3  # extended links kept per embedded linkbase, when the case is about them


def _trim_embedded_linkbases(root: etree._Element, keep: bool) -> list[str]:
    """Linkbases written inside the schema (Microsoft's) go like separate ones, unless the case is
    about them; then their label and reference links go (one link can hold every label of the
    filing) and at most EMBEDDED_KEEP of each linkbase's other extended links stay, whole, so their
    arcs still find their locators."""
    removed = []
    for linkbase in list(root.iter(f"{{{LINK}}}linkbase")):
        if not keep:
            linkbase.getparent().remove(linkbase)
            removed.append("an embedded linkbase")
            continue
        kept = 0
        for link in list(linkbase):
            if not isinstance(link.tag, str) or etree.QName(link).namespace != LINK:
                continue
            local = etree.QName(link).localname
            if local in ("roleRef", "arcroleRef"):
                continue
            if local in ("labelLink", "referenceLink") or kept >= EMBEDDED_KEEP:
                linkbase.remove(link)
                removed.append(f"an embedded {local}")
            else:
                kept += 1
    return removed


def clean_linkbase(tree: etree._ElementTree, local: set[str]) -> bytes:
    _no_dtd_or_entities(tree, "a linkbase")
    root = tree.getroot()
    _strip_comments_and_pis(root)
    if root.get(f"{{{XSI}}}schemaLocation") is not None:
        del root.attrib[f"{{{XSI}}}schemaLocation"]
    _vet(root, local)
    return _serialise(root)


# --- the statement tables -------------------------------------------------------------------------


HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])")


def _cell(td: etree._Element) -> str:
    """A cell's visible text, hidden characters dropped, cut to MAX_CELL characters."""
    text = "".join(c for c in "".join(td.itertext()) if not hidden_characters(c))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= MAX_CELL else text[:MAX_CELL] + " [cut]"


def statement_tables(data: bytes) -> str:
    """The primary document's visible financial-statement tables as plain text: cells only (each
    at most MAX_CELL characters), no narrative, no scripts, nothing hidden, nothing followed.
    Fails when no balance sheet or income statement, or when the text exceeds 256 KiB."""
    parser = html.HTMLParser(
        no_network=True, remove_comments=True, remove_pis=True, recover=True, huge_tree=False
    )
    root = html.document_fromstring(data, parser=parser)
    # Scripts and styles are not shown; iXBRL's hidden header (ix:header, kept by the HTML parser
    # under its prefixed name) holds facts, not statements; anything styled or marked hidden is
    # not visible, so not copied
    for bad in root.xpath("//script|//style|//*[name()='ix:header']|//*[@hidden]"):
        bad.getparent().remove(bad)
    for element in list(root.iter()):
        style = element.get("style") if isinstance(element.tag, str) else None
        if style and HIDDEN_STYLE.search(style.lower()) and element.getparent() is not None:
            element.getparent().remove(element)
    blocks, kinds = [], set()
    for number, table in enumerate(root.iter("table"), start=1):
        if table.find(".//table") is not None:
            continue  # a layout table around others; its inner tables come on their own
        rows = []
        for tr in table.iter("tr"):
            cells = [_cell(td) for td in tr if td.tag in ("td", "th")]
            cells = [c for c in cells if c]
            if cells:
                rows.append(" | ".join(cells))
        text = "\n".join(rows)
        lower = text.lower()
        numbers = len(re.findall(r"\d[\d,]*\.?\d*", text))
        guessed = [k for k, words in STATEMENT_WORDS.items() if any(w in lower for w in words)]
        if guessed and numbers >= 6:
            kinds.update(guessed)
            blocks.append(f"=== table {number} ({', '.join(guessed)}) ===\n{text}")
    if not ({"balance sheet", "income statement"} & kinds):
        raise Refused("no balance sheet or income statement table found in the primary document")
    tables = "\n\n".join(blocks) + "\n"
    if len(tables.encode("utf-8")) > MAX_TABLES_BYTES:
        raise Refused("the statement tables exceed 256 KiB")
    return tables


# --- one case -------------------------------------------------------------------------------------


def _cik(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 9999999999


def _checked_contract(item: dict[str, Any]) -> dict[str, Any]:
    """The contract's fields are written into SOURCE.json and a path, so each is checked first."""
    files = item.get("files")
    filers = item.get("filers", [])
    if not (
        _cik(item.get("cik"))
        and ACCESSION.fullmatch(str(item.get("accession_no", "")))
        and FORM.fullmatch(str(item.get("form", "")))
        and KNOWN_AT.fullmatch(str(item.get("known_at", "")))
        and DATE.fullmatch(str(item.get("filed_date", "")))
        and isinstance(files, list)
        and isinstance(filers, list)
        and all(isinstance(f, dict) and _cik(f.get("cik")) for f in filers)
        and all(
            isinstance(f, dict)
            and PLAIN.fullmatch(str(f.get("name", "")))
            and not str(f.get("name", "")).startswith(".")
            and f.get("kind") in KINDS
            and isinstance(f.get("size"), int)
            and SHA256.fullmatch(str(f.get("sha256", "")))
            for f in files
        )
    ):
        raise Refused("a contract of the wrong shape")
    return item


def _contract(contracts: Path, accession: str) -> dict[str, Any]:
    if not ACCESSION.fullmatch(accession):
        raise Refused("an accession number of the wrong shape in cases.json")
    for line in contracts.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            if isinstance(item, dict) and item.get("accession_no") == accession:
                return _checked_contract(item)
    raise Refused(f"no contract for {accession} in the exported contracts")


def _source_files(raw: Path, contract: dict[str, Any]) -> dict[str, bytes]:
    """Each file read once: its bytes are hashed against the contract and are what is parsed."""
    folder = raw / str(contract["cik"]) / contract["accession_no"]
    data = {}
    for f in contract["files"]:
        path = folder / f["name"]
        if not path.is_file() or path.is_symlink():
            raise Refused(f"{f['name']}: missing from the raw folder")
        content = read_bounded(path)
        if hashlib.sha256(content).hexdigest() != f["sha256"]:
            raise Refused(f"{f['name']}: not as its contract records it")
        data[f["name"]] = content
    return data


def excerpt(case: str, spec: dict[str, Any], raw: Path, contracts: Path, out: Path) -> None:
    if not spec.get("accession_no"):
        raise Refused("not picked yet (its selection has not run)")
    contract = _contract(contracts, spec["accession_no"])
    paths = _source_files(raw, contract)  # the files' checked bytes, by name
    kinds = {f["name"]: f["kind"] for f in contract["files"]}
    target = out / case
    work = out / f"{case}.work"
    written: dict[str, bytes] = {}
    cut: dict[str, Any] = {"selectors": [], "linkbases_removed": []}
    instances = [n for n, k in kinds.items() if k == "instance"]
    if instances:
        schemas = {n for n, k in kinds.items() if k == "schema"}
        keep_lb = bool(spec.get("keep_linkbases"))
        linkbases = {n for n, k in kinds.items() if k == "linkbase"} if keep_lb else set()
        tree = parse_xml(instances[0], paths[instances[0]])
        other = other_contexts = None
        if spec.get("compare"):
            other_contract = _contract(contracts, spec["compare"])
            other_paths = _source_files(raw, other_contract)
            other_instance = next(
                (f["name"] for f in other_contract["files"] if f["kind"] == "instance"), None
            )
            if other_instance is None:
                raise Refused("the filing to compare with has no instance")
            other_root = parse_xml(other_instance, other_paths[other_instance]).getroot()
            other, other_contexts = facts_of(other_root), contexts_of(other_root)
        root = tree.getroot()
        selection = select(spec["keep"], facts_of(root), contexts_of(root), other, other_contexts)
        cut["selectors"] = selection.names
        cut["dei_text_dropped"] = selection.dei_text_dropped
        written[instances[0]], counts = cut_instance(tree, selection, schemas)
        cut.update(counts)
        cut["renamed"] = "contexts c1.., units u1.. by their sorted names; fact ids dropped"
        for name in sorted(schemas):
            written[name], removed = clean_schema(
                parse_xml(name, paths[name]), schemas | linkbases, keep_lb
            )
            cut["linkbases_removed"].extend(removed)
        for name in sorted(linkbases):
            written[name] = clean_linkbase(parse_xml(name, paths[name]), schemas | linkbases)
    else:
        cut.update(
            {
                "facts_kept": 0,
                "facts_total": 0,
                "note": "no XBRL instance: the case is the contract alone",
            }
        )
    for name, data in written.items():
        if not PLAIN.fullmatch(name):
            raise Refused("an output name of the wrong shape")
        if len(data) > MAX_OUT_BYTES:
            raise Refused(f"{name}: {len(data)} bytes, over the 1 MB limit; narrow the selectors")
    exceptions = []
    tables = None
    primary = [n for n, k in kinds.items() if k == "primary"]
    try:
        if not primary:
            raise Refused("no primary document")
        tables = statement_tables(paths[primary[0]])
    except (Refused, etree.ParserError) as refused:
        exceptions.append(
            {
                "table": problem(refused),
                "route": "the owner's choice: a browser download, recorded with its SHA-256",
            }
        )
    # Only now, with nothing refused, is anything written
    target.mkdir(parents=True)
    for name, data in written.items():
        (target / name).write_bytes(data)
    if tables is not None:
        work.mkdir(parents=True)
        (work / "tables.txt").write_text(tables, encoding="utf-8")
    source = {
        "case": case,
        "why": spec["why"],
        "accession_no": contract["accession_no"],
        "cik": contract["cik"],
        "form": contract["form"],
        "known_at": contract["known_at"],
        "filed_date": contract["filed_date"],
        "filers": [f["cik"] for f in contract.get("filers", [])],
        "selection": spec["selection"],
        "source_files": [
            {k: f[k] for k in ("name", "kind", "size", "sha256")} for f in contract["files"]
        ],
        "excerpt_files": [
            {"name": n, "size": len(d), "sha256": hashlib.sha256(d).hexdigest()}
            for n, d in sorted(written.items())
        ],
        "cut": cut,
        "table_exceptions": exceptions,
    }
    (target / "SOURCE.json").write_text(
        json.dumps(source, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="the golden set's excerpt tool (run by golden_excerpt.sh)"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("survey")
    s.add_argument("--raw", type=Path, required=True)
    e = sub.add_parser("excerpt")
    e.add_argument("--raw", type=Path, required=True)
    e.add_argument("--cases", type=Path, required=True)
    e.add_argument("--contracts", type=Path, required=True)
    e.add_argument("--out", type=Path, required=True)
    e.add_argument("names", nargs="*")
    args = parser.parse_args(argv)
    limit_process()
    if args.command == "survey":
        wanted = (
            "c18-consistent-pair",
            "c22-xbrli-shares",
            "c23-utreg",
            "c24-dei-quarterly",
            "c25-nil",
        )
        found = survey(args.raw, wanted)
        for case in wanted:
            print(f"{case}\t{found.get(case, '(none found)')}")
        return 0 if len(found) == len(wanted) else 1
    cases = json.loads(args.cases.read_text(encoding="utf-8"))["cases"]
    names = args.names or sorted(cases)
    failed = 0
    for name in names:
        if name not in cases or not PLAIN.fullmatch(name):
            print(f"{name}: not a case in cases.json")
            failed += 1
            continue
        # Any failure refuses the case and goes on with the next; its text is printed only when
        # the tool wrote it (Refused), else its type and line
        try:
            excerpt(name, cases[name], args.raw, args.contracts, args.out)
            print(f"{name}: written")
        except Exception as error:
            print(f"{name}: REFUSED: {problem(error)}")
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
