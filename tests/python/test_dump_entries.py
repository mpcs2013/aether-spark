"""deploy/backup/dump_entries.py: the allow-list a data Postgres dump passes before the restore
loads it (cutover.md, stage 2, decision 8; PR 3b). The allowed lines are in the form of a real
dump of research (pg_restore -l, Postgres 18.7, 2026-12-22)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "deploy" / "backup" / "dump_entries.py"
sys.path.insert(0, str(TOOL.parent))
import dump_entries  # noqa: E402

HEADER = """;
; Archive created at 2026-12-22 05:58:35 UTC
;     dbname: research
;
; Selected TOC Entries:
;
"""
REAL = [
    "8; 2615 16403 SCHEMA - ingest_ops data_owner",
    "230; 1259 16488 TABLE ingest_ops job_runs data_owner",
    "229; 1259 16487 SEQUENCE ingest_ops job_runs_id_seq data_owner",
    "3341; 0 0 SEQUENCE OWNED BY ingest_ops job_runs_id_seq data_owner",
    "3417; 2604 16614 DEFAULT ingest_ops wolverine_node_records id data_owner",
    "3601; 0 16488 TABLE DATA ingest_ops job_runs data_owner",
    "3700; 0 0 SEQUENCE SET ingest_ops job_runs_id_seq data_owner",
    "3456; 2606 16504 CONSTRAINT ingest_ops job_runs PK_job_runs data_owner",
    "3496; 2606 16505 FK CONSTRAINT ingest_ops job_runs FK_job_runs_filings data_owner",
    "3453; 1259 16511 INDEX ingest_ops IX_job_runs_accession_no data_owner",
    "3677; 0 0 ACL - SCHEMA ingest_ops data_owner",
    "3678; 0 0 ACL ingest_ops TABLE job_runs data_owner",
    "2210; 826 16599 DEFAULT ACL ref DEFAULT PRIVILEGES FOR TABLES data_owner",
]


def _run(text: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - the repository's tool, a fixed interpreter
        [sys.executable, "-I", str(TOOL)], input=text, capture_output=True, text=True, check=False
    )


def test_a_real_dump_s_list_passes() -> None:
    done = _run(HEADER + "\n".join(REAL) + "\n")
    assert done.returncode == 0, done.stderr
    assert dump_entries.refused(REAL) == []


@pytest.mark.parametrize(
    "line",
    [
        "300; 1255 16700 FUNCTION ref evil() data_owner",
        "301; 2620 16701 TRIGGER ref filings evil data_owner",
        # a trigger whose type text reads like an allowed one: its catalog gives it away
        "302; 2620 16702 CONSTRAINT ref filings evil data_owner",
        "303; 3079 16703 EXTENSION - plpython3u",
        "304; 0 0 COMMENT - EXTENSION plpython3u",
        "305; 1259 16704 MATERIALIZED VIEW ref evil data_owner",
        "306; 1259 16705 FOREIGN TABLE ref evil data_owner",
        "307; 3256 16706 POLICY ref filings evil data_owner",
        "308; 2618 16707 RULE ref filings evil data_owner",
        "309; 3466 16708 EVENT TRIGGER - evil data_owner",
        "310; 1255 16709 PROCEDURE ref evil() data_owner",
        "311; 0 0 DATABASE PROPERTIES - research data_owner",
    ],
)
def test_every_other_entry_is_refused_by_name(line: str) -> None:
    parts = re.match(r"^\d+; (\d+) \d+ (.*)$", line)
    assert parts is not None
    named = f"{parts[1]} {parts[2]}"  # the catalog and the entry, as the tool names it
    done = _run(HEADER + "\n".join([*REAL, line]) + "\n")
    assert done.returncode == 1
    assert f"refused: {named}" in done.stderr
    assert dump_entries.refused([*REAL, line]) == [named]


def test_a_type_alone_without_its_schema_is_not_a_match() -> None:
    # "TABLE" must be followed by the entry's schema, so "TABLEX" or a bare type never passes
    assert dump_entries.refused(["5; 1259 1 TABLEX ref t data_owner"]) != []
    assert dump_entries.refused(["5; 1259 1 TABLE"]) != []


@pytest.mark.parametrize("text", ["", HEADER, HEADER + "not a list line\n"])
def test_an_empty_or_unreadable_list_stops_the_restore(text: str) -> None:
    assert _run(text).returncode == 2
