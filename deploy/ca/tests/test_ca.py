"""Tests for the CA tool (compose-base.md, "Certificates"). What the CA's files say is checked
here without Docker; issuance, renewal and the clients' checks run in tests/stack/run.sh."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "ca.py"
ROOT = Path(__file__).resolve().parents[3]
COMPOSE = ROOT / "deploy" / "compose" / "stack" / "compose.yaml"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ca_tool", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ca_tool"] = module
    spec.loader.exec_module(module)
    return module


ca = _load()
KEYS = {"postgres-auth": {"key": {"kty": "EC", "kid": "k1"}, "encryptedKey": "eyJ.x.y.z.w"}}
NAS = {"key": {"kty": "EC", "kid": "n1"}, "encryptedKey": "eyJ.n.a.s.k"}
REQUESTS = Path(__file__).resolve().parent / "requests"


def _template_json(template: str) -> dict[str, Any]:
    """A CA template with its Go expressions replaced, as JSON."""
    result: dict[str, Any] = json.loads(template.replace("{{ toJson .Subject }}", "{}"))
    return result


@pytest.mark.parametrize("where", ["localhost", "home.arpa"])
def test_root_and_intermediate_are_constrained_to_the_place(where: str) -> None:
    root = _template_json(ca.ca_template(where, 1, self_signed=True))
    inter = _template_json(ca.ca_template(where, 0, self_signed=False))
    for cert in (root, inter):
        assert cert["nameConstraints"] == {
            "critical": True,
            "permittedDNSDomains": [f"aether.{where}"],
        }
        assert cert["keyUsage"] == ["certSign", "crlSign"]
    assert root["basicConstraints"] == {"isCA": True, "maxPathLen": 1}
    assert inter["basicConstraints"] == {"isCA": True, "maxPathLen": 0}
    assert "issuer" in root and "issuer" not in inter


def test_a_jwk_provisioner_issues_only_its_services_name() -> None:
    config = ca.ca_config("localhost", KEYS, "24h", NAS)
    jwk = [p for p in config["authority"]["provisioners"] if p["type"] == "JWK"]
    assert [p["name"] for p in jwk] == ["postgres-auth", "nas-backup"]
    template = json.loads(jwk[0]["options"]["x509"]["template"])
    name = "postgres-auth.svc.aether.localhost"
    assert template["subject"] == {"commonName": name}
    assert template["sans"] == [{"type": "dns", "value": name}]
    assert "{{" not in jwk[0]["options"]["x509"]["template"]  # nothing taken from the request


def test_policy_allows_only_the_places_names() -> None:
    config = ca.ca_config("home.arpa", KEYS, "24h", NAS)
    assert config["authority"]["policy"] == {
        "x509": {"allow": {"dns": ["*.aether.home.arpa", "*.svc.aether.home.arpa"]}}
    }
    acme = config["authority"]["provisioners"][0]
    assert acme["type"] == "ACME" and acme["name"] == "traefik"
    assert acme["challenges"] == ["tls-alpn-01"]
    # Its limits are in its template, which step-ca applies (a provisioner's `policy` it ignores)
    assert "policy" not in acme
    template = acme["options"]["x509"]["template"]
    refuse = template.split("\n")[1]
    assert refuse == (
        '{{- if or (ne .Type "dns") (not (regexMatch `^[a-z0-9-]+\\.aether\\.home\\.arpa$` .Value))'
        ' (eq .Value "backup.aether.home.arpa") }}'
    )
    assert template.split("\n")[2].startswith("{{- fail ")
    # Below the refusal: step's default leaf template, so Traefik's certificates stay as they were
    body = template.split("{{- end }}\n{{- end }}\n", 1)[1]
    assert body == (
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
    for provisioner in config["authority"]["provisioners"]:
        assert "policy" not in provisioner  # ignored by step-ca: it would only mislead
    assert config["dnsNames"] == ["step-ca.svc.aether.home.arpa"]


def test_the_acme_template_s_pattern_takes_one_label_under_the_suffix_only() -> None:
    """The pattern as Go's regexp reads it (RE2), here with Python's re, which agrees on it."""
    template = ca.acme_template("localhost")
    pattern = re.search(r"regexMatch `([^`]+)`", template)[1]  # type: ignore[index]
    for name in ("whoami.aether.localhost", "auth-admin.aether.localhost"):
        assert re.match(pattern, name), name
    for name in (
        "x.svc.aether.localhost",
        "aether.localhost",
        "whoami.aether.localhost.evil",
        "whoamiXaether.localhost",
        "WHOAMI.aether.localhost",
    ):
        assert not re.match(pattern, name), name


def test_lifetimes_and_renewal_rules() -> None:
    for p in ca.ca_config("localhost", KEYS, "10m", NAS)["authority"]["provisioners"]:
        if p["name"] == "nas-backup":
            continue  # its own lifetime, tested below
        claims = p["claims"]
        assert claims["defaultTLSCertDuration"] == claims["maxTLSCertDuration"] == "10m"
        assert claims["allowRenewalAfterExpiry"] is False


def test_no_password_and_no_root_key_in_the_configuration() -> None:
    text = json.dumps(ca.ca_config("localhost", KEYS, "24h", NAS))
    assert "password" not in text.lower()
    assert "root_ca.key" not in text and "root.key" not in text
    config = json.loads(text)
    assert config["key"] == "/ca/secrets/intermediate_ca_key"
    assert config["root"] == "/ca/certs/root_ca.crt"


def test_kept_keys_keeps_wanted_jwk_keys_only() -> None:
    current = ca.ca_config(
        "localhost", {**KEYS, "old": {"key": {"kid": "o"}, "encryptedKey": "e"}}, "24h", NAS
    )
    assert ca.kept_keys(current, ["postgres-auth"]) == KEYS
    assert ca.kept_keys(current, ["keycloak"]) == {}
    assert ca.kept_keys(None, ["postgres-auth"]) == {}
    assert ca.kept_nas(current) == NAS
    assert ca.kept_nas(None) is None


def test_provisioners_follow_the_manifest() -> None:
    sys.path.insert(0, str(ROOT / "deploy" / "secret-store"))
    import secret_store

    manifest = secret_store.load_manifest()
    services = ca.jwk_services(manifest)
    assert services == [
        "postgres-auth",
        "keycloak",
        "forward-auth",
        "whoami",
        "postgres-data",
        "clickhouse",
        "ntfy",
        "ntfy-auth",
    ]
    compose = COMPOSE.read_text(encoding="utf-8")
    # The bootstrap step serves exactly these, each with its own volume and secret
    assert re.search(r"^\s+SERVICES: (.+)$", compose, re.M)[1].split() == services  # type: ignore[index]
    provisioner_secrets = ", ".join(f"step-ca-provisioner-{s}" for s in services)
    assert f"secrets: [{provisioner_secrets}]" in compose
    for service in services:
        assert f"  {service}-tls: {{}}" in compose
        assert f"- {service}-tls:/tls/{service}" in compose
    # nas-backup is no service: no manifest secret, no volume, no bootstrap, no password at boot
    assert "nas-backup" not in services
    assert not [s.name for s in manifest if "nas-backup" in s.name]
    assert "nas-backup" not in compose
    # ... and a manifest secret cannot add a second nas-backup (or traefik) with a boot password
    for reserved in ("nas-backup", "traefik"):
        extra = secret_store.Secret(f"step-ca-provisioner-{reserved}", ("x",), None, 32, "")
        with pytest.raises(ca.InputError, match="reserved"):
            ca.jwk_services([*manifest, extra])


def test_the_step_image_is_built_here_from_pinned_inputs() -> None:
    dockerfile = (COMPOSE.parent / "step-ca" / "Dockerfile").read_text(encoding="utf-8")
    froms = re.findall(r"^FROM (\S+)", dockerfile, re.M)
    assert len(froms) == 2
    assert all(re.fullmatch(r"[a-z0-9./-]+:[\w.-]+@sha256:[0-9a-f]{64}", f) for f in froms)
    for name in ("STEP_CA", "STEP_CLI"):
        assert re.search(rf"^ARG {name}_VERSION=[0-9.]+$", dockerfile, re.M)
        assert re.search(rf"^ARG {name}_SHA256=[0-9a-f]{{64}}$", dockerfile, re.M)
    assert "smallstep/step-ca" not in dockerfile  # the upstream image is not used at all
    compose = COMPOSE.read_text(encoding="utf-8")
    assert "build: ./step-ca" in compose
    assert f"image: {ca.IMAGE}" in compose  # the tool runs the very image Compose builds


def test_place_and_lifetimes_are_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AETHERSPARK_PLACE", "example.com")
    with pytest.raises(ca.InputError):
        ca.place()
    monkeypatch.setenv("AETHERSPARK_PLACE", "home.arpa")
    assert ca.place() == "home.arpa"
    monkeypatch.setenv("AETHERSPARK_CA_LEAF_LIFETIME", "1d")
    with pytest.raises(ca.InputError):
        ca.lifetime("AETHERSPARK_CA_LEAF_LIFETIME", "24h")
    monkeypatch.setenv("AETHERSPARK_CA_LEAF_LIFETIME", "10m")
    assert ca.lifetime("AETHERSPARK_CA_LEAF_LIFETIME", "24h") == "10m"


def test_the_stack_user_is_never_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AETHERSPARK_UID", "0")
    monkeypatch.setenv("AETHERSPARK_GID", "0")
    with pytest.raises(ca.InputError):
        ca.stack_user()
    monkeypatch.setenv("AETHERSPARK_UID", "1000")
    monkeypatch.setenv("AETHERSPARK_GID", "1000")
    assert ca.stack_user() == (1000, 1000)


def test_days_left() -> None:
    now = datetime(2026, 11, 6, tzinfo=UTC)
    assert ca.days_left("2027-11-06T00:00:00Z", now) == 365
    assert ca.days_left("2026-12-01T12:00:00Z", now) == 25


def test_volume_names_follow_the_compose_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    assert ca.volume_name("step-ca") == "aetherspark_step-ca"
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "as-test")
    assert ca.volume_name("step-ca") == "as-test_step-ca"


def test_volumes_only_makes_the_volumes(monkeypatch: pytest.MonkeyPatch) -> None:
    """`ca.py volumes` once fell through to renew-intermediate; a restore calls it before the CA's
    files are back (backup.sh restore, found by the drill on 2026-11-12)."""
    made: list[list[str]] = []
    monkeypatch.setattr(ca, "own_volumes", lambda volumes: made.append(list(volumes)))

    def must_not_run(*_: object) -> None:
        raise AssertionError("volumes must not touch the CA")

    for name in ("renew_intermediate", "init", "configure", "_restart"):
        monkeypatch.setattr(ca, name, must_not_run)
    assert ca.main(["volumes"]) == 0
    assert made and "step-ca" in made[0]
    assert not [v for v in made[0] if "nas" in v]  # the NAS's certificate has no volume


# --- nas-backup: the NAS's certificate (cutover.md, stage 2, decision 7) ---------------------


def _rendered(template: str, rsa: bool) -> dict[str, Any]:
    """nas-backup's template as step-ca renders it for an RSA or another key."""
    kept: list[str] = []
    branch = None
    for line in template.splitlines():
        if line.startswith("{{- if"):
            branch = "rsa"
        elif line.startswith("{{- else"):
            branch = "other"
        elif line.startswith("{{- end"):
            branch = None
        elif branch is None or branch == ("rsa" if rsa else "other"):
            kept.append(line)
    result: dict[str, Any] = json.loads("\n".join(kept))
    return result


