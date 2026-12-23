#!/usr/bin/env python3
"""The Spark's health check (docs/architecture/cutover.md, stage 2, decision 10).

Run as root by aetherspark-health.timer every 5 minutes, from the release checkout, with the
Spark's settings (/etc/aetherspark/stack.env). Standard library only (DGX OS's Python 3.12).

  run        one round: reads every condition, posts one fixed message when a problem starts and
             one when it ends, and once a day (the first round from 07:00 UTC) every open problem
             again and one heartbeat; what it cannot post waits in its state folder for the next
             round, and the round says so in the journal
  test       one test message now (the session's step 4): exit 0 when ntfy took it
  nas-token  the NAS's ntfy token, printed on a terminal only, for the owner to enter on the NAS
  mark-consistency
             consistency-last-ok now (aetherspark-consistency.service, after a check that passed)

Conditions, each with a fixed message (at most a stack service's or a unit's name, never data):
  - the disk of / or /srv above 85 %;
  - memory pressure: the kernel's 5-minute figure (`some avg300`) at 10 % or more;
  - no good snapshot for 26 hours (backup-last-ok, which only a successful backup run writes);
  - no successful consistency check for 26 hours (consistency-last-ok, written on exit 0 only);
  - a certificate with less than 14 days left: the CA's root and intermediate (read from the CA's
    container), and the one the NAS serves (backup-target-cert-end, recorded by each backup run;
    a date not recorded for two days is a problem of its own);
  - a stack service that up.sh left running (its list, stack-services.json) stopped or unhealthy
    in two rounds, 5 minutes apart; no list (the stack stopped on purpose, or not started yet): no
    container is looked at;
  - any aetherspark-* unit failed.

The messages go to ntfy's topic `spark` as the user `health-check`, with its token from the
opened secrets, through Traefik's fixed address on `ingress` (host flow H12, root only), trusting
only the CA's root. Nothing it reads is put into a message.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The Spark is Linux; the desktop's checks (`just ci` on Windows) import this module too
if sys.platform != "win32":
    import fcntl

DISK_LIMIT = 85.0  # % of the space a user may fill, as df counts it
PRESSURE_LIMIT = 10.0  # % of the last 5 minutes some task waited for memory
STAMP_AGE = dt.timedelta(hours=26)  # backup and consistency check, each once a day
CERT_LEFT = dt.timedelta(days=14)
CERT_RECORD_AGE = dt.timedelta(days=2)  # the NAS's end date, recorded at each nightly run
CONTAINER_GRACE = dt.timedelta(seconds=270)  # bad in two rounds, 5 minutes apart (timer jitter)
DAILY_HOUR = 7  # UTC: after the 02:00 backup and the 06:00 UTC consistency check
OUTBOX_MAX = 100  # messages kept for a later round; older ones are dropped, and the journal says so
TOPIC = "spark"
TOKEN_FORM = re.compile(r"[-_A-Za-z0-9]{29}")  # ntfy's: tk_ and 29 of these (ntfy/start.sh)
NAME_FORM = re.compile(r"[a-z0-9][a-z0-9@._-]{0,63}")

# Each problem: the message when it starts, and when it ends
TEXTS: dict[str, tuple[str, str]] = {
    "disk:/": (
        "The Spark's disk / is more than 85 % full",
        "The Spark's disk / is below 85 % again",
    ),
    "disk:/srv": (
        "The Spark's disk /srv is more than 85 % full",
        "The Spark's disk /srv is below 85 % again",
    ),
    "memory": ("Memory pressure on the Spark", "Memory pressure on the Spark has ended"),
    "backup": ("No good snapshot for 26 hours", "A good snapshot again"),
    "consistency": (
        "No successful consistency check for 26 hours",
        "The consistency check succeeded again",
    ),
    "cert:root": ("The CA's root has less than 14 days left", "The CA's root is renewed"),
    "cert:intermediate": (
        "The CA's intermediate has less than 14 days left",
        "The CA's intermediate is renewed",
    ),
    "cert:nas": (
        "The NAS's certificate has less than 14 days left",
        "The NAS's certificate is renewed",
    ),
    "cert:nas-unknown": (
        "The NAS's certificate end date was not recorded for two days",
        "The NAS's certificate end date is recorded again",
    ),
}


def texts(key: str) -> tuple[str, str]:
    """The fixed messages of a problem; a stack service's or a unit's name is the only part that
    varies, and only in the form a name of ours has."""
    if key in TEXTS:
        return TEXTS[key]
    kind, _, name = key.partition(":")
    shown = name if NAME_FORM.fullmatch(name) else "?"
    if kind == "container":
        return (
            f"Stack service {shown} is stopped or unhealthy",
            f"Stack service {shown} is healthy again",
        )
    if kind == "unit":
        return (f"Unit {shown} failed", f"Unit {shown} has not failed since")
    return ("An unknown problem", "An unknown problem ended")


@dataclass(frozen=True)
class Settings:
    place: str
    secrets_dir: Path
    marker_dir: Path
    state_dir: Path
    traefik: tuple[str, int]
    disks: tuple[str, ...]
    pressure_file: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        host, _, port = env.get("AETHERSPARK_HEALTH_TRAEFIK", "172.30.30.2:443").rpartition(":")
        marker = Path(env.get("AETHERSPARK_BACKUP_MARKER", "/srv/aetherspark/backup-last"))
        state = env.get("STATE_DIRECTORY") or env.get(
            "AETHERSPARK_HEALTH_STATE", "/var/lib/aetherspark/health"
        )
        return cls(
            place=env.get("AETHERSPARK_PLACE", "localhost"),
            secrets_dir=Path(env.get("AETHERSPARK_SECRETS_DIR", "/run/aetherspark/secrets")),
            marker_dir=marker.parent,
            state_dir=Path(state),
            traefik=(host, int(port)),
            disks=tuple(env.get("AETHERSPARK_HEALTH_DISKS", "/ /srv").split()),
            pressure_file=Path(env.get("AETHERSPARK_HEALTH_PRESSURE", "/proc/pressure/memory")),
        )

    @property
    def ntfy_name(self) -> str:
        return f"ntfy.aether.{self.place}"

    @property
    def services_file(self) -> Path:
        return self.secrets_dir.parent / "stack-services.json"


def log(line: str) -> None:
    print(f"health: {line}", flush=True)


# --- readings ---------------------------------------------------------------------------------


def _tool(name: str) -> str | None:
    return shutil.which(name)


def command(args: list[str], timeout: float = 30) -> str | None:
    """A fixed tool's output, or None when it is missing or fails (the reading is then unknown)."""
    found = _tool(args[0])
    if not found:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - fixed tools, no shell
            [found, *args[1:]], capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def disk_used(path: str) -> float | None:
    """The share of the space a user may fill that is used, as df shows it."""
    if sys.platform == "win32":
        return None
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    used = st.f_blocks - st.f_bfree
    total = used + st.f_bavail
    return 100.0 * used / total if total else None


