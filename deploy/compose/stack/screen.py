"""The screener (docs/architecture/screener.md; WP4b.2, first part): every company's standard
figures as known at one moment, the values derived from them, the owner's criteria, and a report.

Run by deploy/compose/stack/screen.sh, which reads the stores and hands this program its streams:
the figures (screen.sql's lines) on one file descriptor and the companies' names and tickers on
another. Twice: first with --flags-wanted, printing for each company that passes the figures whose
flags to look for; then with the flags screen.sh found (brief-flags.sql, per company) on a third
descriptor, writing the report. Which items count as each figure, and what each includes, is the
house mapping's (research.standard_items, decision 12), sent with the figures; with --gaps-fd it
prints instead what the mapping misses (screen-gaps.sql's counts, decision 13) and writes nothing.
Standard library only, run with `python3 -I`. Nothing is computed by a model: growth, margins and
debt-to-equity are computed here in decimal, from the figures as stated.

The report is written to a folder of the owner's (never the repository), as an HTML page and a CSV
file, readable by the owner only (0600). The terminal gets counts and the files' names only: the
research values stay in the report (ADR-0015).
"""

from __future__ import annotations

import argparse
import calendar
import csv
import datetime as dt
import html
import io
import os
import re
import sys
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, TextIO

YEAR_FIGURES = ("revenue", "operating income", "net income", "operating cash flow")
INSTANT_FIGURES = ("cash", "long-term debt", "equity")
FIGURES = YEAR_FIGURES + INSTANT_FIGURES
YEARS = 3  # the newest three fiscal years: two years of growth
# A company passes only if its newest fiscal year ended within this many months before the moment
# (the owner's choice of 2026-12-27): a 10-K comes at most about 90 days after the year's end, so a
# company still filing always has one; an older newest year is a company that stopped filing
# (acquired, merged, gone private), whose figures would otherwise pass as if current
RECENT_MONTHS = 18
# Why a company has no recent fiscal year, by whether it filed a 10-K or 10-K/A in the same months
# (the owner's choice of 2026-12-28): one that did still files, under items the house mapping does
# not hold yet (gaps=only counts them); one that did not stopped filing, or its filings are not
# loaded
STALE_UNREAD = (
    f"no fiscal year in the last {RECENT_MONTHS} months, but a 10-K in them (items not read yet)"
)
STALE = f"no fiscal year and no 10-K in the last {RECENT_MONTHS} months"
NO_YEAR_UNREAD = (
    f"no fiscal year known, but a 10-K in the last {RECENT_MONTHS} months (items not read yet)"
)
NO_YEAR = "no fiscal year known"
MAX_LINES = 2_000_000
MAX_NAME = 80
FORMS = ("10-K", "10-Q", "10-K/A", "10-Q/A")
DATE = r"\d{4}-\d{2}-\d{2}"
# The query's forms exactly (the amended ones too), or '?'
FORM = "|".join(re.escape(f) for f in FORMS) + r"|\?"
# Any value research.facts can hold: Decimal(38, 6), at most 32 digits before the point, 6 after
VALUE = r"-?\d{1,32}(?:\.\d{1,6})?"
ACCESSION = r"\d{10}-\d{2}-\d{6}"
HASH = r"[0-9a-f]{64}"
TENK_LINE = re.compile(r"tenk\t(\d{1,10})(?:\t){9}")
MEMBER_LINE = re.compile(
    rf"member\t(\d{{1,10}})\t(\d{{4}})\t({VALUE})\t([01])\t({DATE})\t({ACCESSION}|\?)(?:\t){{4}}"
)
# Membership on the date (decision 11): the universe's rule (data-plane.md 4c, ADR-0020), as the
# view research.membership_as_of applies it
MEMBER_FLOAT = "a public float of USD 700 million or more"
NOT_MEMBER = "not a member on the date"
FY_LINE = re.compile(rf"fy\t(\d{{1,10}})\t({DATE})\t({DATE})(?:\t){{7}}")
# The house mapping's rows (decision 12; migrations 0006 on): figure, kind, rank, item, what it
# includes when it is not the plain figure, and the mapping's version (its migration's number)
FIGURE = "|".join(re.escape(f) for f in YEAR_FIGURES + INSTANT_FIGURES)
ITEM = r"[A-Za-z]{1,120}"
ITEM_LINE = re.compile(
    rf"item\t0\t({FIGURE})\t(year|instant)\t(\d{{1,2}})\t({ITEM})\t([a-z ,()-]{{0,80}})"
    rf"\t(\d{{4}})(?:\t){{3}}"
)
FACT_LINE = re.compile(
    rf"fact\t(\d{{1,10}})\t([a-z -]{{1,24}})\t({DATE})\t({DATE})\t({ITEM})"
    rf"\t({VALUE})\t({FORM})\t({ACCESSION}|\?)"
    rf"\t({DATE} \d{{2}}:\d{{2}}:\d{{2}})\t({HASH}|)"
)
# The flags (decision 10): the rules of research.anomalies_as_of, as brief-flags.sql gives them
# for one company and its shown figures, at most 20 per figure, then one line "n more"
RULES = (
    "balance-identity",
    "negative-value",
    "scale",
    "form-period",
    "fiscal-year-label",
    "repeated-period",
)
RULE_TEXT = {
    "balance-identity": "assets differ from liabilities and equity",
    "negative-value": "a value that is never negative is negative",
    "scale": "a later filing states it 1,000 or 1,000,000 times larger or smaller",
    "form-period": "the filing's form and fiscal period disagree",
    "fiscal-year-label": "the filing's fiscal year is labelled unlike the company's others",
    "repeated-period": "more than one original filing states this fiscal period",
}
LABEL = r"[a-z -]{1,24} y[0-2]"
# The program sends no tab in a label; the query's detail is printable ASCII, at most 120
# characters, which ClickHouse's TSV may lengthen by escaping each backslash
FLAG_LINE = re.compile(
    rf"flag\t(\d{{1,10}})\t({LABEL})\t(\d{{1,2}})\t({'|'.join(RULES)}|more)"
    rf"\t({ACCESSION}|\?|)\t([ -~]{{0,240}})"
)
CHECKED_LINE = re.compile(r"(checked|unchecked)\t(\d{1,10})")
# What the house mapping misses (decision 13; screen-gaps.sql): counts and item names only
FILERS_LINE = re.compile(r"filers\t(\d{1,7})\t(\d{4})\t")
MISSING_LINE = re.compile(rf"missing\t({FIGURE})\t(\d{{1,7}})\t")
GAP_LINE = re.compile(rf"gap\t({FIGURE})\t(\d{{1,7}})\t({ITEM})")
MAX_GAPS = 20  # candidates per figure, as the query gives them
MAX_DETAIL = 120
NAME_LINE = re.compile(r"(\d{1,10})\t([^\t]*)\t([A-Z0-9.,-]{0,200})")
SORTS = ("revenue", "growth", "margin", "de", "name")
PCT_Q = Decimal("0.1")
RATIO_Q = Decimal("0.01")
MILLION = Decimal(1_000_000)


