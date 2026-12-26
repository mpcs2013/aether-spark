# ADR-0006: Inference serving — LiteLLM gateway with model aliases; engine by benchmark
- **Status:** Accepted (gateway and aliases) · engine and models **pending the Spark benchmark** (WP1.4 / WP5b.1) · **Date:** 2026-10-04

## In plain words
The engine is the kitchen, the gateway is the waiter, the aliases are the menu. Apps and agents only ever talk to the waiter and order from the menu; which kitchen and which dish sit behind a menu name can change without code changes.

## Decision — accepted now
- **LiteLLM is the single gateway** (OpenAI-compatible). No app or agent calls an engine directly.
- **Model aliases** are the only names code uses: `interactive`, `coder`, `reasoner`, `embed`, `rerank`.
- **Per-agent and per-user virtual keys**, each tied to its Keycloak identity (ADR-0009); usage and budgets per key; revoking a key is part of the kill switch (ADR-0019).
- **No content in gateway logs:** LiteLLM stores caller, alias, token counts, latency and status only — never prompts or responses (ADR-0011 change 1). Message logging disabled in config and checked by a test.
- **Same aliases in dev and prod:**

| Alias | Desktop (dev) | Spark (prod) |
|---|---|---|
| `interactive`, `coder` | Ollama on Windows, ≤ 4B 4-bit test model (RTX 2060, models on `E:`) | engine + models chosen by the benchmark |
| `embed` | small embedding model on the RTX 2060 | embedding model on the engine |
| `rerank` | small reranker (CPU/GPU) | reranker on the engine |
| `reasoner` | not available — returns a clear "not available in dev" error | large reasoning model (batch window) |

- **Swap policy (default):** one resident `interactive` model; `reasoner` jobs are queued (Wolverine) and run in a batch window that unloads `interactive`, loads the reasoner, drains the queue and restores. Replaced if the benchmark's "two models resident" scenario fits the 70 GB LLM budget.
- **Model files:** safetensors only (GGUF allowed for Ollama in dev), pinned revision, checksum verified, no `trust_remote_code` without review; stored on `/srv/models` (Spark) or `E:` (desktop), never in images; downloaded only via the egress proxy (ADR-0012; since the amendment of 2026-10-23 the ops egress proxy, by one-shot pull jobs; serving mounts the store read-only).

*Note (2026-10-23):* in dev, Ollama runs **as a container** with the GPU (passthrough verified 2026-10-22), not on Windows, so the stack's egress rules cover it (ADR-0012 amendment 2026-10-23). It joins internal networks only; model downloads go through the ops egress proxy in an owner-started session. The table's "Ollama on Windows" reads accordingly.

*Note 2 (2026-12-18):* until the gateway serves the Spark's models, one exception to "no app or agent calls an engine directly": the owner's terminal chat ([llm-chat.md](../architecture/llm-chat.md)). It calls the engine from inside the engine's own container, is started and stopped by hand in an SSH session (never at boot), and runs on an internal network no other container joins. It has no virtual key, no usage record and no budget, and its API has no sign-in: the owner's SSH key and administrator rights are its only access control. No agent, app or stack service may use it. It ends in the release that first puts the gateway and the `llm` network into the stack on the Spark. Serving a shortlist model under `interactive` for it decides nothing of the pending part.

*Note 3 (2026-12-26):* note 2's "no app" gains one named exception: the owner's advisor command, the advisor's first slice ([advisor-slice.md](../architecture/advisor-slice.md), the owner's decision A of 2026-12-26). Started by hand in an SSH session, never from a timer, a recipe run by automation or CI, it sends the company brief's figures and the owner's questions to the engine through the chat's own program (`ask.py --json`, run with `docker compose exec` inside the engine's container), at most two calls per question, the conversation on standard input only. `ask.py --json` accepts messages only and never sends tools; its one caller is the advisor. The model receives text and returns text, and every number of its answer is checked against the figures before it is shown. No other app, agent or stack service may use the path; a tool, an unattended run or another caller ends this exception. It ends with note 2, in the release that puts the gateway on the Spark, which changes the advisor to talk to the gateway with its own key.

## Decision — pending benchmark (WP1.4 protocol, run in WP5b.1)
- Engine: **vLLM** (default candidate) vs **SGLang** (challenger); TensorRT-LLM only if both miss NFR-PERF-01/02.
- Models per alias from the shortlist in [c4.md](../architecture/c4.md), incl. scenarios single-resident, two-resident, swap batch.
- Acceptance: NFR-PERF-01/02 met, eval thresholds (G5) met, memory budget respected under concurrent ingest.

## Alternatives considered
Ollama in prod (simpler, weaker batching and observability); apps calling engines directly (no single point for auth, budgets, logging).
