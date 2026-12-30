#!/usr/bin/env bash
# ClickHouse's migrations (docs/architecture/data-plane.md, section 2 and decision 7; ADR-0007:
# versioned SQL files), run by run.sh at every start, before the server reports healthy. As the
# migration owner (data_owner) from this container's loopback: the only user that may create, alter
# or drop. Each file of migrations/ (NNNN_name.sql, in name order) is applied once and recorded in
# meta.migrations with its SHA-256; a file that changed after it was applied stops the start, so a
# migration is never edited, only followed by a new one. ClickHouse has no transactions for these
# statements: every statement in a file must be safe to run again (IF NOT EXISTS), so that a file
# that failed half-way is applied whole at the next start.
#
# Then the price store's (docs/architecture/prices.md, decision 2): the files of migrations-prices/,
# the same way, recorded in its own log, prices.migrations. A restore brings back meta.migrations
# but never prices, so the price store is created again here, while the main migrations apply none
# (the restore's check reads only the main line below, whose words the price store's line never
# contains). The same happens after `just prices purge`.
set -euo pipefail
owner() { clickhouse-client --config-file /tmp/clickhouse/owner-client.xml "$@"; }

# Called directly, never inside $(...), where bash would not stop at a failing statement (it clears
# set -e there): a file that fails is never recorded, and the start stops (the review of PR 2)
applied=0
apply() { # folder, log table: applies the folder's files not in the log; counts them in $applied
    local dir=$1 table=$2 file name sum known
    applied=0
    for file in "$dir"/*.sql; do
        [ -e "$file" ] || continue
        name="$(basename "$file")"
        [[ "$name" =~ ^[0-9]{4}_[a-z0-9_]+\.sql$ ]] || { echo "clickhouse: $name is not NNNN_name.sql" >&2; exit 1; }
        sum="$(sha256sum "$file" | cut -d' ' -f1)"
        known="$(owner --param_name="$name" -q "SELECT sha256 FROM $table WHERE name = {name:String}")"
        if [ -n "$known" ]; then
            [ "$known" = "$sum" ] || { echo "clickhouse: $name changed after it was applied: add a new migration instead" >&2; exit 1; }
            continue
        fi
        owner --queries-file "$file"
        owner --param_name="$name" --param_sum="$sum" -q "INSERT INTO $table (name, sha256) VALUES ({name:String}, {sum:String})"
        applied=$((applied + 1))
        echo "clickhouse: migration $name applied ($table)"
    done
}

owner -q "CREATE DATABASE IF NOT EXISTS meta"
owner -q "CREATE TABLE IF NOT EXISTS meta.migrations (name String, sha256 String, applied_at DateTime64(3, 'UTC') DEFAULT now64(3)) ENGINE = MergeTree ORDER BY name"
apply /clickhouse/migrations meta.migrations
echo "clickhouse: migrations up to date ($applied applied now)"

owner -q "CREATE DATABASE IF NOT EXISTS prices"
owner -q "CREATE TABLE IF NOT EXISTS prices.migrations (name String, sha256 String, applied_at DateTime64(3, 'UTC') DEFAULT now64(3)) ENGINE = MergeTree ORDER BY name"
apply /clickhouse/migrations-prices prices.migrations
echo "clickhouse: the price store is current, $applied of its files applied now"