class Refused(Exception):
    """The input is not what screen.sh sends: nothing is written."""


@dataclass(frozen=True)
class Fact:
    figure: str
    start: str
    end: str
    item: str
    value: Decimal
    form: str
    accession: str
    accepted: str
    hash: str = ""  # research.facts' fact_hash, or empty when it has not its shape
    note: str = ""  # what the item includes when it is not the plain figure (the mapping's)


@dataclass(frozen=True)
class Mapping:
    """The house mapping as the query sent it: per figure its items in order, with their notes."""

    version: str
    items: dict[str, list[tuple[str, str]]]  # figure -> [(item, note)], in rank order

    def note(self, figure: str, item: str) -> str | None:
        """The item's note, or None when the mapping does not count it as this figure."""
        return next((n for i, n in self.items.get(figure, []) if i == item), None)


@dataclass(frozen=True)
class Flag:
    rule: str  # one of RULES, or "more"
    accession: str  # the flagged filing, '?' or empty (the "more" line)
    detail: str  # cleaned


@dataclass(frozen=True)
class Member:
    """The company's newest fiscal year in research.membership_as_of at the moment."""

    fiscal_year: str
    public_float: Decimal
    member: bool
    float_date: str
    accession: str


@dataclass
class Company:
    cik: int
    name: str = "(no name recorded)"
    tickers: str = ""
    fiscal: dict[str, str] = field(default_factory=dict)  # end -> earliest start
    facts: dict[tuple[str, str], Fact] = field(default_factory=dict)  # (figure, end) -> fact
    recent_10k: bool = False  # a 10-K or 10-K/A accepted in the RECENT_MONTHS up to the moment
    member: Member | None = None  # None: no float stated in a 10-K known at the moment


def clean(text: str, cap: int) -> str:
    """Filer text, cut and made printable ASCII (each other character becomes '?')."""
    return "".join(c if " " <= c <= "~" else "?" for c in text[:cap])


def parse_mapping(lines: list[str]) -> Mapping:
    """The house mapping's lines: every figure's items, each kind the figure's, ranks 1, 2, ...
    in order, one version. Anything else is refused: the query always sends the whole view."""
    rows: dict[str, dict[int, tuple[str, str]]] = {}
    versions = set()
    for n, line in enumerate(lines, 1):
        if not line.startswith("item\t"):
            continue
        m = ITEM_LINE.fullmatch(line)
        if not m:
            raise Refused(f"line {n}: not a line of the house mapping")
        figure, kind, rank, item, note, version = m[1], m[2], int(m[3]), m[4], m[5], m[6]
        if kind != ("year" if figure in YEAR_FIGURES else "instant"):
            raise Refused(f"line {n}: a mapping row of the wrong kind")
        ranks = rows.setdefault(figure, {})
        if rank in ranks or any(i == item for i, _ in ranks.values()):
            raise Refused(f"line {n}: a mapping row given twice")
        ranks[rank] = (item, note)
        versions.add(version)
    if set(rows) != set(FIGURES) or len(versions) != 1:
        raise Refused("the house mapping is not whole (a figure without items, or two versions)")
    for figure, ranks in rows.items():
        if sorted(ranks) != list(range(1, len(ranks) + 1)):
            raise Refused(f"the house mapping's ranks for {figure} are not 1 to {len(ranks)}")
    items = {f: [ranks[r] for r in sorted(ranks)] for f, ranks in rows.items()}
    return Mapping(versions.pop(), items)


