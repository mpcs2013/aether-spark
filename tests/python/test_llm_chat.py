"""deploy/compose/llm (docs/architecture/llm-chat.md): the owner's terminal chat with the Spark's
model. ask.py reads vLLM's streamed answer, keeps only the answer (not the reasoning) in the
conversation, and survives a refused request; the chat's network fits next to the stack's. The
trial's file of 2026-11-07 would no longer start on the Spark: the stack's `ingest` network took
its subnet in P4a, and Docker refuses overlapping networks."""

from __future__ import annotations

import ast
import email.message
import http.client
import importlib.util
import io
import ipaddress
import json
import re
import sys
import urllib.error
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
LLM = ROOT / "deploy" / "compose" / "llm"


def _ask() -> ModuleType:
    spec = importlib.util.spec_from_file_location("llm_chat_ask", LLM / "ask.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered first: a dataclass looks its module up while the module loads
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _Stream:
    """What urlopen returns for a streamed answer: server-sent event lines, as bytes."""

    def __init__(self, chunks: list[dict[str, Any]]) -> None:
        lines = [f"data: {json.dumps(c)}\n".encode() for c in chunks] + [b"data: [DONE]\n"]
        self._lines = lines

    def __iter__(self) -> Iterator[bytes]:
        return iter(self._lines)

    def __enter__(self) -> _Stream:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _delta(**fields: str) -> dict[str, Any]:
    return {"choices": [{"delta": fields}]}


STREAM = [
    _delta(reasoning="Think first. "),
    _delta(content="Forty"),
    _delta(content="-two."),
    {"choices": [], "usage": {"completion_tokens": 3}},
]


def test_the_answer_only_goes_back_into_the_conversation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ask = _ask()
    sent: list[dict[str, Any]] = []

    def urlopen(request: Any, timeout: float) -> _Stream:
        sent.append(json.loads(request.data))
        return _Stream(STREAM)

    monkeypatch.setattr(ask.urllib.request, "urlopen", urlopen)
    reply = ask.ask([{"role": "user", "content": "Six times seven?"}], True, 64)
    assert reply.text == "Forty-two."
    assert reply.tokens == 3
    assert reply.seconds_to_first is not None
    out = capsys.readouterr().out
    assert "[reasoning] Think first." in out and "[answer] Forty-two." in out
    assert sent[0]["model"] == "interactive"
    assert sent[0]["chat_template_kwargs"] == {"enable_thinking": True}


def test_the_older_reasoning_field_is_read_too(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ask = _ask()
    older = [_delta(reasoning_content="Hm. "), _delta(content="Yes.")]
    monkeypatch.setattr(ask.urllib.request, "urlopen", lambda request, timeout: _Stream(older))
    assert ask.ask([{"role": "user", "content": "Well?"}], True, 64).text == "Yes."
    assert "[reasoning] Hm." in capsys.readouterr().out


def test_a_refused_request_keeps_the_chat_and_drops_the_question(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ask = _ask()
    conversations: list[list[dict[str, str]]] = []

    def urlopen(request: Any, timeout: float) -> _Stream:
        messages = json.loads(request.data)["messages"]
        conversations.append(messages)
        if messages[-1]["content"] == "too long":
            raise urllib.error.HTTPError(
                ask.URL,
                400,
                "Bad Request",
                email.message.Message(),
                io.BytesIO(),
            )
        return _Stream(STREAM)

    monkeypatch.setattr(ask.urllib.request, "urlopen", urlopen)
    questions = iter(["too long", "Six times seven?", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(questions))
    assert ask.chat(False, 64) == 0
    assert "refused: 400 Bad Request; the question is not kept" in capsys.readouterr().out
    # The refused question is not sent again with the next one
    assert conversations[1] == [{"role": "user", "content": "Six times seven?"}]


def _subnets(compose: Path) -> list[ipaddress.IPv4Network]:
    text = compose.read_text(encoding="utf-8")
    return [ipaddress.IPv4Network(s) for s in re.findall(r"subnet: ([0-9./]+)", text)]


def test_the_chat_network_overlaps_no_stack_or_egress_network() -> None:
    (llm,) = _subnets(LLM / "compose.yaml")
    others = {
        name: _subnets(ROOT / "deploy" / "compose" / name / "compose.yaml")
        for name in ("stack", "egress")
    }
    for name, subnets in others.items():
        assert subnets, f"no subnets found in the {name} compose file"
        for subnet in subnets:
            assert not llm.overlaps(subnet), f"llm {llm} overlaps {subnet} of the {name} compose"


def test_no_other_compose_file_takes_the_bridge_name() -> None:
    # The stack's own `llm` network (LiteLLM, P5a) would take as-llm too, and Docker refuses two
    # bridges of one name: the release that brings it must remove this file (ADR-0006 note 2)
    for compose in sorted((ROOT / "deploy").rglob("compose*.yaml")):
        if compose.parent == LLM:
            continue
        text = compose.read_text(encoding="utf-8")
        assert "bridge.name: as-llm" not in text, f"{compose} also names the bridge as-llm"


def test_the_chat_is_internal_and_publishes_nothing() -> None:
    text = (LLM / "compose.yaml").read_text(encoding="utf-8")
    assert "internal: true" in text
    assert "ports:" not in text
    assert "/srv/models:/models:ro" in text
    assert "com.docker.network.bridge.name: as-llm" in text
    assert "--reasoning-parser=qwen3" in text
    assert "oom_score_adj: 1000" in text
    # The conversation never reaches the engine's log, which persists until `docker compose down`
    assert "enable-log-requests" not in text


# ask.py --json: the advisor's machine mode (advisor-slice.md, ADR-0006 note 3)

GOOD = {
    "messages": [{"role": "system", "content": "rules"}, {"role": "user", "content": "Q?"}],
    "think": False,
}


class _Reply:
    def __init__(self, body: object) -> None:
        self._body = json.dumps(body).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *_: object) -> None:
        return None


class _Stdin:
    def __init__(self, data: bytes) -> None:
        self.buffer = io.BytesIO(data)


def _json_mode(
    monkeypatch: pytest.MonkeyPatch, request: object, urlopen: Any
) -> tuple[ModuleType, int]:
    ask = _ask()
    raw = request if isinstance(request, bytes) else json.dumps(request).encode()
    monkeypatch.setattr(ask.sys, "stdin", _Stdin(raw))
    monkeypatch.setattr(ask.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(ask.sys, "argv", ["ask.py", "--json"])
    return ask, ask.main()


def test_json_mode_sends_fixed_settings_and_no_tools(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[dict[str, Any]] = []

    def urlopen(request: Any, timeout: float) -> _Reply:
        sent.append(json.loads(request.data))
        assert timeout < 180  # inside the advisor's own limit for the whole call
        return _Reply({"choices": [{"message": {"content": "F1 is revenue.", "reasoning": "x"}}]})

    _, status = _json_mode(monkeypatch, GOOD, urlopen)
    assert status == 0
    assert json.loads(capsys.readouterr().out) == {"content": "F1 is revenue."}
    body = sent[0]
    assert body["model"] == "interactive"
    assert body["messages"] == GOOD["messages"]
    assert body["max_tokens"] == 1024
    assert "stream" not in body
    for key in ("tools", "tool_choice", "response_format", "functions"):
        assert key not in body


def test_json_mode_with_think_allows_a_longer_answer(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[dict[str, Any]] = []

    def urlopen(request: Any, timeout: float) -> _Reply:
        sent.append(json.loads(request.data))
        return _Reply({"choices": [{"message": {"content": "ok"}}]})

    _, status = _json_mode(monkeypatch, {**GOOD, "think": True}, urlopen)
    assert status == 0
    assert sent[0]["max_tokens"] == 4096
    assert sent[0]["chat_template_kwargs"] == {"enable_thinking": True}


@pytest.mark.parametrize(
    "request_",
    [
        {**GOOD, "tools": []},
        {"messages": GOOD["messages"]},
        {**GOOD, "think": "yes"},
        {**GOOD, "messages": []},
        {**GOOD, "messages": [{"role": "tool", "content": "x"}]},
        {**GOOD, "messages": [{"role": "user", "content": "x", "name": "y"}]},
        {**GOOD, "messages": [{"role": "user", "content": 5}]},
        {**GOOD, "max_tokens": 99999},
        b"not json",
        b"\xff\xfe",
        b"[" * 100000,
    ],
)
def test_json_mode_refuses_any_other_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], request_: object
) -> None:
    def urlopen(request: Any, timeout: float) -> _Reply:
        raise AssertionError("nothing may be sent")

    _, status = _json_mode(monkeypatch, request_, urlopen)
    assert status == 2
    assert "not a request" in capsys.readouterr().err


def test_json_mode_refuses_a_request_too_large(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ask = _ask()
    big = {**GOOD, "messages": [{"role": "user", "content": "x" * (ask.JSON_MAX_REQUEST + 1)}]}
    _, status = _json_mode(monkeypatch, big, lambda *a, **k: None)
    assert status == 2
    assert "too large" in capsys.readouterr().err


PRIVATE = "the owner's private question"


def _http(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "Bad", email.message.Message(), io.BytesIO())


@pytest.mark.parametrize(
    ("failure", "expected", "code"),
    [
        (_http(400), "HTTP 400", 3),  # most often too long: the advisor goes on
        (_http(500), "HTTP 500", 1),
        (urllib.error.URLError("refused"), "no answer from the server (URLError)", 1),
        (TimeoutError("slow"), "no answer from the server (TimeoutError)", 1),
        (http.client.RemoteDisconnected("gone"), "no answer from the server", 1),
    ],
)
def test_json_mode_errors_never_echo_the_conversation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: Exception,
    expected: str,
    code: int,
) -> None:
    def urlopen(request: Any, timeout: float) -> _Reply:
        raise failure

    request = {**GOOD, "messages": [{"role": "user", "content": PRIVATE}]}
    _, status = _json_mode(monkeypatch, request, urlopen)
    assert status == code
    out = capsys.readouterr()
    assert expected in out.err
    assert PRIVATE not in out.err and PRIVATE not in out.out


def test_json_mode_reply_not_understood(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, status = _json_mode(monkeypatch, GOOD, lambda request, timeout: _Reply({"choices": []}))
    assert status == 1
    assert "not understood (IndexError)" in capsys.readouterr().err


def test_json_mode_a_reply_without_text_is_exit_3(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    reply = _Reply({"choices": [{"message": {"content": None, "reasoning": "long"}}]})
    _, status = _json_mode(monkeypatch, {**GOOD, "think": True}, lambda request, timeout: reply)
    assert status == 3
    assert "no text" in capsys.readouterr().err


def test_readline_is_imported_by_the_chat_only() -> None:
    # The machine mode reads no terminal: no module-level import of readline
    tree = ast.parse((LLM / "ask.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.With)):
            assert "readline" not in ast.dump(node)


def test_json_mode_takes_no_other_argument(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ask = _ask()
    monkeypatch.setattr(ask.sys, "argv", ["ask.py", "--json", "--think"])
    assert ask.main() == 2
    assert "no other argument" in capsys.readouterr().err
