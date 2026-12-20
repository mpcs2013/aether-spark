# Sourced by the owner's one-off commands (filers-backfill.sh; `just reload` in 4c2): their output
# is shown and kept. On 2026-12-03 the backfill's 4 failures scrolled out of the terminal, and a
# `docker exec`'s output never reaches the container's log, so their reasons were lost.
#
#   owner_logged NAME COMMAND...
#
# runs COMMAND with its output (stdout and stderr) shown and also written to
# $AETHERSPARK_LOG_DIR/NAME-<UTC time>.log, by default <repo>/logs/ (git-ignored; only the owner can
# read it). Its last line names the file. Returns COMMAND's exit status; 3 when the log cannot be
# written, before COMMAND runs or after (a log that stopped part-way is not a record).
# What goes in: what COMMAND prints. The commands log no secret (the stack test's C5 check).

owner_logged() {
    local name=$1
    shift
    local dir="${AETHERSPARK_LOG_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)/logs}"
    local file status=0 statuses tries=0
    if ! (umask 077 && mkdir -p "$dir") || [ ! -w "$dir" ]; then
        echo "$name: cannot write its log to $dir; nothing was run" >&2
        return 3
    fi
    # Never over an earlier log: noclobber. A run within the same second as the last one (the stack
    # test's runs on CI, PR #186; the owner's quick second try) waits for the next second's name;
    # four tries half a second apart span more than one second
    until
        file="$dir/$name-$(date -u +%Y%m%dT%H%M%SZ).log"
        (umask 077 && set -C && : >"$file") 2>/dev/null
    do
        tries=$((tries + 1))
        if [ "$tries" -ge 4 ]; then
            echo "$name: cannot create $file (or it exists already); nothing was run" >&2
            return 3
        fi
        sleep 0.5
    done
    # PIPESTATUS is read inside the || block, before any other command replaces it
    "$@" 2>&1 | tee -a "$file" || {
        statuses=("${PIPESTATUS[@]}")
        status=${statuses[0]}
        if [ "${statuses[1]}" -ne 0 ]; then
            echo "$name: its log $file is incomplete (writing it failed)" >&2
            [ "$status" -ne 0 ] || status=3
        fi
    }
    echo "$name: exit $status; the full output is in $file" >&2
    return "$status"
}

#   owner_lock NAME
#
# takes the owner commands' one lock (`flock` on owner.lock in the log folder) for the rest of the
# calling script, so `just reload`, `just retry-failed` and the consistency check never run at the
# same time (data-plane.md, 5b), nor while the backup job dumps the data stores (it holds the same
# lock then; cutover.md, stage 2, decision 8). Returns 1, with a message, when another one holds it; 3 when the
# lock file cannot be made or flock fails otherwise (missing, refused). The lock goes with the
# script's process (file descriptor 9).
owner_lock() {
    local name=$1
    local dir="${AETHERSPARK_LOG_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)/logs}"
    if ! (umask 077 && mkdir -p "$dir") || ! { exec 9>>"$dir/owner.lock"; } 2>/dev/null; then
        echo "$name: cannot make the owner commands' lock in $dir; nothing was run" >&2
        return 3
    fi
    local rc=0
    flock -n 9 && return 0 || rc=$?
    if [ "$rc" -eq 1 ]; then
        echo "$name: another owner command (reload, retry-failed or check-consistency) or the backup job is running; nothing was run" >&2
        return 1
    fi
    echo "$name: cannot take the owner commands' lock (flock exit $rc); nothing was run" >&2
    return 3
}