def parse_lines(lines: list[str]) -> tuple[Mapping, dict[int, Company]]:
    if sum(1 for line in lines if line) > MAX_LINES:
        raise Refused(f"more than {MAX_LINES} lines of figures")
    mapping = parse_mapping(lines)
    companies: dict[int, Company] = {}
    # A company's membership alone does not make it known: it is attached to the companies the
    # other lines name, after them
    members: dict[int, Member] = {}
    for n, line in enumerate(lines, 1):
        if not line or line.startswith("item\t"):
            continue
        if m := TENK_LINE.fullmatch(line):
            c = companies.setdefault(int(m[1]), Company(int(m[1])))
            if c.recent_10k:
                raise Refused(f"line {n}: a company's recent 10-K given twice")
            c.recent_10k = True
            continue
        if m := MEMBER_LINE.fullmatch(line):
            if int(m[1]) in members:
                raise Refused(f"line {n}: a company's membership given twice")
            members[int(m[1])] = Member(m[2], Decimal(m[3]), m[4] == "1", m[5], m[6])
            continue
        if m := FY_LINE.fullmatch(line):
            cik, end, start = int(m[1]), m[2], m[3]
            c = companies.setdefault(cik, Company(cik))
            if end in c.fiscal:
                raise Refused(f"line {n}: a fiscal year given twice")
            c.fiscal[end] = start
            continue
        if m := FACT_LINE.fullmatch(line):
            cik, figure, start, end, item = int(m[1]), m[2], m[3], m[4], m[5]
            note = mapping.note(figure, item)
            if note is None:
                raise Refused(f"line {n}: an item the house mapping does not count as {figure}")
            try:
                value = Decimal(m[6])
            except InvalidOperation as exc:
                raise Refused(f"line {n}: not a number") from exc
            c = companies.setdefault(cik, Company(cik))
            key = (figure, end)
            if key in c.facts:
                raise Refused(f"line {n}: a figure given twice for one period")
            c.facts[key] = Fact(figure, start, end, item, value, m[7], m[8], m[9], m[10], note)
            continue
        raise Refused(f"line {n}: not a line of the screener's query")
    for cik, member in members.items():
        if cik in companies:
            companies[cik].member = member
    return mapping, companies


def parse_facts(lines: list[str]) -> dict[int, Company]:
    return parse_lines(lines)[1]


def parse_names(lines: list[str], companies: dict[int, Company]) -> None:
    for n, line in enumerate(lines, 1):
        if not line:
            continue
        m = NAME_LINE.fullmatch(line)
        if not m:
            raise Refused(f"names, line {n}: not a company's line")
        c = companies.get(int(m[1]))
        if c is None:
            continue
        if m[2] and m[2] != "-":
            c.name = clean(m[2], MAX_NAME)
        c.tickers = m[3]


def fiscal_years(c: Company) -> list[str]:
    """The newest fiscal years, newest first, as the brief finds them: the latest end date, then
    each time the latest end on or before the previous year's start, so no two overlap."""
    chain: list[str] = []
    ends = sorted(c.fiscal)
    while ends and len(chain) < YEARS:
        end = ends[-1]
        chain.append(end)
        start = c.fiscal[end]
        ends = [e for e in ends if e <= start]
    return chain


def pct(part: Decimal, whole: Decimal) -> Decimal:
    return (part / whole * 100).quantize(PCT_Q, rounding=ROUND_HALF_EVEN)


ADJACENT = dt.timedelta(days=7)


def adjacent(c: Company, newer: str, older: str) -> bool:
    """Two fiscal years next to each other: the newer starts at most a week after the older ends
    (52/53-week years shift by a few days). After a change of fiscal year, or with a year missing,
    a gap would make a growth over more than a year look annual."""
    start = dt.date.fromisoformat(c.fiscal[newer])
    return start - dt.date.fromisoformat(older) <= ADJACENT


@dataclass
class Row:
    company: Company
    years: list[str]
    values: dict[tuple[str, int], Fact | None]  # (figure, year index) -> fact
    growth: list[Decimal | None]  # revenue growth, newest first (year 0 against year 1, ...)
    growth_notes: list[str]  # why a growth has no value, when it is not a missing figure
    margin: list[Decimal | None]  # operating margin per year
    net_margin: Decimal | None
    de: Decimal | None
    de_note: str
    flags: dict[str, list[Flag]] = field(default_factory=dict)  # label (shown) -> its flags
    flags_checked: bool = True


def derive(c: Company) -> Row:
    years = fiscal_years(c)
    values: dict[tuple[str, int], Fact | None] = {}
    for i, end in enumerate(years):
        for figure in FIGURES:
            values[(figure, i)] = c.facts.get((figure, end))

    def v(figure: str, i: int) -> Decimal | None:
        f = values.get((figure, i))
        return f.value if f else None

    growth: list[Decimal | None] = []
    growth_notes: list[str] = []
    for i in range(YEARS - 1):
        now, before = v("revenue", i), v("revenue", i + 1)
        if i + 1 < len(years) and not adjacent(c, years[i], years[i + 1]):
            growth.append(None)
            growth_notes.append("years not adjacent")
            continue
        growth.append(pct(now - before, abs(before)) if now is not None and before else None)
        growth_notes.append("")
    margin: list[Decimal | None] = []
    for i in range(YEARS):
        rev, op = v("revenue", i), v("operating income", i)
        margin.append(pct(op, rev) if rev is not None and rev > 0 and op is not None else None)
    rev0, ni0 = v("revenue", 0), v("net income", 0)
    net_margin = pct(ni0, rev0) if rev0 is not None and rev0 > 0 and ni0 is not None else None
    debt, equity = v("long-term debt", 0), v("equity", 0)
    de: Decimal | None = None
    de_note = ""
    if equity is None:
        de_note = "equity not reported"
    elif equity <= 0:
        de_note = "equity zero or negative"
    elif debt is None:
        de_note = "long-term debt not reported"
    else:
        de = (debt / equity).quantize(RATIO_Q, rounding=ROUND_HALF_EVEN)
    return Row(c, years, values, growth, growth_notes, margin, net_margin, de, de_note)


