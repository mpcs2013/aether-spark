"""deploy/host/health_check.py, the Spark's health check (cutover.md, stage 2, decision 10), with
a stand-in for what it reads from the host and for ntfy: each condition, one message when a
problem starts and one when it ends, an unknown reading changing nothing, the daily repeat and
heartbeat, the messages that wait while ntfy cannot be reached, the fixed texts, and the NAS's
token printed on a terminal only. The real post through Traefik is the stack test's (E13)."""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy" / "host"))
import health_check as hc  # noqa: E402

# Two throw-away self-signed certificates (their keys were never kept): one ending in UTCTime,
# 2027-01-22 07:32:44, one in GeneralizedTime, 2052-12-26 07:32:44 (made with openssl, 2026-12-23)
CERT_2027 = """-----BEGIN CERTIFICATE-----
MIIBkjCCATmgAwIBAgIUBRJYJlS9tjmizkP8OcwCFq3e/j4wCgYIKoZIzj0EAwIw
HzEdMBsGA1UEAwwUaGVhbHRoIGNoZWNrIHRlc3QgMzAwHhcNMjYxMjIzMDczMjQ0
WhcNMjcwMTIyMDczMjQ0WjAfMR0wGwYDVQQDDBRoZWFsdGggY2hlY2sgdGVzdCAz
MDBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABCHggbZSE3JVEnUDjEfsCFctH1Hd
Srlmk4BTNUvskn60EsocJVexSyJyXLwH3RJ2mH7FqssLTZH8uHob1SN2tmejUzBR
MB0GA1UdDgQWBBT+ruJb4ol7afV7y5ltuhKs8r7MZjAfBgNVHSMEGDAWgBT+ruJb
4ol7afV7y5ltuhKs8r7MZjAPBgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMCA0cA
MEQCIE1XcUUpaiAC2NzNOzuMHDSimn9yahkIm+5MK21BhkSaAiAc10Pfo2UWwXDU
jlDn9UlviNDvFMMlYIho16mjM/xJTA==
-----END CERTIFICATE-----
"""
CERT_2052 = """-----BEGIN CERTIFICATE-----
MIIBmDCCAT+gAwIBAgIUTq5BbuVFBjNBK/3z+ikp815CJ7cwCgYIKoZIzj0EAwIw
ITEfMB0GA1UEAwwWaGVhbHRoIGNoZWNrIHRlc3QgOTUwMDAgFw0yNjEyMjMwNzMy
NDRaGA8yMDUyMTIyNjA3MzI0NFowITEfMB0GA1UEAwwWaGVhbHRoIGNoZWNrIHRl
c3QgOTUwMDBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABEgIuHZL1nT5Zhh01bon
O51aXuNTIBVulMwOUIRw7TgAmsrqfUSLPaw/Sw+YLA5tYhmFJJZQgfcjblcBkjsG
s9SjUzBRMB0GA1UdDgQWBBSCPtLiEwNPpJF4QPT8D+zOnOQHBzAfBgNVHSMEGDAW
gBSCPtLiEwNPpJF4QPT8D+zOnOQHBzAPBgNVHRMBAf8EBTADAQH/MAoGCCqGSM49
BAMCA0cAMEQCIFL9beokOjpi0g69tPhb/bpDU5zYzKuhegMPYJJ1eDOCAiAePKwI
zRRJILssHt7sr3HMCxDLexvM2YmXMEv0BbENvA==
-----END CERTIFICATE-----
"""
STORE_VALUE = (
    "abcdefghijklmnopqrstuvwxyz0123"  # stands in for a secret of the store's 30 characters
)
UTC = dt.UTC
# 2027-01-10 at 03:00 UTC: before the daily round's hour
T0 = dt.datetime(2027, 1, 10, 3, 0, tzinfo=UTC)


def stamp_file(path: Path, when: dt.datetime, written: dt.datetime = T0) -> None:
    """A job's time file, as if the job wrote it at `written` (the test's clock, not the host's)."""
    path.write_text(hc.iso(when) + "\n", encoding="ascii")
    os.utime(path, (written.timestamp(), written.timestamp()))


