#!/usr/bin/env bash
# `just prices purge` (docs/architecture/prices.md, decision 3; ADR-0013 note of 2026-12-30): every
# licensed price on this machine deleted, as the provider's licence asks within 30 days after the
# subscription ends (unless a Retained Copy applies), or at any time. Run it on each machine that
# held prices: the desktop (`just prices purge`) and the Spark (`bash deploy/compose/stack/prices.sh
# purge` in the root shell).
#
#   1. the owner confirms (typed "yes" on the terminal; --yes for the stack test);
#   2. the pipeline paused, the price store dropped at once (DROP DATABASE prices SYNC, as the
#      migration owner) and created again empty from its own migrations, the pipeline started again
#      if it ran; the price folder emptied;
#   3. a ClickHouse volume a restore set aside (<project>_clickhouse-data-before-restore, which
#      holds prices too) removed once the owner confirms; while one remains, the purge is not done
#      and the command says so and exits 1;
#   4. the owner's reports that show prices (valuation-*) listed by name and deleted once the owner
#      confirms (their contents are never read here);
#   5. a dated record without data: what was deleted, kept in logs/prices-purge-<UTC time>.log.
#
# Exit status: 0 purged; 1 not purged (refused, or a copy left); 2 the stack is not running.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
# shellcheck source=deploy/compose/stack/owner-log.sh
. "$repo/deploy/compose/stack/owner-log.sh"
export AETHERSPARK_UID="${AETHERSPARK_UID:-$(id -u)}" AETHERSPARK_GID="${AETHERSPARK_GID:-$(id -g)}"

usage() { echo "usage: just prices purge" >&2; exit 1; }
[ "${1:-}" = purge ] || usage
shift
yes=0
if [ "${1:-}" = --yes ]; then yes=1; shift; fi
[ "$#" -eq 0 ] || usage

