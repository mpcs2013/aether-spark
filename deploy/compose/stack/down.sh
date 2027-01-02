#!/usr/bin/env bash
# `just down`: stop the stack and empty the in-memory secrets folder; volumes stay. Extra arguments
# are added to the Compose call, as for up.sh.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
# shellcheck source=deploy/compose/stack/images.sh
. "$repo/deploy/compose/stack/images.sh"
mapfile -t extra < <(stack_overlay "$repo")
for arg in "$@"; do
    if [ -f "$repo/$arg" ]; then extra+=("$repo/$arg"); else extra+=("$arg"); fi
done
# A running backup or restore first (the shared lock, deploy/backup/backup.sh): up to a minute, then
# the stop goes ahead anyway, inside the boot service's stop time at a shutdown. The job's own
# cleanup then finds the stack gone and says so
lock_dir="$(dirname "${AETHERSPARK_SECRETS_DIR:-${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/aetherspark/secrets}")"
# A folder this account cannot write (Docker made it as root after a restart, images.sh,
# stack_lock_ready): no lock, and the stop goes ahead; the secret store's clear below names it, with
# the command that removes it (2027-01-02: the lock stopped the start with a bare "Permission denied")
if [ -d "$lock_dir" ] && [ ! -w "$lock_dir" ]; then
    echo "down: $lock_dir cannot be written by $(id -un): stopping without the lock" >&2
elif [ -d "$lock_dir" ]; then
    exec 9>"$lock_dir/stack.lock"
    flock -w 60 9 || echo "down: a backup or restore still runs after a minute; stopping anyway" >&2
    # A stack stopped on purpose: the health check stops looking at its containers (up.sh)
    rm -f "$lock_dir/stack-services.json"
fi
docker compose -f "$repo/deploy/compose/stack/compose.yaml" "${extra[@]}" --profile '*' down
python3 -I "$repo/deploy/secret-store/secret_store.py" clear
