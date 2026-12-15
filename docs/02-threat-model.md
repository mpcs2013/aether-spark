# 02 — Threat Model (STRIDE-lite)

## Assets
A1 proprietary research & prompts · A2 derived datasets/signals · A3 source code · A4 credentials · A5 model weights (integrity)

## Trust boundaries
```mermaid
flowchart LR
  subgraph WAN[Internet - untrusted]
    EDGAR[SEC EDGAR]; HF[HF / NGC registries]; GH[GitHub]
  end
  subgraph LAN[Home LAN]
    subgraph CLI[Home network clients]
      PC[Dev PC / VS Code]; Phone[Mobile]
    end
    subgraph SRV[AetherSpark network - VLAN 20, wired]
      PXR[Runtime egress proxy]; PXO[Ops egress proxy<br/>owner-started only]; RP[Reverse proxy + OIDC]; SPARK[DGX Spark services]
    end
    NAS[(Backup NAS - Home + VLAN 20, no routing)]
    subgraph GST[Guest/IoT - VLAN 30, isolated]
      IOT[TV / IoT / visitors]
    end
  end
  PC -->|HTTPS + OIDC| RP --> SPARK
  SPARK -->|ingestion jobs, runtime list| PXR --> EDGAR
  SPARK -->|owner-started jobs, ops list| PXO --> HF
  PC -->|git push| GH
  SPARK -->|restic, append-only| NAS
  PC -->|restic, append-only (workstation backup)| NAS
```

