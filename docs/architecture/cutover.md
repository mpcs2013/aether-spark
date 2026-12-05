# Cutover to the Spark (P6) — design

- **Status:** Accepted in its decisions (the owner, 2026-12-04); the steps come with the pull requests below and the runbook `docs/runbooks/cutover.md` (stage 1).
- **Roadmap:** P6, WP6.4–WP6.6 and Gate G6 ([03-roadmap.md](../03-roadmap.md)). WP6.1–WP6.3 are done: the host has run the role since 2026-11-07 ([spark-host.md](spark-host.md)).

## In plain words
The stack moves from the desktop to the Spark in two stages. **Stage 1** starts the same stack on the Spark, under its own names (`*.aether.home.arpa`), its own certificate authority and its own secrets, next to the desktop's, which stays the system of record with its backups. **Stage 2** moves the backups to the Spark, adds the alerts, and then the desktop's stack stops being the main one. Development stays on the desktop throughout ([spark-host.md](spark-host.md)).

The roadmap planned the cutover as "a deployment, not a project". A review of the documents on 2026-12-04 found it was not yet: the host role, the boot service, the Spark's settings, two-key sealing and the Spark's memory limits were described but not built. The two stages let the Spark work after about two weeks instead of waiting for the slower backup work.

## Concepts
- **System of record.** The one copy that counts when two disagree. In stage 1 that is the desktop: the Spark may be wiped and set up again at no cost.
- **A system account.** A Linux account for a program, not a person: no password, no login shell, no home of its own to log in to. The stack's containers run as this account, so a process that escapes a container holds only this account's rights.
- **Why the account is not in the `docker` group.** Membership in `docker` is the same as root (it can start a container that mounts `/`). So Docker is driven by a root-owned service, and the account only owns the files the containers write.
- **Two-key sealing.** Each secret file is encrypted so that either of two keys opens it: the Spark's own key (on its disk, root only) and a recovery key kept off-line by the owner. Losing the Spark loses no secret; finding the recovery key is the only way in without the Spark.

## Decisions
### The owner's (2026-12-04)
1. **Two stages,** as above.
2. **D1, the data:** loaded fresh on the Spark, not copied. After 4c2 merges, the SEC walk (about 5 hours on the desktop) and the load (about 5 hours) run on the Spark as two heavy jobs at night, each announced to the home infrastructure first (door open, stop at 28 °C at the intake). Until then the stack runs without the ingester, which stays off until the SEC contact is entered, as on the desktop.
   - *Why not a copy:* it needs a restore path for the data stores that does not exist yet (their backup waits for a request to the home infrastructure, [data-plane.md](data-plane.md)), plus a copy of the 42 GB raw folder (26,704 files on 2026-12-04). A fresh load needs no new tooling and is the strongest test that the Spark runs the whole pipeline.
3. **D2, production secrets:** sealed to two keys, the Spark's host key and a new off-line recovery key the owner keeps with the recovery sheet, as ADR-0010 change 1 always said. The Spark generates its own values: nothing sealed on the desktop is used there ([secrets.md](../runbooks/secrets.md)). The sealed store is `/srv/aetherspark/secrets`, the path the code uses; ADR-0010's table said `/srv/secrets/prod/` (its note of 2026-12-04).

### Technical (told to the owner on 2026-12-04, recorded here for review)
4. **The stack's account:** `aetherspark`, a system account with its own group, no login and no `docker` membership. Compose runs the containers as its uid and gid (`AETHERSPARK_UID`, `AETHERSPARK_GID`), as it runs them as the WSL user on the desktop.
5. **Started at boot by a root-owned systemd service** (`aetherspark-stack.service`) that runs `deploy/compose/stack/up.sh` from the release checkout `/opt/aetherspark`, after Docker and the egress rules. `just` is not installed on the Spark and is not needed.
6. **Folders, made by the host role** (they were described as "made by its host role" but were not):

   | Folder | Owner, mode | For |
   |---|---|---|
   | `/srv/raw` | `aetherspark`, 0750 | the ingester's downloads ([data-plane.md](data-plane.md) decision 9) |
   | `/srv/taxonomies` | `aetherspark`, 0750 | the taxonomy store ([taxonomies.md](../runbooks/taxonomies.md)) |
   | `/srv/aetherspark/secrets` | root, 0700 | the sealed store (D2) |
   | `/srv/aetherspark/packages` | root, 0755 | the local package feed |
   | `/run/aetherspark/secrets` | `aetherspark`, 0700, tmpfs | the opened values (ADR-0010 note of 2026-11-04); made at every boot |

