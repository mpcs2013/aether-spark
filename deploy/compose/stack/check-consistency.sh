#!/usr/bin/env bash
# `just check-consistency` (data-plane.md, section 5 and 5b; threat T20): every fact in ClickHouse
# is checked against the ingester's records in the data Postgres, whatever its job's state (the job
# status is the pipeline's to write, D8, so it decides nothing here). Read-only in both stores.
#
#   - ClickHouse gives, per filing and company, the facts' count and the smallest and largest
#     acceptance time, form and filing date (FORMAT JSONEachRow: the shell never assembles it);
#   - the list goes over standard input into a file made by mktemp in the data Postgres container's
#     in-memory /tmp (removed on exit), and psql reads it into a variable used as :'list' (never a
#     command-line argument, which Linux limits to 128 KiB, and never spliced into the SQL);
#   - in one read-only transaction each row must name a stored filing (ref.filings) whose
#     acceptance time, form and filing date equal its smallest and largest ones, and a company
#     among the filing's filers (ref.filing_filers); an accession number or a form of the wrong
#     shape is a mismatch of its own. A job running for longer than twice the worker's stuck-job
#     limit (1 hour) is a mismatch too; jobs queued or running are named.
#
# Signs in to ClickHouse as its migration owner, read-only, with the start script's own client file,
# and to the data Postgres as the backup reader, which reads everything and changes nothing (since
# cutover stage 2, PR 4b; data-plane.md, decision 7's addition of 2026-12-12), with its password in
# a pgpass file made by mktemp in the container's in-memory /tmp, removed on exit. No password is an
# argument or an environment variable. The exit
# status comes from a mismatch count computed in SQL, never from counting output lines: 0 when
# everything matches, 1 with the mismatches named (at most 100, then the total) or when the run was
# refused, 2 when a store is not running, 3 when its log could not be written. Every value printed
# has each character outside [0-9A-Za-z/-] replaced by '?' and is cut to 40 characters. Its output
# is also kept in logs/check-consistency-<UTC time>.log (owner-log.sh).
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
# shellcheck source=deploy/compose/stack/owner-log.sh
. "$repo/deploy/compose/stack/owner-log.sh"
export AETHERSPARK_UID="${AETHERSPARK_UID:-$(id -u)}" AETHERSPARK_GID="${AETHERSPARK_GID:-$(id -g)}"
# At most this many (filing, company) rows are checked: today about 4,100, and the full universe of
# WP5b.2 well below it; a store holding far more was written by something else than the pipeline's
# normal work, and is refused, not read. About 230 bytes a row keeps the list under its 32 MiB cap.
MAX_ROWS="${AETHERSPARK_CHECK_MAX_ROWS:-100000}"

[ "$#" -eq 0 ] || {
    echo "usage: just check-consistency (no arguments)" >&2
    exit 1
}
compose=(docker compose -f "$repo/deploy/compose/stack/compose.yaml")
pg="$("${compose[@]}" ps -q postgres-data)"
ch="$("${compose[@]}" ps -q clickhouse)"
[ -n "$pg" ] && [ -n "$ch" ] || {
    echo "check-consistency: the data Postgres or ClickHouse is not running: just up first" >&2
    exit 2
}

# ClickHouse as its migration owner, read-only, with limits within the Spark's budget; no -i, so
# whatever the script's standard input is never reaches clickhouse-client
owner_ch() {
    docker exec "$ch" clickhouse-client --config-file /tmp/clickhouse/owner-client.xml --readonly 1 \
        --max_execution_time 900 --max_memory_usage 4000000000 "$@"
}