@dataclass(frozen=True)
class Criteria:
    revenue: Decimal | None = None  # the newest year's revenue, at least (USD)
    growth: Decimal | None = None  # revenue growth in each of the last two years, at least (%)
    margin: Decimal | None = None  # the newest year's operating margin, at least (%)
    de: Decimal | None = None  # long-term debt to equity at the newest year's end, at most
    members_only: bool = False  # only members of the universe on the date (decision 11)

    def describe(self) -> list[str]:
        out = []
        if self.members_only:
            out.append(
                f"only members on the date ({MEMBER_FLOAT} in the newest annual report known)"
            )
        if self.revenue is not None:
            out.append(f"revenue in the newest fiscal year at least USD {self.revenue:,}")
        if self.growth is not None:
            out.append(f"revenue growth at least {self.growth} % in each of the last two years")
        if self.margin is not None:
            out.append(f"operating margin at least {self.margin} % in the newest fiscal year")
        if self.de is not None:
            out.append(f"long-term debt to equity at most {self.de} at the newest year's end")
        return out or ["none"]


def months_before(day: dt.date, months: int) -> dt.date:
    """The same day of the month that many months earlier (or the month's last day, if shorter)."""
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    return dt.date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def recent_since(day: str) -> str:
    """The earliest end a company's newest fiscal year may have, as of a date in New York (ISO;
    screen.sh gives the moment's date there, never its UTC date: the end of a day in New York is
    the next day in UTC)."""
    return months_before(dt.date.fromisoformat(day[:10]), RECENT_MONTHS).isoformat()


def day_arg(text: str) -> str:
    if not re.fullmatch(DATE, text):
        raise argparse.ArgumentTypeError(f"not a date: {text!r}")
    try:
        dt.date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a date: {text!r}") from exc
    return text


def day_of(moment: str, day: str) -> bool:
    """Whether `day` can be the moment's date in New York: its UTC date, or the day before (New
    York is four or five hours behind UTC)."""
    behind = dt.date.fromisoformat(moment[:10]) - dt.date.fromisoformat(day)
    return dt.timedelta(0) <= behind <= dt.timedelta(days=1)


def failures(r: Row, k: Criteria, since: str) -> list[str]:
    """Why a company does not pass: no fiscal year, or none since `since` (recent_since), alone,
    split by whether it filed a 10-K in the same months; otherwise one reason per criterion, a
    figure not reported failing it."""
    out = []
    if not r.years:
        return [NO_YEAR_UNREAD if r.company.recent_10k else NO_YEAR]
    if r.years[0] < since:
        return [STALE_UNREAD if r.company.recent_10k else STALE]
    if k.members_only and not (r.company.member and r.company.member.member):
        out.append(NOT_MEMBER)
    rev = r.values.get(("revenue", 0))
    if k.revenue is not None and (rev is None or rev.value < k.revenue):
        out.append("revenue")
    if k.growth is not None and any(g is None or g < k.growth for g in r.growth):
        out.append("growth")
    if k.margin is not None and (r.margin[0] is None or r.margin[0] < k.margin):
        out.append("margin")
    if k.de is not None and (r.de is None or r.de > k.de):
        out.append("debt to equity")
    return out


def shown(r: Row) -> dict[str, Fact]:
    """The figures the report uses, by label (the CSV's column names, as "revenue y0"): revenue
    and operating income of each year, the newest year's other figures. Their flags are shown."""
    out: dict[str, Fact] = {}
    for i in range(len(r.years)):
        for figure in ("revenue", "operating income"):
            if f := r.values.get((figure, i)):
                out[f"{figure} y{i}"] = f
    for figure in ("net income", "operating cash flow", *INSTANT_FIGURES):
        if f := r.values.get((figure, 0)):
            out[f"{figure} y0"] = f
    return out


def flags_request(r: Row) -> str | None:
    """brief-flags.sql's `shown` parameter for a company that passes: per shown figure its label,
    fact hash and accession number. None when a figure lacks either (its flags cannot be found, so
    the company's are "not checked", never silently none); empty when nothing is shown."""
    figures = shown(r)
    if any(
        not re.fullmatch(HASH, f.hash) or not re.fullmatch(ACCESSION, f.accession)
        for f in figures.values()
    ):
        return None
    return "[" + ",".join(f"('{k}','{f.hash}','{f.accession}')" for k, f in figures.items()) + "]"


def unescape_tsv(text: str) -> str:
    """A ClickHouse TSV field as stated: a backslash or a quote comes escaped (anything else
    escaped cannot be in the query's printable detail, and becomes '?')."""
    return re.sub(r"\\(.)", lambda m: m[1] if m[1] in "\\'" else "?", text)