@pytest.mark.parametrize("where", ["localhost", "home.arpa"])
def test_nas_backup_issues_one_name_for_servers_for_90_days(where: str) -> None:
    config = ca.ca_config(where, KEYS, "24h", NAS)
    nas = config["authority"]["provisioners"][-1]
    assert (nas["type"], nas["name"]) == ("JWK", "nas-backup")
    assert (nas["key"], nas["encryptedKey"]) == (NAS["key"], NAS["encryptedKey"])
    assert nas["claims"] == {
        "defaultTLSCertDuration": "2160h",
        "maxTLSCertDuration": "2160h",
        "minTLSCertDuration": "2160h",
        "disableRenewal": True,
        "allowRenewalAfterExpiry": False,
    }
    name = f"backup.aether.{where}"
    template = nas["options"]["x509"]["template"]
    for rsa, usage in (
        (True, ["keyEncipherment", "digitalSignature"]),
        (False, ["digitalSignature"]),
    ):
        cert = _rendered(template, rsa)
        assert cert == {
            "subject": {"commonName": name},
            "sans": [{"type": "dns", "value": name}],
            "keyUsage": usage,
            "extKeyUsage": ["serverAuth"],
        }
    # Of the request, only the key's type is read: never a name or another field
    expressions = re.findall(r"\{\{.*?\}\}", template)
    assert expressions == [
        '{{- if typeIs "*rsa.PublicKey" .Insecure.CR.PublicKey }}',
        "{{- else }}",
        "{{- end }}",
    ]


