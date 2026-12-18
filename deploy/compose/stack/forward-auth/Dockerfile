# forward-auth (docs/architecture/compose-base.md, "Gate G3's test relying party"): oauth2-proxy's
# own static binary on the stack's pinned Alpine (zlib fixed, as for step-ca), because the server
# reads its TLS certificate only at start and needs a shell for deploy/compose/stack/cert-watch/
# cert-watch.sh, which restarts it after each renewal. The official image is distroless (no shell).
FROM quay.io/oauth2-proxy/oauth2-proxy:v7.15.6@sha256:c3415e8660af553f5e18f5d90db050614c02493c0ac6260ac59442f6d9b12048 AS upstream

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
COPY --from=upstream /bin/oauth2-proxy /usr/local/bin/oauth2-proxy