def parse_flags(lines: list[str], rows: list[Row]) -> None:
    """The flags screen.sh found for the companies that pass (`rows`), as asked by
    flags_request: per company "checked" or "unchecked", then its flag lines. Anything else, a
    company asked but not answered, or flags for one not asked or for a figure not shown, is
    refused."""
    asked: dict[int, Row] = {}
    for r in rows:
        request = flags_request(r)
        if request is None:
            r.flags_checked = False
        elif request:
            asked[r.company.cik] = r
    status: dict[int, str] = {}
    for n, line in enumerate(lines, 1):
        if not line:
            continue
        if m := CHECKED_LINE.fullmatch(line):
            cik = int(m[2])
            if cik not in asked or cik in status:
                raise Refused(f"flags, line {n}: a company not asked, or answered twice")
            status[cik] = m[1]
            continue
        m = FLAG_LINE.fullmatch(line)
        if not m:
            raise Refused(f"flags, line {n}: not a line of the flags' query")
        cik, label, rule, accession = int(m[1]), m[2], m[4], m[5]
        if status.get(cik) != "checked" or label not in shown(asked[cik]):
            raise Refused(f"flags, line {n}: a flag for a figure not shown")
        if (rule == "more") != (accession == ""):
            raise Refused(f"flags, line {n}: a flag without its filing")
        detail = clean(unescape_tsv(m[6]), MAX_DETAIL)
        asked[cik].flags.setdefault(label, []).append(Flag(rule, accession, detail))
    if missing := set(asked) - set(status):
        raise Refused(f"flags not given for {len(missing)} companies")
    for cik, s in status.items():
        if s == "unchecked":
            asked[cik].flags_checked = False


def flag_text(f: Flag) -> str:
    if f.rule == "more":
        return f.detail
    detail = f" ({f.detail})" if f.detail else ""
    return f"{f.rule}: {RULE_TEXT[f.rule]}{detail}, filing {f.accession}"


def row_flags(r: Row) -> dict[Flag, list[str]]:
    """Each distinct flag of a company, with the labels of the shown figures it concerns (a
    filing's flag concerns every figure from that filing), in the report's order of the figures
    (the query sorts them by label)."""
    out: dict[Flag, list[str]] = {}
    for label in shown(r):
        for f in r.flags.get(label, []):
            out.setdefault(f, []).append(label)
    return out


def sort_key(sort: str) -> Callable[[Row], tuple[Any, ...]]:
    low = Decimal("-1e30")

    def key(r: Row) -> tuple[Any, ...]:
        rev = r.values.get(("revenue", 0))
        if sort == "name":
            return (r.company.name.lower(), r.company.cik)
        if sort == "growth":
            g = r.growth[0]
            return (-(g if g is not None else low), r.company.cik)
        if sort == "margin":
            m = r.margin[0]
            return (-(m if m is not None else low), r.company.cik)
        if sort == "de":  # lowest first, unknown last
            return (r.de if r.de is not None else Decimal("1e30"), r.company.cik)
        return (-(rev.value if rev else low), r.company.cik)

    return key


def millions(value: Decimal) -> str:
    return f"{(value / MILLION).quantize(PCT_Q, rounding=ROUND_HALF_EVEN):,}"


def source(f: Fact) -> str:
    period = f"{f.start} to {f.end}" if f.start != f.end else f"at {f.end}"
    return (
        f"{f.item}{' (' + f.note + ')' if f.note else ''}; {period}; {f.form} {f.accession}, "
        f"accepted {f.accepted} UTC; exact value USD {f.value:,}"
    )


def filing_url(cik: int, accession: str) -> str | None:
    if not re.fullmatch(ACCESSION, accession):
        return None
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"


FLAG_MARK = "!"


def flags_title(flags: list[Flag]) -> str:
    return "flags: " + " | ".join(flag_text(f) for f in flags)


def cell(cik: int, f: Fact | None, flags: list[Flag] | None = None) -> str:
    if f is None:
        return '<td class="nr">not reported</td>'
    text = html.escape(millions(f.value))
    url = filing_url(cik, f.accession)
    inner = f'<a href="{html.escape(url)}">{text}</a>' if url else text
    mark = "*" if f.note else ""
    title = source(f)
    if flags:
        mark += FLAG_MARK
        title += "; " + flags_title(flags)
    cls = ' class="fl"' if flags else ""
    return f'<td{cls} title="{html.escape(title)}">{inner}{mark}</td>'


def pct_cell(p: Decimal | None, note: str = "", flags: list[Flag] | None = None) -> str:
    """A derived value; `flags` are those of the figure it is computed from that has no cell of
    its own (operating income, beside its margin)."""
    classes = ["nr"] if p is None else []
    title, mark = "", ""
    if flags:
        classes.append("fl")
        title = f' title="{html.escape("operating income " + flags_title(flags))}"'
        mark = FLAG_MARK
    text = html.escape(note or "n/a") if p is None else f"{html.escape(str(p))} %"
    cls = f' class="{" ".join(classes)}"' if classes else ""
    return f"<td{cls}{title}>{text}{mark}</td>"


def member_cell(c: Company) -> str:
    m = c.member
    if m is None:
        return '<td class="nr">no float stated</td>'
    title = (
        f"public float USD {m.public_float:,} at {m.float_date}, fiscal year {m.fiscal_year}, "
        f"filing {m.accession}; a member with {MEMBER_FLOAT}"
    )
    url = filing_url(c.cik, m.accession)
    text = "yes" if m.member else "no"
    inner = f'<a href="{html.escape(url)}">{text}</a>' if url else text
    return f'<td title="{html.escape(title)}">{inner}</td>'


def flags_cell(r: Row) -> str:
    if not r.flags_checked:
        return '<td class="nr fl">not checked</td>'
    flags = row_flags(r)
    if not flags:
        return '<td class="nr">none</td>'
    title = " | ".join(f"{flag_text(f)} ({', '.join(labels)})" for f, labels in flags.items())
    return f'<td class="fl" title="{html.escape(title)}">{len(flags)}{FLAG_MARK}</td>'