def _request(name: str) -> bytes:
    return (REQUESTS / name).read_bytes()


# SHA-256 of each test request's DER SubjectPublicKeyInfo, as openssl prints it (`openssl req
# -pubkey | openssl pkey -pubin -outform DER | sha256sum`, 2026-12-19). Public values of requests
# made with step for these tests only
OPENSSL_SPKI_SHA256 = {
    "ec-p256-other-names.csr": "85f9aa2902abe79a7f09bd6e2e032f250efd3274a0d6a2c1b82d792820f92eef",
    "rsa-2048.csr": "c2e013cdd3d21b71b15b661bd282389c70e99c82408e94e6f7753d37832174cd",
}


def test_a_request_s_hashes_and_key_as_openssl_prints_them() -> None:
    ec = ca.read_request(_request("ec-p256-other-names.csr"))
    assert ec.key == "EC P-256"
    assert ec.key_sha256 == OPENSSL_SPKI_SHA256["ec-p256-other-names.csr"]
    assert ec.file_sha256 == hashlib.sha256(_request("ec-p256-other-names.csr")).hexdigest()
    rsa = ca.read_request(_request("rsa-2048.csr"))
    assert rsa.key == "RSA 2048"
    assert rsa.key_sha256 == OPENSSL_SPKI_SHA256["rsa-2048.csr"]
    # What goes to step-ca is the very request that was hashed, as clean PEM
    assert ca.read_request(ec.pem).key_sha256 == ec.key_sha256
    crlf = _request("rsa-2048.csr").replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    assert ca.read_request(crlf).key_sha256 == rsa.key_sha256


