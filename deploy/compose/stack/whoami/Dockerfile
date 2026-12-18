# Gate G3's test page (docs/architecture/compose-base.md, "Gate G3's test relying party"): Traefik's
# whoami, which echoes the request, so it shows the user forward-auth signed in. Built here from its
# tagged source with a current Go, as step-ca is: the release image (v1.12.0, the latest, 2026-07-30)
# carries Go 1.26.5 and old modules with 1 Critical and 16 High fixed findings (scan of 2026-11-09).
# The static binary goes onto the stack's pinned Alpine (zlib fixed) because it reads its TLS
# certificate only at start, and deploy/compose/stack/cert-watch/cert-watch.sh, which restarts it
# after each renewal, needs a shell. Builds for amd64 and arm64.
FROM golang:1.27.5-alpine3.24@sha256:73ccbb50bd7aee45389a12248d61e76f144a841429551fd6208201b535b09868 AS build
ARG WHOAMI_VERSION=1.12.0
ARG WHOAMI_SHA256=ed07fcf7005cef51d74e42bc34bfec9e76965fe1efb972d6d28e8ce84ed11e8c
# Modules with fixed advisories, raised to the scan's fix versions, only upwards; the build fails if
# one stays below its target
ARG RAISE="golang.org/x/net@v0.64.0 google.golang.org/grpc@v1.83.2"
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
# The source archive, fetched and checked by BuildKit itself: on the Spark builds reach out only
# through the ops proxy, which takes tunnels only, and BusyBox's wget sends a plain GET to a proxy
# (cutover.md, 2026-12-04)
ADD --checksum=sha256:${WHOAMI_SHA256} https://github.com/traefik/whoami/archive/refs/tags/v${WHOAMI_VERSION}.tar.gz /tmp/src.tar.gz
# Downloads are retried three times, 10, 20 and 30 s apart, as in deploy/backup/Dockerfile
RUN set -eu; \
    retry() { n=1; until "$@"; do [ "$n" -lt 4 ] || return 1; echo "retry $n of 3: $1" >&2; sleep $((n * 10)); n=$((n + 1)); done; }; \
    at_least() { [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" = "$1" ]; }; \
    mkdir /src && tar -xzf /tmp/src.tar.gz -C /src --strip-components=1; \
    cd /src; \
    retry go mod download; \
    for m in $RAISE; do \
        cur="$(go list -m -f '{{.Version}}' "${m%@*}")"; \
        at_least "$cur" "${m#*@}" || retry go get "$m"; \
    done; \
    for m in $RAISE; do \
        cur="$(go list -m -f '{{.Version}}' "${m%@*}")"; \
        at_least "$cur" "${m#*@}" || { echo "${m%@*} is $cur, below ${m#*@}" >&2; exit 1; }; \
    done; \
    retry go mod download; \
    GOFLAGS=-mod=mod go build -trimpath -ldflags "-s -w" -o /out/whoami .; \
    /out/whoami --help 2>&1 | head -1

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
# zlib fixed for CVE-2026-4738 (Critical, 2026-11-08), and OpenSSL 3.5.10-r0 (2026-12-01) for nine
# CVEs of the base's OpenSSL (issue #31, the owner's choice of 2026-12-06); drop once the base
# carries them
ARG ZLIB_VERSION=1.4-r0
ARG OPENSSL_VERSION=3.5.10-r0
# busybox, busybox-binsh and ssl_client 1.37.0-r35 for CVE-2026-124747 and CVE-2026-38753/-38754/
# -38755 (High; Alpine, 2026-12-17; the owner's cooldown exception of 2026-12-18); drop once the
# base carries it
ARG BUSYBOX_VERSION=1.37.0-r35
RUN apk add --no-cache "zlib=${ZLIB_VERSION}" "libssl3=${OPENSSL_VERSION}" "libcrypto3=${OPENSSL_VERSION}" \
    "busybox=${BUSYBOX_VERSION}" "busybox-binsh=${BUSYBOX_VERSION}" "ssl_client=${BUSYBOX_VERSION}"
COPY --from=build /out/whoami /usr/local/bin/whoami
