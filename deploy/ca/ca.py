"""AetherSpark's certificate authority (compose-base.md, "Certificates"). Standard library; needs
Docker and `age`; runs in WSL2, in CI and on the Spark.

    python3 -I deploy/ca/ca.py COMMAND

    init                 once per machine: root and intermediate with name constraints, the
                         root key sealed into the store, then `configure`
    configure            write step-ca's ca.json: policy, the ACME provisioner for Traefik, one
                         JWK provisioner per `step-ca-provisioner-<service>` secret, and the
                         NAS's own provisioner, `nas-backup`
    volumes              create the volumes the stack user must own, and give them to it
    prepare              for `just up`: volumes, init when there is no CA, configure (restarts a
                         running step-ca when its ca.json changed)
    status               the intermediate's remaining validity; exit 1 below 60 days
    root                 print the root certificate (for the trust runbook)
    renew-intermediate   sign a new intermediate with the sealed root key
    sign-request nas-backup FILE
                         sign the NAS's certificate request FILE (cutover.md, stage 2, decision
                         7): the certificate and the root next to it, the hashes to compare

The place (`AETHERSPARK_PLACE`, default `localhost`) gives the suffix `aether.<place>` that the root
and the intermediate are constrained to. The root key exists unencrypted only in a container's
in-memory folder and in this process; it leaves over a pipe into `age`, never onto a disk.

`nas-backup` signs one certificate for a device outside the stack: `backup.aether.<place>` whatever
the request asks, server use only, 90 days, no renewal through the CA, P-256 or RSA keys of at
least 2048 bits. It is the only provisioner that issues that name (Traefik's refuses it), though
not the only way: the intermediate key with `step-ca-password` could sign it too (threat model,
T18). Its password is generated here and sealed into the store beside the root key, outside the
manifest, so no unseal (the boot service's included) opens it: only `sign-request` does, over a
pipe into the signing container's in-memory folder.

Exit codes: 0 done, 1 a finding (expiry, already initialised), 2 unusable input or a missing tool.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import functools
import hashlib
import json
import os
import re
import secrets as token
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy" / "secret-store"))
import secret_store  # noqa: E402

# The stack's step image (step-ca and the step CLI, built from source by Compose from
# deploy/compose/stack/step-ca/Dockerfile); `just up` builds it before this tool runs
IMAGE = "aetherspark/step-ca:local"
VOLUME = "step-ca"  # step-ca's Compose volume, mounted at /ca
# Other volumes a service running as the stack user writes into (a new volume is root's)
DATA_VOLUMES = (
    "postgres-auth-data",
    "postgres-data-data",
    "clickhouse-data",
    "clickhouse-backup",
    "ntfy-cache",
)
PLACES = ("localhost", "home.arpa")
PROVISIONER_PREFIX = "step-ca-provisioner-"
ROOT_KEY = "step-ca-root-key.age"  # in the store, next to the sealed secrets
CA_PASSWORD = "step-ca-password"  # noqa: S105 - a secret's name, not a value
ROOT_LIFETIME = "87600h"  # 10 years
INTERMEDIATE_LIFETIME = "8760h"  # 1 year
LEAF_LIFETIME = "24h"
EXPIRY_WARNING_DAYS = 60
DURATION = re.compile(r"^[1-9][0-9]*(m|h)$")
# The NAS's backup service (cutover.md, stage 2, decision 7; A-012, 2026-11-06)
NAS_PROVISIONER = "nas-backup"
NAS_HOST = "backup"  # its one name: backup.aether.<place>
# Its sealed password: in the store beside the root key, outside the manifest
NAS_PASSWORD = "step-ca-nas-backup.age"  # noqa: S105 - a file's name, not a value
NAS_LIFETIME = "2160h"  # 90 days, fixed
NAS_PASSWORD_BYTES = 32
REQUEST_MAX_BYTES = 16384
RSA_MIN_BITS = 2048


class InputError(Exception):
    """Unusable input, a missing tool or a refused state; nothing more is written."""


@functools.cache
def image() -> str:
    """The stack's step image; it must exist (`just up` builds it)."""
    probe = subprocess.run(  # noqa: S603 - fixed tool, no shell
        [_docker(), "image", "inspect", IMAGE], capture_output=True, check=False
    )
    if probe.returncode != 0:
        raise InputError(f"{IMAGE} is not built: run `just up` (or docker compose build step-ca)")
    return IMAGE


def place() -> str:
    value = os.environ.get("AETHERSPARK_PLACE", "localhost")
    if value not in PLACES:
        raise InputError(f"AETHERSPARK_PLACE={value!r}: one of {', '.join(PLACES)}")
    return value


def suffix(where: str) -> str:
    return f"aether.{where}"


def internal_name(service: str, where: str) -> str:
    return f"{service}.svc.{suffix(where)}"


