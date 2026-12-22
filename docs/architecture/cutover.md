# Cutover to the Spark (P6) — design

- **Status:** Stage 1 accepted (the owner, 2026-12-04) and run (2026-12-05, `docs/runbooks/cutover.md`). Stage 2: the owner's decisions S1–S4 of 2026-12-10; its technical decisions are proposed for review in this note's stage 2 pull request.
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
Planned 2026-12-10, after stage 1 ran (2026-12-05) and the Spark loaded its data (2026-12-08 to 12-10, [data-plane.md](data-plane.md)).

### In plain words
Today the Spark runs everything, but nothing on it is backed up and nobody hears when something breaks; the desktop is still the copy that counts. Stage 2 changes that: every night at 02:00 the Spark sends an encrypted backup of its stack **and its databases** to the NAS, over an encrypted connection; a small check every five minutes notices a full disk, a missing backup, an expiring certificate or a stopped service and posts a short message to a notification page on the Spark, which the NAS also uses for its own alarms. Then the Spark becomes the copy that counts, and the desktop goes back to being a development machine.

### Concepts
- **A timer** (systemd): the operating system starts a job at a set time, and after a boot it catches up a run the Spark missed while it was off.
- **A certificate request (CSR):** the NAS makes its own key, keeps it, and sends only a request with its public half; the Spark's certificate authority signs it. The private key never leaves the NAS.
- **ntfy:** a small self-hosted notification service. Programs post a short message to a *topic*; a browser tab or a phone app subscribed to the topic shows it.
- **A database dump / ClickHouse backup:** a consistent copy of a database taken while it runs, which can be loaded into an empty one.

