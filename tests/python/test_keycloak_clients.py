"""deploy/keycloak/admin.py's apply_clients, without Keycloak: a stand-in for its admin API answers
the client as Keycloak keeps it. Keycloak keeps a client's redirect and web-origin addresses as
sets and answers them in an order of its own; PR 4a's second redirect address (the alerts page)
came back in another order than the realm file's, and the check reported a difference that was
none (CI, 2026-12-22). Here: the same addresses in another order pass; a missing or an extra
address, a changed attribute and a wrong secret are still findings."""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy" / "keycloak"))
import admin as kc  # noqa: E402

STORE_VALUE = "stand-in-value"  # what the store holds for the client; a throw-away value


class StandIn:
    """Keycloak's admin API for one client: stores what is PUT, answers it with the addresses in
    the order a set gives them back (reversed here), and the stored secret."""

    def __init__(self, stored: dict[str, Any], kept: str = STORE_VALUE) -> None:
        self.stored = stored
        self.kept = kept  # the client's value as Keycloak keeps it
        self.puts: list[dict[str, Any]] = []

    def answer(self) -> dict[str, Any]:
        client = copy.deepcopy(self.stored)
        for key in ("redirectUris", "webOrigins"):
            if isinstance(client.get(key), list):
                client[key] = list(reversed(client[key]))
        return client

    def need(self, method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200,)) -> Any:
        if method == "GET" and "/clients?clientId=" in path:
            return [self.answer()]
        if method == "PUT":
            self.puts.append(body)
            self.stored = {k: v for k, v in body.items() if k != "secret"}
            return None
        if method == "GET" and path.endswith("/client-secret"):
            return {"value": self.kept}
        raise AssertionError(f"unexpected {method} {path}")


@pytest.fixture
def wanted(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("AETHERSPARK_PLACE", "localhost")
    monkeypatch.setattr(kc, "read_secret", lambda name: STORE_VALUE)
    clients = kc.realm_clients()
    assert [c["clientId"] for c, _ in clients] == ["forward-auth"]
    return clients[0][0]


def stand_in(wanted: dict[str, Any], **changes: Any) -> StandIn:
    stored = {**copy.deepcopy(wanted), "id": "client-1", **changes}
    return StandIn(stored)


def test_the_realm_file_names_two_redirect_addresses(wanted: dict[str, Any]) -> None:
    # The case that needs the order-free comparison: more than one address
    assert len(wanted["redirectUris"]) == 2


def test_the_same_addresses_in_another_order_are_no_finding(wanted: dict[str, Any]) -> None:
    keycloak = stand_in(wanted)
    assert kc.apply_clients(keycloak) == []  # type: ignore[arg-type]
    assert keycloak.puts, "the client is written"


def test_a_missing_redirect_address_is_a_finding(
    wanted: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    keycloak = stand_in(wanted)
    real_need = keycloak.need

    def drop_one(method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200,)) -> Any:
        if method == "PUT":  # Keycloak keeps only one of the two
            body = {**body, "redirectUris": body["redirectUris"][:1]}
        return real_need(method, path, body, ok)

    monkeypatch.setattr(keycloak, "need", drop_one)
    findings = kc.apply_clients(keycloak)  # type: ignore[arg-type]
    assert len(findings) == 1
    assert "forward-auth redirectUris" in findings[0]


def test_an_extra_redirect_address_is_a_finding(
    wanted: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    keycloak = stand_in(wanted)
    real_need = keycloak.need

    def add_one(method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200,)) -> Any:
        if method == "PUT":
            body = {**body, "redirectUris": [*body["redirectUris"], "https://evil.example/cb"]}
        return real_need(method, path, body, ok)

    monkeypatch.setattr(keycloak, "need", add_one)
    findings = kc.apply_clients(keycloak)  # type: ignore[arg-type]
    assert len(findings) == 1
    assert "redirectUris" in findings[0]


def test_a_changed_attribute_is_still_a_finding(
    wanted: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    keycloak = stand_in(wanted)
    real_need = keycloak.need

    def weaken(method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200,)) -> Any:
        if method == "PUT":
            attributes = {**body["attributes"], "pkce.code.challenge.method": "plain"}
            body = {**body, "attributes": attributes}
        return real_need(method, path, body, ok)

    monkeypatch.setattr(keycloak, "need", weaken)
    findings = kc.apply_clients(keycloak)  # type: ignore[arg-type]
    assert len(findings) == 1
    assert "attributes" in findings[0]


def test_a_list_field_outside_the_sets_keeps_its_order(wanted: dict[str, Any]) -> None:
    # Only redirectUris and webOrigins are sets in Keycloak; nothing else is compared order-free
    assert frozenset({"redirectUris", "webOrigins"}) == kc.SET_FIELDS


def test_a_wrong_secret_is_still_a_finding(wanted: dict[str, Any]) -> None:
    keycloak = stand_in(wanted)
    keycloak.kept = "another-value"
    findings = kc.apply_clients(keycloak)  # type: ignore[arg-type]
    assert findings == ["aetherspark client forward-auth: its secret is not the store's"]
