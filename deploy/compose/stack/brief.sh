#!/usr/bin/env bash
# The sourced company brief (docs/architecture/research-brief.md; WP4b.1, UC-07): one company's
# standard figures (revenue, operating income, net income, operating cash flow, cash, long-term
# debt and equity: the screener's seven) as known at a moment, each with its unit, period, filing
# and acceptance time, and the flags that belong to them; in the table (not --tsv), the valuation
# from the price store (docs/architecture/prices.md, section 4). Read-only: ClickHouse as its
# migration owner with --readonly 1 and an interactive command's limits, the data Postgres inside a
# read-only transaction. Nothing is written, and the script keeps no log of its own; Postgres's log
# on a failed statement and Docker's in-memory event list may hold the CIK or ticker asked, never
# the figures. ClickHouse keeps no query log (its config.xml names none).
#
#   brief.sh [--tsv] <CIK or ticker> [YYYY-MM-DD | YYYY-MM-DDTHH:MM:SS[.fff]Z]
#
# A date means the end of that day in New York (the SEC's clock); no date means now. All digits is a
# CIK; anything else a ticker naming today's company (ADR-0020's note of 2026-12-17).
#
# --tsv is the advisor's machine mode (docs/architecture/advisor-slice.md): the same values, as typed
# tab-separated records on standard output instead of the table, and every notice on standard error:
#   header  name, CIK, ticker given or -, the moment in UTC, in New York, 1 in the universe or 0,
#           jobs queued or running
#   fact    the 12 columns of clickhouse/queries/brief.sql, one record per line of it
#   flag    the 5 columns of clickhouse/queries/brief-flags.sql, one record per flag
#   end     the number of fact and of flag records; written last, and only when the brief exits 0
# A query line of the wrong number of columns is refused in this mode (exit 1).
#
# Who sees its output (ADR-0015): the owner only, in their own terminal. The development agent never
# runs this against the stores; its tests use made-up and golden companies only.
#
# Exit status: 0 the brief printed; 1 refused (an unknown company, a ticker with no or several
# companies, a query over its limits; the figures are still printed when only the flags' or the
# valuation's query was);
# 2 a wrong call, or the data Postgres or ClickHouse not running.
set -euo pipefail
export LC_ALL=C
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
queries="$repo/deploy/compose/stack/clickhouse/queries"

usage() {
    echo "usage: just brief <CIK or ticker> [YYYY-MM-DD | YYYY-MM-DDTHH:MM:SS[.fff]Z]" >&2
    exit 2
}

# Every message from the stores passes through this, so no terminal escape gets out; a tab stays (it
# separates the stores' columns, and moves nothing but the cursor)
clean() { tr -c '\t\n[:print:]' '?'; }

# The arguments, before any store is asked
tsv=0
# The exit status when the brief is printed: 1 once a part of it could not be (the valuation's query)
status=0
if [ "${1:-}" = "--tsv" ]; then
    tsv=1
    shift
fi
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || usage

