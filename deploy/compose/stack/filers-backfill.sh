#!/usr/bin/env bash
# `just filers-backfill` (data-plane.md, 4c1), once after 4c1: for every stored filing without a row
# in ref.filing_filers, the SEC's header is fetched again and its filers recorded, and the filing's
# job contract becomes version 2 with them (done jobs included). Runs where the stack runs, after
# `just up`. It runs the ingester's own `filers-backfill` command inside the running ingester's
# container: the same database login, SEC contact, runtime proxy, pace and stop rule as the walk; no
# other login and no secret on the command line. Safe to run again: it takes only filings still
# without filers. Exit 0 when every filing was recorded, 1 when some were left at version 1 (listed
# again just before its end line, or with nothing run when another owner command or the backup job
# holds the owner commands' lock), 2 when the SEC's stop rule ended it, 3 when its log could not be
# written. Its output is also kept in logs/filers-backfill-<UTC time>.log (owner-log.sh).
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
# shellcheck source=deploy/compose/stack/owner-log.sh
. "$repo/deploy/compose/stack/owner-log.sh"
export AETHERSPARK_UID="${AETHERSPARK_UID:-$(id -u)}" AETHERSPARK_GID="${AETHERSPARK_GID:-$(id -g)}"
container="$(docker compose -f "$repo/deploy/compose/stack/compose.yaml" ps -q ingester)"
[ -n "$container" ] || {
    echo "filers-backfill: the ingester is not running: just up first (with the SEC contact entered)" >&2
    exit 2
}
# It writes the data Postgres: never while the backup job dumps it (cutover.md, stage 2, decision 8)
owner_lock filers-backfill || exit $?
owner_logged filers-backfill docker exec "$container" dotnet /app/AetherSpark.Ingester.dll filers-backfill