def ca_url(where: str) -> str:
    return f"https://{internal_name('step-ca', where)}:9000"


def stack_user() -> tuple[int, int]:
    """The stack's user (compose-base.md, Secrets): AETHERSPARK_UID/GID, else the caller."""
    getuid = getattr(os, "getuid", None)
    getgid = getattr(os, "getgid", None)
    uid = os.environ.get("AETHERSPARK_UID") or (str(getuid()) if getuid else "")
    gid = os.environ.get("AETHERSPARK_GID") or (str(getgid()) if getgid else "")
    if not (uid.isdigit() and gid.isdigit()) or uid == "0":
        raise InputError("set AETHERSPARK_UID and AETHERSPARK_GID to the stack's non-root user")
    return int(uid), int(gid)


def lifetime(variable: str, default: str) -> str:
    value = os.environ.get(variable, default)
    if not DURATION.match(value):
        raise InputError(f"{variable}={value!r}: a duration such as 24h or 10m")
    return value


# --- What the CA's files say (pure, tested without Docker) -----------------------------------


def ca_template(where: str, path_len: int, self_signed: bool) -> str:
    """The root's or the intermediate's certificate template: CA, constrained to the place."""
    lines = ['  "subject": {{ toJson .Subject }},']
    if self_signed:
        lines.append('  "issuer": {{ toJson .Subject }},')
    lines += [
        '  "keyUsage": ["certSign", "crlSign"],',
        f'  "basicConstraints": {{"isCA": true, "maxPathLen": {path_len}}},',
        '  "nameConstraints": {"critical": true, "permittedDNSDomains": ['
        + json.dumps(suffix(where))
        + "]}",
    ]
    return "{\n" + "\n".join(lines) + "\n}\n"


def leaf_template(name: str) -> str:
    """A JWK provisioner's template: the certificate names its service, whatever was asked."""
    return json.dumps(
        {
            "subject": {"commonName": name},
            "sans": [{"type": "dns", "value": name}],
            "keyUsage": ["digitalSignature"],
            "extKeyUsage": ["serverAuth", "clientAuth"],
        }
    )


def claims(leaf: str) -> dict[str, Any]:
    return {
        "defaultTLSCertDuration": leaf,
        "maxTLSCertDuration": leaf,
        "minTLSCertDuration": "1m",
        "disableRenewal": False,
        "allowRenewalAfterExpiry": False,
    }


def nas_name(where: str) -> str:
    return f"{NAS_HOST}.{suffix(where)}"


def nas_template(name: str) -> str:
    """`nas-backup`'s template: its one name whatever the request asks, server use only. The key
    usage follows the key's type as in step's own default template; nothing else of the request is
    read."""
    fixed = json.dumps(name)
    return (
        "{\n"
        f'  "subject": {{"commonName": {fixed}}},\n'
        f'  "sans": [{{"type": "dns", "value": {fixed}}}],\n'
        '{{- if typeIs "*rsa.PublicKey" .Insecure.CR.PublicKey }}\n'
        '  "keyUsage": ["keyEncipherment", "digitalSignature"],\n'
        "{{- else }}\n"
        '  "keyUsage": ["digitalSignature"],\n'
        "{{- end }}\n"
        '  "extKeyUsage": ["serverAuth"]\n'
        "}\n"
    )


def acme_template(where: str) -> str:
    """The ACME provisioner's template: step's default leaf (the names the order proved, the key
    usage by the key's type, server and client use), but it fails for a name that is not one label
    under the suffix, for any other kind of name, and for the NAS's name. A provisioner's `policy`
    in ca.json is not applied by step-ca 0.30.2 (only the authority's is; tested 2026-12-19, as
    for the JWK provisioners in compose-base.md, as built 3); a template's `fail` is."""
    one_label = f"^[a-z0-9-]+\\.{re.escape(suffix(where))}$"
    return (
        "{{- range .SANs }}\n"
        f'{{{{- if or (ne .Type "dns") (not (regexMatch `{one_label}` .Value))'
        f" (eq .Value {json.dumps(nas_name(where))}) }}}}\n"
        '{{- fail (printf "the traefik provisioner does not issue %s" .Value) }}\n'
        "{{- end }}\n"
        "{{- end }}\n"
        "{\n"
        '  "subject": {{ toJson .Subject }},\n'
        '  "sans": {{ toJson .SANs }},\n'
        '{{- if typeIs "*rsa.PublicKey" .Insecure.CR.PublicKey }}\n'
        '  "keyUsage": ["keyEncipherment", "digitalSignature"],\n'
        "{{- else }}\n"
        '  "keyUsage": ["digitalSignature"],\n'
        "{{- end }}\n"
        '  "extKeyUsage": ["serverAuth", "clientAuth"]\n'
        "}\n"
    )


