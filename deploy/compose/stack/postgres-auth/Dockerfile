# postgres-auth's image (docs/architecture/compose-base.md, "postgres-auth"): the official Postgres
# image, Alpine variant, with nothing changed but OpenSSL. The Debian variant carried 30 High and
# Critical advisories at the scan of 2026-11-08, most marked "won't fix"; this one only zlib's.
# The start script and pg_hba.conf are mounted from this folder at run time, not copied in.
# 18.7 (2026-11-18) fixes 38 High findings in 18.6 and carries zlib 1.4-r0, krb5-libs 1.22.3-r0
# and libxslt 1.1.43-r4 itself, so their pins are gone.
FROM postgres:18.7-alpine3.24@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71

# OpenSSL fixed in Alpine, not yet in the base image: 3.5.9-r1 since the scan of 2026-11-19, and
# 3.5.10-r0 since 2026-12-01 (the owner's choice), which fixes the five later High findings
# (CVE-2026-84786, -107493, -107494, -121482, -124709). Alpine keeps only the newest build, so
# 3.5.9-r1 could no longer be installed. Drop this once the base carries 3.5.10-r0 or newer
ARG OPENSSL_FLOOR=3.5.10-r0
# libxml2 fixed for CVE-2026-86144 (High) in Alpine, not yet in the base image (scan of
# 2026-11-21, the owner's choice that day). Raised to 2.13.9-r5 on 2026-11-26 (the owner's choice):
# Alpine keeps only the newest build, and r4 and r5 added only security fixes, so r3 could no
# longer be installed. Drop this once the base carries 2.13.9-r5 or newer
ARG LIBXML2_FLOOR=2.13.9-r5
# krb5-libs at least 1.22.4-r0, as in the pipeline image (the base ships 1.22.3-r0 with High
# findings that 1.22.4-r0 fixes), since 2026-12-19: Alpine's x86_64 mirror then had only 1.22.5-r0
# and aarch64 only 1.22.4-r0. Drop it once the base carries a fixed one
ARG KRB5_FLOOR=1.22.4-r0
# BusyBox, its /bin/sh and ssl_client at least 1.37.0-r35 (2026-12-17), which fixes the base's r31
# findings (CVE-2026-38753, -38754, -38755, -124747, -140044; issue #31, the owner's choice of
# 2026-12-26), on both architectures; drop it once the base carries it
ARG BUSYBOX_FLOOR=1.37.0-r35
# All are floors, not exact versions (ADR-0005 amendment 5): apk installs Alpine's newest build at
# or above each, so a newer build no longer breaks this image
RUN apk add --no-cache "libssl3>=${OPENSSL_FLOOR}" "libcrypto3>=${OPENSSL_FLOOR}" "libxml2>=${LIBXML2_FLOOR}" \
    "krb5-libs>=${KRB5_FLOOR}" \
    "busybox>=${BUSYBOX_FLOOR}" "busybox-binsh>=${BUSYBOX_FLOOR}" "ssl_client>=${BUSYBOX_FLOOR}"
