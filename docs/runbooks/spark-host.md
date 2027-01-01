# Spark host (WP6.2)

How to set up the Spark's host after first boot, and how to run an ops session later. The design is [spark-host.md](../architecture/spark-host.md); this page is the order of work. Run it at the Spark's own keyboard and screen: the last step switches on the host firewall, and a mistake there must not cut off the session you are typing in. When something here goes wrong, [spark-console.md](spark-console.md) is the way back.

**Status:** run at arrival on 2026-11-07, at `v0.1.3`: steps 1 to 6 with YubiKey 1. Still open: the spare's login and `ssh-keygen -K` (step 6, when the spare is at home) and step 7's rehearsal. Ops sessions run from the stack's Compose project since the cutover's stage 1 (2026-12-05, below). Steps marked *(arrival)* read facts that are only known on the Spark; write each result into the Spark section of `.local.ref/site.md`.

## Before the Spark arrives
- **Two hardware security keys** (FIDO2; two YubiKey 5 NFC, bought): the first for daily use, the second a spare kept apart from it, so a lost or broken key does not lock you out. On the desktop, in PowerShell, once per key, with only that key plugged in: `ssh-keygen -t ed25519-sk -O resident -O application=ssh:spark-key1 -C spark-key1 -f $HOME\.ssh\spark_key1_ed25519_sk` (then `key2` for the spare). It asks for the key's FIDO2 PIN; touch the key only when asked (a touch at any other time types a one-time password). **Resident** means the key lives on the YubiKey, protected by its PIN, so the YubiKey alone can restore the small `_sk` file if the desktop is lost (`ssh-keygen -K`; Windows' built-in OpenSSH cannot do that, Linux can: step 6). Each `.pub` file is a line the Spark will accept; the `_sk` file is useless without its key. Until step 6 proves the restore, the two `_sk` files go on the offline USB copies with the tag key (rule L-002). The register of keys and where the spare is kept are the home infrastructure's (a request to it). Done 2026-10-29.
- **AetherSpark's tag signing key** (done 2026-10-27). Release tags are signed with AetherSpark's own SSH key, `~/.ssh/aetherspark-tag-signing` (ED25519, passphrase in the password manager, registered with the home infrastructure under rule L-002); the first signed tag is `v0.1.0`. The repository's git settings sign tags with it (`gpg.format ssh`, `user.signingkey`, `tag.gpgSign`). Its `.pub` line goes on the Spark as the only allowed signer; the line for step 3 is the same one used to check a tag on the desktop: `<your git email> namespaces="git" <the .pub line>`.
  - **Checking a tag on the desktop** (added 2026-12-15: `git tag -v` stops with "gpg.ssh.allowedSignersFile needs to be configured" without it). Once, in PowerShell in the repository, write that line to a file of its own (it holds only public values):
    ```powershell
    "$(git config user.email) namespaces=`"git`" $(Get-Content $HOME\.ssh\aetherspark-tag-signing.pub)" | Set-Content -Encoding ascii $HOME\.ssh\aetherspark_allowed_signers
    ```
    Then, after signing a tag: `git -c gpg.ssh.allowedSignersFile="$HOME\.ssh\aetherspark_allowed_signers" tag -v <tag>`. It must print `Good "git" signature for <your git email> with ED25519 key SHA256:0tfUwIAS…`, the fingerprint the Spark checks too.
- **The two settings files**, filled in from `.local.ref/site.md` (never in the repository):
  - `host.yml`, from [deploy/ansible/host.example.yml](../../deploy/ansible/host.example.yml): the admin account's name `spark-admin`, both keys' `.pub` lines, the desktop's and the router's addresses, the public time servers' addresses. The LAN connection's name is read at arrival.
  - `egress-rules.env`, from [deploy/host/egress-rules.env.example](../../deploy/host/egress-rules.env.example): the router, the Home range, the NAS address and port, and the host-mode values (LAN interface, router, desktop, the public time servers' addresses: the two Cloudflare publishes for time.cloudflare.com).

## 1. First boot (WP6.1)
On the AetherSpark network: first boot needs the internet and installs the full software image; do not interrupt it. **Decline** the analytics and crash-reporting question. **The admin account:** the setup asks for one; enter the full name `Spark admin` and the user name `spark-admin`, and the passphrase from the password manager's Spark admin entry. A role name, not your own: it keeps personal data out of the Spark's settings and logs, and the account can be handed over. The name is not a security control; the hardware keys, the desktop's address and the one allowed account are. Then the OS and firmware updates, the disk layout and the Docker check of WP6.1.

## 2. Observe *(arrival)*
At the console, as `spark-admin`. Write each answer down.

| Command | What to note |
|---|---|
| `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` | The host key's fingerprint, to compare at your first SSH login |
| `nmcli connection show` and `nmcli device` | The LAN connection's name (for `host.yml`) and the LAN interface (for `egress-rules.env`) |
| `resolvectl status` | That systemd-resolved is in use |
| `systemctl list-unit-files --state=enabled` and `systemctl list-timers` | Units not in the role's list that contact anything |
| `snap list` | The snaps to remove (`spark_host_snaps_removed`) |
| `lsmod \| grep -Ei 'wifi\|wlan\|bt\|mt7\|iwl\|80211'` | The Wi-Fi and Bluetooth drivers (`spark_host_radio_modules`) |
| `apt-cache policy` and `ls /etc/apt/sources.list.d` | Which sources serve installed packages (the ops allowlist) |
| `dpkg -l nvidia-dgx-telemetry cloud-init passim` | Which of them are installed |
| `systemctl show -p FragmentPath dgx-dashboard.service nvidia-dgx-telemetry.service` | Where NVIDIA's units live: one under `/etc/systemd/system` cannot be masked, the role then needs a change |
| `systemctl list-unit-files systemd-timesyncd.service` | That time comes from timesyncd (the role's time settings assume it) |

If any name differs from the role's defaults, change `host.yml` (or the defaults, in a pull request) before step 5.

## 3. Copy the settings
From the desktop (SSH still takes your password at this point, which is also your `sudo` password, so the Spark must be the real one):

```powershell
scp host.yml egress-rules.env <you>@<spark>:
```

The first connection shows the Spark's host key fingerprint and asks whether to trust it. **Compare it with the one you wrote down in step 2.** Only if they are the same, answer `yes`; if they differ, answer `no` and stop: something else answers at the Spark's address.

At the Spark's console:

```bash
sudo install -D -m 0600 -o root -g root ~/host.yml /etc/aetherspark/host.yml
sudo install -D -m 0600 -o root -g root ~/egress-rules.env /etc/aetherspark/egress-rules.env
echo '<your git email> namespaces="git" <your signing key .pub line>' | sudo tee /etc/aetherspark/allowed_signers
rm ~/host.yml ~/egress-rules.env
```

## 4. Bootstrap, at the console
The host still reaches the internet directly; after step 5 it reaches it only through the ops proxy.

```bash
# A root-owned checkout of a signed release tag
sudo git clone https://github.com/mpcs2013/aether-spark.git /opt/aetherspark
sudo git -C /opt/aetherspark checkout <tag>
sudo git -C /opt/aetherspark -c gpg.ssh.allowedSignersFile=/etc/aetherspark/allowed_signers verify-tag <tag>
# uv, from the same pinned image the dev container uses
id=$(sudo docker create ghcr.io/astral-sh/uv:0.13.3@sha256:bee0a2a458fd956c5df7b8b4c5fed2257b0af34866e3da7b51db0be3acb375d1)
sudo docker cp "$id:/uv" /usr/local/bin/uv && sudo docker rm "$id"
# The egress proxies' image, and the ops proxy running (the role's packages come through it)
cd /opt/aetherspark
sudo docker compose -f deploy/compose/egress/compose.yaml --profile egress-ops up -d --build --wait egress-ops
```

`verify-tag` must print `Good "git" signature for <your git email>`. Anything else: stop.

## 5. Apply the role, at the console
```bash
sudo /opt/aetherspark/deploy/ansible/run.sh
```

It ends with a summary line `localhost : ok=… changed=… failed=0`. **`failed=0` is what matters.** The last task switches on the host firewall. Run it a second time: now it must say `changed=0`. Then:

```bash
sudo aetherspark-egress-rules check
```

It must print `aetherspark-egress-rules: in place`.

## 6. Check from the desktop
| Do | Expect |
|---|---|
| `ssh -i $HOME\.ssh\spark_key1_ed25519_sk <you>@<spark>`, touch the key | You are in, with no question about the host key (it was trusted in step 3) |
| The same with the spare: `-i $HOME\.ssh\spark_key2_ed25519_sk`, the spare plugged in | You are in: the spare works before you need it |
| At the Spark's console, each YubiKey plugged into the Spark in turn: `cd $(mktemp -d) && ssh-keygen -K` (its PIN, touch), then `cat id_ed25519_sk_rk_spark-key*.pub` | A file `id_ed25519_sk_rk_spark-key1` (or `key2`) whose `.pub` line equals that key's line on the desktop: the YubiKey alone restores the key. Then delete the folder, and put the spare back where it is kept |
| `ssh -o PubkeyAuthentication=no <you>@<spark>` | `Permission denied (publickey)` |
| `ssh -i $HOME\.ssh\spark_key1_ed25519_sk -R 9999:localhost:22 <you>@<spark>` | `remote port forwarding failed` |

Then the design's tests S1–S12 and the egress tests E12, E14, E17 and E18, which we run together; the reboot test (S8) last: `sudo reboot`, log in again, run `check` again.

## 7. Rehearse the console runbook once
With [spark-console.md](spark-console.md) printed next to the Spark: follow its "SSH does not work" path once on purpose, while everything works, so the first time is not a real outage.

## The two hardware keys (rule L-002, point 8)
- **Where they live:** the daily key with you; the spare away from home, with the away backup disk, never with the printed recovery sheet. Their entries are in the home infrastructure's key register.
- **Quarterly, with the restore drill:** log in once with the spare (step 6's second row), then put it back. Tell the home infrastructure the date, for its register.
- **A key is lost or broken:** first take it off the Spark, then replace it. At the console: delete its line from `spark_host_admin_ssh_keys` in `/etc/aetherspark/host.yml` (`sudoedit`), then `sudo /opt/aetherspark/deploy/ansible/run.sh`; the role's check then accepts only the remaining key. A new key: `ssh-keygen -t ed25519-sk` on the desktop, add its `.pub` line the same way, run the role again, and tell the home infrastructure.

**Never add `spark-admin` (or any account) to the `docker` group**, even where NVIDIA's guides suggest it: membership is root without a password. Use `sudo docker`. The role's checks fail if anyone is in that group.

## Ops sessions (updates, about weekly)
The host reaches the internet only while the ops proxy runs, so every update starts and ends with it. Updates and the drift check work over SSH. **A full run of the role (`run.sh` without `--check`) happens at the console**: it can restart SSH and the network, and a run cut off halfway leaves the host closed.

**Since the stack runs on the Spark (2026-12-05, [cutover.md](cutover.md))**, the ops proxy comes from the stack's Compose project. The egress proxies' own project, used at arrival, makes networks with the same names and addresses, and Docker refuses the second set. The stack's project needs the Spark's settings, so the session runs in a root shell:

```bash
sudo -i
cd /opt/aetherspark
set -a; . /etc/aetherspark/stack.env; set +a
dc="docker compose -f deploy/compose/stack/compose.yaml -f deploy/compose/stack/spark.yaml"
$dc --profile egress-ops up -d --wait egress-ops
apt update && apt upgrade                  # held packages (Docker, NVIDIA toolkit) stay
# firmware: the client downloads itself and needs the proxy named; install only in a planned session
https_proxy=http://172.30.20.2:3128 fwupdmgr refresh && fwupdmgr get-updates
deploy/ansible/run.sh --check --diff       # drift: "changed=0 failed=0" means none
$dc --profile egress-ops rm -sf egress-ops
exit
```

Check mode means something only after the role has been applied once (step 5); before that it stops at files that do not exist yet. If check mode reports a change after an upgrade, a package switched something back on: run `deploy/ansible/run.sh` once **at the console**, then check mode again.

**A new release tag** (the whole session at the console). In the root shell above, with the ops proxy up:

```bash
git -c http.proxy=http://172.30.20.2:3128 fetch --tags
git checkout <new tag>
git -c gpg.ssh.allowedSignersFile=/etc/aetherspark/allowed_signers verify-tag <new tag>
```

`verify-tag` must print `Good "git" signature …`; anything else: stop, and run nothing from this checkout (a block pasted whole would run the next lines anyway, so they come only after the check; the security review of 2026-12-27). Then:

```bash
deploy/ansible/run.sh                      # twice: failed=0, then changed=0
bash deploy/compose/stack/build.sh         # pulls and builds through the proxy, then removes it
systemctl restart aetherspark-stack
systemctl status aetherspark-stack --no-pager
```

The restart stops the stack (its volumes stay) and starts it with the new images and settings; it ends `active (exited)`, and `docker ps` shows every container healthy. The build is a heavy job for the home infrastructure (exchange A-012): the equipment room's door open, stopped at 28 °C at the intake.

**A new release tag over SSH, without the role's run.** When the release changes nothing the role writes, the session needs no console. In the same root shell, after a good `verify-tag` (never in the same pasted block), run the role in check mode instead:

```bash
deploy/ansible/run.sh --check --diff
```

Go on over SSH only if it ends with `changed=0 failed=0`, or with `failed=0` and only changes that the release notes name as harmless to defer. Anything else waits for the console. Then `build.sh` and the restart as above. A deferred change stays until the next run of the role at the console. Check mode prints each change as a diff (`--- before` / `+++ after`); the real run prints only `changed:` under the task, so the two outputs are easy to tell apart.

*Deferred from the release with cutover stage 2's PR 2b (2026-12-19) until the stage 2 session at the console:* the role's run that switches swap off and installs the nightly backup. Until then check mode over SSH shows, and may show, exactly these as changes: `/etc/fstab`'s swap line and `/swap.img` (both to be removed), the two files `aetherspark-backup.service` and `aetherspark-backup.timer`, and, if `host.yml` names the NAS's address, one new line in `stack.env` (`AETHERSPARK_BACKUP_TARGET_ADDRESS`). They are harmless to defer: nothing runs the backup before the session, and the swap assertion and the timer's assertion wait for them ([cutover.md](../architecture/cutover.md), stage 2, decisions 5 and 13).

*Deferred as well from the release with cutover stage 2's PR 4b (2026-12-23, first tagged in `v0.2.8`), until the same session:* the role's run that puts the consistency check and the health check on their timers and admits the NAS's alerts through the host firewall. Until then check mode over SSH may also show exactly these as changes: the four files `aetherspark-consistency.service`, `aetherspark-consistency.timer`, `aetherspark-health.service` and `aetherspark-health.timer`; the task "Install and apply the rules in host mode" (the host firewall's script, whose one new line admits the NAS's address to 443; check mode shows the task, not a diff of the file); and, if `host.yml` names the NAS's address, a second new line in `stack.env` (`AETHERSPARK_NAS_SOURCE`). They are harmless to defer: nothing runs either check on a timer before the session (your own `check-consistency.sh` runs as before), the NAS sends no alerts before the session sets up its webhook, and without that `stack.env` line ntfy's NAS route admits only a documentation address (`192.0.2.1/32`) that no machine has. The timers' assertion waits for them in check mode ([cutover.md](../architecture/cutover.md), stage 2, decision 10). The assertion that `host.yml` and `egress-rules.env` name the same NAS address is not deferred: if check mode fails on it, stop and send back its line.

*From `v0.2.9` (the price store, [prices.md](../architecture/prices.md)), before check mode:* the role now makes the price folder `/srv/prices`, and its assertion that each stack folder exists with its owner and mode fails check mode while the folder is missing; the stack's start (`up.sh`) also stops without it. So make it by hand first, in the same root shell, exactly as the role would (owner and group `aetherspark`, mode 0750), and check it:

```bash
install -d -o aetherspark -g aetherspark -m 0750 /srv/prices
stat -c '%U:%G %a' /srv/prices
```

`stat` must print `aetherspark:aetherspark 750`; the role's later run then finds nothing to change there. Check mode may then also show one new line in `stack.env`, `AETHERSPARK_PRICES_DIR=/srv/prices`, harmless to defer: `up.sh`, the Compose file and `prices.sh` take `/srv/prices` when it is not set. The price folder stays empty until the owner's first fetch on the Spark (prices.md, Order of work, item 5). The release's other changes need no host step: the new generated secret (`postgres-data-price-job-password`) is made at the stack's start, the price store is created by its own migrations, and the restart recreates the runtime proxy and the ingester together with their fixed addresses. `build.sh` starts the ops proxy from the image already on the Spark, built from an older release; since `v0.2.9` both proxies read the shared rules from the checkout (`squid-common.conf`, mounted over the image's copy), so that older image starts with the new `ops.conf` (v0.2.8's copy lacks the `tunnel` ACL, and Squid would stop at start).

Anything else in check mode still waits for the console.

*Nothing was deferred from 2026-12-18 (`v0.2.5`) to that release.* The one line `AETHERSPARK_BACKUP_MARKER=…` in `stack.env`, deferred since `v0.2.2` (2026-12-08), was applied that evening over SSH, the only exception to the console rule so far: check mode showed that line alone, the owner ran the role once (`changed=1`, that task only), and check mode then gave `changed=0 failed=0`. So check mode on the next tag must end with `changed=0 failed=0`. The rest of that session (20:45–21:00 CET, announced in exchange A-012): `build exit 0`, the image check matched, 17 services healthy, the consistency check `exit 0` (4,106 filing and company rows, 7,377,201 facts), the golden check `36 ok, 0 failed` in 24.4 s; intake 26.0 → 25.5 °C.

**Does the pipeline's image hold the release's code?** On 2026-12-12 the Spark's first reload ran with the image of four days before, after a build whose output was not kept ([data-plane.md](../architecture/data-plane.md), the full reload under 5a's rules). So after every `build.sh`, before the restart, compare the Python files inside the image with the checkout, in the same root shell:

```bash
diff <(docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
        --pids-limit 64 --memory 512m --user 65534:65534 --entrypoint sh aetherspark/pipeline:local \
        -c 'cd /usr/local/lib/python3.12/site-packages && find aetherspark_common aetherspark_pipeline -name "*.py" | sort | xargs sha256sum') \
     <(cd src/python/aetherspark-common/src && find aetherspark_common -name '*.py' | LC_ALL=C sort | xargs sha256sum
       cd ../../aetherspark-pipeline/src && find aetherspark_pipeline -name '*.py' | LC_ALL=C sort | xargs sha256sum) \
  && echo "the pipeline image holds the checked-out code"
