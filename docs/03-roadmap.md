# 03 — Roadmap, Work Packages & Gates

## Planning basis (updated 2026-10-23)
- **Spark delivery (D):** the DGX Spark is **ordered**; D is now expected **before** the earlier basis of 2026-11-15, no guarantee. All Spark work is scheduled relative to **D**, not to calendar dates. The delivery window, prices and retailer are kept locally (`.local.ref/inventory.md`, `.local.ref/site.md`). With D earlier, P3n (WP3n.4 physical, WP3n.5 workstation backup) has to be done before D, as P6 depends on it.
- **Procurement (2026-10-05, superseded by the order above):** the DGX Spark was out of stock; the fallback was an OEM system with the same GB10 chip and 128 GB (plan, ADRs and NFRs unchanged).
- **Interim host:** Windows 11 desktop (x64), WSL2, **NVIDIA RTX 2060** (Turing, CUDA-capable, small VRAM). Too weak for real model serving or performance numbers; good enough for code, configuration, data work, small GPU tests and plumbing. Turing has no FP8/FP4, so no Spark performance can be inferred from it.
- **Principle:** the critical path to a useful system is mostly **not compute**. Everything that doesn't need the Spark's GPU or 128 GB is done before D, so cutover is a deployment, not a project.

## Two tracks

| Track | Starts | Contains | Blocked by Spark? |
|---|---|---|---|
| **A — Build now** | 2026-10-05 | P0–P2, P3n network, P3a platform-lite, P4a data plane (CPU, small universe), **P4b** first research results, **P4c** my portfolio, **P4d** the owner's web interface, **P5a** intelligence-plane code against a tiny CPU model | No |
| **B — On arrival** | D | P6 cutover, **P5b** model serving + tuning + evals, P7 hardening | Yes |

```mermaid
gantt
  dateFormat YYYY-MM-DD
  axisFormat %d %b
  section Track A (desktop)
  P0+P1 close ADRs & questions   :a1, 2026-10-05, 12d
  P2 Scaffold, CI, agent setup   :a2, after a1, 14d
  P3n Network & hardware procurement :a3, 2026-10-12, 35d
  P3a Platform-lite              :a4, after a2, 10d
  P4a Data plane (CPU)           :a5, after a4, 21d
  P5a MCP, verifier, agent host (stub model) :a6, after a4, 28d
  section Track B (D = Spark arrival, earliest 16 Nov)
  D (earliest)                   :milestone, m1, 2026-11-16, 0d
  P6 Provision + cutover (D..D+5) :b1, 2026-11-16, 5d
  P5b Serving, tuning, evals (D+1w..D+5w) :b2, after b1, 28d
  P7 Hardening                   :b3, after b2, 10d
```
*Track B bars are drawn at the earliest D. If D slips, Track B shifts as a block and Track A packages extend (see §Slip policy).*

## Interim desktop resource budget (WSL2)
Desktop (confirmed 2026-10-03; full specs in `.local.ref/site.md`): 8 cores, **64 GB RAM**, NVMe + HDD + USB SSD, RTX 2060 (6 GB), 1 GbE, Windows 11.
`%USERPROFILE%\.wslconfig`: `memory=32GB`, `processors=6` (leaves 32 GB and 2 cores for Windows, VS Code and the browser).

| Component | RAM | Notes |
|---|---:|---|
| Postgres 18 + pgvector | 4 GB | `shared_buffers=1GB`; dev-universe embeddings fit in memory |
| ClickHouse | 6 GB | dev universe widened to ~100 issuers × 10 years |
| Keycloak | 1 GB | dev mode |
| Aspire dashboard + .NET services | 2 GB | |
| `grafana/otel-lgtm` all-in-one | 3 GB | can now run on the desktop (ADR-0011) |
| Small model via Ollama on the RTX 2060 (**6 GB VRAM** → ≤ 4B parameters, 4-bit, e.g. `qwen3:4b`/`qwen3:1.7b`) | 2 GB RAM + ~3 GB VRAM | **Plumbing only** — never quality evals |
| Small embedding model on the RTX 2060 (0.6B class) | VRAM | Dev universe only |
| Headroom (builds, tests, Testcontainers) | ~14 GB | |
| **Total** | **32 GB** | |

Storage layout (desktop, decided 2026-10-03):

| Drive | Type | Holds | Why |
|---|---|---|---|
| **C:** | Internal NVMe | Docker Desktop disk (virtual disk limit 64 GB), Ubuntu WSL2 distro (VHD, not sparse: WSL refuses sparse VHDs; compacted by hand, dev-setup runbook) | Databases and builds need the fastest disk |
| **E:** | USB SSD, 1 TB | Ollama models (`OLLAMA_MODELS`), NuGet/uv caches (`NUGET_PACKAGES`, `UV_CACHE_DIR`), raw SEC downloads, Parquet/dev datasets | Fast enough for bulk data, keeps C: free |
| **D:** | Internal HDD, 2 TB | restic backup target (restore drill until the NAS exists), cold archives | Backups must sit on a different physical disk than the data |
| F: | USB drive | not used | — |

