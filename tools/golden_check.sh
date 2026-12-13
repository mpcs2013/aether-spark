#!/usr/bin/env bash
# The golden check (docs/architecture/data-plane.md, 5c; test D7): runs tests/python/golden_check.py
# in the pipeline image with the pipeline service's hardening and no network: the excerpts, the
# taxonomy folder and the check read-only, the raw and job folders in memory. The taxonomy folder is
# the store on the desktop and the Spark, or CI's folder built from the closure. Before any case
# runs, its MANIFEST.sha256 must be deploy/taxonomies/MANIFEST.sha256 byte for byte, and the check
# compares its files with tests/golden/taxonomy/closure.txt.
#
# Usage: tools/golden_check.sh [case]. Exit 0 when every case matches its expected rows, 1 when one
# does not (or the taxonomy folder is not the closure), 2 on a wrong call.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd -P)"
image="${AETHERSPARK_PIPELINE_IMAGE:-aetherspark/pipeline:local}"
if [ -z "${AETHERSPARK_TAXONOMY_DIR:-}" ]; then
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then AETHERSPARK_TAXONOMY_DIR=/mnt/e/aetherspark/taxonomies; else AETHERSPARK_TAXONOMY_DIR=/srv/taxonomies; fi
fi
uid="${AETHERSPARK_UID:-$(id -u)}"
gid="${AETHERSPARK_GID:-$(id -g)}"

[ "$#" -le 1 ] || { echo "usage: tools/golden_check.sh [case]" >&2; exit 2; }
case_args=()
if [ "$#" -eq 1 ]; then
    [[ "$1" =~ ^c[0-9][0-9]-[a-z0-9-]+$ ]] || { echo "golden-check: not a case name" >&2; exit 2; }
    case_args=("$1")
fi
[[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]] || { echo "golden-check: uid and gid must be numbers" >&2; exit 2; }
# By value, so 00 is root too
(( 10#$uid != 0 && 10#$gid != 0 )) || { echo "golden-check: run it as your own user, not as root" >&2; exit 2; }
[ -d "$AETHERSPARK_TAXONOMY_DIR" ] || {
    echo "golden-check: no taxonomy folder at $AETHERSPARK_TAXONOMY_DIR" >&2
    exit 2
}
# The store's own manifest (CI's folder carries a copy) must be the committed one, byte for byte
manifest="$AETHERSPARK_TAXONOMY_DIR/MANIFEST.sha256"
if [ -L "$manifest" ] || [ ! -f "$manifest" ] ||
    ! cmp -s "$manifest" "$repo/deploy/taxonomies/MANIFEST.sha256"; then
    echo "golden-check: the taxonomy folder's MANIFEST.sha256 is missing or not deploy/taxonomies/MANIFEST.sha256" >&2
    exit 1
fi
[ -f "$repo/tests/golden/taxonomy/closure.txt" ] || {
    echo "golden-check: no tests/golden/taxonomy/closure.txt (just golden-closure)" >&2
    exit 2
}
docker image inspect "$image" >/dev/null 2>&1 || {
    echo "golden-check: no image $image: build the stack's images first (just up)" >&2
    exit 2
}

# As the pipeline service (deploy/compose/stack/compose.yaml): its limits and its /jobs tmpfs
exec docker run --rm --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges:true --user "$uid:$gid" --memory 4g --pids-limit 64 \
    --tmpfs /tmp --tmpfs "/jobs:size=1100m,uid=$uid,gid=$gid,mode=0700" --env-file /dev/null \
    --mount "type=bind,src=$repo/tests/golden,dst=/golden,readonly" \
    --mount "type=bind,src=$AETHERSPARK_TAXONOMY_DIR,dst=/taxonomies,readonly" \
    --mount "type=bind,src=$repo/tests/python/golden_check.py,dst=/t/golden_check.py,readonly" \
    --entrypoint python "$image" -I -B /t/golden_check.py /golden /taxonomies "${case_args[@]}"
