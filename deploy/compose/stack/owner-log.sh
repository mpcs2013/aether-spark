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
