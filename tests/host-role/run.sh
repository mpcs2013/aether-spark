#!/usr/bin/env bash
# The Spark host role (deploy/ansible/) in a container with systemd as PID 1 (docs/architecture/
# spark-host.md, "Tests"): apply, apply again (nothing may change), check mode (nothing may
# differ), then break each setting an assertion guards and expect that assertion to fail. Runs on
# the desktop (Docker Desktop) and in CI; needs Docker and internet access (image build, packages).
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
# Git Bash on Windows: container paths stay as written
export MSYS_NO_PATHCONV=1

name=aetherspark-host-role-test
image=aetherspark/host-role-test:local
fails=0
check() { # id, description, expected, actual
    if [ "$3" = "$4" ]; then printf 'PASS  %-4s %s\n' "$1" "$2"
    else printf 'FAIL  %-4s %s (expected %s, got %s)\n' "$1" "$2" "$3" "$4"; fails=$((fails + 1)); fi
}

docker build -q -t "$image" tests/host-role >/dev/null || { echo "role test image build failed"; exit 1; }
docker rm -f "$name" >/dev/null 2>&1
if [ "${AS_LAB_KEEP:-}" = 1 ]; then trap 'echo "kept: docker rm -f $name when done"' EXIT
else trap 'docker rm -f "$name" >/dev/null 2>&1' EXIT; fi
docker run -d --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock \
    --name "$name" "$image" >/dev/null || exit 1
inside() { docker exec "$name" bash -c "$1"; }
for _ in $(seq 60); do
    case "$(inside 'systemctl is-system-running 2>/dev/null')" in running | degraded) break ;; esac
    sleep 1
done

# The files the role needs, owned by root as on the Spark
inside 'mkdir -p /repo/deploy /repo/src'
for f in pyproject.toml uv.lock .python-version; do docker cp "$f" "$name:/repo/$f" >/dev/null || exit 1; done
docker cp deploy/ansible "$name:/repo/deploy/ansible" >/dev/null || exit 1
docker cp deploy/host "$name:/repo/deploy/host" >/dev/null || exit 1
docker cp src/python "$name:/repo/src/python" >/dev/null || exit 1
docker cp tests/host-role/host.yml "$name:/root/host.yml" >/dev/null || exit 1
inside 'chown -R root:root /repo /root/host.yml && chmod -R go-w /repo && chmod 0600 /root/host.yml'
# Swap as DGX OS has it (2026-12-19): a line in fstab and the file. The role reads the stand-in for
# /proc/swaps (host.yml), here with only its header line: no swap active
inside 'printf "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n" >/root/swaps
    echo "/swap.img none swap sw 0 0" >>/etc/fstab && touch /swap.img'

# ansible-lint (pinned in uv.lock) on the playbook and the role; it prints its findings
lint=$(inside 'cd /repo/deploy/ansible && uv run --frozen --only-group host ansible-lint --offline spark.yml 2>&1')
lint_rc=$?
check L "ansible-lint finds nothing" 0 "$lint_rc"
[ "$lint_rc" -eq 0 ] || printf '%s\n' "$lint" | tail -n 40

# The role as on the Spark (run.sh), unsigned: the copy has no tags. Prints the play recap's counts.
role() {
    docker exec -e AS_ROLE_UNSIGNED=1 "$name" bash /repo/deploy/ansible/run.sh \
        -e spark_host_vars_file=/root/host.yml "$@" >/tmp/aetherspark-role.log 2>&1
    local rc=$?
    grep -oE 'ok=[0-9]+ +changed=[0-9]+ +unreachable=[0-9]+ +failed=[0-9]+' /tmp/aetherspark-role.log | tail -n 1 \
        | sed -E 's/ +/ /g; s/^/rc='"$rc"' /'
}
counts() { sed -E 's/ok=[0-9]+ //; s/unreachable=[0-9]+ //'; }

first=$(role)
check R1 "first run applies the role" "rc=0 failed=0" "$(echo "$first" | counts | sed -E 's/ changed=[0-9]+//')"
[ "${first%% *}" = rc=0 ] || { echo "--- first run's log:"; tail -n 40 /tmp/aetherspark-role.log; }
check R2 "second run changes nothing" "rc=0 changed=0 failed=0" "$(role | counts)"
check R3 "check mode finds no difference" "rc=0 changed=0 failed=0" "$(role --check --diff | counts)"

