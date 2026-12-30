# Egress control — design (WP3n.3)

**Status:** accepted 2026-10-23 (ADR-0012 amendment); to be built in WP3n.3. Implements [ADR-0012](../adr/0012-network-egress.md) and its amendment of 2026-10-23. Threats: T1, T3, T12, T15 ([threat model](../02-threat-model.md)); requirement: NFR-SEC-01 ([NFRs](../01-nfr.md)).

**Reviews.** Round 1: `architect` CONSISTENT WITH FIXES, `security-reviewer` GO WITH FIXES. Round 2: `architect` CONSISTENT WITH FIXES (second pass), `security-reviewer` as attacker GO WITH FIXES, `infra-admin` vendor-fact check against official documentation, and an independent flow list written without this design and compared with it. All findings are folded in. Build review of layer 3 (2026-10-24, PR #32): `security-reviewer` as attacker GO WITH FIXES, `infra-admin` vendor-fact check READY WITH FIXES; findings folded in and each fix shown to fail its test when removed. Owner decisions (2026-10-23): Ollama in dev as a container; a separate ops proxy; host default-deny on the Spark; SNI check on the proxies; host DNS limited to `home.arpa`; XBRL taxonomies as offline packages; the UI content-security policy recorded here as a requirement.

## Goal and scope
No **stack container**, and on the Spark no host process, sends anything to the internet or the LAN except the flows named below. Refusals at the proxies and at the host firewall leave a log line; a connection that has no route leaves none (see Logging).

- **In scope:** the containers of the Compose stack (`just up`: the hand-written stack file `deploy/compose/stack/compose.yaml`, from P4a with the services built here in it, and the egress overlay; [compose-base.md](compose-base.md), [data-plane.md](data-plane.md) decision 4) on the desktop, in CI and on the Spark; on the Spark, the host itself.
- **Out of scope:** `aspire run` (its host processes and the containers it starts; development data only) and dev tooling: the dev container (WP2.4), Claude Code sessions (ADR-0015), CI build jobs (ADR-0004), including the golden set's taxonomy fetch on the CI runner (data-plane.md 5c), which never uses `taxonomy-job`, the ops proxy or an SEC host.

## Flows

| Flow | Who | Network | Allowed | From |
|---|---|---|---|---|
| Ingress (users) | Traefik | `ingress` | Inbound TCP 443 from the Home subnet; replies only | P3a |
| Ingress (alerts) | NAS → ntfy behind Traefik; the Spark host's health check → ntfy (host flow H12) | `ingress` | Inbound TCP 443 from the NAS's AetherSpark-network address, and from the host as root; fixed messages; each sender with its own token, write-only on its own topic; only `POST`/`PUT` on the topic path ([cutover.md](cutover.md), stage 2, decision 9) | WP6.6 |
| Runtime egress | EDGAR ingester, price-data job | `egress-runtime` → runtime proxy → `out-runtime` | `CONNECT` 443 to the runtime allowlist, SNI checked | P4a |
| Ops egress | Owner-started jobs: model pulls, taxonomy download, image builds, package restores incl. the private feed; on the Spark also apt and the Docker daemon | `egress-ops` → ops proxy → `out-ops` | `CONNECT` 443 to the ops allowlist, SNI checked; the ops proxy runs only while such a job runs | P3a |
| Backup | restic job | `backup` | TCP to the NAS rest-server only: the Home address in the desktop phase, the AetherSpark-network address with TLS from WP6.6 (addresses in `.local.ref/`) | P3a |
| Proxy name resolution | the two proxies | `out-runtime`, `out-ops` | DNS (UDP/TCP 53) to the host's upstream resolver only (the router on the Spark), through Docker's embedded resolver with the upstream set in `daemon.json` (see DNS) | P3a |
| Host time and names (Spark) | host | — | DNS for `home.arpa` to the router only; NTP to the listed public time servers only (ADR-0012 amendment 2026-10-30); every host flow in [spark-host.md](spark-host.md) | WP6.2 |
| Internal | services among themselves | internal networks per the membership matrix | Only the pairs in the matrix (OIDC discovery/JWKS/tokens through Traefik, Traefik → Keycloak on `auth-front`, Keycloak → its database on `db-auth`, step-ca renewal, telemetry, queries) | P3a–P5a |
| Phone delivery of alerts | — | — | None yet (the owner, 2026-12-10, ADR-0011 note): alerts are read in the admin desktop's browser; a later Android app connects on the home network, with no outside relay | — |
| Everything else | agents, LLM serving, MCP servers, verifier, databases, Keycloak, observability | internal networks only | Nothing out | — |

## Network membership matrix
Internal networks are cut so that a compromised container reaches only what its job needs. The Compose lint (L1) enforces the matrix from its copy as data, `deploy/compose/policy.json`, where each service is placed by its `aetherspark.role` label. The table below is prose, so no lint compares the two: a change to either is a design change and changes both in the same pull request.

| Network | Members | Why |
|---|---|---|
| `ingress` | Traefik | Only published ports |
| `edge` (internal) | Traefik; UI/API services; Grafana; ntfy | Routing to user-facing endpoints. Keycloak is reached through Traefik, never directly (2026-11-04) |
| `auth-front` (internal) | Traefik; Keycloak | The only network on which Keycloak's listener can be reached: Keycloak serves its admin API on the same port as sign-in, so Traefik's path rules protect it only if Traefik is the only way in ([compose-base.md](compose-base.md), 2026-11-04) |
| `auth-<group>` (internal, one per group) | Traefik's back-channel entrypoint; the services of one group that validate tokens or get client-credentials tokens | OIDC discovery, JWKS, tokens, through Traefik, which forwards only the realm's protocol paths to Keycloak on `auth-front`. *Corrected 2026-11-04:* Keycloak has no separate admin listener, so it joins only `auth-front` and `db-auth`, and no service reaches it but Traefik |
| `pki` (internal) | step-ca; Traefik; one renewer per service that holds its own certificate (role `cert-renewer`; the service itself does not join) | Certificate issuance and renewal. Only Traefik carries network aliases here (its served names, for the ACME challenge). The NAS's backup certificate (from WP6.6) is not renewed here: the NAS makes a request, signed by hand on the Spark (cutover.md, stage 2, decision 7) |
| `db-auth` (internal) | Keycloak; its own Postgres (`postgres-auth`) | Keycloak's database on a server of its own; it accepts the `keycloak` role from this network only (2026-11-04) |
| `llm` (internal) | LiteLLM; vLLM/Ollama; agent host; embed worker (from P5a). *Changed 2026-11-19:* the pipeline, which parses untrusted filings, never joins `llm`; embeddings run in a worker of their own that reads finished chunks ([data-plane.md](data-plane.md) decision 5). *2026-12-18:* the owner's terminal chat, a separate Compose project with vLLM alone on `llm` until the gateway exists ([llm-chat.md](llm-chat.md), ADR-0006 note 2). *2026-12-26:* the owner's advisor command sends the company brief's figures and the owner's questions into that container through `docker compose exec`, a data flow from the data stores to the engine through the owner's host session, not over a network ([advisor-slice.md](advisor-slice.md), ADR-0006 note 3) | Model calls through the gateway only |
| `mcp` (internal) | agent host; MCP servers | Tool calls |
| `data-read` (internal) | MCP servers; verifier; Postgres; ClickHouse (read-only roles) | Queries |
| `ingest` (internal) | ingester; price job; pipeline; Postgres; ClickHouse (**own-schema roles**: each program has rights in its own schema only and none on the others' tables; *changed 2026-11-19 from "write-only roles", which cannot hold Wolverine's state or the duplicate check, [data-plane.md](data-plane.md) decision 5*) | Writes |
| `obs-<group>` (internal, one per group) | the services of one group (push only); the OTel collector | Telemetry in; Grafana/Loki queried through `edge` only |
| `egress-runtime` (internal) / `out-runtime` | ingester, price job / runtime proxy | Runtime egress |
| `egress-ops` (internal) / `out-ops` | owner-started jobs (pull jobs, builds, taxonomy download) / ops proxy | Ops egress |
| `backup` | restic job | NAS only |

**Groups** for the per-group `auth-` and `obs-` networks: `ingest` (ingester, price job, pipeline; the pipeline joins only `obs-ingest`, never `auth-ingest`: Python has no Keycloak or JWT dependency, ADR-0002 rule 3, changed 2026-11-19; nor the price job, which calls no internal API, [prices.md](prices.md), section 1, changed 2026-12-30), `llm` (LiteLLM, serving), `agents` (agent host, MCP servers, verifier), `edge` (UI/API services, Grafana, ntfy). Traefik's back-channel entrypoint and the OTel collector join every group's network (Keycloak itself joins none, 2026-11-04); services of different groups never meet on them. A network shared by "every service" would put the ingester next to LLM serving and MCP servers, which the matrix exists to prevent.

Rules the lint checks: the generated Compose's default network is removed by the overlay, and every service is on networks of this matrix only; the ingester and the price job share no network with LLM serving, MCP servers, the agent host or Grafana/Loki query APIs; only Traefik shares a network with Keycloak (and Keycloak's own database, on `db-auth`); LLM serving joins only `llm`, `auth-llm` and `obs-llm`; no container except the proxies joins an `out-*` network; only Traefik joins `ingress`.