@pytest.mark.parametrize(
    ("name", "why"),
    [("rsa-1024.csr", "RSA 1024"), ("ec-p384.csr", "neither"), ("ed25519.csr", "neither")],
)
def test_a_request_with_another_key_is_refused(name: str, why: str) -> None:
    with pytest.raises(ca.InputError, match=why):
        ca.read_request(_request(name))


def test_a_file_that_is_not_one_request_is_refused() -> None:
    one = _request("rsa-2048.csr")
    body = one.split(b"-----")[2]  # the base64 between the BEGIN and END lines
    der = base64.b64decode(b"".join(body.split()))
    cases = {
        "two requests": one + one,
        "a certificate": one.replace(b"CERTIFICATE REQUEST", b"CERTIFICATE"),
        "bad base64": one.replace(body, body.replace(b"A", b"*", 1)),
        "bytes after the end": b"-----BEGIN CERTIFICATE REQUEST-----\n"
        + base64.encodebytes(der + b"\x00")
        + b"-----END CERTIFICATE REQUEST-----\n",
        "cut short": b"-----BEGIN CERTIFICATE REQUEST-----\n"
        + base64.encodebytes(der[:200])
        + b"-----END CERTIFICATE REQUEST-----\n",
        "too large": one + b"#" * ca.REQUEST_MAX_BYTES,
        "empty": b"",
    }
    for case, raw in cases.items():
        with pytest.raises(ca.InputError):
            ca.read_request(raw)
            pytest.fail(case)


def _inspected(**changes: Any) -> dict[str, Any]:
    """The fields of `step certificate inspect --format json` that sign-request checks, as step
    0.31.0 printed them for a nas-backup certificate on 2026-12-19."""
    found: dict[str, Any] = {
        "names": ["backup.aether.home.arpa"],
        "subject": {"common_name": ["backup.aether.home.arpa"]},
        "validity": {
            "start": "2026-12-19T10:52:30Z",
            "end": "2027-03-19T10:53:30Z",
            "length": 7776060,
        },
        "subject_key_info": {"fingerprint_sha256": "ab" * 32},
        "extensions": {
            "key_usage": {"digital_signature": True, "value": 1},
            "extended_key_usage": {"server_auth": True},
            "step_provisioner": {"name": "nas-backup", "type": "JWK"},
        },
    }
    found.update(changes)
    return found