# The price folder as up.sh picks it; only a folder named prices is ever emptied
if [ -z "${AETHERSPARK_PRICES_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_PRICES_DIR=/var/lib/aetherspark/prices; else AETHERSPARK_PRICES_DIR=/srv/prices; fi
fi
# Named price_dir, never dir: owner_logged (owner-log.sh) runs the purge with a local dir of its
# own, the log folder, and bash lets a called function see its caller's locals, so a plain $dir in
# purge() would be the log folder (the stack test of PR 2 found the log folder emptied)
price_dir="$(realpath -e -- "$AETHERSPARK_PRICES_DIR" 2>/dev/null)" || { echo "prices: the price folder $AETHERSPARK_PRICES_DIR does not exist" >&2; exit 1; }
[ -d "$price_dir" ] && [ "$(basename "$price_dir")" = prices ] && [ "$price_dir" != / ] || { echo "prices: $price_dir is not a folder named prices: nothing deleted" >&2; exit 1; }
# A real price folder is one of policy.json's price_dirs, and only the owner, typing yes, empties
# it; --yes is for the stack test's own throw-away folder alone (the review of PR 2)
real=0
python3 -I -c 'import json, sys
sys.exit(0 if sys.argv[2] in json.load(open(sys.argv[1], encoding="utf-8"))["price_dirs"]["dirs"] else 1)' \
    "$repo/deploy/compose/policy.json" "$price_dir" && real=1
if [ "$real" = 1 ] && [ "$yes" = 1 ]; then
    echo "prices: --yes is for the stack test's folder only; on this machine you confirm each step: nothing deleted" >&2
    exit 1
fi
if [ "$real" = 0 ] && [ "$yes" = 0 ]; then
    echo "prices: $price_dir is not a price folder of deploy/compose/policy.json: nothing deleted" >&2
    exit 1
fi
reports="${AETHERSPARK_REPORTS_DIR:-$HOME/aetherspark-reports}"

compose=(docker compose -f "$repo/deploy/compose/stack/compose.yaml")
ch="$("${compose[@]}" ps -q clickhouse)"
[ -n "$ch" ] || { echo "prices: ClickHouse is not running: just up first" >&2; exit 2; }
project="$("${compose[@]}" config --format json | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["name"])')"

confirm() { # question: true with --yes, or when the owner types yes on the terminal
    local answer=
    [ "$yes" = 1 ] && return 0
    [ -r /dev/tty ] || return 1
    printf '%s Type yes to go on: ' "$1" >/dev/tty
    read -r answer </dev/tty || return 1
    [ "$answer" = yes ]
}

# Each step checks its own result: owner_logged runs this on the left of a pipeline guarded by ||,
# where bash does not apply set -e
purge() {
    local paused="" batches left=0 v found=0 names count vols
    echo "prices purge, $(date -u +%Y-%m-%dT%H:%M:%SZ), on this machine"
    confirm "Delete every licensed price on this machine: the price store and the files in $price_dir?" \
        || { echo "prices: nothing deleted (not confirmed)"; return 1; }
    paused="$("${compose[@]}" ps -q --status running pipeline)" || return 1
    if [ -n "$paused" ]; then
        "${compose[@]}" stop pipeline >/dev/null 2>&1 || { echo "prices: the pipeline did not stop: nothing deleted"; return 1; }
    fi
    docker exec "$ch" clickhouse-client --config-file /tmp/clickhouse/owner-client.xml -q "DROP DATABASE IF EXISTS prices SYNC" \
        || { echo "prices: the price store was NOT dropped"; return 1; }
    if docker exec "$ch" bash /clickhouse/migrate.sh >/dev/null 2>&1; then
        echo "- the price store: dropped, and created again empty"
    else
        echo "- the price store: dropped; not created again yet (the next just up creates it)"
    fi
    # The name and the policy are checked again here, in the function that deletes
    [ "$(basename "$price_dir")" = prices ] || { echo "prices: $price_dir is not a folder named prices: NOT emptied"; return 1; }
    batches="$(find "$price_dir" -mindepth 1 -maxdepth 1 | wc -l)" || return 1
    find "$price_dir" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + \
        || { echo "prices: the price folder $price_dir was NOT emptied"; return 1; }
    [ -z "$(find "$price_dir" -mindepth 1 -maxdepth 1)" ] || { echo "prices: the price folder $price_dir is not empty"; return 1; }
    echo "- the price folder $price_dir: $batches entries deleted, now empty"
    if [ -n "$paused" ]; then "${compose[@]}" start pipeline >/dev/null 2>&1 || echo "- the pipeline did not start again: just up starts it"; fi

    vols="$(docker volume ls -q)" || { echo "prices: the volumes could not be listed: NOT purged"; return 1; }
    for v in $(grep -xF "${project}_clickhouse-data-before-restore" <<<"$vols" || true); do
        found=1
        if confirm "Remove $v, the store a restore set aside? It holds prices too, and without it the last restore can no longer be undone."; then
            docker volume rm "$v" >/dev/null || { echo "- $v: could NOT be removed"; left=1; continue; }
            echo "- $v: removed"
        else
            echo "- $v: KEPT (it holds prices)"
            left=1
        fi
    done
    [ "$found" = 1 ] || echo "- copies a restore set aside: none"

    count=0
    echo "- the reports folder checked: $reports"
    if [ -d "$reports" ]; then
        names="$(find "$reports" -maxdepth 1 -type f -name 'valuation-*' -printf '%f\n')" \
            || { echo "prices: the reports folder could not be read: NOT purged"; return 1; }
        names="$(printf '%s\n' "$names" | LC_ALL=C sort)"
        count="$(printf '%s' "$names" | grep -c . || true)"
    fi
    if [ "$count" -gt 0 ]; then
        printf '%s\n' "$names" | sed 's/^/  /'
        if confirm "Delete these $count reports, which show prices?" \
            && find "$reports" -maxdepth 1 -type f -name 'valuation-*' -delete; then
            echo "- reports that show prices: $count deleted"
        else
            echo "- reports that show prices: $count KEPT"
            left=1
        fi
    else
        echo "- reports that show prices: none"
    fi
    if [ "$left" = 1 ]; then
        echo "prices: NOT purged: a copy above was kept; run it again once it may go"
        return 1
    fi
    echo "prices: purged; keep this record"
}

owner_lock prices-purge || exit $?
# And the stack's lock (up.sh, backup.sh): no start, backup or restore meanwhile, so no restore sets a
# store aside after the purge has looked for one
lock_dir="$(dirname "${AETHERSPARK_SECRETS_DIR:-${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/aetherspark/secrets}")"
mkdir -p "$lock_dir"
exec 8>"$lock_dir/stack.lock"
flock -n 8 || { echo "prices: a start, backup or restore of the stack is running: nothing deleted; try again when it ends" >&2; exit 1; }
owner_logged prices-purge purge
