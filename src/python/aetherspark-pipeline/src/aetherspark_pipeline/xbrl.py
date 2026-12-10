"""An instance's facts, read by Arelle offline (data-plane.md, sections 2 and 4; PR 4b1). Runs in
the child process only (child.py), after the pre-parse and the reference check.

Arelle resolves the filing's own files in the job folder and every taxonomy file in the read-only
store (taxonomies.py) and never goes online; a taxonomy file missing there fails the job with its
URL. Afterwards every document Arelle loaded must be an XML file of the job (.xml or .xsd, which
the pre-parse checked) or a taxonomy URL, or the job fails: a second guard behind the reference
check, should Arelle reach a job file that the check let through (#136).

Any Arelle error fails the job with its message (the owner's choice of 2026-11-21), but one: a
value that does not fit its type (`xmlSchema:valueError`) on a non-numeric fact outside dei. Such
a fact never becomes a row, so it is counted, not fatal (the owner's choice of 2026-11-22, after
Wells Fargo's 10-K for 2020 wrote "one year" where a duration belongs). A value error on a numeric
fact, a dei fact, a context or a unit still fails the job.

Each numeric, non-nil fact becomes a row: the concept, the unit, the exact value, `decimals`, the
period read from the filing's own XML (Arelle reports a date-only end as the next midnight), and
the sorted dimensions. The fiscal year and period come from the filing's dei facts.

**Names (P4a 5a, the owner's decision of 2026-12-10, replacing decision D of 2026-11-21, "the
concept as reported"):** a name in a standard namespace gets that namespace's fixed prefix
(`us-gaap:`, `dei:`, `srt:`, `iso4217:`, `xbrli:`, `utr:`, the SEC's other taxonomies by their own
name), whatever prefix the filing declared; a company's own names keep the filing's prefix. So
one unit or concept has one name across filings: until 2020 many filings wrote `xbrli:shares`,
later ones `shares` (measured 2026-12-10). Concepts, units, axes and explicit members alike.

**The same fact twice (5a):** facts with the same concept, context and unit are grouped by
Arelle's own duplicate rule (XBRL Duplicates: values consistent within their `decimals`' rounding,
equal where the `decimals` are equal). A consistent group gives one row, its most precise value
that can be stored exactly; an inconsistent group gives none, and is kept out as an anomaly with
every value. Before 5a every group with two different values was left out, also "1,234,567" and
"1.2 billion" for the same line (17,607 facts in 1,435 filings, measured 2026-12-10).

**Kept out:** a value with more than six decimal places, or too large for Decimal(38, 6), and an
inconsistent group, each with its context and values as reported (`Parsed.kept_out`, at most
`MAX_KEPT_OUT` of them, the rest counted); the loader records them as anomalies.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .child import XML_SUFFIXES
from .taxonomies import HOSTS

INSTANCE = "{http://www.xbrl.org/2003/instance}"
DEI = "http://xbrl.sec.gov/dei/"
MAX_PLACES = 6
LIMIT = Decimal(10) ** 32  # Decimal(38, 6): 32 digits before the point
VALUE_ERROR = "xmlSchema:valueError"
MAX_KEPT_OUT = 2000  # kept-out records per filing in the report; the rest are counted
MAX_VALUE_TEXT = 64  # characters of a kept-out value kept in its record
MAX_VALUES = 100  # values per kept-out record; the rest are counted in `more_values`
MAX_NAME_TEXT = 256  # characters of a dimension's axis or member in a kept-out record
MAX_KEPT_OUT_BYTES = 4 * 1024 * 1024  # the kept-out records' size in the report, about
# Prefixes only a standard namespace may carry; a company's own namespace declared with one of them
# gets `ext-` before it, so its names never pass for a standard taxonomy's (5a, security review)
RESERVED_PREFIXES = frozenset(
    {
        "iso4217",
        "xbrli",
        "utr",
        "us-gaap",
        "srt",
        "dei",
        "country",
        "currency",
        "exch",
        "naics",
        "sic",
        "stpr",
        "invest",
        "ecd",
        "cyd",
        "snj",
    }
)

# Standard namespaces and their fixed prefixes (5a). The yearly ones by pattern: the FASB's
# (us-gaap, srt) and the SEC's (dei, country, currency, exch, naics, sic, stpr, ...) by their name.
FIXED_PREFIXES = {
    "http://www.xbrl.org/2003/iso4217": "iso4217",
    "http://www.xbrl.org/2003/instance": "xbrli",
    "http://www.xbrl.org/2009/utr": "utr",
}
# A year, a date or a quarter after it: `dei/2024`, `dei/2014-01-31`, and the quarterly releases
# measured on 2026-12-10 (`dei/....q4` in 141 filings, `us-gaap-sup/....q3`, `srt-sup/....q3`)
YEARLY = re.compile(
    r"^http://(?:fasb\.org|xbrl\.sec\.gov)/([a-z][a-z0-9-]*)/\d{4}(?:-\d\d-\d\d|q[1-4])?$"
)


class LoadFailed(Exception):
    """Arelle could not load the filing as it stands; the message says why (no file content)."""


@dataclass
class Parsed:
    rows: list[dict[str, Any]] = field(default_factory=list)
    nil: int = 0
    non_numeric: int = 0
    too_precise: int = 0
    too_large: int = 0
    no_period: int = 0
    invalid_non_numeric: int = 0
    duplicates: int = 0  # facts dropped as consistent duplicates of a row
    inconsistent: int = 0  # facts kept out in inconsistent groups
    kept_out: list[dict[str, Any]] = field(default_factory=list)
    kept_out_more: int = 0  # kept-out records beyond MAX_KEPT_OUT or the byte budget, counted
    kept_out_bytes: int = 0  # the kept-out records' JSON size so far
    fiscal_year: int | None = None
    fiscal_period: str | None = None
    # dei:EntityCentralIndexKey (4c2): in the contexts without dimensions, and per co-registrant
    # member (the one dimension of the context that states it); the loader checks them against
    # the SEC's filers (facts.py)
    default_ciks: set[int] = field(default_factory=set)
    member_ciks: dict[tuple[str, str], int] = field(default_factory=dict)


MAX_CIK = 4294967295  # research.facts.cik is UInt32


def cik_of(text: object) -> int:
    """A stated CIK: 1 to 10 digits, not 0, at most 4294967295; anything else fails the job."""
    value = str(text).strip()
    if not (1 <= len(value) <= 10 and value.isascii() and value.isdigit()):
        raise LoadFailed(f"dei:EntityCentralIndexKey {value[:20]!r} is not a CIK")
    cik = int(value)
    if not 0 < cik <= MAX_CIK:
        raise LoadFailed(f"dei:EntityCentralIndexKey {value!r} is out of range")
    return cik


def _text_date(context: Any, tag: str) -> dt.date | None:
    element = next(context.iter(f"{INSTANCE}{tag}"), None)
    if element is None or not (element.text or "").strip():
        return None
    return dt.date.fromisoformat(element.text.strip()[:10])


def prefix_for(namespace: str | None, declared: str | None) -> str | None:
    """The prefix a name gets: a standard namespace's fixed one, else the filing's own."""
    if namespace:
        fixed = FIXED_PREFIXES.get(namespace)
        if fixed:
            return fixed
        yearly = YEARLY.match(namespace)
        if yearly:
            return yearly.group(1)
    if declared and declared in RESERVED_PREFIXES:
        return f"ext-{declared}"
    return declared or None


def name(qname: Any) -> str:
    """A QName as `prefix:local` with the canonical prefix (5a)."""
    prefix = prefix_for(qname.namespaceURI, qname.prefix)
    return f"{prefix}:{qname.localName}" if prefix else str(qname.localName)


def _unit(fact: Any) -> str:
    numerators, denominators = fact.unit.measures
    unit = "*".join(sorted(name(q) for q in numerators))
    if denominators:
        unit += "/" + "*".join(sorted(name(q) for q in denominators))
    return unit


def _dimensions(context: Any) -> list[tuple[str, str]]:
    pairs = []
    for axis, value in context.qnameDims.items():
        if value.isExplicit:
            member = name(value.memberQname)
        else:
            member = " ".join("".join(value.typedMember.itertext()).split())
        pairs.append((name(axis), member))
    return sorted(pairs)


def _allowed(url: str, folder: Path) -> bool:
    """A taxonomy URL, or an XML file of the job, the only kind the pre-parse checked."""
    parts = urlsplit(url)
    if parts.scheme in ("http", "https"):
        return parts.hostname in HOSTS
    try:
        path = Path(url)
        return path.resolve().parent == folder.resolve() and path.name.lower().endswith(
            XML_SUFFIXES
        )
    except (OSError, ValueError):
        return False


def load(folder: Path, instance: str, store: Path) -> Parsed:
    """The instance's facts; Arelle offline, its cache the taxonomy store, nothing persistent."""
    from arelle import Cntlr

    controller = Cntlr.Cntlr(logFileName="logToBuffer", disable_persistent_config=True)
    controller.webCache.workOffline = True
    controller.webCache.cacheDir = str(store)
    try:
        model = controller.modelManager.load(str(folder / instance))
        if model is None:
            raise LoadFailed(f"{instance}: Arelle did not load it")
        outside = sorted(u for u in model.urlDocs if not _allowed(u, folder))
        if outside:
            raise LoadFailed(
                f"loaded a document that is neither an XML file of the job nor a taxonomy file: "
                f"{outside[0]}"
            )
        tolerated = 0
        if model.errors:
            problem, tolerated = _errors(controller, model)
            if problem:
                raise LoadFailed(f"{instance}: {problem}")
        parsed = _facts(model)
        parsed.invalid_non_numeric = tolerated
        return parsed
    finally:
        controller.close()