### The owner's decisions (2026-12-10)
1. **S1, the data stores are backed up.** Each nightly snapshot of the Spark also holds a dump of the data Postgres and a ClickHouse backup. The raw SEC downloads (about 42 GB) and the taxonomy store are not: they are fetched again from their sources (the Spark's first walk and load took about 5 hours together). Measured 2026-12-10 on the desktop: data Postgres 26 MB, ClickHouse 0.6 GB on disk. Requested from the home infrastructure in A-012 (2026-12-10).
2. **S2, the date:** the session on the weekend of 2027-01-16/17, reserve 2027-01-23/24, announced in A-012 by 2027-01-08 (seven days ahead, requirement 18).
3. **S3, the Spark's own alerts are a small health check,** not yet the Grafana stack of WP3.2, which was planned but never built and replaces the check when it comes (ADR-0011 change 3, a dated note).
4. **S4, no phone delivery yet.** Alerts are read in the desktop's browser; the NAS keeps mailing its own failures, as today. When the owner wants them on the phone (Android), the ntfy app connects to the Spark directly on the home network, with no outside relay; away from home only the NAS's email reaches the owner.

### Technical decisions (for review)
*Reviewed 2026-12-10 by the architecture and security reviewers (CONSISTENT WITH FIXES; GO WITH FIXES); their fixes are folded in below.*

5. **The nightly run:** a root-owned systemd timer on the Spark, `aetherspark-backup.timer`, at 02:00 with catch-up after a missed run (`Persistent=true`), runs `deploy/backup/backup.sh run` with the Spark's settings.
   - **Order:** its unit runs only after the boot service (`After=`, `Requisite=aetherspark-stack.service`) and waits until the stack is healthy, so a catch-up at boot never races `up.sh`.
   - **One at a time:** `up.sh` and every `backup.sh` command take one lock (`flock`), so the timer, a snapshot by hand and a restore never overlap (one run's cleanup would empty another's staging folder).
   - **Run as root,** the job gives the staging folder to the stack's account, as `unseal` gives the secrets folder, since the job's containers run as that account.
   - On the Spark `up.sh` no longer runs the daily backup (the line `up: the backup failed` at every start ends); on the desktop nothing changes. One snapshot a night stays inside the NAS's guard (3 in 26 hours), with room for one by hand before an upgrade.
   - *As built in PR 2b (2026-12-19):* the lock is `stack.lock` next to the secrets folder; a second backup or restore is refused at once, while `up.sh` waits up to 30 minutes for a running one. **Found in the design check:** the Spark's sealed store and package feed are root's (0700 and root-owned files), so the job's containers, as the stack's account, could not have read them: the Spark's first run would have failed. The job now copies both into its staging folder for each run and gives it to the stack's account (the owner's decision of 2026-12-19); the files are sealed or public, and the snapshot's paths are unchanged.
6. **TLS to the backup service:** restic reaches it by name, `backup.aether.home.arpa`, pinned to the NAS's address in the job's own hosts entry (the `backup` network has no name lookups, by design), and trusts only the Spark's root (`--cacert`). A certificate under another name or root fails the run. The NAS's address is now needed in three places (this hosts entry, the host firewall's, ntfy's admitted senders): the host role writes all three from `host.yml`. Each run also records the end date of the certificate the NAS actually serves, for the health check.
   - *As built in PR 2b (2026-12-19):* a second repository file, `backup-repository-tls`, built from the same entered values with `https`; the owner enters `backup.aether.home.arpa:<port>` as the address on the Spark. The hosts entry is Compose's `extra_hosts` on the job's two services, from `host.yml`'s `spark_host_nas_addr` (the role writes `AETHERSPARK_BACKUP_TARGET_ADDRESS` into `stack.env`); without it the name points at a documentation address and the run fails closed. The host firewall still takes the NAS's address from `egress-rules.env`, and ntfy's comes with PR 4. A machine without its CA yet takes the owner's root certificate (`AETHERSPARK_BACKUP_ROOT_FILE`). **Moved to PR 4:** recording the end date of the certificate the NAS serves, with the health check that reads it.
7. **The NAS's certificate:** a provisioner of its own kind in the Spark's CA, `nas-backup`, unlike the services' (one per service, 24 hours, a certificate volume each):
   - its template fixes the name `backup.aether.home.arpa` whatever the request asks; server use only; 90 days fixed (A-012, 2026-11-06); no renewal through the CA; only P-256 or RSA keys of at least 2048 bits; no volume and no bootstrap;
   - the ACME provisioner (Traefik's) is denied that name, so only `nas-backup` can issue the certificate restic trusts;
   - its password is a generated secret sealed to both keys and opened only for the signing (`unseal --only`), never at boot;
   - **`ca.py sign-request nas-backup <file>`** signs the request the owner brings and prints the request's public-key SHA-256 (the home infrastructure compares it with the NAS's before installing, against a request swapped on the way), the end date and the root's fingerprint for A-012. The key stays on the NAS; renewal (about every 60 days, when the NAS's own alert fires) is the same command with a new request and a new key.
   - *As built in PR 2a (2026-12-19), where it differs from the above:*
     - **The password is sealed outside the manifest,** as the root key is (`step-ca-nas-backup.age`), not as a manifest secret opened with `unseal --only`. Every `unseal` opens all manifest secrets, the boot service's included, so a manifest entry would be open at every boot. `ca configure` generates it, seals it to both keys before `ca.json` names its key, and keeps both while both are there; a pending file left by an interrupted `configure` makes a new pair. `sign-request` alone opens it, into the signing container's memory over a pipe, with the CA volume read-only. The backup copies it with the store; the restore brings it back.
     - **What this does not cover** (security review, 2026-12-19; threat model T18): the boot service holds the host key that also opens this file, and `step-ca-password` with the intermediate key can sign the NAS's name without any provisioner. So `nas-backup` is the only provisioner that issues the name, not the only way: root on the Spark, or the stack's account with the CA volume and the unsealed secrets, could. Accepted, with restic's own encryption and the append-only backup service as the limits.
     - **Traefik's provisioner refuses the name through its template, not a policy.** step-ca 0.30.2 ignores a provisioner's own policy in `ca.json` (compose-base.md, as built 3, corrected the same day). The ACME provisioner's template fails for the NAS's name and for any name that is not one label under the suffix.
     - **The key type is checked by `sign-request`** before anything is signed. step-ca itself refuses RSA under 2048 bits, but it signs P-384. The template sets the key usage by the key's type (RSA also gets key encipherment), and step-ca signs online through the stack's `pki` network.
     - **What it writes:** next to the request, the certificate with the intermediate (what the NAS serves) and the root. It writes nothing when either file exists, and it checks what step-ca signed (the one name, server use, 90 days, the request's key) before it writes.
8. **The data stores in the job,** on the Spark only (the desktop-phase repository keeps its four paths, A-015 condition c):
   - **data Postgres:** `pg_dump` in custom format, run inside `postgres-data` over its local socket by the **backup reader** role that [data-plane.md](data-plane.md) planned (read-only on every schema, its own generated secret), streamed into the staging folder;
   - **ClickHouse:** `BACKUP DATABASE research, DATABASE meta` as the migration owner (granted `BACKUP` on both, loopback only as today) to a named volume of its own, `clickhouse-backup`, the only path allowed in ClickHouse's backup configuration. The job's file-copy container (`backup-files`, no network) copies it into the staging folder and empties it. Plaintext on the Spark's disk is no new exposure: the live data is on the same disk. A bind of the staging folder into ClickHouse was rejected: the folder exists only during a run, the lint allows `/run` binds to the backup role alone, and ClickHouse would see the Keycloak dump;
   - **the taxonomy store's `MANIFEST.sha256`** (22 kB) as a file: the trust-on-first-use anchor of [egress.md](egress.md). The raw files' checksums are already in the data Postgres (each job's contract names its files with their SHA-256), so the dump carries them;
   - **consistency:** the pipeline and the ingester are stopped for the minutes of the dumps (the pipeline hands its job back on stop) and started again, as step-ca is; the daily walk is at 04:00. The job writes each store's row counts into the snapshot;
   - **checks before the upload:** every new path non-empty and ClickHouse's backup metadata present;
   - **restore** before the migration step, as Keycloak's dump is loaded before Keycloak starts: a restore mode of `postgres-data`'s start makes the roles and an empty database, then `pg_restore --no-owner --single-transaction --exit-on-error` as the migration owner (never a superuser; without `--no-acl`, found in the design check below); ClickHouse `RESTORE` of `research` and `meta`, into empty databases only. The normal start then runs the migrations, which must change nothing, and the counts are compared. A snapshot is code for the restore: after an incident the rule of [backup-job.md](backup-job.md) holds (an explicit ID, checked against the NAS's arrival times);
   - new paths in each snapshot, named in A-012 with the formal notice; the staging folder needs about 0.7 GB of memory today.
   - *Found in the design check (2026-12-20), the owner's decision of that day:*
     - **The restore keeps the dump's rights.** `--no-acl` would drop every GRANT and default privilege the migrations made (0001's default privileges, 0004's column rights), and the migrations, recorded as applied, would not run again: the ingester and the pipeline would lose their rights. A throw-away round trip on the pinned Postgres 18.7 proved it: with `--no-acl` 25 lines of the rights differ, without it the checks before and after are identical. So the restore runs `pg_restore --no-owner --single-transaction --exit-on-error` as `data_owner`, after the restore mode has made every role. `--no-owner` makes `data_owner` the owner of every restored object, as it is of the original (the `public` schema stays `pg_database_owner`'s).
     - **The backup reader** is `backup_reader`, with the built-in `pg_read_all_data` (SELECT on every table, view and sequence, USAGE on every schema; it bypasses no row-level security) and `CONNECT` on `research`, signing in only on the container's socket. No table has row-level security, and the job refuses a snapshot if one has; `pg_dump` itself keeps row security on for its reader and fails rather than skip rows.
     - **ClickHouse 26.8's rights,** tried on the pinned image: `BACKUP` to a disk needs `BACKUP` on each database and `WRITE ON DISK`, `RESTORE` needs `READ ON DISK`. Neither can be limited to one disk: every filtered form was accepted and then refused at backup time. The limit is the server's `backups.allowed_disk` (the backup disk only; another disk and a path that leaves it are refused); `File()` needs `WRITE ON FILE`, which nobody holds; ClickHouse refuses a `RESTORE` into a table with data. 3a grants `WRITE ON DISK`, 3b `READ ON DISK`.
     - **The quiet minutes:** besides the pipeline and the ingester, no owner command writes the stores meanwhile: the job holds the owner commands' lock (`reload`, `retry-failed`, the consistency check, and now the filers backfill, which had not taken it). The stopped writers are listed beside the shared lock, so a run after a killed job starts them first, as the same containers; a failed run starts them again and empties ClickHouse's backup volume on any exit.
     - **Built in two pull requests:** 3a the backup side, 3b the restore. They share one contract, [backup-job.md](backup-job.md) ("The data stores in the snapshot"): the paths, the files and the `checks.tsv` format. 3b's CI restores the snapshot the same stack test made with 3a's job, never a fixture.
   - *Acceptance criteria* (the owner's review of 2026-12-20):
     - **3a:** each Spark snapshot holds the three new paths with the contract's files; the data Postgres's checks count every table's rows as its migration owner does, and its rights name the pipeline's and the ingester's and nothing for PUBLIC; ClickHouse's checks count every table's rows as its server does; the backup volume is empty after every run; the writers run as before the job, after a failed run and after a killed one; no owner command runs during the dumps; the job refuses a store with row-level security, a missing taxonomy manifest and too little room in memory, and prints the staging folder's peak (stack test B1, B5; `test_backup_sh.py`).
     - **3b:** the restore refuses a non-empty store; it loads the dump as `data_owner` after checking the dump's list of entries against an allow-list (schemas, tables, sequences, indexes, constraints, views, their data and rights; no extension, function, trigger, event trigger, foreign server or other entry type), then lets the migrations run and requires 0 applied in both stores; it compares `checks.tsv` after the restore with the snapshot's, line by line (rows, checksums, every right including PUBLIC, row security 0; ClickHouse rows and sums); the ingester writes and the pipeline reads and updates as before (in transactions rolled back), the backup reader writes nothing; the pipeline and the ingester reach healthy after `just up` (stack test B6).
     - **Snapshot provenance:** a snapshot is code for the restore. restic's authenticated encryption shows only that a holder of one of the repository's keys wrote it, and a compromised Spark holds one; the explicit-snapshot rule alone does not show that a snapshot is genuine. After an incident a snapshot is accepted only when the owner names it and the home infrastructure's records show that the NAS received it before the incident began (A-012 requirement 13; [backup-job.md](backup-job.md), Restore). The restore never runs as a superuser and refuses entries outside the allow-list, so the code a forged dump could carry is limited to what `data_owner` may do in `research`; PostgreSQL's warning that a dump can run code chosen by the source's superusers stays the reason for both rules.
     - *As built in PR 3b (2026-12-22):* the criteria above, in [backup-job.md](backup-job.md) ("Their restore"). Two things beyond them came from the local test against the stores' own images:
       - **The allow-list goes by system catalog as well as type.** Each line of `pg_restore -l` names the catalog its object lives in, so a constraint trigger cannot pass as a constraint.
       - **The job waits for each store's ready file, not its health status.** A restore can outlast the health check's 60-second start period, which would mark the store unhealthy for a while although it then gets ready.
     - **Memory:** the job measures the staging folder's peak at every run (the dumps held once in memory; ClickHouse's backup goes to its volume on disk first, then into memory, and the volume is emptied); it wants twice the stores' size on disk free before it stops anything. The real figure comes from the desktop's stores before the formal notice and from the Spark's first run in the session, and is recorded here then; 0.7 GB stays an estimate until then.
9. **ntfy** as a stack service (pinned and scanned like every image; built from its tagged source if the release image carries findings, as restic was), on `edge` only, behind Traefik at `ntfy.aether.home.arpa`, with its own listener certificate as every service (its provisioner, renewer and certificate volume; NFR-SEC-05):
   - **access:** everything denied by default; one ntfy user per sender, the NAS and the health check, each allowed to write only to its own topic, with a token sealed with the other secrets; anonymous read only on those two topics; sign-up, reservations, attachments, mail, web push and any upstream relay off (S4);
   - **routes:** two publish routes that admit only `POST`/`PUT` on their exact topic path, one from the NAS's AetherSpark-network address, one from the Spark host (host flow H12, root only); one read route behind the stack's Keycloak sign-in (forward-auth, as the test pages use it; the `forward-auth` client gets ntfy's address), from the admin desktop. Traefik's and ntfy's access logs stay off, in case the NAS's webhook can only send its token in the address;
   - **the host firewall** admits the NAS's address on `ingress` for this route;
   - **messages kept 7 days** (ntfy's default is 12 hours), so an alert raised at night is still there when the desktop's browser opens;
   - **test E13:** the NAS's post accepted; the same post from another Home device refused; the NAS's token on the health check's topic refused; a read through a publish route refused; a post without a token refused;
   - a later phone app (S4) cannot pass the Keycloak sign-in and gets its own read token then.
10. **The health check:** a short Python script (standard library) installed by the host role, run as root every 5 minutes by a timer. It posts one fixed message when a problem starts and one when it ends, never data; every open problem again once a day; and one **daily heartbeat**, so a page without today's heartbeat means the check or ntfy is broken. Conditions:
    - the disk of `/` or `/srv` above 85 %;
    - memory pressure (the kernel's pressure figure for memory above a set level for 5 minutes);
    - no good snapshot for 26 hours: a timestamp file `backup-last-ok` that only a successful `run` writes (the day marker holds a date only, and `restore` writes it too);
    - a certificate the Spark depends on with less than 14 days left: the CA's intermediate and root, and the certificate the NAS serves (decision 6);
    - a stack container unhealthy or missing for more than 5 minutes;
    - any `aetherspark-*` unit failed: the boot service, the backup, and the host firewall's `check` that ADR-0012 relies on to find deleted rule tables (given a timer here if it has none yet).
    - *Added 2026-12-12 (data-plane.md, 5b):* no successful consistency check for 26 hours. The check runs as its own root unit, `aetherspark-consistency.service`, from `/opt/aetherspark`, by a timer at 06:00 UTC, two hours after the walk; it never waits for the pipeline's queue, whose state the pipeline writes. `TimeoutStartSec` 30 minutes; a timestamp file `consistency-last-ok` that only exit 0 writes; its logs older than 30 days removed by the unit. A failed run is already a problem through "any `aetherspark-*` unit failed"; the health check reads the unit's state and the timestamp only, never the check's output, so it stays within its 5 minutes and its fixed messages.
    If ntfy itself is down, the check writes to the system journal and tries again at the next run. When the Spark or its stack is down, nothing alerts from the Spark: the NAS's freshness mail (within about 26 hours) is the one alert that does not depend on it (Residual risks).
11. **The repository's keys,** as for the desktop's (A-015): the home infrastructure creates the repository and its client login and keeps the original password as the owner's recovery key; AetherSpark adds its own key (`backup.sh key-add`), whose password is generated and sealed on the Spark (A-012 requirement 12), and reports its ID in A-012.
12. **The desktop afterwards:** once the home infrastructure removes the desktop's binding, the desktop's daily run only warns, as it already does when no backup login is entered (`--if-due`); the owner then deletes the desktop's entered backup login. The desktop holds development data; its sealed dev store and dev key keep their off-line copies (backup-job.md, decision 3).
13. **Swap on the Spark:** the staging folder holds Keycloak's dump (password hashes, app-code seeds, signing keys) for the seconds of a run. The host role asserts that the Spark has no swap or only encrypted swap, so that folder never reaches the disk.
    - *As built in PR 2b (2026-12-19), the owner's decision of that day:* **no swap.** DGX OS came with a 16 GB swap file, `/swap.img`, of which 88 KB was in use; encrypting a swap file with a new key at each boot is awkward, and the memory budget (c4.md) never counted on swap. The role switches swap off, removes its `fstab` line and the file, and asserts that none is active; the job itself, run as root on the Spark, refuses to start while swap is on. Until the role's run at the console in the session, check mode over SSH shows the two file changes (the `fstab` line and the file) and the new backup units as pending, and the two new assertions wait for those changes only; swap that comes back afterwards fails the assertion. These are harmless to defer (spark-host.md, "A new release tag over SSH").
    - *Corrected by the security review of the same day:* what no swap protects most is the opened secrets folder, whose values are otherwise on a disk only sealed. Keycloak's dump holds what Keycloak's database already holds in plaintext on the Spark's disk (as decision 8 says of ClickHouse); the staging folder is protected for the same reason as the secrets folder. Swap was on since 2026-11-07 while the secrets folder was in use, and `/swap.img` is only unlinked: the session runs `fstrim -v /` once after the role's run, so the SSD discards the freed blocks.
14. **Consequence for agents (ADR-0019):** a denied action "alerts the phone". With no phone delivery (S4) and no WP3.2, no agent runs on the Spark in production before one of them exists.

### Pull requests, in order
1. This section, with the notes to ADR-0011 (S3, S4), ADR-0012 (phone delivery) and ADR-0013 (the Spark's job), the threat model's changes, egress.md's rows, and the roadmap's P6 dates and Gate G6 (documents only).
2. **The backup on the Spark,** in two pull requests (2026-12-19: the signing first, as the home infrastructure's request waits for it). **2a** (merged 2026-12-19, #228): the `nas-backup` provisioner and `sign-request` (decision 7), the ACME template, the CA's unit tests and the stack test's signing checks. **2b:** the rest below (the timer and the lock, TLS and the hosts entry, `up.sh`, the Spark's staging copy, no swap; tests B8, B9 and the host-role checks). In all: the timer with its ordering and the shared lock (decision 5), TLS and the hosts entry (decision 6), the `nas-backup` provisioner and `sign-request` (decision 7), `up.sh` without the daily run on the Spark, the swap assertion (decision 13); tests: the host-role test for the timer's ordering and the swap assertion, the CA's unit tests (the fixed name, server use only, 90 days, no renewal, refused key types, the ACME policy's denial), the stack test's backup over TLS against the stand-in with a certificate from the stack's CA, two overlapping runs refused.
3. **The data stores in the job and the restore** (decision 8); tests B1 and B6 extended in the stack test: the new paths present for the Spark's place, the restore into empty stores before the migrations, the migrations changing nothing afterwards, the counts equal.
4. **ntfy and the health check** (decisions 9 and 10); tests: E13 in the stack test with a stand-in sender address, every case of decision 9; the health check's unit tests for each condition, one message per change, the daily repeat and the heartbeat. *Added 2026-12-12:* the consistency check's unit and timer (decision 10's dated condition), tested with exit 0 and a non-zero exit and with a stale timestamp; needs data-plane.md's 5b merged first.
5. **The stage 2 runbook** in `docs/runbooks/cutover.md`.

PRs 2–4 change the stack or the host and get CI's stack tests and the host-role test; PR 2 and PR 4 need a run of the role **at the console** in the session. The other documents change with the PR that builds their part: [backup-job.md](backup-job.md) (the timer, TLS by name, the Spark's paths), [spark-host.md](spark-host.md) (host flow H12 also for the health check's posts; the alerts), [data-plane.md](data-plane.md) (the backup as built).

### The session (the runbook gives the commands)
**Preconditions, agreed in A-012 with the formal notice:**
- **The desktop keeps backing up until step 6.** The NAS's certificate serves the Spark's listener only, or the desktop's binding stays plain HTTP (or a separate instance) until the binding is removed. Otherwise the TLS switch would silently stop the backups of the desktop, still the system of record, while the Spark's first snapshot is not yet proven. A desktop snapshot by hand right before the switch; "the desktop's backup still works" is the session's way back.
- **The NAS's routing fix** (A-012, 2026-11-07) with its repeat capture, before E13's refusal half and before step 6 mean anything. If it slips, the owner accepts it explicitly for the session, with the Spark's host firewall and the one-way return path as the compensating controls.

**Steps:**
1. **Before it** (desktop and NAS): the home infrastructure creates the Spark's login and repository and makes the certificate request; the owner brings the request; AetherSpark's `sign-request` signs it on the Spark; the home infrastructure compares the request's key hash and installs the certificate (as the precondition says); A-012 states the end date and the root's fingerprint.
2. **At the console:** the release tag, the role (timer, health check, swap assertion), the images built, the stack restarted.
3. **The backup:** the login, address and path entered and sealed; `key-add`; one snapshot by hand; one refused delete (B3 on the NAS); the key's ID in A-012.
4. **The alerts:** a test post from the NAS (every case of E13) and a test message from the health check (its `--test` option), seen in the desktop's browser.
5. **The drill on the Spark:** the boot service and the stack stopped first (a second Compose project cannot run beside the live one: networks, Traefik's address and port 443 are fixed); the newest snapshot restored onto empty volumes; the stack started; the root's fingerprint and the counts compared; the time recorded as the stack's restore time. NFR-OPS-03 says "from bare DGX OS": the host part is the console rehearsal of [spark-host.md](spark-host.md), still open, and both together make the 4-hour test.
6. **Afterwards:** AetherSpark confirms in A-012 that the desktop's local-only data is in the workstation backup (requirement 8), and only then the home infrastructure removes the desktop's binding and limits the port to the Spark. The first nightly run at 02:00 and the NAS's freshness check for the Spark's repository close the session the next morning.

### Residual risks (stage 2)
- **The Spark or its stack down means no alert from the Spark;** the NAS's freshness and failure mail (within about 26 hours) is the alert that does not depend on it.
- **Alerts are seen only when the owner opens the desktop's browser** (S4); the 7-day cache, the daily repeat and the heartbeat, and the NAS's mail soften it.
- **The NAS's administrators can read the data stores** in the snapshots (development data now, research content from P5), under the controls of A-012 requirement 13 (threat T16).
- **A compromised Spark can add forged or backdated snapshots,** which a restore would run as code; append-only, the NAS's guard, and the explicit-ID rule after an incident limit it.
- **The NAS's certificate is renewed by hand** about every 60 days; the NAS's alert 30 days ahead, the health check's 14 days, and a failed backup within a night cover a missed renewal.
- **The staging folder grows with the data** (0.7 GB now; about five times more with the full universe): a revisit trigger against the memory of `/run`.

### What stays open after stage 2
- **Gate G6** closes when the 24-hour router capture (P1) passes, whose method is the home infrastructure's (A-012 requirement 5). NFR-OPS-05's load test is P7's (roadmap, dated change). The restore from the off-line copy without the NAS (A-012 requirement 9) follows the first weekly copy of the Spark's repository, on a date set in A-012.
- Phone delivery (S4) and the Grafana stack (WP3.2), which replaces the health check; agents on the Spark wait for one of them (decision 14).
- The quarterly drill moves to the Spark ([backup-job.md](backup-job.md)); the next is due by 2027-02-17.

## The home infrastructure
Stage 1 needed from it only the 443 allow test once Traefik listened (passed 2026-12-05); everything else in A-012 marked "by cutover" belongs to stage 2: requirements 7, 8, 10, 12, 15, 16 and 19. Stage 1 ran on 2026-12-05, moved forward from the planned 2026-12-19/20 with the home infrastructure's agreement. The stage 2 date is announced in A-012 at least seven days ahead (S2).

## Document changes (this pull request)
- **ADR-0010:** a note on the production store's path and the recovery key.
- **Runbook index:** `cutover.md` moves from planned to "with P6 stage 1".