7. **The Spark's settings** in one root-only file, `/etc/aetherspark/stack.env` (0600), **written by the host role from `host.yml`**, so the owner keeps no second file (PR 2):
   - `AETHERSPARK_PLACE=home.arpa`;
   - `AETHERSPARK_ADMIN_SOURCE`: the admin desktop's address, which `host.yml` already holds;
   - `AETHERSPARK_PUBLISH_ADDRESS`: the Spark's own address on the AetherSpark network, a new `host.yml` key;
   - the stack account's uid and gid;
   - the store, key and in-memory paths, the package feed, the raw and taxonomy folders, `AETHERSPARK_BACKUP_HOST=aetherspark-spark` and the backup's day marker `/srv/aetherspark/backup-last` (a service has no `HOME`; added after the first session, 2026-12-05);
   - `AETHERSPARK_SECRETS_RECIPIENTS`: the recovery key's public half, which the role writes from `host.yml` to `/etc/aetherspark/age/recovery.pub`. Its private half never reaches the Spark.

   Addresses stay in the owner's local settings (`.local.ref/spark/`), never in the repository. The boot service reads this file; `up.sh` refuses to start for `home.arpa` without the admin source, as today.
8. **Memory limits:** a Spark overlay file applies the planned budget ([c4.md](c4.md)): Postgres 10 GB, ClickHouse 12 GB, the platform services 8 GB together. The model server's share (`--gpu-memory-utilization`) comes with WP5b.1.
9. **A new certificate authority** for `aether.home.arpa` (`just ca init` with `AETHERSPARK_PLACE=home.arpa`). Its root goes into the owner's browsers; its root key leaves the volume into the production store, sealed to both keys.
10. **Keycloak starts fresh** from the realm in the repository. The owner registers the security keys again in the stage 1 session: a security key is bound to the address it was registered at, and the address changes from `auth.aether.localhost` to `auth.aether.home.arpa`, so the desktop's registration cannot be carried over.

### Open, settled in the pull request named
- **Where Keycloak's tool runs on the Spark (PR 4; the owner's decision D3, 2026-12-04).** On the desktop, `up.sh` runs `admin.py apply` from WSL through Traefik's published port. On the Spark, Docker forwards that connection into Traefik's container, and the host may reach only the ops proxy and the telemetry collector among the containers (host flows H7 and H8, [spark-host.md](spark-host.md)).
  - *Decided:* a host flow H12, from root only, to Traefik's fixed address on `ingress`, TCP 443, like H7. The admin route then admits the owner's desktop and the host itself, as the desktop admits the host today.
  - *Not chosen:* a one-off tool container on `ingress`. It would need Python in an image of AetherSpark's, the CA root and the right secret files mounted in, and an interactive prompt for `setup`.