CSS = """
body { font-family: system-ui, sans-serif; margin: 1.5em; color: #222; }
table { border-collapse: collapse; font-size: 0.85em; }
th, td { border: 1px solid #ccc; padding: 0.25em 0.5em; text-align: right; white-space: nowrap; }
th { background: #f0f0f0; position: sticky; top: 0; }
td.name { text-align: left; }
td.nr { color: #999; }
td.fl { background: #fff3cd; }
a { color: inherit; }
.meta { color: #555; }
"""
CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'"
COLUMNS = (
    "Revenue",
    "Revenue, year -1",
    "Revenue, year -2",
    "Growth",
    "Growth, year -1",
    "Op. margin",
    "Op. margin, year -1",
    "Op. margin, year -2",
    "Net income",
    "Net margin",
    "Op. cash flow",
    "Cash",
    "LT debt",
    "Equity",
    "LT debt / equity",
    "Flags",
)


def report_html(
    rows: list[Row],
    k: Criteria,
    as_of: str,
    sort: str,
    known: int,
    since: str,
    day: str = "",
    version: str = "",
) -> str:
    """The page; `day` is the moment's date in New York (screen.sh), shown beside the moment;
    `version` the house mapping's."""
    out = io.StringIO()
    w = out.write
    w('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">\n')
    # No script and no request of its own: only the inline style
    w(f'<meta http-equiv="Content-Security-Policy" content="{CSP}">\n')
    w('<meta name="referrer" content="no-referrer">\n')
    known_on = f"{day} in New York ({as_of} UTC)" if day else f"{as_of} (UTC)"
    w(f"<title>AetherSpark screen, as known on {html.escape(day or as_of)}</title>\n")
    w(f"<style>{CSS}</style></head><body>\n")
    w("<h1>Screen</h1>\n")
    w(
        f'<p class="meta">Figures as known on {html.escape(known_on)}, each from the filing '
        "named in its tooltip; a click opens the filing on sec.gov. Values in USD millions. "
        "A figure marked * comes from an item that is not the plain figure: its tooltip says "
        "what it includes.</p>\n"
    )
    if version:
        w(
            f'<p class="meta">Which items count as each figure: the house mapping, version '
            f"{html.escape(version)} (today's, also for an earlier date).</p>\n"
        )
    w(
        f'<p class="meta">A figure marked {FLAG_MARK} has flags from the store\'s quality checks '
        "as known at the same moment, named in its tooltip and in the Flags column (an operating "
        "income's beside its margin): a reason to look at the filing, not a correction.</p>\n"
    )
    w(
        '<p class="meta">Member: whether the company was in the universe on the date, '
        f"{html.escape(MEMBER_FLOAT)} in the newest annual report (10-K or 10-K/A) known then (its "
        "tooltip names the float "
        "and the filing). A criterion only with members=only.</p>\n"
    )
    w(
        '<p class="meta">The companies are those loaded today, with today\'s names and tickers: '
        "a screen as of an earlier date shows each company's figures as known then, not the "
        "companies one would have chosen from then (companies that left or were renamed); "
        "members=only keeps those that were members of the universe then.</p>\n"
    )
    w(
        f'<p class="meta">Only companies still filing: the newest fiscal year ended on or after '
        f"{html.escape(since)} ({RECENT_MONTHS} months before).</p>\n"
    )
    w('<p class="meta">Criteria: ' + "; ".join(html.escape(d) for d in k.describe()) + ".</p>\n")
    w(f'<p class="meta">{len(rows)} of {known} companies pass, sorted by {html.escape(sort)}.')
    w("</p>\n")
    w("<table><thead><tr><th>Company</th><th>CIK</th><th>Ticker</th><th>FY end</th>")
    w("<th>Member</th>")
    for label in COLUMNS:
        w(f"<th>{html.escape(label)}</th>")
    w("</tr></thead><tbody>\n")
    for r in rows:
        c = r.company
        newest = r.years[0] if r.years else ""
        w(f'<tr><td class="name">{html.escape(c.name)}</td><td>{c.cik}</td>')
        w(f"<td>{html.escape(c.tickers)}</td><td>{html.escape(newest)}</td>")
        w(member_cell(c))
        for i in range(YEARS):
            w(cell(c.cik, r.values.get(("revenue", i)), r.flags.get(f"revenue y{i}")))
        for g, note in zip(r.growth, r.growth_notes, strict=True):
            w(pct_cell(g, note))
        for i, m in enumerate(r.margin):
            w(pct_cell(m, flags=r.flags.get(f"operating income y{i}")))
        w(cell(c.cik, r.values.get(("net income", 0)), r.flags.get("net income y0")))
        w(pct_cell(r.net_margin))
        w(
            cell(
                c.cik,
                r.values.get(("operating cash flow", 0)),
                r.flags.get("operating cash flow y0"),
            )
        )
        for figure in INSTANT_FIGURES:
            w(cell(c.cik, r.values.get((figure, 0)), r.flags.get(f"{figure} y0")))
        w(pct_cell(r.de, r.de_note) if r.de is None else f"<td>{r.de}</td>")
        w(flags_cell(r))
        w("</tr>\n")
    w("</tbody></table>\n</body></html>\n")
    return out.getvalue()


CSV_HEADER = ["cik", "name", "tickers", "fiscal_year_end"]
for _i in range(YEARS):
    CSV_HEADER += [f"revenue_y{_i}", f"operating_income_y{_i}"]