def _errors(controller: Any, model: Any) -> tuple[str | None, int]:
    """The first error that fails the job (None if none does) and how many were tolerated.
    `model.errors` holds every captured code, also those below ERROR (an inconsistency, a
    failed assertion) and codes recorded without an ERROR log line; each must be a tolerated
    value error, one for each tolerated ERROR line, or the job fails."""
    handler = controller.logHandler
    records = getattr(handler, "logRecordBuffer", None) or []
    errors = [r for r in records if r.levelname in ("ERROR", "CRITICAL")]
    for record in errors:
        if not _tolerated(model, record):
            return " ".join(str(record.getMessage()).split())[:300], 0
    codes = list(model.errors)
    other = next((c for c in codes if c != VALUE_ERROR), None)
    if other is not None:
        return f"Arelle reported {str(other)[:100]}", 0
    if not errors or len(errors) != len(codes):
        return "Arelle reported errors", 0
    return None, len(errors)


def _tolerated(model: Any, record: Any) -> bool:
    """A value error whose every object is a non-numeric fact outside dei."""
    if getattr(record, "messageCode", None) != VALUE_ERROR:
        return False
    refs = getattr(record, "refs", None) or []
    ids = [ref.get("objectId") for ref in refs if isinstance(ref, dict)]
    if not ids or len(ids) != len(refs) or not all(isinstance(i, str) for i in ids):
        return False
    from arelle.ModelInstanceObject import ModelFact

    for object_id in ids:
        try:
            fact = model.modelObject(object_id)
        except (AttributeError, IndexError, ValueError, TypeError):
            return False
        if not isinstance(fact, ModelFact) or fact.isNumeric or getattr(fact, "isTuple", False):
            return False
        namespace = fact.qname.namespaceURI if fact.qname is not None else None
        if not namespace or namespace.startswith(DEI):
            return False
    return True


