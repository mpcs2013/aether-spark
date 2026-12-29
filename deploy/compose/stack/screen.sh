#!/usr/bin/env bash
# `just screen [name=value ...]` (docs/architecture/screener.md; WP4b.2, first part): every
# company's standard figures as known at one moment, with growth, margins and debt-to-equity, the
# owner's criteria, and a report (HTML and CSV) in the owner's own folder. Read-only in both stores;
# no log of its own; the report is the owner's only (ADR-0015).
#
#   asof=YYYY-MM-DD       as known at the end of that day in New York (default: now)
#   revenue=USD           the newest fiscal year's revenue, at least
#   growth=PCT            revenue growth in each of the last two fiscal years, at least
#   margin=PCT            the newest fiscal year's operating margin, at least
#   de=X                  long-term debt to equity at the newest year's end, at most
#   members=only          only members of the universe on the date (a public float of USD 700
#                         million or more in the newest annual report known; screener.md, 11)
#   sort=revenue|growth|margin|de|name
#   gaps=only             no report: what the house mapping misses, counted (screener.md, 13);
#                         with asof= only. Counts and US-GAAP item names, never a company or a value
#
# Which items count as each figure is the house mapping's (research.standard_items, screener.md,
# 12). Whatever the criteria, a company passes only while its newest fiscal year ended at most 18 months
# before the moment (screen.py's RECENT_MONTHS): one that stopped filing never passes as current.
#
# ClickHouse is read as its migration owner, read-only (--readonly 1), with limits for an owner
# command, through screen.sql (or screen-gaps.sql alone, gaps=only) and, for the companies that
# pass, the brief's brief-flags.sql only,
# their values passed as query parameters (never built into the SQL); the data Postgres as the
# backup reader inside a read-only transaction, for the companies' names and today's tickers only.
# The streams reach screen.py through file descriptors; nothing from the stores is written anywhere
# but the report. Exit 0 the report written, 1 refused or the report written with flags not
# checked for some company, 2 a wrong call or a store not running.
set -euo pipefail
export LC_ALL=C
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
here="$repo/deploy/compose/stack"

usage() { echo "usage: just screen [asof=YYYY-MM-DD] [revenue=USD] [growth=PCT] [margin=PCT] [de=X] [members=only] [sort=revenue|growth|margin|de|name], or just screen gaps=only [asof=YYYY-MM-DD]" >&2; exit 2; }
number='^-?[0-9]{1,15}(\.[0-9]{1,4})?$'
asof="" args=() gaps=""
for arg in "$@"; do
    name="${arg%%=*}" value="${arg#*=}"
    [ "$name" != "$arg" ] || usage
    case "$name" in
        asof)
            [[ "$value" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || usage
            date -u -d "$value" +%F >/dev/null 2>&1 && [ "$(date -u -d "$value" +%F)" = "$value" ] || usage
            asof="$value" ;;
        revenue | growth | margin | de)
            [[ "$value" =~ $number ]] || usage
            args+=("--$name" "$value") ;;
        members)
            [ "$value" = only ] || usage
            args+=(--members-only) ;;
        sort)
            case "$value" in revenue | growth | margin | de | name) args+=(--sort "$value") ;; *) usage ;; esac ;;
        gaps)
            [ "$value" = only ] || usage
            gaps=1 ;;
        *) usage ;;
    esac
done
# The gaps' count takes the date alone: a criterion would change nothing in it
[ -z "$gaps" ] || [ "${#args[@]}" = 0 ] || usage