class StandIn(hc.Probe):
    """The host as a test sets it: every reading fine unless changed."""

    def __init__(self, s: hc.Settings) -> None:
        super().__init__(s)
        self.disks: dict[str, float | None] = {"/": 40.0, "/srv": 40.0}
        self.figure: float | None = 0.5
        self.listed: tuple[str, list[str]] | None = ("aetherspark", ["traefik", "ntfy"])
        self.rows: list[tuple[str, str, str]] | None = [
            ("traefik", "running", "Up 2 hours (healthy)"),
            ("ntfy", "running", "Up 2 hours (healthy)"),
            ("cert-bootstrap", "exited", "Exited (0) 2 hours ago"),
        ]
        self.files: dict[str, str | None] = {
            "root_ca.crt": CERT_2052,
            "intermediate_ca.crt": CERT_2052,
        }
        self.failed: list[str] | None = []

    def disk(self, path: str) -> float | None:
        return self.disks.get(path)

    def memory(self) -> float | None:
        return self.figure

    def services(self) -> tuple[str, list[str]] | None:
        return self.listed

    def containers(self, project: str) -> list[tuple[str, str, str]] | None:
        assert project == "aetherspark"
        return self.rows

    def ca_file(self, project: str, name: str) -> str | None:
        return self.files.get(name)

    def failed_units(self) -> list[str] | None:
        return self.failed


@pytest.fixture
def s(tmp_path: Path) -> hc.Settings:
    secrets = tmp_path / "run" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "ntfy-health-token").write_text(STORE_VALUE, encoding="ascii")
    (secrets / "ntfy-nas-token").write_text(STORE_VALUE[::-1], encoding="ascii")
    marker = tmp_path / "srv"
    marker.mkdir()
    return hc.Settings(
        place="home.arpa",
        secrets_dir=secrets,
        marker_dir=marker,
        state_dir=tmp_path / "state",
        traefik=("172.30.30.2", 443),
        disks=("/", "/srv"),
        pressure_file=tmp_path / "pressure",
    )


def healthy(s: hc.Settings, now: dt.datetime) -> StandIn:
    """A Spark with a snapshot and a check an hour ago and the NAS's certificate recorded."""
    stamp_file(s.marker_dir / "backup-last-ok", now - dt.timedelta(hours=1), now)
    stamp_file(s.marker_dir / "consistency-last-ok", now - dt.timedelta(hours=1), now)
    stamp_file(s.marker_dir / "backup-target-cert-end", now + dt.timedelta(days=60), now)
    return StandIn(s)


def one_round(
    s: hc.Settings, probe: hc.Probe, now: dt.datetime, state: dict[str, Any]
) -> list[str]:
    """The round's messages as 'title: text' (the time prefix dropped)."""
    got = hc.readings(s, probe, now, state)
    return [f"{m['title']}: {m['body'].split(': ', 1)[1]}" for m in hc.advance(state, got, now)]


# --- readings -----------------------------------------------------------------------------------


def test_not_after_reads_both_time_forms() -> None:
    assert hc.not_after(CERT_2027) == dt.datetime(2027, 1, 22, 7, 32, 44, tzinfo=UTC)
    assert hc.not_after(CERT_2052) == dt.datetime(2052, 12, 26, 7, 32, 44, tzinfo=UTC)


@pytest.mark.parametrize(
    "pem",
    ["", "not a certificate", "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"],
)
def test_not_after_refuses_what_is_no_certificate(pem: str) -> None:
    with pytest.raises(ValueError):
        hc.not_after(pem)


def test_pressure_reads_the_five_minute_figure(tmp_path: Path) -> None:
    f = tmp_path / "memory"
    f.write_text(
        "some avg10=50.00 avg60=20.00 avg300=12.50 total=1\nfull avg10=0 avg60=0 avg300=0 total=0\n"
    )
    assert hc.pressure(f) == 12.5
    assert hc.pressure(tmp_path / "missing") is None


def test_a_healthy_spark_has_no_problem(s: hc.Settings) -> None:
    state: dict[str, Any] = {}
    assert one_round(s, healthy(s, T0), T0, state) == []
    assert state["open"] == {}


