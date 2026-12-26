# ClickHouse's image (docs/architecture/data-plane.md, decision 6): the upstream image's Alpine
# variant of the 26.8 LTS line, pinned by its index digest (amd64 and arm64), with nothing changed
# but the packages below. Chosen by the scan of 2026-11-19: the Debian-based distroless variant
# carried five libc6 findings, three with no fix; this one only zlib's and OpenSSL's, fixed here.
# The start script, the server configuration and the migrations are mounted from this folder at
# run time, not copied in; the image's own configuration in /etc/clickhouse-server is not used.
FROM clickhouse/clickhouse-server:26.8.70.13-alpine@sha256:eb5313095bb9af225f896a1a58595fe7182f24e930706029e25b9facc92cb726

# zlib (CVE-2026-4738, Critical) and OpenSSL fixed in Alpine, not yet in the base image (scan of
# 2026-11-19; OpenSSL 3.5.10-r0 since 2026-12-01), as in postgres-auth/Dockerfile; drop them once
# the base carries them. Floors, not exact versions (ADR-0005 amendment 5)
ARG ZLIB_FLOOR=1.4-r0
ARG OPENSSL_FLOOR=3.5.10-r0
# BusyBox, its /bin/sh and ssl_client at least 1.37.0-r35, as in forward-auth/Dockerfile (the
# owner's choice of 2026-12-26); drop it once the base carries it
ARG BUSYBOX_FLOOR=1.37.0-r35
RUN apk add --no-cache "zlib>=${ZLIB_FLOOR}" "libssl3>=${OPENSSL_FLOOR}" "libcrypto3>=${OPENSSL_FLOOR}" \
        "busybox>=${BUSYBOX_FLOOR}" "busybox-binsh>=${BUSYBOX_FLOOR}" "ssl_client>=${BUSYBOX_FLOOR}"
