# Egress proxy image (docs/architecture/egress.md, WP3n.3): Squid built with OpenSSL, which the SNI
# check (ssl_bump peek) needs; Canonical's ubuntu/squid image is the GnuTLS build and cannot do it.
# Every input is pinned (ADR-0005): base images by digest, packages by a floor (amendment 5). Not by
# an Ubuntu snapshot date: snapshot.ubuntu.com does not serve ports.ubuntu.com, so arm64 (the Spark)
# could not use it.

# CA bundle only: the Ubuntu base has none, and apt must fetch over HTTPS (the ops proxy allows 443 only)
FROM mcr.microsoft.com/dotnet/runtime-deps:10.0-noble@sha256:29940fa004965aebb98cf9629ecc139be9115c9469601111ed0a7830cb61b3d0 AS ca

FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b

# Floors (ADR-0005 amendment 5): apt installs the newest build Ubuntu offers (the release,
# -updates or -security), and the build stops if one is below its floor. Until 2026-12-19 these
# were exact versions; the archive keeps only the newest build per pocket, so each Ubuntu security
# notice for squid or openssl broke this build until the pin was bumped. The floors are the
# releases from noble-security that fix the findings the scan found
ARG SQUID_FLOOR=6.14-0ubuntu0.24.04.5
ARG OPENSSL_FLOOR=3.0.13-0ubuntu3.18
# apt itself, fixed for CVE-2026-109518; the base image still ships 2.8.3 (2026-11-06)
ARG APT_FLOOR=2.8.4ubuntu0.1
# glibc, fixed for CVE-2026-136270 (2026-12-08); the base image still ships 2.39-0ubuntu8.9
ARG LIBC_FLOOR=2.39-0ubuntu8.13
# shadow's login and passwd, fixed for CVE-2026-150246 (noble-security; the owner's cooldown exception
# of 2026-12-18); the base still ships 1:4.13+dfsg1-4ubuntu3.2
ARG SHADOW_FLOOR=1:4.13+dfsg1-4ubuntu3.4

COPY --from=ca /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt

# apt-get has no "at least", so each "name>=floor" is installed by name, then dpkg checks the
# installed release against its floor (tools/pin_check.py reads the same quoted items)
RUN set -eu; \
    sed -i 's|http://|https://|g' /etc/apt/sources.list.d/ubuntu.sources; \
    apt-get update -qq; \
    set -- \
        "squid-openssl>=${SQUID_FLOOR}" "squid-common>=${SQUID_FLOOR}" "openssl>=${OPENSSL_FLOOR}" \
        "apt>=${APT_FLOOR}" "libapt-pkg6.0t64>=${APT_FLOOR}" \
        "libc6>=${LIBC_FLOOR}" "libc-bin>=${LIBC_FLOOR}" \
        "login>=${SHADOW_FLOOR}" "passwd>=${SHADOW_FLOOR}"; \
    names=; for floor in "$@"; do names="$names ${floor%%>=*}"; done; \
    apt-get install -y -qq --no-install-recommends $names; \
    for floor in "$@"; do \
        name="${floor%%>=*}"; want="${floor#*>=}"; have="$(dpkg-query -W -f='${Version}' "$name")"; \
        dpkg --compare-versions "$have" ge "$want" || { echo "$name $have is below its floor $want" >&2; exit 1; }; \
        echo "floor ok: $name $have (at least $want)"; \
    done; \
    rm -rf /var/lib/apt/lists/* /etc/squid/squid.conf; \
    squid -v | grep -q -- '--with-openssl'

COPY entrypoint.sh /usr/local/bin/egress-proxy
# A default only: Compose mounts the checkout's copy over it (compose.yaml), so a proxy's shared
# rules always come from the same checkout as its own file, also in an image older than it
COPY squid-common.conf /etc/squid/common.conf

USER proxy
ENTRYPOINT ["/usr/local/bin/egress-proxy"]
