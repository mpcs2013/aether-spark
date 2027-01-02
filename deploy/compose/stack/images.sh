# Sourced by up.sh, build.sh, down.sh, taxonomies.sh and deploy/backup/backup.sh: the stack's services built from this repository. step (step-ca and
# the step CLI, built from source; the first build takes minutes), postgres-auth's and Keycloak's,
# the test pages', the alerts page's, the backup job's, the data stores', the runtime egress proxy's,
# the ingester's, the price job's (a profile's one-shot service: Compose builds it when named) and
# the pipeline's.
# shellcheck disable=SC2034 # used by the scripts that source it
stack_images=(step-ca postgres-auth keycloak forward-auth whoami ntfy backup postgres-data clickhouse egress-runtime ingester price-job pipeline)

# The Spark's overlay (docs/architecture/cutover.md, decision 8) for every Compose call there
stack_overlay() {
    if [ "${AETHERSPARK_PLACE:-localhost}" = home.arpa ]; then
        printf '%s\n' -f "$1/deploy/compose/stack/spark.yaml"
    fi
}

# The images a start needs that this machine does not have, one per line: built and pulled ones
# alike. "$@" is the caller's Compose command (up.sh's dc). Without service names, `config --images`
# names every service the start runs, one image per line; with one it adds the service's
# dependencies, several lines at once (the first Spark session, 2026-12-05, read those as one name
# and reported every image missing)
stack_missing_images() {
    local image
    while IFS= read -r image; do
        [ -n "$image" ] || continue
        docker image inspect "$image" >/dev/null 2>&1 || printf '%s\n' "$image"
    done < <("$@" config --images | sort -u)
}

# The images the builds start from, pinned by digest, from the Dockerfiles of the repository
# ($1) under deploy/ and src/. build.sh pulls them first: Docker's own pulls go through the ops
# proxy (the daemon's settings, host role), but its builder fetches a FROM line's image itself,
# without those settings, and the Spark's resolver answers no outside name (2026-12-05). Pinned by
# digest and present, the image is then taken from this machine.
stack_base_images() {
    grep -rhoE '^FROM [^ ]+@sha256:[0-9a-f]{64}' "$1/deploy" "$1/src" --include=Dockerfile \
        | cut -d' ' -f2 | sort -u
}

# The stack lock's folder ($2, beside the in-memory secrets folder; up.sh, backup.sh and prices.sh),
# ready for this account before the lock is taken, from the repository $1. After a restart of WSL or
# Docker without `just down`, Docker makes that folder as root, with an empty folder for each secret
# file, before `just up` has unsealed anything; the lock then stopped with a bare "Permission denied"
# (2027-01-02). So first the secret store's own check, which names Docker's folder and the command
# that removes it, then any other folder this account cannot write, named with the same command.
stack_lock_ready() {
    local repo=$1 dir=$2 command
    python3 -I "$repo/deploy/secret-store/secret_store.py" ready || return 1
    mkdir -p "$dir" 2>/dev/null || true
    if [ -d "$dir" ] && [ -w "$dir" ]; then return 0; fi
    if [ -n "${WSL_DISTRO_NAME:-}" ]; then
        command="from PowerShell, wsl -d $WSL_DISTRO_NAME -u root -- rm -r '$dir'"
    else
        command="sudo rm -r '$dir'"
    fi
    echo "$dir cannot be made or written by $(id -un): another account made it (after a restart, Docker" \
        "makes it as root before \`just up\`). If it holds only empty folders, remove it as root, then" \
        "run the command again: $command" >&2
    return 1
}