def nas_claims() -> dict[str, Any]:
    return {
        "defaultTLSCertDuration": NAS_LIFETIME,
        "maxTLSCertDuration": NAS_LIFETIME,
        "minTLSCertDuration": NAS_LIFETIME,
        "disableRenewal": True,
        "allowRenewalAfterExpiry": False,
    }


RESERVED_PROVISIONERS = (NAS_PROVISIONER, "traefik")


def jwk_services(manifest: Sequence[secret_store.Secret]) -> list[str]:
    """One JWK provisioner per `step-ca-provisioner-<service>` secret, in manifest order. The
    names of the CA's own provisioners are refused: a second `nas-backup` would have its password
    unsealed at every boot."""
    services = [
        s.name.removeprefix(PROVISIONER_PREFIX)
        for s in manifest
        if s.name.startswith(PROVISIONER_PREFIX)
    ]
    reserved = sorted(set(services) & set(RESERVED_PROVISIONERS))
    if reserved:
        raise InputError(f"the manifest names reserved provisioners: {', '.join(reserved)}")
    return services


def ca_config(
    where: str, keys: dict[str, dict[str, Any]], leaf: str, nas: dict[str, Any]
) -> dict[str, Any]:
    """step-ca's ca.json; `keys` maps each JWK service to {"key": ..., "encryptedKey": ...}, and
    `nas` is `nas-backup`'s {"key": ..., "encryptedKey": ...}."""
    jwk = [
        {
            "type": "JWK",
            "name": service,
            "key": keys[service]["key"],
            "encryptedKey": keys[service]["encryptedKey"],
            "claims": claims(leaf),
            "options": {"x509": {"template": leaf_template(internal_name(service, where))}},
        }
        for service in keys
    ]
    acme = {
        "type": "ACME",
        "name": "traefik",
        "challenges": ["tls-alpn-01"],
        "claims": claims(leaf),
        # Traefik's public names are one label under the suffix (auth., whoami., ...); the NAS's
        # name is refused, so only `nas-backup` issues the certificate the backup trusts
        "options": {"x509": {"template": acme_template(where)}},
    }
    nas_backup = {
        "type": "JWK",
        "name": NAS_PROVISIONER,
        "key": nas["key"],
        "encryptedKey": nas["encryptedKey"],
        "claims": nas_claims(),
        "options": {"x509": {"template": nas_template(nas_name(where))}},
    }
    return {
        "root": "/ca/certs/root_ca.crt",
        "crt": "/ca/certs/intermediate_ca.crt",
        "key": "/ca/secrets/intermediate_ca_key",
        "address": ":9000",
        "dnsNames": [internal_name("step-ca", where)],
        "logger": {"format": "text"},
        "db": {"type": "badgerv2", "dataSource": "/ca/db"},
        "authority": {
            # `*.x` matches one label only, so the internal names need their own pattern
            "policy": {
                "x509": {"allow": {"dns": [f"*.{suffix(where)}", f"*.svc.{suffix(where)}"]}}
            },
            "provisioners": [acme, *jwk, nas_backup],
        },
        "tls": {"minVersion": 1.2, "maxVersion": 1.3, "renegotiation": False},
    }


def kept_keys(current: dict[str, Any] | None, services: Sequence[str]) -> dict[str, Any]:
    """The JWK keys of the current ca.json that are still wanted; other provisioners are dropped."""
    found: dict[str, Any] = {}
    for p in ((current or {}).get("authority") or {}).get("provisioners") or []:
        if p.get("type") == "JWK" and p.get("name") in services:
            found[p["name"]] = {"key": p["key"], "encryptedKey": p["encryptedKey"]}
    return found


def kept_nas(current: dict[str, Any] | None) -> dict[str, Any] | None:
    """`nas-backup`'s key in the current ca.json, if it has one."""
    for p in ((current or {}).get("authority") or {}).get("provisioners") or []:
        if p.get("type") == "JWK" and p.get("name") == NAS_PROVISIONER:
            return {"key": p["key"], "encryptedKey": p["encryptedKey"]}
    return None


# The request's public key: P-256 or RSA of at least 2048 bits (the DER of the OIDs)
EC_PUBLIC_KEY = bytes.fromhex("06072a8648ce3d0201")  # 1.2.840.10045.2.1
P256 = bytes.fromhex("06082a8648ce3d030107")  # 1.2.840.10045.3.1.7
RSA_ENCRYPTION = bytes.fromhex("06092a864886f70d010101")  # 1.2.840.113549.1.1.1
PEM_REQUEST = re.compile(
    rb"-----BEGIN (NEW )?CERTIFICATE REQUEST-----\r?\n([A-Za-z0-9+/=\r\n]+?)"
    rb"-----END (NEW )?CERTIFICATE REQUEST-----"
)


@dataclass(frozen=True)
class Request:
    """What sign-request checks and prints of a certificate request."""

    pem: bytes
    file_sha256: str
    key_sha256: str  # SHA-256 of the DER SubjectPublicKeyInfo, as openssl prints it
    key: str  # "EC P-256" or "RSA <bits>"


