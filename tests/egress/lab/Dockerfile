# Lab for the Spark host rules (tests/egress/host-lab.sh): Ubuntu 24.04, DGX OS 7's base, with the
# tools the tests use. Pinned like the proxy image (ADR-0005): the base by digest, packages by exact
# version; a newer Ubuntu update makes the build fail until the pin is bumped. Runs privileged, with
# no network of its own: it builds a small LAN out of network namespaces inside itself.
FROM ubuntu:24.04@sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852

ARG IPTABLES_VERSION=1.8.10-3ubuntu2
ARG IPROUTE2_VERSION=6.1.0-1ubuntu6.4
ARG PYTHON3_VERSION=3.12.3-0ubuntu2.1
ARG SOCAT_VERSION=1.8.0.0-4ubuntu0.1
# For one test only: deleting the tables (`nft flush ruleset`), the case the rules cannot survive.
# .2 (noble-updates 2026-12-03, a bug fix, LP #2175626, no CVE) replaced .1 the same day; taken
# before the 7-day cooldown, as .1 can no longer be installed (the owner, 2026-12-03)
ARG NFTABLES_VERSION=1.0.9-1ubuntu0.2
# apt itself, fixed for CVE-2026-109518; the base image still ships 2.8.3 (2026-11-06)
ARG APT_VERSION=2.8.4ubuntu0.1
# glibc, fixed for CVE-2026-136270 (2026-12-08); the base image still ships 2.39-0ubuntu8.9
ARG LIBC_VERSION=2.39-0ubuntu8.13
# shadow's login and passwd, fixed for CVE-2026-150246 (noble-security; the owner's cooldown exception
# of 2026-12-18); the base still ships 1:4.13+dfsg1-4ubuntu3.2
ARG SHADOW_VERSION=1:4.13+dfsg1-4ubuntu3.4

RUN set -eu; \
    apt-get update -qq; \
    apt-get install -y -qq --no-install-recommends \
        "iptables=${IPTABLES_VERSION}" "iproute2=${IPROUTE2_VERSION}" \
        "python3=${PYTHON3_VERSION}" "socat=${SOCAT_VERSION}" "nftables=${NFTABLES_VERSION}" \
        "apt=${APT_VERSION}" "libapt-pkg6.0t64=${APT_VERSION}" \
        "libc6=${LIBC_VERSION}" "libc-bin=${LIBC_VERSION}" \
        "login=${SHADOW_VERSION}" "passwd=${SHADOW_VERSION}"; \
    rm -rf /var/lib/apt/lists/*; \
    iptables -V | grep -q nf_tables; \
    for u in systemd-resolve systemd-timesync nut otelcol; do useradd --system --no-create-home "$u"; done

CMD ["sleep", "infinity"]
