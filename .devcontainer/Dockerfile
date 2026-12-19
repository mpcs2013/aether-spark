# Dev container: Ubuntu 24.04, the DGX OS userland, with the repo's pinned toolchain (WP2.4).
# Every input is pinned by digest or checksum (ADR-0005); builds for amd64 and arm64.

FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

# gitleaks from its tagged source, built with a current Go: the release image and binaries carry an
# old Alpine and Go 1.24's standard library, with fixed High/Critical findings (#31). The source
# archive is checked by SHA-256, its modules by go.sum. CI's gitleaks job runs this same binary
# (target gitleaks-bin), so the pre-commit hook, the container and CI share one version.
FROM golang:1.27.5-alpine3.24@sha256:73ccbb50bd7aee45389a12248d61e76f144a841429551fd6208201b535b09868 AS gitleaks-build
ARG GITLEAKS_VERSION=8.30.1
ARG GITLEAKS_SHA256=e90fb266d75837e75894c778bf594ab8e2787f12dce5a62651f21b893eaf9abb
# Downloads are retried three times, 10, 20 and 30 s apart, as in deploy/backup/Dockerfile
RUN set -eu; \
    retry() { n=1; until "$@"; do [ "$n" -lt 4 ] || return 1; echo "retry $n of 3: $1" >&2; sleep $((n * 10)); n=$((n + 1)); done; }; \
    retry wget -qO /tmp/gitleaks.tar.gz "https://github.com/gitleaks/gitleaks/archive/refs/tags/v${GITLEAKS_VERSION}.tar.gz"; \
    echo "${GITLEAKS_SHA256}  /tmp/gitleaks.tar.gz" | sha256sum -c -; \
    mkdir /src; \
    tar -xzf /tmp/gitleaks.tar.gz -C /src --strip-components=1; \
    cd /src; \
    # v8.30.1 pins modules with fixed advisories: x/text v0.22.0 (GO-2026-5970, fixed in v0.39.0),
    # brotli (GO-2026-6888, fixed in v1.2.7), compress v1.17.11 (GO-2026-6865, fixed in v1.20.2);
    # raised here, each checked against sum.golang.org
    retry env GOTOOLCHAIN=local go get golang.org/x/text@v0.39.0 github.com/andybalholm/brotli@v1.2.7 \
        github.com/klauspost/compress@v1.20.2; \
    retry env GOTOOLCHAIN=local go mod download; \
    CGO_ENABLED=0 GOTOOLCHAIN=local GOFLAGS=-mod=readonly go build -trimpath \
        -ldflags "-s -w -X=github.com/zricethezav/gitleaks/v8/version.Version=${GITLEAKS_VERSION}" \
        -o /gitleaks .; \
    test "$(/gitleaks version)" = "${GITLEAKS_VERSION}"

FROM scratch AS gitleaks-bin
COPY --from=gitleaks-build /gitleaks /gitleaks

# .NET SDK on Ubuntu 24.04 (noble); global.json names the minimum (latestFeature roll-forward)
FROM mcr.microsoft.com/dotnet/sdk:10.0.405-noble@sha256:aff8e56307cc2389d1b07d60a2d9512402361d445be6e24630e1edf89ae50bcd

ARG TARGETARCH
# Ubuntu's packages by a floor (ADR-0005 amendment 5), checked as in deploy/compose/egress/Dockerfile.
# apt itself, fixed for CVE-2026-109518; the base image still ships 2.8.3 (2026-11-06)
ARG APT_FLOOR=2.8.4ubuntu0.1
# glibc, fixed for CVE-2026-136270 (noble-security, 2026-12-08); the base was built hours before it
ARG LIBC_FLOOR=2.39-0ubuntu8.13
# shadow's login and passwd, fixed for CVE-2026-150246 (noble-security; the owner's cooldown exception
# of 2026-12-18); the base still ships 1:4.13+dfsg1-4ubuntu3.2
ARG SHADOW_FLOOR=1:4.13+dfsg1-4ubuntu3.4
ARG JUST_VERSION=1.59.0
ARG JUST_SHA256_AMD64=409044617b6f06517c1035e55ca38c8c856ff8b650e41bc2aa1ef82d5903a23e
ARG JUST_SHA256_ARM64=23871b1702bfd550fb5f901778fd4290ecf2ee034a45a889fbe96d89b188086d

RUN set -eu; \
    apt-get update -qq; \
    set -- "apt>=${APT_FLOOR}" "libapt-pkg6.0t64>=${APT_FLOOR}" \
        "libc6>=${LIBC_FLOOR}" "libc-bin>=${LIBC_FLOOR}" \
        "login>=${SHADOW_FLOOR}" "passwd>=${SHADOW_FLOOR}"; \
    names=; for floor in "$@"; do names="$names ${floor%%>=*}"; done; \
    apt-get install -y -qq --no-install-recommends $names; \
    for floor in "$@"; do \
        name="${floor%%>=*}"; want="${floor#*>=}"; have="$(dpkg-query -W -f='${Version}' "$name")"; \
        dpkg --compare-versions "$have" ge "$want" || { echo "$name $have is below its floor $want" >&2; exit 1; }; \
        echo "floor ok: $name $have (at least $want)"; \
    done; \
    rm -rf /var/lib/apt/lists/*; \
    case "${TARGETARCH}" in \
        amd64) triple=x86_64-unknown-linux-musl; sum="${JUST_SHA256_AMD64}" ;; \
        arm64) triple=aarch64-unknown-linux-musl; sum="${JUST_SHA256_ARM64}" ;; \
        *) echo "unsupported architecture ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    archive="just-${JUST_VERSION}-${triple}.tar.gz"; \
    curl -fsSL --retry 3 --retry-delay 10 --retry-all-errors -o "/tmp/${archive}" "https://github.com/casey/just/releases/download/${JUST_VERSION}/${archive}"; \
    echo "${sum}  /tmp/${archive}" | sha256sum -c -; \
    tar -xzf "/tmp/${archive}" -C /usr/local/bin just; \
    rm "/tmp/${archive}"

COPY --from=uv /uv /uvx /usr/local/bin/
COPY --from=gitleaks-bin /gitleaks /usr/local/bin/gitleaks

# The workspace's .venv and bin/obj belong to the host OS; the container keeps its own
ENV UV_PROJECT_ENVIRONMENT=/home/app/.venv \
    AETHERSPARK_ARTIFACTS=/home/app/artifacts \
    UV_LINK_MODE=copy \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1

USER app
