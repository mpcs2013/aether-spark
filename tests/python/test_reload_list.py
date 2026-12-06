"""deploy/compose/stack/reload/: the reviewed lists `just reload` takes (data-plane.md, 4c2;
ADR-0007 note of 2026-12-03). reload.sh refuses a bad list itself; these checks keep a bad one from
being merged at all: one accession number per line, each once, in order, LF endings."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LISTS = sorted((ROOT / "deploy" / "compose" / "stack" / "reload").glob("*.txt"))
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")


def test_there_is_the_4c_list() -> None:
    assert [p.name for p in LISTS] == ["2026-12-4c.txt"]


@pytest.mark.parametrize("path", LISTS, ids=lambda p: p.name)
def test_a_list_is_one_accession_number_per_line_each_once_in_order(path: Path) -> None:
    data = path.read_bytes()
    assert b"\r" not in data
    assert data.endswith(b"\n")
    lines = data.decode("ascii").splitlines()
    assert lines
    assert all(ACCESSION.fullmatch(line) for line in lines)
    assert lines == sorted(set(lines))


def test_the_4c_list_holds_the_284_combined_filings_whose_labels_change() -> None:
    # The 291 combined filings of the survey of 2026-12-03 less Revlon's 7 of 2019-2021, whose
    # co-registrant the SEC's headers do not list: their labels stay (the owner's choice of
    # 2026-12-06), so they are not reloaded
    lines = (ROOT / "deploy" / "compose" / "stack" / "reload" / "2026-12-4c.txt").read_text(
        encoding="ascii"
    )
    accessions = lines.splitlines()
    assert len(accessions) == 284
    revlon_kept = {
        "0000887921-19-000014",
        "0000887921-19-000017",
        "0000887921-20-000006",
        "0000887921-20-000009",
        "0000887921-20-000016",
        "0000887921-20-000019",
        "0000887921-21-000003",
    }
    assert not revlon_kept & set(accessions)