# The report's folder: never a repository (the repository is public, ADR-0004) and never a Windows
# drive from WSL (/mnt/..., where the files' 0600 does not hold). Resolved first (links, `..`), then
# it must be inside no git work tree: this checkout, another clone or a worktree alike, whatever
# the path that leads there
out_dir="${AETHERSPARK_REPORTS_DIR:-${HOME:?HOME is not set}/aetherspark-reports}"
case "$out_dir" in /*) ;; *) echo "screen: the report folder must be an absolute path" >&2; exit 2 ;; esac
out_dir="$(realpath -m -- "$out_dir")"
# A `.git` entry (a clone's folder or a worktree's file) in the folder or any parent: no git call,
# which another user's checkout or a worktree made by Windows' git could fail and so let through
probe="$out_dir"
while :; do
    if [ -e "$probe/.git" ]; then
        echo "screen: the report never goes into a repository ($out_dir is in one)" >&2
        exit 2
    fi
    [ "$probe" = / ] && break
    probe="$(dirname "$probe")"
done
if [ -n "${WSL_DISTRO_NAME:-}" ]; then
    case "$out_dir" in /mnt/*) echo "screen: the report stays on WSL's own disk, not under /mnt/ (the files' modes hold only there)" >&2; exit 2 ;; esac
fi

compose=(docker compose -f "$repo/deploy/compose/stack/compose.yaml")
pg="$("${compose[@]}" ps -q postgres-data 2>/dev/null || true)"
ch="$("${compose[@]}" ps -q clickhouse 2>/dev/null || true)"
[ -n "$pg" ] && [ -n "$ch" ] || { echo "screen: the data Postgres or ClickHouse is not running: just up first" >&2; exit 2; }

clean_err() { LC_ALL=C tr -c '\n[:print:]' '?' >&2; }
# The query's memory, below the server's own headroom (on the desktop ClickHouse has 2 GB and stops
# at 80 %, and a query over that would also fail the pipeline's inserts), with sorts and groupings
# spilled to disk beyond 400 MB; AETHERSPARK_SCREEN_MAX_MEMORY raises it where the server has more
# (the Spark's 12 GB, for a larger universe)
max_memory="${AETHERSPARK_SCREEN_MAX_MEMORY:-1000000000}"
[[ "$max_memory" =~ ^[0-9]{8,11}$ ]] || { echo "screen: AETHERSPARK_SCREEN_MAX_MEMORY is a number of bytes" >&2; exit 2; }
# No -i: whatever this script's standard input is never reaches clickhouse-client
owner_ch() {
    docker exec "$ch" clickhouse-client --config-file /tmp/clickhouse/owner-client.xml --readonly 1 \
        --max_execution_time 300 --max_memory_usage "$max_memory" \
        --max_bytes_before_external_sort 400000000 --max_bytes_before_external_group_by 400000000 \
        --join_use_nulls 0 "$@"
}

# The moment, in ClickHouse (as the brief: the end of the day in New York, or now), in UTC, and
# the date in New York it belongs to (the report's name and the 18 months count from that date,
# not from the UTC one: the end of 2024-12-31 in New York is 2025-01-01 in UTC; the owner's run of
# 2026-12-28)
if [ -n "$asof" ]; then
    moment="$(owner_ch --param_d="$asof" -q "SELECT toString(toTimeZone(toDateTime64(concat({d:String}, ' 23:59:59.999'), 3, 'America/New_York'), 'UTC'))" 2> >(clean_err))" \
        || { echo "screen: ClickHouse did not convert the date" >&2; exit 1; }
    day="$asof"
else
    # One reading of the clock for both, so they cannot fall on two sides of midnight
    now="$(owner_ch -q "SELECT toString(m), toString(toDate(m, 'America/New_York')) FROM (SELECT now64(3, 'UTC') AS m) FORMAT TSV" 2> >(clean_err))" \
        || { echo "screen: ClickHouse did not give the time" >&2; exit 1; }
    moment="${now%%$'\t'*}" day="${now#*$'\t'}"
fi
[[ "$moment" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}\ [0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,3})?$ ]] \
    || { echo "screen: ClickHouse gave no moment" >&2; exit 1; }
[[ "$day" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || { echo "screen: ClickHouse gave no date" >&2; exit 1; }

# What the house mapping misses (gaps=only, screener.md, decision 13): the counts alone, on the
# terminal; no report, no names, no flags
if [ -n "$gaps" ]; then
    found="$(owner_ch --param_as_of="$moment" --max_result_rows 1000 --result_overflow_mode throw \
        --format TSV -q "$(cat "$here/clickhouse/queries/screen-gaps.sql")" 2> >(clean_err))" \
        || { echo "screen: the gaps' query was refused (over its limits? its memory is AETHERSPARK_SCREEN_MAX_MEMORY, now $max_memory bytes)" >&2; exit 1; }
    exec python3 -I "$here/screen.py" --gaps-fd 3 --as-of "$moment" --day "$day" 3< <(printf '%s\n' "$found")
fi

# The query's text, unchanged, as an argument (the file is in this checkout, not in the container)
facts="$(owner_ch --param_as_of="$moment" --max_result_rows 2000000 --result_overflow_mode throw \
    --format TSV -q "$(cat "$here/clickhouse/queries/screen.sql")" 2> >(clean_err))" \
    || { echo "screen: the figures' query was refused (over its limits? its memory is AETHERSPARK_SCREEN_MAX_MEMORY, now $max_memory bytes)" >&2; exit 1; }

# The names and today's tickers, cleaned in the query (printable ASCII, 80 characters) and again
# in screen.py; a missing name comes as '-'
read -r -d '' NAMES_SQL <<'SQL' || true
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10s';
SELECT i.cik || E'\t' ||
       coalesce(nullif(regexp_replace(left(i.name, 80), '[^ -~]', '?', 'g'), ''), '-') || E'\t' ||
       coalesce((SELECT string_agg(DISTINCT t.symbol, ',' ORDER BY t.symbol)
                   FROM ref.tickers AS t
                  WHERE t.cik = i.cik AND t.valid_to IS NULL AND t.symbol ~ '^[A-Z0-9.-]{1,10}$'), '')
  FROM ref.issuers AS i
 ORDER BY i.cik;
COMMIT;
SQL
names="$(docker exec "$pg" bash -c '
    set -euo pipefail
    umask 077
    dir="$(mktemp -d)"
    trap "rm -rf \"$dir\"" EXIT
    { printf "*:*:research:backup_reader:"; cat /run/secrets/postgres-data-backup-password; printf "\n"; } >"$dir/pgpass"
    printf "%s\n" "$1" >"$dir/names.sql"
    PGPASSFILE="$dir/pgpass" psql -h /var/run/postgresql -U backup_reader -d research -X -q -t -A \
        -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never -f "$dir/names.sql"' _ "$NAMES_SQL" 2> >(clean_err))" \
    || { echo "screen: the data Postgres did not give the names" >&2; exit 1; }

screen_py() {
    python3 -I "$here/screen.py" --facts-fd 3 --names-fd 4 --as-of "$moment" --day "$day" --out-dir "$out_dir" "${args[@]}" "$@" \
        3< <(printf '%s\n' "$facts") 4< <(printf '%s\n' "$names")
}

# The flags beside the figures (screener.md, decision 10), only for the companies that pass: the
# program names each one's shown figures (label, fact hash, accession number), and the brief's
# flags query (brief-flags.sql, unchanged) finds theirs through the one-company view, the moment
# and the figures passed as query parameters. Each line is checked here before it becomes one. A
# company whose query is refused (over its limits) is "unchecked": the report says so and the
# exit is 1, so a missing check is never silent
wanted="$(screen_py --flags-wanted)" || exit 1
flags_sql="$(cat "$here/clickhouse/queries/brief-flags.sql")"
tab=$'\t'
figure="\('[a-z -]{1,24} y[0-2]','[0-9a-f]{64}','[0-9]{10}-[0-9]{2}-[0-9]{6}'\)"
request="^([0-9]{1,10})${tab}(\[${figure}(,${figure})*\])\$"
flags=""
while IFS= read -r line; do
    [ -n "$line" ] || continue
    [[ "$line" =~ $request ]] || { echo "screen: the program asked for flags in a form it never sends" >&2; exit 1; }
    cik="${BASH_REMATCH[1]}" shown="${BASH_REMATCH[2]}"
    if found="$(owner_ch --param_cik="$cik" --param_as_of="$moment" --param_shown="$shown" \
            --max_result_rows 1000 --result_overflow_mode throw --format TSV -q "$flags_sql" 2> >(clean_err))"; then
        flags+="checked${tab}${cik}"$'\n'
        while IFS= read -r f; do
            [ -z "$f" ] || flags+="flag${tab}${cik}${tab}${f}"$'\n'
        done <<<"$found"
    else
        flags+="unchecked${tab}${cik}"$'\n'
    fi
done <<<"$wanted"

# In WSL, the program also prints the new page's link as Firefox on Windows opens it
wsl=()
[ -z "${WSL_DISTRO_NAME:-}" ] || wsl=(--wsl-distro "$WSL_DISTRO_NAME")
screen_py --flags-fd 5 "${wsl[@]}" 5< <(printf '%s' "$flags")