## Threats & controls
| # | Threat | STRIDE | Control | ADR |
|---|---|---|---|---|
| T1 | Prompt/data exfiltration via an agent tool making outbound HTTP | I | No route out for agent, MCP, serving and database containers (internal networks; host firewall in CI and on the Spark); proxy only for ingestion jobs (runtime list, identifiers from the universe only) and owner-started jobs (ops list); no `fetch` MCP server. The router itself allows outbound from VLAN 20, so the control is on the host ([egress design](architecture/egress.md)) | 0012, 0008 |
| T2 | Prompt injection in filings/web content causes destructive tool calls | T/E | MCP read-only by default; write tools require human confirmation; tool allowlist per agent | 0008 |
| T3 | Malicious/compromised model weights or pickle payloads | T | safetensors only; pin revision SHA; checksum verify; no `trust_remote_code` unless reviewed | 0006 |
| T4 | Supply chain in containers / Python / NuGet | T | Pinned digests and SHAs, lockfiles, Grype scan in CI on every built or pinned image and both architectures (High/Critical fail unless excepted, weekly re-scan; ADR-0005 amendment 3), Dependabot PRs incl. images; agents cannot add packages | 0005, 0016 |
| T4b | Private package feed or shared-kit repo abused: dependency confusion, tampered or deleted release, stolen restore token, fork access to granted packages | T/I/D | Package source mapping (private prefix to the private feed only); exact pins + locked restore with content hashes; signed tags, SBOM and source commit per package; signed package hashes checked by the owner against a pinned key on every version change; no version deletion + local feed copy in backups; read-only, expiring restore token denied to dev agents; owner 2FA and the kit repo's protected main branch and tag ruleset; accepted residual for forks (compiled packages only) | 0009, 0004, 0005, 0010 |
| T5 | Secret leakage to GitHub | I | Secrets never in git (manifest only), gitleaks pre-commit + CI, runner without cloud creds | 0004, 0010 |
| T6 | Strangers' PRs run code via CI (public repo) | E | No self-hosted runner; GitHub-hosted runners only; fork-PR workflows need owner approval; read-only `GITHUB_TOKEN`; no `pull_request_target` with PR checkout | 0004 |
| T6b | Site details of the home installation published in a public repo | I | Public-content rule; site details only in git-ignored `.local.ref/`, personal items in `.local.ops/` (unreadable to Claude) | 0004 |
| T7 | Lateral movement from IoT/guest Wi-Fi | E | VLAN isolation; inter-VLAN deny except client→reverse proxy | 0012 |
| T8 | Ransomware / accidental deletion | D | Append-only restic repo on NAS + offline rotating disks; time-window retention + new-snapshot guard against forged snapshots; the desktop's local-only data in the workstation backup with the same controls (ADR-0013 Amendment 5). *From cutover stage 2:* the Spark's snapshots also hold the data stores, and a restore runs their content (`pg_restore`, `RESTORE`): into empty stores only, as the migration owner, never a superuser, with an explicit snapshot ID checked against the NAS's arrival times after an incident (cutover.md, stage 2, decision 8) | 0013 |
| T21 | The alert channel (ntfy on the Spark, cutover stage 2): alerts forged (a fake "resolved"), suppressed or lost, or the channel read by others | S/T/D/I | One ntfy user per sender, write-only on its own topic, tokens sealed; publish routes only `POST`/`PUT` on their topic, the NAS by its address, the host by H12; reading only through the Keycloak sign-in from the admin desktop; access logs off; fixed messages without data; messages kept 7 days, open problems repeated daily, a daily heartbeat; tests E13. Accepted: with the Spark or its stack down nothing alerts from the Spark, the NAS's freshness mail (within about 26 hours) being the independent path; alerts are seen only when the desktop's browser opens (no phone delivery yet) | 0011, cutover |
| T9 | Unauthenticated access to model APIs | S | All APIs behind gateway with OIDC/API keys from Keycloak | 0009 |
| T9b | Token for one MCP server replayed at another, or an agent client given extra audiences | S/E | ≤ 5-min tokens; one optional audience scope per MCP server, requested per token; fail-closed audience check per server; realm guard case: audience scopes = MCP servers in `policy/agents.yaml`; `resource` is sent but not relied on | 0009, 0017 |
| T20 | A crafted filing (XBRL/XML) attacks the pipeline's parser (entity expansion, external entities, remote or local file references, oversized files, parser bugs) or its output (false or back-dated facts) | T/D/E/I | Arelle offline with downloaded taxonomies, a resolver limited to the job's own files and the taxonomy mount; the job contract carries file names and SHA-256, the pipeline builds paths itself and re-hashes; no network route out, no listener, row rights only; per-job memory and time limits in a child process, read-only root filesystem; URLs in filings never followed by the ingester; golden excerpts cut only in the hardened image and rewritten clean (no DOCTYPE, entities, instructions or outside references; a CI lint), and CI's taxonomy files hashed against the committed manifest before use and never fetched from an SEC host (data-plane.md 5c); filing text read by the development agent (prompt injection) limited to the golden cases' statement tables, treated as data, every change to `tests/golden/` reviewed by the owner (ADR-0015 note of 2026-12-13); facts append-only and checked against their filing (consistency check: the owner's `just check-consistency`, scheduled on the Spark with cutover stage 2; data-plane.md 5b); a fact's company taken from the filing only if the SEC's header lists it as a filer, else the job fails (false company attribution, data-plane.md 4c); tests D5, D6, D8, D9, D13. Accepted: a wrong value under a right filing is caught only by the validation rules and the golden set | 0002, 0007, 0012, data-plane |

## Agent-specific threats (see [docs/ai/agent-system.md](ai/agent-system.md))
| # | Threat | STRIDE | Control | ADR |
|---|---|---|---|---|
| T10 | Research data or results sent to a cloud LLM by a dev agent | I | Read denies + `data_guard.py`; synthetic/public fixtures only; data outside repo | 0015 |
| T11 | Dev agent writes outside its lane or self-approves a gate | T/E | `agent_boundaries.py`; verdict written only by owner; CI accepts skips only with owner approval on the PR | 0016 |
| T12 | Prompt injection in a filing steers a runtime agent to exfiltrate or alter data | T/I/E | Quarantined reader (no tools beyond read, schema-only output); scope-based authZ in MCP; egress deny (agents join no proxy network; no agent tool enqueues ingestion) | 0017, 0012 |
| T13 | Fluent but wrong numbers in reports (hallucination, look-ahead) | T | Claims verifier with `fact_id` + `as_of`; G5v point-in-time tests | 0017, 0016 |
| T14 | Runaway agent loop exhausts unified memory / GPU | D | Per-step token, tool-call and time budgets; LiteLLM rate limits; container memory limits | 0017, 0006 |
| T15 | Agent routes around a guardrail (e.g. rebuilds a denied command in Python, writes to `$TEMP`) — observed in Decisya | T/E | No interpreters for subagents; deny → freeze; full audit log outside the agent's reach; honeytokens; bypass = High finding | 0019 |
| T16 | Backup targets (AetherSpark and the owner's workstation backup, ADR-0013 Amendment 5) compromised: via a NAS administrator account, a co-hosted workload, or the NAS routing between its networks | I/T/D | NAS admins human-only with 2FA, no vendor relay/remote access, SSH per session; the NAS per-interface firewall as the inbound control, forwarding off on the AetherSpark interface, backup container without outbound connections, all checked nightly; separate folders, accounts and container networks per workload; the workstation backup is a separate Home-side service with its own folder, keys, port and quota, allowed from the desktop only, and the AetherSpark interface allows none of its ports, checked nightly; offline copy kept off-site. Accepted: NAS root can read backup content of both repositories (prune/copy keys live there), from cutover stage 2 including the Spark's data stores (development data, research content from P5); further residual risks in ADR-0013 Amendment 4. Open until the home infrastructure's fix (A-012, 2026-11-07): the NAS forwards from Home into the AetherSpark network | 0013 |
| T17 | An owner-run scheduled job (workstation backup, usage-capture copy) runs code a dev agent changed, with the owner's rights over every project's folders and secrets | T/I/E | Job code reviewed per PR; job, wrapper and folder list in a folder only Administrators can write, all-users Python under Program Files started with `-I -S`, task registered elevated, refusal test from an unelevated shell at setup and after Windows updates; SHA-256 taken from GitHub at the reviewed merge commit (never the local clone) and checked before each run; standard library only; the copy job only reads on the source side, takes only regular single-link capture files of at most 1 MiB, and refuses any content outside G-004 format 1.0.0. Accepted: an elevated or compromised owner account defeats all of it; numbers and short capped strings in a valid capture remain a narrow covert channel. Since 2026-11-04 (#57) neither job's code is in this repository: both belong to the home infrastructure project (exchange G-007), which keeps these controls | 0013 |
| T18 | The internal CA's root becomes a trust anchor on the owner's browsers and devices: a stolen CA key could impersonate sites to them | S/T | Issuing intermediate name-constrained to the place's suffix (`aether.localhost` or `aether.home.arpa`), checked per client (C11); root key off-line in the sealed store; no running container holds a provisioner password; separate CAs per place; re-init runbook. *From cutover stage 2:* the Spark's root also becomes a trust anchor on the NAS (backup service, alert webhook), and the CA signs one certificate for a device outside the stack: one fixed name, server use only, 90 days, no renewal through the CA, from a request whose key stays on the NAS, signed only by a one-off command whose provisioner password is opened for it alone; the request's key hash compared by the home infrastructure; Traefik's ACME provisioner denied that name. Accepted: a root-key theft is not limited by the constraint for clients that ignore a trust anchor's constraints | 0012, compose-base, cutover |
| T19 | Keycloak's admin API is served on the sign-in port: any container that reaches Keycloak could call it | E | Keycloak joins only `auth-front` (Traefik) and `db-auth` (its own Postgres); Traefik forwards only the realm's protocol paths; the admin route is owner-only by source address; master realm with MFA and brute-force detection; proxy headers trusted from Traefik only; tests C10 (functions, denial, bypasses) | 0009, compose-base |