@pytest.mark.parametrize(
    ("change", "key", "started"),
    [
        (
            lambda p, s: p.disks.__setitem__("/", 90.0),
            "disk:/",
            "The Spark's disk / is more than 85 % full",
        ),
        (
            lambda p, s: p.disks.__setitem__("/srv", 85.5),
            "disk:/srv",
            "The Spark's disk /srv is more than 85 % full",
        ),
        (lambda p, s: setattr(p, "figure", 10.0), "memory", "Memory pressure on the Spark"),
        (
            lambda p, s: stamp_file(s.marker_dir / "backup-last-ok", T0 - dt.timedelta(hours=27)),
            "backup",
            "No good snapshot for 26 hours",
        ),
        (
            lambda p, s: (s.marker_dir / "backup-last-ok").unlink(),
            "backup",
            "No good snapshot for 26 hours",
        ),
        (
            lambda p, s: stamp_file(
                s.marker_dir / "consistency-last-ok", T0 - dt.timedelta(hours=27)
            ),
            "consistency",
            "No successful consistency check for 26 hours",
        ),
        (
            lambda p, s: stamp_file(
                s.marker_dir / "backup-target-cert-end", T0 + dt.timedelta(days=13)
            ),
            "cert:nas",
            "The NAS's certificate has less than 14 days left",
        ),
        (
            lambda p, s: p.files.__setitem__("root_ca.crt", CERT_2027),
            "cert:root",
            "The CA's root has less than 14 days left",
        ),
        (
            lambda p, s: p.files.__setitem__("intermediate_ca.crt", CERT_2027),
            "cert:intermediate",
            "The CA's intermediate has less than 14 days left",
        ),
        (
            lambda p, s: setattr(p, "failed", ["aetherspark-backup.service"]),
            "unit:aetherspark-backup.service",
            "Unit aetherspark-backup.service failed",
        ),
    ],
)
def test_each_condition_starts_and_ends_once(
    s: hc.Settings, change: Any, key: str, started: str
) -> None:
    probe = healthy(s, T0)
    state: dict[str, Any] = {}
    change(probe, s)
    assert one_round(s, probe, T0, state) == [f"Problem on the Spark: {started}"]
    assert list(state["open"]) == [key]
    # The same problem five minutes later: no second message
    assert one_round(s, probe, T0 + dt.timedelta(minutes=5), state) == []
    # Mended
    fine = healthy(s, T0)
    assert one_round(s, fine, T0 + dt.timedelta(minutes=10), state) == [
        f"Resolved on the Spark: {hc.texts(key)[1]}"
    ]
    assert state["open"] == {}


def test_the_nas_end_date_not_recorded_for_two_days(s: hc.Settings) -> None:
    probe = healthy(s, T0)
    f = s.marker_dir / "backup-target-cert-end"
    old = (T0 - dt.timedelta(days=3)).timestamp()
    os.utime(f, (old, old))
    state: dict[str, Any] = {}
    assert one_round(s, probe, T0, state) == [
        "Problem on the Spark: The NAS's certificate end date was not recorded for two days"
    ]
    f.unlink()
    assert one_round(s, probe, T0 + dt.timedelta(minutes=5), state) == []
    assert list(state["open"]) == ["cert:nas-unknown"]


@pytest.mark.parametrize(
    "row",
    [
        None,
        ("ntfy", "exited", "Exited (1) 1 minute ago"),
        ("ntfy", "running", "Up 9 minutes (unhealthy)"),
    ],
)
def test_a_stack_service_down_counts_after_two_rounds(s: hc.Settings, row: Any) -> None:
    probe = healthy(s, T0)
    assert probe.rows is not None
    probe.rows = [r for r in probe.rows if r[0] != "ntfy"] + ([row] if row else [])
    state: dict[str, Any] = {}
    # The first round sees it: not yet a problem (a restart takes a moment)
    assert one_round(s, probe, T0, state) == []
    assert one_round(s, probe, T0 + dt.timedelta(minutes=5), state) == [
        "Problem on the Spark: Stack service ntfy is stopped or unhealthy"
    ]
    probe.rows.append(("ntfy", "running", "Up 1 minute (healthy)"))
    probe.rows = [r for r in probe.rows if r != row]
    assert one_round(s, probe, T0 + dt.timedelta(minutes=10), state) == [
        "Resolved on the Spark: Stack service ntfy is healthy again"
    ]


def test_a_service_back_within_a_round_is_no_problem(s: hc.Settings) -> None:
    probe = healthy(s, T0)
    assert probe.rows is not None
    probe.rows = [r for r in probe.rows if r[0] != "ntfy"]
    state: dict[str, Any] = {}
    assert one_round(s, probe, T0, state) == []
    probe.rows.append(("ntfy", "running", "Up 1 minute (health: starting)"))
    assert one_round(s, probe, T0 + dt.timedelta(minutes=5), state) == []
    assert state["pending"] == {}