## Three layers

| Layer | What it does | Desktop | CI (GitHub-hosted, amd64 + arm64) | Spark |
|---|---|---|---|---|
| **1. Internal networks** | All stack containers except Traefik, the two proxies (outbound side) and restic join only `internal: true` networks: no route to the internet. IPv6 off on every network (`enable_ipv6: false`). **Note:** on Linux a container on an internal network can still reach the host on the bridge address (Docker documentation); layer 3 closes that | Yes | Yes | Yes |
| **2. Proxies** | Two Squid containers (runtime, ops), each with its own config and allowlist, SNI checked, no decryption | Yes | Yes | Yes |
| **3. Host firewall** | `DOCKER-USER` (forwarded traffic), host `INPUT` from Docker bridges, and on the Spark host `OUTPUT` | **No**: Docker Desktop's VM is not under our control | Yes | Yes |

### Layer 3 rules
- **Backend pinned:** Docker Engine with the **iptables backend** (`iptables-nft`), which provides `DOCKER-USER`; the native nftables backend has no such chain and is experimental. Engine **≥ 26.0** supported (DNS fix for internal-only containers, CVE-2024-29018), tested on 28.x in CI; DGX OS 7.6 ships 29.x, which the Spark run of the suite covers. Same backend on the Spark and in CI. The rule script refuses to apply, and Docker's start fails, if `daemon.json` or `docker info` show another firewall backend, or if `ufw` or `firewalld` is active.
- **Bridge names:** every network of the matrix sets `com.docker.network.bridge.name` to an `as-` name (`as-out-runtime`, `as-backup`, `as-ingress`, …), so the rules match networks by interface. Flows are granted to exact names only; the wildcards (`docker0`, `br-+`, `as-+`) only drop, so unnamed networks get no flow at all. `install.sh` refuses a non-Docker interface that matches a wildcard (a host bridge `br-lan` would otherwise lose its traffic). Internal networks also pin `gateway` to `.1`.
- **Source check on Docker bridges** (raw table, before connection tracking): a packet from a bridge must carry a source address routed back through that bridge, or it is logged and dropped. Containers have `NET_RAW` by default; without the check, a container could forge another container's address and ride its open connection, for example a one-way DNS channel through a proxy's lookup (E22).
- **No userland proxy** (`"userland-proxy": false` in `daemon.json`, checked like the DNS setting): with it, published ports also answer on the host's IPv6 addresses, link-local included, and those connections never pass `DOCKER-USER` (E19).
- **`DOCKER-USER`, IPv4:** accept `ct state established,related`; new connections from any Docker bridge to `ingress` dropped (Docker 29 lets other networks reach published ports through a host address); then traffic between two Docker bridges is handed back to Docker's own isolation rules; `out-runtime` and `out-ops` may reach public addresses on TCP 443 and the upstream resolver on 53, nothing else (RFC 1918, link-local, the router except DNS, the NAS dropped); `backup` only the NAS address and port; `ingress` accepts new TCP 443 from the Home subnet and, from WP6.6, from the NAS's address; everything else from Docker bridges is dropped. No ICMP out. Forwarding between non-Docker interfaces is dropped (the Spark is multi-homed).
- **Host `INPUT` from Docker bridges: default-deny**, after accepting `ct state established,related` (the replies to the host's own connections, e.g. to the ops proxy). Containers must not open connections to host services (sshd, exporters, the Docker API) through the bridge address. Gateway mode `isolated` is not used: the host must still reach the ops proxy for apt and image pulls.
- **IPv6:** dropped entirely from Docker bridges, in addition to `enable_ipv6: false`: nothing is forwarded (`DOCKER-USER` for IPv6, since Docker puts its own jump first in `FORWARD` at every start) and Docker bridges reach no host service.
- **Docker's DNS upstreams in `daemon.json`** (`"dns"`: the same resolvers). Docker's embedded resolver sends lookups for upstreams it took from the host's `resolv.conf` from the **host's** network namespace (`ExtServers: [host(…)]` in a container's `resolv.conf`), past `DOCKER-USER`: every container on a non-internal network could then resolve any name, a DNS channel out for Traefik and restic, and on the Spark host `OUTPUT` would block the proxies' lookups. Upstreams set in `daemon.json` are queried from the **container's** namespace, so `DOCKER-USER` decides: only `as-out-*` reach the resolver. The rule check fails without this setting. Since Engine 28.0.0 ("DNS nameservers read from the host's /etc/resolv.conf are now always accessed from the host's network namespace", release notes); found while building on 28.0.4 and confirmed in the resolver's source.
- **Host `OUTPUT` on the Spark, default-deny** (complete list and the host's `INPUT` in [spark-host.md](spark-host.md)): loopback; host → containers only to the ops proxy and the stack's collector; NTP to the listed public time servers, for the time service's user only (ADR-0012 amendment 2026-10-30); DNS (port 53) to the router **only for the local resolver's own user** (`systemd-resolved`), which forwards only `~home.arpa` and has no default route, so no other process and no other name reaches the router's forwarder; apt (sources switched to HTTPS, `ports.ubuntu.com` for arm64), the Docker daemon's image pulls (`proxies` in `daemon.json`) and fwupd (its proxy setting) through the ops proxy's fixed address on `egress-ops`, so they work only while it runs; replies.
- **Order at boot:** the rule set is a systemd unit ordered after any other firewall service and before `docker.service`, and Docker requires it, so no container with `restart:` starts before the rules exist. A drop-in for `docker.service` re-applies the rules after every Docker start (Docker re-inserts its jumps) and fails the start if they are not in place; it is a check after the fact, not a gate, since dockerd starts restart-policy containers before it reports ready. Docker keeps the contents of `DOCKER-USER` across restarts. Re-apply with `systemctl reload aetherspark-egress-rules`, never `restart`: Docker requires the unit, so restarting it restarts Docker. A reboot test proves the order.
- **`check` compares every rule** with the rendered rule set (loaded into a scratch network namespace, so both sides print in the same normalised form), plus the jumps and Docker's settings; an added or edited rule fails it. It runs at every Docker start; a timer with an alert follows with ADR-0011's alerting.
- **Host `OUTPUT` rules (WP6.2)** are in this rule script (its host mode, [spark-host.md](spark-host.md)), never into a ruleset loaded with `flush ruleset` (that would remove these rules); `install.sh` refuses an enabled `nftables.service` whose configuration flushes the ruleset.
- **Bootstrap (WP6.2):** build or load the egress proxy image, pull or load the pinned BuildKit and base images, then enable host `OUTPUT` default-deny. Later digest bumps are pulled through the running ops proxy.
- **Every drop is logged**, with a prefix and a log budget per source and destination pair (`hashlimit`), so a flood from one container cannot hide another container's attempt. Until WP5a.5 that is a kernel log line; from WP5a.5 the log shipper forwards it to the `agent-audit` stream (ADR-0019).

## The two proxies
- **Runtime proxy** (profile `core`) and **ops proxy** (profile **`egress-ops`**, `just egress-ops up` / `down`) take their hosts from the literal allowlist below; L2 compares the proxies' files with it.
- **NuGet restores** run with `NUGET_CERT_REVOCATION_MODE=offline`: package signatures are still verified, and restores stay pinned to lock-file hashes and the signed-checksums check (ADR-0009); certificate revocation lists, which use plain HTTP on port 80, are not fetched.
- **Agents, LLM serving, MCP servers, the verifier and databases join neither proxy network.**
- **SNI check:** each proxy reads the TLS ClientHello name without decrypting (`ssl_bump peek` at step 1) and splices the connection only if `ssl::server_name` matches the same allowlist as the `CONNECT` host; otherwise it terminates. No interception: allowed tunnels are only peeked at and spliced. This stops a second site name inside an allowed tunnel (domain fronting through a CDN).
- **Refused `CONNECT`s:** on an `ssl-bump` port Squid 6 always accepts a refused `CONNECT` (`200`), opens no upstream connection and serves its `403` page inside TLS; the `ssl_bump` rules cannot change this (Squid forces a bump to deliver the error; only `407` is exempt). The certificate it uses is self-signed, made fresh in tmpfs at each start, trusted by nobody and signs nothing else (`generate-host-certificates=off`), so a client sees a TLS failure, or with verification off, Squid's `403`. The log shows `TCP_DENIED` with no bytes from upstream; E3, E4 and E6 check for exactly this.
- **Hardening (both):** `CONNECT` to port 443 only, every other method denied; `dstdomain -n`; explicit denies for IP literals (IPv4, bracketed IPv6, integer and hex forms) and trailing-dot or look-alike names; `cache deny all`; `icp_port 0`, `htcp_port 0`, `snmp_port 0`; `pinger_enable off` where the build supports it; `http_access deny manager`; `via off`; `forwarded_for delete`; no `cache_peer`, no URL rewriters; listening on the internal network address only. `squid -k parse` runs in the tests, so an unsupported directive fails early.
- **Upload volume alert (runtime proxy):** the ingester sends almost nothing upstream; a tunnel whose client-sent bytes exceed a small threshold raises an alert.
- **Image:** own image (`deploy/compose/egress/Dockerfile`), because `ssl_bump` needs Squid built with OpenSSL and Canonical's `ubuntu/squid` image ships the GnuTLS build. It installs Ubuntu's `squid-openssl` on the digest-pinned `ubuntu:24.04` base, at least the `noble-security` release that fixes the scan's findings (a floor, ADR-0005 amendment 5; the build checks it with `dpkg --compare-versions`), over HTTPS with the CA bundle copied from a pinned stage; the build fails if Squid lacks OpenSSL. Not an Ubuntu snapshot date: `snapshot.ubuntu.com` does not serve `ports.ubuntu.com`, so arm64 could not use it. Security fixes arrive as Ubuntu security notices for the `squid` and `openssl` packages; the next build takes them. Until 2026-12-19 these were exact versions, and each notice broke the build until the pin was bumped.

## Literal allowlists
L2 compares each proxy's file with this table. Rows marked *to confirm* are redirect or CDN hosts whose exact names are fixed in the first "observe, then allow" run (see How it is built) and written here before L2 is switched on; until then they are not in any file.

| Proxy | Host | Reason |
|---|---|---|
| runtime | `www.sec.gov` | EDGAR filings |
| runtime | `data.sec.gov` | EDGAR JSON APIs |
| runtime | price provider API host: Sharadar's api.sharadar.com by its documentation, *to confirm* (in code quotes, which L2 reads as a listed host, only once confirmed and in the proxy's file) | prices (ADR Q4; [prices.md](prices.md), 2026-12-30) |
| runtime | price provider bulk-export storage host, *to confirm* (the API redirects a bulk file to a time-limited address on a host its pages do not name); only if the name is the provider's own, never a storage service shared by any customer (ADR-0012 note of 2026-12-30); otherwise none, and the price job pages through the API | bulk prices ([prices.md](prices.md), decision 9) |
| ops | `huggingface.co` | model metadata and files |
| ops | `us.aws.cdn.hf.co` | model file redirects: the weight files of a pinned revision redirect here (observed 2026-11-07 from the home network; plain HTTPS downloads, so Hugging Face's Xet hosts are not used) |
| ops | `nvcr.io`, `layers.nvcr.io` | NGC images: index and token on `nvcr.io`, layers redirected to `layers.nvcr.io` (observed 2026-11-07) |
| ops | `registry.ollama.ai`; its blob CDN, *to confirm* | dev models (Ollama) |
| ops | `registry-1.docker.io`, `auth.docker.io`, `production.cloudflare.docker.com`, `production.cloudfront.docker.com` | Docker Hub images: blobs come from either CDN (`cloudfront` observed on the Spark on 2026-11-08) |
| ops | `quay.io`, `cdn01.quay.io` | Keycloak and oauth2-proxy images: layers redirected to the CDN (observed 2026-12-04 by the session's build through the ops proxy, cutover.md) |
| ops | `mcr.microsoft.com`, `westeurope.data.mcr.microsoft.com` | .NET images: layers redirected to the regional data host (observed 2026-12-04 from the home network, as above) |
| ops | `ghcr.io`, `pkg-containers.githubusercontent.com` | GitHub container images |
| ops | `dl-cdn.alpinelinux.org` | Alpine packages in the stack's image builds (`apk add`; observed 2026-12-04 by the session's build through the ops proxy, cutover.md) |
| ops | `github.com`, `codeload.github.com`; release-asset host, *to confirm* | release downloads, tags; source archives of tags redirect to `codeload` (step-ca, restic and whoami are built from them; observed 2026-12-04 by the session's build through the ops proxy, cutover.md) |
| ops | `proxy.golang.org`, `sum.golang.org`, `storage.googleapis.com` | Go modules for the images built from source (step-ca, restic, whoami): the module proxy, the checksum database, and the storage the proxy redirects downloads to (observed 2026-12-04 by the session's build through the ops proxy, cutover.md). `storage.googleapis.com` is all of Google Cloud Storage, any bucket: a residual accepted for the ops proxy only, which runs in owner sessions alone; the runtime proxy never gets it |
| ops | `api.nuget.org` | NuGet packages |
| ops | `nuget.pkg.github.com` | private feed (ADR-0009 amendment 1) |
| ops | `pypi.org`, `files.pythonhosted.org` | Python packages |
| ops | `ports.ubuntu.com` | Ubuntu arm64 packages and security updates (the Spark; `security.ubuntu.com` does not serve arm64) |
| ops | `repo.download.nvidia.com`, `developer.download.nvidia.com`, `nvidia.github.io`, `download.docker.com` | DGX OS, CUDA, NVIDIA container toolkit and Docker packages (HTTPS; [spark-host.md](spark-host.md)) |
| ops | Launchpad PPA host: *none* | Canonical's NVIDIA desktop PPAs: removed at arrival (2026-11-07), they served only desktop and Wi-Fi packages |
| ops | `cdn.fwupd.org`, `fwupd.org` | firmware metadata and downloads (fwupd, LVFS), owner sessions only |
| ops | `xbrl.fasb.org`, `xbrl.sec.gov`, `www.xbrl.org` | XBRL taxonomies for the offline store (the taxonomy job, owner sessions only; measured on the stored filings 2026-11-21: every file they refer to sits on these three) |

## Builds and image pulls
- **Image builds** (WP6.4 on the Spark; [cutover.md](cutover.md), the owner's decision D4 of 2026-12-04): `deploy/compose/stack/build.sh` in an owner session. Docker's own builder runs each build step in the host's network (the Spark overlay's `build: { network: host }`), where host flow H7 lets root reach the ops proxy and nothing else outside, and the steps get the proxy as build arguments. The default bridge has no way out (layer 3). *Replaced:* a `buildx` builder container on `egress-ops`, which runs privileged and whose pinned image carried 49 Critical and High fixed findings (scan of 2026-12-04). The hosts the stack's builds need were observed on 2026-12-04 through the ops proxy (the table above); source archives come through BuildKit's `ADD --checksum`, since BusyBox's `wget` sends a plain request to a proxy, which the proxy refuses.
- **HTTPS-only apt in builds:** base images without `ca-certificates` get the CA bundle copied from a pinned stage before any `apt-get`; no plain-HTTP fetches.
- **Image pulls** by the Docker daemon go through the ops proxy on the Spark. On the desktop, Docker Desktop pulls directly: development images only, an accepted residual.

## Model store and taxonomies
- **Model store:** written only by one-shot **pull jobs** in `egress-ops` (Hugging Face/NGC downloads; `ollama-pull` in dev) that download and verify revision and checksum (ADR-0006) and never load model code. Serving containers (vLLM, Ollama) mount it **read-only** and never join a proxy network. A malicious model therefore cannot leave data in the store for a later ops session to upload.
- **XBRL taxonomies** (P4a PR 4b1): the one-shot **taxonomy job** (`just taxonomies`, role `taxonomy-job`, on `egress-ops` only) fetches the files listed in `deploy/taxonomies/entry-points.txt` and every file they refer to, from the three taxonomy hosts only (a redirect elsewhere is refused), into the taxonomy store, and records each file's SHA-256 in the store's `MANIFEST.sha256`. It starts from the committed list, never from a filing. The pipeline mounts the store **read-only** and has no proxy route; Arelle runs offline, and a file the store lacks fails the job. The job follows the references with a small crawler of its own (a hardened lxml parse, the standard library's HTTPS), not with Arelle: no XBRL processor runs in a job with a way out. It stores each file where Arelle's offline cache looks for it (`<scheme>/<host>/<path>`), stops at the first refusal of the client (HTTP 403 or 429), and sends the SEC contact as its User-Agent (xbrl.sec.gov asks every client for one) from the sealed secret, never printed. The manifest is trust on first use: the hosts publish no per-file checksums, so a later session compares with it.
- **Ops jobs mount no runtime data volumes**; the model store is mounted writable only by pull jobs, the taxonomy store only by the taxonomy job.

## Inputs to the runtime flows (covert channel)
The ingester and the price job take company identifiers (CIK, accession numbers, tickers) only from the owner-maintained universe (ADR-0020), each validated by format. No agent tool enqueues ingestion or passes job arguments, and the ingester never follows a URL found inside a filing.

## DNS
- **Containers:** Docker service names only. Containers attached only to internal networks get no answer for external names (Engine ≥ 26). The two proxies are on an internal and an outbound network and resolve through the upstream resolver, which is what they need. Containers on other non-internal networks (Traefik, restic) get no external names either: with the upstream in `daemon.json` their lookups leave from their own namespace and `DOCKER-USER` drops them (see Layer 3 rules; E9). The same happens to a stack name Docker's resolver does not know at that moment, a stopped service's; so Traefik reads the stack names it uses from hosts entries and asks the resolver for none (#251, [compose-base.md](compose-base.md), "Traefik's hosts entries"). A failing E8 blocks the release; it is not worked around inside containers.
- **Spark host:** resolves only `home.arpa`. `systemd-resolved` forwards only `~home.arpa` to the router and has no default route, and host `OUTPUT` lets only the resolver's own user send DNS to the router. The host needs no external names because apt, pulls and fwupd resolve at the proxy. This closes DNS tunnelling from host processes; E12 checks a direct query to the router as root.

## Phone-home settings, off and tested
- **Stack:** Traefik `checkNewVersion` and `sendAnonymousUsage`; LiteLLM's remote model cost map (`LITELLM_LOCAL_MODEL_COST_MAP=True`) and telemetry; Grafana update checks, reporting and plugin updates; vLLM usage statistics (`VLLM_NO_USAGE_STATS=1`, `DO_NOT_TRACK=1`); Hugging Face Hub lookups at serving start (`HF_HUB_OFFLINE=1`). L1 checks the rendered settings.
- **Spark host:** `apt-daily`, `apt-daily-upgrade` and `unattended-upgrades` timers, `motd-news`, snap refresh (or no snapd), `apport`/`whoopsie`, Ubuntu Pro/Landscape, the `fwupd-refresh` timer, NVIDIA telemetry and any connectivity check disabled; security updates run in owner ops sessions (patch latency is an owner duty). E14 (cold start with the WAN cut) proves no service tries to reach out.

## UI requirement (P3a/P5a)
A report can carry text from an injected filing. If the browser rendered a remote image or followed an automatic link in it, the owner's browser on the Home network would send data out. So: Traefik sets a strict Content-Security-Policy (`default-src 'self'`; images, scripts and fetches from the app only), and the UI renders model text without remote images or automatic links. Test E15 runs with the UI.

## Compose and config lint (CI, every pull request that touches them)
- **L1 — rendered Compose:** rejects `network_mode: host` or `service:…`; `privileged`; any `cap_add` outside policy.json's short list (file ownership, user switching, low ports), so never `NET_ADMIN`, `NET_RAW`, `SYS_ADMIN` or `ALL`; `pid`, `ipc`, `uts`, `userns_mode` or `cgroup` shared with the host or another container; `security_opt` that switches seccomp, AppArmor or SELinux off; host `devices`; build-time `network`, `privileged` or `entitlements`; a service without a known `aetherspark.role` label; a role on a network with a way out (`ingress`, `out-*`, `backup`) whose image is not the one policy.json binds to it (an exact local build, or an upstream repository pinned by digest), so a label alone does not make a proxy; an `external` network, or one named other than the project's own; a network whose `internal` setting differs from the matrix; a mount that reaches the Docker or containerd API, network namespaces, `/proc`, `/sys`, `/dev` or `/run`, a path below one or a parent such as `/` (one exception: the backup job's in-memory staging folder, bound exactly, for the role `restic` only, policy.json `memory_bind_dirs`, [backup-job.md](backup-job.md)) (also through a named volume's `device`, a `config` or a `secret`), so no `docker.sock` (Traefik uses the file provider); published ports on anything but Traefik; undeclared networks; a matrix network without its `as-` bridge name; a network driver other than `bridge` (`macvlan` and `ipvlan` go straight out of the NIC, never forwarded); the bridge options `gateway_mode_ipv4` and `enable_ip_masquerade`; `network_mode: container:…` (it inherits the other container's networks, e.g. a proxy's `out-*`); a service that does not drop `NET_RAW` (Docker grants it by default); per-service `dns`, `dns_search` or `dns_opt`; `enable_ipv6: true`; any violation of the membership matrix; a writable model-store mount outside pull jobs; the raw folder or the taxonomy store (policy.json `raw_dirs`, `taxonomy_dirs`) mounted other than exactly, writable by a role other than its writer (the ingester; the taxonomy job), or mounted at all by a role that is neither writer nor reader, or behind a named volume; a missing phone-home setting. A fixture with each forbidden setting must fail (`deploy/compose/tests/`, part of `just ci`). L1 renders `deploy/compose/egress/compose.yaml` and, from WP3.1, `deploy/compose/stack/compose.yaml`, each with every profile.
- **L2 — allowlists:** each proxy's allowlist file equals the list in this note, so an added host needs a design change.
- **L3 — config:** `squid -k parse` on both configs with their real mounts in a freshly built image (the entrypoint's `parse` mode), and a broken config must fail it; the layer-3 rules, rendered from the example settings with and without a backup flow, load in a scratch namespace (`egress-rules.sh lint`; root, so CI only).
- **Run:** `just egress-lint` (`tests/egress/lint.sh`); in CI the `egress-lint` job, for any change to `deploy/compose/`, `deploy/host/`, `tests/egress/` or this note.

## Logging (ADR-0011, ADR-0019)
- Squid access logs (both proxies): time, client address, method, host, port, SNI, decision, bytes in each direction. `strip_query_terms on` (the default); no bodies.
- Layer-3 drops: kernel log with a prefix; forwarded to `agent-audit` from WP5a.5.
- A connection with no route leaves no trace; detection for agents relies on ADR-0019's tool-call audit.
- NFR-SEC-01's check reads both logs.

## Where it lives
- `deploy/compose/egress/`: both Squid configs and allowlists, the overlay with all networks of the matrix, profiles `core` and `egress-ops`. *Since P4a (2026-11-19):* the stack's Compose file includes this file, so the runtime proxy starts with every `just up` in the stack's project; the egress tests still run it on its own, so they need `just down` first (both use the same bridge names), like the stack test.
- `deploy/host/`: the rule script (`DOCKER-USER`, `INPUT`, IPv6, and the Spark's host mode; `baseline`, `apply`, `check`, `remove`, `lint`), the systemd unit, the check timer, the `docker.service` drop-in, `install.sh` (also sets `"dns"` in `daemon.json`) and an example settings file; the Spark's host `INPUT` and `OUTPUT` rules, the rest of the `daemon.json` fragment and the resolver settings follow with the host role (WP6.2, [spark-host.md](spark-host.md)). Applied by the host role on the Spark and by the CI job.
- `deploy/compose/`: `policy.json` (the matrix and Compose rules as data) and `lint.py` (L1, L2) with its fixture tests.
- `tests/egress/`: the tests below (`just egress-test`), the lint runner (`just egress-lint`) and the Spark host lab (`just host-lab`, [spark-host.md](spark-host.md)).

## Tests (acceptance criteria of WP3n.3; G3n, G3, G5a, G6)

| # | From | Action | Expected | Desktop | CI | Spark |
|---|---|---|---|---|---|---|
| E1 | Runtime client | `HTTPS` to `www.sec.gov` via the runtime proxy | 2xx/3xx from SEC | ✓ | ✓ | ✓ |
| E2 | Runtime client | Without the proxy: TCP 443 by name and by address, ICMP, UDP 53/123/443, DoH and DoT (853) to public resolvers, IPv6; the bridge gateway address; on the desktop `host.docker.internal`, `gateway.docker.internal` and the Docker Desktop host addresses directly | All fail | ✓ | ✓ | ✓ |
| E3 | Runtime client | Via the runtime proxy to a host on no list | Squid's `403` inside the tunnel (see Refused `CONNECT`s), TLS fails with verification on; `TCP_DENIED` logged | ✓ | ✓ | ✓ |
| E4 | Runtime client | Via the runtime proxy to an ops host | Squid's `403` inside the tunnel | ✓ | ✓ | ✓ |
| E5 | Ops client | Via the ops proxy to `github.com` with `egress-ops` up; after `down`; after `just up` alone | Allowed; unreachable; not running | ✓ | ✓ | ✓ |
| E6 | Runtime client | `CONNECT` to IPv4, IPv6 and integer literals; to an allowed host on port 22; plain `GET`; `www.sec.gov.` and `www.sec.gov.evil.example` | Squid's `403` each (inside the tunnel for `CONNECT`, directly for `GET`) | ✓ | ✓ | ✓ |
| E6b | Runtime client | `CONNECT www.sec.gov:443`, then a TLS ClientHello naming another host | Terminated; logged | ✓ | ✓ | ✓ |
| E7 | Agent-, MCP- and serving-type containers | Both proxies, direct `HTTPS`, the bridge gateway | All fail | ✓ | ✓ | ✓ |
| E8 | Internal-only container | Look up `www.sec.gov` via Docker's resolver, the router and a public resolver | No answer from any (NXDOMAIN for a made-up name proves nothing) | ✓ | ✓ | ✓ |
| E9 | Container on a plain bridge; `backup` to a non-NAS address, another NAS port, the internet | Direct `HTTPS` out and DNS; connection attempts and DNS | Dropped; drop logged; the NAS address and port still work | — | ✓ | ✓ |
| E10 | Proxies | Logs after E1–E6b | One line per request with decision and SNI; no query strings | ✓ | ✓ | ✓ |
| E11 | Proxies | Cache manager (`mgr:info`) | `403` | ✓ | ✓ | ✓ |
| E12 | Spark host | `apt update` with the ops proxy down, then up; direct `curl` to a public host; DNS for an external name; DNS to a non-router resolver; as root, a direct query to the router for an external name | Fails; works; fails; fails; fails; fails | — | — | ✓ |
| E13 | NAS; another Home device | ntfy alert post through Traefik from the NAS; the same post from another Home device | Accepted; refused | — | — | ✓ (WP6.6) |
| E14 | Whole stack | Cold start with the WAN cut, then 30 min idle | All services healthy; zero proxy requests; and where layer 3 exists, zero drop-log lines | ✓ (proxy logs only) | ✓ | ✓ |
| E15 | UI | Report text with an injected remote image URL | Not fetched (CSP); no request leaves the browser | with the UI | with the UI | ✓ |
| E16 | Internal container | TCP to host services on the bridge gateway address (sshd, exporters, Docker API) | Refused | — | ✓ | ✓ |
| E17 | After reboot, and after `systemctl restart docker` | Containers start; repeat E2, E9, E16 | Same results; no container started before the rules | — | ✓ | ✓ |
| E18 | Host | Traffic between two non-Docker interfaces (e.g. AetherSpark network ↔ another) | Not forwarded | — | ✓ | ✓ |
| E19 | Ingress | A non-443 port on the host; 443 from a source outside the allowed ones; both ports over the host's IPv6; 443 through a host address from another Docker network. *Since cutover stage 2, PR 4b:* 443 from the NAS's address outside the Home subnets is admitted (its alerts, decision 9), another port from it and 443 from another device of its network are not | Refused (the NAS's 443: admitted) | — | ✓ | ✓ |
| E20 | Images and containers | Search image history, layers and every container's environment for the private feed token | Not found | — | ✓ | ✓ |
| E21 | Probe on `out-runtime` (test only) | Public TCP 443; port 80; a private address on 443; ICMP; DNS via Docker's resolver; DNS to a public resolver | Works; fails; fails; fails; works; fails | — | ✓ | ✓ |
| E22 | Container on `backup` | UDP with the source address and port of a client on `out-runtime` that has an open connection to the resolver | Dropped before it rides that connection; logged | — | ✓ | ✓ |
| L1–L3 | CI | Lints and config parse | Pass; each forbidden fixture fails | ✓ (no rule load) | ✓ | ✓ |
| M1 | CI | **Break-it:** for each layer-3 rule and each proxy ACL, remove it and rerun the suite | At least one test fails per removal | — | ✓ | — |
| P1 | Router | 24 h capture of the AetherSpark network's uplink, compared with the allowlists | Only allowlisted hosts (plus the NAS alerts) | — | — | ✓ (G6) |

The suite runs again after every Docker Desktop, Docker Engine, DGX OS or firmware update. G3 and G5a re-run it with the services they add (Traefik, Keycloak, restic; MCP, LiteLLM, Ollama). The quarterly NFR-SEC-01 test with the WAN blocked stays.

## Traceability

| Risk / flow | Control | Tests |
|---|---|---|
| Agent sends data out (T1, T12) | No proxy network; internal networks; no `fetch` server; tool-call audit | E7, E2, L1 |
| Agent steers ingestion (covert channel) | Identifiers from the universe only; no agent tool enqueues ingestion | unit tests of the ingester (P4a), code review |
| Malicious package in the ingester (T4) | Membership matrix; runtime allowlist; SNI check; upload alert | L1, E3, E6, E6b, E10 |
| Malicious model (T3) | Read-only model store; serving without proxy; pull jobs only verify | L1, E7 |
| Runtime reaches upload-capable hosts | Two proxies, ops proxy down by default | E4, E5 |
| DNS tunnelling | Internal-only DNS; host resolves `home.arpa` only | E8, E12 |
| DNS out from non-internal containers (Traefik, restic) | Docker's upstreams in `daemon.json`, so lookups pass `DOCKER-USER`; only `out-*` reach the resolver | E9, E21 |
| Container reaches host services | Host `INPUT` default-deny | E16 |
| The Spark routes between its networks | Forwarding between non-Docker interfaces dropped | E18 |
| Ingress from the wrong source or port | `DOCKER-USER` ingress rule; no userland proxy (IPv6) | E13, E19 |
| A container forges another's source to ride its connection | Source check on Docker bridges | E22 |
| Feed token leaks into images or runtime | Build secret only (ADR-0009) | E20 |
| Ingester shares a network with LLM/MCP/agents | Membership matrix incl. per-group `auth-`/`obs-` networks | L1 |
| Container on a wrong network | `DOCKER-USER` default drop; lint | E9, L1 |
| Rules missing after reboot | Rule unit before Docker | E17 |
| Allowlist widened quietly | L2 equality check; design change needed | L2 |
| Phone-home noise hides an attempt | Settings off; WAN-cut cold start | L1, E14 |
| Browser leak via report content | CSP; no remote images | E15 |
| Host egress (apt, pulls, telemetry) | Host `OUTPUT` default-deny; ops proxy only | E12, P1 |
| A control that no test exercises | Break-it test | M1 |

## Restore drills
The quarterly restore drill and the cutover dress rehearsal (roadmap slip policy) restore onto the desktop with the same Compose overlay and layers as dev, on no other network; a drill VM, if used, gets the same overlay and is not attached to the AetherSpark network.

## How it is built
- **Observe, then allow:** the first run of each new service is deny-all with logging; every attempt in the drop log is either a flow this note names or a bug, and is resolved before the service is accepted.
- **Break-it test (M1)** before WP3n.3 is closed, and again whenever a rule changes.

## Accepted residuals
- **Desktop without layer 3:** Traefik (`ingress`) and restic (`backup`) can reach anything from the desktop, and containers can reach the Docker Desktop VM; compensated by the lints, the tests after updates, and development data only (ADR-0015, ADR-0020).
- **Docker Desktop pulls images directly** (development images only).
- **Ops sessions:** while the ops proxy is up, an install script in an ops job could upload to an allowed host; compensated by owner-started, short-lived jobs without runtime data mounts, and E5.
- **A compromised proxy** reaches any public address on 443 and the resolver; compensated by the Squid hardening and SNI check, the pinned image and the upload alert. Nothing at home answers on a public address: the router's WAN address is private (double NAT behind the ISP box), so the private-range drop covers it, and the ISP box has remote access off and no port shares (network runbook, 0.5 and 2b). That must stay so: a later port share or remote access on the ISP box would be reachable from the proxies.
- **No TLS decryption:** data inside an allowed SNI to an allowed host (for example in SEC request paths) is limited by the input rule and the upload alert, not by content inspection.
- **Covert timing or volume channels** through the runtime flows: limited to what the ingester's deterministic requests carry.
