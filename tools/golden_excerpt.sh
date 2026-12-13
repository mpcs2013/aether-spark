#!/usr/bin/env bash
# The golden set's excerpt tool, started as the pipeline is (docs/architecture/data-plane.md, 5c
# choices 1 and 8): tools/golden_excerpt.py parses untrusted filings, so it runs only in the
# pipeline's own image with the stack's `pipeline` service hardening (no network, a read-only root,
# no capabilities, no new privileges, the stack's user, 4 GiB, 64 processes), the raw folder
# read-only, and an empty scratch folder its only writable path.
#
#   tools/golden_excerpt.sh survey
#       the raw-file cases (c18, c22-c25): each case's latest filing, identifiers only
#   tools/golden_excerpt.sh excerpt <contracts file> [case ...]
#       the cases of tests/golden/cases.json (all, or those named); the contracts file is the
#       owner's export of their ingest_ops.job_runs contracts (tests/golden/selection/contracts.sql)
#
# After an excerpt, only *.xml, *.xsd and SOURCE.json are copied from the scratch folder into
# tests/golden/<case>/ (a case already there is refused: remove it first to cut it again); each
# case's statement tables go to the git-ignored .local.golden-work/<case>/ and are never committed.
# Exit 0 when every case is written, 1 when one was refused, 2 on a wrong call.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd -P)"
image="${AETHERSPARK_PIPELINE_IMAGE:-aetherspark/pipeline:local}"
if [ -z "${AETHERSPARK_RAW_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_RAW_DIR=/mnt/e/aetherspark/raw; else AETHERSPARK_RAW_DIR=/srv/raw; fi
fi
uid="${AETHERSPARK_UID:-$(id -u)}"
gid="${AETHERSPARK_GID:-$(id -g)}"
PLAIN='^[A-Za-z0-9._-]+$'
MAX_FILE=1048576   # ADR-0015's limit per file under tests/golden/
MAX_TABLES=262144  # the tool's own limit for tables.txt

usage() {
    echo "usage: tools/golden_excerpt.sh survey | tools/golden_excerpt.sh excerpt <contracts file> [case ...]" >&2
    exit 2
}
[ "$#" -ge 1 ] || usage
[[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]] || { echo "golden-excerpt: uid and gid must be numbers" >&2; exit 2; }
# By value, so 00 is root too
(( 10#$uid != 0 && 10#$gid != 0 )) || { echo "golden-excerpt: run it as your own user, not as root" >&2; exit 2; }
[ -d "$AETHERSPARK_RAW_DIR" ] || { echo "golden-excerpt: no raw folder at $AETHERSPARK_RAW_DIR" >&2; exit 2; }
docker image inspect "$image" >/dev/null 2>&1 || {
    echo "golden-excerpt: no image $image: build the stack's images first (just up)" >&2
    exit 2
}

# The pipeline service's hardening (compose.yaml, x-hardening and pipeline)
hardened=(docker run --rm --network none --read-only --cap-drop ALL
    --security-opt no-new-privileges:true --user "$uid:$gid" --memory 4g --pids-limit 64
    --tmpfs /tmp --env-file /dev/null
    --mount "type=bind,src=$AETHERSPARK_RAW_DIR,dst=/raw,readonly"
    --mount "type=bind,src=$repo/tools/golden_excerpt.py,dst=/t/golden_excerpt.py,readonly"
    --entrypoint python)

case "$1" in
survey)
    [ "$#" -eq 1 ] || usage
    "${hardened[@]}" "$image" -I -B /t/golden_excerpt.py survey --raw /raw
    ;;
excerpt)
    [ "$#" -ge 2 ] || usage
    contracts="$(cd "$(dirname "$2")" && pwd -P)/$(basename "$2")"
    [ -f "$contracts" ] || { echo "golden-excerpt: no contracts file $2" >&2; exit 2; }
    shift 2
    for name in "$@"; do
        [[ "$name" =~ $PLAIN ]] || { echo "golden-excerpt: not a case name: ${name:0:40}" >&2; exit 2; }
    done
    # The cases that may come back: those asked for, or every case of cases.json (a repository
    # file, read on the host with grep, as not every host has Python: the dev container has none);
    # a folder the container writes under any other name is ignored
    if [ "$#" -gt 0 ]; then
        wanted=("$@")
    else
        mapfile -t wanted < <(grep -oE '"c[0-9]{2}-[a-z0-9-]+"[[:space:]]*:[[:space:]]*\{' \
            "$repo/tests/golden/cases.json" | sed -E 's/^"([^"]+)".*/\1/')
    fi
    [ "${#wanted[@]}" -gt 0 ] || {
        echo "golden-excerpt: no case names read from tests/golden/cases.json; nothing was run" >&2
        exit 2
    }
    is_wanted() { local w; for w in "${wanted[@]}"; do [ "$w" = "$1" ] && return 0; done; return 1; }
    small() { [ "$(stat -c %s -- "$1")" -le "$2" ]; }
    scratch="$(mktemp -d)"
    trap 'rm -rf "$scratch"' EXIT
    chmod 700 "$scratch"
    status=0
    "${hardened[@]}" \
        --mount "type=bind,src=$repo/tests/golden/cases.json,dst=/t/cases.json,readonly" \
        --mount "type=bind,src=$contracts,dst=/t/contracts.jsonl,readonly" \
        --mount "type=bind,src=$scratch,dst=/out" \
        "$image" -I -B /t/golden_excerpt.py excerpt --raw /raw --cases /t/cases.json \
        --contracts /t/contracts.jsonl --out /out "$@" || status=$?
    # Only what the tool wrote for a case reaches the repository: its XML, its schemas, its record
    # Regular files and folders only: a link the container left behind is never followed
    for dir in "$scratch"/*/; do
        dir="${dir%/}"
        [ -d "$dir" ] && [ ! -L "$dir" ] || continue
        name="$(basename "$dir")"
        case "$name" in *.work)
            case_name="${name%.work}"
            [[ "$case_name" =~ $PLAIN ]] && is_wanted "$case_name" || continue
            tables="$dir/tables.txt"
            if [ -f "$tables" ] && [ ! -L "$tables" ] && small "$tables" "$MAX_TABLES"; then
                mkdir -p "$repo/.local.golden-work/$case_name"
                cp -- "$tables" "$repo/.local.golden-work/$case_name/tables.txt"
            fi
            continue ;;
        esac
        [[ "$name" =~ $PLAIN ]] && is_wanted "$name" || continue
        [ -f "$dir/SOURCE.json" ] && [ ! -L "$dir/SOURCE.json" ] || continue
        target="$repo/tests/golden/$name"
        if [ -e "$target" ]; then
            echo "golden-excerpt: $name is already in tests/golden/; remove it to cut it again" >&2
            status=1
            continue
        fi
        mkdir -p "$target"
        for file in "$dir"/*; do
            base="$(basename "$file")"
            [[ "$base" =~ $PLAIN ]] || continue
            case "$base" in *.xml | *.xsd | SOURCE.json) ;; *) continue ;; esac
            [ -f "$file" ] && [ ! -L "$file" ] || continue
            if ! small "$file" "$MAX_FILE"; then
                echo "golden-excerpt: $name/$base is over 1 MB; not copied" >&2
                status=1
                continue
            fi
            cp -- "$file" "$target/$base"
        done
        echo "golden-excerpt: $name copied into tests/golden/$name"
    done
    exit "$status"
    ;;
*) usage ;;
esac