USB SSD rules: NTFS (not exFAT: no journal), fixed drive letter `E:`, USB selective suspend off, never unplug while WSL/Docker run. Weekly `just clean` (Docker prune).
Not run on the desktop: vLLM, embeddings at full scale, arm64 image builds (CI builds them on GitHub-hosted native arm64 runners, ADR-0005 amendment).
Runs on the desktop GPU (WSL2 GPU passthrough verified 2026-10-22, also from containers; RAPIDS support for Turing still to verify): Polars GPU engine for the first CPU/GPU parity test (ADR-0014), small embedding model, Ollama on GPU.
GPU rule (6 GB VRAM): **one GPU job at a time** — the test LLM, the embedding model and the Polars GPU parity test do not run together; Ollama unloads idle models (`OLLAMA_KEEP_ALIVE=5m`).
Risk: a Windows update can change WSL2 or GPU-driver behaviour → pin the NVIDIA driver version once it works, and note the build in the P2 runbook.

## Phases

### P0+P1 — Define & Architect *(05–16 Oct)*
- Accept/adjust ADR-0006…0014 and 0017; answer Q1–Q4; WP1.4 model shortlist + benchmark protocol written (executed at D).
- **Gate G1:** all P0 ADRs `Accepted`; open questions answered or explicitly deferred.

