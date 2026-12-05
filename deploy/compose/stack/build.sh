#!/usr/bin/env bash
# The stack's images, built on the Spark in an owner session (docs/architecture/cutover.md; egress.md,
# "Builds and image pulls"; roadmap WP6.4). The Spark reaches the internet only through the ops
# proxy, so Docker's own builder runs each build step in the host's network (the Spark overlay,
# spark.yaml), where host flow H7 lets root reach the ops proxy and nothing else outside, and the
# steps get the proxy's address. Docker's own image pulls go through it (the daemon's settings, host
# role), so the base images and Traefik's are pulled first, the builder's own fetch not (images.sh,
# stack_base_images). The ops proxy starts for the build and is removed afterwards, whatever the outcome, as for
# `just taxonomies`. Run as root from the release checkout (docs/runbooks/cutover.md); on the
# desktop `just up` builds the images itself.
#
#   build.sh [SERVICE...]    default: every image the stack builds (images.sh)
#
# No image needs Ostium's package feed today (only the desktop's AppHost restores Ostium.*), so no
# token is passed. Exit status: the build's.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
# shellcheck source=deploy/compose/stack/images.sh
. "$repo/deploy/compose/stack/images.sh"
mapfile -t overlay < <(stack_overlay "$repo")
dc() { docker compose -f "$repo/deploy/compose/stack/compose.yaml" "${overlay[@]}" "$@"; }
proxy="http://${AS_OPS_PROXY:-172.30.20.2:3128}"

# At the end: the hosts the proxy refused (a failed build names its cause; a new host goes onto the
# ops allowlist only after review, egress.md's "observe, then allow"), then the proxy stops
finish() {
    # The build's status, kept: the commands below would otherwise replace it (a failed build
    # once ended with 0, 2026-12-04)
    local status=$? refused
    # A host off the list: the proxy ends the tunnel and logs result=TCP_DENIED (with status 200);
    # a plain request (not a tunnel) gets 403
    refused="$(dc --profile egress-ops logs --no-log-prefix egress-ops 2>/dev/null \
        | grep -E 'result=TCP_DENIED|status=403' | sed -E 's/.*target=([^ ]+).*/\1/' | sort | uniq -c || true)"
    if [ -n "$refused" ]; then
        echo "build: the ops proxy refused (requests, target):" >&2
        printf '%s\n' "$refused" >&2
    fi
    dc --profile egress-ops rm -sf egress-ops >/dev/null 2>&1 || true
    exit "$status"
}
trap finish EXIT
dc --profile egress-ops up -d --wait egress-ops
# Pulled by Docker itself, through the proxy: the images the builds start from (the builder would
# fetch them without the proxy, images.sh) and the images the stack runs without building (Traefik);
# at boot there is no proxy to pull them through
mapfile -t pulled < <(stack_base_images "$repo"; dc config --images | grep -v ':local$' || true)
for image in "${pulled[@]}"; do
    docker pull --quiet "$image"
done
services=("$@")
[ "${#services[@]}" -gt 0 ] || services=("${stack_images[@]}")
# The proxy for build steps (apk, apt, dotnet, pip, go): Docker passes these predefined build
# arguments to every RUN without an ARG line
dc build \
    --build-arg "HTTPS_PROXY=$proxy" --build-arg "HTTP_PROXY=$proxy" \
    --build-arg "https_proxy=$proxy" --build-arg "http_proxy=$proxy" \
    "${services[@]}"
