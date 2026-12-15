#!/usr/bin/env bash
# `just reload <list file>` (data-plane.md, 4c2): the filings named in the list file are loaded
# again under the pipeline's current rules, once, by name (ADR-0007 note of 2026-12-03). Runs where
# the stack runs, after `just up`, as the migration owner of both databases: of the data Postgres on
# its own socket inside its container (the password in a pgpass file in the container's in-memory
# /tmp, removed on any exit, as `just retry-failed` signs in), and of ClickHouse with the start
# script's own client file (/tmp/clickhouse/owner-client.xml, in memory). No password is an
# argument or an environment variable. In this order, and safe to run again:
#
#   1. refuse an empty list, a line that is not an accession number, a filing named twice, a filing
#      not in ref.filings or without its one job, and a filing whose job is queued or running;
#   2. hash each filing's raw files against ref.filing_files, and refuse the whole run if one
#      differs or is missing (the raw folder is writable from Windows and not backed up, and the
#      ingester never fetches a stored filing again);
#   3. delete the filings' facts with one lightweight DELETE, the list passed as a parameter
#      (Array(String)), never spliced into the SQL, and waited for; then check 0 rows per filing;
#   4. only then, in one transaction, delete their anomaly records (5a) and put their jobs back in
#      the queue;
#   5. print each filing's rows deleted; each job's reason then gives the facts loaded.
#
# Exit 0 when the jobs are queued, 1 when a check refused the run (nothing deleted, nothing queued;
# or, after the delete, rows left), 2 when the stack is not running, 3 when its log could not be
# written. Its output is also kept in logs/reload-<UTC time>.log (owner-log.sh).
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
# shellcheck source=deploy/compose/stack/owner-log.sh
. "$repo/deploy/compose/stack/owner-log.sh"
export AETHERSPARK_UID="${AETHERSPARK_UID:-$(id -u)}" AETHERSPARK_GID="${AETHERSPARK_GID:-$(id -g)}"
# The raw folder as just up sets it (up.sh)
if [ -z "${AETHERSPARK_RAW_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_RAW_DIR=/mnt/e/aetherspark/raw; else AETHERSPARK_RAW_DIR=/srv/raw; fi
fi
ACCESSION='^[0-9]{10}-[0-9]{2}-[0-9]{6}$'

[ "$#" -eq 1 ] || {
    echo "usage: just reload <list file> (one accession number per line) | just reload --all" >&2
    exit 1
}
# `--all`: every stored filing whose job has ended (done or failed), after a change of the rules
# that touches every filing (5a: names and duplicates); the same checks apply
list=$1
compose=(docker compose -f "$repo/deploy/compose/stack/compose.yaml")
pg="$("${compose[@]}" ps -q postgres-data)"
ch="$("${compose[@]}" ps -q clickhouse)"
[ -n "$pg" ] && [ -n "$ch" ] || {
    echo "reload: the data Postgres or ClickHouse is not running: just up first" >&2
    exit 2
}

# The data Postgres as its migration owner; the SQL on stdin, psql's variables as arguments
owner_sql() {
    docker exec -i "$pg" bash -c '
        umask 077
        trap "rm -f /tmp/reload.pgpass" EXIT
        { printf "*:*:*:data_owner:"; cat /run/secrets/postgres-data-owner-password; printf "\n"; } >/tmp/reload.pgpass
        PGPASSFILE=/tmp/reload.pgpass psql -h /var/run/postgresql -U data_owner -d research -X -q -t -A -F "$(printf "\t")" -v ON_ERROR_STOP=1 "$@"' _ "$@"
}
# owner_logged runs `run` on the left of `||`, where `set -e` does not act: every step checks its
# own outcome
# ClickHouse as its migration owner, with the start script's client file
owner_ch() { docker exec "$ch" clickhouse-client --config-file /tmp/clickhouse/owner-client.xml "$@"; }

run() {
    local line n=0 accs=() csv param problems
    # 1. The list
    local source=$list stored
    if [ "$list" = --all ]; then
        stored="$(owner_sql <<'SQL'
SELECT accession_no FROM ingest_ops.job_runs WHERE status IN ('done', 'failed') ORDER BY 1;
SQL
)" || { echo "reload: the stored filings could not be read; nothing deleted" >&2; return 1; }
        source="every filing whose job has ended"
    else
        [ -f "$list" ] && [ -r "$list" ] || { echo "reload: no list file $list" >&2; return 1; }
        stored="$(cat -- "$list")"
    fi
    # printf, not a here-string: an empty list must give no line at all (a here-string gives one
    # empty line, and the run then named line 1 instead of the empty list; CI, PR #201)
    while IFS= read -r line || [ -n "$line" ]; do
        n=$((n + 1))
        [[ "$line" =~ $ACCESSION ]] || {
            echo "reload: line $n is not an accession number: ${line:0:40}" >&2
            return 1
        }
        accs+=("$line")
    done < <(printf '%s' "$stored")
    [ "${#accs[@]}" -gt 0 ] || { echo "reload: the list is empty" >&2; return 1; }
    if [ "$(printf '%s\n' "${accs[@]}" | sort -u | wc -l)" -ne "${#accs[@]}" ]; then
        echo "reload: the list names a filing twice" >&2
        return 1
    fi
    echo "reload: ${#accs[@]} filings from $source"
    csv="$(IFS=,; echo "${accs[*]}")"
    problems="$(owner_sql -v accs="$csv" <<'SQL'
WITH listed AS (SELECT unnest(string_to_array(:'accs', ',')) AS accession_no)
SELECT l.accession_no || ': not a stored filing' FROM listed l
 WHERE NOT EXISTS (SELECT 1 FROM ref.filings f WHERE f.accession_no = l.accession_no)
UNION ALL
SELECT l.accession_no || ': ' || count(j.id) || ' jobs, not one' FROM listed l
  LEFT JOIN ingest_ops.job_runs j ON j.accession_no = l.accession_no
 GROUP BY l.accession_no HAVING count(j.id) <> 1
UNION ALL
SELECT j.accession_no || ': its job is ' || j.status FROM ingest_ops.job_runs j
 WHERE j.accession_no IN (SELECT accession_no FROM listed) AND j.status IN ('queued', 'running');
SQL
)" || { echo "reload: the list could not be checked; nothing deleted" >&2; return 1; }
    if [ -n "$problems" ]; then
        echo "reload: refused, nothing deleted:" >&2
        printf '  %s\n' "$problems" >&2
        return 1
    fi

    # 2. The raw files against their recorded hashes
    local cik acc name sha files=0 bad=0 path
    while IFS=$'\t' read -r cik acc name sha; do
        [ -n "$acc" ] || continue
        files=$((files + 1))
        path="$AETHERSPARK_RAW_DIR/$cik/$acc/$name"
        if [[ ! "$cik" =~ ^[0-9]{1,10}$ || "$name" == . || "$name" == .. || ! -f "$path" || -L "$path" ]]; then
            echo "reload: $acc: $name is missing from the raw folder" >&2
            bad=$((bad + 1))
        elif [ "$(sha256sum <"$path" | cut -d' ' -f1)" != "$sha" ]; then
            echo "reload: $acc: $name differs from its recorded SHA-256" >&2
            bad=$((bad + 1))
        fi
    done < <(owner_sql -v accs="$csv" <<'SQL'
SELECT f.cik, ff.accession_no, ff.name, ff.sha256
  FROM ref.filing_files ff JOIN ref.filings f USING (accession_no)
 WHERE ff.accession_no = ANY (string_to_array(:'accs', ',')) ORDER BY 2, 3;
SQL
)
    if [ "$bad" -ne 0 ] || [ "$files" -eq 0 ]; then
        echo "reload: refused, nothing deleted: $bad of $files raw files missing or changed" >&2
        return 1
    fi
    echo "reload: $files raw files hashed, all as recorded"

    # 3. The facts deleted, by parameter, waited for; then none left
    param="[$(printf "'%s'," "${accs[@]}" | sed 's/,$//')]"
    echo "reload: rows deleted per filing:"
    owner_ch --param_accs="$param" -q "
        SELECT accession_no, count() FROM research.facts
         WHERE accession_no IN {accs:Array(String)} GROUP BY accession_no ORDER BY accession_no
        FORMAT TabSeparated" | sed 's/^/  /'
    owner_ch --param_accs="$param" -q "
        SELECT 'reload: ' || toString(count()) || ' rows to delete in total'
          FROM research.facts WHERE accession_no IN {accs:Array(String)}"
    owner_ch --param_accs="$param" -q "
        DELETE FROM research.facts WHERE accession_no IN {accs:Array(String)}
        SETTINGS lightweight_deletes_sync = 2"
    local left
    left="$(owner_ch --param_accs="$param" -q "
        SELECT count() FROM research.facts WHERE accession_no IN {accs:Array(String)}")"
    if [ "$left" != 0 ]; then
        echo "reload: $left rows left after the delete; no job queued" >&2
        return 1
    fi
    echo "reload: 0 rows left for the listed filings"

    # 4. Only then, in one transaction: the filings' anomaly records deleted (5a; the worker
    # records them again) and their jobs back in the queue
    owner_sql -v accs="$csv" <<'SQL' | sed 's/^/reload: /'
BEGIN;
WITH removed AS (
    DELETE FROM pipeline.anomalies WHERE accession_no = ANY (string_to_array(:'accs', ','))
    RETURNING 1)
SELECT count(*) || ' anomaly records deleted' FROM removed;
WITH queued AS (
    UPDATE ingest_ops.job_runs
       SET status = 'queued', attempts = 0, started_at = NULL, finished_at = NULL,
           reason = left('queued again by the owner for a reload after: ' || coalesce(reason, ''), 1000)
     WHERE accession_no = ANY (string_to_array(:'accs', ',')) AND status IN ('done', 'failed')
    RETURNING id)
SELECT count(*) || ' jobs queued again; the worker loads them now, and each job''s reason gives its facts loaded'
  FROM queued;
COMMIT;
SQL
    # 5b: the reloaded facts exist only once the worker has loaded them, so the check is the owner's
    # next step, not this script's
    echo "reload: once the queue is empty, check the facts: just check-consistency (on the Spark: deploy/compose/stack/check-consistency.sh)"
}

# One owner command at a time (5b): reload, retry-failed and the consistency check share one lock
owner_lock reload || exit $?
owner_logged reload run
