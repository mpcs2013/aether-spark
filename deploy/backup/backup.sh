#!/usr/bin/env bash
# AetherSpark's backup job (docs/architecture/backup-job.md; ADR-0013 note of 2026-11-11).
# Runs in WSL2 or on the Spark, with the stack up. Commands:
#
#   run [--if-due]    one snapshot; --if-due: only if none was made today (UTC), and a missing
#                     login or an unreachable target is a warning, not an error (`just up`)
#   key-add           add AetherSpark's own key; restic asks for the repository's existing
#                     password on the terminal (the owner's, from the password manager)
#   init              create a repository with AetherSpark's key as its first (the scratch
#                     repository during the build, A-015 point 2; never the desktop-phase one)
#   keys              the repository's keys (their IDs, for the home infrastructure's register)
#   snapshots         this machine's snapshots (host and tag)
#   prove-append-only one HTTP DELETE of the newest snapshot of this host and tag: must be refused
#   restore-secrets [--snapshot ID]
#                     a machine without its sealed store: brings it back from a snapshot, opened
#                     with the repository's original password (restic asks), and the local folder
#                     feed with it; files already there (the login just entered) are kept
#   restore [--snapshot ID] [--replace] [--expect-root FINGERPRINT]
#                     the stack down: the CA volume and Keycloak's database from a snapshot (the
#                     newest of this host and tag, never one dated in the future; after an incident
#                     name one from before it), and on the Spark the data Postgres and ClickHouse
#                     (restore_data). Refuses volumes that are not empty; --replace keeps
#                     them aside as <volume>-before-restore. Counts as the day's snapshot, so
#                     the `just up` that follows adds none. Then `just up`.
#   restore-undo      the stack down: puts back what a `restore --replace` kept aside, from the
#                     list it wrote (each kept volume from its copy, each one that was empty emptied
#                     again); the way back of the Spark's drill. The copies stay. Then `just up`.
#
# Other arguments are added to every Compose call, as up.sh does (the tests add their overlay with
# -f, relative to the repository). Every value comes from a file in the in-memory secrets folder;
# nothing secret is printed, passed as an argument or placed in a variable of a process.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd -P)"
cmd="${1:-}"
shift || true
if_due=0
replace=0
snapshot=""
expect_root=""
# The Spark's overlay where up.sh adds it (images.sh), so a container the job recreates is the one
# up.sh starts
# shellcheck source=deploy/compose/stack/images.sh
. "$repo/deploy/compose/stack/images.sh"
mapfile -t extra < <(stack_overlay "$repo")
while [ $# -gt 0 ]; do
    case $1 in
        --if-due) if_due=1 ;;
        --replace) replace=1 ;;
        --snapshot) snapshot="${2:?--snapshot needs an id}"; shift ;;
        --expect-root) expect_root="${2:?--expect-root needs a fingerprint}"; shift ;;
        *) if [ -f "$repo/$1" ]; then extra+=("$repo/$1"); else extra+=("$1"); fi ;;
    esac
    shift
done
export AETHERSPARK_UID="${AETHERSPARK_UID:-$(id -u)}" AETHERSPARK_GID="${AETHERSPARK_GID:-$(id -g)}"
secrets_dir="${AETHERSPARK_SECRETS_DIR:-${XDG_RUNTIME_DIR:?XDG_RUNTIME_DIR is not set}/aetherspark/secrets}"
export AETHERSPARK_SECRETS_STORE="${AETHERSPARK_SECRETS_STORE:-$HOME/.aetherspark/secrets/dev}"
# The local folder feed of Ostium's packages (WP3.5; just ostium-feed local-sync fills it)
export AETHERSPARK_PACKAGE_FEED="${AETHERSPARK_PACKAGE_FEED:-$HOME/.aetherspark/packages}"
export AETHERSPARK_BACKUP_DIR="${AETHERSPARK_BACKUP_DIR:-$(dirname "$secrets_dir")/backup}"
# One at a time (cutover.md, decision 5): up.sh and every command here that stages take this lock,
# so the nightly timer, a snapshot by hand and a restore never overlap; one run's cleanup would
# empty another's staging folder. A second run is refused; up.sh holds the lock while it calls run,
# and down.sh waits a minute for it (not longer: a shutdown must not hang).
lock_file="$(dirname "$secrets_dir")/stack.lock"
# TLS by name to the target (cutover.md, decision 6): always on the Spark (a setting cannot switch
# it off there: the plain file would send the login in clear), elsewhere where a test asks for it.
# restic trusts only the stack CA's root, copied into the staging folder at every run
tls="${AETHERSPARK_BACKUP_TLS:-0}"
[ "${AETHERSPARK_PLACE:-localhost}" = home.arpa ] && tls=1
target_name="backup.aether.${AETHERSPARK_PLACE:-localhost}"
repository_secret=backup-repository
restic_tls=()
if [ "$tls" = 1 ]; then
    repository_secret=backup-repository-tls
    restic_tls=(--cacert /backup/tls/root_ca.crt)
fi
export AETHERSPARK_BACKUP_REPOSITORY="$repository_secret"
# The data stores in the snapshot (cutover.md, stage 2, decision 8; backup-job.md, "The snapshot's
# contents"): always on the Spark, as TLS, elsewhere only where a test asks for it. The desktop's
# repository keeps its four paths (A-015 condition c)
data="${AETHERSPARK_BACKUP_DATA:-0}"
[ "${AETHERSPARK_PLACE:-localhost}" = home.arpa ] && data=1
# The taxonomy store, as up.sh finds it (its manifest goes into the snapshot)
if [ -z "${AETHERSPARK_TAXONOMY_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_TAXONOMY_DIR=/mnt/e/aetherspark/taxonomies; else AETHERSPARK_TAXONOMY_DIR=/srv/taxonomies; fi
fi
# Run as root (the Spark's timer and its owner sessions), the job's containers still run as the
# stack's account (decision 5). They read the sealed store and the package feed, which are root's
# there, from copies in the staging folder given to that account: the files are sealed, or packages
# that are not secret (the owner's decision of 2026-12-19). As the stack's own user (the desktop),
# from the folders. As root the stack's account must be named, and never root itself.
sealed_source="$AETHERSPARK_SECRETS_STORE"
feed_source="$AETHERSPARK_PACKAGE_FEED"
if [ "$(id -u)" = 0 ]; then
    case "${AETHERSPARK_UID:-}:${AETHERSPARK_GID:-}" in
        0:* | *:0 | :* | *:) echo "backup: as root, set AETHERSPARK_UID and AETHERSPARK_GID to the stack's account (stack.env)" >&2; exit 2 ;;
    esac
    sealed_source="$AETHERSPARK_BACKUP_DIR/sealed"
    feed_source="$AETHERSPARK_BACKUP_DIR/feed"
