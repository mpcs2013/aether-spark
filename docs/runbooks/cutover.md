# Cutover — the stack on the Spark (P6)

Two sessions: **stage 1** (the sections up to its "Record", run on 2026-12-05) and **stage 2**, backups, alerts and the Spark as the system of record ([its own section](#stage-2--backups-alerts-and-the-spark-as-system-of-record) at the end, planned for 2027-01-16/17).

**Stage 1** is the owner's session that starts AetherSpark's stack on the Spark, next to the desktop's ([cutover design](../architecture/cutover.md)). About 2 to 3 hours. **Status:** run on 2026-12-05, at `v0.2.1` ("Record" below). The owner moved it forward from 2026-12-19, with the home infrastructure's agreement in exchange A-012; at `v0.2.0` the first start stopped at the image check, fixed in `v0.2.1` the same day. Updates and new releases on the Spark from now on: [spark-host.md](spark-host.md), "Ops sessions".

**In plain words.** The Spark gets its own copy of the stack: its own certificate authority for `*.aether.home.arpa`, its own secrets, a fresh Keycloak with your security key registered again. It starts by itself at every boot. Nothing moves from the desktop, and the desktop stays the system of record with its backups. If anything goes wrong, the Spark can be wiped and set up again at no cost ("Start over" below).

**What this session does not do:** no data (the SEC walk and the load come later, as announced night jobs after 4c2), no backups from the Spark, no alerts. Those are stage 2.

## Concepts
- **The boot service** (`aetherspark-stack.service`) runs `deploy/compose/stack/up.sh` at every boot (what `just up` runs on the desktop; the Spark has no `just`), as root, from the release checkout `/opt/aetherspark`. The containers themselves run as the system account `aetherspark`, which has no login and is not in the `docker` group.
- **Two keys for every secret.** Each production secret is sealed so that either the Spark's own key or your offline recovery key opens it. The recovery key's private half never touches the Spark; you keep it with the recovery sheet. If the Spark dies, the sealed files from a backup plus the recovery key give every secret back.
- **A root shell for the session.** The stack's tools need root (Docker) and the Spark's settings (`/etc/aetherspark/stack.env`). Step 4 opens one root shell that has both. Close it when the session ends.
- **Built only in your sessions.** The Spark reaches the internet only through the ops proxy. Its image builds run in your session through that proxy; the boot service starts only images that are already built.

## Before the session (desktop)
1. **Merged:** the cutover pull requests #175 to #179 and the first session's fix.
2. **The release tag.** In the main folder, `git pull`, then check that `git log -1` shows the last merged pull request (a tag on the wrong commit had to be redone once). Then (`v0.2.0` stopped at the first start, 2026-12-05):

   ```powershell
   git tag -s v0.2.1 -m "v0.2.1: the stack on the Spark (cutover stage 1), the Spark's image check fixed"
   git push origin v0.2.1
   ```

3. **The recovery key.** In WSL (`wsl -d Ubuntu-24.04`):

   ```bash
   age-keygen
   ```

   With age 1.3 or later (`age --version`; Ubuntu 24.04's is 1.1.1), run `age-keygen -pq=false` instead: those versions make a post-quantum key by default (`age1pq1…`), which the Spark's age cannot use and the secret store refuses ([secrets.md](secrets.md)).

   It prints three lines: a comment with the date, `# public key: age1…`, and `AGE-SECRET-KEY-1…`. Copy **all three** into a new secure note in your password manager (the name goes in chat, never in the repository), and keep a printed copy with the recovery sheet, as for the dev key. Then `clear`, and close the terminal: the key exists nowhere else. The `age1…` line is the public half: give it to AetherSpark in chat, for exchange A-012, so that the home infrastructure can check the recovery sheet against it (requirement 14). Never the `AGE-SECRET-KEY-1…` line.
4. **The Spark's settings.** In the site folder's `spark/host.yml` (`.local.ref/`), add:

   ```yaml
   spark_host_stack: true
   spark_host_lan_addr: <the Spark's address on the AetherSpark network>
   spark_host_recovery_recipient: <the age1… line from step 3>
   ```

5. **The home infrastructure has been told** in A-012, seven days ahead: the date, that TCP 443 will listen on the Spark, and the new ops allowlist hosts (#178).
6. **Your desktop stack** may keep running; the Spark's has other names and its own certificate authority.

## 1. The ops proxy and the release (Spark, SSH)
```bash
cd /opt/aetherspark
sudo docker compose -f deploy/compose/egress/compose.yaml --profile egress-ops up -d --wait egress-ops
sudo git -c http.proxy=http://172.30.20.2:3128 fetch --tags
sudo git checkout v0.2.1
sudo git -c gpg.ssh.allowedSignersFile=/etc/aetherspark/allowed_signers verify-tag v0.2.1
sudo docker compose -f deploy/compose/egress/compose.yaml --profile egress-ops rm -sf egress-ops
sudo docker compose -f deploy/compose/egress/compose.yaml --profile egress-ops up -d --wait egress-ops
```

`verify-tag` must print `Good "git" signature for <your git email>`. Anything else: stop. (`git log` as `spark-admin` answers "dubious ownership": the checkout is root's. Use `sudo git log`, never the `safe.directory` exception it suggests.)

The last two lines start the proxy again: a running proxy keeps the allowlist it started with, and this release adds hosts. It stays up for step 3, whose run downloads the role's tools through it.

These lines use the egress proxies' own Compose project, which works only while the stack has never run on this Spark. Once it has (a "Start over", say), its networks have the same names and addresses: start the proxy from the stack's project instead, as in [spark-host.md](spark-host.md), "Ops sessions".

## 2. The settings (desktop, then Spark)
```powershell
scp -i $HOME\.ssh\spark_key1_ed25519_sk <the site folder>\spark\host.yml spark-admin@<spark>:
```

On the Spark:

```bash
sudo install -m 0600 -o root -g root ~/host.yml /etc/aetherspark/host.yml
rm ~/host.yml
```

## 3. The role (Spark, at the console)
A full run of the role happens at the console: it can restart SSH and the network (spark-host.md, "Ops sessions"). The ops proxy from step 1 must be running. If the console shows "no signal", the monitor was connected after the Spark started: `sudo reboot` over SSH with the monitor connected (2026-12-05).

```bash
sudo /opt/aetherspark/deploy/ansible/run.sh
```

It must end with `failed=0`. Run it a second time: now `changed=0`. Then:

| Check | Expect |
|---|---|
| `systemctl is-enabled aetherspark-stack` | `enabled` (not started yet) |
| `id aetherspark` | its own group only |
| `sudo ls -ld /srv/raw /srv/taxonomies /srv/aetherspark/secrets /run/aetherspark/secrets` | `aetherspark` on the first two and the last, `root` 700 on the sealed store |
| `sudo cat /etc/aetherspark/age/recovery.pub` | your `age1…` line from "Before", step 3 |
| `sudo aetherspark-egress-rules check` | `aetherspark-egress-rules: in place` |

## 4. A root shell with the Spark's settings (Spark)
```bash
sudo -i
cd /opt/aetherspark
set -a; . /etc/aetherspark/stack.env; set +a
docker compose -f deploy/compose/egress/compose.yaml --profile '*' down
```

Every command until step 9 runs in this shell. The last line removes step 1's proxy **and its networks**: it belongs to the egress proxies' own Compose project, and the stack's project, which the next steps use, makes networks with the same names and addresses. `docker network ls` then lists no `aetherspark-egress_…` network.

## 5. Pull and build the images (a heavy job)
The home infrastructure counts the build as a heavy job: the equipment room's door open, the intake thermometer read during it, stopped (Ctrl+C) at 28 °C.

```bash
bash deploy/compose/stack/build.sh
echo "exit $?"
```

It first pulls the images the builds start from, and Traefik's, through the ops proxy (several GB the first time), then builds the stack's 11 images: on 2026-12-05 the build took 1 to 2 minutes, the intake stayed at 25.7 °C at most. It must end with `exit 0`. If the ops proxy refused a host, it lists the host before it ends: note the list and stop. A new host goes onto the allowlist only after review.

Confirmed in the first session (cutover.md, decision D4): Docker's builder sends `ADD` downloads through the proxy, and the runtime proxy's image builds for arm64 from `ports.ubuntu.com`; but it fetches a `FROM` line's image itself, without the proxy, so `build.sh` pulls those first.

## 6. Start the stack
```bash
systemctl start aetherspark-stack
systemctl status aetherspark-stack --no-pager
```

The first start generates the production secrets (sealed to both keys), creates the certificate authority for `home.arpa`, gives every service a certificate and waits until all are healthy: several minutes. `active (exited)` means done. `failed` means stop and read `journalctl -u aetherspark-stack --no-pager | tail -60`.

Then:

| Check | Expect |
|---|---|
| `docker ps --format '{{.Names}} {{.Status}}'` | every container `healthy`; no ingester and no pipeline (they wait for the SEC contact and the taxonomies) |
| `for f in /srv/aetherspark/secrets/*.age; do grep -c '^-> X25519' "$f"; done \| sort \| uniq -c` | one line: the file count, then `2` (each secret sealed to two keys) |
| `python3 -I deploy/ca/ca.py status` | about a year left; the root's fingerprint |

Save that fingerprint as a new secure note next to the desktop's (the name goes in chat).

## 7. Trust the Spark's root (Spark, then desktop)
```bash
python3 -I deploy/ca/ca.py root > /home/spark-admin/aetherspark-spark-root.crt
chown spark-admin /home/spark-admin/aetherspark-spark-root.crt
```

On the desktop:

```powershell
scp -i $HOME\.ssh\spark_key1_ed25519_sk spark-admin@<spark>:aetherspark-spark-root.crt $env:USERPROFILE\Downloads\
(Get-PfxCertificate "$env:USERPROFILE\Downloads\aetherspark-spark-root.crt").GetCertHashString('SHA256').ToLower()
```

The fingerprint must equal step 6's. Then [certificates.md](certificates.md), "Trust the root in your browsers", steps 2 to 4, with this file: Windows' store and Firefox. Delete the file afterwards, also on the Spark (`rm ~/aetherspark-spark-root.crt`).

Check: `https://auth.aether.home.arpa/realms/aetherspark/.well-known/openid-configuration` shows plain JSON, no warning. The router already answers `*.aether.home.arpa` with the Spark.

## 8. Become Keycloak's administrator (Spark shell, then desktop browser)
In the root shell (no `just` on the Spark):

```bash
python3 -I deploy/keycloak/admin.py setup <username>
```

Then [keycloak-admin.md](keycloak-admin.md), "First time", steps 3 to 5, with `auth-admin.aether.home.arpa` instead of `auth-admin.aether.localhost`: sign in, set your password (a new password manager entry; the name goes in chat), register YubiKey 1, delete `bootstrap-admin`, sign in again with the key. Your security key must be registered again: a key is bound to the address it was registered at.

## 9. Close the shell, reboot, sign in again
```bash
exit
sudo reboot
```

After the boot, from the desktop over SSH: `systemctl is-active aetherspark-stack` says `active`, and `sudo docker ps` shows every container healthy again, without anyone starting them. Sign in to the admin console once more with YubiKey 1.

## 10. Tell the home infrastructure
TCP 443 listens on the Spark now: AetherSpark tells the home infrastructure in A-012 (a draft for your approval), so that it runs its 443 allow test from Home. The ops proxy can stay off until the next session.

## Start over (if something went wrong)
**Stage 1 only: never after stage 2's step 3,** when the Spark holds data of value and its backups; then use stage 2's way back (step 5). The Spark holds no data of value in stage 1. In a root shell with the settings (step 4):

```bash
systemctl stop aetherspark-stack
docker compose -f deploy/compose/stack/compose.yaml -f deploy/compose/stack/spark.yaml --profile '*' down -v
rm -f /srv/aetherspark/secrets/*.age
```

This removes the stack's volumes (its CA and Keycloak's database) and the sealed secrets; the next start begins from nothing. Remove the old root from the browsers first (certificates.md, "To remove the trust again", with `home.arpa` in the name). The images stay.

## After the session
- **Record** the date, the tag and the root's fingerprint in this runbook's Record (a small pull request), and set the Status to "run".
- **Next on the Spark:** the data, after 4c2 (two announced night jobs); then stage 2 (backups, alerts, Gate G6).

## Record
**2026-12-05, the owner at the Spark's console, `v0.2.1` (commit `1b8090f`).** Stage 1 runs: the stack on the Spark, started by its boot service, and again by itself after a reboot.

| Step | Result |
|---|---|
| 1 | `v0.2.0`, then `v0.2.1`, fetched through the ops proxy; `verify-tag` Good with AetherSpark's tag key |
| 2–3 | `host.yml` with the three new keys; the role's second run `ok=118 changed=0 failed=0`; the five checks as expected (the recovery key's public half on the Spark, the egress rules in place). The firmware's After Power Loss Behavior checked at the console: Auto Boot |
| 4–5 | The base images pulled by hand at `v0.2.0` (11), since in `build.sh`; all 11 images built in 1 to 2 minutes; the intake at 25.7 °C at most (the owner's reading). `ADD` downloads through the proxy and the arm64 runtime proxy confirmed (decision D4) |
| 6 | At `v0.2.0` the start stopped at the image check (every image "not built"); fixed in #180, `v0.2.1`. Then `active (exited)` at 15:00: 15 containers healthy (9 services, 6 certificate renewers), no ingester and no pipeline; 21 sealed files, each to two keys; the intermediate valid 364 days |
| 7 | The root's SHA-256 fingerprint `ec49ef3c0e207b5849e7a93332711079bdc164cba4e6f8baff3dcf820e85b6e8`, the same on the desktop; trusted in Windows' store and Firefox; `auth.aether.home.arpa` without a warning |
| 8 | The owner's administrator with YubiKey 1 ("USB, NFC"); `bootstrap-admin` deleted; sign-in with the key |
| 9 | After the reboot: `active`, the same 15 containers healthy, the egress rules in place, sign-in with YubiKey 1 |
| 10 | A-012, 2026-12-05: TCP 443 listens; the home infrastructure's allow test follows |

**Found in the session, fixed:** the builder fetches a `FROM` line's image without the proxy, and `up.sh`'s image check read several lines as one name (#180); step 1's proxy had to stay up for step 3, and the egress project's networks clash with the stack's (this runbook, #180, and "Ops sessions" in spark-host.md); the backup job stopped at a missing `HOME` under the boot service (harmless in stage 1: no backup login; the role now sets the marker's place, applied with the role's next run).

## Stage 2 — backups, alerts, and the Spark as system of record
The owner's session that makes the Spark back itself up to the NAS every night, report its own problems, and become the copy that counts ([cutover design](../architecture/cutover.md), stage 2). About 3 to 4 hours, at the desk only (no Spark or NAS administration from a remote session, exchange A-012 of 2026-12-23). **Status:** planned for the weekend of 2027-01-16/17, reserve 2027-01-23/24, announced in A-012 by 2027-01-08 (requirement 18).

**In plain words.** Every night at 02:00 the Spark sends an encrypted snapshot of its stack and its two databases to the NAS, over a connection that trusts only the Spark's own certificate authority. Every five minutes a small check looks at the disks, the memory, the backup, the certificates, the services and the timers, and posts a short message to the alerts page on the Spark, which the NAS also uses for its own alarms. A drill then proves that the Spark comes back from its own snapshot. Afterwards the desktop stops backing up to the NAS and is a development machine again.

**What this session does not do:** no alerts on the phone (decision S4), no Grafana (WP3.2), no agents on the Spark (decision 14), not the 24-hour router capture of Gate G6 and not the restore from the off-line copy without the NAS (both the home infrastructure's, on dates set in A-012).

### Concepts (stage 2)
- **Three timers,** written by the role at this session's console run: `aetherspark-backup.timer` (02:00, the Spark's time, and after a missed night as soon as the Spark is up), `aetherspark-consistency.timer` (06:00 UTC, two hours after the daily walk) and `aetherspark-health.timer` (every 5 minutes, from 3 minutes after a boot). The first two run only while the boot service is up.
- **The Spark's repository on the NAS** has three keys, as the desktop's: its original password, which is your recovery key and stays in your password manager; AetherSpark's own key, generated and sealed on the Spark, which the nightly job uses; and the NAS's maintenance key. Adding a key needs the original password once (step 3).
- **The alerts page** is `https://ntfy.aether.home.arpa`, read in the desktop's browser after the Keycloak sign-in. Two senders may post, each only to its own topic and from its own address: the health check (`spark`) and the NAS (`nas`), each with its own token.
- **The NAS's certificate** is signed by the Spark's CA for `backup.aether.home.arpa` only, for 90 days; you renew it about every 60 days with a new request from the NAS ([certificates.md](certificates.md), "Sign the NAS's certificate request").
- **`--replace` keeps the live volumes aside:** the drill restores onto empty volumes, and the volumes it replaces stay as `<volume>-before-restore` until you remove them. That is the drill's way back.

### Before the session
1. **Merged and tagged:** stage 2's pull requests (#228, #232, #241, #242, #245, #247) and this runbook, in the session's release tag (`v0.2.9` or later), signed and pushed as in stage 1's "Before the session", step 2. The Spark may already run an earlier release over SSH; the role's changes that waited for this session are the ones [spark-host.md](spark-host.md) lists ("A new release tag over SSH").
2. **The NAS's certificate** (session step 1 of the design, by 2027-01-08, the date in A-012 first): in a root shell on the Spark, [certificates.md](certificates.md), "Sign the NAS's certificate request", with the request the home infrastructure made. You hand the two files it writes to the home infrastructure, which compares the request's key hash it prints, installs the certificate, and says so in A-012 with the end date. AetherSpark posts the end date, the public key's SHA-256 and the root's fingerprint in A-012; note the end date for step 3. The certificate must serve the Spark's listener only, or the desktop's backup stays on plain HTTP until step 6 (precondition below). **The day after the install,** on the desktop in WSL: `just backup snapshots` must list a snapshot from after the install. If not, the install broke the desktop's backup: the home infrastructure fixes its binding first (the desktop's daily run only warns, and the NAS's freshness check waits 7 days).
3. **The formal notice in A-012** (requirement 18, by 2027-01-08), a draft from AetherSpark for your approval: the date and these steps; the snapshot's seven paths (backup-job.md, "The data stores in the snapshot") and its expected size, from the desktop's stores, whose sizes you read with the queries AetherSpark gives you before the notice (cutover design, decision 8, "Memory"); what the NAS needs (the Spark's root in its trust store; the alerts page's address, method and how the token is sent, never the token); the two preconditions below.
4. **From the home infrastructure, before the date** (A-012): the Spark's repository and its login (name, password, the port and the path); the repository's original password, which goes into your password manager as the recovery key (the entry's name goes in chat, never in the repository); the NAS's routing fix with its repeat capture (precondition 2). The login's password and the original password reach you only on the NAS's own screen or in your password manager, never in A-012, a chat or a file.
5. **The NAS's address in both settings files.** `host.yml` in the site folder needs `spark_host_nas_addr: <the NAS's address on the AetherSpark network>`, the same address as `AS_NAS_ADDR` in `egress-rules.env`; the role refuses two different ones. If you change either file, copy it to the Spark: `host.yml` as in stage 1, step 2, and `egress-rules.env` as in [spark-host.md](spark-host.md), step 3.
6. **Your password manager:** the Spark's root fingerprint (stage 1, step 6), the repository's original password, and room for two new entries (the NAS's alerts token, the repository's key IDs).
7. **The drill's `--replace` and its way back rehearsed** before the formal notice: neither has run yet on a stack with data (the stack test's B6 restores onto removed volumes). The rehearsal's result goes into this runbook's Record.
8. **The chat's model server stopped** on the Spark (`docker compose -f deploy/compose/llm/compose.yaml down`, [llm-chat.md](llm-chat.md), section 4): `down.sh` does not stop it, and the backup's room check and the drill need its memory.
9. **The desktop's clipboard:** Windows' clipboard history (Win+V) and its sync keep what you copy. Switch the history off for the session (Settings → System → Clipboard), or clear it (Win+V, "Clear all") after steps 3 and 4 (referred to below as "Before the session", step 9).

**Preconditions** (cutover design, stage 2, "The session"), agreed in A-012 with the formal notice:
- **The desktop keeps backing up until step 6.** Right before step 3, a snapshot by hand on the desktop (in WSL, with the desktop's stack up, since the job dumps Keycloak through it: `just backup`); it must end with `snapshot <id> (host …)`, otherwise stop before step 3. If anything in steps 3 to 5 fails, the desktop is still the system of record and its backup still works: that is the session's way back.
- **The NAS's routing fix** (A-012, 2026-11-07) with its repeat capture, before step 4's refusal cases and before step 6. If it slips, you accept it for the session explicitly in A-012, with the Spark's host firewall and the one-way return path as the controls.

### 1. The release (Spark, SSH or at the console)
The root shell of [spark-host.md](spark-host.md), "Ops sessions", then the release as there ("A new release tag", the first three lines):

```bash
sudo -i
cd /opt/aetherspark
set -a; . /etc/aetherspark/stack.env; set +a
dc="docker compose -f deploy/compose/stack/compose.yaml -f deploy/compose/stack/spark.yaml"
unset HISTFILE
$dc --profile egress-ops up -d --wait egress-ops
git -c http.proxy=http://172.30.20.2:3128 fetch --tags
git checkout <the session's tag>
git -c gpg.ssh.allowedSignersFile=/etc/aetherspark/allowed_signers verify-tag <the session's tag>
```

`verify-tag` must print `Good "git" signature …`; anything else: stop, and run nothing from this checkout. Only then:

```bash
deploy/ansible/run.sh --check --diff
```

Check mode must end with `failed=0`, and its changes must be only the deferred ones spark-host.md lists: the swap line in `/etc/fstab` and `/swap.img`; `aetherspark-backup.service` and `.timer`; `aetherspark-consistency.service` and `.timer`; `aetherspark-health.service` and `.timer`; the task "Install and apply the rules in host mode" (the host firewall's script with the NAS's line to 443; check mode shows the task, not a diff of the file); and the two `stack.env` lines `AETHERSPARK_BACKUP_TARGET_ADDRESS` and `AETHERSPARK_NAS_SOURCE`. Anything else: stop and send back check mode's lines. The ops proxy stays up for step 2. **Stopping early,** at this step or the next before the build: `$dc --profile egress-ops rm -sf egress-ops`, then `exit` (the build removes it otherwise).

### 2. The role, the build and the restart (Spark, at the console)
The role's real run happens at the console: it can restart SSH and the network. If the console shows "no signal", see stage 1, step 3. In a root shell at the console (the five lines of step 1 up to `unset HISTFILE`):

```bash
deploy/ansible/run.sh
deploy/ansible/run.sh
fstrim -v /
```

The first run must end with `failed=0`, the second with `changed=0 failed=0`. `fstrim` lets the SSD discard the blocks of the swap file the role removed (decision 13). Then:

| Check | Expect |
|---|---|
| `swapon --show` | nothing |
| `systemctl list-timers 'aetherspark-*' --no-pager` | four timers, each with a next run: the three above and the host firewall's `aetherspark-egress-check.timer` (since arrival) |
| `aetherspark-egress-rules check` | `aetherspark-egress-rules: in place` |
| `iptables -S DOCKER-USER \| grep -c -- '-s <the NAS's address>/32 -o as-ingress'` | `1`: the NAS's one line to 443 |
| `grep -c -E '^AETHERSPARK_(BACKUP_TARGET_ADDRESS\|NAS_SOURCE)=' /etc/aetherspark/stack.env` | `2` |

Then the build and the restart, as in spark-host.md, "A new release tag" (a heavy job: the equipment room's door open, the intake read, stopped at 28 °C):

```bash
bash deploy/compose/stack/build.sh 2>&1 | tee /root/build-stage2.log; echo "build exit ${PIPESTATUS[0]}"
```

It must print `build exit 0`. Then spark-host.md's check "Does the pipeline's image hold the release's code?", which must print `the pipeline image holds the checked-out code`, and:

```bash
systemctl restart aetherspark-stack
systemctl status aetherspark-stack --no-pager
docker ps --format '{{.Names}} {{.Status}}'
```

`active (exited)`, and every container healthy, ntfy and ntfy-auth among them. **Before you leave the console,** check from the desk that SSH still works and that `sudo aetherspark-egress-rules check` says `in place` over it; only then log out at the console. From here the session goes on over SSH from the desk.

### 3. The backup (Spark shell; the NAS's side by the home infrastructure)
First the desktop's snapshot by hand (precondition 1). Then a new root shell over SSH on the Spark: the five lines of step 1 up to `unset HISTFILE` (not the proxy's line). In it, the four values from the home infrastructure (each asked twice, never shown):

```bash
python3 -I deploy/secret-store/secret_store.py enter backup-login-name
python3 -I deploy/secret-store/secret_store.py enter backup-login-password
python3 -I deploy/secret-store/secret_store.py enter backup-address
python3 -I deploy/secret-store/secret_store.py enter backup-repository-path
systemctl restart aetherspark-stack
```

`backup-address` is `backup.aether.home.arpa:<port>`: the name, never the NAS's address, and no `https://` (on the Spark the job always uses TLS and refuses any other name). `backup-repository-path` is the path you were given, without a leading `/`. The restart opens the new values into the secrets folder.

```bash
bash deploy/backup/backup.sh key-add
bash deploy/backup/backup.sh run
bash deploy/backup/backup.sh keys
cat /srv/aetherspark/backup-last-ok /srv/aetherspark/backup-target-cert-end
```

- `key-add`: restic asks for the repository's original password; paste it from your password manager. AetherSpark's own key is added.
- `run`: the first snapshot. It ends with `snapshot <id> (host …, tag …)` and `the staging folder held … MB at its peak`. Note both: step 5 restores exactly this ID, and the peak is the memory figure the design waits for (decision 8).
- `keys`: three keys, AetherSpark's marked `*`. Put the three IDs into your password manager next to the backup login; AetherSpark's ID goes into A-012.
- The two files: the snapshot's UTC time, and the end date of the certificate the NAS served, which must be the end date `sign-request` printed ("Before the session", step 2). Another date: the NAS serves another certificate; stop. If `run` printed `the end date of the target's certificate could not be read`, the snapshot is made but the second file is missing: tell the home infrastructure, since the health check reports a date not recorded for two days.

Then the home infrastructure checks on the NAS that the snapshot arrived and that a delete of it is refused (B3; never `forget`), and says so in A-012.

If `run` fails: stop here. Send back its last lines; the desktop's backup still works.

### 4. The alerts (Spark shell, desktop browser, the NAS)
1. **The health check's test message:**
   ```bash
   python3 -I deploy/host/health_check.py test
   ```
   It must print `the test message was taken`. In Firefox on the desktop, open `https://ntfy.aether.home.arpa/spark` and sign in with your security key: "Test from the Spark" is there. **Expected beside it:** the check has run every 5 minutes since step 2, and a missing stamp counts as a problem, so its first rounds opened three: no good snapshot for 26 hours, no successful consistency check for 26 hours, and the NAS's certificate end date not recorded. Step 3's snapshot ends the first and the third at the next round (each with an "ended" message); step 5's consistency check ends the second. If the session runs after 07:00 UTC, that day's first round also repeated the open problems and sent the heartbeat with their number. Any other problem message: look at it before going on.
2. **The NAS's token,** printed only on this terminal:
   ```bash
   python3 -I deploy/host/health_check.py nas-token
   clear
   ```
   Copy the `tk_…` line into a new entry in your password manager before `clear` (the name goes in chat). `clear` may not empty the SSH window's scrollback: close that window afterwards and open a new SSH session with a new root shell (the five lines of step 1 up to `unset HISTFILE`), and clear the clipboard if its history is on ("Before the session", step 9). Enter the token in the NAS's webhook as the home infrastructure's steps say: the address `https://ntfy.aether.home.arpa/nas`, the method `POST`, and the token as the NAS can send it. The home infrastructure gets the address, the method and how the token is sent, never the token.
3. **The NAS's test message:** the home infrastructure sends one; it appears at `https://ntfy.aether.home.arpa/nas`.
4. **The refusals (tests E13 and E19):** the home infrastructure checks, and reports in A-012, that the same post from another Home device, the NAS's token on `/spark`, a read from the NAS's address and a post without a token are all refused (E13, cutover design, decision 9), and that from the NAS another port of the Spark, and 443 from another device of the NAS's network, are refused (E19, [egress.md](../architecture/egress.md)). A case not run in the session is recorded as open.
5. **One round of the health check:** after the next 5-minute mark,
   ```bash
   systemctl status aetherspark-health.service --no-pager
   journalctl -u aetherspark-health.service -n 5 --no-pager
   ```
   The last run ended with status 0. The daily heartbeat comes with the first round from 07:00 UTC: today's if the session started after that, otherwise the next morning's.

### 5. The drill on the Spark (the restore time, NFR-OPS-03)
Step 3's snapshot, named by its ID, comes back onto empty volumes while the stack is stopped; the time from the stop to every service healthy is the stack's restore time. The drill never takes "the newest": a holder of another repository key could have added a newer one meanwhile, and a snapshot is code for the restore (cutover design, decision 8, provenance). A second Compose project cannot run beside the live one (the networks, Traefik's address and port 443 are fixed), so the live stack stops for it. In the root shell, first the snapshots the repository holds for the Spark:

```bash
bash deploy/backup/backup.sh snapshots
```

It must list step 3's snapshot and none newer that you did not make. Another one: stop here, before anything is stopped or restored, and tell the home infrastructure in A-012. Then:

```bash
date -u +%FT%TZ
systemctl stop aetherspark-stack
bash deploy/backup/backup.sh restore --replace --snapshot <the ID step 3 printed> --expect-root <the root fingerprint from your password manager>
systemctl start aetherspark-stack
systemctl status aetherspark-stack --no-pager
date -u +%FT%TZ
```

Expect:
- the candidate snapshots listed again, and step 3's taken;
- for each of `step-ca`, `postgres-auth-data`, `postgres-data-data` and `clickhouse-data`, `the current … is kept as volume …-before-restore` (`clickhouse-backup` is empty between runs and gets no line);
- `the data Postgres and ClickHouse restored: no migration applied, every table's rows and checksum and every right as in the snapshot` (the job compares them line by line and stops otherwise), and `the root fingerprint matches the expected one`;
- `active (exited)` after the start, and every container healthy (`docker ps --format '{{.Names}} {{.Status}}'`).

Then, in the same shell, the consistency check through its own unit (which also proves the unit and its tie to the boot service before its first 06:00 UTC run, and closes the health check's consistency problem) and the golden check:

```bash
systemctl start aetherspark-consistency.service
systemctl status aetherspark-consistency.service --no-pager
cat /srv/aetherspark/consistency-last-ok
bash tools/golden_check.sh; echo "golden exit $?"
```

The unit's last run ended with status 0, `consistency-last-ok` holds the time just now, and `golden exit 0`. Last, sign in at `https://whoami.aether.home.arpa` in a Firefox private window with your security key: the same users and keys came back. The two times give the restore time; NFR-OPS-03's "from bare DGX OS" adds the host part, the console rehearsal of spark-host.md, still open.

**If a step of the drill fails:** keep the state and send back the last lines. The desktop is still the system of record until step 6, so nothing is lost. The way back puts the volumes kept aside in place again. A failed restore can leave step-ca, postgres-auth and their helpers running (it starts them itself), and `systemctl stop` does nothing once the boot unit is inactive or failed. So the block runs `down.sh` itself (what the unit's stop runs), checks that no container of the project is left, and stops at the first error instead of writing into a volume still in use. A volume with no copy kept aside was empty before the drill, so its restored contents go. In the same root shell:

```bash
systemctl stop aetherspark-stack
bash deploy/compose/stack/down.sh
( set -eu
  p=aetherspark
  [ -z "$(docker ps -q --filter "label=com.docker.compose.project=$p")" ] || { echo "STOP: containers of $p still run"; exit 1; }
  for v in step-ca postgres-auth-data postgres-data-data clickhouse-data clickhouse-backup; do
    if docker volume inspect "${p}_${v}" >/dev/null 2>&1; then docker volume rm "${p}_${v}" >/dev/null; fi
    if docker volume inspect "${p}_${v}-before-restore" >/dev/null 2>&1; then
      docker volume create --label "com.docker.compose.project=$p" --label "com.docker.compose.volume=$v" "${p}_${v}" >/dev/null
      docker run --rm --network none -v "${p}_${v}-before-restore:/from:ro" -v "${p}_${v}:/to" --entrypoint sh aetherspark/restic:local -c 'cp -a /from/. /to/'
      echo "${p}_${v}: put back"
    else
      echo "${p}_${v}: was empty before the drill, left empty"
    fi
  done
) && systemctl start aetherspark-stack
```

It must print a line for each of the five volumes and end with the stack started (`systemctl status aetherspark-stack --no-pager`: `active (exited)`, every container healthy). Then `python3 -I deploy/ca/ca.py status` shows the recorded root fingerprint, and `systemctl start aetherspark-consistency.service` ends with `consistency-last-ok` renewed (as in the drill above). Anything else, an error or a volume "in use": stop and send back the lines; the copies kept aside stay untouched. The `set -eu` block runs in a subshell, so an error ends the block, not your root shell. The copies stay until the stack has run a day; then remove them as below.

**After a drill that passed,** the volumes kept aside stay until the next morning's checks (step 6) have passed; then remove them, since the CA's copy holds its intermediate key:

```bash
docker volume ls -q --filter name=-before-restore
docker volume ls -q --filter name=-before-restore | xargs -r docker volume rm
```

### 6. Afterwards
1. **AetherSpark confirms in A-012** (a draft for your approval) that the desktop's local-only data is in the workstation backup (requirement 8). Only then the home infrastructure removes the desktop's binding and limits the backup port to the Spark.
2. **On the desktop,** once the binding is gone: its daily run only warns, as with no backup login; then delete the desktop's entered backup login (cutover design, stage 2, decision 12). The secret store has no delete command, so in WSL remove the four sealed files, then restart the stack:
   ```bash
   rm ~/.aetherspark/secrets/dev/backup-login-name.age ~/.aetherspark/secrets/dev/backup-login-password.age \
      ~/.aetherspark/secrets/dev/backup-address.age ~/.aetherspark/secrets/dev/backup-repository-path.age
   ```
   and in PowerShell `just down`, then `just up` (it warns that there is no backup login yet). Its sealed dev store and dev key keep their off-line copies.
3. **The next morning,** from the desk over SSH: the first nightly snapshot (`bash deploy/backup/backup.sh snapshots` lists one after 02:00), `consistency-last-ok` from 06:00 UTC, and the health check's heartbeat on the alerts page after 07:00 UTC. The home infrastructure's freshness check for the Spark's repository starts. When all three are there, remove the volumes the drill kept aside (step 5, "After a drill that passed"): `docker volume ls -q --filter name=-before-restore` must then list nothing.
4. **Record** the session below (a small pull request) and set the Status to "run"; the memory figure from step 3 goes into the design's decision 8. The drill is also the quarter's restore drill, now on the Spark (ADR-0013; the next is due by 2027-02-17): add a row to [restore-drill.md](restore-drill.md)'s Record with the snapshot, the key list and the result, and log in once with the spare security key that quarter ([spark-host.md](spark-host.md), "The two hardware keys"). The restore time goes against NFR-OPS-03 for Gate G6, with the host part (the console rehearsal) still open.

### Record (stage 2)
| Step | Result |
|---|---|
| Before 7 | the rehearsal of `--replace` and the way back |
| Before | |
| 1 | |
| 2 | |
| 3 | |
| 4 | |
| 5 | |
| 6 | |
| 6.3 | the kept-aside volumes removed |