# The stack's settings file (cutover.md): the account's own ids, the place, the addresses from host.yml
# shellcheck disable=SC2016 # expands inside the container
env_ok=$(inside 'f=/etc/aetherspark/stack.env; u=$(id -u aetherspark); g=$(id -g aetherspark)
    [ "$(stat -c "%U %a" $f)" = "root 600" ] && grep -qx "AETHERSPARK_UID=$u" $f && grep -qx "AETHERSPARK_GID=$g" $f \
        && grep -qx AETHERSPARK_PLACE=home.arpa $f && grep -qx AETHERSPARK_ADMIN_SOURCE=192.0.2.50/32 $f \
        && grep -qx AETHERSPARK_PUBLISH_ADDRESS=192.0.2.10 $f \
        && grep -qx AETHERSPARK_SECRETS_RECIPIENTS=/etc/aetherspark/age/recovery.pub $f \
        && grep -qx AETHERSPARK_BACKUP_MARKER=/srv/aetherspark/backup-last $f \
        && grep -qx AETHERSPARK_BACKUP_TARGET_ADDRESS=192.0.2.30 $f \
        && grep -qx AETHERSPARK_NAS_SOURCE=192.0.2.30/32 $f && echo yes || echo no')
check S "the stack's settings hold the account's ids, the place, host.yml's addresses and the backup marker, root-only" yes "$env_ok"
# The two checks on timers (cutover.md, stage 2, decision 10): the consistency check at 06:00 UTC
# with catch-up, only with the stack, writing its timestamp only after a check that passed; the
# health check every 5 minutes, whatever the stack's state
# shellcheck disable=SC2016 # expands inside the container
checks_ok=$(inside 'c=aetherspark-consistency h=aetherspark-health
    [ "$(systemctl show -P Requisite $c.service)" = aetherspark-stack.service ] \
        && systemctl show -P ExecStart $c.service | grep -q "deploy/compose/stack/check-consistency.sh " \
        && systemctl show -P ExecStartPost $c.service | grep -q "deploy/host/health_check.py mark-consistency " \
        && systemctl show -P EnvironmentFiles $c.service | grep -q "^/etc/aetherspark/stack.env " \
        && [ "$(systemctl show -P TimeoutStartUSec $c.service)" = 30min ] \
        && grep -qx "OnCalendar=\*-\*-\* 06:00:00 UTC" /etc/systemd/system/$c.timer \
        && [ "$(systemctl show -P Persistent $c.timer)" = yes ] \
        && [ -z "$(systemctl show -P Requisite $h.service)" ] \
        && systemctl show -P ExecStart $h.service | grep -q "deploy/host/health_check.py run " \
        && grep -qx "OnUnitActiveSec=5min" /etc/systemd/system/$h.timer \
        && for t in $c $h; do [ "$(systemctl is-enabled $t.timer)" = enabled ] && [ "$(systemctl is-active $t.timer)" = active ] || exit 1; done \
        && echo yes || echo no')
check S "the consistency check runs at 06:00 UTC with the stack, the health check every 5 minutes" yes "$checks_ok"
# The health check's round, for real on this Ubuntu's Python: no Docker, no token and no stack here,
# so the round finds no snapshot and no consistency check, keeps its messages for later and still
# ends well; its state is root's only
# shellcheck disable=SC2016 # expands inside the container
health_ok=$(inside 'd=/var/lib/aetherspark/health
    systemctl start aetherspark-health.service && [ "$(stat -c "%U %a" $d)" = "root 700" ] \
        && [ "$(stat -c "%U %a" $d/state.json)" = "root 600" ] \
        && grep -q "\"open\": {[^}]*\"backup\"" $d/state.json && grep -q "\"open\": {[^}]*\"consistency\"" $d/state.json \
        && grep -q "\"outbox\": \[{" $d/state.json && echo yes || echo no')
check S "the health check's round runs: no snapshot and no consistency check found, the messages kept, its state root's" yes "$health_ok"
# shellcheck disable=SC2016 # expands inside the container
cons_ok=$(inside 'systemctl start aetherspark-consistency.service 2>/dev/null && exit 1
    [ ! -e /srv/aetherspark/consistency-last-ok ] && echo yes || echo no')
check S "the consistency check does not start without the stack, and writes no timestamp" yes "$cons_ok"
# The nightly backup (cutover.md, decision 5): after the boot service and only with it, at 02:00
# with catch-up, enabled
# shellcheck disable=SC2016 # expands inside the container
timer_ok=$(inside 'u=aetherspark-backup
    [ "$(systemctl show -P Requisite $u.service)" = aetherspark-stack.service ] \
        && systemctl show -P After $u.service | tr " " "\n" | grep -qx aetherspark-stack.service \
        && systemctl show -P ExecStart $u.service | grep -q "deploy/backup/backup.sh run " \
        && systemctl show -P EnvironmentFiles $u.service | grep -q "^/etc/aetherspark/stack.env " \
        && grep -qx "OnCalendar=\*-\*-\* 02:00:00" /etc/systemd/system/$u.timer \
        && [ "$(systemctl show -P Persistent $u.timer)" = yes ] \
        && [ "$(systemctl is-enabled $u.timer)" = enabled ] && [ "$(systemctl is-active $u.timer)" = active ] \
        && echo yes || echo no')
check S "the nightly backup runs at 02:00 with catch-up, only after and with the stack's boot service" yes "$timer_ok"
swap_ok=$(inside 'grep -qE "^[^#]+[[:space:]]swap[[:space:]]" /etc/fstab || [ -e /swap.img ] && echo no || echo yes')
check S "no swap line in fstab and no swap file" yes "$swap_ok"
# shellcheck disable=SC2016 # expands inside the container
pub_ok=$(inside '[ "$(cat /etc/aetherspark/age/recovery.pub)" = "age1$(printf "q%.0s" $(seq 58))" ] \
    && [ "$(stat -c "%U %a" /etc/aetherspark/age/recovery.pub)" = "root 644" ] && echo yes || echo no')
check S "the recovery key's public half is next to the host key, from host.yml" yes "$pub_ok"

# Each break: the assertions (check mode, tag assert) must fail, and name what drifted
breaks=(
    "motd-news.timer unmasked|systemctl unmask motd-news.timer|systemctl mask motd-news.timer|not masked: motd-news.timer"
    "graphical boot|systemctl set-default graphical.target|systemctl set-default multi-user.target|the default target is graphical.target"
    "an earlier sshd file allows agent forwarding|echo AllowAgentForwarding yes >/etc/ssh/sshd_config.d/05-drift.conf|rm /etc/ssh/sshd_config.d/05-drift.conf|not in effect: allowagentforwarding no"
    "password login switched on|sed -i 's/^PasswordAuthentication no/PasswordAuthentication yes/' /etc/ssh/sshd_config.d/10-aetherspark.conf|sed -i 's/^PasswordAuthentication yes/PasswordAuthentication no/' /etc/ssh/sshd_config.d/10-aetherspark.conf|not in effect: passwordauthentication no"
    "an extra authorised key|echo 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExtcmFrZXlvbmx5Zm9ydGhldGVzdG5vdHJlYWw drift' >>/etc/ssh/authorized_keys/spark-admin|sed -i '\$d' /etc/ssh/authorized_keys/spark-admin|the key file holds 3 keys"
    "keys read from the account's own folder|echo 'AuthorizedKeysFile .ssh/authorized_keys' >/etc/ssh/sshd_config.d/05-drift.conf|rm /etc/ssh/sshd_config.d/05-drift.conf|not in effect: authorizedkeysfile /etc/ssh/authorized_keys/%u"
    "a unit that is not installed loses its mask|systemctl unmask passim.service|systemctl mask passim.service|not masked"
    "a member in the docker group|groupadd docker && usermod -aG docker spark-admin|groupdel docker|the docker group has members"
    "IPv6 switched on|sysctl -qw net.ipv6.conf.all.disable_ipv6=0|sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1|disable_ipv6 (all, default): 0"
    "the age key readable by all|chmod 0644 /etc/aetherspark/age/host.key|chmod 0400 /etc/aetherspark/age/host.key|not root-only 0400"
    "the stack's account given a login shell|usermod -s /bin/bash aetherspark|usermod -s /usr/sbin/nologin aetherspark|the stack's account aetherspark has drifted"
    "the stack's account in another group|usermod -aG adm aetherspark|gpasswd -d aetherspark adm >/dev/null|the stack's account aetherspark has drifted"
    "the sealed store readable by all|chmod 0755 /srv/aetherspark/secrets|chmod 0700 /srv/aetherspark/secrets|/srv/aetherspark/secrets is missing or not root 0700"
    "the raw folder given to root|chown root:root /srv/raw|chown aetherspark:aetherspark /srv/raw|/srv/raw is missing or not aetherspark 0750"
    "the price folder given to root|chown root:root /srv/prices|chown aetherspark:aetherspark /srv/prices|/srv/prices is missing or not aetherspark 0750"
    "the in-memory folder readable by all|chmod 0755 /run/aetherspark/secrets|chmod 0700 /run/aetherspark/secrets|/run/aetherspark/secrets is missing or not aetherspark 0700"
    "the stack not started at boot|systemctl disable -q aetherspark-stack.service|systemctl enable -q aetherspark-stack.service|aetherspark-stack.service is disabled"
    "the nightly backup off its timer|systemctl disable -q aetherspark-backup.timer|systemctl enable -q aetherspark-backup.timer|aetherspark-backup.timer is disabled"
    "the consistency check off its timer|systemctl disable -q aetherspark-consistency.timer|systemctl enable -q aetherspark-consistency.timer|aetherspark-health.timer are disabled and enabled"
    "the health check off its timer|systemctl disable -q aetherspark-health.timer|systemctl enable -q aetherspark-health.timer|aetherspark-health.timer are enabled and disabled"
    "the host firewall's settings name another NAS|printf 'AS_NAS_ADDR=\"192.0.2.31\"\n' >/etc/aetherspark/egress-rules.env|rm /etc/aetherspark/egress-rules.env|the NAS's address differs"
    "swap switched on|printf '/swap.img file 16777212 88 -2\n' >>/root/swaps|sed -i '\$d' /root/swaps|swap is active (/swap.img)"
    "node-exporter on every address|sed -i 's/127.0.0.1:9100/:9100/' /etc/default/prometheus-node-exporter && systemctl restart prometheus-node-exporter|sed -i 's/=:9100/=127.0.0.1:9100/' /etc/default/prometheus-node-exporter && systemctl restart prometheus-node-exporter|listens beyond loopback"
)
for b in "${breaks[@]}"; do
    IFS='|' read -r what break restore expect <<<"$b"
    inside "$break"
    sleep 1
    out=$(role --check --tags assert)
    if [ "${out%% *}" != rc=0 ] && grep -F -- "$expect" /tmp/aetherspark-role.log >/dev/null; then r=found; else r=missed; fi
    check A "assertions find: $what" found "$r"
    inside "$restore"
done
sleep 1
check A "all breaks undone: the assertions pass" "rc=0 changed=0 failed=0" "$(role --check --tags assert | counts)"
# The control for the NAS's break: the host firewall's settings with host.yml's address pass
inside "printf 'AS_HOME_SUBNETS=\"198.51.100.0/24\"\nAS_NAS_ADDR=\"192.0.2.30\"\nAS_NAS_PORT=\"8002\"\n' >/etc/aetherspark/egress-rules.env"
check A "the host firewall's settings name host.yml's NAS address: the assertions pass" "rc=0 changed=0 failed=0" \
    "$(role --check --tags assert | counts)"
inside 'rm /etc/aetherspark/egress-rules.env'

# Swap that comes back after the role's run: a full check-mode run fails on it too (the assertion
# waits only while the role's own swap change is pending, never for swap that is simply on)
inside "printf '/swap.img file 16777212 88 -2\n' >>/root/swaps"
out=$(role --check --diff)
if [ "${out%% *}" != rc=0 ] && grep -F -- "swap is active (/swap.img)" /tmp/aetherspark-role.log >/dev/null; then r=found; else r=missed; fi
check D "check mode finds swap that came back after the role's run" found "$r"
inside "sed -i '\$d' /root/swaps"

# A file the role writes, changed: check mode reports it (no assertion needed)
inside 'echo "DNSStubListener=no" >>/etc/systemd/resolved.conf.d/90-aetherspark.conf'
drift=$(role --check --diff | counts)
case "$drift" in *" changed=0 "*) r=no ;; *" changed="*) r=yes ;; *) r=no ;; esac
check D "check mode finds a changed resolver file" yes "$r"
inside "sed -i '\$d' /etc/systemd/resolved.conf.d/90-aetherspark.conf"
check D "the file restored: check mode finds no difference" "rc=0 changed=0 failed=0" "$(role --check | counts)"

# run.sh's gates (without AS_ROLE_UNSIGNED): a copy of the checkout as a git repository, a
# throwaway signing key as the only allowed signer; --version stands in for a run of the role
# shellcheck disable=SC2016 # expands inside the container
inside 'set -e
    rm -rf /trust && cp -a /repo /trust && rm -rf /trust/.venv && cd /trust
    git init -q && git config user.email test@example.invalid && git config user.name test
    git config gpg.format ssh && ssh-keygen -q -t ed25519 -N "" -f /root/tagkey && ssh-keygen -q -t ed25519 -N "" -f /root/otherkey
    git config user.signingkey /root/tagkey.pub && git add -A && git commit -qm test && git tag -s -m test v0.0.1-test
    echo "test@example.invalid namespaces=\"git\" $(cat /root/tagkey.pub)" >/etc/aetherspark/allowed_signers'
gate() { # what to change first (run in /trust); prints ok when run.sh lets the run through
    inside "cd /trust && { $1; } && deploy/ansible/run.sh --version 2>&1" >/tmp/aetherspark-gate.log 2>&1
    if grep '^ansible-playbook' /tmp/aetherspark-gate.log >/dev/null; then echo ok; else echo refused; fi
}
# A trust-chain case that fails prints what run.sh said and the checkout's state (a CI-only failure
# must show its evidence)
gate_check() { # description, expected, change
    local before=$fails
    check T "$1" "$2" "$(gate "$3")"
    if [ "$fails" -ne "$before" ]; then
        echo "--- run.sh said:"; tail -n 5 /tmp/aetherspark-gate.log
        echo "--- the checkout:"
        inside 'cd /trust && git tag -l && git log --oneline -1 && git status --porcelain | head -n 5
            find . -path ./.venv/.lock -prune -o \( ! -user root -o \( ! -type l \( -perm /002 -o \( -perm /020 ! -group root \) \) \) \) -print | head -n 5'
    fi
}
gate_check "a release tag signed with the allowed key" ok 'true'
gate_check "a commit without a tag" refused 'git commit -q --allow-empty -m next'
gate_check "a tag without a signature" refused 'git tag v0.0.2-test'
gate_check "a tag signed with another key" refused \
    'git -c user.signingkey=/root/otherkey.pub tag -s -m other v0.0.3-test HEAD~0 && git tag -d v0.0.2-test >/dev/null'
inside 'cd /trust && git tag -d v0.0.3-test >/dev/null && git reset -q --hard HEAD~1'
gate_check "back at the signed tag" ok 'true'
gate_check "a checkout with local changes" refused 'echo "# changed" >>deploy/ansible/spark.yml'
inside 'cd /trust && git checkout -q -- deploy/ansible/spark.yml'
gate_check "a file another account owns" refused 'chown nobody deploy/ansible/spark.yml'
inside 'chown root /trust/deploy/ansible/spark.yml'
gate_check "a file others may write" refused 'chmod o+w deploy/ansible/spark.yml'
inside 'chmod o-w /trust/deploy/ansible/spark.yml'

echo "not in this container (the Spark's own tests): radios, held packages, Ubuntu Pro news,"
echo "the LAN connection and resolv.conf, Docker's proxy, the UPS client, the rules (the host lab),"
echo "the stack's start at boot (no Docker here: the unit is enabled, not run)"
if [ "$fails" -eq 0 ]; then echo "host role: all passed"; else echo "host role: $fails failed"; fi
[ "$fails" -eq 0 ]
