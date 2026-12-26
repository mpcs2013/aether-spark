# The backup job's restic (docs/architecture/backup-job.md). Built here from its tagged source with a
# current Go, as whoami and step-ca are: the release image (restic/restic 0.19.1, the latest) carries
# Go 1.26 and old Alpine libraries with 10 Critical and 60 High fixed findings (scan of 2026-11-11).
# The static binary goes onto the stack's pinned Alpine (zlib fixed), whose busybox gives the job its
# shell, `cp`, `sed` and `nc`. Builds for amd64 and arm64.
FROM golang:1.27.5-alpine3.24@sha256:73ccbb50bd7aee45389a12248d61e76f144a841429551fd6208201b535b09868 AS build
ARG RESTIC_VERSION=0.19.1
ARG RESTIC_SHA256=bb9b1a19040744d26d8a79be029d4e6b189c45ccc9d8831d7fe367d3c33df725
# Modules with fixed advisories, raised to the scan's fix versions, only upwards; the build fails if
# one stays below its target
ARG RAISE="golang.org/x/net@v0.64.0 golang.org/x/text@v0.39.0 github.com/klauspost/compress@v1.20.2 google.golang.org/grpc@v1.83.2 github.com/go-jose/go-jose/v4@v4.1.6"
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
# The source archive, fetched and checked by BuildKit itself: on the Spark builds reach out only
# through the ops proxy, which takes tunnels only, and BusyBox's wget sends a plain GET to a proxy
# (cutover.md, 2026-12-04)
ADD --checksum=sha256:${RESTIC_SHA256} https://github.com/restic/restic/archive/refs/tags/v${RESTIC_VERSION}.tar.gz /tmp/src.tar.gz
# Module downloads are retried three times, 10, 20 and 30 s apart: GitHub's archive and the Go
# module proxy have each failed a CI build once (2026-11-20, 2026-11-24). The build itself is not
# retried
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
    GOFLAGS=-mod=mod go build -trimpath -ldflags "-s -w -X main.version=$RESTIC_VERSION" -o /out/restic ./cmd/restic; \
    /out/restic version

FROM alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e
# zlib fixed for CVE-2026-4738 (Critical, 2026-11-08), and OpenSSL 3.5.10-r0 (2026-12-01) for nine
# CVEs of the base's OpenSSL (issue #31, the owner's choice of 2026-12-06); drop once the base
# carries them. Floors, not exact versions (ADR-0005 amendment 5). OpenSSL's own tool, from the same
# floor, reads the end date of the certificate the NAS serves at each run (cutover.md, stage 2,
# decisions 6 and 10; the owner's choice of 2026-12-23)
ARG ZLIB_FLOOR=1.4-r0
ARG OPENSSL_FLOOR=3.5.10-r0
# BusyBox, its /bin/sh and ssl_client at least 1.37.0-r35, as in the stack's images
# (compose/stack/forward-auth/Dockerfile; the owner's choice of 2026-12-26); drop once the base
# carries it
ARG BUSYBOX_FLOOR=1.37.0-r35
RUN apk add --no-cache "zlib>=${ZLIB_FLOOR}" "libssl3>=${OPENSSL_FLOOR}" "libcrypto3>=${OPENSSL_FLOOR}" \
        "openssl>=${OPENSSL_FLOOR}" \
        "busybox>=${BUSYBOX_FLOOR}" "busybox-binsh>=${BUSYBOX_FLOOR}" "ssl_client>=${BUSYBOX_FLOOR}" \
    && openssl version
COPY --from=build /out/restic /usr/bin/restic
ENTRYPOINT ["/usr/bin/restic"]