fi
dc() {
    AETHERSPARK_SECRETS_STORE="$sealed_source" AETHERSPARK_PACKAGE_FEED="$feed_source" \
        docker compose -f "$repo/deploy/compose/stack/compose.yaml" "${extra[@]}" "$@"
}
host="${AETHERSPARK_BACKUP_HOST:-aetherspark-desktop}"
tag=aetherspark-stack
# The day of the last snapshot (--if-due). A service has no HOME: the Spark's boot service gets the
# marker's place from its settings (stack.env, host role); its first start, 2026-12-05, stopped here
marker="${AETHERSPARK_BACKUP_MARKER:-${HOME:?HOME is not set: set AETHERSPARK_BACKUP_MARKER}/.aetherspark/backup-last}"
# For the Spark's health check (cutover.md, stage 2, decision 10), next to the marker: the time of
# the last good snapshot, which only a successful run writes (the marker holds a date only, and a
# restore writes it too), and over TLS the end date of the certificate the target serves
ok_file="$(dirname "$marker")/backup-last-ok"
cert_end_file="$(dirname "$marker")/backup-target-cert-end"
# What a `restore --replace` kept aside and what was empty, one line each ("kept <volume>",
# "empty <volume>"), for restore-undo (the drill's way back, cutover.md, stage 2, the session's
# step 5). On disk next to the marker, so a reboot does not lose it
kept_list="$(dirname "$marker")/restore-kept-aside"
paths=(/backup/ca /backup/keycloak /backup/sealed /backup/feed)
[ "$data" = 1 ] && paths+=(/backup/postgres-data /backup/clickhouse /backup/taxonomies)

say() { echo "backup: $*"; }
warn_or_fail() { # message: a warning under --if-due (just up goes on), else an error
    if [ "$if_due" = 1 ]; then say "skipped: $1" >&2; exit 0; fi
    say "$1" >&2
    exit 1
}
# restic in the job's container: the repository and the key's password from files only
restic_() { dc --profile backup run --rm --no-deps -T backup "${restic_tls[@]}" "$@"; }
# restic as the repository's owner: restic asks for the original password on the terminal. The
# tests give it a file instead (AETHERSPARK_BACKUP_OWNER_PASSWORD_FILE), as they give entered
# secrets through a file descriptor; nothing else sets it.
owner_restic() {
    if [ -n "${AETHERSPARK_BACKUP_OWNER_PASSWORD_FILE:-}" ]; then
        dc --profile backup run --rm --no-deps -T -e RESTIC_PASSWORD_FILE=/run/owner-password \
            -v "$AETHERSPARK_BACKUP_OWNER_PASSWORD_FILE:/run/owner-password:ro" backup-owner "${restic_tls[@]}" "$@"
    else
        dc --profile backup run --rm --no-deps backup-owner "${restic_tls[@]}" "$@"
    fi
}

ready() { [ -s "$secrets_dir/$repository_secret" ] && [ -s "$secrets_dir/backup-key-password" ]; }

# The target's port within 5 seconds, from the job's own network: restic itself retries a silent
# target for many minutes, which would hold `just up`. The address is read inside the container
# from the repository file and never printed.
answers() {
    dc --profile backup run --rm --no-deps -T --entrypoint sh backup -c '
        hp="$(sed -E "s#^rest:https?://[^@/]*@([^/]+).*#\1#" "$RESTIC_REPOSITORY_FILE")"
        nc -z -w 5 "${hp%:*}" "${hp##*:}"' >/dev/null 2>&1
}

# Over TLS the repository must name the target, so the certificate the CA issued for that name is
# the only one restic accepts: another name under the suffix would have its own certificate
names_target() {
    [ "$tls" = 1 ] || return 0
    dc --profile backup run --rm --no-deps -T -e "TARGET_NAME=$target_name" --entrypoint sh backup-owner -c '
        hp="$(sed -E "s#^rest:https://[^@/]*@([^/]+).*#\1#" "$RESTIC_REPOSITORY_FILE")"
        [ "${hp%:*}" = "$TARGET_NAME" ]' >/dev/null 2>&1 \
        || { say "the TLS repository does not name $target_name (just secrets enter backup-address, as $target_name:<port>)" >&2; exit 1; }
}

# The CA's root for restic (TLS only): from the CA's volume, by the job's file-copy container. A
# machine without its CA yet (restore-secrets, restore) takes the root certificate the owner keeps
# from AETHERSPARK_BACKUP_ROOT_FILE instead; its fingerprint is on the recovery sheet
copy_root() {
    [ "$tls" = 1 ] || return 0
    local to="$AETHERSPARK_BACKUP_DIR/tls/root_ca.crt"
    # The CA's own root first; the owner's file only where the CA has none, with its fingerprint
    dc --profile backup run --rm --no-deps -T --entrypoint cp backup-files /ca/certs/root_ca.crt /backup/tls/ \
        >/dev/null 2>&1 || true
    if [ ! -s "$to" ] && [ -n "${AETHERSPARK_BACKUP_ROOT_FILE:-}" ]; then
        local fp
        fp="$(python3 -I -c 'import base64, hashlib, re, sys
pem = open(sys.argv[1], "rb").read()
der = base64.b64decode(b"".join(re.findall(rb"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", pem, re.S)[0].split()))
print(hashlib.sha256(der).hexdigest())' "$AETHERSPARK_BACKUP_ROOT_FILE" 2>/dev/null)" \
            || { say "$AETHERSPARK_BACKUP_ROOT_FILE is not a certificate" >&2; exit 1; }
        cp "$AETHERSPARK_BACKUP_ROOT_FILE" "$to" || { say "cannot read $AETHERSPARK_BACKUP_ROOT_FILE" >&2; exit 1; }
        [ "$(id -u)" = 0 ] && chown "$AETHERSPARK_UID:$AETHERSPARK_GID" "$to"
        say "trusting the root in $AETHERSPARK_BACKUP_ROOT_FILE, fingerprint $fp: compare it with your recovery sheet" >&2
    fi
    [ -s "$to" ] || {
        say "no CA root for TLS to the target: on a machine without its CA, set AETHERSPARK_BACKUP_ROOT_FILE to the root certificate you keep (restore-drill.md)" >&2
        exit 1
    }
    names_target
}

