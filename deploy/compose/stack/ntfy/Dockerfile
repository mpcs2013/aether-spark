# The alerts page (docs/architecture/cutover.md, stage 2, decision 9): ntfy's own static binary from
# its release image, on the stack's pinned Alpine (zlib and OpenSSL fixed, as for forward-auth),
# because the server reads its TLS certificate only at start and needs a shell for
# deploy/compose/stack/cert-watch/cert-watch.sh, which restarts it after each renewal, and for
# start.sh, which writes its configuration into memory from the opened secrets. Not built from source
# (the owner's decision of 2026-12-22): ntfy's web page is built with npm, which the Spark's builds
# would have to fetch through the ops proxy; the release binary's Go findings are time-boxed
# exceptions instead (deploy/images/exceptions.json). Builds for amd64 and arm64.
FROM binwiederhier/ntfy:v2.38.4@sha256:921f9adcb8687d2e72904519b572f7dafdcba51fc37984d0df5466c88ec15559 AS upstream

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
# zlib fixed for CVE-2026-4738 (Critical, 2026-11-08), and OpenSSL 3.5.10-r0 (2026-12-01) for nine
# CVEs of the base's OpenSSL (issue #31, the owner's choice of 2026-12-06); drop once the base
# carries them. Floors, not exact versions (ADR-0005 amendment 5)
ARG ZLIB_FLOOR=1.4-r0
ARG OPENSSL_FLOOR=3.5.10-r0
# BusyBox, its /bin/sh and ssl_client at least 1.37.0-r35, as in forward-auth/Dockerfile (the
# owner's choice of 2026-12-26); drop it together with that file's
ARG BUSYBOX_FLOOR=1.37.0-r35
RUN apk add --no-cache "zlib>=${ZLIB_FLOOR}" "libssl3>=${OPENSSL_FLOOR}" "libcrypto3>=${OPENSSL_FLOOR}" \
        "busybox>=${BUSYBOX_FLOOR}" "busybox-binsh>=${BUSYBOX_FLOOR}" "ssl_client>=${BUSYBOX_FLOOR}"
COPY --from=upstream /usr/bin/ntfy /usr/local/bin/ntfy
COPY start.sh /usr/local/bin/ntfy-start.sh
RUN ntfy --help >/dev/null
