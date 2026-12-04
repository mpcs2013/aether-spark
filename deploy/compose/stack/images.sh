# Sourced by up.sh and build.sh: the stack's services built from this repository. step (step-ca and
# the step CLI, built from source; the first build takes minutes), postgres-auth's and Keycloak's,
# the test pages', the backup job's, the data stores', the runtime egress proxy's, the ingester's
# and the pipeline's.
# shellcheck disable=SC2034 # used by the scripts that source it
stack_images=(step-ca postgres-auth keycloak forward-auth whoami backup postgres-data clickhouse egress-runtime ingester pipeline)

# The Spark's overlay (docs/architecture/cutover.md, decision 8) for every Compose call there
stack_overlay() {
    if [ "${AETHERSPARK_PLACE:-localhost}" = home.arpa ]; then
        printf '%s\n' -f "$1/deploy/compose/stack/spark.yaml"
    fi
}