stage() { # the in-memory staging folder, empty, 0700, on a tmpfs
    # The feed may still be empty (no local-sync yet); it must exist, so Docker never makes it. On
    # the Spark it is the host role's, with the role's mode
    mkdir -p "$AETHERSPARK_PACKAGE_FEED"
    [ "$(id -u)" = 0 ] || chmod 0700 "$AETHERSPARK_PACKAGE_FEED"
    # Nothing is removed or made before the folder is known to sit on a tmpfs
    local parent
    parent="$(dirname "$AETHERSPARK_BACKUP_DIR")"
    mkdir -p "$parent"
    python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import secret_store, pathlib
sys.exit(0 if secret_store.is_tmpfs(pathlib.Path(sys.argv[2])) else 1)' "$repo/deploy/secret-store" "$parent" \
        || { say "$parent is not on a tmpfs: nothing plaintext goes to a disk" >&2; exit 1; }
    if [ "$(id -u)" = 0 ] && [ "${AETHERSPARK_PLACE:-localhost}" = home.arpa ]; then
        # No swap while the folder holds the dump (decision 13): the host role switches it off; if
        # it came back since, the job stops rather than let the pages reach a disk
        [ "$(wc -l <"${AETHERSPARK_SWAPS_FILE:-/proc/swaps}")" -le 1 ] \
            || { say "swap is on: no backup until it is off again (the host role, decision 13)" >&2; exit 1; }
    fi
    rm -rf "$AETHERSPARK_BACKUP_DIR"
    # sealed, feed: the mount points inside (made here, so Docker never makes them as root); tls:
    # the CA's root for restic, never in a snapshot (only the four paths are)
    mkdir -p "$AETHERSPARK_BACKUP_DIR"
    chmod 0700 "$AETHERSPARK_BACKUP_DIR"
    mkdir "$AETHERSPARK_BACKUP_DIR"/{ca,keycloak,sealed,feed,restore,tls}
    [ "$data" = 1 ] && mkdir -p "$AETHERSPARK_BACKUP_DIR"/{postgres-data,clickhouse/backup,taxonomies}
    python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import secret_store, pathlib
sys.exit(0 if secret_store.is_tmpfs(pathlib.Path(sys.argv[2])) else 1)' "$repo/deploy/secret-store" "$AETHERSPARK_BACKUP_DIR" \
        || { say "$AETHERSPARK_BACKUP_DIR is not on a tmpfs: nothing plaintext goes to a disk" >&2; exit 1; }
    if [ "$(id -u)" = 0 ]; then
        # The sealed files and the packages, copied for the job's containers (see sealed_source).
        # A store that is not there yet is left out (restore-secrets brings it back); `run` checks
        # that its copy is not empty, so a snapshot never misses the store
        if [ -d "$AETHERSPARK_SECRETS_STORE" ]; then
            cp -pR "$AETHERSPARK_SECRETS_STORE"/. "$AETHERSPARK_BACKUP_DIR/sealed/" \
                || { say "the sealed store cannot be copied for the job" >&2; exit 1; }
        fi
        cp -pR "$AETHERSPARK_PACKAGE_FEED"/. "$AETHERSPARK_BACKUP_DIR/feed/" \
            || { say "the package feed cannot be copied for the job" >&2; exit 1; }
        chown -R "$AETHERSPARK_UID:$AETHERSPARK_GID" "$AETHERSPARK_BACKUP_DIR"
    fi
}

take_lock() { # the shared lock (see lock_file); up.sh holds it already when it calls run
    # up.sh's lock is its fd 9, inherited here: the setting alone does not skip the lock
    if [ "${AETHERSPARK_STACK_LOCK_HELD:-}" = 1 ] && [ /proc/self/fd/9 -ef "$lock_file" ]; then return 0; fi
    # Its folder made ready first: after a restart, Docker may have made it as root (images.sh)
    stack_lock_ready "$repo" "$(dirname "$lock_file")" || exit 1
    exec 8>"$lock_file"
    flock -n 8 || { say "another backup, restore or start of the stack is running: try again when it ends" >&2; exit 1; }
}

step_ca_stopped=0
# step-ca comes back as a new container, as up.sh starts it: Docker Desktop mounts a secret file as
# it was when the container was created, and any unseal since then wrote new files, so the old
# container cannot start again (the desktop stack test of 2026-11-17)
start_step_ca() { dc up -d --wait --force-recreate step-ca >/dev/null; }
ch_backup_made=0
cleanup() { # however the job ends: step-ca and the writers running again, no backup left behind
    if [ "$step_ca_stopped" = 1 ]; then start_step_ca 2>/dev/null || say "start step-ca by hand: just up" >&2; fi
    if [ "$ch_backup_made" = 1 ]; then
        empty_ch_volume 2>/dev/null || say "ClickHouse's backup volume could not be emptied: the next run empties it first" >&2
    fi
    start_writers || say "the pipeline or the ingester did not come back healthy: just up (or the next run) starts them" >&2
    if [ "$data_stores_up" = 1 ]; then
        # A restore that stopped part-way: no store stays in its restore mode
        dc rm -sf postgres-data clickhouse >/dev/null 2>&1 || true
        say "the restore of the data stores stopped part-way: their volumes may hold a part of it; restore again with --replace" >&2
    fi
    rm -rf "$AETHERSPARK_BACKUP_DIR"
}

dump_keycloak() { # pg_dump inside postgres-auth, as the keycloak role, over TLS to its own address
    dc exec -T postgres-auth sh -ceu '
        umask 077
        { printf "*:*:keycloak:keycloak:"; cat /run/secrets/keycloak-db-password; printf "\n"; } > /tmp/backup.pgpass
        trap "rm -f /tmp/backup.pgpass" EXIT
        PGPASSFILE=/tmp/backup.pgpass pg_dump --format=custom --no-password \
            "host=$(hostname -i | cut -d" " -f1) dbname=keycloak user=keycloak sslmode=require connect_timeout=10"
    ' > "$AETHERSPARK_BACKUP_DIR/keycloak/keycloak.dump" || return 1
    [ -s "$AETHERSPARK_BACKUP_DIR/keycloak/keycloak.dump" ]
}

copy_ca() { # step-ca stopped only for the copy: its database is not safe to copy while it writes
    step_ca_stopped=1
    dc stop step-ca >/dev/null
    dc --profile backup run --rm --no-deps -T --entrypoint cp backup-files -a /ca/. /backup/ca/
    start_step_ca
    step_ca_stopped=0
}

# --- the data stores (cutover.md, stage 2, decision 8; the Spark, and the tests that ask) ---------
# backup-job.md, "The snapshot's contents", is the contract the restore (PR 3b) reads:
#   /backup/postgres-data/research.dump   pg_dump --format=custom of research, as backup_reader
#   /backup/postgres-data/checks.tsv      per table its rows and an order-free checksum of them, then
#                                         the rights (database, schemas, relations, columns, default
#                                         privileges) and the tables with row-level security (0)
#   /backup/clickhouse/backup/            BACKUP DATABASE research, DATABASE meta (.backup and data)
#   /backup/clickhouse/checks.tsv         per MergeTree table its rows and sum(cityHash64(*))
#   /backup/taxonomies/MANIFEST.sha256    the taxonomy store's trust-on-first-use anchor (egress.md)
# Each checks.tsv line: name, kind, number, value (tab-separated, sorted by name)

# The writers stop for the minutes of the dumps: the pipeline (it hands its job back on stop) and
# the ingester, those of them that run; no owner command (reload, retry-failed, the backfill, the
# consistency check) runs meanwhile, as the job holds their lock too (owner-log.sh). The stopped
# containers are listed beside the shared lock, outside the staging folder, so that a run after a
# job that was killed starts them first; a reboot starts everything anyway (the boot service).
# Each comes back as the same container, with the settings up.sh gave it
stopped_file="$(dirname "$secrets_dir")/backup-stopped"
log_dir="${AETHERSPARK_LOG_DIR:-$repo/logs}"

take_owner_lock() { # the owner commands' lock (owner-log.sh, owner_lock), on fd 7 for this job
    if ! (umask 077 && mkdir -p "$log_dir") || ! { exec 7>>"$log_dir/owner.lock"; } 2>/dev/null; then
        say "cannot take the owner commands' lock in $log_dir" >&2
        exit 1
    fi
    flock -n 7 || { say "an owner command (reload, retry-failed, the backfill or the consistency check) is running: no snapshot of the data stores meanwhile" >&2; exit 1; }
}

healthy() { # container id: healthy (or running, without a health check) within 3 minutes
    local s
    for _ in $(seq 1 180); do
        s="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$1" 2>/dev/null)" || return 1
        case $s in healthy | running) return 0 ;; unhealthy | exited | dead) return 1 ;; esac
        sleep 1
    done
    return 1
}