# The checks, in the data Postgres; the summary first, as one number on the first line
read -r -d '' CHECK_SQL <<'SQL' || true
BEGIN READ ONLY;
WITH rows AS (
    SELECT r.*
      FROM regexp_split_to_table(:'list', E'\n') AS line,
           json_to_record(line::json) AS r(accession_no text, cik bigint, n bigint,
                                           known_min bigint, known_max bigint,
                                           form_min text, form_max text,
                                           filed_min date, filed_max date)
     WHERE line <> ''
), shaped AS (
    SELECT *, accession_no ~ '^[0-9]{10}-[0-9]{2}-[0-9]{6}$' AS acc_ok,
           form_min IN ('10-K', '10-Q', '10-K/A', '10-Q/A')
           AND form_max IN ('10-K', '10-Q', '10-K/A', '10-Q/A') AS form_ok
      FROM rows
), mismatches AS (
    SELECT accession_no, cik, 'not an accession number' AS what FROM shaped WHERE NOT acc_ok
    UNION ALL
    SELECT accession_no, cik, 'a form of the wrong shape: '
           || regexp_replace(left(coalesce(form_min, ''), 40), '[^0-9A-Za-z/-]', '?', 'g') || ' '
           || regexp_replace(left(coalesce(form_max, ''), 40), '[^0-9A-Za-z/-]', '?', 'g')
      FROM shaped WHERE acc_ok AND NOT form_ok
    UNION ALL
    SELECT s.accession_no, s.cik, 'not a filing the ingester recorded' FROM shaped s
     WHERE s.acc_ok AND NOT EXISTS (SELECT 1 FROM ref.filings f WHERE f.accession_no = s.accession_no)
    UNION ALL
    SELECT s.accession_no, s.cik, 'acceptance time differs from the filing''s' FROM shaped s
      JOIN ref.filings f USING (accession_no)
     WHERE s.acc_ok AND (s.known_min <> round(extract(epoch FROM f.known_at) * 1000)::bigint
                      OR s.known_max <> round(extract(epoch FROM f.known_at) * 1000)::bigint)
    UNION ALL
    SELECT s.accession_no, s.cik, 'form differs from the filing''s' FROM shaped s
      JOIN ref.filings f USING (accession_no)
     WHERE s.acc_ok AND s.form_ok AND (s.form_min <> f.form OR s.form_max <> f.form)
    UNION ALL
    SELECT s.accession_no, s.cik, 'filing date differs from the filing''s' FROM shaped s
      JOIN ref.filings f USING (accession_no)
     WHERE s.acc_ok AND (s.filed_min <> f.filed_date OR s.filed_max <> f.filed_date)
    UNION ALL
    SELECT s.accession_no, s.cik, 'the company is not one of the filing''s filers' FROM shaped s
     WHERE s.acc_ok AND EXISTS (SELECT 1 FROM ref.filings f WHERE f.accession_no = s.accession_no)
       AND NOT EXISTS (SELECT 1 FROM ref.filing_filers ff
                        WHERE ff.accession_no = s.accession_no AND ff.cik = s.cik)
    UNION ALL
    SELECT j.accession_no, NULL, 'its job has been running since '
           || coalesce(to_char(j.started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') || ' UTC', 'an unreadable time')
      FROM ingest_ops.job_runs j
     WHERE j.status = 'running' AND j.started_at < now() - interval '2 hours'
), listed AS (
    SELECT 'mismatch: ' || regexp_replace(left(coalesce(accession_no, ''), 40), '[^0-9A-Za-z/-]', '?', 'g')
           || coalesce(' ' || cik::text, '') || ': ' || what AS line
      FROM mismatches
     ORDER BY accession_no, cik, what
     LIMIT 100
), report AS (
    SELECT 0 AS k, (SELECT count(*) FROM mismatches)::text AS line
    UNION ALL
    SELECT 1, 'checked: ' || count(*) || ' filing and company rows, ' || coalesce(sum(n), 0) || ' facts' FROM rows
    UNION ALL
    SELECT 2, 'jobs: ' || count(*) FILTER (WHERE status = 'queued') || ' queued, '
           || count(*) FILTER (WHERE status = 'running') || ' running'
      FROM ingest_ops.job_runs
    UNION ALL
    SELECT 3, line FROM listed
)
SELECT line FROM report ORDER BY k, line;
COMMIT;
SQL

run() {
    local rows report count
    rows="$(owner_ch -q "SELECT uniqExact(accession_no, cik) FROM research.facts")" || {
        echo "check-consistency: ClickHouse could not be read" >&2
        return 1
    }
    [[ "$rows" =~ ^[0-9]+$ ]] || { echo "check-consistency: ClickHouse gave no count" >&2; return 1; }
    if [ "$rows" -gt "$MAX_ROWS" ]; then
        echo "check-consistency: $rows filing and company rows, more than the $MAX_ROWS checked; refused (a store this size was not written by the pipeline's normal work)" >&2
        return 1
    fi
    # The list's strings are bounded and shown safely before they leave ClickHouse: a valid accession
    # number passes unchanged; anything else is made valid UTF-8, cut to 40 characters (a form to
    # 16) and each character outside [0-9A-Za-z/-] becomes '?', so it stays invalid and is named
    # safely. The rows are capped again in the query itself (the count above can be raced by a
    # writer), and the list in bytes in the container (32 MiB; the data Postgres has 1 GB). Error
    # output from either store has its unprintable characters replaced too.
    report="$(
        owner_ch --max_result_rows "$MAX_ROWS" --result_overflow_mode throw \
            --output_format_json_validate_utf8 1 -q "
            SELECT if(match(acc, '^[0-9]{10}-[0-9]{2}-[0-9]{6}\$'), acc,
                      replaceRegexpAll(substringUTF8(toValidUTF8(acc), 1, 40), '[^0-9A-Za-z/-]', '?')) AS accession_no,
                   cik, n, known_min, known_max,
                   replaceRegexpAll(substringUTF8(toValidUTF8(fmin), 1, 16), '[^0-9A-Za-z/-]', '?') AS form_min,
                   replaceRegexpAll(substringUTF8(toValidUTF8(fmax), 1, 16), '[^0-9A-Za-z/-]', '?') AS form_max,
                   filed_min, filed_max
              FROM (
                SELECT accession_no AS acc, cik, count() AS n,
                       toUnixTimestamp64Milli(min(known_at)) AS known_min,
                       toUnixTimestamp64Milli(max(known_at)) AS known_max,
                       min(form) AS fmin, max(form) AS fmax,
                       min(filed_date) AS filed_min, max(filed_date) AS filed_max
                  FROM research.facts GROUP BY accession_no, cik
              )
             ORDER BY accession_no, cik
            FORMAT JSONEachRow" 2> >(LC_ALL=C tr -c '\n[:print:]' '?' >&2) |
            docker exec -i "$pg" bash -c '
                set -euo pipefail
                umask 077
                dir="$(mktemp -d)"
                trap "rm -rf \"$dir\"" EXIT
                head -c 33554433 >"$dir/list.json"
                [ "$(stat -c %s "$dir/list.json")" -le 33554432 ] || { echo "the list is over 32 MiB; refused" >&2; exit 1; }
                { printf "*:*:research:backup_reader:"; cat /run/secrets/postgres-data-backup-password; printf "\n"; } >"$dir/pgpass"
                { printf "%s\n" "\\set list \`cat $dir/list.json\`"; printf "%s\n" "$1"; } >"$dir/check.sql"
                PGPASSFILE="$dir/pgpass" psql -h /var/run/postgresql -U backup_reader -d research -X -q -t -A \
                    -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never -f "$dir/check.sql"' _ "$CHECK_SQL" \
                2> >(LC_ALL=C tr -c '\n[:print:]' '?' >&2)
    )" || { echo "check-consistency: the data Postgres could not run the checks" >&2; return 1; }
    count="$(printf '%s\n' "$report" | head -n 1)"
    [[ "$count" =~ ^[0-9]+$ ]] || { echo "check-consistency: the checks gave no count" >&2; return 1; }
    printf '%s\n' "$report" | tail -n +2 | sed 's/^/check-consistency: /'
    if [ "$count" -ne 0 ]; then
        [ "$count" -le 100 ] || echo "check-consistency: ... $((count - 100)) more not shown"
        echo "check-consistency: $count mismatches" >&2
        return 1
    fi
    echo "check-consistency: every fact matches its filing and its company"
}

owner_lock check-consistency || exit $?
owner_logged check-consistency run
