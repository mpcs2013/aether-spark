#!/usr/bin/env bash
# `just up` (compose-base.md, "`just up` and `just down`"): secrets into memory, the CA, missing or
# expired certificates, then every service until healthy. Runs in WSL2 or on the Spark. Extra
# arguments are added to every Compose call (the tests add their overlay with -f, relative to the
# repository). Paths are absolute: on WSL2's /mnt/c the working folder can briefly vanish.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
# Keycloak's admin route admits one source. Its default is the ingress gateway, which is "this
# machine" on the desktop; on the Spark it must name the owner's desktop (compose-base.md, PR 5a)
if [ "${AETHERSPARK_PLACE:-localhost}" != localhost ] && [ -z "${AETHERSPARK_ADMIN_SOURCE:-}" ]; then
    echo "up: set AETHERSPARK_ADMIN_SOURCE to the owner's desktop address (.local.ref/) first" >&2
    exit 2
fi
# On the Spark the host itself too (the ingress gateway), for Keycloak's tool below: the host
# firewall lets only root reach Traefik there (flow H12, docs/architecture/cutover.md)
if [ "${AETHERSPARK_PLACE:-localhost}" = home.arpa ]; then
    export AETHERSPARK_ADMIN_SOURCE="$AETHERSPARK_ADMIN_SOURCE,172.30.30.1/32"