def pressure(path: Path) -> float | None:
    try:
        text = path.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        return None
    m = re.search(r"^some .*\bavg300=([0-9.]+)", text, re.M)
    return float(m.group(1)) if m else None


def stamp(path: Path) -> dt.datetime | None:
    """A time written by a job as YYYY-MM-DDTHH:MM:SSZ, or None when missing or of another form."""
    try:
        text = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    try:
        return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
    except ValueError:
        return None


def modified(path: Path) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(path.stat().st_mtime, dt.UTC)
    except OSError:
        return None


def _tlv(data: bytes, i: int) -> tuple[int, bytes, int]:
    """One DER element at i: its tag, its value and where the next one starts."""
    if i + 2 > len(data):
        raise ValueError("truncated")
    tag, n = data[i], data[i + 1]
    i += 2
    if n & 0x80:
        k = n & 0x7F
        if k == 0 or k > 4 or i + k > len(data):
            raise ValueError("a length of another form")
        n = int.from_bytes(data[i : i + k], "big")
        i += k
    if i + n > len(data):
        raise ValueError("truncated")
    return tag, data[i : i + n], i + n


def not_after(pem: str) -> dt.datetime:
    """A PEM certificate's end date (its first certificate), read from its DER: the standard
    library has no public parser for it."""
    m = re.search(r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", pem, re.S)
    if not m:
        raise ValueError("no certificate")
    der = base64.b64decode("".join(m.group(1).split()), validate=True)
    _, cert, _ = _tlv(der, 0)
    _, tbs, _ = _tlv(cert, 0)
    tag, _, after = _tlv(tbs, 0)
    i = after if tag == 0xA0 else 0  # the version, when present
    for _ in range(3):  # serial number, signature algorithm, issuer
        _, _, i = _tlv(tbs, i)
    _, validity, _ = _tlv(tbs, i)
    _, _, k = _tlv(validity, 0)
    tag, value, _ = _tlv(validity, k)
    text = value.decode("ascii")
    if tag == 0x17:  # UTCTime: YYMMDDHHMMSSZ, years 50-99 are 19xx (RFC 5280)
        when = dt.datetime.strptime(text, "%y%m%d%H%M%SZ")
        if when.year >= 2050:
            when = when.replace(year=when.year - 100)
    elif tag == 0x18:  # GeneralizedTime
        when = dt.datetime.strptime(text, "%Y%m%d%H%M%SZ")
    else:
        raise ValueError("no validity time")
    return when.replace(tzinfo=dt.UTC)


class Probe:
    """What the check reads from the host; the tests give a stand-in."""

    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def disk(self, path: str) -> float | None:
        return disk_used(path)

    def memory(self) -> float | None:
        return pressure(self.s.pressure_file)

    def services(self) -> tuple[str, list[str]] | None:
        """up.sh's list: the project and the services it left running; None when there is none."""
        try:
            data = json.loads(self.s.services_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        project, services = data.get("project"), data.get("services")
        if not isinstance(project, str) or not isinstance(services, list):
            return None
        return project, [s for s in services if isinstance(s, str)]

    def containers(self, project: str) -> list[tuple[str, str, str]] | None:
        """(service, state, status) of every container of the project."""
        out = command(
            [
                "docker", "ps", "-a", "--no-trunc",
                "--filter", f"label=com.docker.compose.project={project}",
                "--format", '{{.Label "com.docker.compose.service"}}\t{{.State}}\t{{.Status}}',
            ]
        )  # fmt: skip
        if out is None:
            return None
        rows = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                rows.append((parts[0], parts[1], parts[2]))
        return rows

    def ca_file(self, project: str, name: str) -> str | None:
        """A file of the CA's certificates folder, from its running container."""
        ids = command(
            [
                "docker", "ps", "-q", "--filter", "status=running",
                "--filter", f"label=com.docker.compose.project={project}",
                "--filter", "label=com.docker.compose.service=step-ca",
            ]
        )  # fmt: skip
        if not ids or not ids.split():
            return None
        return command(["docker", "exec", ids.split()[0], "cat", f"/ca/certs/{name}"])

    def failed_units(self) -> list[str] | None:
        out = command(
            [
                "systemctl", "list-units", "--all", "--state=failed", "--plain", "--no-legend",
                "--no-pager", "aetherspark-*",
            ]
        )  # fmt: skip
        if out is None:
            return None
        return [line.split()[0] for line in out.splitlines() if line.split()]


# --- one round ----------------------------------------------------------------------------------

Reading = bool | None  # a problem, none, or unknown (the state stays as it was)


def readings(
    s: Settings, probe: Probe, now: dt.datetime, state: dict[str, Any]
) -> dict[str, Reading]:
    """Every condition as a problem (True), none (False) or unknown (None)."""
    got: dict[str, Reading] = {}
    for path in s.disks:
        used = probe.disk(path)
        got[f"disk:{path}"] = None if used is None else used > DISK_LIMIT
    figure = probe.memory()
    got["memory"] = None if figure is None else figure >= PRESSURE_LIMIT
    for key, name in (("backup", "backup-last-ok"), ("consistency", "consistency-last-ok")):
        when = stamp(s.marker_dir / name)
        got[key] = when is None or now - when > STAMP_AGE
    nas_end = stamp(s.marker_dir / "backup-target-cert-end")
    got["cert:nas"] = None if nas_end is None else nas_end - now < CERT_LEFT
    recorded = modified(s.marker_dir / "backup-target-cert-end")
    got["cert:nas-unknown"] = (
        nas_end is None or recorded is None or now - recorded > CERT_RECORD_AGE
    )

    listed = probe.services()
    if listed is not None:
        project, services = listed
        for name in ("root_ca.crt", "intermediate_ca.crt"):
            key = "cert:root" if name == "root_ca.crt" else "cert:intermediate"
            pem = probe.ca_file(project, name)
            try:
                got[key] = None if pem is None else not_after(pem) - now < CERT_LEFT
            except ValueError:
                got[key] = None
            if pem is not None and key == "cert:root":
                state["root_pem"] = pem
        rows = probe.containers(project)
        pending: dict[str, str] = state.setdefault("pending", {})
        for service in services:
            key = f"container:{service}"
            if rows is None:
                got[key] = None
                continue
            mine = [r for r in rows if r[0] == service]
            running = [r for r in mine if r[1] == "running"]
            bad = not running or any("(unhealthy)" in r[2] for r in running)
            if not bad:
                pending.pop(key, None)
                got[key] = False
                continue
            first = pending.setdefault(key, iso(now))
            got[key] = key in state.get("open", {}) or now - parse_iso(first) >= CONTAINER_GRACE
        for key in [k for k in pending if k.removeprefix("container:") not in services]:
            del pending[key]
    else:
        state.get("pending", {}).clear()

    failed = probe.failed_units()
    if failed is None:
        for key in state.get("open", {}):
            if key.startswith("unit:"):
                got[key] = None
    else:
        for unit in failed:
            got[f"unit:{unit}"] = True
        for key in state.get("open", {}):
            if key.startswith("unit:") and key not in got:
                got[key] = False
    return got


def iso(when: dt.datetime) -> str:
    return when.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)


def message(now: dt.datetime, title: str, body: str, priority: int) -> dict[str, Any]:
    return {"title": title, "body": f"{now:%Y-%m-%d %H:%M} UTC: {body}", "priority": priority}


def advance(
    state: dict[str, Any], got: Mapping[str, Reading], now: dt.datetime
) -> list[dict[str, Any]]:
    """The messages of this round: each problem that started or ended, then once a day the open
    ones again and the heartbeat. Updates the open problems in the state."""
    opened: dict[str, str] = state.setdefault("open", {})
    out: list[dict[str, Any]] = []
    for key, value in got.items():
        if value is True and key not in opened:
            opened[key] = iso(now)
            out.append(message(now, "Problem on the Spark", texts(key)[0], 4))
        elif value is False and key in opened:
            del opened[key]
            out.append(message(now, "Resolved on the Spark", texts(key)[1], 3))
    # A container no longer on up.sh's list (the stack stopped on purpose): no longer watched
    for key in [k for k in opened if k.startswith("container:") and k not in got]:
        del opened[key]
        name = key.removeprefix("container:")
        shown = name if NAME_FORM.fullmatch(name) else "?"
        out.append(
            message(
                now,
                "Resolved on the Spark",
                f"Stack service {shown} is no longer watched: the stack was stopped",
                3,
            )
        )
    today = now.date().isoformat()
    if now.hour >= DAILY_HOUR and state.get("daily") != today:
        state["daily"] = today
        for key in opened:
            if opened[key] != iso(now):
                out.append(message(now, "Still open on the Spark", texts(key)[0], 4))
        n = len(opened)
        open_text = "no problem open" if n == 0 else f"{n} problem{'s' if n != 1 else ''} open"
        out.append(
            message(now, "Heartbeat from the Spark", f"The health check runs; {open_text}", 2)
        )
    return out


# --- posting --------------------------------------------------------------------------------------


def token(path: Path) -> str:
    """ntfy's token from its sealed secret: tk_ and the secret's first 29 characters."""
    head = path.read_bytes()[:29].decode("ascii", errors="replace")
    if not TOKEN_FORM.fullmatch(head):
        raise ValueError(f"{path.name} is not of a token's form")
    return "tk_" + head


class Poster:
    """POSTs to ntfy's topic through Traefik, by its name, trusting only the CA's root."""

    def __init__(self, s: Settings, root_pem: str, bearer: str) -> None:
        self.s, self.root_pem, self.bearer = s, root_pem, bearer

    def post(self, msg: Mapping[str, Any]) -> str | None:
        """None when ntfy took the message, else a short reason (no data)."""
        try:
            # Only the CA's root: given cadata, no system root is loaded
            ctx = ssl.create_default_context(cadata=self.root_pem)
            raw = socket.create_connection(self.s.traefik, timeout=10)
            sock = ctx.wrap_socket(raw, server_hostname=self.s.ntfy_name)
            conn = http.client.HTTPSConnection(
                self.s.ntfy_name, self.s.traefik[1], timeout=10, context=ctx
            )
            conn.sock = sock
            conn.request(
                "POST",
                f"/{TOPIC}",
                body=str(msg["body"]).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self.bearer}",
                    "Title": str(msg["title"]),
                    "Priority": str(msg["priority"]),
                    "Content-Type": "text/plain; charset=utf-8",
                },
            )
            status = conn.getresponse().status
            conn.close()
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            return type(exc).__name__
        return None if status == 200 else f"status {status}"