# A notice beside the brief's output: on standard output with the table, on standard error with the
# records (so standard output holds records only)
notice() { if [ "$tsv" = 1 ]; then echo "$*" >&2; else echo "$*"; fi; }
# The number of non-empty lines of a query's output, and whether each has exactly N columns
lines() { printf '%s\n' "$1" | awk 'length($0) > 0 { n++ } END { print n + 0 }'; }
shaped() { printf '%s\n' "$1" | awk -F'\t' -v n="$2" 'length($0) > 0 && NF != n { bad = 1 } END { exit bad }'; }
who="$1" when="${2:-}"
cik=0 ticker=""
if [[ "$who" =~ ^[0-9]{1,10}$ ]]; then
    cik=$((10#$who))
    [ "$cik" -ge 1 ] && [ "$cik" -le 4294967295 ] || { echo "brief: a CIK is 1 to 10 digits, not 0" >&2; exit 2; }
else
    ticker="${who^^}"
    [[ "$ticker" =~ ^[A-Z][A-Z0-9.-]{0,9}$ ]] || { echo "brief: not a CIK or a ticker" >&2; exit 2; }
fi
kind=now
if [ -n "$when" ]; then
    if [[ "$when" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
        kind=date
        [ "$(date -u -d "$when" +%F 2>/dev/null)" = "$when" ] || { echo "brief: not a real date" >&2; exit 2; }
    elif [[ "$when" =~ ^([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(\.[0-9]{1,3})?Z$ ]]; then
        kind=moment
        [ "$(date -u -d "${BASH_REMATCH[1]}Z" +%Y-%m-%dT%H:%M:%S 2>/dev/null)" = "${BASH_REMATCH[1]}" ] ||
            { echo "brief: not a real moment" >&2; exit 2; }
    else
        echo "brief: a date is YYYY-MM-DD, a moment YYYY-MM-DDTHH:MM:SS[.fff]Z" >&2
        exit 2
    fi
fi

compose=(docker compose -f "$repo/deploy/compose/stack/compose.yaml")
pg="$("${compose[@]}" ps -q postgres-data)"
ch="$("${compose[@]}" ps -q clickhouse)"
[ -n "$pg" ] && [ -n "$ch" ] || {
    echo "brief: the data Postgres or ClickHouse is not running: just up first" >&2
    exit 2
}

# ClickHouse as its migration owner, read-only, with an interactive command's limits; no -i, so the
# script's standard input never reaches clickhouse-client; values only as query parameters. The
# figures' joins need missing values as defaults, not NULLs (join_use_nulls 0, the server's default
# too), set here beside the limits rather than inside the read-only query
ch_query() {
    docker exec "$ch" clickhouse-client --config-file /tmp/clickhouse/owner-client.xml --readonly 1 \
        --max_execution_time 60 --max_memory_usage 2000000000 --max_result_rows 1000 \
        --result_overflow_mode throw --join_use_nulls 0 "$@" 2> >(clean >&2)
}

# The data Postgres, read-only, for the company and the jobs still to run. The CIK and the ticker
# reach psql as variables given as arguments (:'ticker' quotes), never inside the command text.
read -r -d '' COMPANY_SQL <<'SQL' || true
\set ON_ERROR_STOP 1
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10s';
SELECT 'company', c.cik, coalesce(nullif(regexp_replace(left(i.name, 80), '[^ -~]', '?', 'g'), ''), '-'),
       CASE WHEN i.cik IS NULL THEN 0 ELSE 1 END
  FROM (SELECT :'cik'::bigint AS cik WHERE :'ticker' = ''
        UNION
        SELECT t.cik FROM ref.tickers t
         WHERE :'ticker' <> '' AND upper(t.symbol) = :'ticker' AND t.valid_to IS NULL) AS c
  LEFT JOIN ref.issuers i USING (cik)
 ORDER BY c.cik
 LIMIT 10;
SELECT 'jobs', count(*) FILTER (WHERE status IN ('queued', 'running')) FROM ingest_ops.job_runs;
COMMIT;
SQL
company="$(
    docker exec "$pg" bash -c '
        set -euo pipefail
        umask 077
        dir="$(mktemp -d)"
        trap "rm -rf \"$dir\"" EXIT
        { printf "*:*:*:data_owner:"; cat /run/secrets/postgres-data-owner-password; printf "\n"; } >"$dir/pgpass"
        printf "%s\n" "$1" >"$dir/brief.sql"
        PGPASSFILE="$dir/pgpass" psql -h /var/run/postgresql -U data_owner -d research -X -q -t -A \
            -F "	" -v VERBOSITY=terse -v SHOW_CONTEXT=never -v cik="$2" -v ticker="$3" -f "$dir/brief.sql"' \
        _ "$COMPANY_SQL" "$cik" "$ticker" 2> >(clean >&2)
)" || { echo "brief: the data Postgres could not be read" >&2; exit 1; }
mapfile -t found < <(printf '%s\n' "$company" | awk -F'\t' '$1 == "company"' | clean)
jobs="$(printf '%s\n' "$company" | awk -F'\t' '$1 == "jobs" { print $2 }')"
[[ "$jobs" =~ ^[0-9]+$ ]] || { echo "brief: the data Postgres gave no job count" >&2; exit 1; }
if [ -n "$ticker" ]; then
    [ "${#found[@]}" -ge 1 ] || { echo "brief: no company has the ticker $ticker today; use its CIK" >&2; exit 1; }
    if [ "${#found[@]}" -gt 1 ]; then
        echo "brief: the ticker $ticker names several companies today; use one CIK: $(printf '%s\n' "${found[@]}" | cut -f2 | paste -sd' ')" >&2
        exit 1
    fi
fi
# Every field is non-empty (a missing name is '-'): read joins runs of tabs
IFS=$'\t' read -r _ cik name listed <<<"${found[0]}"
[[ "$cik" =~ ^[0-9]+$ && "$listed" =~ ^[01]$ ]] || { echo "brief: the data Postgres gave no CIK" >&2; exit 1; }
[ "$name" != "-" ] || name="(no name recorded)"

# The moment (converted in ClickHouse, the one implementation of New York's end of day) and whether
# any fact is stored under the company
header="$(ch_query --param_cik="$cik" --param_kind="$kind" --param_when="$when" -q "
    WITH multiIf({kind:String} = 'date',
                 toTimeZone(toDateTime64(concat({when:String}, ' 23:59:59.999'), 3, 'America/New_York'), 'UTC'),
                 {kind:String} = 'moment', parseDateTime64BestEffort({when:String}, 3, 'UTC'),
                 now64(3, 'UTC')) AS t
    SELECT toString(t), toString(toTimeZone(t, 'America/New_York')),
           (SELECT count() FROM research.facts WHERE cik = {cik:UInt32})
    FORMAT TSV")" || { echo "brief: ClickHouse could not be read" >&2; exit 1; }
IFS=$'\t' read -r as_of as_of_ny stored <<<"$header"
[[ "$as_of" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}\ [0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}$ && "$stored" =~ ^[0-9]+$ ]] ||
    { echo "brief: ClickHouse gave no moment" >&2; exit 1; }
if [ "$listed" != 1 ] && [ "$stored" -eq 0 ]; then
    echo "brief: no company with CIK $cik is known (not in the universe, no facts stored)" >&2
    exit 1
fi

# The figures
figures="$(ch_query --param_cik="$cik" --param_as_of="$as_of" -q "$(cat "$queries/brief.sql") FORMAT TSV")" ||
    { echo "brief: the figures' query was refused (over its limits?)" >&2; exit 1; }

if [ "$tsv" = 1 ]; then
    # ClickHouse's TSV escapes a tab inside a value, so every line has exactly the query's columns
    shaped "$figures" 12 || { echo "brief: the figures' query gave a line of the wrong shape" >&2; exit 1; }
    printf 'header\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "${name:-?}" "$cik" "${ticker:--}" "${as_of%.*}" \
        "${as_of_ny%.*}" "$listed" "$jobs" | clean
    printf '%s\n' "$figures" | awk 'length($0) > 0 { print "fact\t" $0 }' | clean
else
    by_ticker="" outside=""
    [ -z "$ticker" ] || by_ticker=", ticker $ticker (today's)"
    [ "$listed" = 1 ] || outside=", not in the universe"
    printf 'brief: %s (CIK %s%s%s)\n' "${name:-?}" "$cik" "$by_ticker" "$outside"
    printf 'as known on: %s New York (%s UTC)\n' "${as_of_ny%.*}" "${as_of%.*}"
    [ "$jobs" -eq 0 ] || printf '%s jobs queued or running: figures may be incomplete\n' "$jobs"
    echo
    # order, figure, period, value, unit, item, note, note, form, accession number, accepted, fact hash
    printf '%s\n' "$figures" | awk -F'\t' '
        NF >= 12 {
            source = ($10 == "") ? "" : sprintf("%s %s, accepted %s UTC", $9, $10, $11)
            notes = $7; if ($8 != "") notes = (notes == "" ? $8 : notes "; " $8)
            printf "%-17s %-40s %18s %-4s %s%s%s\n", $2, $3, $4, $5, $6, (notes == "" ? "" : " [" notes "]"),
                   (source == "" ? "" : "  " source)
        }' | clean
    # The valuation (docs/architecture/prices.md, section 4; WP4b.3 PR 4a): the close as traded and its
    # day, the shares with their filing and split factor, market value, P/E and P/S, each with its
    # source or the reason it is not computed; every line starts with "valuation". It shows the
    # provider's licensed prices, so it is the owner's only (decision 7). Not in --tsv: the advisor
    # refuses a record it does not know, and gets the ratios alone, never the close or the market
    # value (T13), with PR 4c. A refused query leaves the rest of the brief and makes the exit 1.
    echo
    if valuation="$(ch_query --param_cik="$cik" --param_as_of="$as_of" -q "$(cat "$queries/brief-valuation.sql") FORMAT TSV")"; then
        # label, value, source or reason
        printf '%s\n' "$valuation" | awk -F'\t' '
            NF >= 3 { printf "valuation %-13s %22s  %s\n", $1, $2, $3 }' | clean
    else
        echo "valuation: not computed (the query was refused, over its limits?)"
        status=1
    fi
fi

# The flags of the shown facts: label, fact hash and accession number of each figure with a value,
# checked again here before they become a query parameter. A figure with a value that fails the
# check is never dropped silently: its flags are "not checked" and the exit status is 1.
well_shaped='NF >= 12 && $12 ~ /^[0-9a-f]{64}$/ && $10 ~ /^[0-9]{10}-[0-9]{2}-[0-9]{6}$/ && ($2 " " $3) ~ /^[a-z -]+ [A-Za-z0-9 ()-]+$/'
valued="$(printf '%s\n' "$figures" | awk -F'\t' 'NF >= 12 && $10 != "" { n++ } END { print n + 0 }')"
checked="$(printf '%s\n' "$figures" | awk -F'\t' "$well_shaped"' { n++ } END { print n + 0 }')"
shown="$(printf '%s\n' "$figures" | awk -F'\t' "$well_shaped"' {
        printf "%s(\x27%s %s\x27,\x27%s\x27,\x27%s\x27)", (n++ ? "," : ""), $2, $3, $12, $10
    }')"
unchecked=$((valued - checked))
[ "$tsv" = 1 ] || echo
flags=""
if [ -z "$shown" ]; then
    if [ "$valued" -eq 0 ]; then
        if [ "$tsv" = 1 ]; then
            printf 'end\t%s\t0\n' "$(lines "$figures")"
        else
            echo "flags: none (no figure shown)"
        fi
        exit "$status"
    fi
else
    flags="$(ch_query --param_cik="$cik" --param_as_of="$as_of" --param_shown="[$shown]" \
        -q "$(cat "$queries/brief-flags.sql") FORMAT TSV")" || {
        notice "flags: not checked (the query was refused, over its limits?)"
        exit 1
    }
    if [ "$tsv" = 1 ]; then
        shaped "$flags" 5 || { echo "brief: the flags' query gave a line of the wrong shape" >&2; exit 1; }
        [ -z "$flags" ] || printf '%s\n' "$flags" | awk 'length($0) > 0 { print "flag\t" $0 }' | clean
    elif [ -z "$flags" ]; then
        echo "flags: none"
    else
        echo "flags:"
        # label, rank, rule, accession number, detail
        printf '%s\n' "$flags" | awk -F'\t' '
            NF >= 5 { printf "  %s: %s%s%s\n", $1, $3, ($4 == "" ? "" : " " $4), ($5 == "" ? "" : " (" $5 ")") }' | clean
    fi
fi
if [ "$unchecked" -gt 0 ]; then
    notice "flags: not checked for $unchecked figures (an unexpected accession number or fact hash)"
    exit 1
fi
if [ "$tsv" = 1 ]; then
    printf 'end\t%s\t%s\n' "$(lines "$figures")" "$(lines "$flags")"
fi
exit "$status"
