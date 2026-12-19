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
#                     name one from before it). Refuses volumes that are not empty; --replace keeps
#                     them aside as <volume>-before-restore. Counts as the day's snapshot, so
#                     the `just up` that follows adds none. Then `just up`.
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
paths=(/backup/ca /backup/keycloak /backup/sealed /backup/feed)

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
    mkdir -p "$(dirname "$lock_file")"
    exec 8>"$lock_file"
    flock -n 8 || { say "another backup, restore or start of the stack is running: try again when it ends" >&2; exit 1; }
}

step_ca_stopped=0
# step-ca comes back as a new container, as up.sh starts it: Docker Desktop mounts a secret file as
# it was when the container was created, and any unseal since then wrote new files, so the old
# container cannot start again (the desktop stack test of 2026-11-17)
start_step_ca() { dc up -d --wait --force-recreate step-ca >/dev/null; }
cleanup() { # however the job ends: step-ca running again, no staging folder
    if [ "$step_ca_stopped" = 1 ]; then start_step_ca 2>/dev/null || say "start step-ca by hand: just up" >&2; fi
    rm -rf "$AETHERSPARK_BACKUP_DIR"
}

dump_keycloak() { # pg_dump inside postgres-auth, as the keycloak role, over TLS to its own address
    dc exec -T postgres-auth sh -ceu '
        umask 077
        { printf "*:*:keycloak:keycloak:"; cat /run/secrets/keycloak-db-password; printf "\n"; } > /tmp/backup.pgpass
        trap "rm -f /tmp/backup.pgpass" EXIT
        PGPASSFILE=/tmp/backup.pgpass pg_dump --format=custom --no-password \
            "host=$(hostname -i | cut -d" " -f1) dbname=keycloak user=keycloak sslmode=require connect_timeout=10"
    ' > "$AETHERSPARK_BACKUP_DIR/keycloak/keycloak.dump"
    [ -s "$AETHERSPARK_BACKUP_DIR/keycloak/keycloak.dump" ]
}

copy_ca() { # step-ca stopped only for the copy: its database is not safe to copy while it writes
    step_ca_stopped=1
    dc stop step-ca >/dev/null
    dc --profile backup run --rm --no-deps -T --entrypoint cp backup-files -a /ca/. /backup/ca/
    start_step_ca
    step_ca_stopped=0
}

# Every container of the job mounts the staging folder, so it exists before any of them starts
# (Docker would create a missing one as root, compose.yaml: create_host_path false) and is gone after
staged() { take_lock; trap cleanup EXIT; stage; }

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
    dump_keycloak || { say "the Keycloak dump failed" >&2; exit 1; }
    copy_ca
    local out id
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
    say "snapshot ${id:0:8} (host $host, tag $tag)"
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
    local id v
    id="$(choose restic_)"
    for v in step-ca postgres-auth-data; do
        volume_empty "$v" && continue
        if [ "$replace" = 1 ]; then set_aside "$v"; else
            say "the volume $v is not empty: a restore never writes over live data; --replace keeps it aside" >&2
            exit 1
        fi
    done
    restic_ restore "$id" --target /backup/restore --include /backup/ca --include /backup/keycloak >/dev/null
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
    local fingerprint
    fingerprint="$(python3 -I "$repo/deploy/ca/ca.py" status 2>/dev/null | sed -n 's/.*root fingerprint \([0-9a-f]*\).*/\1/p')"
    say "snapshot ${id:0:8} restored: the CA and Keycloak's database"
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

case $cmd in
    run) run ;;
    restore-secrets) restore_secrets ;;
    restore) restore ;;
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
    *) echo "usage: backup.sh run [--if-due] | init | key-add | keys | snapshots | prove-append-only | restore-secrets | restore [options] [compose files]" >&2; exit 2 ;;
esac