def _der(data: bytes, at: int, tag: int) -> tuple[int, int]:
    """The content's (start, end) of the DER element at `at`, which must have `tag`."""
    if at + 2 > len(data) or data[at] != tag:
        raise InputError("the request is not a certificate request (DER)")
    length, start = data[at + 1], at + 2
    if length & 0x80:
        size = length & 0x7F
        if not 1 <= size <= 3 or start + size > len(data):
            raise InputError("the request is not a certificate request (DER length)")
        length, start = int.from_bytes(data[start : start + size], "big"), start + size
    if start + length > len(data):
        raise InputError("the request is cut short")
    return start, start + length


def read_request(raw: bytes) -> Request:
    """The request's hashes and key type, from a PEM file holding exactly one request; refused
    unless the key is P-256 or RSA of at least 2048 bits. The request's signature is checked by
    step-ca when it signs."""
    if len(raw) > REQUEST_MAX_BYTES:
        raise InputError(f"the request is over {REQUEST_MAX_BYTES} bytes")
    blocks = PEM_REQUEST.findall(raw)
    if len(blocks) != 1 or raw.count(b"-----BEGIN") != 1:
        raise InputError("the file must hold exactly one PEM certificate request")
    try:
        der = base64.b64decode(re.sub(rb"\s", b"", blocks[0][1]), validate=True)
    except (binascii.Error, ValueError) as error:
        raise InputError(f"the request's base64 does not decode: {error}") from error
    start, end = _der(der, 0, 0x30)  # CertificationRequest
    if end != len(der):
        raise InputError("the request has bytes after its end")
    info, _ = _der(der, start, 0x30)  # CertificationRequestInfo
    _, after = _der(der, info, 0x02)  # version
    _, after = _der(der, after, 0x30)  # subject
    spki_start, spki_end = _der(der, after, 0x30)  # SubjectPublicKeyInfo
    spki = der[after:spki_end]
    alg_start, alg_end = _der(der, spki_start, 0x30)
    algorithm = der[alg_start:alg_end]
    if algorithm == EC_PUBLIC_KEY + P256:
        key = "EC P-256"
    elif algorithm == RSA_ENCRYPTION + b"\x05\x00":  # with its NULL parameters, as Go requires
        bits_start, bits_end = _der(der, alg_end, 0x03)  # BIT STRING, then RSAPublicKey
        if bits_end - bits_start < 2 or der[bits_start] != 0:
            raise InputError("the request's RSA key cannot be read")
        rsa_start, _ = _der(der, bits_start + 1, 0x30)
        n_start, n_end = _der(der, rsa_start, 0x02)
        bits = int.from_bytes(der[n_start:n_end], "big").bit_length()
        if bits < RSA_MIN_BITS:
            raise InputError(f"the request's key is RSA {bits}: at least RSA {RSA_MIN_BITS}")
        key = f"RSA {bits}"
    else:
        raise InputError("the request's key is neither EC P-256 nor RSA: refused")
    return Request(
        pem=b"-----BEGIN CERTIFICATE REQUEST-----\n"
        + base64.encodebytes(der)
        + b"-----END CERTIFICATE REQUEST-----\n",
        file_sha256=hashlib.sha256(raw).hexdigest(),
        key_sha256=hashlib.sha256(spki).hexdigest(),
        key=key,
    )


def days_left(not_after: str, now: datetime) -> int:
    end = datetime.fromisoformat(not_after.replace("Z", "+00:00"))
    return (end - now).days


# --- Docker -----------------------------------------------------------------------------------


def _docker() -> str:
    found = shutil.which("docker")
    if not found:
        raise InputError("docker not found: start Docker Desktop (WSL integration) or Docker")
    return found


def project() -> str:
    """The stack's Compose project: `aetherspark`, or COMPOSE_PROJECT_NAME as Compose reads it."""
    return os.environ.get("COMPOSE_PROJECT_NAME") or "aetherspark"


def volume_name(volume: str) -> str:
    return f"{project()}_{volume}"


def _ensure_volume(volume: str) -> None:
    """Creates a Compose volume with Compose's labels, so `docker compose` adopts it."""
    name = volume_name(volume)
    probe = subprocess.run(  # noqa: S603 - fixed tool, no shell
        [_docker(), "volume", "inspect", name], capture_output=True, check=False
    )
    if probe.returncode == 0:
        return
    subprocess.run(  # noqa: S603
        [
            _docker(),
            "volume",
            "create",
            "--label",
            f"com.docker.compose.project={project()}",
            "--label",
            f"com.docker.compose.volume={volume}",
            name,
        ],
        capture_output=True,
        check=True,
    )


