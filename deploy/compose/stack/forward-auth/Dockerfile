# forward-auth (docs/architecture/compose-base.md, "Gate G3's test relying party"): oauth2-proxy's
# own static binary on the stack's pinned Alpine (zlib fixed, as for step-ca), because the server
# reads its TLS certificate only at start and needs a shell for deploy/compose/stack/cert-watch/
# cert-watch.sh, which restarts it after each renewal. The official image is distroless (no shell).
FROM quay.io/oauth2-proxy/oauth2-proxy:v7.15.6@sha256:c3415e8660af553f5e18f5d90db050614c02493c0ac6260ac59442f6d9b12048 AS upstream

FROM alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e
# zlib fixed for CVE-2026-4738 (Critical, 2026-11-08), and OpenSSL 3.5.10-r0 (2026-12-01) for nine
# CVEs of the base's OpenSSL (issue #31, the owner's choice of 2026-12-06); drop once the base
# carries them. Floors, not exact versions (ADR-0005 amendment 5)
ARG ZLIB_FLOOR=1.4-r0
ARG OPENSSL_FLOOR=3.5.10-r0
# BusyBox, its /bin/sh and ssl_client at least Alpine's 1.37.0-r35 (2026-12-17), which fixes the
# base's r31 findings (CVE-2026-38753, -38754, -38755, -124747, -140044; issue #31, the owner's
# choice of 2026-12-26), on both architectures; drop once the base carries it
ARG BUSYBOX_FLOOR=1.37.0-r35
RUN apk add --no-cache "zlib>=${ZLIB_FLOOR}" "libssl3>=${OPENSSL_FLOOR}" "libcrypto3>=${OPENSSL_FLOOR}" \
        "busybox>=${BUSYBOX_FLOOR}" "busybox-binsh>=${BUSYBOX_FLOOR}" "ssl_client>=${BUSYBOX_FLOOR}"
COPY --from=upstream /bin/oauth2-proxy /usr/local/bin/oauth2-proxy
