#!/usr/bin/env bash
# The stack's images, built on the Spark in an owner session (docs/architecture/cutover.md, PR 4a;
# egress.md, "Builds and image pulls"; roadmap WP6.4). The Spark's default bridge has no way out, so
# the builds run in a buildx builder on egress-ops, whose only way out is the ops proxy, and RUN
# steps get the proxy too. Run as root from the release checkout, with the ops proxy up (the
# runbook docs/runbooks/cutover.md says how). On the desktop `just up` builds them itself.
#
#   build.sh [SERVICE...]    default: every image the stack builds (images.sh)
#
# No image needs Ostium's package feed today (only the desktop's AppHost restores Ostium.*), so no
# token is passed. Exit codes: 0 built, 2 the ops proxy's network is missing, else the build's own.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd -P)"
# shellcheck source=deploy/compose/stack/images.sh
. "$repo/deploy/compose/stack/images.sh"
mapfile -t overlay < <(stack_overlay "$repo")
proxy="http://${AS_OPS_PROXY:-172.30.20.2:3128}"
network=aetherspark-egress_egress-ops
builder=aetherspark-ops

if ! docker network inspect "$network" >/dev/null 2>&1; then
    echo "build: the ops proxy's network $network is not there: start the ops proxy first" \
        "(docs/runbooks/cutover.md)" >&2
    exit 2
fi
# The builder lives on egress-ops only; made once, kept between sessions
if ! docker buildx inspect "$builder" >/dev/null 2>&1; then
    docker buildx create --name "$builder" --driver docker-container \
        --driver-opt "network=$network" \
        --driver-opt "env.HTTPS_PROXY=$proxy" --driver-opt "env.HTTP_PROXY=$proxy" >/dev/null
fi
services=("$@")
[ "${#services[@]}" -gt 0 ] || services=("${stack_images[@]}")
# The proxy for RUN steps (apk, apt, dotnet, pip): Docker passes these predefined build arguments
# to every RUN without an ARG line
docker compose -f "$repo/deploy/compose/stack/compose.yaml" "${overlay[@]}" build \
    --builder "$builder" \
    --build-arg "HTTPS_PROXY=$proxy" --build-arg "HTTP_PROXY=$proxy" \
    --build-arg "https_proxy=$proxy" --build-arg "http_proxy=$proxy" \
    "${services[@]}"
