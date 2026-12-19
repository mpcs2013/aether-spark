# Lab for the Spark host rules (tests/egress/host-lab.sh): Ubuntu 24.04, DGX OS 7's base, with the
# tools the tests use. Pinned like the proxy image (ADR-0005): the base by digest, packages by a
# floor (amendment 5), checked as in deploy/compose/egress/Dockerfile. Runs privileged, with no
# network of its own: it builds a small LAN out of network namespaces inside itself.
FROM ubuntu:24.04@sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852

ARG IPTABLES_FLOOR=1.8.10-3ubuntu2
ARG IPROUTE2_FLOOR=6.1.0-1ubuntu6.4
ARG PYTHON3_FLOOR=3.12.3-0ubuntu2.1
ARG SOCAT_FLOOR=1.8.0.0-4ubuntu0.1
# For one test only: deleting the tables (`nft flush ruleset`), the case the rules cannot survive.
# .2 (noble-updates 2026-12-03, a bug fix, LP #2175626, no CVE) replaced .1 the same day; taken
# before the 7-day cooldown, as .1 can no longer be installed (the owner, 2026-12-03)
ARG NFTABLES_FLOOR=1.0.9-1ubuntu0.2
# apt itself, fixed for CVE-2026-109518; the base image still ships 2.8.3 (2026-11-06)
ARG APT_FLOOR=2.8.4ubuntu0.1
# glibc, fixed for CVE-2026-136270 (2026-12-08); the base image still ships 2.39-0ubuntu8.9
ARG LIBC_FLOOR=2.39-0ubuntu8.13
# shadow's login and passwd, fixed for CVE-2026-150246 (noble-security; the owner's cooldown exception
# of 2026-12-18); the base still ships 1:4.13+dfsg1-4ubuntu3.2
ARG SHADOW_FLOOR=1:4.13+dfsg1-4ubuntu3.4

RUN set -eu; \
    apt-get update -qq; \
    set -- \
        "iptables>=${IPTABLES_FLOOR}" "iproute2>=${IPROUTE2_FLOOR}" \
        "python3>=${PYTHON3_FLOOR}" "socat>=${SOCAT_FLOOR}" "nftables>=${NFTABLES_FLOOR}" \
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
    rm -rf /var/lib/apt/lists/*; \
    iptables -V | grep -q nf_tables; \
    for u in systemd-resolve systemd-timesync nut otelcol; do useradd --system --no-create-home "$u"; done

CMD ["sleep", "infinity"]
