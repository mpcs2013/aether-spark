"""Talk to the Spark's model: a chat that keeps the conversation, or one question with its speed.
Standard library only; runs inside the vllm container (docs/architecture/llm-chat.md):

    docker compose -f deploy/compose/llm/compose.yaml exec vllm python3 /chat/ask.py
        a chat; inside it: /new starts over, /think switches visible reasoning, /exit leaves
    docker compose -f deploy/compose/llm/compose.yaml exec vllm \
        python3 /chat/ask.py "Your question" [--think] [--max-tokens N]
        one question, then its speed
    docker compose -f deploy/compose/llm/compose.yaml exec -T vllm python3 -I /chat/ask.py --json
        the advisor's machine mode (docs/architecture/advisor-slice.md, ADR-0006 note 3): one
        request on standard input, {"messages": [{"role": ..., "content": ...}, ...],
        "think": bool}, one reply on standard output, {"content": ...}; its only caller is the
        advisor

The model itself remembers nothing: the chat keeps the conversation here, sends all of it with
every question, and forgets it when it ends. Nothing is written to disk.
"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

URL = "http://127.0.0.1:8000/v1/chat/completions"
HELP = "/new starts a new conversation, /think switches visible reasoning, /exit leaves"


@dataclass
class Reply:
    text: str  # the answer only, without the reasoning: what goes back into the conversation
    tokens: int
    seconds_to_first: float | None
    tokens_per_second: float | None


def ask(messages: list[dict[str, str]], think: bool, max_tokens: int) -> Reply:
    """Sends the conversation, prints the reply as it streams in, and returns it with its speed."""
    body = {
        "model": "interactive",
        "messages": messages,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": think},
    }
    request = urllib.request.Request(
        URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    start = time.monotonic()
    first: float | None = None
    tokens = 0
    answer: list[str] = []
    reasoning = False
    with urllib.request.urlopen(request, timeout=600) as response:  # noqa: S310 - fixed local URL
        for raw in response:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            chunk = json.loads(line[6:])
            if chunk.get("usage"):
                tokens = chunk["usage"]["completion_tokens"]
            for choice in chunk.get("choices", []):
                delta = choice.get("delta", {})
                # `reasoning` since vLLM moved it there; `reasoning_content` before
                thought = delta.get("reasoning") or delta.get("reasoning_content") or ""
                text = delta.get("content") or ""
                if (thought or text) and first is None:
                    first = time.monotonic()
                if thought:
                    if not reasoning:
                        sys.stdout.write("[reasoning] ")
                        reasoning = True
                    sys.stdout.write(thought)
                if text:
                    if reasoning:
                        sys.stdout.write("\n[answer] ")
                        reasoning = False
                    sys.stdout.write(text)
                    answer.append(text)
                sys.stdout.flush()
    end = time.monotonic()
    # No speed for a reply that arrived in one piece: there is no time span to divide by
    rate = None
    if first is not None and tokens > 1 and end > first:
        rate = (tokens - 1) / (end - first)
    return Reply("".join(answer), tokens, None if first is None else first - start, rate)


def speed(reply: Reply) -> str:
    if reply.seconds_to_first is None or reply.tokens_per_second is None:
        return f"--- {reply.tokens} tokens"
    return (
        f"--- {reply.tokens} tokens; first after {reply.seconds_to_first:.2f} s; "
        f"{reply.tokens_per_second:.1f} tokens/s after that"
    )


def chat(think: bool, max_tokens: int) -> int:
    # Importing readline gives input() line editing: arrows, Home/End, and earlier questions with
    # the up arrow (in memory only). Linux always has it; without it, the chat still works
    # unedited. Imported here, so the machine mode never touches the terminal.
    with contextlib.suppress(ImportError):
        import readline  # noqa: F401
    messages: list[dict[str, str]] = []
    print(f"Chat with the model on the Spark. {HELP}.")
    while True:
        try:
            question = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not question:
            continue
        if question in ("/exit", "/quit"):
            return 0
        if question == "/new":
            messages.clear()
            print("(new conversation)")
            continue
        if question == "/think":
            think = not think
            print(f"(visible reasoning {'on' if think else 'off'})")
            continue
        if question.startswith("/"):
            print(f"({HELP})")
            continue
        messages.append({"role": "user", "content": question})
        sys.stdout.write("\nmodel> ")
        try:
            reply = ask(messages, think, max_tokens)
        except KeyboardInterrupt:
            messages.pop()
            print("\n(stopped; the question is not kept)")
            continue
        except urllib.error.HTTPError as error:
            # 400: most often the conversation has grown past the model's length (--max-model-len)
            messages.pop()
            print(f"\n(refused: {error.code} {error.reason}; the question is not kept;")
            print(" after a long conversation, /new starts over)")
            continue
        except (urllib.error.URLError, OSError) as error:
            messages.pop()
            print(f"\n(no answer from the server: {error}; the question is not kept)")
            continue
        messages.append({"role": "assistant", "content": reply.text})
        print(f"\n{speed(reply)}")


# The machine mode's fixed settings: the request names none of them, so a caller cannot widen them.
# Sampling as Qwen3's publisher recommends for each mode; no tools, tool_choice or response_format.
JSON_ROLES = frozenset({"system", "user", "assistant"})
JSON_MAX_REQUEST = 1_000_000  # bytes; the advisor's table and conversation are far smaller
JSON_SETTINGS = {
    False: {"max_tokens": 1024, "temperature": 0.7, "top_p": 0.8, "top_k": 20},
    True: {"max_tokens": 4096, "temperature": 0.6, "top_p": 0.95, "top_k": 20},
}


def parse_request(raw: str) -> tuple[list[dict[str, str]], bool]:
    """The one accepted shape; anything else (another key, role or type) is refused."""
    document = json.loads(raw)
    if not isinstance(document, dict) or set(document) != {"messages", "think"}:
        raise ValueError("the request must have exactly the keys messages and think")
    messages, think = document["messages"], document["think"]
    if not isinstance(think, bool) or not isinstance(messages, list) or not messages:
        raise ValueError("think must be true or false, messages a list that is not empty")
    for message in messages:
        if (
            not isinstance(message, dict)
            or set(message) != {"role", "content"}
            or message["role"] not in JSON_ROLES
            or not isinstance(message["content"], str)
        ):
            raise ValueError("each message has exactly a role (system, user, assistant) and a text")
    return messages, think


def complete(messages: list[dict[str, str]], think: bool) -> str:
    """One answer, not streamed; the reasoning, when on, stays out of it."""
    body = {
        "model": "interactive",
        "messages": messages,
        **JSON_SETTINGS[think],
        "chat_template_kwargs": {"enable_thinking": think},
    }
    request = urllib.request.Request(
        URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=170) as response:  # noqa: S310 - fixed local URL
        reply = json.loads(response.read())
    content = reply["choices"][0]["message"]["content"]
    if content is None:
        raise NoText("the reply has no text (the reasoning may have used every token)")
    if not isinstance(content, str):
        raise TypeError("the reply's text is not a string")
    return content


class NoText(Exception):
    """A reply whose text is empty (None)."""


JSON_REFUSED = 3  # refused (HTTP 400, most often too long) or no text: the advisor goes on


def json_mode() -> int:
    """Errors name a type or an HTTP status only, never the request or the conversation.
    Exit 0 the reply printed; 1 no answer or one not understood; 2 not a request; 3 refused
    (HTTP 400) or no text."""
    raw = sys.stdin.buffer.read(JSON_MAX_REQUEST + 1)
    if len(raw) > JSON_MAX_REQUEST:
        print("ask: the request is too large", file=sys.stderr)
        return 2
    try:
        messages, think = parse_request(raw.decode("utf-8"))
    except (ValueError, TypeError, RecursionError) as error:
        print(f"ask: not a request ({type(error).__name__})", file=sys.stderr)
        return 2
    try:
        content = complete(messages, think)
    except urllib.error.HTTPError as error:
        print(f"ask: refused by the server: HTTP {error.code}", file=sys.stderr)
        return JSON_REFUSED if error.code == 400 else 1
    except NoText as error:
        print(f"ask: {error}", file=sys.stderr)
        return JSON_REFUSED
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        print(f"ask: no answer from the server ({type(error).__name__})", file=sys.stderr)
        return 1
    except (ValueError, TypeError, KeyError, IndexError, RecursionError) as error:
        reason = type(error).__name__
        print(f"ask: the server's reply was not understood ({reason})", file=sys.stderr)
        return 1
    print(json.dumps({"content": content}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question", nargs="?", help="ask once and show the speed; none: a chat")
    parser.add_argument("--think", action="store_true", help="let the model reason visibly first")
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--json", action="store_true", help="the advisor's machine mode")
    args = parser.parse_args()
    if args.json:
        if args.question is not None or args.think or args.max_tokens != 2048:
            print(
                "ask: --json takes everything from its request, no other argument", file=sys.stderr
            )
            return 2
        return json_mode()
    if args.question is None:
        return chat(args.think, args.max_tokens)
    reply = ask([{"role": "user", "content": args.question}], args.think, args.max_tokens)
    print(f"\n\n{speed(reply)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
