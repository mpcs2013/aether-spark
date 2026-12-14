#!/usr/bin/env bash
# CI's taxonomy folder for the golden cases (docs/architecture/data-plane.md, 5c1b and 5c2a), one
# step text for the golden-check and stack-test jobs: tools/golden_taxonomies.py builds
# $RUNNER_TEMP/golden-taxonomies from the committed SEC files, the restored cache and, for anything
# missing or not as recorded, a fetch from the file's own host, each file checked against the
# closure and the manifest before it is written. Any cached file not as recorded is named in a
# warning and in the run's summary (annotations show only ten a step); it is never used, and the
# step fails if its replacement cannot be fetched and checked (the owner's condition, 2026-12-13).
#
# Usage, from the repository's root: ARCH=amd64 bash tools/golden_taxonomies_ci.sh
set -euo pipefail
: "${RUNNER_TEMP:?}" "${GITHUB_STEP_SUMMARY:?}" "${ARCH:?}"
log="$RUNNER_TEMP/golden-taxonomies.log"
python3 -I -B tools/golden_taxonomies.py --closure tests/golden/taxonomy/closure.txt \
    --manifest deploy/taxonomies/MANIFEST.sha256 --committed tests/golden/taxonomy \
    --cache "$RUNNER_TEMP/golden-fetched" --out "$RUNNER_TEMP/golden-taxonomies" \
    | tee "$log"
if grep -q '^::warning' "$log"; then
    {
        echo "### Golden taxonomies: the cache ($ARCH)"
        echo
        grep '^::warning' "$log" | sed 's/^::warning title=golden cache::/- /'
    } >>"$GITHUB_STEP_SUMMARY"
fi
