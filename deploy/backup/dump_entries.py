"""Checks a data Postgres dump's list of entries before the restore loads it (cutover.md, stage 2,
decision 8, PR 3b's acceptance criteria; backup-job.md, "The data stores in the snapshot").

A snapshot is code for the restore: whatever SQL a dump holds runs as the role that loads it.
The restore loads as data_owner, never as a superuser, and before that this tool reads
`pg_restore -l` on stdin and refuses every entry that is not one a dump of `research` holds:
schemas, tables and their data, sequences, column defaults, indexes, constraints, views, and their
rights. Each line names the system catalog its object lives in (`<id>; <catalog> <oid> <type>
...`); an entry is allowed only as a type of the catalog it belongs to, so a constraint trigger
(pg_trigger), a function (pg_proc), an extension, a policy or a rule is refused whatever its type
text reads. Standard library only.

Usage: pg_restore -l DUMP | python3 -I dump_entries.py
Exit 0 when every entry is allowed; 1 with each refused entry named (its type, schema and name)
on stderr; 2 when the list cannot be read (no entry at all, or a line not in pg_restore's form).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable

# The catalogs and their types, as a real dump of research listed them on 2026-12-22 (Postgres
# 18.7, migrations 0001-0007), plus VIEW for a later migration. 0: entries without an object of
# their own (rights, a table's data, a sequence's value and owner)
ALLOWED: dict[int, tuple[str, ...]] = {
    0: ("SEQUENCE OWNED BY", "SEQUENCE SET", "TABLE DATA", "ACL"),
    826: ("DEFAULT ACL",),  # pg_default_acl
    1259: ("SEQUENCE", "INDEX", "TABLE", "VIEW"),  # pg_class
    2604: ("DEFAULT",),  # pg_attrdef: a column's default
    2606: ("FK CONSTRAINT", "CONSTRAINT"),  # pg_constraint
    2615: ("SCHEMA",),  # pg_namespace
}
LINE = re.compile(r"^(\d+); (?P<catalog>\d+) (\d+) (?P<rest>\S.*)$")


def allowed(catalog: int, rest: str) -> bool:
    """True when `rest` starts with a type of `catalog`, followed by the entry's schema."""
    return any(rest.startswith(kind + " ") for kind in ALLOWED.get(catalog, ()))


def refused(lines: Iterable[str]) -> list[str]:
    """The entries that are not allowed; raises ValueError on a list it cannot read."""
    bad: list[str] = []
    entries = 0
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line.strip() or line.startswith(";"):
            continue
        match = LINE.match(line)
        if match is None:
            raise ValueError(f"not a line of pg_restore -l: {line[:80]!r}")
        entries += 1
        if not allowed(int(match.group("catalog")), match.group("rest")):
            bad.append(f"{match.group('catalog')} {match.group('rest')}")
    if entries == 0:
        raise ValueError("the dump lists no entry")
    return bad


def main() -> int:
    try:
        bad = refused(sys.stdin)
    except ValueError as error:
        print(f"dump_entries: {error}", file=sys.stderr)
        return 2
    for entry in bad:
        print(f"dump_entries: refused: {entry}", file=sys.stderr)
    if bad:
        print(f"dump_entries: {len(bad)} entries a dump of research never holds", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