CSV_HEADER += [
    "growth_y0_pct",
    "growth_y1_pct",
    "operating_margin_y0_pct",
    "operating_margin_y1_pct",
    "operating_margin_y2_pct",
    "net_income_y0",
    "net_margin_y0_pct",
    "operating_cash_flow_y0",
    "cash_y0",
    "long_term_debt_y0",
    "equity_y0",
    "debt_to_equity_y0",
    "revenue_y0_source",
    "flags",
    "member",
    "public_float",
    "float_date",
    "float_source",
]


def text_cell(text: str) -> str:
    """Filer text in a spreadsheet: a cell starting with = + - @ would be read as a formula when the
    file is opened in Excel, so it starts with an apostrophe instead (shown as text)."""
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def csv_flags(r: Row) -> str:
    """The company's flags in one cell: per flag its rule, filing and detail, then the figures it
    concerns; "not checked" when they could not be found."""
    if not r.flags_checked:
        return "not checked"
    parts = []
    for f, labels in row_flags(r).items():
        what = (
            f.detail
            if f.rule == "more"
            else f"{f.rule} {f.accession}" + (f" ({f.detail})" if f.detail else "")
        )
        parts.append(f"{what}: {', '.join(labels)}")
    return "; ".join(parts)


def report_csv(rows: list[Row]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_HEADER)

    def val(f: Fact | None) -> str:
        return "" if f is None else str(f.value)

    for r in rows:
        line = [
            str(r.company.cik),
            text_cell(r.company.name),
            text_cell(r.company.tickers),
            r.years[0] if r.years else "",
        ]
        for i in range(YEARS):
            line += [val(r.values.get(("revenue", i))), val(r.values.get(("operating income", i)))]
        line += ["" if g is None else str(g) for g in r.growth]
        line += ["" if m is None else str(m) for m in r.margin]
        line += [
            val(r.values.get(("net income", 0))),
            "" if r.net_margin is None else str(r.net_margin),
            val(r.values.get(("operating cash flow", 0))),
        ]
        line += [val(r.values.get((f, 0))) for f in INSTANT_FIGURES]
        line += ["" if r.de is None else str(r.de)]
        rev = r.values.get(("revenue", 0))
        line += [f"{rev.form} {rev.accession}" if rev else ""]
        line += [text_cell(csv_flags(r))]
        m = r.company.member
        if m is None:
            line += ["no float stated", "", "", ""]
        else:
            line += ["yes" if m.member else "no", str(m.public_float), m.float_date]
            line += [m.accession]
        w.writerow(line)
    return out.getvalue()


@dataclass
class Gaps:
    """What the house mapping misses (decision 13): companies with a recent 10-K or 10-K/A, and per
    figure how many of their newest ones state none of its items, with the items they do state
    whose names look like it (item, companies)."""

    filers: int
    version: str
    missing: dict[str, int]
    candidates: dict[str, list[tuple[str, int]]]


def parse_gaps(lines: list[str]) -> Gaps:
    """screen-gaps.sql's lines: one filers line, every figure's missing line, at most MAX_GAPS
    candidates a figure, each counting no more companies than miss the figure. Anything else is
    refused."""
    filers: tuple[int, str] | None = None
    missing: dict[str, int] = {}
    candidates: dict[str, list[tuple[str, int]]] = {}
    for n, line in enumerate(lines, 1):
        if not line:
            continue
        if m := FILERS_LINE.fullmatch(line):
            if filers is not None:
                raise Refused(f"gaps, line {n}: the filers given twice")
            filers = (int(m[1]), m[2])
        elif m := MISSING_LINE.fullmatch(line):
            if m[1] in missing:
                raise Refused(f"gaps, line {n}: a figure given twice")
            missing[m[1]] = int(m[2])
        elif m := GAP_LINE.fullmatch(line):
            found = candidates.setdefault(m[1], [])
            if any(item == m[3] for item, _ in found) or len(found) >= MAX_GAPS:
                raise Refused(f"gaps, line {n}: an item given twice, or too many")
            found.append((m[3], int(m[2])))
        else:
            raise Refused(f"gaps, line {n}: not a line of the gaps' query")
    if filers is None or set(missing) != set(FIGURES):
        raise Refused("gaps: the filers or a figure's count not given")
    for figure, found in candidates.items():
        if any(k > missing.get(figure, 0) for _, k in found):
            raise Refused(f"gaps: more companies state an item than miss {figure}")
    if any(k > filers[0] for k in missing.values()):
        raise Refused("gaps: more companies miss a figure than filed")
    return Gaps(filers[0], filers[1], missing, candidates)


def gaps_report(g: Gaps, day: str) -> list[str]:
    """The terminal's lines: counts and US-GAAP item names only, never a company or a value."""
    out = [
        f"screen: as known on {day} in New York, {g.filers} companies filed a 10-K or 10-K/A in "
        f"the last {RECENT_MONTHS} months (house mapping {g.version})"
    ]
    for figure in FIGURES:
        n = g.missing[figure]
        if n == 0:
            out.append(f"screen: {figure}: the newest of each states one of its items")
            continue
        out.append(f"screen: {figure}: the newest of {n} states none of its items")
        found = sorted(g.candidates.get(figure, []), key=lambda c: (-c[1], c[0]))
        if not found:
            out.append("screen:   no other item by a name like it")
        for item, k in found:
            out.append(f"screen:   {item}: stated by {k} of them")
    return out


def write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def decimal_arg(text: str) -> Decimal:
    if not re.fullmatch(r"-?\d{1,15}(\.\d{1,4})?", text):
        raise argparse.ArgumentTypeError(f"not a number: {text!r}")
    return Decimal(text)


