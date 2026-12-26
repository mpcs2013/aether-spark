# The pipeline worker's image (docs/architecture/data-plane.md, section 4), built from the repository
# root. Python's Alpine image (the owner's choice of 2026-11-21), the one the stack tests already pin
# (tests/egress/compose.layer3.yaml; tests/python/test_aspire_run.py keeps the AppHost on it too).
# Third-party packages only as prebuilt wheels with the hashes of uv.lock (requirements.txt, kept
# equal to the lock by tests/python/test_pipeline_requirements.py); the two workspace packages are
# plain Python, copied in, with no build step.
FROM python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89 AS deps
COPY src/python/aetherspark-pipeline/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore \
        --require-hashes --only-binary=:all: --no-deps --target /deps -r /tmp/requirements.txt

FROM python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89
# The same OpenSSL fix as postgres-auth's (3.5.10-r0 since 2026-12-01); drop it together with that
# file's once the base carries 3.5.10-r0 or newer. And the base's krb5-libs
# (nine High findings) and zlib (CVE-2026-4738, Critical) raised to Alpine's fixed releases, as
# postgres-auth's base and step-ca carry them (the scan of 2026-11-21); drop each once the base
# carries it. krb5-libs 1.22.4-r0 since 2026-12-15: Alpine replaced 1.22.3-r0 with it that day and
# keeps only the newest build, so the old pin could no longer be installed (the owner's cooldown
# exception of 2026-12-15). At least 1.22.4-r0 since 2026-12-19: x86_64 then had only 1.22.5-r0
# and aarch64 only 1.22.4-r0, as in postgres-auth/Dockerfile
ARG OPENSSL_FLOOR=3.5.10-r0
ARG KRB5_FLOOR=1.22.4-r0
ARG ZLIB_FLOOR=1.4-r0
# psycopg's libpq from Alpine, linked to the OpenSSL above, so the database TLS is scanned and
# pinned like the rest (psycopg-binary bundles its own libpq and an older OpenSSL; the owner's
# choice of 2026-11-21); the release of the data Postgres itself
ARG LIBPQ_FLOOR=18.7-r0
# BusyBox, its /bin/sh and ssl_client at least 1.37.0-r35 (2026-12-17), as in the stack's other
# images (compose/stack/postgres-auth/Dockerfile), and sqlite-libs at least 3.54.1-r1 (2026-12-16),
# which fixes CVE-2026-119373, -119374 and -119379 of the base's 3.53.4-r0; the owner's choice of
# 2026-12-26 (issue #31), both on both architectures. Drop each once the base carries it
ARG BUSYBOX_FLOOR=1.37.0-r35
ARG SQLITE_FLOOR=3.54.1-r1
# Floors, not exact versions (ADR-0005 amendment 5): Alpine's newest build at or above each
RUN apk add --no-cache "libssl3>=${OPENSSL_FLOOR}" "libcrypto3>=${OPENSSL_FLOOR}" \
        "krb5-libs>=${KRB5_FLOOR}" "zlib>=${ZLIB_FLOOR}" "libpq>=${LIBPQ_FLOOR}" \
        "busybox>=${BUSYBOX_FLOOR}" "busybox-binsh>=${BUSYBOX_FLOOR}" "ssl_client>=${BUSYBOX_FLOOR}" \
        "sqlite-libs>=${SQLITE_FLOOR}" \
    # The worker never installs anything: no pip in the running image
    && python -m pip uninstall --yes --root-user-action=ignore pip \
    && rm -rf /root/.cache
COPY --from=deps /deps/ /usr/local/lib/python3.12/site-packages/
COPY src/python/aetherspark-common/src/aetherspark_common/ /usr/local/lib/python3.12/site-packages/aetherspark_common/
COPY src/python/aetherspark-pipeline/src/aetherspark_pipeline/ /usr/local/lib/python3.12/site-packages/aetherspark_pipeline/
# -I: no PYTHON* variables, no user site, no current folder on the path. So -B and -u say what the
# variables cannot: no bytecode written at run time (the root filesystem is read-only), and output
# unbuffered for the log (with PYTHONUNBUFFERED alone, -I left the worker's log in a buffer)
ENTRYPOINT ["python", "-I", "-B", "-u", "-m", "aetherspark_pipeline"]
