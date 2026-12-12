# Project AetherSpark

AetherSpark supports one private investor's long-term investment decisions with quantitative research: it tests ideas on point-in-time company data before they are trusted, shows the source of every number, and runs entirely at home. It advises; it never trades ([goal](docs/00-vision.md)).
Local-first AI and quantitative research platform. 100 % data privacy, zero cloud inference/API dependency.
Target host: **NVIDIA DGX Spark** (GB10 Grace Blackwell, 128 GB unified LPDDR5x, ARM64, DGX OS).

> **Status (2026-12-12):** Building. The stack runs on the DGX Spark (cutover stage 1, 2026-12-05) with SEC filing data loaded; the data plane (P4a) is in progress, the first research results (P4b) come next ([roadmap](docs/03-roadmap.md)).

## Document index

| Doc | Purpose |
|---|---|
| [docs/00-vision.md](docs/00-vision.md) | Goals, scope, non-goals, use cases |
| [docs/01-nfr.md](docs/01-nfr.md) | Measurable non-functional requirements |
| [docs/02-threat-model.md](docs/02-threat-model.md) | Trust boundaries, threats, controls |
| [docs/03-roadmap.md](docs/03-roadmap.md) | Phases, work packages, exit gates |
| [docs/architecture/c4.md](docs/architecture/c4.md) | Context, container, deployment views; memory budget |
| [docs/ai/agent-system.md](docs/ai/agent-system.md) | Multi-agent design: dev plane + runtime plane, one governance model |
| [docs/adr/](docs/adr/) | Architecture Decision Records |

## What may be public (repo is public, ADR-0004)
- **Yes:** design, ADRs, code, generic runbooks, synthetic test fixtures.
- **No:** data, model weights, licensed prices, secrets (plain or sealed), `.env` files — and **site details**: device models/firmware, IP ranges, ports, desktop specifics, personal or employment information. Site details live in `.local.ref/`, personal or employment information in `.local.ops/` (both git-ignored, backed up with the workstation backup, ADR-0013 amendment 5).
- GitHub secret scanning with push protection and the gitleaks pre-commit hook are the safety net, not the rule.
- Building requires read access to the private identity packages (ADR-0009 amendment 1); design and code stay readable by anyone.

## Working rules

1. Every foundational choice is an ADR. Status: `Proposed` → `Accepted` → (`Superseded`).
2. No phase starts before the previous phase's exit gate is met (see roadmap).
3. All images are built `linux/arm64` (primary) + `linux/amd64` (dev).
4. No data, model weights or plaintext secrets in git.
