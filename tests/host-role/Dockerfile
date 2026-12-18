# Test machine for the Spark host role (tests/host-role/run.sh): Ubuntu 24.04, DGX OS 7's base, with
# systemd as PID 1 and the services the role configures. Pinned like the other test images
# (ADR-0005): the base and uv by digest, packages by exact version; a newer Ubuntu update makes the
# build fail until the pin is bumped. Hardware the container lacks (radios, the LAN port, Docker)
# is left to the Spark's own tests.
FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

FROM ubuntu:24.04@sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852

ARG SYSTEMD_VERSION=255.4-1ubuntu8.19
ARG OPENSSH_VERSION=1:9.6p1-3ubuntu13.20
ARG PYTHON3_VERSION=3.12.3-0ubuntu2.1
ARG PYTHON3_APT_VERSION=2.7.7ubuntu5.3
# sudo: noble-security replaced .4 with .5 (the owner's cooldown exception of 2026-12-18; .4 can no
# longer be installed)
ARG SUDO_VERSION=1.9.15p5-3ubuntu5.24.04.5
ARG KMOD_VERSION=31+20240202-2ubuntu7.2
# The role switches apt to HTTPS; DGX OS has the CA bundle, the bare base image does not
ARG CA_CERTIFICATES_VERSION=20261130ubuntu0.24.04.1
# ss, for the node-exporter assertion; DGX OS has it
ARG IPROUTE2_VERSION=6.1.0-1ubuntu6.4
# git, for the signed-tag checks of deploy/ansible/run.sh
ARG GIT_VERSION=1:2.43.0-1ubuntu7.5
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
        "systemd=${SYSTEMD_VERSION}" "systemd-sysv=${SYSTEMD_VERSION}" \
        "systemd-resolved=${SYSTEMD_VERSION}" "systemd-timesyncd=${SYSTEMD_VERSION}" \
        "openssh-server=${OPENSSH_VERSION}" "python3=${PYTHON3_VERSION}" \
        "python3-apt=${PYTHON3_APT_VERSION}" "sudo=${SUDO_VERSION}" "kmod=${KMOD_VERSION}" \
        "ca-certificates=${CA_CERTIFICATES_VERSION}" "iproute2=${IPROUTE2_VERSION}" "git=${GIT_VERSION}" \
        "apt=${APT_VERSION}" "libapt-pkg6.0t64=${APT_VERSION}" \
        "libc6=${LIBC_VERSION}" "libc-bin=${LIBC_VERSION}" \
        "login=${SHADOW_VERSION}" "passwd=${SHADOW_VERSION}"; \
    rm -rf /var/lib/apt/lists/*; \
    useradd --create-home --shell /bin/bash --groups sudo spark-admin; \
    echo "spark-admin:$(head -c 18 /dev/urandom | base64)" | chpasswd

COPY --from=uv /uv /usr/local/bin/uv
# uv uses the system Python, as on the Spark, and never downloads one
ENV UV_PYTHON=/usr/bin/python3 UV_PYTHON_DOWNLOADS=never

STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