- **Images on the Spark are built only in the owner's sessions (PR 4).** `up.sh` builds every image at each start, through Docker Desktop's network on the desktop. On the Spark a build reaches the internet only through the ops proxy. So the build becomes a command of its own for the session, and on the Spark the boot service starts only images that are already built; it refuses, naming the image, if one is missing.
  - *How builds reach the proxy (the owner's decision D4, 2026-12-04):* Docker's own builder, with each build step in the host's network, where host flow H7 lets root reach the ops proxy and nothing else outside; image pulls already go through the proxy.
  - *Not chosen:* the `buildx` builder container on `egress-ops` that [egress.md](egress.md) planned. It runs privileged, and its pinned upstream image carried 49 Critical and High findings with fixes available (v0.34.2; 21 in the newest release), scanned 2026-12-04.
  - *Accepted:* build steps can also reach the host's own loopback services (the metrics exporter) and Traefik's admin route through H12, which still needs Keycloak's admin login.
  - *To confirm in the session:* that Docker's builder fetches `ADD` downloads through the daemon's proxy, and that Compose allows host-network builds there. If either fails, the fallback for that session is the builder container with dated exceptions.
- **The CPU/GPU parity test** that WP6.4 asks to re-run on Blackwell (ADR-0014) does not exist yet; it comes with the first GPU data work, not with stage 1.

## Stage 1 — the stack on the Spark
### Pull requests, in order
1. This design note, ADR-0010's note and the runbook index (documents only).
2. **The host role:** the account, the folders, the in-memory folder at boot, the boot service, the settings file's check (present, root-only, the required keys set), Docker's `userland-proxy: false`; the host-role test covers each.
3. **Two-key sealing:** the secret store seals to every recipient listed for the place (the host key and the recovery key on the Spark; the dev key alone on the desktop), and `unseal` runs as root and gives the opened files to the stack's account; tests for both.
4. **The Spark overlay:** the memory limits, the session's build command and Keycloak's tool on the Spark (H12), all above.
5. **The stage 1 runbook** `docs/runbooks/cutover.md`.

PRs 3 and 4 change the stack and get the desktop stack test; PR 2 gets the host-role test, PR 4 also the host lab.

### The session (the runbook gives the commands)
1. On the desktop: the release tag signed and verified; the recovery key created and its copy stored with the recovery sheet.
2. On the Spark: the role at that tag (account, folders, boot service), the settings file from the owner's site folder.
3. The images built on the Spark from the tag, with the package feed token as a build secret in this session only (WP6.4, ADR-0009 amendment 1).
4. The secrets generated and sealed on the Spark; the CA created; `up.sh` by the boot service; every service healthy.
5. Keycloak's setup with its tool (where it runs: see Open above); the owner's first sign-in from the desktop's browser with a security key, as on 2026-11-08.
6. The checks: the stack's C6 egress checks on the Spark, the host's checks, the 443 allow test by the home infrastructure.

### What stage 1 does not do
No backup from the Spark, no alerts, no data; the desktop keeps its stack, its backups and its role as the system of record.

### Tests in stage 1
- **NFR-OPS-01** on the Spark: the full stack from zero with one command, here the boot service.
- **C6** (the stack's own services' egress) on the Spark, as [compose-base.md](compose-base.md) plans for the first deployment.
- **The host suite** after the role's run (S1–S12 and E12, E14, E17, E18, [spark-host.md](spark-host.md)).
- Gate G6's other items wait for stage 2: the 24-hour router capture (P1), E13 (the NAS's alerts), NFR-OPS-03 (the restore drill on the Spark); NFR-OPS-05's load test is P7's.

## Stage 2 — backups, alerts, and the Spark as system of record (January)
Planned when stage 1 runs; the parts already known:
- **WP6.6:** the Spark's repository and login on the NAS; TLS to the backup service with a certificate from the Spark's CA (90 days, the NAS makes the key and the request, installed by hand; agreed in exchange A-012); the nightly timer at 02:00; the desktop-phase binding removed only after the workstation backup holds the desktop's local-only data (ADR-0013 amendment 5; the owner's step 12 in [nas-setup.md](../runbooks/nas-setup.md) is still in progress).
- **The data stores' backup** (`pg_dump`, ClickHouse `BACKUP`), after its request to the home infrastructure.
- **Alerts:** the notification service and the phone delivery decision (ADR-0011 change 3), then the NAS's alerts to it (A-012 requirement 16, test E13).
- **The home infrastructure's steps** "by cutover" in A-012: requirements 7, 8, 10, 12, 15, 16 and 19 (the UPS's shutdown signal).
- **Then** the desktop's stack stops being the main one; the quarterly drill moves to the Spark ([backup-job.md](backup-job.md)).

## The home infrastructure
Stage 1 needs from it only the 443 allow test once Traefik listens; everything else in A-012 marked "by cutover" belongs to stage 2. The stage 1 date is announced in A-012 at least seven days ahead (target: the weekend of 2026-12-19/20, announced by 2026-12-12 only if PRs 1–3 are merged by then; otherwise early January).

## Document changes (this pull request)
- **ADR-0010:** a note on the production store's path and the recovery key.
- **Runbook index:** `cutover.md` moves from planned to "with P6 stage 1".
