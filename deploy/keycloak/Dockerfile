# Keycloak, as AetherSpark runs it (docs/architecture/compose-base.md, "Keycloak exposure"). The base
# is the index digest of Ostium's latest Keycloak release notice (exchange D-008, notice O-059:
# 26.8.2, build 26.8.2-5); it moves only with a new notice (ADR-0009 amendment 3), so Dependabot
# ignores it. The build tag is pinned with the digest, as Ostium pins it: later rebuilds of 26.8.2
# move the tag 26.8.2 but never a build tag. The build step fixes the options Keycloak reads only at
# build time, so the container starts with `start --optimized`, never in development mode.
FROM quay.io/keycloak/keycloak:26.8.2-5@sha256:8671e6d0c04be1cbad611282a4f01180c548af08a2b028686b00245e90c24406 AS build
# Postgres only; health checks on the management port (never routed); no metrics until WP3.2; one
# node, no cluster discovery
ENV KC_DB=postgres \
    KC_HEALTH_ENABLED=true \
    KC_METRICS_ENABLED=false \
    KC_CACHE=local
RUN /opt/keycloak/bin/kc.sh build

FROM quay.io/keycloak/keycloak:26.8.2-5@sha256:8671e6d0c04be1cbad611282a4f01180c548af08a2b028686b00245e90c24406
COPY --from=build /opt/keycloak/ /opt/keycloak/
ENTRYPOINT ["/opt/keycloak/bin/kc.sh"]