```

It must end with `the pipeline image holds the checked-out code`. Anything else lists each file that differs: do not restart; run `bash deploy/compose/stack/build.sh pipeline 2>&1 | tee /root/build-pipeline.log; echo "build exit ${PIPESTATUS[0]}"` (it starts and removes the ops proxy itself; it must end with `build exit 0`), and compare again. If it still differs: stop, no restart (the stack keeps running its old images), and keep the log for the diagnosis. The image runs with no network, read-only, without capabilities and as `nobody`; it only lists and hashes its own files.

**The Spark has no `just`.** In the root shell above, the desktop's commands are:

| Desktop | Spark |
|---|---|
| `just up` | `systemctl restart aetherspark-stack` (the boot service runs `deploy/compose/stack/up.sh`) |
| `just down` | `systemctl stop aetherspark-stack` (it runs `down.sh`) |
| `just secrets enter <name>` | `python3 -I deploy/secret-store/secret_store.py enter <name>` |
| `just ca status` | `python3 -I deploy/ca/ca.py status` |
| `just ca sign-request nas-backup <file>` | `python3 -I deploy/ca/ca.py sign-request nas-backup <file>` (the NAS's certificate, [certificates.md](certificates.md)) |
| `just taxonomies` | `bash deploy/compose/stack/taxonomies.sh` ([taxonomies.md](taxonomies.md)) |
| `just retry-failed` | `bash deploy/compose/stack/retry-failed.sh` |
| `just reload <list>` | `bash deploy/compose/stack/reload.sh <list>` |
| `just check-consistency` | `bash deploy/compose/stack/check-consistency.sh` (data-plane.md, 5b; read-only, exit 0 when every fact matches its filing) |
| `just brief <CIK or ticker> [date]` | `bash deploy/compose/stack/brief.sh <CIK or ticker> [date]` (research-brief.md; read-only, nothing logged; its output is the owner's only, ADR-0015; exit 0 printed, 1 refused, 2 a wrong call or a store not running) |
| *(Spark only, no recipe: the desktop has no model server)* | `bash deploy/compose/stack/advisor.sh <CIK or ticker> [date]` (advisor-slice.md, WP4b.5: questions about the brief's figures, answered by the chat's model, every number checked; needs the stack and the chat's model server started, [llm-chat.md](llm-chat.md); its output is the owner's only, ADR-0015; exit 0 after `/exit`, the brief's own code when the brief refused, 1 the model server not running or not answering) |
| `just screen [criteria]` | `bash deploy/compose/stack/screen.sh [criteria]` (screener.md, WP4b.2: every company's standard figures with growth, margins and debt to equity, filtered by name=value criteria; read-only; the report goes to `/root/aetherspark-reports/`, the owner's only, ADR-0015; exit 0 written, 1 refused, 2 a wrong call or a store not running) |
| `just golden [case]` | `bash tools/golden_check.sh [case]` (data-plane.md, 5c1b; the container runs as the stack's account from `stack.env`, never as root; reads `/srv/taxonomies` and the repository only, no network; exit 0 when every case matches) |

Any other Compose call names the Spark's settings file too: `docker compose -f deploy/compose/stack/compose.yaml -f deploy/compose/stack/spark.yaml …` (the `$dc` above).

## The Spark's firmware and console
- **After Power Loss Behavior: Auto Boot** (Advanced → Power On Behavior; Esc or Del at power-on, then Save and Exit). The owner's choice of 2026-11-09, checked at the console on 2026-12-05: after a power cut the Spark starts by itself, and the stack with it. The home infrastructure's test of the UPS's shutdown signal (A-012, requirement 19) checks the real case.
- **"No signal" on the console's screen:** the monitor was connected after the Spark started. `sudo reboot` over SSH with the monitor connected.