def own_volumes(volumes: Sequence[str]) -> None:
    """Gives each volume's top folder to the stack user, mode 0700 (a new volume is root's)."""
    uid, gid = stack_user()
    for volume in volumes:
        _ensure_volume(volume)
        subprocess.run(  # noqa: S603
            [
                _docker(),
                "run",
                "--rm",
                "--network",
                "none",
                "--read-only",
                "--user",
                "0:0",
                "--cap-drop",
                "ALL",
                "--cap-add",
                "CHOWN",
                "--cap-add",
                "FOWNER",
                "--security-opt",
                "no-new-privileges:true",
                "-v",
                f"{volume_name(volume)}:/v",
                "--entrypoint",
                "sh",
                image(),
                "-c",
                f"chown {uid}:{gid} /v && chmod 0700 /v",
            ],
            capture_output=True,
            check=True,
        )


def run_in_ca(
    script: str,
    *,
    secrets: Sequence[str] = (),
    env: dict[str, str] | None = None,
    stdin: bytes | None = None,
    network: str = "none",
    ca_readonly: bool = False,
) -> bytes:
    """Runs `script` (sh) as the stack user with the CA volume at /ca (read-only if asked), an
    in-memory /work, no network (or the one named) and the named secrets read-only under
    /secrets; returns its standard output."""
    uid, gid = stack_user()
    folder = secret_store.secret_dir()
    command = [
        _docker(),
        "run",
        "--rm",
        "-i",
        "--network",
        network,
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--user",
        f"{uid}:{gid}",
        "--tmpfs",
        f"/work:mode=0700,uid={uid},gid={gid}",
        "-e",
        "HOME=/work",
        "-e",
        "STEPPATH=/work/.step",
        "-v",
        f"{volume_name(VOLUME)}:/ca" + (":ro" if ca_readonly else ""),
    ]
    for name in secrets:
        source = folder / name
        if not source.is_file():
            raise InputError(f"{name} is not in {folder}: run `just secrets unseal` first")
        command += ["-v", f"{source}:/secrets/{name}:ro"]
    for key, value in (env or {}).items():
        command += ["-e", f"{key}={value}"]
    command += ["--entrypoint", "sh", image(), "-c", "set -eu; umask 077; cd /work; " + script]
    done = subprocess.run(command, input=stdin or b"", capture_output=True, check=False)  # noqa: S603
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise InputError("step in the CA container failed: " + " | ".join(detail))
    return done.stdout


def _read_config() -> dict[str, Any] | None:
    text = run_in_ca("if [ -f /ca/config/ca.json ]; then cat /ca/config/ca.json; fi")
    return json.loads(text) if text.strip() else None


def _initialised() -> bool:
    return run_in_ca("[ -f /ca/certs/root_ca.crt ] && echo yes || true").strip() == b"yes"


# Signs a new intermediate into /ca/pending with the root key in /work/root.key and the root
# certificate $ROOT_CRT; the intermediate's key is encrypted with step-ca-password.
PENDING = "rm -rf /ca/pending; mkdir -p /ca/pending; "
SIGN_INTERMEDIATE = (
    'printf "%s" "$INT_TPL" > int.tpl; '
    'step certificate create "AetherSpark Intermediate CA ($PLACE)" '
    "/ca/pending/intermediate_ca.crt /ca/pending/intermediate_ca_key --template int.tpl "
    '--ca "$ROOT_CRT" --ca-key root.key '
    f"--password-file /secrets/{CA_PASSWORD} "
    '--kty EC --curve P-256 --not-after "$INT_LIFETIME" >&2; '
)
# Moves what is pending into place, the root certificate last: it marks an initialised CA
COMMIT = (
    "mkdir -p /ca/certs /ca/secrets /ca/config /ca/db; "
    "mv -f /ca/pending/intermediate_ca_key /ca/secrets/intermediate_ca_key; "
    "mv -f /ca/pending/intermediate_ca.crt /ca/certs/intermediate_ca.crt; "
    "if [ -f /ca/pending/root_ca.crt ]; then mv /ca/pending/root_ca.crt /ca/certs/root_ca.crt; fi; "
    "rmdir /ca/pending"
)


def _intermediate_env(where: str) -> dict[str, str]:
    return {
        "PLACE": where,
        "INT_TPL": ca_template(where, 0, self_signed=False),
        "INT_LIFETIME": lifetime("AETHERSPARK_CA_INTERMEDIATE_LIFETIME", INTERMEDIATE_LIFETIME),
    }


