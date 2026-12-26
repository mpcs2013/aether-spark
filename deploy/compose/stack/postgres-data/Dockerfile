# postgres-data's image (docs/architecture/data-plane.md, decision 6): the research data's own
# server, built like postgres-auth's (the official Postgres image, Alpine variant, the same pin and
# package fixes) with the pgvector extension compiled in from its tagged source. The extension is
# built in now and created in the database only when the embeddings come (P5a). The start script,
# migrations and pg_hba.conf are mounted from this folder at run time, not copied in.
FROM postgres:18.7-alpine3.24@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71 AS build
ARG PGVECTOR_VERSION=0.8.7
ARG PGVECTOR_SHA256=cac0b10c360f05b2d521200105ba3697e773d4cd3731f5a915a7e37ebe0bea85
# OPTFLAGS="": no -march=native, so the image runs on any CPU of its architecture; with_llvm=no: no
# JIT bitcode, so no clang or llvm in the build
# The download is retried three times, 10, 20 and 30 s apart, as in deploy/backup/Dockerfile
RUN set -eu; \
    retry() { n=1; until "$@"; do [ "$n" -lt 4 ] || return 1; echo "retry $n of 3: $1" >&2; sleep $((n * 10)); n=$((n + 1)); done; }; \
    apk add --no-cache --virtual .build build-base wget; \
    retry wget -qO /tmp/pgvector.tar.gz "https://github.com/pgvector/pgvector/archive/refs/tags/v${PGVECTOR_VERSION}.tar.gz"; \
    echo "${PGVECTOR_SHA256}  /tmp/pgvector.tar.gz" | sha256sum -c -; \
    mkdir /src; \
    tar -xzf /tmp/pgvector.tar.gz -C /src --strip-components=1; \
    cd /src; \
    make OPTFLAGS="" with_llvm=no; \
    make OPTFLAGS="" with_llvm=no install DESTDIR=/out; \
    test -f /out/usr/local/lib/postgresql/vector.so

FROM postgres:18.7-alpine3.24@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71
# The same fix as postgres-auth/Dockerfile (OpenSSL 3.5.10-r0 since 2026-12-01); drop it together
# with that file's once the base image carries 3.5.10-r0 or newer
ARG OPENSSL_FLOOR=3.5.10-r0
# libxml2 fixed for CVE-2026-86144 (High), as in postgres-auth/Dockerfile (the owner's choice of
# 2026-11-21; 2.13.9-r5 since 2026-11-26, as there); drop it together with that file's
ARG LIBXML2_FLOOR=2.13.9-r5
# krb5-libs at least 1.22.4-r0, as in postgres-auth/Dockerfile (2026-12-19); change or drop it
# together with that file's
ARG KRB5_FLOOR=1.22.4-r0
# BusyBox, its /bin/sh and ssl_client at least 1.37.0-r35, as in postgres-auth/Dockerfile (the
# owner's choice of 2026-12-26); drop it together with that file's
ARG BUSYBOX_FLOOR=1.37.0-r35
# Floors, not exact versions (ADR-0005 amendment 5), as there
RUN apk add --no-cache "libssl3>=${OPENSSL_FLOOR}" "libcrypto3>=${OPENSSL_FLOOR}" "libxml2>=${LIBXML2_FLOOR}" \
    "krb5-libs>=${KRB5_FLOOR}" \
    "busybox>=${BUSYBOX_FLOOR}" "busybox-binsh>=${BUSYBOX_FLOOR}" "ssl_client>=${BUSYBOX_FLOOR}"
COPY --from=build /out/usr/local/ /usr/local/