def flush(state: dict[str, Any], poster: Poster | None) -> tuple[int, str | None]:
    """Posts the waiting messages in order, up to the first that fails; returns how many went and
    why the rest wait."""
    box: list[dict[str, Any]] = state.setdefault("outbox", [])
    if len(box) > OUTBOX_MAX:
        log(f"{len(box) - OUTBOX_MAX} older messages dropped, ntfy was not reached for long")
        del box[: len(box) - OUTBOX_MAX]
    if poster is None:
        return 0, "no token or CA root"
    sent = 0
    while box:
        reason = poster.post(box[0])
        if reason is not None:
            return sent, reason
        box.pop(0)
        sent += 1
    return sent, None


# --- state -------------------------------------------------------------------------------------


@contextmanager
def locked_state(s: Settings) -> Iterator[dict[str, Any]]:
    """The state, under a lock (a test message by hand and a round never overlap), written back
    whole at the end."""
    s.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(s.state_dir / "lock", "a", encoding="ascii") as lock:
        if sys.platform != "win32":
            fcntl.flock(lock, fcntl.LOCK_EX)
        path = s.state_dir / "state.json"
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            state = {}
        except (OSError, ValueError):
            log("the state was unreadable: starting afresh")
            state = {}
        yield state
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)


def poster_for(s: Settings, state: Mapping[str, Any]) -> Poster | None:
    root = state.get("root_pem")
    try:
        bearer = token(s.secrets_dir / "ntfy-health-token")
    except (OSError, ValueError) as exc:
        log(f"no token for ntfy ({type(exc).__name__}): the messages wait")
        return None
    if not isinstance(root, str):
        log("no CA root read yet: the messages wait")
        return None
    return Poster(s, root, bearer)