def init() -> None:
    """Root and intermediate into /ca/pending, the root key out over the pipe and sealed, and
    only then the CA's files into place: a failure on the way leaves no half-made CA."""
    where = place()
    if _initialised():
        raise InputError("the CA is already initialised (status, renew-intermediate or a re-init)")
    sealed = secret_store.store_dir() / ROOT_KEY
    if sealed.exists():
        raise InputError(f"{sealed} exists: a root key from an earlier CA; move it away first")
    own_volumes([VOLUME])
    root_key = run_in_ca(
        PENDING + 'printf "%s" "$ROOT_TPL" > root.tpl; '
        'step certificate create "AetherSpark Root CA ($PLACE)" /ca/pending/root_ca.crt root.key '
        f"--template root.tpl --kty EC --curve P-256 --not-after {ROOT_LIFETIME} "
        "--no-password --insecure >&2; " + SIGN_INTERMEDIATE + "cat root.key",
        secrets=[CA_PASSWORD],
        env={
            **_intermediate_env(where),
            "ROOT_TPL": ca_template(where, 1, self_signed=True),
            "ROOT_CRT": "/ca/pending/root_ca.crt",
        },
    )
    if b"PRIVATE KEY" not in root_key:
        raise InputError("the CA container returned no root key; nothing was sealed")
    secret_store.seal(root_key, sealed)
    run_in_ca(COMMIT)


def renew_intermediate() -> None:
    where = place()
    if not _initialised():
        raise InputError("no CA yet: run init")
    root_key = secret_store.open_sealed(secret_store.store_dir() / ROOT_KEY)
    run_in_ca(
        "cat > root.key; " + PENDING + SIGN_INTERMEDIATE + COMMIT,
        secrets=[CA_PASSWORD],
        env={**_intermediate_env(where), "ROOT_CRT": "/ca/certs/root_ca.crt"},
        stdin=root_key,
    )


JWK_CREATE = (
    "step crypto jwk create pub.json priv.json --kty EC --crv P-256 "
    "--password-file {} --force >&2; "
)
JWK_PRINT = "cat pub.json; echo; echo '--'; step crypto jose format < priv.json"


def _jwk(out: bytes) -> dict[str, Any]:
    public, encrypted = out.decode("ascii").rsplit("\n--\n", 1)
    return {"key": json.loads(public), "encryptedKey": encrypted.strip()}


def _new_jwk(service: str) -> dict[str, Any]:
    secret = PROVISIONER_PREFIX + service
    return _jwk(run_in_ca(JWK_CREATE.format(f"/secrets/{secret}") + JWK_PRINT, secrets=[secret]))


# The standard input is a password, and nothing else: into the container's in-memory /work, read
# by step from there, removed once used. (Something after it on the same pipe is not safe: BusyBox
# `head -c` reads ahead and swallows it, found 2026-12-19.)
READ_PASSWORD = "cat > pw; "  # noqa: S105 - a command, not a value


def _nas_key(current: dict[str, Any] | None) -> tuple[dict[str, Any], bytes | None]:
    """`nas-backup`'s key: the current one while its sealed password is in the store; otherwise a
    new password, generated here, and a new key encrypted with it (a new CA, a store without it,
    or a pending password left by a configure that stopped on the way, after which the key in
    ca.json and the sealed password may not belong together). A new password is returned to be
    sealed before ca.json holds its key."""
    store = secret_store.store_dir()
    pending = store / (NAS_PASSWORD + ".new")
    kept = kept_nas(current)
    if kept is not None and (store / NAS_PASSWORD).is_file() and not pending.exists():
        return kept, None
    pending.unlink(missing_ok=True)
    password = token.token_urlsafe(NAS_PASSWORD_BYTES).encode("ascii")
    key = _jwk(
        run_in_ca(
            READ_PASSWORD + JWK_CREATE.format("pw") + "rm -f pw; " + JWK_PRINT, stdin=password
        )
    )
    return key, password


def _seal_pending(password: bytes) -> Path:
    """Seals a new password beside the store's (to this machine's key and every extra recipient,
    the Spark's recovery key) under a pending name; `os.replace` puts it in place."""
    pending = secret_store.store_dir() / (NAS_PASSWORD + ".new")
    secret_store.seal(password, pending)
    return pending


def configure(manifest: Sequence[secret_store.Secret]) -> bool:
    """Writes ca.json; True if it changed (step-ca must then restart)."""
    where = place()
    if not _initialised():
        raise InputError("no CA yet: run init")
    current = _read_config()
    if current is not None and current.get("dnsNames") != [internal_name("step-ca", where)]:
        raise InputError(f"this CA is for {current.get('dnsNames')}, not the place {where}")
    services = jwk_services(manifest)
    keys = kept_keys(current, services)
    for service in services:
        if service not in keys:
            keys[service] = _new_jwk(service)
    leaf = lifetime("AETHERSPARK_CA_LEAF_LIFETIME", LEAF_LIFETIME)
    nas, new_password = _nas_key(current)
    wanted = ca_config(where, {s: keys[s] for s in services}, leaf, nas)
    if wanted == current:
        return False
    # A new password is sealed before ca.json names its key and put in place right after. A stop
    # in between leaves the pending file, and the next configure makes a new pair (_nas_key)
    pending = _seal_pending(new_password) if new_password is not None else None
    run_in_ca(
        "cat > /ca/config/ca.json.new; mv -f /ca/config/ca.json.new /ca/config/ca.json",
        stdin=json.dumps(wanted, indent=2).encode("utf-8"),
    )
    if pending is not None:
        os.replace(pending, secret_store.store_dir() / NAS_PASSWORD)
    return True