stop_writers() {
    local s id
    : >"$stopped_file"
    for s in pipeline ingester; do
        id="$(dc ps -q --status running "$s" 2>/dev/null || true)"
        [ -n "$id" ] || continue
        printf '%s\n' "$id" >>"$stopped_file"
        dc stop "$s" >/dev/null
    done
}

start_writers() { # the containers in the list, each started and healthy; the list goes once all are
    [ -e "$stopped_file" ] || return 0
    local id rc=0
    while read -r id; do
        [[ "$id" =~ ^[0-9a-f]{12,64}$ ]] || continue
        docker start "$id" >/dev/null 2>&1 && healthy "$id" || rc=1
    done <"$stopped_file"
    [ "$rc" = 0 ] && rm -f "$stopped_file"
    return "$rc"
}

empty_ch_volume() {
    dc --profile backup run --rm --no-deps -T --entrypoint sh backup-files \
        -c 'find /clickhouse-backup -mindepth 1 -maxdepth 1 -exec rm -rf {} +'
}

# The staging folder lives in memory: the dumps need room there. The stores' size on disk is an
# upper bound (a custom-format dump is compressed, a BACKUP copies ClickHouse's compressed parts);
# the job wants twice that free, and prints the folder's peak with each snapshot (decision 8)
room_needed_kb() {
    local pg ch
    pg="$(pg_as_reader -c "SELECT pg_database_size('research') / 1024")"
    # system.tables, not system.parts: it lists the tables a user may see without a grant of its
    # own (PR #241's first CI run: data_owner holds no SELECT on system.parts)
    ch="$(owner_ch -q "SELECT intDiv(ifNull(sum(total_bytes), 0), 1024) FROM system.tables WHERE database IN ('research', 'meta')")"
    [[ "$pg" =~ ^[0-9]+$ ]] && [[ "$ch" =~ ^[0-9]+$ ]] || return 1
    echo $((2 * (pg + ch)))
}
check_room() {
    local need free
    need="$(room_needed_kb)" || { say "the stores' size cannot be read" >&2; exit 1; }
    free="$(df -Pk "$AETHERSPARK_BACKUP_DIR" | awk 'NR == 2 { print $4 }')"
    [ "$free" -ge "$need" ] \
        || { say "the in-memory folder has $((free / 1024)) MB free, the dumps want $((need / 1024)) MB: no snapshot" >&2; exit 1; }
}

# As backup_reader on postgres-data's own socket: its password in a pgpass file in the container's
# in-memory /tmp, removed on any exit; never an argument or an environment variable. The program
# (psql or pg_dump) and its arguments follow
as_reader() {
    dc exec -T postgres-data sh -ceu '
        umask 077
        { printf "*:*:research:backup_reader:"; cat /run/secrets/postgres-data-backup-password; printf "\n"; } > /tmp/reader.pgpass
        trap "rm -f /tmp/reader.pgpass" EXIT
        program=$1; shift
        PGPASSFILE=/tmp/reader.pgpass "$program" --no-password -h /var/run/postgresql -U backup_reader -d research "$@"' sh "$@"
}
pg_as_reader() { as_reader psql -X -q -t -A -v ON_ERROR_STOP=1 "$@"; }
owner_ch() { dc exec -T clickhouse clickhouse-client --config-file /tmp/clickhouse/owner-client.xml "$@"; }

# Each step below is called with ||, where `set -e` does not stop at a failing command: every one
# that writes a file returns its own command's status, never only that of a test of the file
# (a pg_dump that fails half-way leaves a file that is not empty)
dump_data_postgres() { # pg_dump keeps row security on for its reader and fails if a table had any
    as_reader pg_dump --format=custom >"$AETHERSPARK_BACKUP_DIR/postgres-data/research.dump" || return 1
    [ -s "$AETHERSPARK_BACKUP_DIR/postgres-data/research.dump" ]
}

pg_checks() { # the contract's checks.tsv: rows and checksums, the rights, row security
    local f="$AETHERSPARK_BACKUP_DIR/postgres-data/checks.tsv"
    pg_as_reader -F "$(printf '\t')" <"$repo/deploy/backup/postgres-checks.sql" | LC_ALL=C sort >"$f" || return 1
    [ -s "$f" ] || return 1
    awk -F '\t' '$1 == "row-security" && $3 != 0 { bad = 1 } END { exit bad }' "$f" \
        || { say "a table of the data Postgres has row-level security: its reader may not see every row" >&2; return 1; }
}

backup_clickhouse() { # BACKUP to its own disk, then out of the volume into the staging folder
    ch_backup_made=1
    owner_ch -q "BACKUP DATABASE research, DATABASE meta TO Disk('backups', 'snapshot')" >/dev/null || return 1
    dc --profile backup run --rm --no-deps -T --entrypoint sh backup-files -c \
        'cp -a /clickhouse-backup/snapshot/. /backup/clickhouse/backup/ && find /clickhouse-backup -mindepth 1 -maxdepth 1 -exec rm -rf {} +' \
        || return 1
    ch_backup_made=0
    [ -s "$AETHERSPARK_BACKUP_DIR/clickhouse/backup/.backup" ]
}