def test_the_signed_certificate_is_checked_before_it_is_written() -> None:
    name, key = "backup.aether.home.arpa", "ab" * 32
    assert ca.check_signed(_inspected(), name, key) == "2027-03-19T10:53:30Z"
    wrong = {
        "another name": _inspected(names=["backup.aether.home.arpa", "x.aether.home.arpa"]),
        "client use too": _inspected(
            extensions={
                "extended_key_usage": {"server_auth": True, "client_auth": True},
                "step_provisioner": {"name": "nas-backup"},
            }
        ),
        "another key": _inspected(subject_key_info={"fingerprint_sha256": "cd" * 32}),
        "24 hours": _inspected(validity={"end": "x", "length": 86460}),
        "another provisioner": _inspected(
            extensions={
                "extended_key_usage": {"server_auth": True},
                "step_provisioner": {"name": "whoami"},
            }
        ),
        "a CA": _inspected(
            extensions={
                "key_usage": {"digital_signature": True},
                "basic_constraints": {"is_ca": True},
                "extended_key_usage": {"server_auth": True},
                "step_provisioner": {"name": "nas-backup"},
            }
        ),
        "signs certificates": _inspected(
            extensions={
                "key_usage": {"digital_signature": True, "certificate_sign": True},
                "extended_key_usage": {"server_auth": True},
                "step_provisioner": {"name": "nas-backup"},
            }
        ),
    }
    for case, inspected in wrong.items():
        with pytest.raises(ca.InputError):
            ca.check_signed(inspected, name, key)
            pytest.fail(case)


class StandInCA:
    """run_in_ca's stand-in for sign-request: records each call, answers like the container."""

    def __init__(self, key_sha256: str) -> None:
        self.calls: list[dict[str, Any]] = []
        self.key_sha256 = key_sha256

    def __call__(self, script: str, **options: Any) -> bytes:
        self.calls.append({"script": script, **options})
        cert = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
        inspected = _inspected(
            names=["backup.aether.localhost"],
            subject={"common_name": ["backup.aether.localhost"]},
            subject_key_info={"fingerprint_sha256": self.key_sha256},
        )
        parts = [cert + cert, json.dumps(inspected) + "\n", cert, "f" * 64 + "\n"]
        return "--\n".join(parts).encode()


def _signing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, key_sha256: str) -> StandInCA:
    store = tmp_path / "store"
    store.mkdir()
    (store / ca.NAS_PASSWORD).write_bytes(b"sealed")
    monkeypatch.setenv("AETHERSPARK_PLACE", "localhost")
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "as-test")
    monkeypatch.setattr(ca, "_initialised", lambda: True)
    monkeypatch.setattr(ca, "_read_config", lambda: ca.ca_config("localhost", KEYS, "24h", NAS))
    monkeypatch.setattr(ca.secret_store, "store_dir", lambda: store)
    monkeypatch.setattr(ca.secret_store, "open_sealed", lambda path: b"the-password")
    stand_in = StandInCA(key_sha256)
    monkeypatch.setattr(ca, "run_in_ca", stand_in)
    return stand_in


def test_sign_request_signs_online_with_the_password_over_the_pipe_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    request = tmp_path / "backup.aether.localhost-20261219.csr"
    request.write_bytes(_request("ec-p256-other-names.csr"))
    parsed = ca.read_request(request.read_bytes())
    stand_in = _signing(monkeypatch, tmp_path, parsed.key_sha256)
    assert ca.main(["sign-request", "nas-backup", str(request)]) == 0
    [call] = stand_in.calls
    assert call["network"] == "as-test_pki"
    assert call["ca_readonly"] is True  # it reaches a network: the CA's files stay read-only
    # The request (public) by the environment; the password alone on the pipe, nowhere else
    assert call["env"] == {
        "REQUEST": parsed.pem.decode("ascii"),
        "PROVISIONER": "nas-backup",
        "CA_URL": "https://step-ca.svc.aether.localhost:9000",
        "NAME": "backup.aether.localhost",
    }
    assert call["stdin"] == b"the-password"
    assert "the-password" not in call["script"] + json.dumps(call["env"])
    assert "secrets" not in call
    out = capsys.readouterr().out
    assert parsed.key_sha256 in out and parsed.file_sha256 in out
    assert "until 2027-03-19T10:53:30Z" in out and "f" * 64 in out
    crt = tmp_path / "backup.aether.localhost-20261219.crt"
    root = tmp_path / "backup.aether.localhost-20261219.root.crt"
    assert crt.read_text().count("BEGIN CERTIFICATE") == 2
    assert root.read_text().count("BEGIN CERTIFICATE") == 1
    # The same request again: its files exist, so nothing is signed or overwritten
    assert ca.main(["sign-request", "nas-backup", str(request)]) == 2
    assert len(stand_in.calls) == 1


