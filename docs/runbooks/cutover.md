# Cutover, stage 1 — the stack on the Spark (P6)

The owner's session that starts AetherSpark's stack on the Spark, next to the desktop's ([cutover design](../architecture/cutover.md)). About 3 to 4 hours, most of it waiting for the image builds. **Status:** ready; not run yet. Target: the weekend of 2026-12-19/20, announced to the home infrastructure at least seven days ahead (exchange A-012).

**In plain words.** The Spark gets its own copy of the stack: its own certificate authority for `*.aether.home.arpa`, its own secrets, a fresh Keycloak with your security key registered again. It starts by itself at every boot. Nothing moves from the desktop, and the desktop stays the system of record with its backups. If anything goes wrong, the Spark can be wiped and set up again at no cost ("Start over" below).

**What this session does not do:** no data (the SEC walk and the load come later, as announced night jobs after 4c2), no backups from the Spark, no alerts. Those are stage 2.

## Concepts
- **The boot service** (`aetherspark-stack.service`) runs `just up` at every boot, as root, from the release checkout `/opt/aetherspark`. The containers themselves run as the system account `aetherspark`, which has no login and is not in the `docker` group.
- **Two keys for every secret.** Each production secret is sealed so that either the Spark's own key or your offline recovery key opens it. The recovery key's private half never touches the Spark; you keep it with the recovery sheet. If the Spark dies, the sealed files from a backup plus the recovery key give every secret back.
- **A root shell for the session.** The stack's tools need root (Docker) and the Spark's settings (`/etc/aetherspark/stack.env`). Step 4 opens one root shell that has both. Close it when the session ends.
- **Built only in your sessions.** The Spark reaches the internet only through the ops proxy. Its image builds run in your session through that proxy; the boot service starts only images that are already built.

## Before the session (desktop)
1. **Merged:** the cutover pull requests #175 to #178 and this runbook's.
2. **The release tag.** In the main folder, `git pull`, then check that `git log -1` shows the last merged pull request (a tag on the wrong commit had to be redone once). Then:

   ```powershell
   git tag -s v0.2.0 -m "v0.2.0: the stack on the Spark (cutover stage 1)"
   git push origin v0.2.0
   ```

3. **The recovery key.** In WSL (`wsl -d Ubuntu-24.04`):

   ```bash
   age-keygen
   ```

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
sudo git checkout v0.2.0
sudo git -c gpg.ssh.allowedSignersFile=/etc/aetherspark/allowed_signers verify-tag v0.2.0
sudo docker compose -f deploy/compose/egress/compose.yaml --profile egress-ops rm -sf egress-ops
```

`verify-tag` must print `Good "git" signature for <your git email>`. Anything else: stop.

The last line stops the proxy: a running proxy keeps the allowlist it started with, and this release adds hosts the builds need. Step 5 starts it again with the new list.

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
A full run of the role happens at the console: it can restart SSH and the network (spark-host.md, "Ops sessions").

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
```

Every command until step 9 runs in this shell.

## 5. Build the images (about 1 to 2 hours)
```bash
bash deploy/compose/stack/build.sh
echo "exit $?"
```

It must end with `exit 0`. If the ops proxy refused a host, it lists the host before it ends: note the list and stop. A new host goes onto the allowlist only after review. Two things are confirmed here for the first time (cutover.md, decision D4): that Docker's builder sends `ADD` downloads through the proxy, and that the runtime proxy's image builds for arm64 from `ports.ubuntu.com`.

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
The Spark holds no data of value in stage 1. In a root shell with the settings (step 4):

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
*(empty until the session)*