def run_round(s: Settings, probe: Probe, now: dt.datetime) -> int:
    with locked_state(s) as state:
        got = readings(s, probe, now, state)
        new = advance(state, got, now)
        state.setdefault("outbox", []).extend(new)
        sent, reason = flush(state, poster_for(s, state))
        opened = sorted(state["open"])
        log(f"{len(opened)} problems open" + (f": {', '.join(opened)}" if opened else ""))
        waiting = len(state["outbox"])
        if waiting:
            log(f"{sent} messages posted, {waiting} waiting (ntfy not reached: {reason})")
        elif sent:
            log(f"{sent} messages posted")
    return 0


def run_test(s: Settings, probe: Probe, now: dt.datetime) -> int:
    with locked_state(s) as state:
        listed = probe.services()
        if listed is not None:
            pem = probe.ca_file(listed[0], "root_ca.crt")
            if pem is not None:
                state["root_pem"] = pem
        poster = poster_for(s, state)
        if poster is None:
            return 1
        reason = poster.post(
            message(now, "Test from the Spark", "A test message from the health check", 3)
        )
    if reason is not None:
        log(f"the test message was not taken ({reason})")
        return 1
    log("the test message was taken")
    return 0


def nas_token(s: Settings, out: Any = sys.stdout) -> int:
    """Printed only on a terminal: never into a file, a pipe or a log."""
    if not out.isatty():
        print(
            "health: nas-token prints only on a terminal (the owner's SSH session)", file=sys.stderr
        )
        return 2
    try:
        value = token(s.secrets_dir / "ntfy-nas-token")
    except (OSError, ValueError) as exc:
        print(f"health: no NAS token ({type(exc).__name__}): is the stack up?", file=sys.stderr)
        return 1
    print(value, file=out)
    return 0


def mark_consistency(s: Settings, now: dt.datetime) -> int:
    """consistency-last-ok, next to the backup's marker: aetherspark-consistency.service runs this
    after its check, and systemd runs it only when the check exited 0. A new file moved over the
    old one, never half-written."""
    path = s.marker_dir / "consistency-last-ok"
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(iso(now) + "\n")
    os.replace(tmp, path)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("command", choices=["run", "test", "nas-token", "mark-consistency"])
    args = parser.parse_args(argv)
    s = Settings.from_env(os.environ)
    now = dt.datetime.now(dt.UTC)
    if args.command == "run":
        return run_round(s, Probe(s), now)
    if args.command == "test":
        return run_test(s, Probe(s), now)
    if args.command == "mark-consistency":
        return mark_consistency(s, now)
    return nas_token(s)


if __name__ == "__main__":
    sys.exit(main())