fi
export AETHERSPARK_UID="${AETHERSPARK_UID:-$(id -u)}" AETHERSPARK_GID="${AETHERSPARK_GID:-$(id -g)}"
# shellcheck source=deploy/compose/stack/images.sh
. "$repo/deploy/compose/stack/images.sh"
# One at a time with the backup job (cutover.md, decision 5; deploy/backup/backup.sh, lock_file): a
# start waits for a running backup or restore, up to 30 minutes, and holds the lock while it runs
# the job itself, which then does not take it again. Its folder is made ready first: after a restart,
# Docker may have made it as root (images.sh, stack_lock_ready)
lock_dir="$(dirname "${AETHERSPARK_SECRETS_DIR:-${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/aetherspark/secrets}")"
stack_lock_ready "$repo" "$lock_dir" || exit 2
exec 9>"$lock_dir/stack.lock"
flock -w 1800 9 || { echo "up: a backup or restore still runs after 30 minutes: try again when it ends" >&2; exit 2; }
export AETHERSPARK_STACK_LOCK_HELD=1
# The services this start leaves running, for the Spark's health check (cutover.md, stage 2,
# decision 10), written below once all are healthy; until then, and after `just down`, there is no
# list and the check looks at no container (a failed start fails the boot service, which it reports)
services_file="$lock_dir/stack-services.json"
rm -f "$services_file"
mapfile -t extra < <(stack_overlay "$repo")
for arg in "$@"; do
    if [ -f "$repo/$arg" ]; then extra+=("$repo/$arg"); else extra+=("$arg"); fi
done
dc() { docker compose -f "$repo/deploy/compose/stack/compose.yaml" "${extra[@]}" "$@"; }

# The raw SEC downloads' folder (data-plane.md, decision 9; policy.json raw_dirs): E: on the
# desktop (WSL2), /srv/raw on the Spark (made by its host role, WP6.4). Never made under /srv here
if [ -z "${AETHERSPARK_RAW_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_RAW_DIR=/mnt/e/aetherspark/raw; else AETHERSPARK_RAW_DIR=/srv/raw; fi
fi
export AETHERSPARK_RAW_DIR
case "$AETHERSPARK_RAW_DIR" in /mnt/*) mkdir -p "$AETHERSPARK_RAW_DIR" ;; esac
[ -d "$AETHERSPARK_RAW_DIR" ] && [ -w "$AETHERSPARK_RAW_DIR" ] || {
    echo "up: the raw folder $AETHERSPARK_RAW_DIR must exist and be writable by the stack user" >&2
    exit 2
}
# The licensed prices' raw files (docs/architecture/prices.md, section 1; policy.json price_dirs),
# read-only for the pipeline: inside WSL2 on the desktop, never on a Windows drive (the owner's
# choice of 2026-12-30), /srv/prices on the Spark (its host role). Never in a backup (ADR-0013 note
# of 2026-12-30). Never made here: on the desktop the owner makes it once (the message says how)
if [ -z "${AETHERSPARK_PRICES_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_PRICES_DIR=/var/lib/aetherspark/prices; else AETHERSPARK_PRICES_DIR=/srv/prices; fi
fi
export AETHERSPARK_PRICES_DIR
[ -d "$AETHERSPARK_PRICES_DIR" ] || {
    echo "up: the price folder $AETHERSPARK_PRICES_DIR must exist: on the desktop, once, in WSL:" >&2
    echo "    sudo install -d -o \"\$(id -un)\" -g \"\$(id -gn)\" -m 0700 $AETHERSPARK_PRICES_DIR" >&2
    echo "    (on the Spark its host role makes it)" >&2
    exit 2
}
# The taxonomy store (policy.json taxonomy_dirs; docs/runbooks/taxonomies.md), read-only for the
# pipeline: E: on the desktop, /srv/taxonomies on the Spark (its host role). Filled by `just taxonomies`
if [ -z "${AETHERSPARK_TAXONOMY_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_TAXONOMY_DIR=/mnt/e/aetherspark/taxonomies; else AETHERSPARK_TAXONOMY_DIR=/srv/taxonomies; fi
fi
export AETHERSPARK_TAXONOMY_DIR
case "$AETHERSPARK_TAXONOMY_DIR" in /mnt/*) mkdir -p "$AETHERSPARK_TAXONOMY_DIR" ;; esac
[ -d "$AETHERSPARK_TAXONOMY_DIR" ] || {
    echo "up: the taxonomy store $AETHERSPARK_TAXONOMY_DIR must exist" >&2
    exit 2
}

# The images (images.sh). On the Spark they are built and pulled only in the owner's session,
# through the ops proxy (build.sh; docs/architecture/cutover.md): at boot no proxy runs, so the boot
# service starts only what is already there, Traefik's pulled image included
if [ "${AETHERSPARK_PLACE:-localhost}" = home.arpa ]; then
    mapfile -t missing < <(stack_missing_images dc)
    if [ "${#missing[@]}" -gt 0 ]; then
        echo "up: not on this machine: ${missing[*]}; build and pull them in an owner session" \
            "(deploy/compose/stack/build.sh, docs/runbooks/cutover.md)" >&2
        exit 2
    fi
else
    dc build "${stack_images[@]}"
fi
python3 -I "$repo/deploy/secret-store/secret_store.py" generate
python3 -I "$repo/deploy/secret-store/secret_store.py" unseal
python3 -I "$repo/deploy/ca/ca.py" prepare
# The ingester waits for the SEC contact, an entered secret (docs/runbooks/secrets.md): without its
# file Docker would make a root-owned folder in its place, so the ingester is left out until then
secrets_dir="${AETHERSPARK_SECRETS_DIR:-${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/aetherspark/secrets}"
without=()
if [ ! -f "$secrets_dir/sec-user-agent-contact" ]; then
    echo "up: the ingester is not started until the SEC contact is entered: just secrets enter sec-user-agent-contact" >&2
    without+=(--scale ingester=0)
fi
# The pipeline waits for the taxonomies: without them every job would fail on its first schema
if [ ! -f "$AETHERSPARK_TAXONOMY_DIR/MANIFEST.sha256" ]; then
    echo "up: the pipeline is not started until the taxonomy store is filled: just taxonomies" >&2
    without+=(--scale pipeline=0)
fi
# Always new containers: Docker Desktop mounts a secret file as it was when the container was
# created, and unseal has just written new files (after a restart of WSL the old ones are gone)
dc up -d --wait --force-recreate step-ca
# The running renewers stop before the bootstrap (#147): each keeps its certificate and key in
# memory, and one that renews after the bootstrap wrote a new pair would write a certificate for its
# old key over the new one. The line after the bootstrap starts them again from the files
mapfile -t renewers < <(dc config --services | grep -- '-renewer$')
dc stop "${renewers[@]}"
dc run --rm cert-bootstrap
# The renewers start right after the bootstrap, before the rest, and the round after it leaves them
# running: a certificate the bootstrap kept must not expire before its renewer runs, since the
# renewal authenticates with it. With the test's 3-minute certificates the whole round took over a
# minute on the desktop, longer than a kept one had left (#170, 2026-12-03)
dc up -d --wait --force-recreate "${renewers[@]}"
mapfile -t others < <(dc config --services | grep -v -- '-renewer$')
dc up -d --wait --force-recreate "${without[@]}" "${others[@]}"
# The list: the project and every service now running (one-shot steps have ended, a service left
# out above is not on it). A service on it that stops or turns unhealthy is a problem for the check
dc ps --status running --format json | python3 -I -c 'import json, os, sys
text = sys.stdin.read().strip()
rows = json.loads(text) if text.startswith("[") else [json.loads(line) for line in text.splitlines() if line.strip()]
projects = {r["Project"] for r in rows}
if len(projects) != 1:
    sys.exit("up: the running services do not belong to one project")
out = {"project": projects.pop(), "services": sorted({r["Service"] for r in rows})}
tmp = sys.argv[1] + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(out, f)
    f.write("\n")
os.replace(tmp, sys.argv[1])' "$services_file"
# The aetherspark realm as the repository says (deploy/keycloak/admin.py apply): Keycloak imports
# the realm file only into an empty database. Skipped before `just keycloak setup` has run
python3 -I "$repo/deploy/keycloak/admin.py" apply --if-ready \
    || echo "up: the realm does not match the repository; see docs/runbooks/keycloak-admin.md" >&2
# Once a day, a snapshot to the backup target (docs/architecture/backup-job.md). A missing login or
# an unreachable target is a warning: the stack is up either way. On the Spark its own timer makes
# the nightly snapshot instead (aetherspark-backup.timer, cutover.md decision 5), so a start never
# adds one and the NAS's limit of three in 26 hours keeps room for one by hand
if [ "${AETHERSPARK_PLACE:-localhost}" != home.arpa ]; then
    bash "$repo/deploy/backup/backup.sh" run --if-due "$@" \
        || echo "up: the backup failed; see docs/runbooks/restore-drill.md" >&2
fi
# The intermediate's expiry is watched, not remembered (exit 1 below 60 days: renew it)
python3 -I "$repo/deploy/ca/ca.py" status || echo "up: see docs/runbooks/certificates.md" >&2