ch_checks() { # the contract's checks.tsv: each MergeTree table's rows and sum(cityHash64(*))
    local f="$AETHERSPARK_BACKUP_DIR/clickhouse/checks.tsv" tables t
    mapfile -t tables < <(owner_ch --format TabSeparated -q "SELECT database || '.' || name FROM system.tables
        WHERE database IN ('research', 'meta') AND engine LIKE '%MergeTree' ORDER BY database, name")
    [ "${#tables[@]}" -gt 0 ] || return 1
    for t in "${tables[@]}"; do
        [[ "$t" =~ ^(research|meta)\.[A-Za-z0-9_]+$ ]] || { say "ClickHouse lists an unexpected table name" >&2; return 1; }
    done
    for t in "${tables[@]}"; do
        owner_ch --format TabSeparated -q "SELECT '$t', 'rows', count(), toString(sum(cityHash64(*))) FROM $t" || return 1
    done | LC_ALL=C sort >"$f" || return 1
    [ -s "$f" ]
}

copy_manifest() {
    [ -s "$AETHERSPARK_TAXONOMY_DIR/MANIFEST.sha256" ] && [ ! -L "$AETHERSPARK_TAXONOMY_DIR/MANIFEST.sha256" ] \
        || { say "the taxonomy store $AETHERSPARK_TAXONOMY_DIR has no MANIFEST.sha256 (just taxonomies first)" >&2; return 1; }
    cp "$AETHERSPARK_TAXONOMY_DIR/MANIFEST.sha256" "$AETHERSPARK_BACKUP_DIR/taxonomies/"
}

back_up_data() { # in this order, the writers stopped only between the first dump and the last check
    stop_writers
    dump_data_postgres || { say "the data Postgres dump failed" >&2; exit 1; }
    pg_checks || { say "the data Postgres checks failed" >&2; exit 1; }
    backup_clickhouse || { say "the ClickHouse backup failed" >&2; exit 1; }
    ch_checks || { say "the ClickHouse checks failed" >&2; exit 1; }
    start_writers || { say "the pipeline or the ingester did not come back healthy" >&2; exit 1; }
    copy_manifest || exit 1
}

# --- their restore (PR 3b; cutover.md, stage 2, decision 8 and its acceptance criteria) ----------
# Each store starts in its restore mode (run.sh): its roles or users and an empty database, then it
# waits before its migrations. The job checks the dump's entries against the allow-list
# (dump_entries.py), loads it as data_owner with the dump's rights kept (--no-owner, never a
# superuser), runs ClickHouse's RESTORE as its migration owner from the backup disk, and lets each
# store go on. Then: the migrations must have applied none, each store's checks.tsv must equal the
# snapshot's line by line (rows, checksums, every right), and the roles must work as before. The
# taxonomy store is left alone: its taxonomies are fetched again, and a fresh fetch is compared
# with the snapshot's manifest by hand (backup-job.md)
data_stores_up=0

awaiting() { # service: in its restore mode within 3 minutes; fails if it stopped (not empty)
    local c
    for _ in $(seq 1 180); do
        c="$(dc ps -q "$1" 2>/dev/null || true)"
        if [ -n "$c" ]; then
            docker exec "$c" test -e /tmp/awaiting-restore 2>/dev/null && return 0
            [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ] || return 1
        fi
        sleep 1
    done
    return 1
}

store_ready() { # service: its start's ready file within 10 minutes (the migrations done). Not the
    # health status: a restore can outlast the health check's start period, which marks the store
    # unhealthy for a while although it then gets ready; only a stopped container is a failure
    local c
    c="$(dc ps -q "$1" 2>/dev/null || true)"
    [ -n "$c" ] || return 1
    for _ in $(seq 1 600); do
        docker exec "$c" test -e /tmp/ready 2>/dev/null && return 0
        [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ] || return 1
        sleep 1
    done
    return 1
}

restore_failed() { # service, message: the store gives up its restore mode, the job stops
    dc exec -T "$1" touch /tmp/restore-failed >/dev/null 2>&1 || true
    say "$2" >&2
    exit 1
}

applied_none() { # service: its start's migration step applied no file after the restore
    dc logs --no-log-prefix "$1" 2>/dev/null | grep -F 'migrations up to date (0 applied now)' >/dev/null
}

same_checks() { # store: the restored store's checks.tsv equals the snapshot's, line by line
    local snapped="$AETHERSPARK_BACKUP_DIR/restore/backup/$1/checks.tsv" now="$AETHERSPARK_BACKUP_DIR/$1/checks.tsv"
    if ! cmp -s "$snapped" "$now"; then
        # names, kinds and counts only: a checksum or a right list says nothing secret, but no data
        say "$1 after the restore differs from the snapshot's checks:" >&2
        diff "$snapped" "$now" | grep -E '^[<>]' | cut -f1-3 | head -10 >&2
        return 1
    fi
}

roles_work() { # the data Postgres's roles after the restore, in transactions rolled back. The
    # superuser only switches roles here (SET ROLE), so each statement is checked with that role's rights
    dc exec -T postgres-data sh -ceu '
        umask 077
        { printf "*:*:research:postgres:"; cat /run/secrets/postgres-data-superuser-password; printf "\n"; } >/tmp/roles.pgpass
        trap "rm -f /tmp/roles.pgpass" EXIT
        p() { PGPASSFILE=/tmp/roles.pgpass psql -h /var/run/postgresql -U postgres -d research -X -q -t -A -v ON_ERROR_STOP=1 "$@"; }
        p -c "BEGIN" -c "SET ROLE ingester" \
            -c "INSERT INTO ref.issuers (cik, name, first_seen_at, updated_at) VALUES (9999999999, '"'"'restore probe'"'"', now(), now())" \
            -c "SELECT count(*) FROM ingest_ops.job_runs" -c "ROLLBACK" >/dev/null
        p -c "BEGIN" -c "SET ROLE pipeline" -c "SELECT count(*) FROM ingest_ops.job_runs" \
            -c "UPDATE ingest_ops.job_runs SET attempts = attempts WHERE false" \
            -c "SELECT count(*) FROM price_ops.job_runs" \
            -c "UPDATE price_ops.job_runs SET attempts = attempts WHERE false" -c "ROLLBACK" >/dev/null
        p -c "BEGIN" -c "SET ROLE price_job" \
            -c "INSERT INTO price_ops.job_runs (batch_id, contract) VALUES ('"'"'20000101T000000Z-00000000'"'"', '"'"'{}'"'"')" \
            -c "ROLLBACK" >/dev/null
        if p -c "BEGIN" -c "SET ROLE backup_reader" -c "UPDATE ref.issuers SET name = name WHERE false" -c "ROLLBACK" >/dev/null 2>&1; then
            echo "the backup reader could write" >&2; exit 1
        fi'
}

restore_data() {
    local r="$AETHERSPARK_BACKUP_DIR/restore/backup" f
    for f in postgres-data/research.dump postgres-data/checks.tsv clickhouse/backup/.backup clickhouse/checks.tsv; do
        [ -f "$r/$f" ] && [ ! -L "$r/$f" ] && [ -s "$r/$f" ] \
            || { say "the snapshot has no $f (or it is not a plain file): one from before the data stores?" >&2; exit 1; }
    done
    [ -z "$(find "$r/postgres-data" "$r/clickhouse" -type l -print -quit)" ] \
        || { say "the snapshot's data stores hold a link: refused" >&2; exit 1; }
    data_stores_up=1
    # The data Postgres
    dc up -d --wait postgres-data-renewer >/dev/null
    AETHERSPARK_PG_RESTORE=1 dc up -d --no-deps postgres-data >/dev/null
    awaiting postgres-data || { say "postgres-data did not reach its restore mode (is its volume empty?)" >&2; exit 1; }
    dc exec -T postgres-data pg_restore -l <"$r/postgres-data/research.dump" | python3 -I "$repo/deploy/backup/dump_entries.py" \
        || restore_failed postgres-data "the dump holds entries a dump of research never holds: refused, nothing loaded"
    dc exec -T postgres-data sh -ceu '
        umask 077
        { printf "*:*:research:data_owner:"; cat /run/secrets/postgres-data-owner-password; printf "\n"; } >/tmp/restore.pgpass
        trap "rm -f /tmp/restore.pgpass" EXIT
        PGPASSFILE=/tmp/restore.pgpass pg_restore --no-owner --single-transaction --exit-on-error --no-password \
            -h /var/run/postgresql -U data_owner -d research' <"$r/postgres-data/research.dump" \
        || restore_failed postgres-data "pg_restore failed: nothing was loaded (one transaction)"
    dc exec -T postgres-data touch /tmp/restore-done
    store_ready postgres-data || { say "postgres-data did not get ready after the restore (dc logs postgres-data)" >&2; exit 1; }
    applied_none postgres-data || { say "postgres-data's migrations changed the restored database" >&2; exit 1; }
    pg_checks || { say "the data Postgres's checks failed after the restore" >&2; exit 1; }
    same_checks postgres-data || exit 1
    roles_work || { say "a role of the data Postgres does not work as before the restore" >&2; exit 1; }
    # ClickHouse: the BACKUP onto its disk, the restore mode, the RESTORE as the migration owner
    dc up -d --wait clickhouse-renewer >/dev/null
    empty_ch_volume || { say "ClickHouse's backup volume cannot be emptied" >&2; exit 1; }
    ch_backup_made=1
    dc --profile backup run --rm --no-deps -T --entrypoint sh backup-files -c \
        'mkdir /clickhouse-backup/snapshot && cp -a /backup/restore/backup/clickhouse/backup/. /clickhouse-backup/snapshot/' \
        || { say "ClickHouse's backup cannot be put on its disk" >&2; exit 1; }
    AETHERSPARK_CH_RESTORE=1 dc up -d --no-deps clickhouse >/dev/null
    awaiting clickhouse || { say "clickhouse did not reach its restore mode (is its volume empty?)" >&2; exit 1; }
    owner_ch -q "RESTORE DATABASE research, DATABASE meta FROM Disk('backups', 'snapshot')" >/dev/null \
        || restore_failed clickhouse "ClickHouse's RESTORE failed"
    dc exec -T clickhouse touch /tmp/restore-done
    store_ready clickhouse || { say "clickhouse did not get ready after the restore (dc logs clickhouse)" >&2; exit 1; }
    applied_none clickhouse || { say "ClickHouse's migrations changed the restored databases" >&2; exit 1; }
    ch_checks || { say "ClickHouse's checks failed after the restore" >&2; exit 1; }
    same_checks clickhouse || exit 1
    empty_ch_volume && ch_backup_made=0
    # Both stopped again: `just up` starts them as always, out of their restore mode
    dc rm -sf postgres-data clickhouse >/dev/null
    data_stores_up=0
    say "the data Postgres and ClickHouse restored: no migration applied, every table's rows and checksum and every right as in the snapshot"
}

# Every container of the job mounts the staging folder, so it exists before any of them starts
# (Docker would create a missing one as root, compose.yaml: create_host_path false) and is gone after
staged() { take_lock; trap cleanup EXIT; stage; }

write_stamp() { # file, line: replaced whole (a new file moved over the old), never half-written
    local tmp
    mkdir -p "$(dirname "$1")"
    tmp="$(mktemp "$1.XXXXXX")"
    printf '%s\n' "$2" >"$tmp" && chmod 0644 "$tmp" && mv -f "$tmp" "$1" || { rm -f "$tmp"; return 1; }
}

# The end date of the certificate the target serves (cutover.md, stage 2, decisions 6 and 10), for
# the health check's 14 days: read from the job's own network by the name restic uses, and checked
# against the CA's root as restic checks it, so it is the certificate the run trusted. A failure is
# a warning only, after the snapshot; the health check reports an end date older than two days
record_target_cert() {
    local end
    end="$(dc --profile backup run --rm --no-deps -T -e "TARGET_NAME=$target_name" --entrypoint sh backup -c '
        set -o pipefail
        hp="$(sed -E "s#^rest:https://[^@/]*@([^/]+).*#\1#" "$RESTIC_REPOSITORY_FILE")"
        openssl s_client -connect "$hp" -servername "$TARGET_NAME" -verify_hostname "$TARGET_NAME" \
            -CAfile /backup/tls/root_ca.crt -verify_return_error </dev/null 2>/dev/null \
            | openssl x509 -noout -enddate -dateopt iso_8601' 2>/dev/null)" || end=""
    if [[ $end =~ ^notAfter=([0-9]{4}-[0-9]{2}-[0-9]{2})\ ([0-9]{2}:[0-9]{2}:[0-9]{2})Z$ ]]; then
        write_stamp "$cert_end_file" "${BASH_REMATCH[1]}T${BASH_REMATCH[2]}Z" && return 0
    fi
    say "the end date of the target's certificate could not be read (the snapshot is made)" >&2
}

run() {
    if [ "$if_due" = 1 ] && [ "$(cat "$marker" 2>/dev/null)" = "$(date -u +%F)" ]; then exit 0; fi
    ready || warn_or_fail "no backup login yet (just secrets enter; docs/runbooks/restore-drill.md)"
    staged
    if [ "$(id -u)" = 0 ] && [ -z "$(ls -A "$AETHERSPARK_BACKUP_DIR/sealed")" ]; then
        say "the sealed store is empty or missing: no snapshot without it" >&2
        exit 1
    fi
    copy_root
    answers || warn_or_fail "the backup target does not answer"
    restic_ cat config >/dev/null 2>&1 \
        || warn_or_fail "the repository does not open with AetherSpark's key (just backup key-add first; a new, empty scratch repository: just backup init)"
    if [ "$data" = 1 ]; then
        take_owner_lock
        # A job that was killed may have left writers stopped or a backup in ClickHouse's volume
        start_writers || { say "the writers a killed job stopped do not come back healthy: just up first" >&2; exit 1; }
        empty_ch_volume || { say "ClickHouse's backup volume cannot be emptied" >&2; exit 1; }
        check_room
    fi
    dump_keycloak || { say "the Keycloak dump failed" >&2; exit 1; }
    copy_ca
    [ "$data" = 1 ] && back_up_data
    # As root, every staged file is the stack account's, which restic's container runs as
    if [ "$(id -u)" = 0 ]; then chown -R "$AETHERSPARK_UID:$AETHERSPARK_GID" "$AETHERSPARK_BACKUP_DIR"; fi
    local out id peak
    peak="$(du -sk "$AETHERSPARK_BACKUP_DIR" | cut -f1)"
    out="$(restic_ backup --json --host "$host" --tag "$tag" "${paths[@]}")"
    id="$(printf '%s\n' "$out" | python3 -I -c 'import json, sys
ids = [m["snapshot_id"] for m in map(json.loads, filter(None, sys.stdin.read().splitlines())) if m.get("message_type") == "summary"]
print(ids[-1] if ids else "")')"
    [ -n "$id" ] || { say "restic reported no snapshot" >&2; exit 1; }
    # The new snapshot holds exactly the four paths
    restic_ snapshots --json "$id" | python3 -I -c 'import json, sys
s = json.load(sys.stdin)
sys.exit(0 if len(s) == 1 and sorted(s[0]["paths"]) == sorted(sys.argv[1:]) else 1)' "${paths[@]}" \
        || { say "snapshot ${id:0:8} does not hold the expected paths" >&2; exit 1; }
    mkdir -p "$(dirname "$marker")"
    date -u +%F > "$marker"
    write_stamp "$ok_file" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    [ "$tls" = 1 ] && record_target_cert
    say "snapshot ${id:0:8} (host $host, tag $tag)"
    [ "$data" = 1 ] && say "the staging folder held $((peak / 1024)) MB at its peak (the data stores' dumps included)"
    return 0
}

# --- restore (backup-job.md, Restore) ---------------------------------------------------------

project() { dc config --format json | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["name"])'; }

choose() { # runner (restic_ or owner_restic): the snapshot to restore, printed; the candidates on stderr
    "$1" snapshots --json --host "$host" --tag "$tag" | python3 -I -c '
import datetime as dt, json, re, sys
wanted = sys.argv[1]
def when(s):  # restic writes nanoseconds; Python reads microseconds
    return dt.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", s["time"]).replace("Z", "+00:00"))
snaps = sorted(json.load(sys.stdin), key=when)
late = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)
for s in snaps:
    short, stamp = s["id"][:8], when(s).isoformat(timespec="seconds")
    print(f"  {short}  {stamp}" + ("  (in the future)" if when(s) > late else ""), file=sys.stderr)
if wanted:
    hits = [s for s in snaps if len(wanted) >= 8 and s["id"].startswith(wanted)]
    if len(hits) != 1:
        sys.exit(f"backup: snapshot {wanted} is not one of these")
    pick = hits[0]
else:
    usable = [s for s in snaps if when(s) <= late]
    if not usable:
        sys.exit("backup: no snapshot of this host and tag that is not dated in the future")
    pick = usable[-1]
short = pick["id"][:8]
if when(pick) > late:
    sys.exit(f"backup: snapshot {short} is dated in the future: refused (a forged date?)")
print(pick["id"])' "$snapshot"
}