def test_sign_request_refuses_before_any_container(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stand_in = _signing(monkeypatch, tmp_path, "00" * 32)
    weak = tmp_path / "weak.csr"
    weak.write_bytes(_request("rsa-1024.csr"))
    assert ca.main(["sign-request", "nas-backup", str(weak)]) == 2
    good = tmp_path / "good.csr"
    good.write_bytes(_request("rsa-2048.csr"))
    (tmp_path / "store" / ca.NAS_PASSWORD).unlink()  # a store without the sealed password
    assert ca.main(["sign-request", "nas-backup", str(good)]) == 2
    with pytest.raises(SystemExit):
        ca.main(["sign-request", "whoami", str(good)])
    assert stand_in.calls == []


def test_a_password_that_does_not_open_the_key_says_what_to_do(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _signing(monkeypatch, tmp_path, "00" * 32)

    def wrong_password(script: str, **options: Any) -> bytes:
        raise ca.InputError("step in the CA container failed: error decrypting the key")

    monkeypatch.setattr(ca, "run_in_ca", wrong_password)
    request = tmp_path / "r.csr"
    request.write_bytes(_request("rsa-2048.csr"))
    assert ca.main(["sign-request", "nas-backup", str(request)]) == 2
    err = capsys.readouterr().err
    assert "does not open nas-backup's key" in err and "move" in err
    assert not (tmp_path / "r.crt").exists()


def test_configure_seals_a_new_password_before_ca_json_names_its_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = tmp_path / "store"
    store.mkdir()
    events: list[str] = []
    monkeypatch.setenv("AETHERSPARK_PLACE", "localhost")
    monkeypatch.setattr(ca, "_initialised", lambda: True)
    monkeypatch.setattr(ca.secret_store, "store_dir", lambda: store)

    def seal(value: bytes, sealed: Path, recipient: str | None = None) -> None:
        events.append(f"seal {sealed.name}")
        sealed.write_bytes(b"sealed:" + value)

    monkeypatch.setattr(ca.secret_store, "seal", seal)
    current: dict[str, Any] | None = None
    made: list[bytes] = []

    def run(script: str, **options: Any) -> bytes:
        nonlocal current
        if "ca.json.new" in script:
            events.append("ca.json")
            current = json.loads(options["stdin"])
            return b""
        events.append("jwk")
        # The password reaches the container over the pipe only, never by a mounted file
        assert "cat > pw" in script and "secrets" not in options and "env" not in options
        made.append(options["stdin"])
        key = {"kty": "EC", "kid": f"n{len(made)}"}
        return json.dumps(key).encode() + b"\n--\n" + b"eyJ.e.n.c.k\n"

    monkeypatch.setattr(ca, "run_in_ca", run)
    monkeypatch.setattr(ca, "_read_config", lambda: current)
    assert ca.configure([]) is True
    assert events == ["jwk", f"seal {ca.NAS_PASSWORD}.new", "ca.json"]
    assert (store / ca.NAS_PASSWORD).read_bytes() == b"sealed:" + made[0]
    assert not (store / f"{ca.NAS_PASSWORD}.new").exists()
    assert len(made[0]) >= 32
    assert (ca.kept_nas(current) or {})["key"]["kid"] == "n1"
    # Next start: the key and its sealed password are both there, so nothing new is made
    events.clear()
    assert ca.configure([]) is False
    assert events == []
    # A store without the password (a new store): a new password and a new key
    (store / ca.NAS_PASSWORD).unlink()
    assert ca.configure([]) is True
    assert events == ["jwk", f"seal {ca.NAS_PASSWORD}.new", "ca.json"]
    assert (store / ca.NAS_PASSWORD).read_bytes() == b"sealed:" + made[1] != b"sealed:" + made[0]
    assert (ca.kept_nas(current) or {})["key"]["kid"] == "n2"
    # A pending password left by a configure that stopped after ca.json: the pair may not belong
    # together, so a new one is made and nothing is left pending
    (store / f"{ca.NAS_PASSWORD}.new").write_bytes(b"left over")
    events.clear()
    assert ca.configure([]) is True
    assert events == ["jwk", f"seal {ca.NAS_PASSWORD}.new", "ca.json"]
    assert (store / ca.NAS_PASSWORD).read_bytes() == b"sealed:" + made[2]
    assert not (store / f"{ca.NAS_PASSWORD}.new").exists()
    assert (ca.kept_nas(current) or {})["key"]["kid"] == "n3"