### P2 — Scaffold *(≈ 17 – 30 Oct)*
- WP2.1 Monorepo skeleton (`src/`, `deploy/`, `tests/`), `.gitattributes` (LF), `.editorconfig`, `justfile`
- WP2.2 .NET 10 solution: Aspire AppHost, ServiceDefaults, Directory.Packages.props (central package mgmt)
- WP2.3 Python workspace: `uv` workspace, `ruff`, `mypy --strict`, `pytest`
- WP2.4 Devcontainer (Ubuntu 24.04) matching DGX OS userland
- WP2.5 GitHub repo (public, ADR-0004), `main` ruleset (id in `.local.ref/site.md`), CI on GitHub-hosted runners incl. native arm64 (`ubuntu-24.04-arm`), fork-PR approval, secret scanning + push protection, Grype (the image scan job came later, with #31: ADR-0005 amendment 3), gitleaks, Dependabot (images since #46), SHA-pinned actions
- WP2.6 Dev agent setup ([agent-system.md](ai/agent-system.md) §4, ADR-0016 amendment 1): **waits for Norma**, the shared Claude Code core, instead of copying Decisya `.claude/`. When a Norma version covers AetherSpark's needs: lock it (`core.lock.json`, tag signature checked by the owner); add the project layer (`project.json`, `boundaries.json`, CLAUDE.md, domain skills, implementer agents) and AetherSpark's additions as a Python pack or overlay (`data_guard.py`, budgets, identity-tied approvals, full audit log + deny → freeze + no-interpreter lint, ADR-0019); first issue through its own pipeline. The git-ignored `usage.local/` folder starts here (exchange G-003): Claude Code development usage only, never runtime usage, and never in git. The workstation backup (ADR-0013 amendment 5) must cover it from the first record, and the usage-capture copy job (amendment 6; since 2026-11-04 the home infrastructure project's, G-007) adds it to its folder list. The status-tracking pack is opt-in; delivery reports go through the exchange (G-002). Until then: the three interim read-only agents only.
- **Gate G2:** `just ci` green locally and in GitHub Actions; CI builds amd64 + arm64.
- **Gate G2b** (when WP2.6 lands): `lint.py` + `roster.py --check` green; core-lock test green; hook denial tests prove lanes and data guard.

### P3n — Network & hardware readiness *(12 Oct – before D)*
- WP3n.1 Router: firmware update (VLAN support), three networks (Home / AetherSpark VLAN 20 / Guest-IoT VLAN 30), firewall rules, local DNS zone `home.arpa` on the router — [runbooks/network-setup.md](runbooks/network-setup.md) (ADR-0012)
- WP3n.2 NAS ready (ADR-0013): `aetherspark-backup` on the dedicated SSD volume, rest-server container (append-only), NAS port 2 → router LAN port on VLAN 20, NAS firewall; buy two 2 TB external USB HDDs (rotating offline + off-site copy) and a UPS sized for Spark + router + NAS. **No 10 GbE switch in v1.**
- WP3n.3 Egress control ([design](architecture/egress.md), ADR-0012 amendment 2026-10-23): runtime and ops proxies, named flows, Compose policy lint; layers 1–2 built and tested on the desktop, all three layers in CI on amd64 + arm64; the same files are applied on the Spark in WP6.2
- WP3n.4 Physical: free router LAN port and cable run to the Spark location, power, ventilation
- WP3n.5 (owner-run, outside AetherSpark's gates) Workstation backup target (ADR-0013 amendment 5); precondition of WP2.6 and WP6.6
- **Gate G3n:** the "Done when" checklists of the network and NAS runbooks are complete (incl. first backup + restore test); the egress tests pass per environment as listed in the [design](architecture/egress.md): the desktop set on the desktop, the CI set (incl. the break-it test M1) in CI on amd64 and arm64 (WP3n.3). Outbound traffic from the AetherSpark network is allowed at router level by design (ADR-0012); the allowlist is enforced on the host.

### P3a — Platform-lite *(≈ 31 Oct – 10 Nov)*
- ADR-0009 amendment 1 (2026-10-11): `AetherSpark.Identity` consumes the shared identity kit Ostium (JWT validation, back-channel trust, Keycloak test fixture, realm guard) instead of writing its own; agent service accounts come from Ostium for P5a. Precondition: Ostium marks the needed blocks ready for AetherSpark; otherwise the phase waits and no local copy is written. Service accounts must be ready before WP5a.2.
- ADR-0009 amendment 3 (2026-10-31): the Keycloak pin waits for Ostium's first baseline notice and for #31 (image scan job and exception rule); Gate G3's OIDC login depends on both. The rest of WP3.1 does not wait.
- **Order (2026-11-04, [compose-base.md](architecture/compose-base.md)):** WP3.3 (secrets) first, then WP3.1; Redis (ADR-0007, optional) and the data Postgres with pgvector join with their first users (P5a and P4a); no WP3.1 acceptance criterion depends on them.
- WP3.1 Compose base (hand-written infrastructure file; Keycloak with its own Postgres `postgres-auth`, reached only through Traefik; a test relying party behind forward-auth for Gate G3): Traefik (TLS, step-ca), Keycloak (pinned by the index digest in Ostium's latest baseline notice, after AetherSpark's own Grype scan on arm64 and amd64; ADR-0009 amendment 3), Postgres 18 + pgvector, Redis
- WP3.2 Observability: Aspire dashboard (dev); LGTM compose profile defined, not run on PC. *Note 2026-12-10:* the LGTM stack and its collector are not built yet; until they are, a health check on the Spark posts its alerts to ntfy ([cutover design](architecture/cutover.md), stage 2). *Note 2027-01-01:* the runtime proxy's upload-volume alert (egress.md) is not built either, only the bytes are logged; it comes with this work package's log alerting, for both runtime clients
- WP3.3 Secrets (ADR-0010): manifest, `just secrets generate`, age-encrypted dev store, tmpfs Docker secrets in `just up`, offline recovery key created
- WP3.4 Backup: restic job + restore drill against a dev volume, target = NAS
- WP3.5 Private packages (ADR-0009 amendments 1–2): `nuget.config` source mapping (`Ostium.*` → private feed only); lock files with locked-mode restore; Actions access granted per package; a read-only, expiring local token in the OS credential store; the local folder feed of pinned `Ostium.*` packages included in the WP3.4 backup; the first `Ostium.*` pin merged with the owner's signed-checksums check recorded in the PR
- **Gate G3 timing (2026-11-04):** its OIDC login needs Ostium's Keycloak re-baseline notice (O-031: planned 2026-11-09, target 2026-11-13), AetherSpark's own image scan of that digest on amd64 and arm64, and the owner's exceptions for its High and Critical findings (ADR-0005 amendment 3). So G3 completes after P3a's planned end (about 10 Nov), at the earliest in the week after the notice; the rest of P3a does not wait.
- **Gate G3:** `just up` from clean WSL2 works; restore drill passes; OIDC login to one sample service; locked-mode restore green in CI and from the local folder feed alone; `just egress-test` and the egress lints green with Traefik, Keycloak and restic in the stack.
- **Gate G3: met on 2026-11-19.** `just up` from clean WSL2 and the restore drill (the owner's drill from the NAS in a fresh distribution on 2026-11-17, [restore-drill.md](runbooks/restore-drill.md), Record); the OIDC login (C8, by hand on 2026-11-09); locked-mode restore in CI and from the local folder feed alone (WP3.5, `just local-feed-proof` in CI, the owner's `local-check` on 2026-11-12); the egress suite and lints with Traefik, Keycloak and restic in the stack (C6 at the end of every stack test: in CI under the host rules, and the owner's desktop run of 2026-11-19, `stack-test: 0 failed`). That desktop run was the first since the backup job; its four rounds found gaps CI cannot see (Docker Desktop keeps a secret file as it was when the container was created; a terminal under `timeout`; the desktop's stand-in container; a certificate expiring between `just up`'s bootstrap and its renewer), fixed in #109.

### P4a — Data plane, CPU *(started 2026-11-19 after Gate G3; ≈ 19 Nov – 23 Dec; planned 10 Nov – 1 Dec)*
Design: [data-plane.md](architecture/data-plane.md) (owner's decisions of 2026-11-19).
- WP4.1 Schema: ClickHouse bitemporal fact table (`period_end` = valid time, `known_at` = SEC acceptance time, ADR-0007), Postgres reference data and lineage. Membership is a view over the stored floats (data-plane.md, 4c). *Open item (2026-12-03):* linking a successor's CIK to its predecessor's, so a series runs across a holding-company change (Google Inc. → Alphabet); not in P4a.
- WP4.2 EDGAR ingester (.NET Wolverine: SEC fair-access rate limit, declared User-Agent, retry/backoff, idempotent by accession no.); it hands each filing to the pipeline as a `job_runs` row (ADR-0002 amendment 2)
- WP4.3 XBRL normalizer (Python/Polars, CPU; Arelle offline with downloaded taxonomies): concept mapping, unit scaling, sign conventions, context dedup. *As built (2026-12-13):* concepts are stored as reported with canonical names, duplicates follow XBRL's rule (data-plane.md 5a), the rules are SQL (5b), and the concept mapping is WP4b.2's; P4a has no Polars step yet
- WP4.4 Validation & anomaly quarantine (NFR-DQ-04); golden-file set (≥ 30 tricky filings); G5v on every data-pipeline PR and Gate G4 checked by the owner until the quant-validator agent comes with WP2.6
- WP4.5 Chunking + metadata for filings/footnotes. *Changed 2026-11-19:* no embeddings in P4a; embedding and the recall test (`halfvec(512)` vs full size, ADR-0007 change 1) come when LiteLLM exists (P5a, on the Spark in P5b)
- **Dev universe:** ~100 deliberately hard companies × 10 years (ADR-0020); the full universe (numbers tier + text tier) is ingested on the Spark in WP5b.2
- **Gate G4:** golden tests green; point-in-time test proves no look-ahead; CPU baseline recorded as a regression baseline (on the Spark, data-plane.md 5c; not an NFR-PERF-05 measurement, which WP5b.2 makes). The owner's checklist and the Spark's session for it: [gate-g4.md](runbooks/gate-g4.md) (2026-12-14).
- **Gate G4: met on 2026-12-16.** The golden tests (D7: 36 cases from 35 real filings, each giving exactly its hand-checked rows) are green in CI on amd64 and arm64, on the desktop and on the Spark; the point-in-time test (D1: 34 golden filings in the stack, each asked at 70 moments) and the run-twice test (D2) pass in the stack test on both architectures; the flagged rules count the same on the desktop and the Spark, and the consistency check passes on both; the CPU baseline (D11) is recorded from the Spark: the full reload of 2026-12-12 (about 1,500 facts a second) and the golden check (24.3 s); the owner's G5v sample matched 35 of 35. Record: gate-g4.md and data-plane.md (5c2b-2). P4a goes on with the filing text chunks (WP4.5) and the backup's extension to the data stores.

### P4b — First research results *(added 2026-12-12, the owner; dates planned at its start)*
Why: the goal is investment decisions ([00-vision.md](00-vision.md), Goal), and so far nothing answers an investment question. P4b turns the stored facts into results a person can check, before any model is involved. *(2026-12-26: WP4b.5 adds the Spark's model to WP4b.1's figures, explaining only; the results themselves stay model-free queries.)* Each result later becomes a tool the advisor calls: WP5a.1's `fundamentals` query catalogue starts from P4b's queries. The order follows an external review of 2026-12-12, with the owner's adjustments.
- WP4b.1 **Sourced company brief** (UC-07, smallest first): one company, one as-of date, a few core figures (revenue, operating income, cash, debt) read through `research.facts_as_of`. *Done when:* every figure carries its unit, period, filing (accession number) and `known_at`; the brief for an earlier date shows no later restatement; until Gate G4 it is labelled "data not yet validated". It may start before G4: it tests the source trail and the point-in-time view end to end. *Design (2026-12-17, the owner's decisions "as recommended"):* [research-brief.md](architecture/research-brief.md): `just brief <CIK or ticker> [date]` and one committed query; the last two fiscal years and the latest balance-sheet date; a short fixed list of items per figure ("debt" is long-term debt), "not reported" otherwise; tested with the golden filings and made-up ones. Started after Gate G4, so no "data not yet validated" label. *Planned:* the build by 2026-12-23; WP4b.2–4 are dated when WP4b.1 is done.
- WP4b.2 **Standard items and a small screener** (UC-03): the house mapping (reported concepts → a short, documented list of standard items, as a mapping table and view, [data-plane.md](architecture/data-plane.md) section 4; moved here from WP4.3 on 2026-12-13) applied across the dev universe; a few measures over several years (revenue growth, operating margin, debt to equity). The first Polars step, if the mapping needs one, brings ADR-0014's first parity run (D12). *Done when:* missing values show as missing, anomalies (kept out in `pipeline.anomalies`, flagged in `research.anomalies_as_of`) are shown beside the result, and every result traces to its filing. The mapping sets its size: companies report the same item under different concepts. *First part built (2026-12-27, the owner's re-prioritization of that day: the solution first):* [screener.md](architecture/screener.md), `just screen [criteria]`: seven standard figures for the last three fiscal years of every loaded company, on the brief's rules and fixed item lists, with revenue growth, operating and net margin and debt to equity, filtered and sorted by the owner's criteria into a report page and a CSV, every figure linked to its filing; missing values show as missing. *Flags beside the result built (2026-12-28, the owner's choice "as recommended"):* each figure the report uses shows its flags from `research.anomalies_as_of` as known at the same moment, through the brief's flags query, for the companies that pass (screener.md, decision 10). *Membership on the date built (2026-12-28, the owner's choice "as recommended"):* each company's membership of the universe as known at the moment, from `research.membership_as_of`, shown with its float and filing, a criterion only with `members=only` (decision 11). *The house mapping built (2026-12-29, the owner's approval "as recommended"):* one view of reported items → standard items, `research.standard_items` (migration 0006), read by the screener and the brief, by item for every company and never a sum, each item's note shown beside its value; fiscal years also from net income, so banks, insurers and REITs appear; three first new rows (a bank's revenue net of interest expense, revenue including taxes collected, long-term debt with finance leases); `just screen gaps=only` counts what it still misses, by item name only (decisions 12 and 13). No Polars step was needed, so ADR-0014's first parity run (D12) is not brought forward. *Version 0007 (2026-12-29, from the owner's first count, "as recommended"):* a partnership's capital as its equity; no operating-income row (only income before tax and its parts were stated); the gaps' list leaves out what only looks like debt, so long-term debt's rows come from the next count. *Version 0008 (2026-12-29, from the second count, "as recommended"):* three marked debt balances (before discounts and issuance costs; with short-term debt; with short-term debt and finance leases), and the gaps' list leaves out what is never the debt's balance. Still open here: the mapping's next rows, from the owner's counts.
- WP4b.3 **Prices and relative valuation** (UC-08, Q4's price source): the proof of concept on the free tier; the provider-neutral price schema keyed by CIK, with corporate actions; ratios such as P/E and price to sales against the company's own history and its peers, point in time. *Done when:* prices, corporate actions and filing times line up, delisted companies included. The paid tier is bought only after the proof of concept (Q4). *Design (2026-12-30, accepted the same day with the owner's decisions 1–9, "as recommended", after architect and security reviews):* [prices.md](architecture/prices.md): Sharadar's own API and its free sample (the Dow 30, five years, a published key) for the proof of concept; prices as traded with the actions, adjusted here; a ClickHouse database `prices` that is never backed up, so the licence's deletion rule can be kept; market value from the cover page's share count, P/E and P/S against ten years of month-ends and the same-industry peers, in the brief, the screener and the advisor. *Planned:* the design by about 2027-01-05, the build in the first half of January 2027. *PR 2 built (2026-12-30):* the price store (its own migrations and log, never backed up), its queue in the data Postgres, the loader with its checks, and `just prices purge` (prices.md, As built). *PR 3, first part, built (2026-12-31):* the price job and `just prices fetch`, full or increment by what the store holds, by date windows; the per-client proxy lists next, then the owner's observe run. *PR 3, second part, built (2027-01-01):* one runtime-proxy list per client by its fixed address, the price job's empty until the observe run; the price job HTTPS-only and always through the proxy; then the owner's observe run, in two steps (prices.md, As built). *PR 4a built (2027-01-02):* market value, P/E and P/S as known at a moment, with every source and every reason a value is not computed, in the brief; the history and peers (4b) and the screener and advisor (4c) next (prices.md, As built).
- WP4b.4 **Company events from 8-K filings** (UC-09): the ingester also fetches 8-Ks (the same SEC hosts; the runtime proxy's list does not change), with their item codes and acceptance time; their text is chunked as in WP4.5. *Done when:* each event is dated by its `known_at` and linked to its filing.
- WP4b.5 **The advisor's first slice** *(added 2026-12-26, the owner's decisions A–C: put the Spark's model to work on the stored figures now, beside cutover stage 2, instead of after P5a)*: on the Spark, the owner names a company and a date and asks questions about the brief's figures; the chat's model answers from them only. The model gets no tools and every session is started and attended by the owner, so cutover decision 14's reason (refused actions must reach the owner) does not reach it (the dated note under that decision); the program computes every derived value, and every number of an answer is checked against the figures its sentence names before it is shown, a stand-in until WP5a.3's verifier. Design: [advisor-slice.md](architecture/advisor-slice.md); ADR-0006 note 3. *Done when:* every number shown passes the check, each figure carries its filing, and the owner's question set on the Spark is recorded against a bar set before its first run (counts only). *Planned:* the design by 2026-12-30, the build in the first half of January 2027, in use in late January after the brief's first real run. WP4b.2 follows right after it (decision C): each standard item it adds reaches the advisor by the same path. *(2026-12-29, the owner's approval "as recommended": the brief and so the advisor take all seven of the screener's figures, with net margin and long-term debt to equity by the screener's rules; the number check binds a ratio; the question set has 20 questions, its bar set before the first run.)*
- **Later, not in P4b:** an intrinsic valuation model with scenarios (assumptions visible and changeable, sensitivity shown, a range rather than one number; after P5a); general news (a decision of its own: licence, outbound hosts, untrusted text). **Not in v1:** analyst opinions and social-media sentiment ([00-vision.md](00-vision.md), Data sources).
- No gate of its own: the owner checks each work package's *Done when*, and G5v applies to every data-pipeline PR as in P4a.

### P4c — My portfolio *(added 2026-12-27, the owner; dates planned at its start)*
Why: P4b answers "is this a good company?". The goal ([00-vision.md](00-vision.md), Goal) is the owner's own decisions, and those also depend on what is already held. P4c sets the holdings beside the research (UC-10). It advises; it never trades.

**Order:** after WP4b.3 (prices). WP4c.1 and WP4c.2 do not need prices (values are entered by hand, each with its date), so they can move forward if WP4b.3 slips.

**Rules for the whole phase**
- **Private data, unlike the public filings:** real holdings, targets, memos and reports never enter git, CI, logs, the exchange or a cloud prompt (ADR-0004, ADR-0015). Development and tests use made-up portfolios; the development agent never runs the commands on real data or reads their output.
- **The program computes, the model explains:** every figure comes from tested code, in decimal.
- **Entered by the owner:** no broker connection, no account credentials or numbers, no new outbound host.
- **Every comparison names its yardstick:** a figure is within or outside a named target, never "good" or "bad"; without one it says "no target set".

**Work packages**
- WP4c.0 **Design and privacy decisions:** where the data lives, encryption at rest, a backup with its own key, deletion, the agent's deny rules; amendments to ADR-0013 and ADR-0015 and a new threat in the [threat model](02-threat-model.md). Architect and security reviews (a new kind of data, so not the screener's lighter process). *Done when:* accepted by the owner, before any real holding is entered.
- WP4c.1 **Holdings file and checks:** one local file (security, quantity, cost, value, currency, value date) and dated exchange rates. Seven checks run before any calculation: dates, implausible values, sums, reconciliation with the stated total, missing fields, stale values, duplicates. *Done when:* each check catches its planted error, and an error that would falsify a result blocks it.
- WP4c.2 **Allocation against target:** the owner's target weights and tolerance bands; actual weight, drift and concentration in one base currency, as a local report. Holdings with no SEC figures count by value and are marked "no company figures". *Done when:* made-up portfolios give exactly their hand-worked results.
- WP4c.3 **Holdings beside the research:** for each held company that files with the SEC, its brief and screener figures (WP4b.1, WP4b.2) and its valuation ratios (WP4b.3), each with its source. *Done when:* every figure traces to its filing or price, and a holding without data shows as missing.
- WP4c.4 **Decision memo:** a local, dated record of the trigger, the figures as known that day, the reasons, costs, risks, alternatives and what would change the decision. The program fills in the figures; reasons are the owner's, and empty ones stay marked "owner to complete". *Done when:* a past memo still shows what was known on its date.
- WP4c.5 **The advisor explains the portfolio:** the local model answers from the tables of WP4c.2 and WP4c.3, under WP4b.5's rules (no tools, the owner present, every number checked). *Done when:* a question set on made-up portfolios meets a bar set before its first run.
- **Not in P4c:** orders or trading, broker connections, tax calculation, and personal finance (budget, pensions, retirement, property). Personal finance would be a separate project with its own data and backups, using the local model through the gateway (WP5b.2).
- No gate of its own: the owner checks each work package's *Done when*.

### P4d — The owner's web interface *(added 2026-12-30, proposed; dates planned at its start)*
Why: the results of P4b and the portfolio of P4c reach the owner in a terminal or as a page file, one question at a time. The goal ([00-vision.md](00-vision.md), Goal) needs one place to look across companies, years and holdings, and to enter holdings and targets. The owner signs in as a person, with a passkey; service accounts stay for programs (ADR-0009). Outline and the owner's choices: [web-interface.md](architecture/web-interface.md).

**Order:** the design after WP4b.3 and beside WP4c.0; WP4d.3 only after WP4c.0 is accepted, before real holdings are entered.

**Rules for the whole phase**
- **The owner's only:** pages with research values, prices or holdings are the owner's, as the brief's output is (ADR-0015); the development agent never opens one with real data; development and tests use made-up data.
- **The same numbers as the terminal:** a page shows exactly what the brief, the screener and the valuation compute for the same company and date, each figure with its source.
- **Inside the home only:** no page is reachable from the internet; on the desktop only from the machine itself, on the Spark from the home network as the home infrastructure allows; no route out.
- **Every page signed in** (NFR-SEC-02), with the realm's second factor.

**Work packages**
- WP4d.0 **Design and decisions:** the owner's choices in the outline (our own .NET application or a dashboard tool, pages made on the server, the sign-in through `Ostium.Bff` or the existing gate, where it runs, the advisor in a page, the first slice); one source for each number; ADR-0009 amendment 4, a note in ADR-0015, the threat model. Architect and security reviews (a new way into private data). *Done when:* accepted by the owner.
- WP4d.1 **The first pages:** the brief and the screener, read-only, desktop first. *Done when:* for every made-up case the page's figures equal the terminal's, with their filings and flags; every page refuses a request without a session.
- WP4d.2 **Valuation and history:** the valuation ratios and their history as charts (after WP4b.3's PR 4b, the history). *Done when:* each chart's values trace to their prices and filings, and nothing in it is later than its date.
- WP4d.3 **The portfolio:** holdings and targets entered and checked in pages (WP4c.1's checks), allocation and decision memos (after WP4c.0 is accepted). *Done when:* made-up portfolios entered through the pages give WP4c.2's hand-worked results, and a planted error is refused.
- WP4d.4 **The advisor in a page** (a decision of its own: it reverses "no chat page in AetherSpark" of 2026-11-08): on the Spark, under WP4b.5's rules. *Done when:* the question set meets its bar through the page, as in the terminal.
- **Not in P4d:** operations dashboards (Grafana, ADR-0011); a phone app; a second user; orders or trading.
- No gate of its own: the owner checks each work package's *Done when*.

### P5a — Intelligence plane, build against stub *(≈ 10 Nov – 8 Dec, desktop)* — **moved forward**
Deterministic parts don't need a real model:
- WP5a.1 MCP servers (.NET, streamable HTTP): `filings`, `fundamentals`, `vector-search` (pgvector, test embeddings), `repo` (no `fetch`, ADR-0008); `fundamentals` as a fixed query-template catalogue (starting from P4b's queries); contracts, pagination, size caps; Keycloak scope authZ + negative tests; token validation with `Ostium.Authentication.Jwt` (fail-closed audience per server); protected-resource metadata and `WWW-Authenticate` from `AetherSpark.Identity`
- WP5a.2 `policy/agents.yaml` + policy lint; agent host skeleton (Microsoft.Extensions.AI → LiteLLM → Ollama tiny model); Wolverine run records; budgets; agent tokens via `Ostium.ServiceAccounts`; one optional audience client scope per MCP server; realm guard case: each agent client's audience scopes = its MCP servers in `policy/agents.yaml` *(2026-12-29: `Ostium.ServiceAccounts` 0.8.0 is pinned and checked early in the stack test against our Keycloak, with two test clients and two audiences, `tests/dotnet/AetherSpark.ServiceAccounts.Check`, exchange O-060. The agent host still takes it in this package.)*
- WP5a.3 Claims verifier (deterministic) + its tests; quarantined-reader schema validation. *(2026-12-26: it starts from the advisor slice's number check and its cases, WP4b.5, and replaces it, keeping the binding of each number to its fact through `fact_hash`.)*
- WP5a.5 Agent oversight (ADR-0019): `agent-audit` stream, deny → stop run, honeytokens, `just agents-off` kill switch + test
- WP5a.4 Eval harness + golden question set + injection set written (scored at D)
- WP5a.6 *(added 2026-11-19, from P4a's WP4.5)* Embed worker: reads finished chunks from Postgres, embeds them through LiteLLM (small model on the RTX 2060 in dev), the only data-plane service on `llm`; it never parses filings ([data-plane.md](architecture/data-plane.md) decision 5); prepares the `halfvec(512)` recall test that runs on the Spark in P5b. *Dates of P5a to be re-planned with its start (it was drawn 10 Nov – 8 Dec).*
- **Gate G5a:** end-to-end run completes with the tiny model (answer quality ignored); verifier BLOCKs a seeded wrong claim; scope tests deny cross-lane calls; a token issued for one MCP server is rejected by every other; `just egress-test` and the egress lints green with MCP servers, LiteLLM and Ollama in the stack.

### P6 — Spark provisioning & cutover *(D … D+5 days)*
- *Changed 2026-12-04 (the owner):* in two stages ([cutover design](architecture/cutover.md)). **Stage 1**, the stack on the Spark next to the desktop's, which stays the system of record: WP6.4 and WP6.5, **run 2026-12-05** (planned 2026-12-19/20). **Stage 2**, WP6.6 and Gate G6: session 2027-01-16/17, reserve 2027-01-23/24 (the owner, 2026-12-10). The data was loaded fresh on the Spark after 4c2, not copied (2026-12-08 to 12-10).
- WP6.1 First boot on the AetherSpark network (it needs internet; telemetry consent declined), firmware/DGX OS updates, disk layout, Docker + NVIDIA container toolkit check; record the unknowns listed in the [host design](architecture/spark-host.md)
- WP6.2 Ansible host role, run locally on the Spark ([design](architecture/spark-host.md), ADR-0012 amendments 2026-10-23 and 2026-10-26): admin account and SSH with a hardware key, host `INPUT` and `OUTPUT` default-deny failing closed, `deploy/host/` (`DOCKER-USER` rules), Docker daemon and fwupd proxy settings, resolver limited to `home.arpa`, apt sources on HTTPS, NVIDIA and Ubuntu phone-home units off, radios off, node-exporter and host OTel collector, UPS client, the host age key; drift assertions in check mode; console runbook rehearsed; tests S1–S12 and E12, E14 (host), E17, E18
- WP6.3 *Folded into WP6.1:* the Spark joins the AetherSpark network at first boot (network prepared by the home infrastructure)
- WP6.4 Build prod images on the Spark from the release tag (native arm64, ADR-0004) in an owner-started session, with the feed token passed as a build secret (ADR-0009 amendment 1, ADR-0012); confirm every pinned `Ostium.*` block has passed linux-arm64 tests; deploy (a root-owned systemd unit runs `up.sh`, the desktop's `just up`), restore volumes; re-run the CPU/GPU parity test on Blackwell
- WP6.5 Apply memory budget (container limits, `--gpu-memory-utilization`)
- WP6.6 Backup target cutover (ADR-0013 Amendment 2): Spark repository + credentials; confirm the desktop's local-only data is in the workstation backup (Amendment 5) **before** removing the desktop-phase binding; remove the desktop-phase binding, restrict the backup port to the Spark, **TLS with an internal-CA certificate** (NFR-SEC-05), alert webhook to ntfy
- **Gate G6:** NFR-OPS-01/03/05 verified on Spark; the egress tests listed for the Spark in the [design](architecture/egress.md) pass there, incl. the 24 h router capture (P1). *Changed 2026-12-10 (proposed with cutover stage 2):* NFR-OPS-05's load test moves to P7 (it needs inference load, [cutover design](architecture/cutover.md)); NFR-OPS-03 is the stack's restore drill on the Spark plus the console rehearsal of the host; G6 closes when P1 passes.

### P5b — Serving, tuning, evals *(D+1 week … D+5 weeks)*
- WP5b.1 Execute WP1.4 benchmark (vLLM vs SGLang; model shortlist incl. GLM-4.7-Flash and QwQ-32B baseline; scenarios: single resident, two models resident, swap batch — c4.md); fix ADR-0006 to Accepted. *Added 2026-12-15:* Qwen4-35B-A3B joins the shortlist under c4.md's conditions (the publisher's own FP8 weights, a numbered and scanned vLLM release, the 70 GB budget), and the benchmark's **first gate is accuracy on our own filings**: questions built from the golden set (`tests/golden/`, the hand-checked rows of P4a's 5c), each with a known answer, asking for a figure with its unit, period and filing, and expecting "not found" where the filing states none. A model below the gate's threshold (wrong figures and figures the filing does not state count against it; the threshold is set with the question set's design) does not go on to the speed scenarios, however fast it is; the speed targets (NFR-PERF-01/02) only have to be met. The question set's design comes before the benchmark; WP5b.3 later extends it with injection and look-ahead cases. *Added 2026-12-18:* its first part is the owner's terminal chat with Qwen3-30B-A3B over SSH, the trial's serving on NVIDIA's `26.11-py3` ([llm-chat.md](architecture/llm-chat.md)); the benchmark later runs on the same serving
- WP5b.2 LiteLLM aliases → real models; embed + rerank at scale; full-universe ingest
- WP5b.3 Run golden + injection + look-ahead evals; tune prompts/schemas; set thresholds
- **Gate G5:** UC-02/04/05/06 pass eval thresholds with WAN egress blocked (NFR-SEC-01).

### P7 — Hardening *(after G5, ≈ 2 weeks)*
- Load test (NFR-OPS-05), endpoint auth scan, restore drill, runbooks complete, ops calendar.
- **Gate G7:** all NFRs verified → v1.0.

## Slip policy
| If D is… | Then |
|---|---|
| 16 Nov – 30 Nov | Plan as drawn. P4a/P5a finish in parallel with P6. |
| December | Track A continues: widen golden set and injection set, harden MCP authZ tests, more P3n testing. No new scope. |
| After 31 Dec | Re-plan at a checkpoint; consider pulling forward runbooks and the cutover rehearsal (restore the full stack on a clean WSL2 instance as a dress rehearsal). |
Rule: no Track B work is simulated on the desktop beyond plumbing; no performance numbers are taken from the desktop.

## Running cost estimate — PROD (monthly, recurring)
As of 2026-10-03. One-time hardware (Spark, NAS, switch, UPS, disks) not included.

| Item | Lean | Typical | Upper |
|---|---:|---:|---:|
| Price data — Sharadar | Prices full history, annual: USD 299/yr ≈ **USD 25** | same ≈ **USD 25** | Bundle full history, monthly: **USD 69** |
| Spark electricity (35 W idle / 160 W load, measured by Tom's Hardware) | 4 h load/day ≈ 41 kWh ≈ CHF 12 | 12 h load/day ≈ 71 kWh ≈ CHF 21 | 24/7 load ≈ 117 kWh ≈ CHF 34 |
| NAS — already running today for home use (no extra cost) | 0 | 0 | 0 |
| Software (all open source), GitHub public repo + GitHub-hosted CI, ntfy | 0 | 0 | 0 |
| Claude subscription (dev agents) | already paid — not incremental | | |
| **Total** | **≈ USD 25 + CHF 12** | **≈ USD 25 + CHF 21** | **≈ USD 69 + CHF 34** |

Assumptions: electricity ≈ CHF 0.29/kWh (local utility tariff 2026, derived from published savings; verify against the actual bill — details in `.local.ops/site.md`); router and NAS already run 24/7 for home use, so they add no extra cost; no extra switch or firewall (ADR-0012); the 10-year Sharadar tier is **not** enough (FY2011+ needs data from 2010).

## Future initiatives (outside this roadmap)
| Initiative | Idea | Earliest start | Precondition |
|---|---|---|---|
| **Shared identity kit "Ostium"** (Keycloak + BFF) | Private repo with reusable packages, starting from Decisya's identity code (moved, not copied; Decisya switches to the packages): realm-as-code + guard tests, Testcontainers Keycloak fixture, JWT validation (ServiceDefaults extension), client-credentials token handling, BFF (cookie session, Redis ticket store, YARP forwarding, antiforgery) as an optional package, `dotnet new` template | Started 2026-10-11, ahead of plan | Stays 0.x (breaking changes allowed) until both Decisya and AetherSpark consume and validate the shared blocks; AetherSpark consumes it (ADR-0009 amendment 1) |

## Definition of Done (every work package)
Code + tests + ADR/doc updated + CI green + OTel instrumented + runbook entry if operable + both VS Code and CLI paths documented side by side (ADR-0018).

## Open questions
| # | Question | Needed by |
|---|---|---|
| ~~Q1~~ | ~~Router~~ → answered 2026-10-03: existing router supports VLANs after a firmware update (ADR-0012; details in `.local.ref/site.md`) | — |
| ~~Q2~~ | ~~NAS~~ → answered 2026-10-04: existing NAS, dedicated SSD volume as backup target, second port on the AetherSpark network (ADR-0013) | — |
| ~~Q3~~ | ~~Research universe~~ → answered 2026-10-03: ADR-0020 | — |
| ~~Q4~~ | ~~Market price source~~ → answered 2026-10-03: PoC on Sharadar free tier (Dow 30) + synthetic prices; PROD Sharadar Prices **full history** bought after the PoC works (first month monthly to verify delisted coverage, then annual). Provider-neutral internal price schema keyed by CIK; raw prices + corporate actions, adjustments computed in-house. *Updated 2026-12-30 ([prices.md](architecture/prices.md), "Facts"): individuals now buy from Sharadar directly, and its keys work on `api.sharadar.com`, not on Nasdaq Data Link; the free sample needs no account; the licence's deletion rule keeps prices out of the backups.* Before paying: written confirmation of personal-licence eligibility (details in `.local.ops/site.md`). | — |
| ~~Q5~~ | ~~Desktop specs~~ → answered 2026-10-03/04: 64 GB RAM, 8 cores, RTX 2060 **6 GB** VRAM | — |
| ~~Q6~~ | ~~Spark delivery~~ → answered: not before 2026-11-15, no guarantee | — |
