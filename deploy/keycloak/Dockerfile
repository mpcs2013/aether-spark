# Keycloak, as AetherSpark runs it (docs/architecture/compose-base.md, "Keycloak exposure"). The base
# is the index digest of Ostium's latest Keycloak release notice (exchange D-008); it moves only with
# a new notice or under the security-first rule (ADR-0009 amendment 3), so Dependabot ignores it.
# Since 2026-12-31 it is 26.8.4, build 26.8.4-2, ahead of Ostium's notice O-059 (26.8.2, build
# 26.8.2-5) under the security-first rule: 26.8.2 has a Critical, CVE-2026-127227, fixed in 26.8.3;
# the bump is reported in O-059. The build tag is pinned with the digest, as Ostium pins it: later
# rebuilds of 26.8.4 move the tag 26.8.4 but never a build tag. The build step fixes the options
# Keycloak reads only at build time, so the container starts with `start --optimized`, never in
# development mode.
FROM quay.io/keycloak/keycloak:26.8.4-2@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165 AS build
# Postgres only; health checks on the management port (never routed); no metrics until WP3.2; one
# node, no cluster discovery
ENV KC_DB=postgres \
    KC_HEALTH_ENABLED=true \
    KC_METRICS_ENABLED=false \
    KC_CACHE=local
RUN /opt/keycloak/bin/kc.sh build

FROM quay.io/keycloak/keycloak:26.8.4-2@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165
COPY --from=build /opt/keycloak/ /opt/keycloak/
ENTRYPOINT ["/opt/keycloak/bin/kc.sh"]