def _stated_cik(parsed: Parsed, fact: Any) -> None:
    """Records a dei:EntityCentralIndexKey by its context: none (the parent's), or one member (a
    co-registrant's, keyed as the facts' dimensions are); one member stating two CIKs, or a CIK in
    a context of several dimensions, fails the job."""
    cik = cik_of(fact.value)
    pairs = _dimensions(fact.context)
    if not pairs:
        parsed.default_ciks.add(cik)
        return
    if len(pairs) > 1:
        raise LoadFailed(
            f"dei:EntityCentralIndexKey {cik} is stated in a context of {len(pairs)} dimensions"
        )
    known = parsed.member_ciks.setdefault(pairs[0], cik)
    if known != cik:
        raise LoadFailed(f"the member {pairs[0][1]} states two CIKs: {known}, {cik}")


def _facts(model: Any) -> Parsed:
    parsed = Parsed()
    numeric: list[Any] = []
    for fact in model.facts:
        if getattr(fact, "isTuple", False):
            continue
        qname = fact.qname
        if qname.namespaceURI and qname.namespaceURI.startswith(DEI):
            if qname.localName == "DocumentFiscalYearFocus" and fact.value:
                # A gYear, "2024"; anything else is left unset, and the loader refuses the filing
                year = str(fact.value).strip()
                if len(year) == 4 and year.isascii() and year.isdigit():
                    parsed.fiscal_year = int(year)
            elif qname.localName == "DocumentFiscalPeriodFocus" and fact.value:
                parsed.fiscal_period = str(fact.value).strip()
            elif qname.localName == "EntityCentralIndexKey" and not fact.isNil:
                _stated_cik(parsed, fact)
        if not fact.isNumeric:
            parsed.non_numeric += 1
            continue
        if fact.isNil:
            parsed.nil += 1
            continue
        if _period(fact.context) is None:
            parsed.no_period += 1  # forever, or no period at all
            continue
        numeric.append(fact)
    from arelle.ValidateDuplicateFacts import getDuplicateFactSets

    for group in getDuplicateFactSets(numeric, includeSingles=True):
        members = list(group.facts)
        if len(members) > 1 and not group.areAllConsistent:
            parsed.inconsistent += len(members)
            _keep_out(parsed, "inconsistent-duplicates", members)
            continue
        # The most precise value first; the first that can be stored exactly becomes the row
        ranked = sorted(members, key=lambda f: _rank(_decimals(f)), reverse=True)
        chosen: tuple[Any, Decimal] | None = None
        for candidate in ranked:
            value, problem = _value(candidate)
            if problem is None and value is not None:
                chosen = (candidate, value)
                break
            if problem == "too-large":
                parsed.too_large += 1
            else:
                parsed.too_precise += 1
            _keep_out(parsed, problem or "too-precise", [candidate])
        if chosen is None:
            continue
        parsed.duplicates += len(members) - 1 - (ranked.index(chosen[0]))
        parsed.rows.append(_row(*chosen))
    return parsed