volume_empty() { # volume suffix: true when it does not exist or holds nothing. Fails closed: a volume
    # that cannot be read stops the restore, never counts as empty
    local v out
    v="$(project)_$1"
    docker volume inspect "$v" >/dev/null 2>&1 || return 0
    out="$(docker run --rm --network none -v "$v:/v:ro" --entrypoint sh aetherspark/restic:local \
        -c 'if [ -n "$(ls -A /v)" ]; then echo full; else echo empty; fi')" \
        || { say "the volume $v cannot be read: stopped, nothing restored" >&2; exit 1; }
    [ "$out" = empty ]
}

set_aside() { # volume suffix: copied to <volume>-before-restore, then removed
    local v to
    v="$(project)_$1"
    to="${v}-before-restore"
    if docker volume inspect "$to" >/dev/null 2>&1; then
        say "$to exists already: keep or remove it (docker volume rm $to), then try again" >&2
        exit 1
    fi
    docker volume create "$to" >/dev/null
    docker run --rm --network none -v "$v:/from:ro" -v "$to:/to" --entrypoint sh aetherspark/restic:local -c 'cp -a /from/. /to/'
    docker volume rm "$v" >/dev/null
    say "the current $1 is kept as volume $to"
}

restore_secrets() {
    # Only the repository's file: the store holds nothing but the login just entered, and
    # `generate` would make new values where the restored ones belong
    # Both repository files (the job's services mount both), built from the same entered values
    python3 -I "$repo/deploy/secret-store/secret_store.py" unseal --only backup-repository --only backup-repository-tls >/dev/null \
        || { say "enter the backup login first (just secrets enter, docs/runbooks/restore-drill.md)" >&2; exit 1; }
    staged
    copy_root
    local id store=$AETHERSPARK_SECRETS_STORE feed=$AETHERSPARK_PACKAGE_FEED n=0 p=0 f
    # restic's own prompt goes into the output read below, so on the terminal it is a blank line
    # (the owner's drill of 2026-11-17)
    [ -n "${AETHERSPARK_BACKUP_OWNER_PASSWORD_FILE:-}" ] \
        || say "restic asks twice for the repository's original password (the owner's recovery" \
            "key): its prompt shows as a blank line; paste the password and press Enter each time" >&2
    id="$(choose owner_restic)"
    owner_restic restore "$id" --target /backup/restore --include /backup/sealed --include /backup/feed >/dev/null
    mkdir -p "$store"
    chmod 0700 "$store"
    # Plain files only: a link in a (forged) snapshot is never followed, as root least of all
    for f in "$AETHERSPARK_BACKUP_DIR/restore/backup/sealed/"*.age; do
        [ -f "$f" ] && [ ! -L "$f" ] || continue
        [ -e "$store/$(basename "$f")" ] && continue
        cp -P "$f" "$store/" && chmod 0600 "$store/$(basename "$f")" && n=$((n + 1))
    done
    say "snapshot ${id:0:8}: $n sealed files restored into the store (files already there kept)"
    # The local folder feed with it: builds restore again without Ostium's private feed (WP3.5)
    for f in "$AETHERSPARK_BACKUP_DIR/restore/backup/feed/"*.nupkg; do
        [ -f "$f" ] && [ ! -L "$f" ] || continue
        [ -e "$feed/$(basename "$f")" ] && continue
        cp -P "$f" "$feed/" && chmod 0600 "$feed/$(basename "$f")" && p=$((p + 1))
    done
    say "snapshot ${id:0:8}: $p packages restored into the local feed (files already there kept)"
    say "next: put the dev key's off-line copy in place, then just secrets unseal and just backup restore"
}

