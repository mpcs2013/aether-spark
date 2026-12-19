# Egress proxy image (docs/architecture/egress.md, WP3n.3): Squid built with OpenSSL, which the SNI
# check (ssl_bump peek) needs; Canonical's ubuntu/squid image is the GnuTLS build and cannot do it.
# Every input is pinned (ADR-0005): base images by digest, packages by exact version. Not by an
# Ubuntu snapshot date: snapshot.ubuntu.com does not serve ports.ubuntu.com, so arm64 (the Spark)
# could not use it.

# CA bundle only: the Ubuntu base has none, and apt must fetch over HTTPS (the ops proxy allows 443 only)
FROM mcr.microsoft.com/dotnet/runtime-deps:10.0-noble@sha256:77715ec065db6f182bcccc57fe46b35d526b81d31c0bb0ff951ade2d2adcd414 AS ca

FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b

# Versions from noble-security, the same on amd64 and arm64. The archive keeps only the newest
# version of a package per pocket, so a new Ubuntu security notice for squid or openssl makes this
# build fail until the pin is bumped: deliberate, the notice is the trigger for the bump.
ARG SQUID_VERSION=6.14-0ubuntu0.24.04.5
ARG OPENSSL_VERSION=3.0.13-0ubuntu3.18
# apt itself, fixed for CVE-2026-109518; the base image still ships 2.8.3 (2026-11-06)
ARG APT_VERSION=2.8.4ubuntu0.1
# glibc, fixed for CVE-2026-136270 (2026-12-08); the base image still ships 2.39-0ubuntu8.9
ARG LIBC_VERSION=2.39-0ubuntu8.13
# shadow's login and passwd, fixed for CVE-2026-150246 (noble-security; the owner's cooldown exception
# of 2026-12-18); the base still ships 1:4.13+dfsg1-4ubuntu3.2
ARG SHADOW_VERSION=1:4.13+dfsg1-4ubuntu3.4

COPY --from=ca /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt

RUN set -eu; \
    sed -i 's|http://|https://|g' /etc/apt/sources.list.d/ubuntu.sources; \
    apt-get update -qq; \
    apt-get install -y -qq --no-install-recommends \
        "squid-openssl=${SQUID_VERSION}" "squid-common=${SQUID_VERSION}" "openssl=${OPENSSL_VERSION}" \
        "apt=${APT_VERSION}" "libapt-pkg6.0t64=${APT_VERSION}" \
        "libc6=${LIBC_VERSION}" "libc-bin=${LIBC_VERSION}" \
        "login=${SHADOW_VERSION}" "passwd=${SHADOW_VERSION}"; \
    rm -rf /var/lib/apt/lists/* /etc/squid/squid.conf; \
    squid -v | grep -q -- '--with-openssl'

COPY entrypoint.sh /usr/local/bin/egress-proxy
COPY squid-common.conf /etc/squid/common.conf

USER proxy
ENTRYPOINT ["/usr/local/bin/egress-proxy"]
