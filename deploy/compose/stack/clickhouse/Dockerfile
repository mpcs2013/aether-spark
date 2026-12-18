# ClickHouse's image (docs/architecture/data-plane.md, decision 6): the upstream image's Alpine
# variant of the 26.8 LTS line, pinned by its index digest (amd64 and arm64), with nothing changed
# but the packages below. Chosen by the scan of 2026-11-19: the Debian-based distroless variant
# carried five libc6 findings, three with no fix; this one only zlib's and OpenSSL's, fixed here.
# The start script, the server configuration and the migrations are mounted from this folder at
# run time, not copied in; the image's own configuration in /etc/clickhouse-server is not used.
FROM clickhouse/clickhouse-server:26.8.51.4-alpine@sha256:cd0a3a1ada19ccf1b85d9d56d823dee5b7086583bb6a5801489caef8f4a47893

# zlib (CVE-2026-4738, Critical) and OpenSSL fixed in Alpine, not yet in the base image (scan of
# 2026-11-19; OpenSSL 3.5.10-r0 since 2026-12-01), as in postgres-auth/Dockerfile; drop them once
# the base carries them
ARG ZLIB_VERSION=1.4-r0
ARG OPENSSL_VERSION=3.5.10-r0
# busybox, busybox-binsh and ssl_client 1.37.0-r35 for CVE-2026-124747 and CVE-2026-38753/-38754/
# -38755 (High; Alpine, 2026-12-17; the owner's cooldown exception of 2026-12-18); drop once the
# base carries it
ARG BUSYBOX_VERSION=1.37.0-r35
RUN apk add --no-cache "zlib=${ZLIB_VERSION}" "libssl3=${OPENSSL_VERSION}" "libcrypto3=${OPENSSL_VERSION}" \
    "busybox=${BUSYBOX_VERSION}" "busybox-binsh=${BUSYBOX_VERSION}" "ssl_client=${BUSYBOX_VERSION}"