def wsl_distro_arg(text: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", text):
        raise argparse.ArgumentTypeError("not a WSL distribution's name")
    return text


def wsl_link(distro: str, page: Path) -> str:
    """The page as Firefox on Windows opens it from WSL: a file on another host takes five slashes
    (with two, Firefox drops the host and looks on the local disk; the owner's first run)."""
    return f"file://///wsl.localhost/{distro}{urllib.parse.quote(page.as_posix())}"


def read_fd(fd: int) -> list[str]:
    with os.fdopen(fd, "r", encoding="utf-8", errors="strict", newline="\n") as f:
        return f.read().split("\n")


def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> int:
    p = argparse.ArgumentParser(prog="screen.py")
    p.add_argument("--facts-fd", type=int)
    p.add_argument("--names-fd", type=int)
    p.add_argument("--as-of", required=True)
    p.add_argument("--day", type=day_arg, required=True)  # the moment's date in New York
    p.add_argument("--out-dir", type=Path)
    p.add_argument("--revenue", type=decimal_arg)
    p.add_argument("--growth", type=decimal_arg)
    p.add_argument("--margin", type=decimal_arg)
    p.add_argument("--de", type=decimal_arg)
    p.add_argument("--members-only", action="store_true")
    p.add_argument("--sort", choices=SORTS, default="revenue")
    p.add_argument("--wsl-distro", type=wsl_distro_arg)
    # Two steps (decision 10): which flags to look for, then the report with the flags found; or,
    # alone, what the house mapping misses (decision 13)
    step = p.add_mutually_exclusive_group(required=True)
    step.add_argument("--flags-wanted", action="store_true")
    step.add_argument("--flags-fd", type=int)
    step.add_argument("--gaps-fd", type=int)
    a = p.parse_args(argv)
    if not re.fullmatch(rf"{DATE} \d{{2}}:\d{{2}}:\d{{2}}(\.\d{{1,3}})?", a.as_of):
        print("screen: not a moment", file=sys.stderr)
        return 2
    if not day_of(a.as_of, a.day):
        print("screen: the date is not the moment's in New York", file=sys.stderr)
        return 2
    if a.gaps_fd is not None:
        try:
            gaps = parse_gaps(read_fd(a.gaps_fd))
        except (Refused, UnicodeDecodeError) as exc:
            print(f"screen: refused: {exc}", file=sys.stderr)
            return 1
        for line in gaps_report(gaps, a.day):
            print(line, file=out)
        return 0
    if a.facts_fd is None or a.names_fd is None or a.out_dir is None:
        print("screen: --facts-fd, --names-fd and --out-dir are needed", file=sys.stderr)
        return 2
    k = Criteria(a.revenue, a.growth, a.margin, a.de, a.members_only)
    try:
        mapping, companies = parse_lines(read_fd(a.facts_fd))
        parse_names(read_fd(a.names_fd), companies)
    except (Refused, UnicodeDecodeError) as exc:
        print(f"screen: refused: {exc}", file=sys.stderr)
        return 1
    rows = [derive(c) for c in companies.values()]
    since = recent_since(a.day)
    passed = sorted((r for r in rows if not failures(r, k, since)), key=sort_key(a.sort))
    if a.flags_wanted:
        # One line per company that passes: its CIK and brief-flags.sql's `shown` parameter
        for r in passed:
            if request := flags_request(r):
                print(f"{r.company.cik}\t{request}", file=out)
        return 0
    try:
        parse_flags(read_fd(a.flags_fd), passed)
    except (Refused, UnicodeDecodeError) as exc:
        print(f"screen: refused: {exc}", file=sys.stderr)
        return 1
    a.out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    base = a.out_dir / f"screen-{a.day}-{stamp}"
    page, table = base.with_suffix(".html"), base.with_suffix(".csv")
    if a.out_dir.stat().st_mode & 0o077:
        print(f"screen: {a.out_dir} is readable by others: chmod 700 it", file=sys.stderr)
    try:
        write_private(table, report_csv(passed))
        page_text = report_html(
            passed, k, a.as_of, a.sort, len(rows), since, a.day, mapping.version
        )
        write_private(page, page_text)
    except FileExistsError:
        print("screen: a report of this second exists already: run it again", file=sys.stderr)
        return 1
    counts: dict[str, int] = {}
    for r in rows:
        for reason in failures(r, k, since):
            counts[reason] = counts.get(reason, 0) + 1
    print(f"screen: {len(rows)} companies known, {len(passed)} pass", file=out)
    for reason, n in sorted(counts.items()):
        print(f"screen: {n} do not pass on {reason}", file=out)
    flagged = sum(1 for r in passed if r.flags_checked and r.flags)
    unchecked = sum(1 for r in passed if not r.flags_checked)
    print(f"screen: {flagged} of those that pass have flags", file=out)
    members = sum(1 for r in passed if r.company.member and r.company.member.member)
    print(f"screen: {members} of those that pass are members on the date", file=out)
    if unchecked:
        print(f"screen: flags not checked for {unchecked} of those that pass", file=sys.stderr)
    print(f"screen: report {page}", file=out)
    print(f"screen: table  {table}", file=out)
    if a.wsl_distro:
        print(f"screen: in Firefox, open {wsl_link(a.wsl_distro, page)}", file=out)
    # A missing check is never silent: the report is written, and the exit says it is incomplete
    return 1 if unchecked else 0


if __name__ == "__main__":
    sys.exit(main())