def _restart() -> bool:
    """Restarts the project's step-ca container if it runs (it reads ca.json at start only)."""
    found = subprocess.run(  # noqa: S603 - fixed tool, no shell
        [
            _docker(),
            "ps",
            "-q",
            "--filter",
            f"label=com.docker.compose.project={project()}",
            "--filter",
            "label=com.docker.compose.service=step-ca",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    for container in found:
        subprocess.run([_docker(), "restart", container], capture_output=True, check=True)  # noqa: S603
    return bool(found)


NAS_LENGTH_SECONDS = 90 * 24 * 3600
NAS_BACKDATE_MAX = 300  # step-ca backdates a certificate by a minute
# Signs $REQUEST (public) with `nas-backup`, the password on the standard input, online through
# the stack's pki network; prints the chain, the leaf's inspection, the root and its fingerprint
SIGN_NAS = (
    READ_PASSWORD + 'printf "%s" "$REQUEST" > req.csr; '
    'step ca sign req.csr leaf.crt --provisioner "$PROVISIONER" --provisioner-password-file pw '
    '--ca-url "$CA_URL" --root /ca/certs/root_ca.crt >&2; rm -f pw; '
    'step certificate verify leaf.crt --roots /ca/certs/root_ca.crt --host "$NAME" >&2; '
    "cat leaf.crt; echo '--'; step certificate inspect --format json leaf.crt; echo '--'; "
    "cat /ca/certs/root_ca.crt; echo '--'; step certificate fingerprint /ca/certs/root_ca.crt"
)


def check_signed(inspected: dict[str, Any], name: str, key_sha256: str) -> str:
    """The signed certificate as `nas-backup` must make it; returns its end date."""
    extensions = inspected.get("extensions") or {}
    validity = inspected.get("validity") or {}
    found = {
        "names": inspected.get("names"),
        "subject": (inspected.get("subject") or {}).get("common_name"),
        "extended key usage": extensions.get("extended_key_usage"),
        "key": (inspected.get("subject_key_info") or {}).get("fingerprint_sha256"),
        "provisioner": (extensions.get("step_provisioner") or {}).get("name"),
    }
    wanted = {
        "names": [name],
        "subject": [name],
        "extended key usage": {"server_auth": True},
        "key": key_sha256,
        "provisioner": NAS_PROVISIONER,
    }
    wrong = [k for k in wanted if found[k] != wanted[k]]
    if (extensions.get("basic_constraints") or {}).get("is_ca"):
        wrong.append("a CA certificate")
    usage = extensions.get("key_usage") or {}
    # step's names (an intermediate shows certificate_sign and crl_sign, 2026-12-19)
    if usage.get("certificate_sign") or usage.get("crl_sign") or not usage.get("digital_signature"):
        wrong.append(f"key usage {sorted(k for k, v in usage.items() if v is True)}")
    length = validity.get("length")
    if not isinstance(length, int) or not (
        NAS_LENGTH_SECONDS <= length <= NAS_LENGTH_SECONDS + NAS_BACKDATE_MAX
    ):
        wrong.append(f"lifetime ({length} s)")
    if wrong:
        raise InputError(
            "step-ca issued a certificate that is not as nas-backup makes it, so it is discarded"
            f" and nothing is written: {', '.join(wrong)}"
        )
    return str(validity.get("end"))


def outputs(request: Path) -> tuple[Path, Path]:
    """The certificate (with the intermediate) and the root, next to the request."""
    stem = request.name.removesuffix(".csr").removesuffix(".pem")
    return request.with_name(f"{stem}.crt"), request.with_name(f"{stem}.root.crt")


def sign_request(provisioner: str, path: Path) -> list[str]:
    """Signs the NAS's request with `nas-backup` and writes the certificate and the root next to
    it; returns the lines to print (the hashes to compare, the end date, the root's fingerprint)."""
    if provisioner != NAS_PROVISIONER:
        raise InputError(f"only {NAS_PROVISIONER} signs a request from outside the stack")
    where = place()
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise InputError(f"{path}: {error}") from error
    request = read_request(raw)
    crt, root = outputs(path)
    for target in (crt, root):
        if target.exists():
            raise InputError(f"{target} exists: nothing signed (a new request gets new files)")
    if not _initialised():
        raise InputError("no CA yet: run init")
    if kept_nas(_read_config()) is None:
        raise InputError(f"ca.json has no {NAS_PROVISIONER} provisioner yet: run configure")
    sealed = secret_store.store_dir() / NAS_PASSWORD
    if not sealed.is_file():
        raise InputError(f"{sealed} is missing: run configure (it makes a new key and password)")
    password = secret_store.open_sealed(sealed)
    name = nas_name(where)
    try:
        out = run_in_ca(
            SIGN_NAS,
            env={
                "REQUEST": request.pem.decode("ascii"),
                "PROVISIONER": NAS_PROVISIONER,
                "CA_URL": ca_url(where),
                "NAME": name,
            },
            stdin=password,
            network=f"{project()}_pki",
            ca_readonly=True,
        ).decode("utf-8")
    except InputError as error:
        if "decrypt" in str(error).lower():
            raise InputError(
                f"{error}. The sealed password does not open {NAS_PROVISIONER}'s key in ca.json:"
                f" move {sealed} aside and restart the stack (certificates.md), which makes a new"
                " key and password; then sign again"
            ) from error
        raise
    chain, inspected, root_pem, fingerprint = out.split("\n--\n")
    end = check_signed(json.loads(inspected), name, request.key_sha256)
    if chain.count("BEGIN CERTIFICATE") != 2:
        raise InputError("the signed file does not hold the certificate and the intermediate")
    for target, text in ((crt, chain), (root, root_pem)):
        with target.open("x", encoding="ascii", newline="\n") as handle:
            handle.write(text.strip() + "\n")
    return [
        f"ca: request {path.name}: {request.key}, file SHA-256 {request.file_sha256}",
        f"ca: its public key's SHA-256 {request.key_sha256} (compare it with the NAS's)",
        f"ca: signed by {NAS_PROVISIONER} for {name} only, server use, until {end}",
        f"ca: root fingerprint {fingerprint.strip()}",
        f"ca: wrote {crt.name} (the certificate and the intermediate) and {root.name} (the root)",
    ]


def status(now: datetime | None = None) -> tuple[int, str]:
    out = run_in_ca(
        "step certificate inspect --format json /ca/certs/intermediate_ca.crt; echo '--'; "
        "step certificate fingerprint /ca/certs/root_ca.crt"
    ).decode("utf-8")
    inspected, fingerprint = out.rsplit("\n--\n", 1)
    not_after = json.loads(inspected)["validity"]["end"]
    return days_left(not_after, now or datetime.now(UTC)), fingerprint.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    commands = ("init", "configure", "volumes", "prepare", "status", "root", "renew-intermediate")
    for command in commands:
        sub.add_parser(command)
    sign = sub.add_parser("sign-request")
    sign.add_argument("provisioner", choices=[NAS_PROVISIONER])
    sign.add_argument("file", type=Path, help="the certificate request (PEM)")
    args = parser.parse_args(argv)
    try:
        if args.command == "sign-request":
            print("\n".join(sign_request(args.provisioner, args.file)))
            return 0
        if args.command == "root":
            sys.stdout.write(run_in_ca("cat /ca/certs/root_ca.crt").decode("ascii"))
            return 0
        if args.command == "status":
            days, fingerprint = status()
            print(f"ca: intermediate valid for {days} more days; root fingerprint {fingerprint}")
            if days < EXPIRY_WARNING_DAYS:
                print(f"ca: below {EXPIRY_WARNING_DAYS} days: renew it (certificates.md)")
                return 1
            return 0
        manifest = secret_store.load_manifest()
        if args.command in ("volumes", "prepare"):
            volumes = [VOLUME, *(f"{s}-tls" for s in jwk_services(manifest)), *DATA_VOLUMES]
            own_volumes(volumes)
            print(f"ca: {len(volumes)} volumes owned by the stack user ({', '.join(volumes)})")
        if args.command == "volumes":
            # Only the volumes: a restore fills the CA's afterwards (deploy/backup/backup.sh). It
            # used to fall through to the last branch below, renew-intermediate (found 2026-11-12)
            return 0
        if args.command == "prepare":
            if not _initialised():
                init()
                print(f"ca: initialised for *.{suffix(place())}; root key sealed into the store")
            if configure(manifest):
                print("ca: ca.json written" + ("; step-ca restarted" if _restart() else ""))
        elif args.command == "init":
            if _initialised():
                print("ca: already initialised; nothing changed")
                return 1
            init()
            configure(manifest)
            print(f"ca: initialised for *.{suffix(place())}; root key sealed into the store")
        elif args.command == "configure":
            # step-ca reads ca.json only at its start
            if configure(manifest):
                print("ca: ca.json written" + ("; step-ca restarted" if _restart() else ""))
            else:
                print("ca: ca.json unchanged")
        else:
            renew_intermediate()
            restarted = _restart()
            print("ca: new intermediate signed" + ("; step-ca restarted" if restarted else ""))
    except (InputError, secret_store.InputError) as error:
        print(f"ca: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"ca: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
