# Test machine for the Spark host role (tests/host-role/run.sh): Ubuntu 24.04, DGX OS 7's base, with
# systemd as PID 1 and the services the role configures. Pinned like the other test images
# (ADR-0005): the base and uv by digest, packages by a floor (amendment 5), checked as in
# deploy/compose/egress/Dockerfile. Hardware the container lacks (radios, the LAN port, Docker)
# is left to the Spark's own tests.
FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

FROM ubuntu:24.04@sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852

ARG SYSTEMD_FLOOR=255.4-1ubuntu8.19
ARG OPENSSH_FLOOR=1:9.6p1-3ubuntu13.20
ARG PYTHON3_FLOOR=3.12.3-0ubuntu2.1
ARG PYTHON3_APT_FLOOR=2.7.7ubuntu5.3
# sudo: noble-security replaced .4 with .5 (the owner's cooldown exception of 2026-12-18; .4 can no
# longer be installed)
ARG SUDO_FLOOR=1.9.15p5-3ubuntu5.24.04.5
ARG KMOD_FLOOR=31+20240202-2ubuntu7.2
# The role switches apt to HTTPS; DGX OS has the CA bundle, the bare base image does not
ARG CA_CERTIFICATES_FLOOR=20261130ubuntu0.24.04.1
# ss, for the node-exporter assertion; DGX OS has it
ARG IPROUTE2_FLOOR=6.1.0-1ubuntu6.4
# git, for the signed-tag checks of deploy/ansible/run.sh
ARG GIT_FLOOR=1:2.43.0-1ubuntu7.5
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
        "systemd>=${SYSTEMD_FLOOR}" "systemd-sysv>=${SYSTEMD_FLOOR}" \
        "systemd-resolved>=${SYSTEMD_FLOOR}" "systemd-timesyncd>=${SYSTEMD_FLOOR}" \
        "openssh-server>=${OPENSSH_FLOOR}" "python3>=${PYTHON3_FLOOR}" \
        "python3-apt>=${PYTHON3_APT_FLOOR}" "sudo>=${SUDO_FLOOR}" "kmod>=${KMOD_FLOOR}" \
        "ca-certificates>=${CA_CERTIFICATES_FLOOR}" "iproute2>=${IPROUTE2_FLOOR}" "git>=${GIT_FLOOR}" \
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
    useradd --create-home --shell /bin/bash --groups sudo spark-admin; \
    echo "spark-admin:$(head -c 18 /dev/urandom | base64)" | chpasswd

COPY --from=uv /uv /usr/local/bin/uv
# uv uses the system Python, as on the Spark, and never downloads one
ENV UV_PYTHON=/usr/bin/python3 UV_PYTHON_DOWNLOADS=never

STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