def test_a_stack_stopped_on_purpose_is_no_longer_watched(s: hc.Settings) -> None:
    probe = healthy(s, T0)
    probe.rows = []
    state: dict[str, Any] = {}
    one_round(s, probe, T0, state)
    assert sorted(one_round(s, probe, T0 + dt.timedelta(minutes=5), state)) == [
        "Problem on the Spark: Stack service ntfy is stopped or unhealthy",
        "Problem on the Spark: Stack service traefik is stopped or unhealthy",
    ]
    probe.listed = None  # `just down` removed up.sh's list
    assert sorted(one_round(s, probe, T0 + dt.timedelta(minutes=10), state)) == [
        "Resolved on the Spark: Stack service ntfy is no longer watched: the stack was stopped",
        "Resolved on the Spark: Stack service traefik is no longer watched: the stack was stopped",
    ]
    assert state["open"] == {}


def test_an_unknown_reading_changes_nothing(s: hc.Settings) -> None:
    probe = healthy(s, T0)
    probe.disks["/"] = 95.0
    probe.failed = ["aetherspark-stack.service"]
    state: dict[str, Any] = {}
    assert len(one_round(s, probe, T0, state)) == 2
    probe.disks["/"] = None
    probe.failed = None
    probe.rows = None
    probe.files = {}
    assert one_round(s, probe, T0 + dt.timedelta(minutes=5), state) == []
    assert sorted(state["open"]) == ["disk:/", "unit:aetherspark-stack.service"]


def test_messages_are_fixed_texts(s: hc.Settings) -> None:
    probe = healthy(s, T0)
    probe.disks["/"] = 91.234
    probe.figure = 77.7
    probe.failed = ["aetherspark-$(id).service"]
    probe.listed = ("aetherspark", ["Odd Name"])
    probe.rows = []
    state: dict[str, Any] = {}
    one_round(s, probe, T0, state)
    texts = one_round(s, probe, T0 + dt.timedelta(minutes=5), state)
    joined = " ".join(texts) + " ".join(state["open"].values())
    assert "91" not in joined and "77" not in joined
    assert "Unit ? failed" in " ".join(one_round(s, probe, T0, {}))
    assert "Stack service ? is stopped or unhealthy" in " ".join(texts)


# --- the daily round ------------------------------------------------------------------------------


def test_the_heartbeat_and_open_problems_once_a_day_from_seven(s: hc.Settings) -> None:
    probe = healthy(s, T0)
    probe.disks["/srv"] = 90.0
    state: dict[str, Any] = {}
    assert one_round(s, probe, T0, state) == [
        "Problem on the Spark: The Spark's disk /srv is more than 85 % full"
    ]
    before = T0.replace(hour=6, minute=59)
    assert one_round(s, probe, before, state) == []
    seven = T0.replace(hour=7, minute=1)
    assert one_round(s, probe, seven, state) == [
        "Still open on the Spark: The Spark's disk /srv is more than 85 % full",
        "Heartbeat from the Spark: The health check runs; 1 problem open",
    ]
    assert one_round(s, probe, seven + dt.timedelta(minutes=5), state) == []
    next_day = seven + dt.timedelta(days=1)
    probe = healthy(s, next_day)  # the night's backup and check, and /srv mended
    assert one_round(s, probe, next_day, state) == [
        "Resolved on the Spark: The Spark's disk /srv is below 85 % again",
        "Heartbeat from the Spark: The health check runs; no problem open",
    ]


def test_a_problem_new_in_the_daily_round_is_not_repeated(s: hc.Settings) -> None:
    probe = healthy(s, T0)
    probe.figure = 50.0
    seven = T0.replace(hour=7)
    assert one_round(s, probe, seven, {}) == [
        "Problem on the Spark: Memory pressure on the Spark",
        "Heartbeat from the Spark: The health check runs; 1 problem open",
    ]


# --- posting --------------------------------------------------------------------------------------


class Ntfy:
    """Takes messages while up; refuses with a reason while down."""

    def __init__(self) -> None:
        self.up = True
        self.taken: list[str] = []

    def post(self, _poster: hc.Poster, msg: dict[str, Any]) -> str | None:
        if not self.up:
            return "ConnectionRefusedError"
        self.taken.append(f"{msg['title']}: {msg['body'].split(': ', 1)[1]}")
        return None