restore() {
    # `just down` emptied the in-memory folder; the store has every value (restore-secrets first on
    # a machine that lost it)
    python3 -I "$repo/deploy/secret-store/secret_store.py" unseal >/dev/null \
        || { say "the secrets do not unseal: on a machine without its store, restore-secrets first" >&2; exit 1; }
    ready || { say "no backup login, or no AetherSpark key in the store (restore-secrets first)" >&2; exit 1; }
    # Any running service of the stack stops the restore. The stack test's stand-in backup server is
    # not the stack: on the desktop it runs as a container of the same project, and the restore
    # reads from it (in CI it is a process outside Docker)
    local running
    running="$(dc ps --services 2>/dev/null | grep -vx backup-standin || true)"
    [ -z "$running" ] || { say "the stack is running ($(printf '%s' "$running" | tr '\n' ' ')): just down first" >&2; exit 1; }
    staged
    copy_root
    local id v vols=(step-ca postgres-auth-data) includes=(--include /backup/ca --include /backup/keycloak)
    if [ "$data" = 1 ]; then
        vols+=(postgres-data-data clickhouse-data clickhouse-backup)
        includes+=(--include /backup/postgres-data --include /backup/clickhouse)
    fi
    id="$(choose restic_)"
    if [ "$replace" = 1 ]; then
        # For restore-undo: no copy of an earlier restore may be left (set_aside would stop half
        # way), then the list of what this one keeps aside, written as it goes, so a restore that
        # stops part-way lists only what it really set aside
        local p
        p="$(project)"
        for v in "${vols[@]}"; do
            if docker volume inspect "${p}_$v-before-restore" >/dev/null 2>&1; then
                say "${p}_$v-before-restore exists already: keep or remove it (docker volume rm ${p}_$v-before-restore), then try again" >&2
                exit 1
            fi
        done
        mkdir -p "$(dirname "$kept_list")"
        : > "$kept_list"
    fi
    for v in "${vols[@]}"; do
        if volume_empty "$v"; then
            [ "$replace" = 1 ] && echo "empty $v" >> "$kept_list"
            continue
        fi
        if [ "$replace" = 1 ]; then set_aside "$v"; echo "kept $v" >> "$kept_list"; else
            say "the volume $v is not empty: a restore never writes over live data; --replace keeps it aside" >&2
            exit 1
        fi
    done
    restic_ restore "$id" --target /backup/restore "${includes[@]}" >/dev/null
    local dump="$AETHERSPARK_BACKUP_DIR/restore/backup/keycloak/keycloak.dump"
    [ -f "$dump" ] && [ ! -L "$dump" ] && [ -s "$dump" ] || { say "the snapshot has no Keycloak dump (or it is not a plain file)" >&2; exit 1; }
    # The volumes as `just up` makes them (the stack user's), then the CA's files into its own
    python3 -I "$repo/deploy/ca/ca.py" volumes >/dev/null
    dc --profile backup run --rm --no-deps -T --entrypoint cp backup-files -a /backup/restore/backup/ca/. /ca/
    # postgres-auth with what it needs (step-ca, the bootstrap step, its renewer), as up.sh starts them
    dc up -d --wait --force-recreate step-ca >/dev/null
    dc run --rm cert-bootstrap >/dev/null
    dc up -d --wait postgres-auth >/dev/null
    # The dump into the new, empty keycloak database, inside postgres-auth as the keycloak role
    dc exec -T postgres-auth sh -ceu '
        umask 077
        { printf "*:*:keycloak:keycloak:"; cat /run/secrets/keycloak-db-password; printf "\n"; } > /tmp/restore.pgpass
        trap "rm -f /tmp/restore.pgpass" EXIT
        PGPASSFILE=/tmp/restore.pgpass pg_restore --no-owner --no-acl --single-transaction --exit-on-error --no-password \
            --dbname "host=$(hostname -i | cut -d" " -f1) dbname=keycloak user=keycloak sslmode=require connect_timeout=10"
    ' < "$AETHERSPARK_BACKUP_DIR/restore/backup/keycloak/keycloak.dump"
    [ "$data" = 1 ] && restore_data
    local fingerprint
    fingerprint="$(python3 -I "$repo/deploy/ca/ca.py" status 2>/dev/null | sed -n 's/.*root fingerprint \([0-9a-f]*\).*/\1/p')"
    if [ "$data" = 1 ]; then
        say "snapshot ${id:0:8} restored: the CA, Keycloak's database, the data Postgres and ClickHouse"
    else
        say "snapshot ${id:0:8} restored: the CA and Keycloak's database"
    fi
    if [ -n "$expect_root" ]; then
        [ "$fingerprint" = "$expect_root" ] || { say "the root fingerprint $fingerprint is not the expected one: stop" >&2; exit 1; }
        say "the root fingerprint matches the expected one"
    else
        say "root fingerprint $fingerprint: compare it with your record before you trust it"
    fi
    # The restored state is the snapshot's: today's `just up` adds none (a drill on a fresh machine
    # would otherwise write its copy into the real repository)
    mkdir -p "$(dirname "$marker")"
    date -u +%F > "$marker"
    say "next: just up"
}

