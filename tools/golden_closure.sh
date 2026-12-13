#!/usr/bin/env bash
# The golden set's taxonomy closure (docs/architecture/data-plane.md, 5c choice 7): runs
# tools/golden_closure.py in the pipeline image (it holds the pipeline's reference rules) with the
# pipeline service's hardening and no network, the excerpts and the taxonomy store read-only, then
#
#   - writes tests/golden/taxonomy/closure.txt (every taxonomy file the excerpts reach, checked
#     against the store's manifest);
#   - copies each SEC-hosted file of the closure from the store into tests/golden/taxonomy/<scheme>/
#     <host>/<path>, after checking here too that it is a regular file of at most 1 MB whose
#     SHA-256 is the closure's. FASB and XBRL International files are never copied (CI fetches
#     them, data-plane.md 5c).
#
# tests/golden/taxonomy/ must not exist yet (remove it to compute again). Exit 0 when written, 1
# when the closure has a problem (nothing written), 2 on a wrong call.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd -P)"
image="${AETHERSPARK_PIPELINE_IMAGE:-aetherspark/pipeline:local}"
if [ -z "${AETHERSPARK_TAXONOMY_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_TAXONOMY_DIR=/mnt/e/aetherspark/taxonomies; else AETHERSPARK_TAXONOMY_DIR=/srv/taxonomies; fi
fi
uid="${AETHERSPARK_UID:-$(id -u)}"
gid="${AETHERSPARK_GID:-$(id -g)}"
target="$repo/tests/golden/taxonomy"
MAX_FILE=1048576
# An SEC taxonomy address of plain path segments only
SEC_URL='^(https?)://xbrl\.sec\.gov/(([A-Za-z0-9_-][A-Za-z0-9._-]*/)*[A-Za-z0-9_-][A-Za-z0-9._-]*)$'

[ "$#" -eq 0 ] || { echo "usage: tools/golden_closure.sh" >&2; exit 2; }
[[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]] || { echo "golden-closure: uid and gid must be numbers" >&2; exit 2; }
# By value, so 00 is root too
(( 10#$uid != 0 && 10#$gid != 0 )) || { echo "golden-closure: run it as your own user, not as root" >&2; exit 2; }
[ -f "$AETHERSPARK_TAXONOMY_DIR/MANIFEST.sha256" ] || {
    echo "golden-closure: no taxonomy store with a MANIFEST.sha256 at $AETHERSPARK_TAXONOMY_DIR" >&2
    exit 2
}
[ ! -e "$target" ] || { echo "golden-closure: tests/golden/taxonomy/ exists; remove it to compute again" >&2; exit 2; }
docker image inspect "$image" >/dev/null 2>&1 || {
    echo "golden-closure: no image $image: build the stack's images first (just up)" >&2
    exit 2
}

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
docker run --rm --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges:true --user "$uid:$gid" --memory 4g --pids-limit 64 \
    --tmpfs /tmp --env-file /dev/null \
    --mount "type=bind,src=$repo/tests/golden,dst=/golden,readonly" \
    --mount "type=bind,src=$AETHERSPARK_TAXONOMY_DIR,dst=/taxonomies,readonly" \
    --mount "type=bind,src=$repo/tools/golden_closure.py,dst=/t/golden_closure.py,readonly" \
    --entrypoint python "$image" -I -B /t/golden_closure.py /golden /taxonomies \
    >"$scratch/closure.txt" || {
    echo "golden-closure: the closure has a problem (above); nothing written" >&2
    exit 1
}

# The SEC-hosted files, checked again here before any is copied
copies=()
while IFS=$'\t' read -r url _family size sha; do
    case "$url" in '#'* | '') continue ;; esac
    [[ "$url" == *"://xbrl.sec.gov/"* ]] || continue
    if ! [[ "$url" =~ $SEC_URL ]]; then
        echo "golden-closure: an SEC address of the wrong shape; nothing written" >&2
        exit 1
    fi
    relative="${BASH_REMATCH[1]}/xbrl.sec.gov/${BASH_REMATCH[2]}"
    source="$AETHERSPARK_TAXONOMY_DIR/$relative"
    if [ ! -f "$source" ] || [ -L "$source" ] || [ "$(stat -c %s -- "$source")" -gt "$MAX_FILE" ] \
        || [ "$(sha256sum <"$source" | cut -d' ' -f1)" != "$sha" ] || [ "$(stat -c %s -- "$source")" != "$size" ]; then
        echo "golden-closure: $relative is not as the closure records it; nothing written" >&2
        exit 1
    fi
    copies+=("$relative")
done <"$scratch/closure.txt"

mkdir -p "$target"
cp -- "$scratch/closure.txt" "$target/closure.txt"
for relative in "${copies[@]}"; do
    mkdir -p "$target/$(dirname "$relative")"
    cp -- "$AETHERSPARK_TAXONOMY_DIR/$relative" "$target/$relative"
done
echo "golden-closure: closure.txt written; ${#copies[@]} SEC-hosted files copied into tests/golden/taxonomy/"
tail -n 2 "$target/closure.txt"