@pytest.fixture
def ntfy(monkeypatch: pytest.MonkeyPatch) -> Ntfy:
    n = Ntfy()
    monkeypatch.setattr(hc.Poster, "post", lambda self, msg: n.post(self, msg))
    return n


def test_messages_wait_while_ntfy_is_down_and_go_in_order(
    s: hc.Settings, ntfy: Ntfy, capsys: pytest.CaptureFixture[str]
) -> None:
    probe = healthy(s, T0)
    ntfy.up = False
    probe.disks["/"] = 99.0
    hc.run_round(s, probe, T0)
    probe.disks["/"] = 10.0
    hc.run_round(s, probe, T0 + dt.timedelta(minutes=5))
    assert ntfy.taken == []
    assert "2 waiting (ntfy not reached: ConnectionRefusedError)" in capsys.readouterr().out
    ntfy.up = True
    hc.run_round(s, probe, T0 + dt.timedelta(minutes=10))
    assert ntfy.taken == [
        "Problem on the Spark: The Spark's disk / is more than 85 % full",
        "Resolved on the Spark: The Spark's disk / is below 85 % again",
    ]
    state = json.loads((s.state_dir / "state.json").read_text())
    assert state["outbox"] == []
    if os.name == "posix":  # modes mean nothing on the desktop's Windows
        assert (s.state_dir / "state.json").stat().st_mode & 0o777 == 0o600
        assert (s.state_dir).stat().st_mode & 0o777 == 0o700


def test_without_the_token_the_messages_wait(s: hc.Settings, ntfy: Ntfy) -> None:
    (s.secrets_dir / "ntfy-health-token").unlink()  # `just down` emptied the secrets folder
    probe = healthy(s, T0)
    probe.figure = 30.0
    hc.run_round(s, probe, T0)
    assert ntfy.taken == []
    assert len(json.loads((s.state_dir / "state.json").read_text())["outbox"]) == 1


def test_the_outbox_keeps_the_newest_hundred(s: hc.Settings, ntfy: Ntfy) -> None:
    state: dict[str, Any] = {"outbox": [hc.message(T0, "t", f"m{i}", 3) for i in range(130)]}
    ntfy.up = False
    hc.flush(state, hc.Poster(s, CERT_2052, "tk_x"))
    assert len(state["outbox"]) == 100
    assert state["outbox"][0]["body"].endswith("m30")


def test_the_test_message(s: hc.Settings, ntfy: Ntfy) -> None:
    assert hc.run_test(s, healthy(s, T0), T0) == 0
    assert ntfy.taken == ["Test from the Spark: A test message from the health check"]
    ntfy.up = False
    assert hc.run_test(s, healthy(s, T0), T0) == 1


def test_the_test_message_needs_the_ca_root(s: hc.Settings, ntfy: Ntfy) -> None:
    probe = healthy(s, T0)
    probe.listed = None
    assert hc.run_test(s, probe, T0) == 1
    assert ntfy.taken == []


def test_the_token_is_tk_and_the_secrets_first_29(s: hc.Settings, tmp_path: Path) -> None:
    assert hc.token(s.secrets_dir / "ntfy-health-token") == "tk_" + STORE_VALUE[:29]
    bad = tmp_path / "bad"
    bad.write_text("abc/" + STORE_VALUE, encoding="ascii")
    with pytest.raises(ValueError):
        hc.token(bad)
    short = tmp_path / "short"
    short.write_text("abc", encoding="ascii")
    with pytest.raises(ValueError):
        hc.token(short)


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_the_nas_token_only_on_a_terminal(s: hc.Settings) -> None:
    piped = io.StringIO()
    assert hc.nas_token(s, piped) == 2
    assert piped.getvalue() == ""
    term = Terminal()
    assert hc.nas_token(s, term) == 0
    assert term.getvalue() == "tk_" + STORE_VALUE[::-1][:29] + "\n"


def test_mark_consistency_writes_a_time_the_check_reads(s: hc.Settings) -> None:
    assert hc.mark_consistency(s, T0) == 0
    path = s.marker_dir / "consistency-last-ok"
    assert hc.stamp(path) == T0
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o644
