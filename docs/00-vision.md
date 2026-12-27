# 00 — Vision & Scope

## Problem
Quantitative financial research and AI-assisted software engineering currently depend on cloud LLM APIs, which conflicts with the requirement that proprietary data, research and code context never leave the owner's infrastructure.

## Goal
*Set by the owner on 2026-12-12.*

**AetherSpark supports one private investor's long-term investment decisions with quantitative research.** It tests ideas on point-in-time company data before they are trusted, shows the source of every number, and runs entirely at home. It advises; it never trades.

- **Horizon: long-term,** positions held for months to years. Company reports arrive every quarter, so they suit long-term decisions; short-term trading signals are out of scope.
- **Means:** a self-hosted platform where local LLMs reason over local data (filings, market data, code) through MCP servers, with production-grade reliability, observability and security. The AI answers from the same data and tools a person can check, and every number it states is verified against the stored facts (ADR-0017, [agent-system.md](ai/agent-system.md) I8).
- **Fair value is an estimate, never one number.** Relative valuation first (a company against its own history and its peers), then an intrinsic model with visible assumptions and scenarios. Both need prices (roadmap, Q4).

## Primary use cases

| ID | Use case | Actors | Key components |
|---|---|---|---|
| UC-01 | Ingest SEC filings (10-K/10-Q/8-K, XBRL) into a normalized fundamentals store | Pipeline | EDGAR ingester, Polars, ClickHouse, Postgres |
| UC-02 | Ask research questions over filings incl. footnotes ("RAG over filings") | Researcher, agent | Gateway, LLM, pgvector, MCP |
| UC-03 | Quantitative screens & factor computations over historical data | Researcher | ClickHouse, Polars (GPU engine on Spark) |
| UC-04 | Anomaly detection: restatements, footnote changes, XBRL inconsistencies | Pipeline, agent | Validation rules, LLM summarization |
| UC-05 | Local coding assistant over own repos (VS Code / CLI) | Developer | Coder model, MCP filesystem/git |
| UC-06 | Scheduled agent workflows (e.g. new-filing digest) | Scheduler | Wolverine jobs, agents, MCP |
| UC-07 | Sourced company brief: a company's core figures as known on a chosen date, each with its unit, period, filing and the time it became public *(added 2026-12-12)* | Researcher, agent | ClickHouse (`facts_as_of`), Postgres |
| UC-08 | Valuation: price ratios against the company's own history and its peers first; an intrinsic model with scenarios later *(added 2026-12-12)* | Researcher, agent | Prices, ClickHouse, Polars |
| UC-09 | Company events from 8-K filings, dated and linked to their source *(added 2026-12-12)* | Pipeline, agent | EDGAR ingester, Postgres |
| UC-10 | The owner's portfolio beside the research: allocation against the owner's targets, each held company's figures and valuation, and a dated memo of each decision *(added 2026-12-27, roadmap P4c)* | Researcher, agent | Local holdings file, ClickHouse, Prices |

## Data sources (the owner, 2026-12-12)
| Source | Status | Why |
|---|---|---|
| SEC filings: 10-K, 10-Q and their amendments (XBRL facts, text) | In use | The base: official, free, point in time |
| Prices and corporate actions | Next (roadmap Q4: Sharadar, after a free proof of concept) | Needed for every valuation and backtest |
| SEC 8-K filings | Planned (P4b) | Official company news (results, management changes, deals), from the same SEC hosts: no new outbound host |
| The owner's holdings and target weights *(added 2026-12-27)* | Planned (P4c) | Decisions also depend on what is already held. Private: entered by hand, no broker connection, never in git or a cloud prompt |
| General news | Later, a decision of its own | A licence, new outbound hosts, and untrusted text that can carry instructions aimed at the AI |
| Analyst opinions and estimates | Not in v1 | Usually licensed and costly; ratings are weak evidence |
| Social-media sentiment | Out of scope | A short-term signal (see the horizon); paid or restricted access, noisy, easy to manipulate |

## In scope
- Single-node deployment on DGX Spark; interim dev on Windows 11 + WSL2 (lightweight components only).
- Inference, embeddings, reranking, vector search, relational + columnar stores, MCP layer, agent orchestration.
- Identity, secrets, observability, backup/restore.

## Out of scope (v1)
- Multi-node / clustering (second Spark via ConnectX-7) — revisit trigger in ADR-0003.
- Model training / full fine-tuning (LoRA experiments allowed, not production).
- Live trading / order execution. Platform is **research-only**.
- Short-term trading signals and social-media sentiment (long-term horizon, see Goal); analyst opinions and estimates (Data sources).
- Personal finance (budget, pensions, retirement, property) and tax calculation: a separate project, if built *(2026-12-27, roadmap P4c)*.
- Public internet exposure of any service.

## Explicit exceptions to "zero cloud"
| Exception | Justification | Control |
|---|---|---|
| Source code on GitHub | Collaboration, history, Actions syntax | ADR-0004: no data/weights/plaintext secrets in repo |
| Private build packages (shared identity kit) from GitHub Packages | One copy of identity code across projects | ADR-0009 amendment 1, ADR-0012: build-time restore only, exact pins + lock-file hashes; runtime never reaches the feed |
| Outbound fetch of public data (SEC EDGAR, model weights from Hugging Face/NGC) | Data and models must be obtained once | ADR-0012: allowlisted egress proxy; pull-only; no outbound payloads with private data |
| OS/container package updates | Security patching | Ops egress proxy, allowlisted registries, owner-started; on the Spark the host itself is default-deny outbound (ADR-0012 amendment 2026-10-23) |
| Dev agents on Claude (code only) | Dev productivity; code already on GitHub | ADR-0015: no data, results or secrets in cloud prompts; `data_guard.py` |