def _rank(decimals: float | int | None) -> float:
    """A fact's precision for choosing among consistent duplicates: INF (exact) ranks highest."""
    return float("inf") if decimals is None else float(decimals)


def _period(context: Any) -> tuple[dt.date, dt.date] | None:
    if context.isInstantPeriod:
        start = end = _text_date(context, "instant")
    else:
        start, end = _text_date(context, "startDate"), _text_date(context, "endDate")
    if start is None or end is None:
        return None
    return start, end


def _value(fact: Any) -> tuple[Decimal | None, str | None]:
    """The fact's exact value, or why it cannot be stored: "too-precise" (more than six decimal
    places, or not a plain number) or "too-large" (Decimal(38, 6))."""
    try:
        value = Decimal(str(fact.value).strip())
    except InvalidOperation:
        return None, "too-precise"
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        return None, "too-precise"  # NaN, infinity
    if exponent < 0 and -exponent > MAX_PLACES:
        return None, "too-precise"
    if abs(value) >= LIMIT:
        return None, "too-large"
    return value, None


def _decimals(fact: Any) -> int | None:
    return None if str(fact.decimals).strip() in ("INF", "", "None") else int(fact.decimals)


def _context(fact: Any) -> dict[str, Any]:
    period = _period(fact.context)
    if period is None:  # facts without a period never reach here (_facts)
        raise LoadFailed("a fact without a period reached the rows")
    return {
        "concept": name(fact.qname),
        "unit": _unit(fact),
        "period_start": period[0].isoformat(),
        "period_end": period[1].isoformat(),
        "dimensions": _dimensions(fact.context),
    }


def _row(fact: Any, value: Decimal) -> dict[str, Any]:
    context = _context(fact)
    return {
        "concept": context["concept"],
        "unit": context["unit"],
        "value": str(value),
        "decimals": _decimals(fact),
        "period_start": context["period_start"],
        "period_end": context["period_end"],
        "dimensions": context["dimensions"],
    }


def _keep_out(parsed: Parsed, rule: str, facts: list[Any]) -> None:
    """A kept-out record: the context and the values as reported, bounded: a long value or
    dimension name cut, at most MAX_VALUES values (the rest counted), and the records together
    within MAX_KEPT_OUT and about MAX_KEPT_OUT_BYTES (the rest counted in `kept_out_more`)."""
    if len(parsed.kept_out) >= MAX_KEPT_OUT or parsed.kept_out_bytes >= MAX_KEPT_OUT_BYTES:
        parsed.kept_out_more += 1
        return
    record = _context(facts[0])
    record["dimensions"] = [
        [axis[:MAX_NAME_TEXT], member[:MAX_NAME_TEXT]] for axis, member in record["dimensions"]
    ]
    record["rule"] = rule
    values = sorted(
        ({"value": str(f.value).strip()[:MAX_VALUE_TEXT], "decimals": _decimals(f)} for f in facts),
        key=lambda v: (v["value"], -1000 if v["decimals"] is None else v["decimals"]),
    )
    record["facts"] = values[:MAX_VALUES]
    record["more_values"] = max(0, len(values) - MAX_VALUES)
    parsed.kept_out_bytes += len(json.dumps(record))
    parsed.kept_out.append(record)