# --- restore-undo (cutover.md, stage 2, the session's step 5: the drill's way back) -------------
# Puts back what a `restore --replace` kept aside, from the list it wrote: each volume it kept comes
# back from its copy, each one that was empty before is removed again (`just up` makes it empty).
# Nothing changes unless the list is there, no container of the stack exists (a volume a container
# holds, even a stopped one, cannot be replaced; a failed restore leaves step-ca and postgres-auth
# running), and every copy the list names is there. The copies stay; the list goes.
undo_volumes="step-ca postgres-auth-data postgres-data-data clickhouse-data clickhouse-backup"
restore_undo() {
    [ -s "$kept_list" ] || { say "nothing to undo: no restore --replace left its list ($kept_list)" >&2; exit 1; }
    take_lock
    local p left line kind v
    p="$(project)"
    [ -n "$p" ] || { say "the stack's Compose project has no name: nothing put back" >&2; exit 1; }
    left="$(dc --profile '*' ps -a --services 2>/dev/null | grep -vx backup-standin || true)"
    [ -z "$left" ] || { say "containers of the stack still exist ($(printf '%s' "$left" | tr '\n' ' ')): just down first (on the Spark: bash deploy/compose/stack/down.sh)" >&2; exit 1; }
    local entries=()
    while IFS= read -r line || [ -n "$line" ]; do
        kind="${line%% *}"
        v="${line#* }"
        case " $undo_volumes " in *" $v "*) ;; *) kind=bad ;; esac
        case "$kind" in
            kept)
                docker volume inspect "${p}_$v-before-restore" >/dev/null 2>&1 \
                    || { say "the copy ${p}_$v-before-restore is gone: nothing put back" >&2; exit 1; } ;;
            empty) ;;
            *) say "$kept_list holds a line this job never writes: nothing put back" >&2; exit 1 ;;
        esac
        entries+=("$kind $v")
    done < "$kept_list"
    for line in "${entries[@]}"; do
        kind="${line%% *}"
        v="${line#* }"
        if docker volume inspect "${p}_$v" >/dev/null 2>&1; then
            docker volume rm "${p}_$v" >/dev/null \
                || { say "${p}_$v cannot be removed: stopped there; the copies are untouched" >&2; exit 1; }
        fi
        if [ "$kind" = kept ]; then
            # As ca.py makes the stack's volumes: Compose's labels, so `just up` takes it as its own
            docker volume create --label "com.docker.compose.project=$p" \
                --label "com.docker.compose.volume=$v" "${p}_$v" >/dev/null
            docker run --rm --network none -v "${p}_$v-before-restore:/from:ro" -v "${p}_$v:/to" \
                --entrypoint sh aetherspark/restic:local -c 'cp -a /from/. /to/' \
                || { say "${p}_$v could not be put back: stopped there; its copy is untouched" >&2; exit 1; }
            say "${p}_$v put back from ${p}_$v-before-restore"
        else
            say "${p}_$v was empty before the restore: left empty"
        fi
    done
    rm -f "$kept_list"
    say "the copies stay as <volume>-before-restore until you remove them (docker volume rm), once the stack has run"
    say "next: just up"
}

case $cmd in
    run) run ;;
    restore-secrets) restore_secrets ;;
    restore) restore ;;
    restore-undo) restore_undo ;;
    key-add)
        ready || { say "enter the backup login first (just secrets enter)" >&2; exit 1; }
        staged
        copy_root
        # Interactive: restic asks for the existing password itself; the new one is a file
        dc --profile backup run --rm --no-deps -e RESTIC_PASSWORD_FILE= backup "${restic_tls[@]}" \
            key add --new-password-file /run/secrets/backup-key-password ;;
    init)
        ready || { say "enter the backup login first (just secrets enter)" >&2; exit 1; }
        staged
        copy_root
        restic_ init ;;
    keys) staged; copy_root; restic_ key list ;;
    snapshots) staged; copy_root; restic_ snapshots --host "$host" --tag "$tag" ;;
    prove-append-only)
        # From the host, which the backup target admits in the desktop phase (A-012 requirement 8):
        # restic has no plain delete, and `forget` is never run against the NAS (A-015 condition a)
        ready || { say "enter the backup login first" >&2; exit 1; }
        [ "$tls" = 1 ] && { say "prove-append-only speaks plain HTTP from the host: on the Spark the home infrastructure proves it on the NAS (cutover.md, the session's step 3)" >&2; exit 1; }
        staged
        latest="$(restic_ snapshots --json --host "$host" --tag "$tag" --latest 1 \
            | python3 -I -c 'import json, sys; s = json.load(sys.stdin); print(s[-1]["id"] if s else "")')"
        [ -n "$latest" ] || { say "no snapshot of host $host and tag $tag yet" >&2; exit 1; }
        python3 -I "$repo/deploy/backup/append_only.py" "$secrets_dir/backup-repository" "$latest" ;;
    *) echo "usage: backup.sh run [--if-due] | init | key-add | keys | snapshots | prove-append-only | restore-secrets | restore [options] | restore-undo [compose files]" >&2; exit 2 ;;
esac
