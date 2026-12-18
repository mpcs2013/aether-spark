# A stand-in for the NAS's backup server, for the stack test only (tests/stack/run.sh and
# layer3.sh; docs/architecture/backup-job.md, "CI's stand-in"): rest-server, as the home
# infrastructure runs it. Built here from its tagged source with a current Go: the release image
# (restic/rest-server 0.14.0, the latest) carries Go 1.24 and old Alpine libraries with 24 Critical
# and 141 High fixed findings (scan of 2026-11-11). bcrypt-login (bcrypt-login.go, built in the same
# module) makes the test's login line, so the image needs no apache2-utils: an exact pin of an Alpine
# package breaks as soon as Alpine replaces it (2026-11-12). Builds for amd64 and arm64.
FROM golang:1.27.5-alpine3.24@sha256:73ccbb50bd7aee45389a12248d61e76f144a841429551fd6208201b535b09868 AS build
ARG REST_SERVER_VERSION=0.14.0
ARG REST_SERVER_SHA256=8b3f91d561819ba9bce454505958fcca6d61ecd12e10086954ebfc92ba163ba4
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
COPY bcrypt-login.go /tmp/bcrypt-login.go
# Downloads are retried three times, 10, 20 and 30 s apart, as in deploy/backup/Dockerfile (this
# download failed CI once, 2026-11-24)
RUN set -eu; \
    retry() { n=1; until "$@"; do [ "$n" -lt 4 ] || return 1; echo "retry $n of 3: $1" >&2; sleep $((n * 10)); n=$((n + 1)); done; }; \
    retry wget -qO /tmp/src.tar.gz "https://github.com/restic/rest-server/archive/refs/tags/v$REST_SERVER_VERSION.tar.gz"; \
    echo "$REST_SERVER_SHA256  /tmp/src.tar.gz" | sha256sum -c -; \
    mkdir /src && tar -xzf /tmp/src.tar.gz -C /src --strip-components=1; \
    cd /src; \
    mkdir -p cmd/bcrypt-login && cp /tmp/bcrypt-login.go cmd/bcrypt-login/main.go; \
    retry go mod download; \
    GOFLAGS=-mod=mod go build -trimpath -ldflags "-s -w" -o /out/rest-server ./cmd/rest-server; \
    GOFLAGS=-mod=mod go build -trimpath -ldflags "-s -w" -o /out/bcrypt-login ./cmd/bcrypt-login; \
    /out/rest-server --version

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
# zlib for CVE-2026-4738 and OpenSSL 3.5.10-r0 for nine CVEs of the base's (issue #31), as in the
# stack's images; drop once the base carries them
ARG ZLIB_VERSION=1.4-r0
ARG OPENSSL_VERSION=3.5.10-r0
# busybox, busybox-binsh and ssl_client 1.37.0-r35 for CVE-2026-124747 and CVE-2026-38753/-38754/
# -38755 (High; Alpine, 2026-12-17; the owner's cooldown exception of 2026-12-18), as in the
# stack's images; drop once the base carries it
ARG BUSYBOX_VERSION=1.37.0-r35
RUN apk add --no-cache "zlib=${ZLIB_VERSION}" "libssl3=${OPENSSL_VERSION}" "libcrypto3=${OPENSSL_VERSION}" \
    "busybox=${BUSYBOX_VERSION}" "busybox-binsh=${BUSYBOX_VERSION}" "ssl_client=${BUSYBOX_VERSION}"
COPY --from=build /out/rest-server /out/bcrypt-login /usr/bin/
ENTRYPOINT ["/usr/bin/rest-server"]
