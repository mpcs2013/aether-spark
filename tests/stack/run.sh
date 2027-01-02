#!/usr/bin/env bash
# step-ca, Traefik and postgres-auth end to end (docs/architecture/compose-base.md, tests C3, C3b,
# C5 for postgres-auth, C6, C9a, C9b, C11), and the data stores, the data Postgres and ClickHouse
# (docs/architecture/data-plane.md, D8 and D10 for them). C6's host-rule checks need
# tests/stack/layer3.sh (CI).
# Needs Docker, age, python3, curl and openssl; runs in WSL2 and in CI (about 13 minutes).
# Everything is throw-away: its own Compose project, store, dev key and in-memory folder, and
# 3-minute certificates so that renewal and expiry happen within the run. Prints PASS/FAIL lines;
# never prints a secret. AS_STACK_KEEP=1 keeps the project after the run for a look. It works in its
# own temporary folder with absolute paths: on WSL2's /mnt/c the working folder can briefly vanish.
set -uo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd -P)" || exit 1

export COMPOSE_PROJECT_NAME=as-stack-test
export AETHERSPARK_UID="${AETHERSPARK_UID:-$(id -u)}" AETHERSPARK_GID="${AETHERSPARK_GID:-$(id -g)}"
export AETHERSPARK_PLACE=localhost
export AETHERSPARK_CA_LEAF_LIFETIME=3m AETHERSPARK_TRAEFIK_CERT_HOURS=1
# postgres-auth re-reads its certificate files every 20 s instead of every hour, Keycloak every 35 s
# (its minimum is above 30 s)
export AETHERSPARK_PG_RELOAD_SECONDS=20 AETHERSPARK_KC_RELOAD_PERIOD=35s
# ClickHouse reloads its configuration, and so its certificate files, every 20 s too
export AETHERSPARK_CH_RELOAD_SECONDS=20
# forward-auth and the test page restart on a new certificate (cert-watch.sh): checked every 20 s
export AETHERSPARK_CERT_WATCH_SECONDS=20
work="$(mktemp -d)"
cd "$work" || exit 1
export AETHERSPARK_SECRETS_STORE="$work/store" AETHERSPARK_SECRETS_KEY="$work/key/dev.key"
export AETHERSPARK_PACKAGE_FEED="$work/packages"
export AETHERSPARK_SECRETS_DIR="${XDG_RUNTIME_DIR:-/dev/shm}/$COMPOSE_PROJECT_NAME/secrets"
# The ingester's raw folder: a throw-away one, never the desktop's E: or the Spark's /srv/raw
export AETHERSPARK_RAW_DIR="$work/raw"
mkdir -p "$AETHERSPARK_RAW_DIR"
# The pipeline's taxonomy store: a throw-away one, empty until the pipeline section writes made-up
# taxonomies into it (tests/stack/pipeline_jobs.py), so just up leaves the pipeline out at first
export AETHERSPARK_TAXONOMY_DIR="$work/taxonomies"
mkdir -p "$AETHERSPARK_TAXONOMY_DIR"
# The price folder (prices.md, section 1): a throw-away one named prices, as the purge requires;
# the price section writes made-up batches into it (tests/stack/price_jobs.py)
export AETHERSPARK_PRICES_DIR="$work/prices"
mkdir -p "$AETHERSPARK_PRICES_DIR"
# The backup's day marker, set from the start as the Spark's settings set it (a service has no HOME)
export AETHERSPARK_BACKUP_MARKER="$work/backup-last"
overlay=(-f "$repo/tests/stack/compose.test.yaml")
name=whoami.aether.localhost
auth=auth.aether.localhost
admin=auth-admin.aether.localhost
alerts=ntfy.aether.localhost
pg=postgres-auth.svc.aether.localhost
fails=0

dc() { docker compose -f "$repo/deploy/compose/stack/compose.yaml" "${overlay[@]}" "$@"; }
ca() { python3 -I "$repo/deploy/ca/ca.py" "$@"; }
# Runs Python code with the CA tool imported as `ca`; sys.argv[2:] are the extra arguments
ca_py() {
    local code=$1
    shift
    python3 -I -c "import sys; sys.path.insert(0, sys.argv[1] + '/deploy/ca'); import ca; $code" "$repo" "$@"
}
step_image() { ca_py 'print(ca.image())'; }
# The test's own output: the report on a failed just up goes there in full, as `check` keeps only
# the last 20 lines of what it captures
exec 4>&1
# Every container of the project that is not running and healthy (one-shots that finished, exit 0,
# left out): its state, Docker's last health checks, its last log lines; for a renewer also the
# certificate on its volume and what this just up's bootstrap did with it. Twice on 2026-12-03 a
# renewer stayed unhealthy after C9b's just up, and the run kept nothing to tell why (#170). Logs
# and health output hold no secret (C5), and the certificate is public.
up_report() {
    local id cname state code health svc service
    echo "--- just up failed: the containers not running and healthy, $(date -u +'now %Y-%m-%dT%H:%M:%SZ')"
    for id in $(docker ps -aq --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME"); do
        # Gone since the listing: nothing to report
        read -r cname state code health svc < <(docker inspect -f '{{.Name}} {{.State.Status}} {{.State.ExitCode}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} {{index .Config.Labels "com.docker.compose.service"}}' "$id" 2>/dev/null) || continue
        if [ "$state" = running ] && [ "$health" != unhealthy ] && [ "$health" != starting ]; then continue; fi
        if [ "$state" = exited ] && [ "$code" = 0 ] && [ "$health" = none ]; then continue; fi
        echo "--- ${cname#/}: $state$([ "$state" = exited ] && echo " $code"), health $health"
        if [ "$health" != none ]; then
            echo "health checks (start, exit, output):"
            docker inspect -f '{{range .State.Health.Log}}{{.Start}} exit {{.ExitCode}} {{printf "%.160q" .Output}}{{"\n"}}{{end}}' "$id"
        fi
        if [ "$state" = created ]; then
            echo "(never started: no log)"
        else
            echo "log (last 40 lines):"
            docker logs --tail 40 "$id" 2>&1
        fi
        case $svc in
            *-renewer)
                service=${svc%-renewer}
                echo "its certificate, /tls/$service/tls.crt:"
                on_pki "f=/tls/$service/tls.crt
                    step certificate inspect \$f --short 2>&1
                    step certificate verify \$f --roots /ca-certs/root_ca.crt >/dev/null 2>&1 && echo 'chains to the root: yes' || echo 'chains to the root: no'
                    step certificate needs-renewal \$f --expires-in 75% >/dev/null 2>&1
                    case \$? in 0) echo 'past the renewal point (75 %): yes, so the health check fails';; 1) echo 'past the renewal point (75 %): no';; *) echo 'past the renewal point: cannot tell (missing or unreadable)';; esac" 2>&1
                grep -F "cert-bootstrap: $service " "$work/up.log" || echo "cert-bootstrap: no line for $service in this just up"
                ;;
        esac
    done
    # The TLS servers on the data networks, checked as their clients check them: chain to the
    # stack's root, the name, and the certificate served being the one in the volume. After C9b's new
    # intermediate the ingester refused postgres-data's certificate, and nothing said why (#188)
    if [ -f "$work/pg/root.crt" ]; then
        echo "--- the TLS servers now (tls.py against the stack's root: ok, or the reason):"
        up_tls postgres-data ingest postgres-data-tls "${pgd:-}" 5432 yes
        up_tls clickhouse ingest clickhouse-tls "${ch:-}" 9440 no
        up_tls postgres-auth db-auth postgres-auth-tls "${pg:-}" 5432 yes
        echo "the CA: $(ca status 2>&1 | tr '\n' ' ' | cut -c1-300)"
    fi
}
up_tls() { # service, network, certificate volume, host (empty: not set up yet), port, postgres
    local out
    [ -n "$4" ] || return 0
    if out="$(tls_py "$2" "$3" "$4" "$5" "$6" /test/root.crt 2>&1)"; then
        echo "$1: ok"
    else
        echo "$1: ${out##*$'\n'}"
    fi
    on_pki "f=/tls/$1/tls.crt
        step certificate inspect \$f --short 2>&1 | sed -n '1,4p'
        step certificate verify \$f --roots /ca-certs/root_ca.crt --host $4 >/dev/null 2>&1 && echo '  its file verifies against the root' || echo '  its file does NOT verify against the root'" 2>&1
}
# The Spark's boot service (aetherspark-stack.service, docs/architecture/cutover.md) gives its scripts
# no HOME, no XDG_RUNTIME_DIR and no login environment: systemd's default PATH and only the stack's
# settings (/etc/aetherspark/stack.env). The Spark's first start stopped at a missing HOME in
# backup.sh (#181), which no test had run that way (#182). Here as the test's own user, not root:
# the root paths are the secret store's unit tests' (#177)
as_service() {
    local settings=() name
    while IFS= read -r name; do
        settings+=("$name=${!name}")
    done < <(compgen -e | grep -E '^(AETHERSPARK_[A-Z0-9_]+|COMPOSE_PROJECT_NAME)$')
    env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin "${settings[@]}" "$@"
}
# A missing setting in a log written that way: the shell's own stops and Compose's "variable is not
# set". Except one: Compose reads the inner default of "${AETHERSPARK_SECRETS_DIR:-${XDG_RUNTIME_DIR}/…}"
# even when the setting is there, and some versions warn about it (CI's, not the desktop's 5.7.0;
# #184); the service always sets AETHERSPARK_SECRETS_DIR (stack.env), so that warning says nothing
missing_settings() {
    grep -E 'unbound variable|is not set' "$1" | grep -vE 'XDG_RUNTIME_DIR\\?" variable is not set'
}
up() { # `just up` with the test route; its output goes to up.log. On failure: the report above,
    # in full, then just up's last lines (CI once lost postgres-auth here, 2026-11-09). Arguments:
    # a command to run it through (as_service)
    "$@" bash "$repo/deploy/compose/stack/up.sh" "${overlay[@]}" >"$work/up.log" 2>&1 && return 0
    up_report >&4
    tail -8 "$work/up.log"
    return 1
}

pass() { printf 'PASS  %s\n' "$1"; }
fail() {
    printf 'FAIL  %s\n' "$1"
    if [ -n "${2:-}" ]; then printf '%s\n' "$2" | sed 's/^/      /'; fi
    fails=$((fails + 1))
}
check() { # description, command...: PASS when the command succeeds
    local d=$1 out
    shift
    if out=$("$@" 2>&1); then pass "$d"; else fail "$d" "$(printf '%s\n' "$out" | tail -20)"; fi
}
refuse() { # description, command...: PASS when the command fails
    local d=$1 out
    shift
    if out=$("$@" 2>&1); then fail "$d (it succeeded)" "$(printf '%s\n' "$out" | tail -3)"; else pass "$d"; fi
}
enter() { # name, value: through the test's file descriptor, never an argument of the tool
    AETHERSPARK_SECRETS_ENTER_FD=3 python3 -I "$repo/deploy/secret-store/secret_store.py" enter "$1" 3< <(printf '%s\n' "$2") >/dev/null
}
cleanup() {
    cd / || return
    [ -n "${watch_pid:-}" ] && sudo -n kill "$watch_pid" 2>/dev/null
    [ -n "${events_pid:-}" ] && kill "$events_pid" 2>/dev/null
    if [ "${AS_STACK_KEEP:-0}" = 1 ]; then echo "kept: project $COMPOSE_PROJECT_NAME, $work"; return; fi
    docker rm -f "$COMPOSE_PROJECT_NAME-foreign" "$COMPOSE_PROJECT_NAME-price-stub" >/dev/null 2>&1
    dc unpause keycloak >/dev/null 2>&1  # if the run ended inside the early check's pause (O-060)
    dc --profile '*' down -v >/dev/null 2>&1
    python3 -I "$repo/deploy/secret-store/secret_store.py" clear >/dev/null
    rm -f "$(dirname "$AETHERSPARK_SECRETS_DIR")/stack.lock"
    rmdir "$(dirname "$AETHERSPARK_SECRETS_DIR")" 2>/dev/null
    rm -rf "$work"
}
trap cleanup EXIT

# A client on pki with the CA's certificates: the bootstrap step's container, its script unused
on_pki() { dc run --rm --no-deps -T --entrypoint sh cert-bootstrap -c "$1"; }
pg_serial() {
    on_pki 'step certificate inspect /tls/postgres-auth/tls.crt --format json' \
        | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["serial_number"])'
}
served_serial() {
    echo | openssl s_client -connect 127.0.0.1:443 -servername "$name" 2>/dev/null \
        | openssl x509 -noout -serial
}
host_curl() { curl -sS --max-time 5 --resolve "$name:443:127.0.0.1" --cacert "$work/root.crt" "$@"; }
renewer_healthy() { # on failure: Docker's last health results, the certificate's dates, the log
    local id
    id="$(dc ps -q postgres-auth-renewer)"
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$id")" = healthy ] && return 0
    docker inspect -f '{{range .State.Health.Log}}{{.Start}} exit {{.ExitCode}}{{"\n"}}{{end}}' "$id" | tail -4
    on_pki 'step certificate inspect /tls/postgres-auth/tls.crt --short' 2>&1 | tail -3
    date -u +'now %Y-%m-%dT%H:%M:%SZ'
    docker logs --tail 8 "$id" 2>&1
    return 1
}
pg_valid() {
    on_pki "step certificate verify /tls/postgres-auth/tls.crt --roots /ca-certs/root_ca.crt --host $pg"
}

# A database client on db-auth: psql in postgres-auth's own image and service definition (its
# secrets, its certificate volume), with $work/pg at /test. Arguments: user, password source
# (keycloak, superuser or wrong), connection settings, SQL. The password goes through a password
# file in the container's in-memory /tmp, never through an argument.
mkdir -p "$work/pg"
cat >"$work/pg/client.sh" <<'EOF'
set -euo pipefail
user=$1 source=$2 conninfo=$3 sql=$4
{
    printf '*:*:*:%s:' "$user"
    case $source in
        keycloak) cat /run/secrets/keycloak-db-password ;;
        superuser) cat /run/secrets/postgres-auth-superuser-password ;;
        *) printf 'not-the-password' ;;
    esac
    printf '\n'
} >/tmp/pgpass
chmod 0600 /tmp/pgpass
PGPASSFILE=/tmp/pgpass psql "user=$user connect_timeout=5 $conninfo" -X -q -t -A -v ON_ERROR_STOP=1 -c "$sql"
EOF
on_db() { dc run --rm --no-deps -T --entrypoint bash -v "$work/pg:/test:ro" postgres-auth "$@"; }
pgc() { on_db /test/client.sh "$@"; }
pg_tls="host=$pg dbname=keycloak sslmode=verify-full sslrootcert=/test/root.crt"
pg_is() { # expected output, then pgc's arguments
    local want=$1 got
    shift
    got="$(pgc "$@")" || return 1
    [ "$got" = "$want" ] || { echo "got: $got"; return 1; }
}
# The certificate a service serves is the one in its volume (after the renewer's last renewal).
# Postgres' and Keycloak's images have no openssl command, so Python connects (for Postgres with its
# SSLRequest first), in the Python image the egress tests pin, as the stack user. With a CA file it
# also verifies the chain and the name. Arguments: host, port, postgres (yes/no), CA file or "-".
cat >"$work/pg/tls.py" <<'EOF'
import hashlib, socket, ssl, struct, sys
host, port, postgres, cafile = sys.argv[1], int(sys.argv[2]), sys.argv[3] == "yes", sys.argv[4]
with open("/tls/tls.crt", encoding="ascii") as f:
    pem = f.read().split("-----END CERTIFICATE-----")[0] + "-----END CERTIFICATE-----\n"
in_file = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
raw = socket.create_connection((host, port), timeout=5)
if postgres:
    raw.sendall(struct.pack("!ii", 8, 80877103))  # SSLRequest
    if raw.recv(1) != b"S":
        sys.exit("no TLS offered")
if cafile == "-":
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # only the fingerprint is compared
else:
    context = ssl.create_default_context(cafile=cafile)  # chain to this root and the host's name
with context.wrap_socket(raw, server_hostname=host) as tls:
    served = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
if served != in_file:
    sys.exit(f"file {in_file[:16]}, served {served[:16]}")
EOF
py_image="$(sed -n 's/^ *image: *\(python:[^ ]*\) *$/\1/p' "$repo/tests/egress/compose.layer3.yaml" | head -1)"
tls_py() { # network, certificate volume, tls.py's arguments
    local net=$1 vol=$2
    shift 2
    docker run --rm --network "${COMPOSE_PROJECT_NAME}_$net" --read-only --cap-drop ALL \
        --user "$AETHERSPARK_UID:$AETHERSPARK_GID" \
        -v "${COMPOSE_PROJECT_NAME}_$vol:/tls:ro" -v "$work/pg:/test:ro" \
        "$py_image" python3 -I /test/tls.py "$@"
}
pg_serves_current() { tls_py db-auth postgres-auth-tls "$pg" 5432 yes -; }
pg_reloaded() { # within two reload periods
    for _ in $(seq 1 9); do pg_serves_current >/dev/null 2>&1 && return 0; sleep 5; done
    pg_serves_current
}

if [ -n "$(docker ps -q --filter label=com.docker.compose.project=aetherspark)" ]; then
    echo "FAIL  the stack (project aetherspark) is running: it holds port 443 and the as- bridges;"
    echo "      run just down first"
    exit 1
fi

# C6 with the egress host rules in place (AETHERSPARK_LAYER3=1, set by tests/stack/layer3.sh in
# CI): the kernel log from this run on, read with sudo. The log is a ring buffer, so the baseline is
# the last line's timestamp, never a line count (tests/egress/layer3.sh).
layer3="${AETHERSPARK_LAYER3:-}"
klog() { sudo -n dmesg 2>/dev/null; }
klog_mark() { klog | tail -n 1 | awk -F'[][]' '{gsub(/ /, "", $2); print $2}'; }
stack_bridges='as-(ingress|auth-front|pki|db-auth|edge|auth-edge|ingest)'
if [ -n "$layer3" ]; then
    klog_start="$(klog_mark)"
    [ -n "$klog_start" ] || { echo "FAIL  the kernel log is readable (sudo dmesg)"; exit 1; }
    # E14's detail if it fails (tests/stack/dns_watch.py), from before just up: the containers' start
    # and stop times, and every DNS query that crosses the stack's bridges. Both end with the run.
    docker events --filter type=container --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
        --filter event=create --filter event=start --filter event=restart --filter event=kill \
        --filter event=stop --filter event=die --filter event=destroy \
        --format '{{.TimeNano}} {{.Action}} {{index .Actor.Attributes "com.docker.compose.service"}}' \
        >"$work/events.log" 2>&1 &
    events_pid=$!
    sudo -n python3 -I "$repo/tests/stack/dns_watch.py" watch "$work/dns.log" "$stack_bridges" $$ \
        >/dev/null 2>"$work/dns-watch.err" &
    watch_pid=$!
    watching() {
        local i
        for i in $(seq 50); do
            [ -s "$work/dns.log" ] && return 0
            sleep 0.2
        done
        cat "$work/dns-watch.err"
        return 1
    }
    check "E14's detail: the DNS watcher watches the stack's bridges" watching
fi

echo "--- setup: just up with the test route, the boot service's way (only the settings, no HOME)"
if ! up as_service; then
    fail "just up reaches healthy" "$(dc logs --tail 15 2>&1 | tail -40)"
    exit 1
fi
pass "just up reaches healthy (CA initialised, postgres-auth bootstrapped and started, Traefik ordered)"
# A missing setting in a step up.sh only warns about (the backup) would otherwise pass unseen
boot_log_clean() { ! missing_settings "$work/up.log" && ! grep -E '^up: .*failed' "$work/up.log"; }
check "the boot service's way leaves no missing-setting error and no failed step in just up's log (#182)" boot_log_clean
# Traefik reads every stack name it asks for from its hosts entries (#251), so it never asks Docker's
# resolver, which forwards a stopped service's name out of ingress (E14): each entry must name the
# address its service really has
traefik_hosts_match() {
    local hosts names name svc got ip
    hosts="$(dc exec -T traefik cat /etc/hosts)" || { echo "cannot read Traefik's /etc/hosts"; return 1; }
    names="$(printf '%s\n' "$hosts" | awk -v p=".svc.aether.$AETHERSPARK_PLACE" \
        'substr($2, length($2) - length(p) + 1) == p {print $2}' | sort -u)"
    [ "$(printf '%s\n' "$names" | grep -c .)" -eq 6 ] || { echo "entries: $(printf '%s ' $names)"; return 1; }
    for name in $names; do
        svc="${name%%.svc.aether.*}"
        got="$(printf '%s\n' "$hosts" | awk -v n="$name" '$2 == n {print $1}' | sort -u)"
        [ "$(printf '%s\n' "$got" | grep -c .)" -eq 1 ] || { echo "$name: entries $(printf '%s ' $got)"; return 1; }
        ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$(dc ps -q "$svc")" 2>/dev/null)"
        case " $ip " in *" $got "*) ;; *) echo "$name: hosts entry $got, container ${ip:-not running}"; return 1 ;; esac
    done
}
check "Traefik's hosts entries name the six back ends at the addresses they have, so it asks no resolver for them (#251)" traefik_hosts_match
# The report on a failed just up (#170) runs only on a failure: here on a renewer stopped on purpose,
# then started again (its certificate stays valid for the few seconds)
up_report_shows() {
    local out
    dc stop whoami-renewer >/dev/null 2>&1 || { echo "could not stop whoami-renewer"; return 1; }
    out="$(up_report 2>&1)"
    dc start whoami-renewer >/dev/null 2>&1
    local want
    for want in "--- as-stack-test-whoami-renewer-1: exited" "log (last 40 lines):" \
        "its certificate, /tls/whoami/tls.crt:" "Subject:" "chains to the root: yes" \
        "past the renewal point (75 %): " "cert-bootstrap: whoami issued"; do
        grep -F -- "$want" <<<"$out" >/dev/null || { printf 'missing: %s\n%s\n' "$want" "$out" | tail -20; return 1; }
    done
    grep -F -- "--- as-stack-test-whoami-1" <<<"$out" >/dev/null && { echo "a healthy container was reported"; return 1; }
    return 0
}
check "a failed just up reports each container not running and healthy: state, health, log, and a renewer's certificate (#170)" up_report_shows
renewer_back() {
    local i
    for i in $(seq 1 60); do
        [ "$(docker inspect -f '{{.State.Health.Status}}' "$(dc ps -q whoami-renewer)" 2>/dev/null)" = healthy ] && return 0
        sleep 1
    done
    echo "whoami-renewer is not healthy again"
    return 1
}
check "... and the renewer stopped for it is healthy again" renewer_back
ingester_left_out() { # no container, a message, and no folder where the secret file belongs
    grep -F 'the ingester is not started until the SEC contact is entered' "$work/up.log" >/dev/null \
        || { echo "no message in up.log"; return 1; }
    [ -z "$(dc ps -aq ingester)" ] || { echo "an ingester container exists"; return 1; }
    [ ! -e "$AETHERSPARK_SECRETS_DIR/sec-user-agent-contact" ] || { echo "something at the secret's path"; return 1; }
}
check "just up leaves the ingester out until the SEC contact is entered, and says so" ingester_left_out
pipeline_left_out() { # the test's taxonomy store is still empty: no manifest, no pipeline
    grep -F 'the pipeline is not started until the taxonomy store is filled' "$work/up.log" >/dev/null \
        || { echo "no message in up.log"; return 1; }
    [ -z "$(dc ps -aq pipeline)" ] || { echo "a pipeline container exists"; return 1; }
}
check "just up leaves the pipeline out until the taxonomy store is filled, and says so" pipeline_left_out
ca root >"$work/root.crt"
[ -n "$py_image" ] || { fail "the egress tests' Python image is found (tests/egress/compose.layer3.yaml)"; exit 1; }
cp "$work/root.crt" "$work/pg/root.crt"
chmod 0644 "$work/pg/"*
if [ -s "$work/root.crt" ]; then pass "ca root prints the root certificate"; else fail "ca root prints the root certificate"; exit 1; fi

echo "--- the CA's volume: no password, no root key, the intermediate key encrypted"
ca_volume_clean() {
    docker run --rm --network none --read-only --cap-drop ALL --user "$AETHERSPARK_UID:$AETHERSPARK_GID" \
        -v "${COMPOSE_PROJECT_NAME}_step-ca:/ca:ro" \
        -v "$AETHERSPARK_SECRETS_DIR/step-ca-password:/s/a:ro" \
        -v "$AETHERSPARK_SECRETS_DIR/step-ca-provisioner-postgres-auth:/s/b:ro" \
        --entrypoint sh "$(step_image)" -c '
        cd /ca
        files="$(find . -type f ! -path "./db/*" | sort | tr "\n" " ")"
        want="./certs/intermediate_ca.crt ./certs/root_ca.crt ./config/ca.json ./secrets/intermediate_ca_key "
        [ "$files" = "$want" ] || { echo "files: $files"; exit 1; }
        grep -q ENCRYPTED secrets/intermediate_ca_key || { echo "the intermediate key is not encrypted"; exit 1; }
        keys="$(find . -type f ! -path "./db/*" ! -name intermediate_ca_key -exec grep -l "PRIVATE KEY" {} +)"
        [ -z "$keys" ] || { echo "private keys in: $keys"; exit 1; }
        for s in /s/a /s/b; do
            if grep -rqF -f "$s" .; then echo "a password value is in the volume"; exit 1; fi
        done'
}
check "only the CA's certificates, its configuration and the encrypted intermediate key" ca_volume_clean

echo "--- C3: every listener presents a certificate from AetherSpark's CA with its own name"
check "step-ca presents step-ca.svc.aether.localhost, chained to the root" on_pki \
    'step certificate inspect "$CA_URL" --roots /ca-certs/root_ca.crt --format json | grep -q "\"step-ca.svc.aether.localhost\""'
traefik_ok() { [ "$(host_curl "https://$name/stack-test/" 2>/dev/null)" = OK ]; }
# Traefik is healthy before its ACME order completes; give the order up to 90 s (amd64 CI once lost
# this race, 2026-11-07)
traefik_ready() {
    for _ in $(seq 1 45); do traefik_ok && return 0; sleep 2; done
    host_curl "https://$name/stack-test/"   # the last error, for the report
    return 1
}
check "Traefik serves $name with a certificate from the CA (curl checks name and chain)" traefik_ready
# After a restart Traefik orders each name's certificate anew, one after the other: wait for all of
# them, not only the test page's (amd64 CI once met the admin name still without one, 2026-11-08)
all_names_ready() {
    local h
    for h in "$name" "$auth" "$admin" "$alerts"; do
        for _ in $(seq 1 45); do
            curl -sS -o /dev/null --max-time 5 --resolve "$h:443:127.0.0.1" --cacert "$work/root.crt" \
                "https://$h/" 2>/dev/null && continue 2
            sleep 2
        done
        echo "$h has no certificate yet"
        return 1
    done
}
check "Traefik serves all its names ($name, $auth, $admin, $alerts)" all_names_ready
issuer_ok() {
    echo | openssl s_client -connect 127.0.0.1:443 -servername "$name" 2>/dev/null \
        | openssl x509 -noout -issuer | grep -q 'AetherSpark Intermediate CA (localhost)'
}
check "Traefik's certificate is issued by the intermediate" issuer_ok
check "postgres-auth's certificate names $pg and verifies against the root" pg_valid
published() {
    [ "$(docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" --format '{{.Ports}}' \
        | grep -o '[0-9.:]*->[0-9]*/tcp' | sort -u)" = '127.0.0.1:443->443/tcp' ]
}
check "only Traefik's 443 is published, on 127.0.0.1 (C4)" published

echo "--- C3b: clients refuse a foreign CA and a wrong name"
foreign_root='cd /tmp && step certificate create Foreign f.crt f.key --profile root-ca --no-password --insecure >/dev/null 2>&1'
refuse "the renewers' client (step) refuses step-ca under a foreign root" on_pki \
    "$foreign_root && step ca health --ca-url \"\$CA_URL\" --root f.crt"
ca_ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$(dc ps -q step-ca)" | awk '{print $1}')"
refuse "the renewers' client (step) refuses step-ca by address (not its name)" \
    on_pki "step ca health --ca-url https://$ca_ip:9000 --root /ca-certs/root_ca.crt"
refuse "curl refuses Traefik under the system roots" \
    curl -sS --max-time 5 --resolve "$name:443:127.0.0.1" "https://$name/"
refuse "curl refuses Traefik by address" curl -sS --max-time 5 --cacert "$work/root.crt" https://127.0.0.1/
refuse "an unknown name gets no TLS handshake (strict SNI)" curl -sS --max-time 5 \
    --resolve "nope.aether.localhost:443:127.0.0.1" --cacert "$work/root.crt" https://nope.aether.localhost/
foreign_traefik() { # Traefik's ACME client trusts the CA's root only
    on_pki "$foreign_root && cat f.crt" >"$work/foreign.crt" 2>/dev/null || return 1
    chmod 0644 "$work/foreign.crt"
    # A second Traefik cannot run beside the real one: it takes the same fixed address on auth-front
    dc stop traefik >/dev/null 2>&1
    dc run -d --rm --no-deps --name "$COMPOSE_PROJECT_NAME-foreign" \
        -v "$work/foreign.crt:/foreign/root.crt:ro" \
        -e TRAEFIK_CERTIFICATESRESOLVERS_STEPCA_ACME_CACERTIFICATES=/foreign/root.crt \
        traefik >/dev/null || return 1
    local found=1
    for _ in $(seq 1 20); do
        if docker logs "$COMPOSE_PROJECT_NAME-foreign" 2>&1 | grep -q -i 'signed by unknown authority'; then
            found=0
            break
        fi
        sleep 2
    done
    docker rm -f "$COMPOSE_PROJECT_NAME-foreign" >/dev/null 2>&1
    return "$found"
}
check "Traefik's ACME client refuses step-ca under a foreign root" foreign_traefik
dc up -d --no-deps --wait traefik >/dev/null 2>&1
check "the stack's Traefik is back, with all its names" all_names_ready

echo "--- the NAS's certificate: nas-backup and sign-request (cutover.md, stage 2, decision 7)"
nas="$work/nas"
mkdir -p "$nas"
cp "$repo/deploy/ca/tests/requests/rsa-1024.csr" "$repo/deploy/ca/tests/requests/ec-p384.csr" "$nas/"
# A request as the NAS makes one, its key kept here only for the renewal check below; it asks for
# another name besides the NAS's, which the certificate must not carry
on_nas() { docker run --rm --network "$1" --read-only --cap-drop ALL --user "$AETHERSPARK_UID:$AETHERSPARK_GID" \
    --tmpfs /work -e HOME=/work -e STEPPATH=/work/.step -v "$nas:/nas" \
    -v "${COMPOSE_PROJECT_NAME}_step-ca:/ca:ro" --entrypoint sh "$(step_image)" -c "$2"; }
on_nas none 'step certificate create other.aether.localhost /nas/req.csr /nas/req.key --csr \
    --san other.aether.localhost --san backup.aether.localhost --kty EC --curve P-256 \
    --no-password --insecure >/dev/null 2>&1'
sealed_nas="$AETHERSPARK_SECRETS_STORE/step-ca-nas-backup.age"
check "configure sealed nas-backup's password into the store, beside the root key" test -s "$sealed_nas"
refuse "its password is not in the in-memory folder (no unseal opens it)" \
    test -e "$AETHERSPARK_SECRETS_DIR/step-ca-nas-backup"
sealed_sum="$(sha256sum "$sealed_nas")"
nas_signed() {
    ca sign-request nas-backup "$nas/req.csr" >"$nas/out.txt" 2>&1 || { cat "$nas/out.txt"; return 1; }
    local key
    key=$(openssl req -in "$nas/req.csr" -noout -pubkey | openssl pkey -pubin -outform DER | sha256sum | cut -c1-64)
    grep -q "public key's SHA-256 $key" "$nas/out.txt" || { echo "no key hash $key"; cat "$nas/out.txt"; return 1; }
    grep -q "root fingerprint $(on_pki 'step certificate fingerprint /ca-certs/root_ca.crt')" "$nas/out.txt" \
        || { echo "not the root's fingerprint"; cat "$nas/out.txt"; return 1; }
}
check "sign-request signs the request and prints its key hash and the root's fingerprint" nas_signed
nas_cert_is() { # openssl's -ext name, then the expected value (spaces removed)
    [ "$(openssl x509 -in "$nas/req.crt" -noout -ext "$1" 2>/dev/null | tail -1 | tr -d ' ')" = "$2" ]
}
check "the certificate names backup.aether.localhost only (the request asked for another too)" \
    nas_cert_is subjectAltName DNS:backup.aether.localhost
check "server use only" nas_cert_is extendedKeyUsage TLSWebServerAuthentication
nas_days() {
    local end
    end=$(openssl x509 -in "$nas/req.crt" -noout -enddate | cut -d= -f2)
    local days=$(( ($(date -d "$end" +%s) - $(date +%s)) / 86400 ))
    [ "$days" -ge 89 ] && [ "$days" -le 90 ] || { echo "$days days"; return 1; }
}
check "90 days" nas_days
nas_chain() {
    [ "$(grep -c 'BEGIN CERTIFICATE' "$nas/req.crt")" = 2 ] || { echo "not the certificate and the intermediate"; return 1; }
    cmp -s "$nas/req.root.crt" "$work/root.crt" || { echo "the written root is not the CA's"; return 1; }
    openssl verify -CAfile "$nas/req.root.crt" -untrusted "$nas/req.crt" "$nas/req.crt"
}
check "the file holds the certificate and the intermediate, and verifies against the CA's root" nas_chain
refuse "the same request again is refused (its files exist; nothing overwritten)" \
    ca sign-request nas-backup "$nas/req.csr"
nas_refused() { ! ca sign-request nas-backup "$nas/$1.csr" >/dev/null 2>&1 && [ ! -e "$nas/$1.crt" ]; }
check "an RSA-1024 request is refused, nothing written" nas_refused rsa-1024
check "a P-384 request is refused, nothing written" nas_refused ec-p384
refuse "the certificate cannot be renewed through the CA" on_nas "${COMPOSE_PROJECT_NAME}_pki" \
    'step ca renew /nas/req.crt /nas/req.key --ca-url "https://step-ca.svc.aether.localhost:9000" \
        --root /ca/certs/root_ca.crt --force'
check "signing left the sealed password as it was" test "$(sha256sum "$sealed_nas")" = "$sealed_sum"

echo "--- Traefik's provisioner: one label under the suffix, never the NAS's name (its template)"
# step-ca does not apply a provisioner's own policy from ca.json (2026-12-19), so these limits are
# in the ACME provisioner's template. Checked on a copy of the stack's ca.json in a throw-away
# step-ca, offline, with HTTP challenges added to the copy: the step client cannot answer the
# TLS-ALPN ones Traefik answers. The copy's database is in memory; the stack's CA is untouched.
acme_copy() {
    docker run --rm --network none --read-only --cap-drop ALL --user "$AETHERSPARK_UID:$AETHERSPARK_GID" \
        -v "${COMPOSE_PROJECT_NAME}_step-ca:/ca:ro" --entrypoint cat "$(step_image)" /ca/config/ca.json \
        | python3 -I -c 'import json, sys
c = json.load(sys.stdin)
for p in c["authority"]["provisioners"]:
    if p["type"] == "ACME":
        p["challenges"] = p["challenges"] + ["http-01"]
c["db"]["dataSource"] = "/work/db"
json.dump(c, sys.stdout)' >"$work/acme-ca.json" && chmod 0644 "$work/acme-ca.json"
}
acme_try() { # names: one line "NAME issued" or "NAME refused" each, then the template's refusals
    local hosts=() n
    for n in step-ca.svc.aether.localhost "$@"; do hosts+=(--add-host "$n:127.0.0.1"); done
    docker run --rm --network none --read-only --cap-drop ALL --user "$AETHERSPARK_UID:$AETHERSPARK_GID" \
        --sysctl net.ipv4.ip_unprivileged_port_start=80 "${hosts[@]}" \
        --tmpfs "/work:mode=0700,uid=$AETHERSPARK_UID,gid=$AETHERSPARK_GID" -e STEPPATH=/work/.step -e HOME=/work \
        -v "${COMPOSE_PROJECT_NAME}_step-ca:/ca:ro" -v "$work/acme-ca.json:/acme/ca.json:ro" \
        -v "$AETHERSPARK_SECRETS_DIR/step-ca-password:/s/pw:ro" --entrypoint sh "$(step_image)" -c '
        step-ca /acme/ca.json --password-file /s/pw >/work/ca.log 2>&1 &
        for _ in $(seq 1 30); do grep -q "Serving HTTPS" /work/ca.log && break; sleep 1; done
        for n in "$@"; do
            if timeout 60 step ca certificate "$n" "/work/$n.crt" "/work/$n.key" --provisioner traefik \
                --ca-url https://step-ca.svc.aether.localhost:9000 --root /ca/certs/root_ca.crt \
                --standalone >/dev/null 2>&1; then echo "$n issued"; else echo "$n refused"; fi
        done
        echo "template refusals: $(grep -c "the traefik provisioner does not issue" /work/ca.log)"' sh "$@"
}
acme_has() { grep -qx "$1" <<<"$acme_out" || { printf '%s\n' "$acme_out"; return 1; }; }
if acme_copy; then
    acme_out="$(acme_try whoami.aether.localhost backup.aether.localhost x.svc.aether.localhost 2>&1)"
    check "it issues a name one label under the suffix (whoami)" acme_has 'whoami.aether.localhost issued'
    check "it refuses the NAS's name, so only nas-backup issues it" acme_has 'backup.aether.localhost refused'
    check "it refuses two labels under the suffix (x.svc)" acme_has 'x.svc.aether.localhost refused'
    check "both refusals are the template's own" acme_has 'template refusals: 2'
else
    fail "a copy of the stack's ca.json for the ACME check"
fi

echo "--- postgres-auth: TLS only, Keycloak's role only (C3, C3b), no secret in its metadata (C5)"
on_pki "$foreign_root && cat f.crt" >"$work/pg/foreign.crt" 2>/dev/null && chmod 0644 "$work/pg/foreign.crt"
# Without a foreign root the "foreign root" refusal below would pass on nothing
grep -q 'BEGIN CERTIFICATE' "$work/pg/foreign.crt" || { fail "a foreign root for the database client"; exit 1; }
check "keycloak signs in over TLS checked with the CA's root and the name (verify-full)" \
    pg_is keycloak keycloak keycloak "$pg_tls" "select current_user"
check "the connection is encrypted, TLS 1.2 or newer" pg_is t keycloak keycloak "$pg_tls" \
    "select ssl and version in ('TLSv1.2', 'TLSv1.3') from pg_stat_ssl where pid = pg_backend_pid()"
check "keycloak owns its database (creates a table)" pgc keycloak keycloak "$pg_tls" \
    "create table stack_test_probe (id int)"
refuse "a plain connection is refused (hostssl only)" \
    pgc keycloak keycloak "host=$pg dbname=keycloak sslmode=disable" "select 1"
refuse "a wrong password is refused" pgc keycloak wrong "$pg_tls" "select 1"
refuse "the superuser cannot sign in over the network, even with its password" \
    pgc postgres superuser "host=$pg dbname=postgres sslmode=verify-full sslrootcert=/test/root.crt" "select 1"
refuse "keycloak cannot open another database" \
    pgc keycloak keycloak "host=$pg dbname=postgres sslmode=verify-full sslrootcert=/test/root.crt" "select 1"
refuse "libpq (verify-full) refuses postgres-auth under a foreign root" \
    pgc keycloak keycloak "host=$pg dbname=keycloak sslmode=verify-full sslrootcert=/test/foreign.crt" "select 1"
pg_ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$(dc ps -q postgres-auth)" | awk '{print $1}')"
refuse "libpq (verify-full) refuses postgres-auth by address (not its name)" \
    pgc keycloak keycloak "host=$pg_ip dbname=keycloak sslmode=verify-full sslrootcert=/test/root.crt" "select 1"
hba_matches() { # pg_hba.conf's keycloak line admits exactly the db-auth network's subnet
    local net hba
    net="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "${COMPOSE_PROJECT_NAME}_db-auth")"
    hba="$(awk '$1 == "hostssl" && $2 == "keycloak" {print $4}' "$repo/deploy/compose/stack/postgres-auth/pg_hba.conf")"
    [ -n "$net" ] && [ "$net" = "$hba" ] || { echo "db-auth $net, pg_hba.conf $hba"; return 1; }
}
check "pg_hba.conf admits the db-auth network's subnet, nothing wider" hba_matches
pg_secrets_hidden() { # in no process environment of the container, not in inspect, not in its log
    local id s
    id="$(dc ps -q postgres-auth)"
    docker exec "$id" bash -c '
        for s in /run/secrets/*; do
            for e in /proc/[0-9]*/environ; do
                if tr "\0" "\n" <"$e" 2>/dev/null | grep -qF -f "$s"; then echo "$s in $e"; exit 1; fi
            done
        done' || return 1
    for s in postgres-auth-superuser-password keycloak-db-password; do
        if docker inspect "$id" | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in inspect"; return 1; fi
        if docker logs "$id" 2>&1 | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in the log"; return 1; fi
    done
}
check "no secret value in postgres-auth's process environments, inspect output or log (C5)" pg_secrets_hidden
# Within a reload period: with 3-minute certificates the renewer may have just replaced the files
check "postgres-auth serves the certificate in its volume" pg_reloaded

echo "--- postgres-data: TLS only, its two runtime roles only, rows not tables (C3, C3b, C5, D8, D10)"
# A client on ingest: psql in postgres-data's own image and service definition, as on_db for
# postgres-auth. The password sources: ingester, pipeline, owner, superuser, or a wrong one
pgd=postgres-data.svc.aether.localhost
cat >"$work/pg/client-data.sh" <<'EOF'
set -euo pipefail
user=$1 source=$2 conninfo=$3 sql=$4
{
    printf '*:*:*:%s:' "$user"
    case $source in
        ingester|pipeline|owner|superuser|price-job) cat "/run/secrets/postgres-data-$source-password" ;;
        *) printf 'not-the-password' ;;
    esac
    printf '\n'
} >/tmp/pgpass
chmod 0600 /tmp/pgpass
PGPASSFILE=/tmp/pgpass psql "user=$user connect_timeout=5 $conninfo" -X -q -t -A -v ON_ERROR_STOP=1 -c "$sql"
EOF
on_data() { dc run --rm --no-deps -T --entrypoint bash -v "$work/pg:/test:ro" postgres-data "$@"; }
pgdc() { on_data /test/client-data.sh "$@"; }
pgd_tls="host=$pgd dbname=research sslmode=verify-full sslrootcert=/test/root.crt"
pgd_is() { # expected output, then pgdc's arguments
    local want=$1 got
    shift
    got="$(pgdc "$@")" || return 1
    [ "$got" = "$want" ] || { echo "got: $got"; return 1; }
}
# The migration owner, on the server's own socket inside its container (as migrate.sh signs in)
owner_sql() {
    docker exec -i "$(dc ps -q postgres-data)" bash -c '
        umask 077
        { printf "*:*:*:data_owner:"; cat /run/secrets/postgres-data-owner-password; printf "\n"; } >/tmp/owner.pgpass
        PGPASSFILE=/tmp/owner.pgpass psql -h /var/run/postgresql -U data_owner -d research -X -q -t -A -v ON_ERROR_STOP=1 -c "$1"
        code=$?; rm -f /tmp/owner.pgpass; exit $code' _ "$1"
}
owner_is() { # expected output, SQL
    local got
    got="$(owner_sql "$2")" || return 1
    [ "$got" = "$1" ] || { echo "got: $got"; return 1; }
}
check "ingester signs in over TLS checked with the CA's root and the name (verify-full)" \
    pgd_is ingester ingester ingester "$pgd_tls" "select current_user"
check "pipeline signs in over TLS checked with the CA's root and the name (verify-full)" \
    pgd_is pipeline pipeline pipeline "$pgd_tls" "select current_user"
check "the connection is encrypted, TLS 1.2 or newer" pgd_is t ingester ingester "$pgd_tls" \
    "select ssl and version in ('TLSv1.2', 'TLSv1.3') from pg_stat_ssl where pid = pg_backend_pid()"
refuse "a plain connection is refused (hostssl only)" \
    pgdc ingester ingester "host=$pgd dbname=research sslmode=disable" "select 1"
refuse "a wrong password is refused" pgdc ingester wrong "$pgd_tls" "select 1"
refuse "the superuser cannot sign in over the network, even with its password" \
    pgdc postgres superuser "$pgd_tls" "select 1"
refuse "the migration owner cannot sign in over the network, even with its password" \
    pgdc data_owner owner "$pgd_tls" "select 1"
refuse "the ingester cannot open another database" \
    pgdc ingester ingester "host=$pgd dbname=postgres sslmode=verify-full sslrootcert=/test/root.crt" "select 1"
refuse "libpq (verify-full) refuses postgres-data under a foreign root" \
    pgdc ingester ingester "host=$pgd dbname=research sslmode=verify-full sslrootcert=/test/foreign.crt" "select 1"
pgd_ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$(dc ps -q postgres-data)" | awk '{print $1}')"
refuse "libpq (verify-full) refuses postgres-data by address (not its name)" \
    pgdc ingester ingester "host=$pgd_ip dbname=research sslmode=verify-full sslrootcert=/test/root.crt" "select 1"
hba_data_matches() { # every hostssl line of postgres-data's pg_hba.conf admits exactly the ingest subnet
    local net lines
    net="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "${COMPOSE_PROJECT_NAME}_ingest")"
    lines="$(awk '$1 == "hostssl" {print $4}' "$repo/deploy/compose/stack/postgres-data/pg_hba.conf" | sort -u)"
    [ -n "$net" ] && [ "$lines" = "$net" ] || { echo "ingest $net, pg_hba.conf: $lines"; return 1; }
}
check "pg_hba.conf admits the ingest network's subnet, nothing wider" hba_data_matches
check "the migrations are applied and recorded with their SHA-256" \
    owner_sql "select count(*) = 1 from meta.migrations where name = '0001_schemas.sql' and length(sha256) = 64"
# D8 with a table of the owner's in each schema: the runtime roles get rows, never tables
check "the migration owner creates a probe table in ref and in pipeline" \
    owner_sql "create table if not exists ref.stack_test_probe (id int); create table if not exists pipeline.stack_test_probe (id int)"
check "the ingester writes and reads rows in ref (default privileges)" \
    pgdc ingester ingester "$pgd_tls" "insert into ref.stack_test_probe values (1); select count(*) from ref.stack_test_probe"
check "the pipeline inserts and reads rows in pipeline" \
    pgdc pipeline pipeline "$pgd_tls" "insert into pipeline.stack_test_probe values (1); select count(*) from pipeline.stack_test_probe"
refuse "the pipeline cannot update rows in pipeline (insert only)" \
    pgdc pipeline pipeline "$pgd_tls" "update pipeline.stack_test_probe set id = 2"
refuse "the ingester cannot drop the owner's table" pgdc ingester ingester "$pgd_tls" "drop table ref.stack_test_probe"
refuse "the pipeline cannot drop the owner's table" pgdc pipeline pipeline "$pgd_tls" "drop table pipeline.stack_test_probe"
refuse "the ingester cannot create a table in its own schema" pgdc ingester ingester "$pgd_tls" "create table ref.stack_test_new (id int)"
refuse "the pipeline cannot create a table in its own schema" pgdc pipeline pipeline "$pgd_tls" "create table pipeline.stack_test_new (id int)"
refuse "the ingester cannot create a table in public" pgdc ingester ingester "$pgd_tls" "create table public.stack_test_new (id int)"
refuse "the pipeline cannot delete anomaly records (5a: it only adds them)" pgdc pipeline pipeline "$pgd_tls" "delete from pipeline.anomalies"
refuse "the pipeline cannot change anomaly records" pgdc pipeline pipeline "$pgd_tls" "update pipeline.anomalies set kept_out = false"
refuse "the ingester cannot read the pipeline's schema" pgdc ingester ingester "$pgd_tls" "select count(*) from pipeline.stack_test_probe"
refuse "the pipeline cannot read the ingester's schema" pgdc pipeline pipeline "$pgd_tls" "select count(*) from ref.stack_test_probe"
check "neither runtime role holds another role (no pg_* role)" pgd_is 0 ingester ingester "$pgd_tls" \
    "select count(*) from pg_auth_members m join pg_roles u on u.oid = m.member where u.rolname in ('ingester', 'pipeline', 'data_owner')"
check "the owner's probe tables are removed again" \
    owner_sql "drop table ref.stack_test_probe; drop table pipeline.stack_test_probe"
pgd_secrets_hidden() { # in no process environment of the container, not in inspect, not in its log
    local id s
    id="$(dc ps -q postgres-data)"
    docker exec "$id" bash -c '
        for s in /run/secrets/*; do
            for e in /proc/[0-9]*/environ; do
                if tr "\0" "\n" <"$e" 2>/dev/null | grep -qF -f "$s"; then echo "$s in $e"; exit 1; fi
            done
        done' || return 1
    for s in postgres-data-superuser-password postgres-data-owner-password postgres-data-ingester-password postgres-data-pipeline-password; do
        if docker inspect "$id" | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in inspect"; return 1; fi
        if docker logs "$id" 2>&1 | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in the log"; return 1; fi
    done
}
check "no secret value in postgres-data's process environments, inspect output or log (C5)" pgd_secrets_hidden
pgd_reloaded() { # within two reload periods
    for _ in $(seq 1 9); do tls_py ingest postgres-data-tls "$pgd" 5432 yes - >/dev/null 2>&1 && return 0; sleep 5; done
    tls_py ingest postgres-data-tls "$pgd" 5432 yes -
}
check "postgres-data serves the certificate in its volume" pgd_reloaded

echo "--- clickhouse: TLS ports only, no default user, the pipeline's rows only, no table functions (C3, C3b, C5, D8, D10)"
# A client on ingest: clickhouse-client in ClickHouse's own image and service definition, as on_data
# for postgres-data. It checks the chain against the CA's root, but not the name (clickhouse-client
# does not), so the name and address checks use tls.py. The password sources: pipeline, owner, or a
# wrong one; the password goes through a client file in the container's in-memory /tmp.
ch=clickhouse.svc.aether.localhost
cat >"$work/pg/client-ch.sh" <<'EOF'
set -euo pipefail
user=$1 source=$2 sql=$3
{
    printf '<clickhouse><user>%s</user><password>' "$user"
    case $source in
        pipeline|owner) cat "/run/secrets/clickhouse-$source-password" ;;
        *) printf 'not-the-password' ;;
    esac
    printf '</password><openSSL><client><loadDefaultCAFile>false</loadDefaultCAFile>'
    printf '<caConfig>/test/root.crt</caConfig><verificationMode>strict</verificationMode></client></openSSL></clickhouse>'
} >/tmp/client.xml
clickhouse-client --config-file /tmp/client.xml --host clickhouse.svc.aether.localhost --port 9440 --secure -q "$sql"
EOF
chc() { dc run --rm --no-deps -T --entrypoint bash -v "$work/pg:/test:ro" clickhouse /test/client-ch.sh "$@"; }
chc_is() { # expected output, then chc's arguments
    local want=$1 got
    shift
    got="$(chc "$@")" || return 1
    [ "$got" = "$want" ] || { echo "got: $got"; return 1; }
}
# The migration owner, from the server's own loopback (as run.sh and migrate.sh sign in)
owner_ch() { docker exec "$(dc ps -q clickhouse)" clickhouse-client --config-file /tmp/clickhouse/owner-client.xml -q "$1"; }
check "pipeline signs in over TLS (native protocol), checked with the CA's root" \
    chc_is pipeline pipeline pipeline "SELECT currentUser()"
check "the native TLS port serves the certificate in its volume, chain and name checked" \
    tls_py ingest clickhouse-tls "$ch" 9440 no /test/root.crt
check "the HTTPS port serves the certificate in its volume, chain and name checked" \
    tls_py ingest clickhouse-tls "$ch" 8443 no /test/root.crt
refuse "a client refuses clickhouse under a foreign root" tls_py ingest clickhouse-tls "$ch" 9440 no /test/foreign.crt
ch_ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$(dc ps -q clickhouse)" | awk '{print $1}')"
refuse "a client refuses clickhouse by address (not its name)" tls_py ingest clickhouse-tls "$ch_ip" 9440 no /test/root.crt
ch_listens() { # 8443 and 9440 only (Docker's resolver on 127.0.0.11 is not the server's)
    local got
    got="$(docker exec "$(dc ps -q clickhouse)" sh -c 'cat /proc/net/tcp /proc/net/tcp6 2>/dev/null' |
        awk '$4 == "0A" && $2 !~ /^0B00007F:/ {split($2, a, ":"); print a[2]}' | sort -u | tr '\n' ' ')"
    [ "$got" = "20FB 24E0 " ] || { echo "listening (hex ports): $got"; return 1; }
}
check "nothing listens but 8443 (HTTPS) and 9440 (native TLS)" ch_listens
ch_plain_closed() { # the upstream image's plaintext, MySQL, PostgreSQL, interserver and gRPC ports
    dc run --rm --no-deps -T --entrypoint bash clickhouse -c '
        for p in 8123 9000 9004 9005 9009 9100 9363; do
            if (echo >"/dev/tcp/clickhouse.svc.aether.localhost/$p") 2>/dev/null; then echo "$p open"; exit 1; fi
        done'
}
check "the plaintext, MySQL, PostgreSQL, interserver and gRPC ports are closed" ch_plain_closed
refuse "a wrong password is refused" chc pipeline wrong "SELECT 1"
refuse "there is no default user" chc default wrong "SELECT 1"
refuse "the migration owner cannot sign in over the network, even with its password" chc data_owner owner "SELECT 1"
users_match() { # users.xml admits the pipeline from exactly the ingest network's subnet
    local net ips
    net="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "${COMPOSE_PROJECT_NAME}_ingest")"
    ips="$(sed -n '/<pipeline>/,/<\/pipeline>/s/.*<ip>\(.*\)<\/ip>.*/\1/p' "$repo/deploy/compose/stack/clickhouse/users.xml")"
    [ -n "$net" ] && [ "$ips" = "$net" ] || { echo "ingest $net, users.xml: $ips"; return 1; }
}
check "users.xml admits the pipeline from the ingest network's subnet, nothing wider" users_match
check "the migrations are applied and recorded with their SHA-256" \
    owner_ch "SELECT throwIf(count() != 8) FROM meta.migrations WHERE name IN ('0001_facts.sql', '0002_facts_as_of.sql', '0003_membership_as_of.sql', '0004_anomalies_as_of.sql', '0005_company_anomalies_as_of.sql', '0006_standard_items.sql', '0007_standard_items_partners.sql', '0008_standard_items_debt.sql') AND length(sha256) = 64"
# The house mapping (migrations 0006 to 0008, screener.md decision 12): every figure has its
# items, ranked 1, 2, ... without a gap, one version, each item once a figure
check "the house mapping holds the seven figures, each ranked from 1 without a gap, one version" \
    owner_ch "SELECT throwIf(uniqExact(figure) != 7 OR uniqExact(version) != 1 OR countIf(n != r) > 0 OR count() != uniqExact((figure, concept))) FROM (SELECT figure, concept, version, rank AS r, row_number() OVER (PARTITION BY figure ORDER BY rank) AS n FROM research.standard_items)"
check "the as-of view exists (migration 0002) and the owner reads it" \
    owner_ch "SELECT count() FROM research.facts_as_of(as_of = '2000-01-01 00:00:00.000')"
# D14 (4c2b): membership as known on a moment, through the view (migration 0003), on made-up float
# facts of companies 7654330 to 7654342 (membership_cases.sql), inserted by the owner and removed
# after. Each answer row reads 'cik/fiscal year=float member|not float date accession number'.
check "the membership view exists (migration 0003) and the owner reads it" \
    owner_ch "SELECT count() FROM research.membership_as_of(as_of = '2000-01-01 00:00:00.000')"
check "D14: the owner inserts the cases' float facts" owner_ch "$(cat "$repo/tests/stack/membership_cases.sql")"
members() { # moment, the CIKs (comma separated), then the expected rows ('; ' between them)
    local got
    got="$(owner_ch "SELECT arrayStringConcat(arraySort(groupArray(concat(toString(cik), '/', toString(fiscal_year), '=', toString(public_float), if(member, ' member ', ' not '), toString(float_date), ' ', accession_no))), '; ') FROM research.membership_as_of(as_of = '$1') WHERE cik IN ($2)")" || return 1
    [ "$got" = "$3" ] || { echo "as of $1: $got"; return 1; }
}
later="2026-06-01 00:00:00.000"
check "D14: a millisecond before the first 10-K's acceptance, no company" \
    members "2025-02-03 20:59:59.999" "$(seq -s, 7654330 7654342)" ""
check "D14: one float: a member (USD 900 M) and a non-member (USD 500 M)" members "$later" 7654330,7654331 \
    "7654330/2025=900000000 member 2025-06-30 0007654330-26-000001; 7654331/2025=500000000 not 2025-06-30 0007654331-26-000001"
check "D14: two values in one 10-K: the earliest counts (3M)" members "$later" 7654332 \
    "7654332/2025=800000000 member 2025-06-30 0007654332-26-000001"
check "D14: per share class only: the classes' sum at the earliest date; a total of 0 beside them: their sum too" \
    members "$later" 7654333,7654334 \
    "7654333/2025=750000000 member 2025-06-30 0007654333-26-000001; 7654334/2025=800000000 member 2025-06-30 0007654334-26-000001"
check "D14: a float of 0 in a spin-off's first year: not a member" members "$later" 7654335 \
    "7654335/2025=0 not 2025-06-30 0007654335-26-000001"
d14_amendment() { # the old answer until the 10-K/A's acceptance, the new one from it, and after a later 10-K/A without a float
    members "2026-04-01 19:59:59.999" 7654336 "7654336/2025=650000000 not 2025-06-30 0007654336-26-000001" &&
        members "2026-04-01 20:00:00.000" 7654336 "7654336/2025=720000000 member 2025-06-30 0007654336-26-000002" &&
        members "$later" 7654336 "7654336/2025=720000000 member 2025-06-30 0007654336-26-000002"
}
check "D14: a 10-K/A that crosses USD 700 M: the old answer before its acceptance, the new one from it; a later 10-K/A without a float changes nothing" d14_amendment
check "D14: a combined 10-K: each registrant its own float (Alphabet's 0 and Google Inc.'s in 2015)" \
    members "$later" 7654337,7654338 \
    "7654337/2025=0 not 2025-06-30 0007654337-26-000001; 7654338/2025=311000000000 member 2025-06-30 0007654337-26-000001"
d14_one_year() { # Honeywell: its second 10-K states the first one's fiscal year (the owner's choice A of 2026-12-06)
    members "2025-02-03 21:00:00.000" 7654339 "7654339/2024=900000000 member 2024-06-28 0007654339-25-000001" &&
        members "$later" 7654339 "7654339/2024=1500000000 member 2025-06-30 0007654339-26-000001"
}
check "D14: two 10-Ks stating one fiscal year: the later one counts for that year, no row for the next (Honeywell)" d14_one_year
check "D14: a 10-Q's float never counts" members "$later" 7654340 \
    "7654340/2025=500000000 not 2025-06-30 0007654340-26-000001"
check "D14: another member's float (a joint venture) neither adds nor moves the date" members "$later" 7654341 \
    "7654341/2025=650000000 not 2025-06-30 0007654341-26-000001"
check "D14: two 10-K/As accepted the same millisecond: the later accession number" members "$later" 7654342 \
    "7654342/2025=640000000 not 2025-06-30 0007654342-26-000003"
refuse "the pipeline cannot read the membership view (for the readers to come)" chc pipeline pipeline \
    "SELECT count() FROM research.membership_as_of(as_of = '2000-01-01 00:00:00.000')"
d14_removed() {
    owner_ch "DELETE FROM research.facts WHERE cik BETWEEN 7654330 AND 7654342 SETTINGS lightweight_deletes_sync = 2" &&
        owner_ch "SELECT throwIf(count() != 0) FROM research.facts WHERE cik BETWEEN 7654330 AND 7654342"
}
check "D14: the cases' facts are removed" d14_removed
# D9b (5b): flagged anomalies as known on a moment, through the view (migration 0004), on made-up
# facts of companies 7654350 to 7654369 (anomaly_cases.sql), inserted by the owner and removed
# after. Each answer row reads 'rule cik accession number[ vs the other's][ (detail)]'.
check "the anomalies view exists (migration 0004) and the owner reads it" \
    owner_ch "SELECT count() FROM research.anomalies_as_of(as_of = '2000-01-01 00:00:00.000')"
check "the anomalies view is SQL SECURITY INVOKER, written out: a reader needs its own right on the facts" \
    owner_ch "SELECT throwIf(count() != 1) FROM system.tables WHERE database = 'research' AND name = 'anomalies_as_of' AND create_table_query LIKE '%SQL SECURITY INVOKER%'"
check "D9b: the owner inserts the cases' facts" owner_ch "$(cat "$repo/tests/stack/anomaly_cases.sql")"
flags() { # moment, the CIKs (comma separated), then the expected rows ('; ' between them)
    local got
    got="$(owner_ch "SELECT arrayStringConcat(arraySort(groupArray(concat(rule, ' ', toString(cik), ' ', accession_no, if(other_accession_no IN ('', accession_no), '', concat(' vs ', other_accession_no)), if(detail = '', '', concat(' (', detail, ')'))))), '; ') FROM research.anomalies_as_of(as_of = '$1') WHERE cik IN ($2)")" || return 1
    [ "$got" = "$3" ] || { echo "as of $1: $got"; return 1; }
}
d9_later="2026-06-01 00:00:00.000"
check "D9b: balance-identity: off by more than its rounding, and two exact values one apart; off by less is clean" \
    flags "$d9_later" 7654350,7654351,7654352 \
    "balance-identity 7654350 0007654350-26-000001 (decimals -6); balance-identity 7654352 0007654352-26-000001 (both exact)"
check "D9b: negative-value: a negative revenue; a zero one and a negative one with a dimension are clean" \
    flags "$d9_later" 7654353,7654354 "negative-value 7654353 0007654353-26-000001"
check "D9b: scale: nothing before the later 10-K's acceptance" \
    flags "2026-02-02 20:59:59.999" "$(seq -s, 7654355 7654361)" ""
check "D9b: scale: x 1,000, x 1,000,000, x 1/1,000 and x -1,000 against the first filing; x 998 is clean; later filings against the reference only; a first value of 0 is never the reference" \
    flags "$d9_later" "$(seq -s, 7654355 7654361)" \
    "scale 7654355 0007654355-26-000001 vs 0007654355-25-000001 (x 1000); scale 7654356 0007654356-26-000001 vs 0007654356-25-000001 (x 1000000); scale 7654357 0007654357-26-000001 vs 0007654357-25-000001 (x 0.001); scale 7654358 0007654358-26-000001 vs 0007654358-25-000001 (x 1000); scale 7654360 0007654360-26-000001 vs 0007654360-25-000001 (x 1000); scale 7654361 0007654361-26-000002 vs 0007654361-26-000001 (x 1000)"
check "D9b: form-period: a 10-K stating Q4" \
    flags "$d9_later" 7654362 "form-period 7654362 0007654362-26-000001 (10-K states Q4)"
d9_label() { # nothing before the odd 10-K's acceptance; then it; then also the 10-K/A with another offset
    flags "2025-02-03 20:59:59.999" 7654363 "" &&
        flags "2025-03-03 20:59:59.999" 7654363 "fiscal-year-label 7654363 0007654363-25-000001 (offset -1, usual 0)" &&
        flags "$d9_later" 7654363 "fiscal-year-label 7654363 0007654363-25-000001 (offset -1, usual 0); fiscal-year-label 7654363 0007654363-25-000002 (offset 1, usual 0)"
}
check "D9b: fiscal-year-label: a filing off the company's usual offset, from its acceptance on, and an amendment off it" d9_label
check "D9b: fiscal-year-label: a tie of two flags both" \
    flags "$d9_later" 7654364 "fiscal-year-label 7654364 0007654364-23-000001 (offset 0, usual a tie); fiscal-year-label 7654364 0007654364-24-000001 (offset -1, usual a tie)"
check "D9b: fiscal-year-label: a 52/53-week year ending on 1 January counts as December" \
    flags "$d9_later" 7654365,7654366 "fiscal-year-label 7654365 0007654365-23-000001 (offset -1, usual 0)"
d9_repeat() { # nothing before the second 10-K's acceptance; then both, under both rules; a 10-K/A is no repeat
    flags "2026-02-02 20:59:59.999" 7654367,7654368 "" &&
        flags "$d9_later" 7654367,7654368 "fiscal-year-label 7654367 0007654367-25-000001 (offset 0, usual a tie); fiscal-year-label 7654367 0007654367-26-000001 (offset 1, usual a tie); repeated-period 7654367 0007654367-25-000001 vs 0007654367-26-000001 (2 filings state 2024 FY); repeated-period 7654367 0007654367-26-000001 vs 0007654367-25-000001 (2 filings state 2024 FY)"
}
check "D9b: repeated-period: two original 10-Ks stating one year (Honeywell); a 10-K with its 10-K/A is clean" d9_repeat
check "D9b: an original corrected by a 10-K/A stays flagged" \
    flags "$d9_later" 7654369 "negative-value 7654369 0007654369-25-000001"
refuse "the pipeline cannot read the anomalies view (for the readers to come)" chc pipeline pipeline \
    "SELECT count() FROM research.anomalies_as_of(as_of = '2000-01-01 00:00:00.000')"
# The flags for one company (migration 0005, research-brief.md): the same rows as 0004's view for
# that company, for every D9b case, at a moment before the later filings and after them all
check "the company flags view is SQL SECURITY INVOKER, written out" \
    owner_ch "SELECT throwIf(count() != 1) FROM system.tables WHERE database = 'research' AND name = 'company_anomalies_as_of' AND create_table_query LIKE '%SQL SECURITY INVOKER%'"
company_flags_same() {
    local cik at rows whole one
    rows="rule, cik, accession_no, known_at, fact_hash, concept, unit, period_start, period_end, dimensions, value, other_accession_no, other_fact_hash, other_value, detail"
    for at in "2025-02-03 20:59:59.999" "2026-02-02 20:59:59.999" "$d9_later"; do
        for cik in $(seq 7654350 7654369); do
            whole="$(owner_ch "SELECT $rows FROM research.anomalies_as_of(as_of = '$at') WHERE cik = $cik ORDER BY ALL FORMAT TSV")" || return 1
            one="$(owner_ch "SELECT $rows FROM research.company_anomalies_as_of(cik = $cik, as_of = '$at') ORDER BY ALL FORMAT TSV")" || return 1
            [ "$whole" = "$one" ] || { echo "$cik as of $at: the company view differs"; return 1; }
        done
    done
}
check "D9b through the company flags view: each case's rows equal the whole view's, at three moments" company_flags_same
refuse "the pipeline cannot read the company flags view" chc pipeline pipeline \
    "SELECT count() FROM research.company_anomalies_as_of(cik = 1, as_of = '2000-01-01 00:00:00.000')"
d9b_removed() {
    owner_ch "DELETE FROM research.facts WHERE cik BETWEEN 7654350 AND 7654369 SETTINGS lightweight_deletes_sync = 2" &&
        owner_ch "SELECT throwIf(count() != 0) FROM research.facts WHERE cik BETWEEN 7654350 AND 7654369"
}
check "D9b: the cases' facts are removed" d9b_removed
# The company brief (WP4b.1, research-brief.md) on made-up companies 7654370 to 7654382
# (brief_cases.sql, brief_cases_pg.sql), inserted by the owner and removed after. Each expected
# brief (tests/stack/brief/) was written by hand from the case, never from the command's output;
# the comparison keeps the figure and flag lines, spaces squeezed (brief_norm). The valuation's lines
# (each starts with "valuation") are compared by their own cases, with the price store's (below).
brief_() { bash "$repo/deploy/compose/stack/brief.sh" "$@"; }
brief_norm() { awk '/^brief: / || /^as known on: / || /jobs queued or running/ || /^valuation/ || /^$/ {next} {gsub(/ +/, " "); sub(/^ /, ""); print}'; }
brief_is() { # the expected brief's name, then the brief's arguments
    local name=$1 out
    shift
    out="$(brief_ "$@" 2>&1)" || { echo "exit $?: $out"; return 1; }
    [ "$(printf '%s\n' "$out" | brief_norm)" = "$(cat "$repo/tests/stack/brief/$name.txt")" ] ||
        { diff <(printf '%s\n' "$out" | brief_norm) "$repo/tests/stack/brief/$name.txt"; return 1; }
}
brief_says() { # expected exit status, a text its output must hold, then the brief's arguments
    local want=$1 text=$2 out status=0
    shift 2
    out="$(brief_ "$@" 2>&1)" || status=$?
    [ "$status" = "$want" ] || { echo "exit $status, not $want: $out"; return 1; }
    [[ "$out" == *"$text"* ]] || { echo "no '$text' in: $out"; return 1; }
}
check "brief: the owner inserts the cases' facts" owner_ch "$(cat "$repo/tests/stack/brief_cases.sql")"
check "brief: the owner inserts the cases' companies and tickers" owner_sql "$(cat "$repo/tests/stack/brief_cases_pg.sql")"
check "brief: the seven standard figures, two fiscal years and the balance sheet at the 10-Q's date and the year end, each with its filing and acceptance time; a quarter's net income is no year" \
    brief_is plain-2025-06-30 7654370 2025-06-30
check "brief: before the 10-Q, one balance-sheet date" brief_is plain-2025-03-01 7654370 2025-03-01
check "brief: a date in winter is the end of that day in New York, 05:00 UTC the next day" \
    brief_says 0 "as known on: 2025-03-01 23:59:59 New York (2025-03-02 04:59:59 UTC)" 7654370 2025-03-01
check "brief: ... in summer, 04:00 UTC the next day" \
    brief_says 0 "as known on: 2025-06-30 23:59:59 New York (2025-07-01 03:59:59 UTC)" 7654370 2025-06-30
check "brief: a moment is taken as given" \
    brief_says 0 "as known on: 2025-06-30 17:00:00 New York (2025-06-30 21:00:00 UTC)" 7654370 2025-06-30T21:00:00Z
check "brief: the day before the 10-K (accepted 16:00 in New York the next day): nothing known, no error" \
    brief_is nothing-known 7654370 2025-02-09
check "brief: the fallback items in their order, restricted cash named, non-current debt labelled, the two dates' items differing said" \
    brief_is fallbacks 7654371 2025-06-30
check "brief: a year as first stated (Revenues)" brief_is restated-2018 7654372 2018-06-30
check "brief: the same year restated under another item by a later 10-K replaces it (ASC 606)" brief_is restated-2019 7654372 2019-06-30
check "brief: a 52/53-week year; a 10-Q's trailing twelve months are no fiscal year" brief_is weeks-2025 7654373 2025-06-30
check "brief: a year end stated with another start by a later 10-K: the later filing's" brief_is weeks-2026 7654373 2026-06-30
check "brief: a change of fiscal year: the older year does not overlap the newer; both 10-Ks state 2024 (repeated-period beside each)" \
    brief_is year-change 7654374 2025-06-30
check "brief: a footnote's later date does not move the balance-sheet date" brief_is footnote 7654375 2025-06-30
check "brief: a negative revenue with its negative-value flag" brief_is negative 7654376 2025-06-30
check "brief: a filing-level flag (form-period) beside its filing's figure" brief_is form-period 7654377 2025-06-30
check "brief: revenue in euros only: not reported, its unit named" brief_is euro 7654378 2025-06-30
check "brief: a company outside the universe with facts: its brief, so labelled" brief_is outside 7654381 2025-06-30
check "brief: an insurer with net income only: its fiscal years from net income (as the screener's), the second items' notes" \
    brief_is insurer 7654382 2025-06-30
check "brief: ... its header" brief_says 0 "brief: (no name recorded) (CIK 7654381, not in the universe)" 7654381 2025-06-30
check "brief: a ticker, lower case, one company on two exchanges: found once, today's" \
    brief_says 0 "brief: Brief Plain Co (CIK 7654370, ticker BRFA (today's))" brfa 2025-06-30
check "brief: a ticker that ended is no company's today (exit 1)" brief_says 1 "no company has the ticker BRFB today" BRFB
check "brief: a ticker open for two companies is refused, naming both (exit 1)" \
    brief_says 1 "names several companies today; use one CIK: 7654372 7654373" BRFC
check "brief: an unknown ticker is refused (exit 1)" brief_says 1 "no company has the ticker ZZZZQ today" ZZZZQ
check "brief: an unknown CIK is refused (exit 1)" brief_says 1 "no company with CIK 7654389 is known" 7654389
check "brief: a wrong call is exit 2" brief_says 2 "usage: just brief"
check "brief: an impossible date is exit 2" brief_says 2 "not a real date" 7654370 2026-02-30
brief_hostile() { # filer text: the name, the unit and the flag's detail cleaned and cut
    local out c b a
    out="$(brief_ 7654379 2025-06-30 2>&1)" || { echo "$out"; return 1; }
    # Each cut at its cap: the name at 80 ('Hostile?[31m Corp?' is 18), the unit at 32
    # ('iso4217:?[31mEUR???' is 19), the detail at 120 ('10-K states Q4?[31m???' is 22)
    c="$(printf 'C%.0s' $(seq 62))" a="$(printf 'A%.0s' $(seq 13))" b="$(printf 'B%.0s' $(seq 98))"
    [[ "$out" == *"brief: Hostile?[31m Corp?$c (CIK 7654379)"* ]] || { echo "the name: $out"; return 1; }
    [[ "$out" == *"[not reported (unit iso4217:?[31mEUR???$a)]"* ]] || { echo "the unit: $out"; return 1; }
    [[ "$out" == *"form-period 0007654379-25-000001 (10-K states Q4?[31m???$b)"* ]] || { echo "the detail: $out"; return 1; }
    ! printf '%s' "$out" | LC_ALL=C grep "$(printf '[^[:print:]\t]')" >/dev/null || { echo "an unprintable byte (a carriage return included)"; return 1; }
    ! printf '%s' "$out" | grep "$(printf '\033')" >/dev/null || { echo "an escape"; return 1; }
}
check "brief: filer text with an escape, a carriage return, a NUL, an invalid byte and 10,000 characters: printed as '?', cut" brief_hostile
# The advisor's machine mode (WP4b.5, advisor-slice.md): brief.sh --tsv gives the table's values as
# typed records, ending with their count. The header, figure and flag lines rebuilt from the
# records with the brief's own layout must equal the brief's, so the advisor reads exactly them.
brief_tsv_same() { # the brief's arguments
    local human tsv rebuilt header
    human="$(brief_ "$@" 2>&1)" || { echo "the brief: exit $?: $human"; return 1; }
    tsv="$(brief_ --tsv "$@")" || { echo "--tsv: exit $?"; return 1; }
    ! printf '%s' "$tsv" | LC_ALL=C grep "$(printf '[^[:print:]\t]')" >/dev/null || { echo "an unprintable byte"; return 1; }
    [ "$(printf '%s\n' "$tsv" | tail -1 | cut -f1)" = end ] || { echo "the end line is not last: $tsv"; return 1; }
    [ "$(printf '%s\n' "$tsv" | awk -F'\t' '
        !($1 == "header" && NF == 8 || $1 == "fact" && NF == 13 || $1 == "flag" && NF == 6 || $1 == "end" && NF == 3) { bad++ }
        $1 == "fact" { f++ } $1 == "flag" { g++ } $1 == "end" { e = $2 " " $3 }
        END { print (bad == 0 && e == (f + 0) " " (g + 0)) }')" = 1 ] || { echo "the records' shape or count: $tsv"; return 1; }
    header="$(printf '%s\n' "$tsv" | awk -F'\t' '$1 == "header" {
        printf "brief: %s (CIK %s%s%s)\nas known on: %s New York (%s UTC)\n", $2, $3,
            ($4 == "-" ? "" : ", ticker " $4 " (today\047s)"), ($7 == 1 ? "" : ", not in the universe"), $6, $5
        if ($8 != 0) printf "%s jobs queued or running: figures may be incomplete\n", $8 }')"
    [ "$header" = "$(printf '%s\n' "$human" | awk '/^$/ { exit } { print }')" ] ||
        { echo "the header: $header"; return 1; }
    rebuilt="$(printf '%s\n' "$tsv" | awk -F'\t' '
        $1 == "fact" {
            source = ($11 == "") ? "" : sprintf("%s %s, accepted %s UTC", $10, $11, $12)
            notes = $8; if ($9 != "") notes = (notes == "" ? $9 : notes "; " $9)
            printf "%-17s %-40s %18s %-4s %s%s%s\n", $3, $4, $5, $6, $7, (notes == "" ? "" : " [" notes "]"),
                   (source == "" ? "" : "  " source)
        }
        $1 == "flag" { printf "  %s: %s%s%s\n", $2, $4, ($5 == "" ? "" : " " $5), ($6 == "" ? "" : " (" $6 ")") }' | brief_norm)"
    [ "$rebuilt" = "$(printf '%s\n' "$human" | grep -v '^flags' | brief_norm)" ] ||
        { diff <(printf '%s\n' "$rebuilt") <(printf '%s\n' "$human" | grep -v '^flags' | brief_norm); return 1; }
}
brief_tsv_each() { # each argument: one brief's arguments, space-separated
    local args
    for args in "$@"; do
        # shellcheck disable=SC2086 # the arguments are split on purpose
        brief_tsv_same $args || { echo "for: $args"; return 1; }
    done
}
check "advisor: brief.sh --tsv gives exactly the values of each made-up brief's table, as typed records with their count" \
    brief_tsv_each "7654370 2025-06-30" "7654370 2025-03-01" "7654370 2025-02-09" "7654371 2025-06-30" \
    "7654372 2018-06-30" "7654372 2019-06-30" "7654373 2025-06-30" "7654373 2026-06-30" "7654374 2025-06-30" \
    "7654375 2025-06-30" "7654376 2025-06-30" "7654377 2025-06-30" "7654378 2025-06-30" "7654381 2025-06-30" \
    "7654382 2025-06-30" "brfa 2025-06-30" "7654379 2025-06-30" "7654370 2025-06-30T21:00:00Z"
brief_tsv_refused() { # a refusal keeps the brief's exit status and gives no record at all
    local out status=0
    out="$(brief_ --tsv 7654389 2>/dev/null)" || status=$?
    [ "$status" = 1 ] && [ -z "$out" ] || { echo "unknown CIK: exit $status, records: $out"; return 1; }
    status=0
    out="$(brief_ --tsv 7654370 2026-02-30 2>/dev/null)" || status=$?
    [ "$status" = 2 ] && [ -z "$out" ] || { echo "impossible date: exit $status, records: $out"; return 1; }
}
check "advisor: a refused brief in --tsv mode keeps its exit status and gives no record" brief_tsv_refused
# advisor.sh end to end on a made-up company, with a stand-in for the model's engine only: every
# docker call for the chat's Compose file is answered by the stand-in, all others reach Docker. An
# answer with no number is shown; one with a number that is no label's value is withheld after
# its one retry; the figures are printed with their filings either way.
advisor_stand_in() {
    local bin="$work/advisor-bin" real out
    real="$(command -v docker)"
    mkdir -p "$bin"
    : >"$work/advisor-engine-calls"
    cat >"$bin/docker" <<EOF
#!/bin/bash
case "\$*" in
    *deploy/compose/llm/compose.yaml*" ps -q vllm") echo vllm-stand-in; exit 0 ;;
    *deploy/compose/llm/compose.yaml*" exec -T vllm python3 -I /chat/ask.py --json")
        request="\$(cat)"
        echo call >> "$work/advisor-engine-calls"
        case "\$request" in
            *"please fail"*) echo '{"content": "Revenue was 999 billion (F1)."}' ;;
            # The plain case's ratio at the 10-Q's date (310,000,000 / 1,550,000,000), as written
            *"please ratio"*) echo '{"content": "Long-term debt to equity was 0.20 at 2025-03-31 (D18)."}' ;;
            *) echo '{"content": "F1 is the revenue of the newer fiscal year."}' ;;
        esac
        exit 0 ;;
    *deploy/compose/llm/*) echo "stand-in: unexpected call: \$*" >&2; exit 9 ;;
esac
exec "$real" "\$@"
EOF
    chmod 755 "$bin/docker"
    out="$(printf 'What does F1 show?\nplease fail\nplease ratio\n/exit\n' |
        PATH="$bin:$PATH" bash "$repo/deploy/compose/stack/advisor.sh" 7654370 2025-06-30 2>&1)" ||
        { echo "exit $?: $out"; return 1; }
    [[ "$out" == *"model| F1 is the revenue of the newer fiscal year."* ]] || { echo "the shown answer: $out"; return 1; }
    [[ "$out" == *"answer withheld: 1 numbers are not the values"*"999 billion"* ]] || { echo "the withheld answer: $out"; return 1; }
    # The screener's figures reach the advisor: a ratio of the brief's long-term debt and equity
    [[ "$out" == *"model| Long-term debt to equity was 0.20 at 2025-03-31 (D18)."* ]] || { echo "the ratio's answer: $out"; return 1; }
    [ "$(printf '%s\n' "$out" | grep -c '^checked: numbers only, not statements$')" = 3 ] || { echo "the checked lines: $out"; return 1; }
    [[ "$out" == *"figures: Brief Plain Co (CIK 7654370)"* ]] || { echo "the header: $out"; return 1; }
    [[ "$out" != *"Revenue was 999 billion"* ]] || { echo "the withheld answer was shown: $out"; return 1; }
    [ "$(wc -l <"$work/advisor-engine-calls")" = 4 ] || { echo "engine calls: $(wc -l <"$work/advisor-engine-calls")"; return 1; }
    # The brief's refusals keep their exit status, and the engine is never asked
    local status
    : >"$work/advisor-engine-calls"
    status=0; out="$(PATH="$bin:$PATH" bash "$repo/deploy/compose/stack/advisor.sh" 7654389 </dev/null 2>&1)" || status=$?
    [ "$status" = 1 ] && [[ "$out" == *"no company with CIK 7654389 is known"* ]] || { echo "unknown CIK: exit $status: $out"; return 1; }
    status=0; out="$(PATH="$bin:$PATH" bash "$repo/deploy/compose/stack/advisor.sh" 7654370 2026-02-30 </dev/null 2>&1)" || status=$?
    [ "$status" = 2 ] || { echo "impossible date: exit $status: $out"; return 1; }
    [ ! -s "$work/advisor-engine-calls" ] || { echo "the engine was asked after a refusal"; return 1; }
}
check "advisor: advisor.sh on a made-up company with a stand-in engine: an answer shown, one withheld after its retry, a debt-to-equity ratio shown, the figures printed; the brief's refusals keep their status, the engine not asked" advisor_stand_in
brief_removed() {
    owner_ch "DELETE FROM research.facts WHERE cik BETWEEN 7654370 AND 7654382 SETTINGS lightweight_deletes_sync = 2" &&
        owner_ch "SELECT throwIf(count() != 0) FROM research.facts WHERE cik BETWEEN 7654370 AND 7654382" &&
        owner_sql "delete from ref.tickers where cik between 7654370 and 7654382; delete from ref.issuers where cik between 7654370 and 7654382"
}
check "brief: the cases' facts, companies and tickers are removed" brief_removed
# The screener (WP4b.2, screener.md) on made-up companies 7654390 to 7654398 and 7654400 to 7654405
# (screen_cases.sql, screen_cases_pg.sql), inserted by the owner and removed after. Each expected
# table (tests/stack/screen/) was written by hand from the cases, never from the command's output;
# other companies the stores hold at this point are left out of the comparison (the cases' CIKs
# only).
check "screen: the owner inserts the cases' facts" owner_ch "$(cat "$repo/tests/stack/screen_cases.sql")"
check "screen: the owner inserts the cases' companies and tickers" owner_sql "$(cat "$repo/tests/stack/screen_cases_pg.sql")"
screen_() { # a report folder of its own, then the screener's arguments
    local out=$1
    shift
    mkdir -p "$out"
    AETHERSPARK_REPORTS_DIR="$out" bash "$repo/deploy/compose/stack/screen.sh" "$@"
}
screen_cases() { awk -F, 'NR == 1 || ($1 >= 7654390 && $1 <= 7654398) || ($1 >= 7654400 && $1 <= 7654405)' "$1"; }
screen_is() { # the expected table's name, then the screener's arguments
    local name=$1 out got
    shift
    out="$work/screen-$name"
    rm -rf "$out"
    screen_ "$out" "$@" >"$out.log" 2>&1 || { tail -5 "$out.log"; return 1; }
    got="$(ls "$out"/screen-*.csv 2>/dev/null | head -1)"
    [ -n "$got" ] || { echo "no table written"; return 1; }
    [ "$(screen_cases "$got")" = "$(cat "$repo/tests/stack/screen/$name.csv")" ] ||
        { diff <(screen_cases "$got") "$repo/tests/stack/screen/$name.csv" | head -8; return 1; }
}
# The cases' newest fiscal year ends 2024-12-31 and nothing of theirs is accepted after 2025-03-27:
# as known on 2025-12-31 they are what they are today, with their newest year inside the 18 months
check "screen: every case's figures, growth, margins and debt to equity as written by hand" screen_is all asof=2025-12-31
# The end of 2025-12-31 in New York is 2026-01-01 in UTC: the report's name and the 18 months are
# the date asked's (the owner's run of 2026-12-28 named its report by the UTC date)
screen_day() {
    local page
    page="$(ls "$work/screen-all"/screen-2025-12-31-*.html 2>/dev/null | head -1)"
    [ -n "$page" ] || { ls "$work/screen-all"; return 1; }
    grep -qF 'the newest fiscal year ended on or after 2024-06-30 (18 months before)' "$page"
}
check "screen: the report is named by the date asked and counts the 18 months from it, not from its UTC date" screen_day
check "screen: growth=10 margin=10 de=1 lets only the grower through" screen_is criteria growth=10 margin=10 de=1 asof=2025-12-31
# Membership on the date (decision 11): the grower's float crosses USD 700 M in its 10-K for 2024
check "screen: members=only keeps the members on the date (the grower, by its 10-K for 2024)" screen_is members members=only asof=2025-12-31
check "screen: ... and as known on 2024-12-31, by its 10-K for 2023, none" screen_is members-2024-12-31 members=only asof=2024-12-31
refuse "screen: members= other than only is refused" screen_ "$work/screen-bad" members=all
screen_stale() { # today, more than 18 months after the cases' newest year: none passes, each counted
    local out="$work/screen-stale"
    rm -rf "$out"
    screen_ "$out" >"$out.log" 2>&1 || { tail -5 "$out.log"; return 1; }
    [ "$(screen_cases "$(ls "$out"/screen-*.csv | head -1)")" = "$(head -1 "$repo/tests/stack/screen/all.csv")" ] ||
        { echo "a case passed"; return 1; }
    grep -qE '^screen: [0-9]+ do not pass on no fiscal year and no 10-K in the last 18 months$' "$out.log" ||
        { tail -8 "$out.log"; return 1; }
}
check "screen: today, a company whose newest fiscal year ended more than 18 months ago does not pass" screen_stale
check "screen: as known on 2025-12-31, one without a recent year read but with a recent 10-K is counted apart (items not read yet)" \
    grep -qE '^screen: [0-9]+ do not pass on no fiscal year in the last 18 months, but a 10-K in them \(items not read yet\)$' "$work/screen-all.log"
check "screen: as known on 2024-12-31, nothing filed later counts (the restated year as first stated)" screen_is asof-2024-12-31 asof=2024-12-31
screen_page_safe() {
    local page
    page="$(ls "$work/screen-all"/screen-*.html | head -1)"
    grep -qF '&lt;script&gt;alert(1)&lt;/script&gt;?[31m Co' "$page" && ! grep -qiF '<script' "$page"
}
check "screen: the report escapes a hostile name and holds no script" screen_page_safe
# The house mapping (decision 12): the bank's revenue net of interest expense and its long-term
# debt with finance leases are marked, their tooltips saying what they include, and so is the
# partnership's capital (version 0007, not the one with noncontrolling interests beside it), and
# version 0008's three debt balances (7654403 also states rank 5's, and rank 4's is taken); the
# page names the mapping's version
screen_page_mapping() {
    local page
    page="$(ls "$work/screen-all"/screen-*.html | head -1)"
    grep -qF 'title="RevenuesNetOfInterestExpense (net of interest expense); 2024-01-01 to 2024-12-31; 10-K 0007654400-25-000001' "$page" &&
        grep -qF 'title="LongTermDebtAndCapitalLeaseObligations (non-current only, includes finance leases); at 2024-12-31; 10-K 0007654400-25-000001' "$page" &&
        grep -qF 'title="PartnersCapital (partners capital); at 2024-12-31; 10-K 0007654402-25-000001' "$page" &&
        grep -qF 'title="DebtInstrumentCarryingAmount (before discounts and issuance costs); at 2024-12-31; 10-K 0007654403-25-000001' "$page" &&
        grep -qF 'title="DebtLongtermAndShorttermCombinedAmount (includes short-term debt); at 2024-12-31; 10-K 0007654404-25-000001' "$page" &&
        grep -qF 'title="DebtAndCapitalLeaseObligations (includes short-term debt and finance leases); at 2024-12-31; 10-K 0007654405-25-000001' "$page" &&
        grep -qF 'the house mapping, version 0008' "$page"
}
check "screen: a bank's revenue net of interest expense, its debt with finance leases, a partnership's capital and the three later debt balances are marked, the mapping named" screen_page_mapping
# What the mapping misses (decision 13), as known on 2025-12-31: 7654397's newest 10-K states its
# revenue only as gross interest income and the insurer's only as premiums (the bank's gross
# interest income is not counted: its revenue is mapped); the partnership's long-term debt only as
# senior notes, beside items that only look like debt and are not listed (debt securities it owns,
# its repayment schedule, its current debt, its unused credit line, its discount, the notes' fair
# value); counts and item names only, nothing written
screen_gaps() {
    local out="$work/screen-gaps" debt
    rm -rf "$out"
    screen_ "$out" gaps=only asof=2025-12-31 >"$out.log" 2>&1 || { tail -5 "$out.log"; return 1; }
    # long-term debt's lines, up to the next figure's
    debt="$(awk '/^screen: long-term debt: /{on = 1; next} /^screen: [a-z]/{on = 0} on' "$out.log")"
    grep -qE '^screen: as known on 2025-12-31 in New York, [0-9]+ companies filed a 10-K or 10-K/A in the last 18 months \(house mapping 0008\)$' "$out.log" &&
        grep -qE '^screen: revenue: the newest of [0-9]+ states none of its items$' "$out.log" &&
        grep -qxF 'screen:   InterestAndDividendIncomeOperating: stated by 1 of them' "$out.log" &&
        grep -qxF 'screen:   PremiumsEarnedNet: stated by 1 of them' "$out.log" &&
        grep -qE '^screen: long-term debt: the newest of [0-9]+ states none of its items$' "$out.log" &&
        [ "$debt" = 'screen:   SeniorNotes: stated by 1 of them' ] &&
        ! grep -qE 'Screen|[0-9]{7,}' "$out.log" && [ -z "$(ls -A "$out")" ] ||
        { cat "$out.log"; return 1; }
}
check "screen: gaps=only counts what the mapping misses, by item name only, leaves out what only looks like it, and writes nothing" screen_gaps
refuse "screen: gaps=only with a criterion is refused" screen_ "$work/screen-bad" gaps=only growth=5
# The flags (decision 10), through the brief's flags query: 7654398's filing flag beside each of its
# figures and its negative cash beside the cash only, as the expected table says; in the page, the
# cash's tooltip names both
screen_page_flags() {
    local page
    page="$(ls "$work/screen-all"/screen-*.html | head -1)"
    grep -qF 'form-period: the filing&#x27;s form and fiscal period disagree (10-K states Q4), filing 0007654398-25-000001 | negative-value: a value that is never negative is negative, filing 0007654398-25-000001' "$page"
}
check "screen: a flagged figure is marked, its tooltip naming its flags" screen_page_flags
check "screen: the terminal counts the companies with flags, none unchecked" bash -c \
    "grep -qE '^screen: [0-9]+ of those that pass have flags\$' '$work/screen-all.log' && ! grep -q 'flags not checked' '$work/screen-all.log'"
screen_private() {
    local f
    for f in "$work/screen-all"/screen-*; do [ "$(stat -c %a "$f")" = 600 ] || { echo "$f is not 0600"; return 1; }; done
}
check "screen: the report and the table are the owner's only (0600)" screen_private
check "screen: the terminal gets counts and file names, no research value" bash -c "! grep -qE '1440000000|1,440' '$work/screen-all.log'"
refuse "screen: a criterion it does not know is refused" screen_ "$work/screen-bad" price=1
refuse "screen: an impossible date is refused" screen_ "$work/screen-bad" asof=2025-02-30
screen_in_repo() { AETHERSPARK_REPORTS_DIR="$1" bash "$repo/deploy/compose/stack/screen.sh"; }
refuse "screen: a report folder inside the repository is refused" screen_in_repo "$repo/reports"
ln -sfn "$repo" "$work/repo-link"
refuse "screen: ... also reached through a link to it" screen_in_repo "$work/repo-link/reports"
refuse "screen: ... or through '..'" screen_in_repo "$repo/deploy/../reports"
check "screen: ... and nothing was written there" [ ! -e "$repo/reports" ]
screen_removed() {
    owner_ch "DELETE FROM research.facts WHERE cik BETWEEN 7654390 AND 7654398 OR cik BETWEEN 7654400 AND 7654405 SETTINGS lightweight_deletes_sync = 2" &&
        owner_ch "SELECT throwIf(count() != 0) FROM research.facts WHERE cik BETWEEN 7654390 AND 7654398 OR cik BETWEEN 7654400 AND 7654405" &&
        owner_sql "delete from ref.tickers where cik between 7654390 and 7654398 or cik between 7654400 and 7654405; delete from ref.issuers where cik between 7654390 and 7654398 or cik between 7654400 and 7654405"
}
check "screen: the cases' facts, companies and tickers are removed" screen_removed
# D8: the pipeline gets rows of facts, never tables, other databases or the outside world
check "the pipeline inserts and reads a fact" chc_is 1 pipeline pipeline \
    "INSERT INTO research.facts (cik, value, period_start, period_end, known_at, filed_date, fiscal_year, fact_hash) VALUES (4294967295, 1.5, '2024-01-01', '2024-12-31', now64(3), today(), 2024, repeat('0', 64)); SELECT count() FROM research.facts WHERE cik = 4294967295"
refuse "the pipeline cannot drop the facts table" chc pipeline pipeline "DROP TABLE research.facts"
refuse "the pipeline cannot create a table" chc pipeline pipeline "CREATE TABLE research.stack_test_new (a Int8) ENGINE = Memory"
refuse "the pipeline cannot delete facts (append-only)" chc pipeline pipeline "ALTER TABLE research.facts DELETE WHERE cik = 4294967295"
refuse "the pipeline cannot truncate the facts table" chc pipeline pipeline "TRUNCATE TABLE research.facts"
refuse "the pipeline cannot read the migrations' record" chc pipeline pipeline "SELECT count() FROM meta.migrations"
refuse "the pipeline cannot read the as-of view (for the readers to come)" chc pipeline pipeline \
    "SELECT count() FROM research.facts_as_of(as_of = '2000-01-01 00:00:00.000')"
refuse "the pipeline cannot list the users" chc pipeline pipeline "SELECT name FROM system.users"
refuse "url() is refused" chc pipeline pipeline "SELECT * FROM url('https://www.sec.gov/', CSV, 'a String')"
refuse "file() is refused" chc pipeline pipeline "SELECT * FROM file('a.csv', CSV, 'a String')"
refuse "remote() is refused" chc pipeline pipeline "SELECT * FROM remote('postgres-data.svc.aether.localhost', system.one)"
refuse "s3() is refused" chc pipeline pipeline "SELECT * FROM s3('https://www.sec.gov/bucket/key.csv', CSV, 'a String')"
refuse "executable() is refused" chc pipeline pipeline "SELECT * FROM executable('x.sh', TSV, 'a String')"
refuse "postgresql() is refused" chc pipeline pipeline "SELECT * FROM postgresql('postgres-data.svc.aether.localhost:5432', 'research', 't', 'u', 'p')"
ch_secrets_hidden() { # in no process environment of the container, not in inspect, not in its log
    local id s
    id="$(dc ps -q clickhouse)"
    docker exec "$id" bash -c '
        for s in /run/secrets/*; do
            for e in /proc/[0-9]*/environ; do
                if tr "\0" "\n" <"$e" 2>/dev/null | grep -qF -f "$s"; then echo "$s in $e"; exit 1; fi
            done
        done' || return 1
    for s in clickhouse-owner-password clickhouse-pipeline-password; do
        if docker inspect "$id" | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in inspect"; return 1; fi
        if docker logs "$id" 2>&1 | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in the log"; return 1; fi
    done
}
check "no secret value in clickhouse's process environments, inspect output or log (C5)" ch_secrets_hidden
ch_reloaded() { # within two reload periods
    for _ in $(seq 1 9); do tls_py ingest clickhouse-tls "$ch" 9440 no - >/dev/null 2>&1 && return 0; sleep 5; done
    tls_py ingest clickhouse-tls "$ch" 9440 no -
}
check "clickhouse serves the certificate in its volume after its reloads" ch_reloaded

echo "--- the runtime egress proxy: part of the stack, one list per client by its fixed address (egress.md; prices.md, section 5)"
# Throw-away clients on egress-runtime at the ingester's and the price job's fixed addresses (neither
# runs yet: just up leaves the ingester out, and the price job is one-shot), and one at an address
# Docker could hand out. The egress tests (tests/egress/run.sh, E1-E10, E23) cover the proxy's rules
# in depth; here that the stack's own proxy gives each client its own list. One request to the SEC
# per run. In this test the price job's list is the test's (tests/stack/price-job-test.allowlist).
rt_proxy=http://172.30.10.2:3128
ingester_ip=172.30.10.10
price_job_ip=172.30.10.11
other_ip=172.30.10.200 # in the range Docker hands out: known to no list
rt_curl_image="$(sed -n 's/^ *image: *\(curlimages\/curl:[^ ]*\) *$/\1/p' "$repo/tests/egress/compose.test.yaml" | head -1)"
on_runtime() { # [--ip <address>] curl's arguments, from a throw-away client on egress-runtime
    local ip=()
    if [ "$1" = --ip ]; then ip=(--ip "$2"); shift 2; fi
    docker run --rm --network "${COMPOSE_PROJECT_NAME}_egress-runtime" "${ip[@]}" --read-only --cap-drop ALL \
        --user "$AETHERSPARK_UID:$AETHERSPARK_GID" "$rt_curl_image" "$@"
}
check "the runtime proxy runs in the stack's own project" test -n "$(dc ps -q egress-runtime)"
# The tunnel's status (200) is the proxy's answer; the SEC's own status is not checked, since the SEC
# refuses (403) a request without a declared contact in its User-Agent, and that contact is the
# ingester's entered secret (PR 3b). Any SEC answer over the tunnel means the client checked the TLS.
sec_through_proxy() {
    local codes
    codes="$(on_runtime --ip "$ingester_ip" -s -o /dev/null -m 15 -w '%{http_connect} %{http_code}' --proxy "$rt_proxy" https://www.sec.gov/)"
    case "$codes" in
        "200 000" | "200 ") echo "tunnel open, no answer over TLS: $codes"; return 1 ;;
        "200 "*) return 0 ;;
        *) echo "tunnel and answer: $codes"; return 1 ;;
    esac
}
check "at the ingester's address, a client reaches www.sec.gov through the proxy (TLS checked by the client)" sec_through_proxy
# A refusal is read from the proxy's own log, since the SEC answers 403 too: a TCP_DENIED line for the
# client's address and the host, and never a tunnel between them. Arguments: the client's address,
# the host, then how to run curl as that client (on_runtime --ip ..., or on_ingester)
proxy_refuses() {
    local ip="$1" host="$2" out
    shift 2
    "$@" -s -k -o /dev/null -m 15 --proxy "$rt_proxy" "https://$host/" >/dev/null 2>&1
    out="$(dc logs --no-log-prefix egress-runtime 2>&1)" || { echo "the proxy's log not read"; return 1; }
    grep -E "client=${ip//./\\.} method=CONNECT target=${host//./\\.}:443 .*result=TCP_DENIED" <<<"$out" >/dev/null \
        || { echo "no refusal logged: $(grep -F "target=$host:443" <<<"$out" | tail -2)"; return 1; }
    if grep -E "client=${ip//./\\.} method=CONNECT target=${host//./\\.}:443 .*result=TCP_TUNNEL" <<<"$out" >/dev/null; then
        echo "a tunnel was opened"; return 1
    fi
}
check "at the ingester's address, a host not on its list is refused" \
    proxy_refuses "$ingester_ip" www.example.com on_runtime --ip "$ingester_ip"
check "at the price job's address, www.sec.gov is refused: the SEC's hosts are the ingester's list" \
    proxy_refuses "$price_job_ip" www.sec.gov on_runtime --ip "$price_job_ip"
check "at an address Docker could hand out, www.sec.gov is refused: no list knows it" \
    proxy_refuses "$other_ip" www.sec.gov on_runtime --ip "$other_ip"
refuse "without the proxy, egress-runtime has no way out" on_runtime -s -o /dev/null -m 10 https://www.sec.gov/

echo "--- the ingester: no listener, its two networks, rows only, its schema checked at start (data-plane.md; C5, D8, D10)"
# just up left it out (setup); a dummy contact as in CI (decision 8), then it starts
ingester_up() {
    enter sec-user-agent-contact stack-test@example.org \
        && python3 -I "$repo/deploy/secret-store/secret_store.py" unseal >/dev/null \
        && dc up -d --wait ingester
}
check "with the SEC contact entered, the ingester starts and is healthy (its database heartbeat)" ingester_up
ing() { docker exec "$(dc ps -q ingester)" "$@"; }
ingester_walked() { # the walk at start went through Wolverine's durable queue to its handler
    # 0 companies: the overlay mounts the test's empty universe (tests/stack/universe), never the
    # real dev universe, which this ingester's dummy contact must not walk
    for _ in $(seq 1 30); do
        dc logs ingester 2>&1 | grep -F 'universe walk (start): 0 companies' >/dev/null && return 0
        sleep 2
    done
    dc logs --tail 20 ingester 2>&1
    return 1
}
check "the walk at start runs (Wolverine's durable local queue, the test's empty universe, never the real one)" ingester_walked
ingester_networks() {
    local got
    got="$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$(dc ps -q ingester)")"
    [ "$got" = "${COMPOSE_PROJECT_NAME}_egress-runtime ${COMPOSE_PROJECT_NAME}_ingest " ] || { echo "networks: $got"; return 1; }
}
check "the ingester is on ingest and egress-runtime only" ingester_networks
ingester_address() {
    local got
    got="$(docker inspect -f "{{(index .NetworkSettings.Networks \"${COMPOSE_PROJECT_NAME}_egress-runtime\").IPAddress}}" "$(dc ps -q ingester)")"
    [ "$got" = "$ingester_ip" ] || { echo "address: $got"; return 1; }
}
check "the ingester has its fixed address on egress-runtime, the one the proxy's SEC list goes by" ingester_address
ingester_no_listener() { # no listening TCP socket (state 0A) and no listening Unix socket (flag 00010000);
    # 127.0.0.11 (0B00007F) is Docker's own resolver, which listens in every container's namespace
    local found
    found="$(ing cat /proc/net/tcp /proc/net/tcp6 | awk '$4 == "0A" && $2 !~ /^0B00007F:/')$(ing cat /proc/net/unix | awk 'NR > 1 && $4 == "00010000"')"
    [ -z "$found" ] || { echo "$found"; return 1; }
}
check "the ingester listens on no socket, TCP or Unix (no diagnostics socket either)" ingester_no_listener
check "the ingester writes its raw folder" ing sh -c 'touch /raw/.stack-test && rm /raw/.stack-test'
refuse "the ingester cannot write its universe file (read-only)" ing touch /universe/universe.csv
refuse "the ingester cannot write its program files (read-only root)" ing touch /app/stack-test
ingester_secrets_hidden() { # as postgres-data's C5: no process environment, inspect output or log holds one
    local id s
    id="$(dc ps -q ingester)"
    docker exec "$id" sh -c '
        for s in /run/secrets/*; do
            for e in /proc/[0-9]*/environ; do
                if tr "\0" "\n" <"$e" 2>/dev/null | grep -qF -f "$s"; then echo "$s in $e"; exit 1; fi
            done
        done' || return 1
    for s in postgres-data-ingester-password sec-user-agent-contact; do
        if docker inspect "$id" | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in inspect"; return 1; fi
        if docker logs "$id" 2>&1 | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in the log"; return 1; fi
    done
}
check "no secret value in the ingester's process environments, inspect output or log (C5)" ingester_secrets_hidden
ingester_no_gss() { # TLS only: no attempt at GSS encryption, which printed a missing Kerberos library
    local log
    log="$(docker logs "$(dc ps -q ingester)" 2>&1)" || return 1
    [ -n "$log" ] || { echo "empty log"; return 1; }
    case $log in *libgssapi*) echo "the log names libgssapi"; return 1 ;; esac
}
check "the ingester's log names no Kerberos library (its connections ask for no GSS encryption)" ingester_no_gss
check "the ingester's migrations are applied and recorded (EF Core's, Wolverine's, the rights, the filings' companies, their filers)" owner_is t \
    "select (select count(*) from meta.migrations where name in ('0002_ingester_tables.sql', '0003_ingester_wolverine.sql', '0004_ingester_rights.sql', '0005_ingester_filing_companies.sql', '0006_ingester_filing_filers.sql')) = 5 and (select count(*) from meta.ef_migrations) = 3"
refuse "the pipeline cannot read which companies list a filing (ref)" pgdc pipeline pipeline "$pgd_tls" \
    "select count(*) from ref.filing_companies"
refuse "the pipeline cannot read a filing's filers (ref; 4c1: the contract carries them)" pgdc pipeline pipeline "$pgd_tls" \
    "select count(*) from ref.filing_filers"
check "the ingester records a filer outside the universe (no foreign key to ref.issuers), in one transaction it rolls back" pgdc ingester ingester "$pgd_tls" \
    "begin; insert into ref.issuers values (9999999999, 'stack test', now(), now()); insert into ref.filings values ('0009999999-26-000001', 9999999999, '10-K', now(), current_date, null, now()); insert into ref.filing_filers values ('0009999999-26-000001', 9999999999), ('0009999999-26-000001', 8888888888); rollback"
refuse "the database refuses a filer's CIK of 0 (its check constraint)" pgdc ingester ingester "$pgd_tls" \
    "insert into ref.issuers values (9999999999, 'stack test', now(), now()); insert into ref.filings values ('0009999999-26-000001', 9999999999, '10-K', now(), current_date, null, now()); insert into ref.filing_filers values ('0009999999-26-000001', 0)"
check "the ingester writes and removes a company in ref (rows)" pgdc ingester ingester "$pgd_tls" \
    "insert into ref.issuers values (9999999999, 'stack test', now(), now()); delete from ref.issuers where cik = 9999999999"
refuse "the database refuses a malformed accession number (its check constraint)" pgdc ingester ingester "$pgd_tls" \
    "insert into ref.issuers values (9999999999, 'stack test', now(), now()); insert into ref.filings values ('../etc', 9999999999, '10-K', now(), current_date, null, now())"
refuse "the ingester cannot create a table in ingest_ops" pgdc ingester ingester "$pgd_tls" "create table ingest_ops.stack_test_new (id int)"
check "the ingester reads meta.ef_migrations (its start check)" pgdc ingester ingester "$pgd_tls" "select count(*) from meta.ef_migrations"
refuse "the ingester cannot read meta.migrations (the owner's)" pgdc ingester ingester "$pgd_tls" "select count(*) from meta.migrations"
check "the pipeline reads the jobs" pgdc pipeline pipeline "$pgd_tls" "select count(*) from ingest_ops.job_runs"
check "the pipeline may update a job's status columns" pgdc pipeline pipeline "$pgd_tls" \
    "update ingest_ops.job_runs set status = 'done', reason = null, attempts = 1, started_at = now(), finished_at = now() where false"
refuse "the pipeline cannot change a job's contract" pgdc pipeline pipeline "$pgd_tls" \
    "update ingest_ops.job_runs set contract = '{}' where false"
refuse "the pipeline cannot add a job" pgdc pipeline pipeline "$pgd_tls" \
    "insert into ingest_ops.job_runs (accession_no, contract, created_at) values ('0000000000-00-000000', '{}', now())"
refuse "the pipeline cannot read Wolverine's tables" pgdc pipeline pipeline "$pgd_tls" \
    "select count(*) from ingest_ops.wolverine_incoming_envelopes"
# The start check: with a migration missing, or Wolverine's tables not as its version expects, the
# ingester stops before any work and names the gap; once the database is right again, it starts
ingester_exits() { # text, since: the ingester, started, stops with an error and the text in its log
    local id state=
    dc up -d ingester >/dev/null 2>&1
    id="$(dc ps -aq ingester)"
    for _ in $(seq 1 30); do
        state="$(docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$id")"
        case $state in exited*) break ;; esac
        sleep 2
    done
    case $state in "exited 0" | "" | running* | created* | restarting*) echo "state: $state"; return 1 ;; esac
    docker logs --since "$2" "$id" 2>&1 | grep -F "$1" >/dev/null || { docker logs --tail 15 "$id" 2>&1; return 1; }
}
ingester_guard_ef() {
    local since
    dc stop ingester >/dev/null 2>&1
    owner_sql "create table meta.stack_test_ef as select * from meta.ef_migrations; delete from meta.ef_migrations" >/dev/null \
        || return 1
    since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    ingester_exits "lacks the ingester's migrations" "$since"
}
ingester_ef_back() {
    owner_sql "insert into meta.ef_migrations select * from meta.stack_test_ef; drop table meta.stack_test_ef" >/dev/null \
        && dc up -d --wait ingester
}
check "the ingester refuses to start while an EF migration is missing" ingester_guard_ef
check "... and starts once it is back" ingester_ef_back
ingester_guard_wolverine() {
    local since
    dc stop ingester >/dev/null 2>&1
    owner_sql "drop index ingest_ops.idx_wolverine_incoming_envelopes_keep_until" >/dev/null || return 1
    since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    ingester_exits "idx_wolverine_incoming_envelopes_keep_until" "$since"
}
ingester_index_back() { # as 0003_ingester_wolverine.sql makes it
    owner_sql "CREATE INDEX idx_wolverine_incoming_envelopes_keep_until ON ingest_ops.wolverine_incoming_envelopes USING btree (keep_until) WHERE (status = 'Handled')" >/dev/null \
        && dc up -d --wait ingester
}
check "the ingester refuses to start while Wolverine's tables differ from its version's (an index dropped)" ingester_guard_wolverine
check "... and starts once the index is back" ingester_index_back

echo "--- the ingester against a stub SEC: stored, hashed, handed off; nothing beyond its URLs; a joint filing once (D3, D4, D5)"
# The stub SEC (stub_sec.py, the standard library in the pinned Python image) serves two made-up
# companies on ingest; the second's index lists only the first's 10-K (a joint filing). A run of the
# ingester's own image and service, with its SEC hosts pointed at the stub and no proxy, walks this
# two-company universe in the raw folder. The stack's ingester stops meanwhile: both would share
# Wolverine's store. No request reaches the real SEC.
sec_stub_name="${COMPOSE_PROJECT_NAME}-sec-stub"
ingester_stub_name="${COMPOSE_PROJECT_NAME}-ingester-stub"
mkdir -p "$work/stub"
printf 'cik,name,why\n1234567,Stub Co,the stack test'"'"'s stand-in company\n2345678,Stub Partner Co,files the first one'"'"'s 10-K jointly\n' \
    >"$work/raw/stub-universe.csv"
# A copy of the joint 10-K under the second company, as every walk left one before 2026-11-22
joint_copy="$work/raw/2345678/0001234567-25-000001"
mkdir -p "$joint_copy" && printf '<html/>' >"$joint_copy/stub-20241231.htm"
sec_stub_check() { python3 -I "$repo/tests/stack/sec_stub_check.py" "$@"; }
sec_stub_lines() { if [ -f "$work/stub/requests.jsonl" ]; then wc -l <"$work/stub/requests.jsonl"; else echo 0; fi; }
sec_stub_up() {
    dc stop ingester >/dev/null 2>&1
    docker run -d --name "$sec_stub_name" --network "${COMPOSE_PROJECT_NAME}_ingest" --network-alias sec-stub \
        --read-only --cap-drop ALL --user "$AETHERSPARK_UID:$AETHERSPARK_GID" \
        -v "$repo/tests/stack/stub_sec.py:/stub/stub_sec.py:ro" -v "$work/stub:/log" \
        "$py_image" python3 -I /stub/stub_sec.py >/dev/null || return 1
    for _ in $(seq 1 30); do
        docker logs "$sec_stub_name" 2>&1 | grep -F 'sec-stub listening' >/dev/null && return 0
        sleep 1
    done
    docker logs "$sec_stub_name" 2>&1 | tail -5
    return 1
}
ingester_stub_run() { # line expected (the walk's end): the run walks, then stops
    local line=$1
    dc run -d --name "$ingester_stub_name" \
        -e Ingester__SecArchives=http://sec-stub:8080/ -e Ingester__SecData=http://sec-stub:8080/ \
        -e Ingester__Proxy= -e Ingester__UniverseFile=/raw/stub-universe.csv ingester >/dev/null || return 1
    for _ in $(seq 1 90); do
        if docker logs "$ingester_stub_name" 2>&1 | grep -F "$line" >/dev/null; then
            # A graceful stop, so Wolverine marks the company's message handled before the end
            docker stop -t 30 "$ingester_stub_name" >/dev/null
            docker logs "$ingester_stub_name" >"$work/stub/ingester.log" 2>&1
            docker rm -f "$ingester_stub_name" >/dev/null
            return 0
        fi
        sleep 2
    done
    docker logs --tail 30 "$ingester_stub_name" 2>&1
    docker rm -f "$ingester_stub_name" >/dev/null
    return 1
}
check "the stub SEC serves two companies on ingest" sec_stub_up
stub_first="$(sec_stub_lines)"
stub_logged() { grep -F "$1" "$work/stub/ingester.log" >/dev/null || { grep -F 'company' "$work/stub/ingester.log"; return 1; }; }
check "the ingester walks the stub's two companies and logs the walk's end" \
    ingester_stub_run "universe walk (start) done: 2 companies in "
check "... the first: 2 filings handed off, 3 refused" \
    stub_logged "company 1234567: 2 filings handed off, 0 already stored, 0 stored under another company, 3 refused"
check "... the second: its joint 10-K counted as stored under the first company, without a request for it" \
    stub_logged "company 2345678: 0 filings handed off, 0 already stored, 1 stored under another company, 0 refused"
check "... and the end line adds both up" \
    stub_logged "; 2 filings handed off, 0 already stored, 1 stored under another company, 3 refused; 0 companies refused, 0 stopped"
check "the joint 10-K's copy under the second company is removed, and the log says so" sh -c \
    '[ ! -e "$1" ] && grep -F "company 2345678, filing 0001234567-25-000001: its copy removed (the filing is stored under company 1234567)" "$2" >/dev/null' \
    _ "$joint_copy" "$work/stub/ingester.log"
check "ref.filing_companies lists the joint 10-K under both companies, the other filing under its own" pgd_is \
    "0001234567-25-000001 1234567,0001234567-25-000001 2345678,0001234567-25-000002 1234567" ingester ingester "$pgd_tls" \
    "select string_agg(accession_no || ' ' || cik, ',' order by accession_no, cik) from ref.filing_companies where cik in (1234567, 2345678)"
refuse "the stub run's log names no Kerberos library" grep -F libgssapi "$work/stub/ingester.log"
check "it asked only for the URLs it builds, never a link, schema location, redirect or path found in a filing; one User-Agent, the contact; under 5 a second; the 429 and the 503 retried once each" \
    sec_stub_check requests "$work/stub/requests.jsonl" "$stub_first" "AetherSpark stack-test@example.org"
stub_refused() { # accession, reason
    grep -F "filing $1 refused" "$work/stub/ingester.log" | grep -F "$2" >/dev/null \
        || { grep -F 'refused' "$work/stub/ingester.log"; return 1; }
}
check "a traversing file name refuses its filing" stub_refused 0001234567-25-000003 "plain file name"
check "a header whose acceptance time differs from the index refuses its filing (D3)" \
    stub_refused 0001234567-25-000004 "acceptance times differ: header 2025-11-03T21:30:00Z, index 2025-11-03T21:00:00Z"
check "a redirect is not followed and refuses its filing" stub_refused 0001234567-25-000005 "HTTP 302"
refuse "the contact is not in the run's log" grep -F stack-test@example.org "$work/stub/ingester.log"
stub_stored() {
    pgdc pipeline pipeline "$pgd_tls" \
        "select contract::text from ingest_ops.job_runs where accession_no like '0001234567-%' order by accession_no" \
        >"$work/stub/contracts.jsonl" \
        && pgdc ingester ingester "$pgd_tls" \
            "select accession_no || ' ' || name || ' ' || kind || ' ' || sha256 || ' ' || size from ref.filing_files where accession_no like '0001234567-%'" \
            >"$work/stub/files.txt" \
        && sec_stub_check stored "$work/raw" "$work/stub/contracts.jsonl" "$work/stub/files.txt"
}
check "each job's contract names its stored files with their SHA-256, as ref.filing_files does (the pipeline reads it)" stub_stored
# 4c1 (data-plane.md, 4c): the header's filers, recorded with each filing and in its contract
stub_filers="0001234567-25-000001 1234567,0001234567-25-000001 2345678,0001234567-25-000002 1234567"
filers_are() {
    pgd_is "$stub_filers" ingester ingester "$pgd_tls" \
        "select string_agg(accession_no || ' ' || cik, ',' order by accession_no, cik) from ref.filing_filers where accession_no like '0001234567-%'"
}
check "ref.filing_filers lists the joint 10-K's two filers from its header, the other filing's one" filers_are
# The backfill, on the stub's filings made as if stored before 4c1 (no filers, contract version 1),
# and on a filing whose header the stub does not have (404): that one is left at version 1, named
# again just before the end line (2026-12-03: 4 such lines were lost in a long run), exit 1
lost=0001234567-25-000009
filers_backfill() {
    owner_sql "delete from ref.filing_filers where accession_no like '0001234567-%';
        update ingest_ops.job_runs set contract = (contract - 'filers') || '{\"version\": 1}'::jsonb
         where accession_no like '0001234567-%';
        insert into ref.filings (accession_no, cik, form, known_at, filed_date, period_of_report, stored_at)
        select '$lost', cik, form, known_at, filed_date, period_of_report, stored_at
          from ref.filings where accession_no = '0001234567-25-000002'" >/dev/null || return 1
    local status=0
    dc run --rm -e Ingester__SecArchives=http://sec-stub:8080/ -e Ingester__SecData=http://sec-stub:8080/ \
        -e Ingester__Proxy= ingester filers-backfill >"$work/backfill.out" 2>&1 || status=$?
    [ "$status" -eq 1 ] || { echo "exit $status, expected 1"; tail -n 8 "$work/backfill.out"; return 1; }
    grep -F "filers backfill done: 2 of 3 filings recorded (1 combined, more than one filer), 1 left at version 1" \
        "$work/backfill.out" >/dev/null || { tail -n 8 "$work/backfill.out"; return 1; }
}
check "just filers-backfill fetches the stored filings' headers again, records their filers and gives their jobs contract version 2; one it cannot fetch is left at version 1 (exit 1)" filers_backfill
backfill_lists_lost() { # the last two message lines: the one left behind, then the end line
    local last
    last="$(grep -F 'filers backfill' "$work/backfill.out" | tail -n 2 | head -n 1)"
    case $last in
        *"filers backfill: left at version 1, again with a second run: $lost: "*"404"*) ;;
        *) echo "before the end line: $last"; return 1 ;;
    esac
}
check "... the filing left behind is named again, with its reason, just before the end line" backfill_lists_lost
refuse "... and the output holds no database command (EF Core's command log is off)" \
    grep -F "Executed DbCommand" "$work/backfill.out"
owner_sql "delete from ref.filings where accession_no = '$lost'" >/dev/null
check "... the filers are back, the joint 10-K's two included" filers_are
check "... and each contract is version 2 with them, as a new filing's is" stub_stored
filers_backfill_again() {
    local out
    out="$(dc run --rm -e Ingester__SecArchives=http://sec-stub:8080/ -e Ingester__SecData=http://sec-stub:8080/ \
        -e Ingester__Proxy= ingester filers-backfill 2>&1)" || { echo "$out" | tail -n 8; return 1; }
    case $out in *"filers backfill done: 0 of 0 filings recorded"*) ;; *) echo "$out" | tail -n 8; return 1 ;; esac
}
check "... a second run finds nothing to do" filers_backfill_again
check "known_at keeps the true acceptance time of a filing accepted after 17:30 ET (D3)" pgd_is \
    "2025-07-31T22:03:34Z 2025-08-01" ingester ingester "$pgd_tls" \
    "select to_char(known_at at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') || ' ' || filed_date from ref.filings where accession_no = '0001234567-25-000002'"
check "the company and its ticker are recorded" pgd_is "Stub Co STUB NYSE" ingester ingester "$pgd_tls" \
    "select i.name || ' ' || t.symbol || ' ' || t.exchange from ref.issuers i join ref.tickers t using (cik) where cik = 1234567 and t.valid_to is null"
check "... with its industry code from the index, and none for the company whose index gives none (prices.md, decision 6)" \
    pgd_is "1234567 7372, 2345678 none" ingester ingester "$pgd_tls" \
    "select string_agg(cik || ' ' || coalesce(sic, 'none'), ', ' order by cik) from ref.issuers where cik in (1234567, 2345678)"
refuse "the store refuses an industry code that is not four digits" pgdc ingester ingester "$pgd_tls" \
    "update ref.issuers set sic = '357' where cik = 1234567"
stub_second="$(sec_stub_lines)"
check "a second walk hands off nothing new" \
    ingester_stub_run "; 0 filings handed off, 2 already stored, 1 stored under another company, 3 refused; 0 companies refused, 0 stopped"
check "... and asks for no stored filing" sec_stub_check again "$work/stub/requests.jsonl" "$stub_second"
check "... and the jobs stay two" pgd_is 2 pipeline pipeline "$pgd_tls" \
    "select count(*) from ingest_ops.job_runs where accession_no like '0001234567-%'"
check "no message is left in Wolverine's store for the stack's ingester" owner_is 0 \
    "select count(*) from ingest_ops.wolverine_incoming_envelopes where status <> 'Handled'"
stub_down() {
    docker rm -f "$sec_stub_name" >/dev/null 2>&1
    owner_sql "delete from ingest_ops.job_runs where accession_no like '0001234567-%';
        delete from ref.filing_files where accession_no like '0001234567-%';
        delete from ref.filing_filers where accession_no like '0001234567-%';
        delete from ref.filing_companies where cik in (1234567, 2345678);
        delete from ref.filings where cik = 1234567; delete from ref.tickers where cik in (1234567, 2345678);
        delete from ref.issuers where cik in (1234567, 2345678)" >/dev/null \
        && rm -rf "$work/raw/1234567" "$work/raw/2345678" "$work/raw/stub-universe.csv" \
        && dc up -d --wait ingester
}
check "the stub's rows and files are removed and the stack's ingester runs again" stub_down

echo "--- the pipeline worker: files checked, Arelle offline in a limited child, facts into ClickHouse (PR 4a, 4b1, 4b2; D1, D2, D5, D6)"
# just up left it out (setup: the test's taxonomy store was empty). Here the store gets made-up
# taxonomies and its manifest, a made-up company's jobs are queued (tests/stack/pipeline_jobs.py,
# one case per filing), and the worker starts as just up starts it; afterwards it is removed with
# its jobs and files. Its facts stay in this throw-away ClickHouse (append-only, D8)
pipeline_jobs() { python3 -I "$repo/tests/stack/pipeline_jobs.py" "$@"; }
pip_() { docker exec "$(dc ps -q pipeline)" "$@"; }
pipeline_up() {
    pipeline_jobs taxonomies "$work/taxonomies" \
        && pipeline_jobs prepare "$work/raw" >"$work/pipeline-jobs.sql" \
        && owner_sql "$(cat "$work/pipeline-jobs.sql")" >/dev/null \
        && dc up -d --wait pipeline
}
check "with the taxonomy store filled, the pipeline worker starts and is healthy (its database heartbeat)" pipeline_up
pipeline_settled() { # every test job has ended (done or failed); Arelle takes seconds per job
    local open
    for _ in $(seq 1 120); do
        open="$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no like '0007654321-%' and status in ('queued', 'running')")" || return 1
        [ "$open" = 0 ] && return 0
        sleep 2
    done
    echo "jobs still open: $open"
    dc logs --tail 20 pipeline 2>&1
    return 1
}
check "the worker ends every job, one at a time" pipeline_settled
pipeline_results() {
    owner_sql "select accession_no || '|' || status || '|' || attempts || '|' || coalesce(reason, '') from ingest_ops.job_runs where accession_no like '0007654321-%' order by accession_no" \
        >"$work/pipeline-results.txt" && pipeline_jobs check "$work/pipeline-results.txt"
}
check "each job ends as its case says: 3 facts loaded; a changed file, a traversing name, a link to the worker's own secret, an entity bomb, a remote DTD, a missing file fail with their reasons; a stuck job is queued again once, then fails; a taxonomy file the store lacks, an import out of the job folder, an import from another host, a link to the filing's own .htm document fail; equal duplicates load once, different values for one context are left out; a filing without its fiscal year fails; combined filings load or fail by their filers (D5, D6, D13)" pipeline_results
# 5a: case 14's anomaly, read back from pipeline.anomalies: one record of the two different values
# at the same decimals, kept out; the consistent pair loaded once, with the more precise value
case14_anomaly() {
    local got rows
    got="$(owner_sql "select rule || '|' || kept_out || '|' || concept || '|' || period_end || '|' || (select string_agg(e->>'value', ',' order by e->>'value') from jsonb_array_elements(facts) e) from pipeline.anomalies where accession_no = '0007654321-26-000014'")" || return 1
    [ "$got" = "inconsistent-duplicates|true|test:Revenues|2025-09-30|1,1175000" ] \
        || { echo "anomalies: $got"; return 1; }
    rows="$(owner_ch "SELECT arrayStringConcat(arraySort(groupArray(concat(toString(period_end), '=', toString(toInt64(value)), '/', toString(decimals)))), ' ') FROM research.facts WHERE accession_no = '0007654321-26-000014'")" || return 1
    [ "$rows" = "2025-12-31=1250000/-3 2025-12-31=4800000/-3" ] \
        || { echo "case 14's rows: $rows"; return 1; }
}
check "5a: an inconsistent duplicate is kept out and recorded as one anomaly; a consistent pair loads once with its more precise value" \
    case14_anomaly
# D13 (4c2): whose facts, read back from research.facts per combined filing (pipeline_jobs.py, cases
# 17 to 19) as a sorted 'cik:axis=member' list
combined_rows() { # case number, then the expected list
    local got
    got="$(owner_ch "SELECT arrayStringConcat(arraySort(groupArray(concat(toString(cik), ':', arrayStringConcat(arrayMap(d -> concat(d.1, '=', d.2), dimensions), ',')))), ' ') FROM research.facts WHERE accession_no = '$(printf '0007654321-26-%06d' "$1")'")" || return 1
    [ "$got" = "$2" ] || { echo "case $1: $got"; return 1; }
}
check "D13: a combined filing's facts carry the company each describes: the co-registrant's under its own CIK without its member, a joint venture's a dimension of the parent's" \
    combined_rows 17 "7654321: 7654321:q:LegalEntityAxis=q:JointVentureMember 7654322:"
check "D13: a co-registrant the SEC's header does not list stays a dimension of the parent's fact (Revlon's case, the owner's choice of 2026-12-06)" \
    combined_rows 18 "7654321: 7654321:q:LegalEntityAxis=q:JointVentureMember 7654321:q:LegalEntityAxis=q:SubMember"
check "D13: a filing whose own CIK the header does not list loads nothing" combined_rows 19 ""
# D1, point in time, through the view every reader uses (migration 0002): before the first filing
# nothing; from its acceptance its three values, the quarter and the year that end the same day both
# among them; after the restatement the restated values; both versions stay in research.facts
as_of() { # moment, then the expression to select
    owner_ch "SELECT $2 FROM research.facts_as_of(as_of = '$1') WHERE cik = 7654321"
}
seen_as_of() { # moment, then the expected 'start/end=value' list, sorted
    local got
    got="$(as_of "$1" "arrayStringConcat(arraySort(groupArray(concat(toString(period_start), '/', toString(period_end), '=', toString(value)))), ' ')")" || return 1
    [ "$got" = "$2" ] || { echo "as of $1: $got"; return 1; }
}
check "D1: as of a millisecond before the first filing's acceptance, no fact" \
    seen_as_of "2026-01-30 20:59:59.999" ""
check "D1: from its acceptance, its values; the fourth quarter and the year that end the same day both appear" \
    seen_as_of "2026-01-30 21:00:00.000" "2025-01-01/2025-12-31=4800000 2025-07-01/2025-09-30=1175000 2025-10-01/2025-12-31=1250000"
check "D1: after the restatement's acceptance, the restated values" \
    seen_as_of "2026-03-02 21:00:00.000" "2025-01-01/2025-12-31=4810000 2025-07-01/2025-09-30=1175000 2025-10-01/2025-12-31=1260000"
check "D1: the restatement is a second row; the first version stays" owner_ch \
    "SELECT throwIf(uniqExact(value) != 2 OR min(known_at) != '2026-01-30 21:00:00.000') FROM research.facts WHERE cik = 7654321 AND period_start = '2025-10-01'"
never_later() { # for each moment, no fact accepted after it
    local at got
    for at in "2020-01-01 00:00:00.000" "2026-01-30 21:00:00.000" "2026-02-14 12:34:56.789" "2026-03-02 20:59:59.999" "2026-03-02 21:00:00.000" "2030-12-31 23:59:59.999"; do
        got="$(as_of "$at" "countIf(known_at > toDateTime64('$at', 3, 'UTC'))")" || return 1
        [ "$got" = 0 ] || { echo "as of $at: $got facts accepted later"; return 1; }
    done
}
check "D1: at none of six moments does the view return a fact accepted later" never_later
# D2: the same filings processed again leave research.facts as it was (count and a hash of every
# row) and each job says it loaded nothing new
facts_digest() { owner_ch "SELECT count(), sum(cityHash64(*)) FROM research.facts WHERE cik IN (7654321, 7654322)"; }
pipeline_again() {
    local before after nothing
    before="$(facts_digest)" || return 1
    owner_sql "update ingest_ops.job_runs set status = 'queued', attempts = 0, reason = null, started_at = null, finished_at = null where accession_no like '0007654321-%' and status = 'done'" >/dev/null || return 1
    pipeline_settled || return 1
    after="$(facts_digest)" || return 1
    [ "$before" = "$after" ] || { echo "facts before: $before, after: $after"; return 1; }
    nothing="$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no like '0007654321-%' and status = 'done' and reason like '%; 0 facts loaded, %'")"
    [ "$nothing" = 6 ] || { echo "jobs done again without new facts: $nothing of 6"; return 1; }
}
check "D2: the six loaded filings processed again, two of them combined: research.facts unchanged (count and row hash), each job loads 0 new facts" pipeline_again
# just retry-failed: every failed job back to the queue and processed again; done jobs untouched
pipeline_retry() {
    local failed mark out again untouched
    failed="$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no like '0007654321-%' and status = 'failed'")" || return 1
    [ "$failed" -gt 0 ] || { echo "no failed test job to retry"; return 1; }
    mark="$(owner_sql "select now()")" || return 1
    out="$(bash "$repo/deploy/compose/stack/retry-failed.sh")" || { echo "$out"; return 1; }
    case $out in "retry-failed: $failed failed jobs queued again: "*) ;; *) echo "output: $out"; return 1 ;; esac
    pipeline_settled || return 1
    again="$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no like '0007654321-%' and attempts = 1 and started_at > '$mark' and status in ('done', 'failed') and reason not like 'queued again%'")" || return 1
    [ "$again" = "$failed" ] || { echo "processed again: $again of $failed"; return 1; }
    untouched="$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no like '0007654321-%' and started_at > '$mark'")" || return 1
    [ "$untouched" = "$failed" ] || { echo "jobs started after the retry: $untouched, failed before: $failed"; return 1; }
}
check "just retry-failed queues every failed job again and the worker processes each once more; done jobs stay as they were" pipeline_retry
# just reload (4c2, reload.sh): each refusal deletes nothing and queues nothing; a good run on the
# combined filing (case 17) hashes, deletes, checks and queues in that order, and the worker loads the
# same facts again (D2 holds)
c17=0007654321-26-000017
reload_() { AETHERSPARK_LOG_DIR="$work/logs" bash "$repo/deploy/compose/stack/reload.sh" "$@"; }
c17_rows() { owner_ch "SELECT count(), sum(cityHash64(cik, concept, value, dimensions, fact_hash)) FROM research.facts WHERE accession_no = '$c17'"; }
c17_before="$(c17_rows)"
reload_refuses() { # the list file's content, then the message expected
    local out
    printf '%s' "$1" >"$work/reload.txt"
    out="$(reload_ "$work/reload.txt" 2>&1)" && { echo "accepted: $out"; return 1; }
    case $out in *"$2"*) ;; *) echo "output: $out"; return 1 ;; esac
    [ "$(c17_rows)" = "$c17_before" ] || { echo "case 17's facts changed"; return 1; }
    [ "$(owner_sql "select status from ingest_ops.job_runs where accession_no = '$c17'")" != queued ] \
        || { echo "case 17's job queued"; return 1; }
}
check "just reload refuses an empty list" reload_refuses "" "the list is empty"
check "... a line that is not an accession number" reload_refuses "$c17 x"$'\n' "line 1 is not an accession number"
check "... a filing that is not stored" reload_refuses "0007654321-26-000099"$'\n' "0007654321-26-000099: not a stored filing"
check "... a filing named twice" reload_refuses "$c17"$'\n'"$c17"$'\n' "the list names a filing twice"
reload_refuses_running() {
    local status=0
    owner_sql "update ingest_ops.job_runs set status = 'running', started_at = now() where accession_no = '$c17'" >/dev/null || return 1
    reload_refuses "$c17"$'\n' "$c17: its job is running" || status=1
    owner_sql "update ingest_ops.job_runs set status = 'done' where accession_no = '$c17'" >/dev/null || status=1
    return "$status"
}
check "... a filing whose job is running" reload_refuses_running
reload_refuses_changed() {
    local file="$work/raw/7654321/$c17/q.htm" status=0
    cp "$file" "$work/q.htm.saved" && printf 'x' >>"$file" || return 1
    reload_refuses "$c17"$'\n' "$c17: q.htm differs from its recorded SHA-256" || status=1
    cp "$work/q.htm.saved" "$file" || status=1
    return "$status"
}
check "... a filing whose raw file changed (the whole run refused)" reload_refuses_changed
reload_good() {
    local out n prev=0 phrase
    printf '%s\n' "$c17" >"$work/reload.txt"
    out="$(reload_ "$work/reload.txt" 2>&1)" || { echo "$out" | tail -8; return 1; }
    for phrase in "3 raw files hashed, all as recorded" "3 rows to delete in total" \
        "0 rows left for the listed filings" "1 jobs queued again"; do
        n="$(printf '%s\n' "$out" | grep -nF "$phrase" | head -1 | cut -d: -f1)"
        [ -n "$n" ] && [ "$n" -gt "$prev" ] || { echo "not in order: $phrase"; printf '%s\n' "$out"; return 1; }
        prev=$n
    done
    pipeline_settled || return 1
    [ "$(c17_rows)" = "$c17_before" ] || { echo "case 17 after the reload: $(c17_rows), before: $c17_before"; return 1; }
    [ "$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no = '$c17' and status = 'done' and reason like '%; 3 facts loaded, 0 already stored%'")" = 1 ] \
        || { echo "job: $(owner_sql "select status || ' ' || reason from ingest_ops.job_runs where accession_no = '$c17'")"; return 1; }
    ls "$work"/logs/reload-*.log >/dev/null 2>&1 || { echo "no log in $work/logs"; return 1; }
}
check "just reload: a good run hashes, deletes, checks 0 rows and queues, in that order; the worker loads the same facts again (D2); its output kept in a log" reload_good
# 5a: `just reload --all` takes every filing whose job has ended. Afterwards each filing loaded
# before has the same facts, case 14's anomaly is recorded once again (deleted with its facts, then
# written by the worker), and case 9 (failed after two stuck attempts) loads on its fresh attempt
c9=0007654321-26-000009
loaded_rows() { owner_ch "SELECT count(), sum(cityHash64(accession_no, cik, concept, value, dimensions, fact_hash)) FROM research.facts WHERE accession_no LIKE '0007654321-%' AND accession_no != '$c9'"; }
reload_all() {
    local out before
    before="$(loaded_rows)" || return 1
    out="$(reload_ --all 2>&1)" || { echo "$out" | tail -8; return 1; }
    for phrase in "filings from every filing whose job has ended" "anomaly records deleted" "jobs queued again"; do
        printf '%s\n' "$out" | grep -qF "$phrase" || { echo "missing: $phrase"; printf '%s\n' "$out" | tail -8; return 1; }
    done
    pipeline_settled || return 1
    [ "$(loaded_rows)" = "$before" ] || { echo "facts after: $(loaded_rows), before: $before"; return 1; }
    case14_anomaly || return 1
    [ "$(owner_sql "select status from ingest_ops.job_runs where accession_no = '$c9'")" = done ] \
        || { echo "case 9: $(owner_sql "select status || ' ' || reason from ingest_ops.job_runs where accession_no = '$c9'")"; return 1; }
}
check "just reload --all: every ended filing loaded again, the same facts, its anomalies recorded once again" reload_all
pipeline_alive() {
    [ "$(docker inspect -f '{{.State.Health.Status}} {{.RestartCount}}' "$(dc ps -q pipeline)")" = "healthy 0" ]
}
check "... and the worker is still running and healthy after the hostile files" pipeline_alive
check "no job folder is left in its memory" sh -c '[ -z "$(docker exec "$1" ls -A /jobs)" ]' _ "$(dc ps -q pipeline)"
pipeline_networks() {
    local got
    got="$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$(dc ps -q pipeline)")"
    [ "$got" = "${COMPOSE_PROJECT_NAME}_ingest " ] || { echo "networks: $got"; return 1; }
}
check "the worker is on ingest only (no proxy network, no route out)" pipeline_networks
pipeline_no_listener() { # as the ingester's
    local found
    found="$(pip_ cat /proc/net/tcp /proc/net/tcp6 | awk '$4 == "0A" && $2 !~ /^0B00007F:/')$(pip_ cat /proc/net/unix | awk 'NR > 1 && $4 == "00010000"')"
    [ -z "$found" ] || { echo "$found"; return 1; }
}
check "the worker listens on no socket, TCP or Unix" pipeline_no_listener
refuse "the worker cannot write the raw folder (read-only)" pip_ touch /raw/.stack-test
refuse "the worker cannot write the taxonomy store (read-only)" pip_ touch /taxonomies/.stack-test
refuse "the worker cannot write its program files (read-only root)" pip_ touch /usr/local/lib/python3.12/site-packages/stack-test
pipeline_secrets_hidden() { # as the ingester's C5, for both of its passwords
    local id s
    id="$(dc ps -q pipeline)"
    docker exec "$id" sh -c '
        for s in /run/secrets/*; do
            for e in /proc/[0-9]*/environ; do
                if tr "\0" "\n" <"$e" 2>/dev/null | grep -qF -f "$s"; then echo "$s in $e"; exit 1; fi
            done
        done' || return 1
    for s in postgres-data-pipeline-password clickhouse-pipeline-password; do
        if docker inspect "$id" | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in inspect"; return 1; fi
        if docker logs "$id" 2>&1 | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in the log"; return 1; fi
    done
}
check "no secret value in the worker's process environments, inspect output or log (C5)" pipeline_secrets_hidden

echo "--- the price store and its loader (prices.md, decision 2, sections 1-3; PR 2 of the prices build; T22, T23)"
# Made-up securities and prices only (tests/stack/price_jobs.py). The price job itself comes with
# PR 3: here the batches are put in the price folder and queued by the migration owner, as the
# price job will. Every bad row carries a planted value that nothing may ever repeat
price_jobs() { python3 -I "$repo/tests/stack/price_jobs.py" "$@"; }
sentinel="$(price_jobs sentinel)"
price_files="$(find "$repo/deploy/compose/stack/clickhouse/migrations-prices" -name '*.sql' | wc -l)"
# Its objects: the three tables, its log, and the views its migrations create (PR 4a on)
price_views="$(cat "$repo"/deploy/compose/stack/clickhouse/migrations-prices/*.sql | grep -oE '^CREATE OR REPLACE VIEW prices\.[a-z_]+' | sort -u | wc -l)"
price_objects=$((4 + price_views))
check "the price store exists: its three tables, its own log and its $price_views views, every file of migrations-prices/ in it" owner_ch \
    "SELECT throwIf((SELECT count() FROM system.tables WHERE database = 'prices') != $price_objects OR (SELECT count() FROM prices.migrations) != $price_files)"
check "... and the main log holds none of the price store's files" owner_ch \
    "SELECT throwIf(count() != 0) FROM meta.migrations WHERE name IN (SELECT name FROM prices.migrations)"
check "ClickHouse's start names the price store on a line of its own" bash -c \
    "docker logs '$(dc ps -q clickhouse)' 2>&1 | grep -F 'clickhouse: the price store is current, ' >/dev/null"
refuse "the migration owner cannot back up the price store (no BACKUP right on prices)" owner_ch \
    "BACKUP DATABASE prices TO Disk('backups', 'stack-test-prices')"
check "the pipeline reads a price table over TLS" chc_is 0 pipeline pipeline \
    "SELECT count() FROM prices.daily WHERE batch_id = 'none'"
refuse "the pipeline cannot read the price store's log" chc pipeline pipeline "SELECT count() FROM prices.migrations"
check "the price job adds a batch over TLS from the ingest network (in a transaction rolled back)" pgdc price_job price-job "$pgd_tls" \
    "begin; insert into price_ops.job_runs (batch_id, contract) values ('20000101T000000Z-00000000', '{}'); rollback"
refuse "the price job cannot read the batches" pgdc price_job price-job "$pgd_tls" "select count(*) from price_ops.job_runs"
refuse "the price job cannot read the filings' jobs" pgdc price_job price-job "$pgd_tls" "select count(*) from ingest_ops.job_runs"
refuse "the price job cannot read ref" pgdc price_job price-job "$pgd_tls" "select count(*) from ref.issuers"
refuse "the price job cannot set a batch's status" pgdc price_job price-job "$pgd_tls" \
    "insert into price_ops.job_runs (batch_id, contract, status) values ('20000101T000000Z-00000001', '{}', 'done')"
refuse "the ingester has nothing on price_ops" pgdc ingester ingester "$pgd_tls" "select count(*) from price_ops.job_runs"
refuse "the database refuses a reason that quotes a value (its check)" owner_sql \
    "insert into price_ops.job_runs (batch_id, contract, reason) values ('20000101T000000Z-00000002', '{}', 'value stocks.csv line 2 column close -1.5')"
# Never the planted value itself: Postgres writes a refused row into its own log, which the
# planted value's check below searches (the first run of PR 2 found this test's own row there)
for quoted in "value 9876543.21" "date 2026-12-31" "ticker aapl" "file stocks.csv.zip"; do
    refuse "the database refuses a reason that quotes data in place of a file name: $quoted" owner_sql \
        "insert into price_ops.job_runs (batch_id, contract, reason) values ('20000101T000000Z-00000003', '{}', '$quoted')"
done
refuse "the database refuses a contract with a key of its own (it is in every backup)" owner_sql \
    "insert into price_ops.job_runs (batch_id, contract) values ('20000101T000000Z-00000004', '{\"note\": \"anything\"}')"
prices_queued() {
    price_jobs prepare "$AETHERSPARK_PRICES_DIR" >"$work/price-jobs.sql" && owner_sql "$(cat "$work/price-jobs.sql")" >/dev/null
}
check "seven made-up batches are put in the price folder and queued" prices_queued
prices_settled() { # every test batch has ended (the worker takes them when no filing waits)
    local open
    for _ in $(seq 1 90); do
        open="$(owner_sql "select count(*) from price_ops.job_runs where batch_id like '2027010%' and status in ('queued', 'running')")" || return 1
        [ "$open" = 0 ] && return 0
        sleep 2
    done
    echo "batches still open: $open"
    return 1
}
check "the worker ends every price batch" prices_settled
prices_results() {
    owner_sql "select batch_id || '|' || status || '|' || coalesce(reason, '') from price_ops.job_runs where batch_id like '2027010%' order by batch_id" \
        >"$work/price-results.txt" && price_jobs check "$work/price-results.txt"
}
check "each batch ends as its case says: a full batch of zips and a CSV increment loaded with their counts; a negative close, a file changed after its hash, a zip of two files, a link and an unknown ticker refused by code, file, line and column" prices_results
prices_stored() { # each batch's rows per table: as its case says, none for a refused batch
    local batch table rows got
    while IFS='|' read -r batch table rows; do
        got="$(owner_ch "SELECT count() FROM $table WHERE batch_id = '$batch'")" || return 1
        [ "$got" = "$rows" ] || { echo "$batch $table: $got rows, not $rows"; return 1; }
    done < <(price_jobs stored)
}
check "the store holds each loaded batch's rows and nothing of a refused one" prices_stored
check "the close as traded is stored apart from the provider's adjusted closes, exactly" owner_ch \
    "SELECT throwIf(toString(close_as_traded) != '100.25' OR security_id != '901001') FROM prices.daily WHERE trade_date = '2024-06-03'"
prices_again() { # the full batch run again: every part is there, so nothing is added
    owner_sql "update price_ops.job_runs set status = 'queued', reason = null, attempts = 0, started_at = null, finished_at = null where batch_id = '20270104T050012Z-00000001'" >/dev/null \
        && prices_settled \
        && [ "$(owner_sql "select reason from price_ops.job_runs where batch_id = '20270104T050012Z-00000001'")" = "loaded tickers 2 actions 2 stocks 3 other 1 already 3" ] \
        && prices_stored
}
check "a batch run again adds nothing: its parts are stored already" prices_again
prices_quote_nothing() { # T22: the planted value in no reason and no container's log; no query log
    local c t out half="${sentinel:0:8}"
    [ "$(owner_sql "select count(*) from price_ops.job_runs where reason like '%$half%'")" = 0 ] || { echo "a reason"; return 1; }
    for c in $(dc ps -aq); do # each log read whole first: with pipefail, grep's early exit would hide a match
        out="$(docker logs "$c" 2>&1)" || { echo "the log of $c not read"; return 1; }
        if [[ "$out" == *"$sentinel"* ]]; then echo "the log of $(docker inspect -f '{{.Name}}' "$c")"; return 1; fi
    done
    # ClickHouse keeps no table of queries or messages: config.xml, its only configuration, names
    # no system log, so its console log, searched above, is its only log. Each table is asked for
    # by name: one that exists but is not the owner's answers ACCESS_DENIED, an absent one
    # UNKNOWN_TABLE. A system log added to config.xml fails here, to be searched for the value.
    for t in query_log query_thread_log query_views_log text_log; do
        out="$(owner_ch "SELECT 1 FROM system.$t LIMIT 1" 2>&1)"
        [[ "$out" == *UNKNOWN_TABLE* ]] || { echo "ClickHouse keeps system.$t: search it for the planted value here"; return 1; }
    done
}
check "the planted value is in no batch's reason and no container's log, and ClickHouse keeps no query or text log (B-P1)" prices_quote_nothing

echo "--- the price job (prices.md, sections 1 and 5; PR 3): the owner's fetch through the runtime proxy to a stand-in API, the key in no log"
# A made-up key of the api-key form; the stand-in gets only its SHA-256, so the key is in no
# environment, and every log below is searched for it. The stand-in is on egress-runtime under the
# reserved name api.prices.test, over TLS from a root of the test's own; the price job reaches it
# as it will the provider, through the runtime proxy, whose list for the price job's address is the
# test's (tests/stack/price-job-test.allowlist), and trusts that root for the .test name only
price_key="stack-test-key-$(head -c 8 /dev/urandom | od -An -tx1 | tr -d ' \n')"
price_stub_name="${COMPOSE_PROJECT_NAME}-price-stub"
price_host=api.prices.test
mkdir -p "$work/price-stub" "$work/price-tls"
fetch_() {
    AETHERSPARK_LOG_DIR="$work/logs" AETHERSPARK_PRICES_STAND_IN="https://$price_host/v1.0/data/" \
        AETHERSPARK_PRICES_STAND_IN_ROOT="$work/price-tls/root.crt" bash "$repo/deploy/compose/stack/prices.sh" fetch "${overlay[@]}"
}
price_tls() { # the stand-in's root and its certificate for the .test name, made by step in the PKI container
    local out
    out="$(on_pki "cd /tmp && step certificate create 'Price stand-in root' r.crt r.key --profile root-ca --no-password --insecure >/dev/null 2>&1 \
        && step certificate create $price_host l.crt l.key --profile leaf --ca r.crt --ca-key r.key --san $price_host \
            --not-after 24h --no-password --insecure >/dev/null 2>&1 \
        && cat r.crt && echo ==== && cat l.crt && echo ==== && cat l.key" 2>/dev/null)" || { echo "no certificate made"; return 1; }
    awk -v d="$work/price-tls" 'BEGIN { f = d "/root.crt" } /^====$/ { n++; f = d (n == 1 ? "/tls.crt" : "/tls.key"); next } { print > f }' <<<"$out"
    chmod 0644 "$work/price-tls/root.crt" "$work/price-tls/tls.crt" && chmod 0600 "$work/price-tls/tls.key" || return 1
    [ "$(grep -c 'BEGIN CERTIFICATE' "$work/price-tls/root.crt")" = 1 ] && grep -q 'PRIVATE KEY' "$work/price-tls/tls.key" \
        || { echo "the certificates were not split"; return 1; }
}
check "the stand-in's certificate for $price_host comes from a root of the test's own" price_tls
price_stub_up() {
    docker run -d --name "$price_stub_name" --network "${COMPOSE_PROJECT_NAME}_egress-runtime" --network-alias "$price_host" \
        --read-only --cap-drop ALL --user "$AETHERSPARK_UID:$AETHERSPARK_GID" --sysctl net.ipv4.ip_unprivileged_port_start=443 \
        -e STUB_KEY_SHA256="$(printf '%s' "$price_key" | sha256sum | cut -d' ' -f1)" \
        -v "$repo/tests/stack/stub_prices.py:/stub/stub_prices.py:ro" -v "$work/price-stub:/log" \
        -v "$work/price-tls/tls.crt:/tls/tls.crt:ro" -v "$work/price-tls/tls.key:/tls/tls.key:ro" \
        "$py_image" python3 -I /stub/stub_prices.py >/dev/null || return 1
    for _ in $(seq 1 30); do
        docker logs "$price_stub_name" 2>&1 | grep -F 'price-stub listening' >/dev/null && return 0
        sleep 1
    done
    docker logs "$price_stub_name" 2>&1 | tail -5
    return 1
}
check "the price API's stand-in starts on egress-runtime as $price_host, over TLS (made-up rows only)" price_stub_up
fetch_without_key() {
    local out rc=0
    out="$(fetch_ 2>&1)" || rc=$?
    [ "$rc" = 2 ] && grep -F 'just secrets enter price-api-key' <<<"$out" >/dev/null || { echo "exit $rc: $(tail -3 <<<"$out")"; return 1; }
}
check "without the key entered, just prices fetch names how to enter it and fetches nothing" fetch_without_key
refuse "a key not of the api-key form is refused when entered" enter price-api-key "not a key&limit=1"
price_key_in() { enter price-api-key "$price_key" && python3 -I "$repo/deploy/secret-store/secret_store.py" unseal >/dev/null; }
check "the made-up key is entered and unsealed (kind api-key)" price_key_in
price_rows() { owner_sql "select count(*) from price_ops.job_runs"; }
price_batch_ends() { # batch, reason expected: the worker ends the job's batch with that reason
    local state
    for _ in $(seq 1 60); do
        state="$(owner_sql "select status || '|' || coalesce(reason, '') from price_ops.job_runs where batch_id = '$1'")" || return 1
        case "$state" in queued* | running* | "") sleep 2 ;; *) break ;; esac
    done
    [ "$state" = "done|$2" ] || { echo "$1: $state"; return 1; }
}
fetch_increment() { # the store holds the earlier batches, so the command asks for an increment
    local out before batch
    before="$(price_rows)" || return 1
    out="$(fetch_ 2>&1)" || { tail -8 <<<"$out"; return 1; }
    grep -F -- '- an increment: tickers updated from 2026-12-30, prices updated from 2026-12-30' <<<"$out" >/dev/null || { tail -8 <<<"$out"; return 1; }
    grep -F 'queued, increment: tickers 2 rows in 1 requests, actions 1 rows in 1 requests, stocks 7 rows in' <<<"$out" >/dev/null || { tail -8 <<<"$out"; return 1; }
    batch="$(grep -oE 'batch [0-9]{8}T[0-9]{6}Z-[0-9a-f]{8} queued' <<<"$out" | cut -d' ' -f2)"
    [ -n "$batch" ] && [ "$(price_rows)" = $((before + 1)) ] || { echo "no new batch row"; return 1; }
    printf '%s\n' "$batch" >"$work/price-job-batch"
    price_batch_ends "$batch" "loaded tickers 1 actions 1 stocks 7 other 1"
}
runtime_proxy_id="$(dc ps -q egress-runtime)"
check "just prices fetch runs the job: an increment from the store's dates, full windows split, one batch the worker loads" fetch_increment
runtime_proxy_kept() { # the job's run left the proxy running as the test started it, with the test's list for the price job
    [ -n "$runtime_proxy_id" ] && [ "$(dc ps -q egress-runtime)" = "$runtime_proxy_id" ] || { echo "the runtime proxy was recreated"; return 1; }
}
check "... and left the runtime proxy as the test started it (Compose did not recreate it without the test's list)" runtime_proxy_kept
price_job_stored() {
    local batch
    batch="$(cat "$work/price-job-batch")" || return 1
    [ "$(owner_ch "SELECT count() FROM prices.daily WHERE batch_id = '$batch'")" = 7 ] || { echo "the batch's prices"; return 1; }
    owner_ch "SELECT throwIf(toString(close_as_traded) != '63') FROM prices.daily WHERE batch_id = '$batch' AND trade_date = '2026-12-30'" >/dev/null
}
check "... its rows are in the store, the close as traded as the stand-in gave it" price_job_stored
price_job_files() { # the batch's own folder (0700) and files (0600), the stack user's, never overwritten
    local batch modes
    batch="$(cat "$work/price-job-batch")" || return 1
    modes="$(stat -c '%a %u' "$AETHERSPARK_PRICES_DIR/$batch" "$AETHERSPARK_PRICES_DIR/$batch"/* | sort -u | tr '\n' ' ')"
    [ "$modes" = "600 $AETHERSPARK_UID 700 $AETHERSPARK_UID " ] || { echo "modes: $modes"; return 1; }
    [ "$(find "$AETHERSPARK_PRICES_DIR/$batch" -type f | wc -l)" = 3 ] || { echo "files: $(ls "$AETHERSPARK_PRICES_DIR/$batch")"; return 1; }
}
check "... in a folder of its own (0700) with three files (0600), the stack user's" price_job_files
price_stub_requests() { # every request with the key, the columns, an explicit window and the limit
    python3 -I - "$work/price-stub/requests.jsonl" <<'EOF'
import json, sys
seen = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8")]
assert seen and all(s["key_ok"] for s in seen), "a request without the key"
assert all(s.get("from") and s.get("to") and s.get("limit") == "4" for s in seen), "a request without its window"
stocks = [s for s in seen if s["path"] == "stocks"]
assert len(stocks) > 1, "no window was split"
assert all(s.get("lastupdated.gte") == "2026-12-30" for s in stocks), "the prices' increment"
assert all("lastupdated.gte" not in s for s in seen if s["path"] == "actions"), "an actions filter"
assert all(s.get("table") == "stocks" for s in seen if s["path"] == "tickers"), "the tickers' table"
EOF
}
check "... the stand-in saw the key, the columns, an explicit window and the limit in every request" price_stub_requests
price_job_through_proxy() { # MAY 8: the job's requests are tunnels from its fixed address, and the
    # proxy's log holds the host and port only, never the address's path or query with the key
    local out
    out="$(dc logs --no-log-prefix egress-runtime 2>&1)" || { echo "the proxy's log not read"; return 1; }
    grep -E "client=${price_job_ip//./\\.} method=CONNECT target=${price_host//./\\.}:443 sni=${price_host//./\\.} .*result=TCP_TUNNEL" <<<"$out" >/dev/null \
        || { echo "no tunnel from the price job's address: $(grep -F "$price_host" <<<"$out" | tail -2)"; return 1; }
    if [[ "$out" == *"$price_key"* || "$out" == *api_key* || "$out" == */v1.0/data* ]]; then
        echo "the proxy's log holds more than the host"; return 1
    fi
}
check "... through the runtime proxy, from the price job's fixed address, with the key and the path in no line of its log" price_job_through_proxy
on_ingester() { # curl's arguments, from the ingester's own address: in its network namespace if it
    # runs, else a throw-away client at its address (a stopped container holds none)
    local id
    id="$(dc ps -q ingester)"
    if [ -n "$id" ]; then
        docker run --rm --network "container:$id" --read-only --cap-drop ALL \
            --user "$AETHERSPARK_UID:$AETHERSPARK_GID" "$rt_curl_image" "$@"
    else
        on_runtime --ip "$ingester_ip" "$@"
    fi
}
check "at the ingester's address, the price API's host is refused: it is the price job's list (prices.md, section 6)" \
    proxy_refuses "$ingester_ip" "$price_host" on_ingester
# The other client's name in the TLS hello of an allowed tunnel: each client's names are checked
# against its own list, so Squid terminates it (with one list for both, it would splice it through)
other_name_terminated() { # the client's address, the CONNECT's host, the TLS name, how to run curl
    local ip="$1" connect="$2" name="$3" out
    shift 3
    if "$@" -s -k -o /dev/null -m 15 --proxy "$rt_proxy" --connect-to "$name:443:$connect:443" "https://$name/" >/dev/null 2>&1; then
        echo "an answer came back through the tunnel"; return 1
    fi
    out="$(dc logs --no-log-prefix egress-runtime 2>&1)" || { echo "the proxy's log not read"; return 1; }
    grep -E "client=${ip//./\\.} method=CONNECT target=${connect//./\\.}:443 sni=${name//./\\.} .*down=0" <<<"$out" >/dev/null \
        || { echo "not logged as terminated: $(grep -F "sni=$name" <<<"$out" | tail -2)"; return 1; }
}
check "at the price job's address, a tunnel to the stand-in with the SEC's name inside is terminated" \
    other_name_terminated "$price_job_ip" "$price_host" www.sec.gov on_runtime --ip "$price_job_ip"
check "at the ingester's address, a tunnel to the SEC with the stand-in's name inside is terminated" \
    other_name_terminated "$ingester_ip" www.sec.gov "$price_host" on_ingester
price_job_environment() { # .NET's query-string redaction stays on and no crash dump is written
    local config env
    config="$(dc --profile prices config --format json)" || return 1
    env="$(python3 -I -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["services"]["price-job"].get("environment", {})))' <<<"$config")$(docker image inspect -f '{{json .Config.Env}}' aetherspark/price-job:local)"
    for v in DOTNET_SYSTEM_NET_HTTP_DISABLEURIREDACTION DOTNET_DbgEnableMiniDump COMPlus_DbgEnableMiniDump; do
        if grep -F "$v" <<<"$env" >/dev/null; then echo "$v is set"; return 1; fi
    done
}
check "the price job's environment sets neither the redaction switch nor crash dumps (its own check refuses both)" price_job_environment
fetch_free_tier() { # an answer that is not the header asked for: refused whole, nothing left behind
    local out rc=0 before folders
    before="$(price_rows)" || return 1
    folders="$(find "$AETHERSPARK_PRICES_DIR" -mindepth 1 -maxdepth 1 | wc -l)"
    printf 'free-tier\n' >"$work/price-stub/mode"
    out="$(fetch_ 2>&1)" || rc=$?
    rm -f "$work/price-stub/mode"
    [ "$rc" = 1 ] && grep -F 'price job: refused: header tickers' <<<"$out" >/dev/null || { echo "exit $rc: $(tail -4 <<<"$out")"; return 1; }
    ! grep -F 'Exceeds free tier' <<<"$out" >/dev/null || { echo "the answer is quoted"; return 1; }
    [ "$(price_rows)" = "$before" ] && [ "$(find "$AETHERSPARK_PRICES_DIR" -mindepth 1 -maxdepth 1 | wc -l)" = "$folders" ] \
        || { echo "a row or a folder was left"; return 1; }
}
check "an answer other than the CSV asked for (the free tier's text) is refused whole: no row, no folder, the answer not quoted" fetch_free_tier
price_key_nowhere() { # T22: the key in no container's log, owner log, job row or rendered configuration
    local c out
    for c in $(dc ps -aq) "$price_stub_name"; do
        out="$(docker logs "$c" 2>&1)" || { echo "the log of $c not read"; return 1; }
        if [[ "$out" == *"$price_key"* ]]; then echo "the log of $(docker inspect -f '{{.Name}}' "$c")"; return 1; fi
        out="$(docker inspect "$c")" || return 1
        if [[ "$out" == *"$price_key"* ]]; then echo "the inspect output of $(docker inspect -f '{{.Name}}' "$c")"; return 1; fi
    done
    out="$(cat "$work"/logs/* 2>/dev/null)$(cat "$work/price-stub/requests.jsonl")$(dc --profile prices config 2>/dev/null)"
    if [[ "$out" == *"$price_key"* ]]; then echo "an owner log, the stand-in's record or the configuration"; return 1; fi
    out="$(owner_sql "select string_agg(batch_id || coalesce(reason, '') || contract::text, ' ') from price_ops.job_runs")" || return 1
    if [[ "$out" == *"$price_key"* ]]; then echo "a job row"; return 1; fi
}
check "the made-up key is in no container's log or inspect output, no owner log, no job row and no rendered configuration (T22)" price_key_nowhere

# D9c (5b): the consistency check (check-consistency.sh) on the loaded test filings. The worker is
# stopped first: it sends a job stuck in running back to the queue at every poll, and the stuck-job
# case below needs one to stay. D8's fact, inserted by the pipeline itself, names no filing: the
# check must name it, then it is removed before the clean run. Each seeded fact (concept test:D9c)
# sits in case 17's filing, which is otherwise correct, and is removed again.
check_() { AETHERSPARK_LOG_DIR="$work/logs" bash "$repo/deploy/compose/stack/check-consistency.sh" "$@"; }
check "D9c: the worker stopped" dc stop pipeline
d9c_d8_fact() {
    local out code=0
    out="$(check_ 2>&1)" || code=$?
    [ "$code" -eq 1 ] || { echo "exit $code: $(printf '%s\n' "$out" | tail -4)"; return 1; }
    case $out in *"mismatch:  4294967295: not an accession number"*) ;; *) echo "output: $out"; return 1 ;; esac
    owner_ch "DELETE FROM research.facts WHERE cik = 4294967295 SETTINGS lightweight_deletes_sync = 2" &&
        owner_ch "SELECT throwIf(count() != 0) FROM research.facts WHERE cik = 4294967295"
}
check "D9c: the fact the pipeline wrote without a filing (D8's) is named (exit 1), then removed" d9c_d8_fact
d9c_clean() {
    local out
    out="$(check_ 2>&1)" || { echo "$out" | tail -8; return 1; }
    case $out in *"every fact matches its filing and its company"*) ;; *) echo "output: $out"; return 1 ;; esac
    case $out in *"check-consistency: checked: "*" filing and company rows, "*" facts"*) ;; *) echo "output: $out"; return 1 ;; esac
    ls "$work"/logs/check-consistency-*.log >/dev/null 2>&1 || { echo "no log in $work/logs"; return 1; }
}
check "D9c: a clean store: exit 0, with its counts, its output kept in a log" d9c_clean
read -r c17_ms c17_form c17_filed <<<"$(owner_sql "select round(extract(epoch from known_at) * 1000)::bigint || ' ' || form || ' ' || filed_date from ref.filings where accession_no = '$c17'")"
d9c_seeded() { # cik, accession number (a ClickHouse literal), form, acceptance in ms, filing date, the line expected
    local out code=0 status=0
    owner_ch "INSERT INTO research.facts (cik, accession_no, form, concept, unit, value, period_start, period_end, known_at, filed_date, fiscal_year, fiscal_period, fact_hash) VALUES ($1, '$2', '$3', 'test:D9c', 'iso4217:USD', 1, '2024-01-01', '2024-12-31', fromUnixTimestamp64Milli(toInt64($4)), '$5', 2024, 'FY', repeat('0', 64))" || return 1
    out="$(check_ 2>&1)" || code=$?
    if [ "$code" -ne 1 ]; then
        echo "exit $code: $(printf '%s\n' "$out" | tail -4)"
        status=1
    else
        case $out in *"$6"*) ;; *) echo "output: $out"; status=1 ;; esac
        case $out in *"check-consistency: 1 mismatches"*) ;; *) echo "not exactly one mismatch: $out"; status=1 ;; esac
    fi
    owner_ch "DELETE FROM research.facts WHERE concept = 'test:D9c' SETTINGS lightweight_deletes_sync = 2" || status=1
    return "$status"
}
other_form=10-Q
[ "$c17_form" != 10-Q ] || other_form=10-K
check "D9c: one fact in a correct filing with an acceptance time one second off: exit 1, named" \
    d9c_seeded 7654321 "$c17" "$c17_form" "$((c17_ms + 1000))" "$c17_filed" \
    "mismatch: $c17 7654321: acceptance time differs from the filing's"
check "D9c: ... with another form" \
    d9c_seeded 7654321 "$c17" "$other_form" "$c17_ms" "$c17_filed" "mismatch: $c17 7654321: form differs from the filing's"
check "D9c: ... with a filing date one day off" \
    d9c_seeded 7654321 "$c17" "$c17_form" "$c17_ms" "$(date -u -d "$c17_filed + 1 day" +%F)" \
    "mismatch: $c17 7654321: filing date differs from the filing's"
check "D9c: ... under a company that is not one of the filing's filers" \
    d9c_seeded 7654399 "$c17" "$c17_form" "$c17_ms" "$c17_filed" \
    "mismatch: $c17 7654399: the company is not one of the filing's filers"
check "D9c: a fact of a filing the ingester never recorded" \
    d9c_seeded 7654321 0007654321-26-000098 "$c17_form" "$c17_ms" "$c17_filed" \
    "mismatch: 0007654321-26-000098 7654321: not a filing the ingester recorded"
check "D9c: a malformed accession number (a tab in it): named, with '?' for the tab" \
    d9c_seeded 7654321 '0007654321-26-00001\tx' "$c17_form" "$c17_ms" "$c17_filed" \
    "mismatch: 0007654321-26-00001?x 7654321: not an accession number"
check "D9c: ... a NUL in it: named, with '?'" \
    d9c_seeded 7654321 '0007654321-26-00001\0x' "$c17_form" "$c17_ms" "$c17_filed" \
    "mismatch: 0007654321-26-00001?x 7654321: not an accession number"
check "D9c: ... an invalid UTF-8 byte and a quote in it: named, with '?' for each" \
    d9c_seeded 7654321 "0007654321-26-00001\\xC0\\'x" "$c17_form" "$c17_ms" "$c17_filed" \
    "mismatch: 0007654321-26-00001??x 7654321: not an accession number"
d9c_stuck() { # a job running for 3 hours (the worker is stopped, so it stays), then put back as it was
    local saved out code=0 status=0
    saved="$(owner_sql "select status || ',' || coalesce(started_at::text, '') from ingest_ops.job_runs where accession_no = '$c17'")" || return 1
    owner_sql "update ingest_ops.job_runs set status = 'running', started_at = now() - interval '3 hours' where accession_no = '$c17'" >/dev/null || return 1
    out="$(check_ 2>&1)" || code=$?
    [ "$code" -eq 1 ] || { echo "exit $code: $(printf '%s\n' "$out" | tail -4)"; status=1; }
    case $out in *"mismatch: $c17: its job has been running since "*) ;; *) echo "output: $out"; status=1 ;; esac
    owner_sql "update ingest_ops.job_runs set status = split_part('$saved', ',', 1), started_at = nullif(split_part('$saved', ',', 2), '')::timestamptz where accession_no = '$c17'" >/dev/null || status=1
    return "$status"
}
check "D9c: a job running for longer than twice the stuck-job limit: exit 1, named" d9c_stuck
d9c_no_store() {
    local code=0
    COMPOSE_PROJECT_NAME=as-stack-test-none check_ >/dev/null 2>&1 || code=$?
    [ "$code" -eq 2 ] || { echo "exit $code"; return 1; }
}
check "D9c: a store not running: exit 2" d9c_no_store
check "D9c: clean again after the seeded facts are removed" d9c_clean
pipeline_down() { # the store emptied as it was, so the restart below leaves the pipeline out again
    dc rm -sf pipeline >/dev/null 2>&1
    owner_sql "delete from ingest_ops.job_runs where accession_no like '0007654321-%';
        delete from ref.filing_files where accession_no like '0007654321-%';
        delete from ref.filing_filers where accession_no like '0007654321-%';
        delete from ref.filings where cik = 7654321; delete from ref.issuers where cik = 7654321" >/dev/null \
        && rm -rf "$work/raw/7654321" "$work/taxonomies/https" "$work/taxonomies/MANIFEST.sha256" \
            "$work/pipeline-jobs.sql" "$work/pipeline-results.txt" "$work/reload.txt" "$work/q.htm.saved"
}
check "the worker is removed with its test jobs and files" pipeline_down

echo "--- the valuation in the brief (prices.md, decisions 4 and 5, section 4; WP4b.3 PR 4a): made-up companies and prices"
# Made-up companies 7654410 to 7654419, their facts and their prices (tests/stack/valuation_cases.sql),
# inserted by the owner; the facts are removed after, the prices go with the purge below. Each expected
# block (tests/stack/brief/valuation-*.txt) was written by hand from the case, never from the
# command's output; only the brief's valuation lines are compared, spaces squeezed.
valuation_norm() { awk '/^valuation/ {gsub(/ +/, " "); print}'; }
valuation_is() { # the expected block's name, then the brief's arguments
    local name=$1 out
    shift
    out="$(brief_ "$@" 2>&1)" || { echo "exit $?: $out"; return 1; }
    [ "$(printf '%s\n' "$out" | valuation_norm)" = "$(cat "$repo/tests/stack/brief/valuation-$name.txt")" ] ||
        { diff <(printf '%s\n' "$out" | valuation_norm) "$repo/tests/stack/brief/valuation-$name.txt"; return 1; }
}
check "valuation: the owner inserts the cases' facts and prices" owner_ch "$(cat "$repo/tests/stack/valuation_cases.sql")"
check "valuation: a 2-for-1 split between the cover page's date and the close doubles the count; market value, P/E and P/S with their filings" \
    valuation_is split 7654410 2025-06-30
check "valuation: a corrected close (a second version) counts, also for that day" valuation_is corrected 7654410 2025-06-27
check "valuation: a millisecond before the day ends in New York, its close is not known yet" \
    valuation_is day-not-ended 7654410 2025-06-28T03:59:59.998Z
check "valuation: before the 10-K's acceptance, no share count and no ratio" valuation_is before-10k 7654410 2025-02-15T20:59:59.999Z
check "valuation: a loss: P/E not meaningful, P/S computed" valuation_is loss 7654411 2025-06-30
check "valuation: two share classes: nothing computed, no class's close or count shown as the company's" valuation_is classes 7654412 2025-06-30
check "valuation: a halt longer than 5 market days: no recent price, the last close's day named" valuation_is halt 7654413 2025-06-30
check "valuation: a cover page more than 15 months old: no recent share count" valuation_is old-count 7654414 2025-06-30
check "valuation: no security at the provider" valuation_is no-price 7654415 2025-06-30
check "valuation: a close before the cover page's date, a split between: the count divided" \
    valuation_is close-before-count 7654416 2025-03-05
check "valuation: one class member alone is the company's count; net income by the mapping's second item, its note shown" \
    valuation_is one-class 7654417 2025-06-30
check "valuation: revenue of zero: P/S not meaningful" valuation_is zero-revenue 7654418 2025-06-30
check "valuation: another entity's shares and a warrant never count" valuation_is co-registrant 7654419 2025-06-30
# The reviews' cases (2027-01-02)
check "valuation: a last close 5 market days before the moment is recent" valuation_is five-days 7654420 2025-06-30
check "valuation: 6 market days before, it is not" valuation_is six-days 7654421 2025-06-30
check "valuation: a market holiday with one stray close is no market day" valuation_is holiday 7654422 2025-06-26
check "valuation: a split before both dates is not applied; a split and a reverse split after the count are" \
    valuation_is splits 7654423 2025-06-30
check "valuation: a tie is rounded half to even (12.345 to 12.34)" valuation_is half-even 7654424 2025-06-30
check "valuation: before a 10-K/A, the 10-K's net income" valuation_is amended-before 7654425 2025-03-31
check "valuation: after it, the 10-K/A's" valuation_is amended-after 7654425 2025-06-30
check "valuation: a 10-K accepted on a day with a close: both count at that day's end" valuation_is accepted-day 7654426 2025-03-03
check "... a millisecond before its acceptance, neither the 10-K nor that day's close" \
    valuation_is accepted-day-before 7654426 2025-03-03T20:59:59.999Z
check "valuation: a secondary class listed only after the moment does not count" valuation_is class-later-before 7654427 2025-03-31
check "... once it has a recent close, it does" valuation_is class-later-after 7654427 2025-06-30
check "valuation: a secondary class gone long before the moment does not count" valuation_is class-gone 7654428 2025-06-30
check "valuation: a split factor too small for 6 places is not computed" valuation_is factor-range 7654429 2025-06-30
valuation_split_known() { # moment, split factor expected for 7654423 (its 1-for-4 split is dated 2025-05-01)
    owner_ch "SELECT throwIf(split_factor != toDecimal128('$2', 6)) FROM prices.valuation_as_of(as_of = '$1', issuers = [7654423]) SETTINGS join_use_nulls = 0"
}
check "valuation: a split is not applied before its day has ended in New York" valuation_split_known '2025-05-02 03:59:59.998' 2
check "... and is at its end" valuation_split_known '2025-05-02 03:59:59.999' 0.5
# Point in time (prices.md, Tests, D1's rule for prices): at each moment around the cases' acceptances,
# splits and days' ends, no close of a day not ended in New York and no filing accepted after it
valuation_pit() {
    local m later
    for m in '2025-02-15 20:59:59.999' '2025-02-15 21:00:00.000' '2025-03-03 20:59:59.999' '2025-03-03 21:00:00.000' \
             '2025-03-04 04:59:59.998' '2025-03-04 04:59:59.999' '2025-03-05 04:59:59.998' '2025-03-05 04:59:59.999' \
             '2025-04-02 03:59:59.998' '2025-04-02 03:59:59.999' '2025-04-10 19:59:59.999' '2025-04-10 20:00:00.000' \
             '2025-05-02 03:59:59.998' '2025-05-02 03:59:59.999' '2025-06-20 03:59:59.998' '2025-06-20 03:59:59.999' \
             '2025-06-28 03:59:59.998' '2025-06-28 03:59:59.999' '2025-07-01 03:59:59.998' '2025-07-01 03:59:59.999'; do
        later="$(owner_ch "WITH toDateTime64('$m', 3, 'UTC') AS t
            SELECT countIf(close_date != toDate(0) AND close_date >= toDate(addMilliseconds(t, 1), 'America/New_York'))
                 + countIf(shares_accession != '' AND shares_known_at > t)
                 + countIf(net_income_accession != '' AND net_income_known_at > t)
                 + countIf(revenue_accession != '' AND revenue_known_at > t)
            FROM prices.valuation_as_of(as_of = '$m', issuers = range(7654410, 7654430)) SETTINGS join_use_nulls = 0")" || return 1
        [ "$later" = 0 ] || { echo "at $m: $later values later than the moment"; return 1; }
    done
}
check "valuation: at 20 moments, no value later than the moment (D1's rule for prices)" valuation_pit
refuse "valuation: the view refuses to run with join_use_nulls = 1 (it would read a missing value as computed)" owner_ch \
    "SELECT count() FROM prices.valuation_as_of(as_of = '2025-07-01 03:59:59.999', issuers = [7654410]) SETTINGS join_use_nulls = 1"
valuation_tsv_clean() { # the advisor's records: no valuation line, and the brief asks for none
    local out
    out="$(brief_ --tsv 7654410 2025-06-30 2>&1)" || { echo "exit $?: $out"; return 1; }
    ! grep -qE '^valuation|Sharadar' <<<"$out" || { echo "a valuation line in the records"; return 1; }
}
check "valuation: the brief's records (--tsv, the advisor's) hold none of it" valuation_tsv_clean
# Only the migration owner reads the views (prices.md, section 3): the pipeline has the tables alone
refuse "valuation: the pipeline cannot read the valuation view" chc pipeline pipeline \
    "SELECT count() FROM prices.valuation_as_of(as_of = '2025-07-01 03:59:59.999', issuers = [7654410])"
refuse "... nor the closes as of a moment" chc pipeline pipeline \
    "SELECT count() FROM prices.close_as_of(as_of = '2025-07-01 03:59:59.999')"
refuse "... nor the market days" chc pipeline pipeline \
    "SELECT count() FROM prices.market_days(from = '2025-06-01', to = '2025-06-30')"
valuation_removed() {
    owner_ch "DELETE FROM research.facts WHERE cik BETWEEN 7654410 AND 7654419 SETTINGS lightweight_deletes_sync = 2" &&
        owner_ch "SELECT throwIf(count() != 0) FROM research.facts WHERE cik BETWEEN 7654410 AND 7654419"
}
check "valuation: the cases' facts are removed" valuation_removed

echo "--- the golden cases in the stack: real filings as real jobs; D1, D2 and the flagged rules on real data (data-plane.md, 5c2a)"
# The golden excerpts (tests/golden/, 34 filings: c32 has no XBRL, c33 is c19-scale's filing) are
# queued as the ingester would queue them, with the closure as the only taxonomy store and the
# committed manifest beside it (the made-up taxonomies above sit at the same addresses, so they are
# gone first). The worker loads them; then what the stores answer is compared with the cases'
# expected files (tests/stack/golden_jobs.py, golden_check.py's comparisons): the rows and kept-out
# records, the view every reader uses at 70 moments (D1), the flagged rules (expected-flagged.csv),
# and all of it again after every job ran a second time (D2). Facts stay in this throw-away
# ClickHouse (append-only), so every question names the golden companies
golden="$repo/tests/golden"
# -B: importing golden_check.py writes no __pycache__ into the working tree
golden_jobs() { python3 -I -B "$repo/tests/stack/golden_jobs.py" "$@"; }
golden_store_fill() {
    # CI builds the closure's folder before layer 3 (the golden job's step and cache); here it is
    # built from the real store, in the pipeline image with no network, so nothing can be fetched,
    # with only what the builder reads mounted (read-only) and the golden check's limits
    local src=${AETHERSPARK_GOLDEN_TAXONOMY_DIR:-} store=/srv/taxonomies uid gid
    if [ -z "$src" ]; then
        [ -n "${WSL_DISTRO_NAME:-}" ] && store=/mnt/e/aetherspark/taxonomies
        [ -f "$store/MANIFEST.sha256" ] || { echo "no taxonomy store at $store (CI passes AETHERSPARK_GOLDEN_TAXONOMY_DIR)"; return 1; }
        uid="$(id -u)" gid="$(id -g)"
        (( 10#$uid != 0 && 10#$gid != 0 )) || { echo "not as root"; return 1; }
        src="$work/golden-taxonomies"
        mkdir -p "$src" || return 1
        docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
            --user "$uid:$gid" --memory 1g --pids-limit 32 --env-file /dev/null \
            --mount "type=bind,src=$repo/tools/golden_taxonomies.py,dst=/t/golden_taxonomies.py,readonly" \
            --mount "type=bind,src=$repo/tests/golden/taxonomy,dst=/committed,readonly" \
            --mount "type=bind,src=$repo/deploy/taxonomies/MANIFEST.sha256,dst=/t/MANIFEST.sha256,readonly" \
            --mount "type=bind,src=$store,dst=/store,readonly" --mount "type=bind,src=$src,dst=/out" \
            --entrypoint python aetherspark/pipeline:local -I -B /t/golden_taxonomies.py \
            --closure /committed/closure.txt --manifest /t/MANIFEST.sha256 --committed /committed \
            --cache /store --out /out >"$work/golden-taxonomies.log" 2>&1 \
            || { tail -20 "$work/golden-taxonomies.log"; return 1; }
        # (The output stays in the log: the whole store stands in for the cache, so its files
        # outside the closure are named in warnings each time, which is expected here)
    fi
    [ -z "$(ls -A "$work/taxonomies")" ] || { echo "the store is not empty: $(ls -A "$work/taxonomies")"; return 1; }
    cp -R "$src"/. "$work/taxonomies/" \
        && cmp "$work/taxonomies/MANIFEST.sha256" "$repo/deploy/taxonomies/MANIFEST.sha256" \
        && golden_jobs store "$golden" "$work/taxonomies"
}
check "the taxonomy store holds the closure's 130 files, each with its size and SHA-256, and the committed manifest, nothing else and no link" golden_store_fill
# The house mapping (decision 12): each of its items is a US-GAAP element of the stored taxonomies,
# of the period type its kind says (a year's amount over a duration, a balance at an instant)
mapping_in_taxonomy() {
    local rows kind item want
    rows="$(owner_ch "SELECT kind, replaceOne(concept, 'us-gaap:', '') FROM research.standard_items ORDER BY figure, rank")" || return 1
    [ -n "$rows" ] || { echo "no mapping"; return 1; }
    while IFS=$'\t' read -r kind item; do
        if [ "$kind" = year ]; then want=duration; else want=instant; fi
        [[ "$item" =~ ^[A-Za-z]+$ ]] || { echo "not an item: $item"; return 1; }
        grep -rqsE "name='${item}' [^>]*xbrli:periodType='${want}'" --include='us-gaap-*.xsd' "$work/taxonomies" \
            || { echo "$item ($want) is in no stored US-GAAP taxonomy"; return 1; }
    done <<<"$rows"
}
check "the house mapping's items are US-GAAP elements of the stored taxonomies, of their kind's period type" mapping_in_taxonomy
golden_accs="$(golden_jobs accessions "$golden")"
golden_ciks="$(golden_jobs ciks "$golden")"
golden_lists() {
    [ "$(printf '%s' "$golden_accs" | tr ',' '\n' | grep -c .)" = 34 ] && [ -n "$golden_ciks" ] \
        || { echo "accessions: '$golden_accs', companies: '$golden_ciks'"; return 1; }
}
check "the 34 golden filings and their companies are listed" golden_lists
golden_settled() { # as pipeline_settled, for the golden filings; Arelle loads the real taxonomy
    local open
    for _ in $(seq 1 300); do
        open="$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no in ($golden_accs) and status in ('queued', 'running')")" || return 1
        [ "$open" = 0 ] && return 0
        sleep 2
    done
    echo "jobs still open: $open"
    dc logs --tail 20 pipeline 2>&1
    return 1
}
golden_up() {
    golden_jobs prepare "$golden" "$work/raw" >"$work/golden-jobs.sql" \
        && owner_sql "$(cat "$work/golden-jobs.sql")" >/dev/null \
        && dc up -d --wait pipeline \
        && golden_settled
}
check "the 34 golden filings queued as the ingester would, the worker started; every job ends" golden_up
golden_done() {
    local done
    done="$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no in ($golden_accs) and status = 'done'")" || return 1
    [ "$done" = 34 ] || { owner_sql "select accession_no || ' ' || status || ' ' || coalesce(reason, '') from ingest_ops.job_runs where accession_no in ($golden_accs) and status != 'done'"; return 1; }
}
check "... and all 34 are done" golden_done
golden_facts() { # the stored rows and kept-out records as JSON lines
    mkdir -p "$work/golden" || return 1
    owner_ch "SELECT accession_no, cik, concept, unit, toString(value) AS value, decimals, toString(period_start) AS period_start, toString(period_end) AS period_end, dimensions, fiscal_year, fiscal_period, toString(known_at) AS known_at, form FROM research.facts WHERE accession_no IN ($golden_accs) FORMAT JSONEachRow" \
        >"$work/golden/$1-rows.jsonl" \
        && owner_sql "select json_build_object('accession_no', accession_no, 'rule', rule, 'cik', cik, 'concept', concept, 'unit', unit, 'period_start', period_start::text, 'period_end', period_end::text, 'dimensions', dimensions, 'facts', facts, 'more_values', more_values)::text from pipeline.anomalies where accession_no in ($golden_accs)" \
            >"$work/golden/$1-kept.jsonl"
}
golden_d7() {
    golden_facts first || return 1
    golden_jobs facts "$golden" "$work/golden/first-rows.jsonl" "$work/golden/first-kept.jsonl"
}
check "D7 through the stack: each filing's stored rows and kept-out records are exactly its expected ones, under its acceptance time and form" golden_d7
golden_views() { # the two views at each moment, as JSON lines: $work/golden/<view>/<n>.jsonl
    local n=0 at
    rm -rf "$work/golden/as-of" "$work/golden/flagged" && mkdir -p "$work/golden/as-of" "$work/golden/flagged" || return 1
    while read -r at; do
        owner_ch "SELECT accession_no, cik, concept, unit, toString(value) AS value, decimals, toString(period_start) AS period_start, toString(period_end) AS period_end, dimensions, fiscal_year, fiscal_period FROM research.facts_as_of(as_of = '$at') WHERE cik IN ($golden_ciks) FORMAT JSONEachRow" \
            >"$work/golden/as-of/$n.jsonl" || return 1
        owner_ch "SELECT rule, cik, accession_no, concept, unit, toString(period_start) AS period_start, toString(period_end) AS period_end, dimensions, toString(value) AS value, other_accession_no, toString(other_value) AS other_value, detail FROM research.anomalies_as_of(as_of = '$at') WHERE cik IN ($golden_ciks) FORMAT JSONEachRow" \
            >"$work/golden/flagged/$n.jsonl" || return 1
        n=$((n + 1))
    done < <(golden_jobs moments "$golden")
    [ "$n" -gt 2 ] || { echo "only $n moments"; return 1; }
}
check "the views asked at every filing's acceptance, the millisecond before it, and before and after them all" golden_views
check "D1 on real filings: at every moment, each context's latest version accepted by then, exactly (the restating 10-K/A after its acceptance only; a quarter and the year-to-date ending the same day both); nothing accepted later" \
    golden_jobs as-of "$golden" "$work/golden/as-of"
check "the flagged rules on real filings: at every moment exactly the rows of expected-flagged.csv then in force (a 10-K stating Q4; two counts 1,000,000 times the 10-K's; a negative revenue; assets apart from liabilities and equity)" \
    golden_jobs flagged "$golden" "$work/golden/flagged"
# The company brief on real filings (WP4b.1, research-brief.md): each expected brief written by hand
# from the cases' expected.csv (tests/stack/brief/golden-*.txt), dates as the end of that day in
# New York
check "brief, c13: before the 10-K/A's acceptance, the original's operating income and cash" \
    brief_is golden-c13-before 1959348 2025-08-06
check "brief, c13: from the 10-K/A's acceptance, its restated values, each naming the 10-K/A (Done when)" \
    brief_is golden-c13-after 1959348 2025-08-07
check "brief, c01: The Dow Chemical Company holds only cover-page facts: nothing of Dow Inc. leaks into it" \
    brief_is nothing-known 29915 2026-02-03
check "brief, c01 and c23: Dow Inc.'s own figures; its older year is 2019, the latest before 2025 in the set" \
    brief_is golden-c01-dow 1751788 2026-02-03
check "brief, c11: Revenues before RevenueFromContract... at the same value; the 16-week quarter is no year; form-period beside both figures" \
    brief_is golden-c11 909832 2019-10-10
check "brief, c20: the full years; the negative quarter's flag is not beside them" brief_is golden-c20 1685040 2024-02-22
check "brief, c20: the day before its acceptance, nothing known" brief_is nothing-known 1685040 2024-02-21
check "brief, c33: the day before the 10-Q (accepted 21:14 in New York), the 10-K's balance sheet" \
    brief_is golden-c33-before 1099219 2026-11-04
check "brief, c33: on its acceptance day in New York (02:14 UTC the next day), the 10-Q's balance sheet too" \
    brief_is golden-c33-day 1099219 2026-11-05
check "advisor: brief.sh --tsv gives exactly the values of each golden brief's table, as typed records with their count" \
    brief_tsv_each "1959348 2025-08-06" "1959348 2025-08-07" "29915 2026-02-03" "1751788 2026-02-03" \
    "909832 2019-10-10" "1685040 2024-02-22" "1685040 2024-02-21" "1099219 2026-11-04" "1099219 2026-11-05"
# The screener on the same real filings (its first real run, 2026-12-27, was refused on a 10-K/A's
# line): every golden company read, and c13's figures from the 10-K/A from its acceptance (the
# expected values from golden-c13-before.txt and golden-c13-after.txt, written by hand)
screen_golden() { # the date, then c13's (1959348) expected "operating_income_y0 revenue_y0_source"
    local out="$work/screen-golden-$1" got
    rm -rf "$out"
    screen_ "$out" "asof=$1" >"$out.log" 2>&1 || { tail -5 "$out.log"; return 1; }
    got="$(python3 -I -c 'import csv, sys
for r in csv.DictReader(open(sys.argv[1], newline="")):
    if r["cik"] == "1959348":
        print(r["operating_income_y0"], r["revenue_y0_source"])' "$(ls "$out"/screen-*.csv | head -1)")"
    [ "$got" = "$2" ] || { echo "c13: $got"; return 1; }
}
check "screen on real filings: before the 10-K/A's acceptance, c13's operating income from the 10-K" \
    screen_golden 2025-08-06 "109000000 10-K 0001628280-25-007817"
check "screen on real filings: from it, the 10-K/A's restated one, and no line refused" \
    screen_golden 2025-08-07 "120000000 10-K/A 0001628280-25-038568"
golden_again() { # D2: every golden job processed again; facts, kept-out records and views unchanged
    local before after nothing
    before="$(owner_ch "SELECT count(), sum(cityHash64(*)) FROM research.facts WHERE accession_no IN ($golden_accs)")" || return 1
    owner_sql "update ingest_ops.job_runs set status = 'queued', attempts = 0, reason = null, started_at = null, finished_at = null where accession_no in ($golden_accs)" >/dev/null || return 1
    golden_settled || return 1
    after="$(owner_ch "SELECT count(), sum(cityHash64(*)) FROM research.facts WHERE accession_no IN ($golden_accs)")" || return 1
    [ "$before" = "$after" ] || { echo "facts before: $before, after: $after"; return 1; }
    nothing="$(owner_sql "select count(*) from ingest_ops.job_runs where accession_no in ($golden_accs) and status = 'done' and reason like '%; 0 facts loaded, %'")" || return 1
    [ "$nothing" = 34 ] || { echo "jobs done again without new facts: $nothing of 34"; return 1; }
    golden_facts again || return 1
    golden_jobs facts "$golden" "$work/golden/again-rows.jsonl" "$work/golden/again-kept.jsonl" || return 1
    golden_views && golden_jobs as-of "$golden" "$work/golden/as-of" && golden_jobs flagged "$golden" "$work/golden/flagged"
}
check "D2 on real filings: all 34 processed again load 0 new facts; rows (count and row hash), kept-out records, D1 and the flagged rows unchanged" golden_again
golden_down() { # as pipeline_down: the store emptied, so the restart below leaves the pipeline out
    # The files and the store go whatever the database's cleanup says, which is reported last
    local folder status=0
    dc rm -sf pipeline >/dev/null 2>&1
    owner_sql "delete from ingest_ops.job_runs where accession_no in ($golden_accs);
        delete from ref.filing_files where accession_no in ($golden_accs);
        delete from ref.filing_filers where accession_no in ($golden_accs);
        delete from ref.filings where accession_no in ($golden_accs);
        delete from ref.issuers where name = 'golden case'" >/dev/null || status=1
    while read -r folder; do
        rm -rf "${work:?}/raw/$folder"
        rmdir "$work/raw/${folder%/*}" 2>/dev/null || true # the company's folder, once empty
    done < <(golden_jobs folders "$golden")
    rm -rf "${work:?}/taxonomies/"* "$work/golden" "$work/golden-jobs.sql" "$work/golden-taxonomies" \
        "$work/golden-taxonomies.log"
    [ -z "$(ls -A "$work/taxonomies")" ] || status=1
    return "$status"
}
check "the worker is removed with the golden jobs, their files and the store" golden_down

echo "--- Keycloak: behind Traefik only, admin refused on the sign-in name (C3, C3b, C5, C10)"
kc=keycloak.svc.aether.localhost
via() { # name, path, curl options...: prints the status code; the body goes to $work/kc.body
    local h=$1 p=$2
    shift 2
    curl -sS --max-time 10 --path-as-is --resolve "$h:443:127.0.0.1" --cacert "$work/root.crt" \
        -o "$work/kc.body" -w '%{http_code}' "$@" "https://$h$p"
}
answers() { # code, name, path, curl options...
    local want=$1 got
    shift
    got="$(via "$@")" || return 1
    [ "$got" = "$want" ] || { echo "status $got"; head -c 200 "$work/kc.body"; return 1; }
}
traefik_refuses() { # name, path: Traefik answers itself, so Keycloak never sees the request
    local got
    got="$(via "$@")" || return 1
    case $got in
        404) grep -qx '404 page not found' "$work/kc.body" || { echo "404, not Traefik's"; return 1; } ;;
        400) [ ! -s "$work/kc.body" ] || { echo "400 with a body, not Traefik's"; return 1; } ;;
        *) echo "status $got"; return 1 ;;
    esac
}
issuer_ok() {
    answers 200 "$auth" /realms/aetherspark/.well-known/openid-configuration || return 1
    python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); sys.exit(d["issuer"] != sys.argv[2])' \
        "$work/kc.body" "https://$auth/realms/aetherspark"
}
check "discovery through Traefik names the issuer https://$auth/realms/aetherspark" issuer_ok
check "the realm's keys (JWKS) through Traefik" answers 200 "$auth" /realms/aetherspark/protocol/openid-connect/certs
check "the sign-in page through Traefik" answers 200 "$auth" \
    "/realms/aetherspark/protocol/openid-connect/auth?client_id=account-console&response_type=code&scope=openid&code_challenge=$(printf 'x%.0s' $(seq 1 43))&code_challenge_method=S256&redirect_uri=https://$auth/realms/aetherspark/account/" -L
# Before setup and apply, so only Keycloak's import has seen the realm file: it filled in the place
check "the import created forward-auth with the place filled in (its callback is accepted)" answers 200 "$auth" \
    "/realms/aetherspark/protocol/openid-connect/auth?client_id=forward-auth&response_type=code&scope=openid&code_challenge=$(printf 'x%.0s' $(seq 1 43))&code_challenge_method=S256&redirect_uri=https://whoami.aether.localhost/oauth2/callback"
for p in /admin/ /admin/master/console/ /admin/realms/aetherspark /realms/master/ \
    /realms/master/protocol/openid-connect/token /realms/aetherspark/../master/ '//admin/' \
    '/realms/aetherspark/%2e%2e/%2e%2e/admin/' '/realms/aetherspark/..%2fmaster/' '/%61dmin/' \
    /health/ready /metrics /; do
    check "Traefik refuses $p on $auth" traefik_refuses "$auth" "$p"
done
semicolon() { # Traefik 3.8 refuses it itself (measured 2026-12-01); up to 3.7 it passed Traefik's
    # path rule, and Keycloak's own check refused it. Either refusal holds; anything else fails
    local p='/realms/aetherspark/..;/..;/admin/'
    traefik_refuses "$auth" "$p" >/dev/null && return 0
    answers 400 "$auth" "$p" && grep -q invalidCharacter "$work/kc.body"
}
check "a ..;/ path is refused (by Traefik, or by Keycloak's invalid-character check), never an admin page" semicolon
check "Traefik refuses the sign-in realm on $admin" traefik_refuses "$admin" /realms/aetherspark/
check "the admin console on $admin from the allowed source" answers 200 "$admin" /admin/master/console/
kc_tls() { tls_py auth-front keycloak-tls "$kc" 8443 no "$@"; }
kc_presents() { # within two reload periods: with 3-minute certificates a renewal may have just happened
    for _ in $(seq 1 16); do kc_tls /test/root.crt >/dev/null 2>&1 && return 0; sleep 5; done
    kc_tls /test/root.crt
}
check "Keycloak presents $kc, chained to the root (Traefik's view)" kc_presents
kc_foreign() { # refused for the right reason: the chain, not a renewal race
    local out
    if out="$(kc_tls /test/foreign.crt 2>&1)"; then echo "accepted"; return 1; fi
    printf '%s' "$out" | grep -q CERTIFICATE_VERIFY_FAILED || { printf '%s\n' "$out" | tail -2; return 1; }
}
check "a client trusting a foreign root refuses Keycloak (certificate verify failed)" kc_foreign
kc_listens() { # nothing listens but 8443 on its auth-front address, and loopback (health on 9000,
    # Java's own helpers, Docker's resolver); so no cluster port. The image has no awk: bash reads the
    # kernel's socket tables (state 0A = listening), Python judges them here
    docker exec "$(dc ps -q keycloak)" bash -c '
        cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | while read -r _ local _ state _; do
            if [ "$state" = 0A ]; then echo "$local"; fi
        done' | python3 -I "$work/pg/listeners.py"
}
cat >"$work/pg/listeners.py" <<'EOF'
import sys

want = {"8443 on auth-front", "9000 on loopback"}
seen = set()
for line in sys.stdin.read().split():
    address, port = line.split(":")
    ipv4 = address[-8:]  # an IPv4 or IPv4-mapped address, in the kernel's byte order
    if address[:-8].strip("0") not in ("", "FFFF"):
        sys.exit(f"an IPv6 listener: {line}")
    if ipv4 == "033D1EAC" and port == "20FB":  # 172.30.61.3:8443
        seen.add("8443 on auth-front")
    elif ipv4.endswith("7F"):  # 127.x.x.x
        if port == "2328":
            seen.add("9000 on loopback")
    else:
        sys.exit(f"listening outside loopback: {line} (the any-address is 00000000)")
if seen != want:
    sys.exit(f"missing: {sorted(want - seen)}")
EOF
check "Keycloak listens only on 8443 (its auth-front address) and on loopback: no cluster port" kc_listens
kc_from_db_auth() { # postgres-auth shares db-auth with Keycloak, but Keycloak does not listen there
    local ip
    ip="$(docker inspect -f '{{(index .NetworkSettings.Networks "'"${COMPOSE_PROJECT_NAME}"'_db-auth").IPAddress}}' "$(dc ps -q keycloak)")"
    docker exec "$(dc ps -q postgres-auth)" timeout 5 bash -c "exec 3<>/dev/tcp/$ip/8443"
}
refuse "postgres-auth (db-auth) cannot open Keycloak's port" kc_from_db_auth
kc_secrets_hidden() {
    local id s
    id="$(dc ps -q keycloak)"
    docker exec "$id" bash -c '
        for v in $(sed -n "s/^[a-z-]*=//p" /run/secrets/keycloak.conf); do
            for e in /proc/[0-9]*/environ; do
                if tr "\0" "\n" <"$e" 2>/dev/null | grep -qF -- "$v"; then echo "a value in $e"; exit 1; fi
            done
        done' || return 1
    for s in keycloak-db-password keycloak-bootstrap-admin-password; do
        if docker inspect "$id" | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in inspect"; return 1; fi
        if docker logs "$id" 2>&1 | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in the log"; return 1; fi
    done
}
check "no secret value in Keycloak's process environments, inspect output or log (C5)" kc_secrets_hidden
kc_db_foreign_root() { # Keycloak with a foreign root for its database refuses to start
    dc stop keycloak >/dev/null 2>&1
    local out rc
    # -T and no input: run from a terminal, compose would read it, and under `timeout` (not in the
    # terminal's foreground) the system stops it until the timeout (the desktop run of 2026-11-17)
    out="$(timeout 240 docker compose -f "$repo/deploy/compose/stack/compose.yaml" "${overlay[@]}" run --rm --no-deps -T \
        -v "$work/pg/foreign.crt:/test/foreign.crt:ro" \
        -e "KC_DB_URL=jdbc:postgresql://$pg:5432/keycloak?sslmode=verify-full&sslrootcert=/test/foreign.crt" \
        keycloak 2>&1 </dev/null)"
    rc=$?
    dc up -d --wait --force-recreate keycloak >/dev/null 2>&1
    [ "$rc" -ne 0 ] && [ "$rc" -ne 124 ] && printf '%s' "$out" | grep -qiE 'PKIX|certificat|SSL' \
        || { echo "exit $rc"; printf '%s\n' "$out" | grep -iE 'error|exception' | tail -3; return 1; }
}
check "Keycloak's database client (JDBC, verify-full) refuses postgres-auth under a foreign root" kc_db_foreign_root
check "... and Keycloak is healthy again with the real root" answers 200 "$auth" /realms/aetherspark/.well-known/openid-configuration
admin_source() { # Traefik with another allowed source: the desktop is refused, a forged header too
    AETHERSPARK_ADMIN_SOURCE=192.0.2.1/32 dc up -d --no-deps --force-recreate traefik >/dev/null 2>&1 || return 1
    local code=""
    for _ in $(seq 1 45); do
        code="$(via "$admin" /admin/master/console/ 2>/dev/null)"
        [ "$code" = 403 ] && break
        sleep 2
    done
    [ "$code" = 403 ] || { echo "status $code"; return 1; }
    code="$(via "$admin" /admin/master/console/ -H 'X-Forwarded-For: 192.0.2.1' -H 'X-Real-Ip: 192.0.2.1')"
    [ "$code" = 403 ] || { echo "forged header: status $code"; return 1; }
}
check "the admin route refuses a source outside its allowlist, also with a forged X-Forwarded-For" admin_source
admin_sources() { # a list, as on the Spark (the owner's desktop, then this machine): admitted again
    AETHERSPARK_ADMIN_SOURCE="192.0.2.1/32,172.30.30.1/32" dc up -d --no-deps --force-recreate traefik >/dev/null 2>&1 || return 1
    local code=""
    for _ in $(seq 1 45); do
        code="$(via "$admin" /admin/master/console/ 2>/dev/null)"
        [ "$code" = 200 ] && return 0
        sleep 2
    done
    echo "status $code"
    return 1
}
check "... and a list of sources (the owner's desktop and this machine, as on the Spark) admits this machine" admin_sources
dc up -d --no-deps --force-recreate --wait traefik >/dev/null 2>&1
check "Traefik is back with the stack's allowlist, with all its names" all_names_ready

echo "--- Keycloak's administrators: password and security key, no password-only sign-in (C10, PR 5b)"
( umask 077; python3 -I -c 'import secrets, sys; sys.stdout.write(secrets.token_urlsafe(24))' >"$work/admin-pw" )
kc_admin() { python3 -I "$repo/deploy/keycloak/admin.py" setup "$@"; }
check "setup hardens the master realm and creates an administrator" \
    kc_admin stack-test-admin --password-file "$work/admin-pw"
refuse "setup refuses a second run (it can no longer sign in with a password)" \
    kc_admin other-admin --password-file "$work/admin-pw"
direct_grant_refused() { # even with the first-start administrator's real password
    local code
    code="$(via "$admin" /realms/master/protocol/openid-connect/token \
        --data-urlencode grant_type=password --data-urlencode client_id=admin-cli \
        --data-urlencode username=bootstrap-admin \
        --data-urlencode "password@$AETHERSPARK_SECRETS_DIR/keycloak-bootstrap-admin-password")"
    # OAuth answers unauthorized_client with 400 (RFC 6749, 5.2)
    [ "$code" = 400 ] && grep -q '"unauthorized_client"' "$work/kc.body" \
        || { echo "status $code: $(head -c 120 "$work/kc.body")"; return 1; }
}
check "a password-only sign-in to the master realm is refused (unauthorized_client)" direct_grant_refused
first_login() { # user, password file, what must follow the password: new-password or key
    local user=$1 pw=$2 want=$3 jar="$work/login.jar" page="$work/login.html" form verifier challenge
    rm -f "$jar"
    lc() { curl -sS -L --max-time 15 --resolve "$admin:443:127.0.0.1" --cacert "$work/root.crt" \
        -b "$jar" -c "$jar" -o "$page" "$@"; }
    form_action() { sed -n 's/.*<form[^>]*action="\([^"]*\)".*/\1/p' "$page" | head -1 | sed 's/&amp;/\&/g'; }
    verifier="$(python3 -I -c 'import secrets; print(secrets.token_urlsafe(48))')"
    challenge="$(python3 -I -c 'import base64, hashlib, sys
print(base64.urlsafe_b64encode(hashlib.sha256(sys.argv[1].encode()).digest()).rstrip(b"=").decode())' "$verifier")"
    lc "https://$admin/realms/master/protocol/openid-connect/auth?client_id=security-admin-console&response_type=code&scope=openid&code_challenge=$challenge&code_challenge_method=S256&redirect_uri=https%3A%2F%2F$admin%2Fadmin%2Fmaster%2Fconsole%2F" || return 1
    form="$(form_action)"
    case $form in
        "https://$admin/realms/master/"*) ;;
        *) echo "the login form posts to ${form%%\?*}, not the admin name"; return 1 ;;
    esac
    lc "$form" --data-urlencode "username=$user" --data-urlencode "password@$pw" --data-urlencode credentialId= || return 1
    if [ "$want" = new-password ]; then
        grep -q 'password-new' "$page" || { echo "no new-password page"; return 1; }
        local fresh
        fresh="$(python3 -I -c 'import secrets; print(secrets.token_urlsafe(24))')"
        lc "$(form_action)" --data-urlencode "password-new=$fresh" --data-urlencode "password-confirm=$fresh" || return 1
    fi
    grep -q 'id="kc-page-title">[[:space:]]*Passkey Registration' "$page" && grep -q registerWebAuthn "$page" \
        || { echo "no security-key registration: $(grep -o 'id="kc-page-title">[^<]*' "$page")"; return 1; }
}
check "the first sign-in posts to the admin name, asks a new password, then a security key" \
    first_login stack-test-admin "$work/admin-pw" new-password
kc_db() { # what the master realm holds, read from Keycloak's database (not through Keycloak)
    pg_is "$1" keycloak keycloak "$pg_tls" "$2"
}
master="(select id from realm where name = 'master')"
check "database: brute-force detection on" kc_db true \
    "select value from realm_attribute where realm_id = $master and name = 'bruteForceProtected'"
check "database: the realm's address is the admin name" kc_db "https://$admin" \
    "select value from realm_attribute where realm_id = $master and name = 'frontendUrl'"
check "database: the master realm signs in with the flow browser-security-key" kc_db browser-security-key \
    "select f.alias from realm r join authentication_flow f on f.id = r.browser_flow where r.name = 'master'"
# Requirement codes: 0 required, 2 alternative
check "database: that flow is the cookie, or the form: password, then the security key, both required" kc_db \
    "auth-cookie:2 subflow:2 auth-username-password-form:0 webauthn-authenticator:0" \
    "select string_agg(coalesce(e.authenticator, 'subflow') || ':' || e.requirement, ' ' order by f.alias, e.priority)
       from authentication_execution e join authentication_flow f on f.id = e.flow_id
      where f.realm_id = $master and f.alias in ('browser-security-key', 'browser-security-key forms')"
check "database: no master client allows a password-only sign-in" kc_db 0 \
    "select count(*) from client where realm_id = $master and direct_access_grants_enabled"
check "database: login and admin events recorded" kc_db t \
    "select events_enabled and admin_events_enabled from realm where name = 'master'"
# Break-glass, as the runbook does it, with a throw-away password handed over by variable name
breakglass() {
    local pw
    pw="$(python3 -I -c 'import secrets; print(secrets.token_urlsafe(24))')"
    ( umask 077; printf '%s' "$pw" >"$work/breakglass-pw" )
    BREAK_GLASS_PW="$pw" AETHERSPARK_BREAK_GLASS_PASSWORD_ENV=BREAK_GLASS_PW \
        bash "$repo/deploy/keycloak/break-glass.sh" breakglass-test "${overlay[@]}" >"$work/breakglass.log" 2>&1 \
        || { tail -5 "$work/breakglass.log"; return 1; }
}
check "break-glass creates a temporary administrator with Keycloak stopped, and Keycloak returns" breakglass
check "... whose first sign-in also demands a security key" first_login breakglass-test "$work/breakglass-pw" key

echo "--- The aetherspark realm as code; its users: password and a second factor (C10, PR 6a)"
check "apply after setup changes nothing and reports the realm as the repository says" \
    python3 -I "$repo/deploy/keycloak/admin.py" apply
# The config service account, as `apply` uses it: what it may and may not reach
cat >"$work/config_probe.py" <<'EOF'
import sys
sys.path.insert(0, sys.argv[1] + "/deploy/keycloak")
import admin as kc
a = kc.admin_route()
if not kc.sign_in_config(a):
    sys.exit("the config account cannot sign in")
master = {p: a.call("GET", f"/admin/realms/master/{p}")[0] for p in ("users", "clients", "roles")}
changed = a.call("PUT", "/admin/realms/master", {"bruteForceProtected": False})[0]
if set(master.values()) != {403} or changed != 403:
    sys.exit(f"master reachable: {master}, update {changed}")
if a.call("GET", "/admin/realms/aetherspark/users")[0] != 200:
    sys.exit("the aetherspark realm's users are out of reach")
# A user created plainly (as in the console) still has to set up an app code
created = a.call("POST", "/admin/realms/aetherspark/users", {"username": "plain-user", "enabled": True})
actions = kc.find_user(a, "aetherspark", "plain-user")[0].get("requiredActions")
if created[0] != 201 or actions != ["CONFIGURE_TOTP"]:
    sys.exit(f"a plain user: HTTP {created[0]}, required actions {actions}")
# Email and names are optional (AetherSpark sends no email)
profile = a.need("GET", "/admin/realms/aetherspark/users/profile")
required = [x["name"] for x in profile["attributes"] if x["name"] in ("email", "firstName", "lastName") and "required" in x]
if required:
    sys.exit(f"still required in the user profile: {required}")
EOF
check "the config account administers the aetherspark realm only (master: 403 on users, clients, roles, settings); email and names optional" \
    python3 -I "$work/config_probe.py" "$repo"
# Keycloak 26.8.2's built-in scope kc-admin-api holds a mapper that adds the Admin API's audience;
# since 26.8.2 the Admin API refuses a token without it (CVE-2026-19688). Keycloak gives it to its
# own admin clients (admin-cli, the console), setup to the config account. Exchange O-047 point 8: no
# other service-account client may get it, in either realm, as a default or optional scope or through
# such a mapper of its own, and it is no realm default scope (every new client would get it).
# The first check proves the scope and its mapper exist, so that the others' results mean something.
admin_aud="exists (select 1 from protocol_mapper m where m.client_scope_id = s.id
                    and m.protocol_mapper_name = 'oidc-admin-api-audience-mapper')"
check "database: both realms hold the built-in scope kc-admin-api with the Admin API audience mapper" kc_db \
    "aetherspark master" \
    "select string_agg(r.name, ' ' order by r.name) from client_scope s join realm r on r.id = s.realm_id
      where s.name = 'kc-admin-api' and $admin_aud"
check "database: of the service accounts, only master's aetherspark-config gets the Admin API audience (O-047)" kc_db \
    "master/aetherspark-config" \
    "select string_agg(distinct r.name || '/' || c.client_id, ' ') from client c join realm r on r.id = c.realm_id
      where c.service_accounts_enabled
        and (exists (select 1 from client_scope_client l join client_scope s on s.id = l.scope_id
                      where l.client_id = c.id and (s.name = 'kc-admin-api' or $admin_aud))
             or exists (select 1 from protocol_mapper m
                         where m.client_id = c.id and m.protocol_mapper_name = 'oidc-admin-api-audience-mapper'))"
check "database: kc-admin-api is no realm's default scope" kc_db 0 \
    "select count(*) from default_client_scope d join client_scope s on s.id = d.scope_id
      where s.name = 'kc-admin-api' or $admin_aud"
check "database: both realms accept only external security keys (cross-platform), never Windows Hello" kc_db \
    "cross-platform cross-platform" \
    "select string_agg(a.value, ' ' order by r.name) from realm_attribute a join realm r on r.id = a.realm_id
      where a.name = 'webAuthnPolicyAuthenticatorAttachment' and r.name in ('aetherspark', 'master')"
mkdir -p "$work/user" "$work/keyuser" && chmod 700 "$work/user" "$work/keyuser"
for u in user keyuser; do
    ( umask 077; python3 -I -c 'import secrets, sys; sys.stdout.write(secrets.token_urlsafe(24))' >"$work/$u/password" )
done
check "user add creates a user with a temporary password and an app code to set up" \
    python3 -I "$repo/deploy/keycloak/admin.py" user add stack-test-user --password-file "$work/user/password"
oidc() { python3 -I "$repo/tests/stack/oidc_flow.py" "$@" "$work/root.crt"; }
check "first sign-in through Traefik: PKCE, app code set up, new password, tokens, refresh, userinfo, logout" \
    oidc "$work/user" stack-test-user
check "a later sign-in asks for the app code (a fresh browser remembers nothing)" oidc "$work/user" stack-test-user
key_user_first() { # the client cannot touch a key: it must stop at the registration page
    local out
    out="$(oidc "$work/keyuser" stack-test-key-user 2>&1)"
    printf '%s' "$out" | grep -q 'unexpected page' && grep -q registerWebAuthn "$work/keyuser/unexpected.html" \
        || { printf '%s\n' "$out" | tail -2; return 1; }
}
check "user add --key: the first sign-in demands a security key instead" \
    python3 -I "$repo/deploy/keycloak/admin.py" user add stack-test-key-user --key --password-file "$work/keyuser/password"
check "... and stops at the security-key registration (no way around it)" key_user_first
aether="(select id from realm where name = 'aetherspark')"
check "database: the aetherspark realm signs in with the flow browser-2fa" kc_db browser-2fa \
    "select f.alias from realm r join authentication_flow f on f.id = r.browser_flow where r.name = 'aetherspark'"
check "database: users may not delete their own second factor; no profile questions" kc_db "f f" \
    "select string_agg(case when enabled then 't' else 'f' end, ' ' order by alias) from required_action_provider
      where realm_id = $aether and alias in ('delete_credential', 'VERIFY_PROFILE')"
check "database: every new user must set up an app code (default action)" kc_db t \
    "select default_action from required_action_provider where realm_id = $aether and alias = 'CONFIGURE_TOTP'"

echo "--- Gate G3: the test page behind forward-auth (C8), the back channel (C10), PR 6b"
page_flow() {
    python3 -I "$repo/tests/stack/oidc_flow.py" "$work/user" stack-test-user "$work/root.crt" --page "https://$name/"
}
check "the page: sign-in through forward-auth (PKCE, app code), the user shown, a forged header ignored, sign-out" page_flow
fa_secrets_hidden() {
    local id s
    id="$(dc ps -q forward-auth)"
    docker exec "$id" sh -c '
        for s in /run/secrets/*; do
            for e in /proc/[0-9]*/environ; do
                if tr "\0" "\n" <"$e" 2>/dev/null | grep -qF -f "$s"; then echo "$s in $e"; exit 1; fi
            done
        done' || return 1
    for s in forward-auth-client-secret forward-auth-cookie-secret; do
        if docker inspect "$id" | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in inspect"; return 1; fi
        if docker logs "$id" 2>&1 | grep -qF -f "$AETHERSPARK_SECRETS_DIR/$s"; then echo "$s in the log"; return 1; fi
    done
    if docker logs "$id" 2>&1 | grep -q 'code='; then echo "an authorization code in the log"; return 1; fi
}
check "no secret in forward-auth's process environments, inspect output or log; no authorization code in its log (C5)" fa_secrets_hidden

echo "--- E13: the alerts page, ntfy (cutover.md, stage 2, decision 9; PR 4a)"
# This machine reaches Traefik from ingress's gateway, 172.30.30.1: the Spark host's address for
# the health check's route (the default), and the NAS's stand-in once Traefik is given it below.
# A token is tk_ and the secret's first 29 characters (ntfy/start.sh)
nas_tok="tk_$(head -c 29 "$AETHERSPARK_SECRETS_DIR/ntfy-nas-token")"
health_tok="tk_$(head -c 29 "$AETHERSPARK_SECRETS_DIR/ntfy-health-token")"
post() { # topic, token, message: prints the status code (the body to $work/kc.body)
    via "$alerts" "/$1" -X POST -H "Authorization: Bearer $2" -d "$3"
}
check "the health check's post from the Spark host is accepted" answers 200 "$alerts" /spark -X POST \
    -H "Authorization: Bearer $health_tok" -d 'stack test: the health check'
nas_elsewhere() { # the NAS's own token, from an address that is not the NAS's: no route, Traefik's 404
    traefik_refuses "$alerts" /nas -X POST -H "Authorization: Bearer $nas_tok" -d 'stack test: from elsewhere'
}
check "the NAS's post from another address (another Home device) is refused: Traefik has no route for it" nas_elsewhere
check "... and with a forged X-Forwarded-For naming the NAS's address too" traefik_refuses "$alerts" /nas -X POST \
    -H "Authorization: Bearer $nas_tok" -H 'X-Forwarded-For: 192.0.2.1' -H 'X-Real-Ip: 192.0.2.1' -d x
nas_here() { # Traefik given this machine as the NAS's address: the NAS's post is accepted
    AETHERSPARK_NAS_SOURCE=172.30.30.1/32 dc up -d --no-deps --force-recreate traefik >/dev/null 2>&1 || return 1
    # Every name's certificate first, not only ntfy's: the sign-in check below goes through
    # Keycloak's, which a new Traefik may not serve yet (TLS "unrecognized name", CI 2026-12-23)
    all_names_ready || return 1
    local code=""
    for _ in $(seq 1 45); do
        code="$(post nas "$nas_tok" 'stack test: the NAS' 2>/dev/null)"
        [ "$code" = 200 ] && return 0
        sleep 2
    done
    echo "status $code"
    return 1
}
check "the NAS's post from the NAS's address is accepted (this machine as its stand-in)" nas_here
check "... also as PUT" answers 200 "$alerts" /nas -X PUT -H "Authorization: Bearer $nas_tok" -d 'stack test: PUT'
check "the NAS's token on the health check's topic is refused (ntfy)" answers 403 "$alerts" /spark -X POST \
    -H "Authorization: Bearer $nas_tok" -d x
check "the health check's token on the NAS's topic is refused (ntfy)" answers 403 "$alerts" /nas -X POST \
    -H "Authorization: Bearer $health_tok" -d x
check "a post without a token is refused (ntfy)" answers 403 "$alerts" /nas -X POST -d x
check "a post with an unknown token is refused (ntfy)" answers 401 "$alerts" /nas -X POST \
    -H 'Authorization: Bearer tk_aaaaaaaaaaaaaaaaaaaaaaaaaaaaa' -d x
check "a post to another topic finds no route (Traefik)" traefik_refuses "$alerts" /other -X POST \
    -H "Authorization: Bearer $nas_tok" -d x
check "a post to a topic's other paths finds no route (Traefik)" traefik_refuses "$alerts" /nas/publish -X POST \
    -H "Authorization: Bearer $nas_tok" -d x
read_through_publish() { # a sender's address reading: only the read route, which wants a sign-in
    local code
    code="$(via "$alerts" '/nas/json?poll=1&since=all' -H "Authorization: Bearer $nas_tok")" || return 1
    case $code in 302 | 401) ;; *) echo "status $code"; return 1 ;; esac
    if grep -q 'stack test' "$work/kc.body"; then echo "a message in the answer"; return 1; fi
}
check "a read from a sender's address, with its token, gets the sign-in, no message" read_through_publish
alerts_flow() {
    python3 -I "$repo/tests/stack/oidc_flow.py" "$work/user" stack-test-user "$work/root.crt" \
        --alerts "https://$alerts/spark/json?poll=1&since=all" 'stack test: the health check'
}
check "the alerts page: sign-in through ntfy-auth, the health check's message there, no post as a reader, sign-out" alerts_flow
ntfy_settings() { # what the server runs with, asked inside its container
    local id cfg
    id="$(dc ps -q ntfy)"
    cfg="$(docker exec "$id" wget -q -O - --no-check-certificate https://127.0.0.1:8443/v1/config)" || return 1
    for want in '"enable_signup":false' '"enable_login":false' '"enable_reservations":false' \
        '"enable_web_push":false' '"enable_emails":false' '"enable_calls":false'; do
        grep -qF "$want" <<<"$cfg" || { echo "not in its web config: $want"; return 1; }
    done
    docker exec "$id" grep -qx 'cache-duration: "168h"' /tmp/server.yml || { echo "messages not kept 168 h"; return 1; }
    docker exec "$id" grep -qx 'auth-default-access: deny-all' /tmp/server.yml || { echo "default access not deny-all"; return 1; }
    if docker exec "$id" grep -qE '^(upstream-base-url|attachment-cache-dir|smtp-|web-push-|firebase-)' /tmp/server.yml; then
        echo "a relay, attachments, mail or push is configured"; return 1
    fi
}
check "ntfy: sign-up, sign-in, reservations, mail and push off; no relay, no attachments; deny-all by default; 7 days kept" ntfy_settings
ntfy_secrets_hidden() { # neither token, in either form, in inspect output, a log or a process environment
    local id s v c
    id="$(dc ps -q ntfy)"
    for s in ntfy-nas-token ntfy-health-token; do
        v="$(head -c 29 "$AETHERSPARK_SECRETS_DIR/$s")"
        for c in ntfy traefik ntfy-auth; do
            if docker inspect "$(dc ps -q "$c")" | grep -qF "$v"; then echo "$s in $c's inspect"; return 1; fi
            if docker logs "$(dc ps -q "$c")" 2>&1 | grep -qF "$v"; then echo "$s in $c's log"; return 1; fi
        done
        if docker exec "$id" sh -c 'for e in /proc/[0-9]*/environ; do tr "\0" "\n" <"$e"; done' 2>/dev/null \
            | grep -qF "$v"; then echo "$s in a process environment"; return 1; fi
    done
    [ "$(docker exec "$id" stat -c %a /tmp/server.yml)" = 600 ] || { echo "server.yml is not 0600"; return 1; }
}
check "no token in ntfy's, Traefik's or ntfy-auth's inspect output or log, nor in ntfy's process environments; its configuration 0600 in memory" ntfy_secrets_hidden
ntfy_kept() { # the messages survive a restart of the server (its cache volume)
    dc restart ntfy >/dev/null 2>&1 || return 1
    for _ in $(seq 1 30); do
        [ "$(docker inspect -f '{{.State.Health.Status}}' "$(dc ps -q ntfy)" 2>/dev/null)" = healthy ] && break
        sleep 2
    done
    docker exec "$(dc ps -q ntfy)" wget -q -O - --no-check-certificate \
        'https://127.0.0.1:8443/nas/json?poll=1&since=all' | grep -q 'stack test: the NAS'
}
check "the messages survive a restart of ntfy" ntfy_kept
dc up -d --no-deps --force-recreate --wait traefik >/dev/null 2>&1
check "Traefik is back with the stack's sender addresses, with all its names" all_names_ready
check "... and the NAS's route admits this machine no more" traefik_refuses "$alerts" /nas -X POST \
    -H "Authorization: Bearer $nas_tok" -d x
# The health check itself (deploy/host/health_check.py; cutover.md, stage 2, decision 10; PR 4b), as
# the Spark's timer runs it but against this stack: Traefik's published port stands in for its
# fixed address on ingress, the same source address either way (the ingress gateway)
health() { # command: the health check with this stack's settings and a state folder of its own
    AETHERSPARK_PLACE=localhost AETHERSPARK_HEALTH_TRAEFIK=127.0.0.1:443 \
        AETHERSPARK_HEALTH_STATE="$work/health" python3 -I "$repo/deploy/host/health_check.py" "$@"
}
services_listed() { # up.sh's list: this project and its running services, ntfy and Traefik among them
    python3 -I -c 'import json, sys
d = json.load(open(sys.argv[1]))
ok = d["project"] == sys.argv[2] and {"ntfy", "traefik", "step-ca"} <= set(d["services"])
sys.exit(0 if ok else f"listed: {d}")' "$(dirname "$AETHERSPARK_SECRETS_DIR")/stack-services.json" "$COMPOSE_PROJECT_NAME"
}
check "up.sh lists the services it left running, for the health check" services_listed
health_test() { # its test message, through Traefik by name, trusting the CA's root it reads itself
    local out
    out="$(health test 2>&1)" || { printf '%s\n' "$out"; return 1; }
    docker exec "$(dc ps -q ntfy)" wget -q -O - --no-check-certificate \
        'https://127.0.0.1:8443/spark/json?poll=1&since=all' | grep -q 'A test message from the health check' \
        || { echo "not on the page"; return 1; }
}
check "the health check's test message reaches the alerts page (its route, its token, the CA's root)" health_test
health_round() { # one round: it ends well, posts what it found, and finds every listed service up
    local out
    out="$(health run 2>&1)" || { printf '%s\n' "$out"; return 1; }
    if grep -q 'waiting' <<<"$out"; then printf '%s\n' "$out"; return 1; fi
    grep -qE '^health: [0-9]+ problems open' <<<"$out" || { printf '%s\n' "$out"; return 1; }
    # A service seen down once waits a round before it counts: none may be waiting either
    python3 -I -c 'import json, sys
s = json.load(open(sys.argv[1]))
bad = [k for k in [*s.get("pending", {}), *s.get("open", {})] if k.startswith("container:")]
sys.exit(f"seen down: {bad}" if bad else 0)' "$work/health/state.json"
}
check "a round of the health check posts what it finds and finds every listed service up" health_round
nas_token_terminal() { # printed on a terminal only: nothing into a pipe, the token on a terminal
    local piped printed rc=0
    piped="$(health nas-token 2>/dev/null)" || rc=$?
    [ "$rc" -eq 2 ] && [ -z "$piped" ] || { echo "into a pipe: exit $rc"; return 1; }
    printed="$(script -qec "env AETHERSPARK_SECRETS_DIR='$AETHERSPARK_SECRETS_DIR' python3 -I '$repo/deploy/host/health_check.py' nas-token" /dev/null | tr -d '\r')"
    [ "$printed" = "$nas_tok" ] || { echo "on a terminal it printed something else (not shown)"; return 1; }
}
check "the NAS's token is printed on a terminal only, in ntfy's form" nas_token_terminal
# The back channel, as a service on auth-edge sees it; a test client with a service account first
cat >"$work/service_client.py" <<'EOF'
import secrets, sys
sys.path.insert(0, sys.argv[1] + "/deploy/keycloak")
import admin as kc
a = kc.admin_route()
kc.sign_in_config(a)
secret = secrets.token_urlsafe(32)
# Its tokens name it as their audience: Keycloak 26 lets a client introspect only tokens issued for
# it ("not in the token audience" otherwise, measured 2026-11-09), as an API checks its own tokens
status, _ = a.call("POST", "/admin/realms/aetherspark/clients", {
    "clientId": "stack-test-service", "enabled": True, "publicClient": False,
    "serviceAccountsEnabled": True, "standardFlowEnabled": False, "directAccessGrantsEnabled": False,
    "fullScopeAllowed": False, "secret": secret,
    "protocolMappers": [{"name": "audience", "protocol": "openid-connect",
                         "protocolMapper": "oidc-audience-mapper",
                         "config": {"included.client.audience": "stack-test-service",
                                    "access.token.claim": "true", "id.token.claim": "false",
                                    "introspection.token.claim": "true"}}]})
if status != 201:
    sys.exit(f"test client: HTTP {status}")
with open(sys.argv[2], "w") as f:
    f.write(secret)
EOF
( umask 077; python3 -I "$work/service_client.py" "$repo" "$work/pg/service-secret" ) \
    && chmod 0644 "$work/pg/service-secret"
cat >"$work/pg/backchannel.py" <<'EOF'
import json, socket, ssl, sys, urllib.parse
from http.client import HTTPSConnection
NAME = "auth-backchannel.aether.localhost"
mode, address = sys.argv[1], sys.argv[2]  # address: the name (auth-edge) or Traefik's edge address
ctx = ssl.create_default_context(cafile="/test/root.crt")
class C(HTTPSConnection):
    def connect(self):
        self.sock = ctx.wrap_socket(socket.create_connection((address, 9443), timeout=10), server_hostname=NAME)
def call(path, form=None):
    c = C(NAME, 9443, context=ctx)
    body = urllib.parse.urlencode(form).encode() if form else None
    headers = {"Host": f"{NAME}:9443"}
    if form:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    c.request("POST" if form else "GET", path, body=body, headers=headers)
    r = c.getresponse()
    return r.status, r.read().decode()
base = "/realms/aetherspark/protocol/openid-connect"
if mode == "refused":
    status, _ = call("/realms/aetherspark/.well-known/openid-configuration")
    sys.exit(0 if status == 403 else f"from outside auth-edge: HTTP {status}, not 403")
status, body = call("/realms/aetherspark/.well-known/openid-configuration")
if status != 200 or json.loads(body)["issuer"] != "https://auth.aether.localhost/realms/aetherspark":
    sys.exit(f"discovery: HTTP {status}")
if call(f"{base}/certs")[0] != 200:
    sys.exit("keys (JWKS)")
for path in ("/admin/", "/admin/master/console/", "/realms/master/.well-known/openid-configuration",
             "/realms/aetherspark/account/", "/realms/aetherspark/login-actions/authenticate", "/"):
    if call(path)[0] != 404:
        sys.exit(f"{path} is not refused")
secret = open("/test/service-secret").read().strip()
status, body = call(f"{base}/token", {"grant_type": "client_credentials", "client_id": "stack-test-service", "client_secret": secret})
if status != 200:
    sys.exit(f"client credentials: HTTP {status}")
token = json.loads(body)["access_token"]
status, body = call(f"{base}/token/introspect", {"token": token, "client_id": "stack-test-service", "client_secret": secret})
if status != 200 or not json.loads(body).get("active"):
    sys.exit(f"introspection: HTTP {status}")
print("discovery, keys, client credentials and introspection; admin, master, account and / refused")
EOF
chmod 0644 "$work/pg/backchannel.py"
on_net() { # network, then the command in the egress tests' Python image, with $work/pg at /test
    local net=$1
    shift
    docker run --rm --network "${COMPOSE_PROJECT_NAME}_$net" --read-only --cap-drop ALL \
        --user "$AETHERSPARK_UID:$AETHERSPARK_GID" -v "$work/pg:/test:ro" "$py_image" "$@"
}
check "the back channel (auth-edge): discovery with the public issuer, keys, client credentials, introspection; admin, master, account refused" \
    on_net auth-edge python3 -I /test/backchannel.py works auth-backchannel.aether.localhost
check "the back channel refuses a caller on edge (another network than auth-edge)" \
    on_net edge python3 -I /test/backchannel.py refused 172.30.63.2

echo "--- O-060: Ostium.ServiceAccounts 0.8.0 against our Keycloak (the early check, tests/dotnet/AetherSpark.ServiceAccounts.Check)"
# The check program, built with no network from a folder of the locked Ostium packages: the
# owner's local folder feed on the desktop (docs/runbooks/ostium-packages.md, step 4), in CI the
# folder the ostium-packages job made. The restore is in locked mode, so every package must have
# the committed lock file's hash. The SDK is the ingester's build image; the check runs in the
# ingester's image (ASP.NET Core 10.0.16, as the agent host will), on auth-edge like a service.
sa_feed="${AETHERSPARK_OSTIUM_FEED:-$HOME/.aetherspark/packages}"
sa_project=tests/dotnet/AetherSpark.ServiceAccounts.Check
cat >"$work/sa_feed.py" <<'EOF'
import shutil, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1] + "/deploy/packages")
import local_feed as lf
source, target = Path(sys.argv[2]), Path(sys.argv[3])
target.mkdir()
for item in lf.locked_ostium(Path(sys.argv[1])):
    found = source / item.file_name
    if not found.is_file():
        sys.exit(f"{item.file_name} is not in {source} (just ostium-feed local-sync)")
    if lf.sha512(found) != item.content_hash:
        sys.exit(f"{item.file_name} in {source} differs from the lock file's hash")
    shutil.copyfile(found, target / item.file_name)
    if lf.sha512(target / item.file_name) != item.content_hash:
        sys.exit(f"{item.file_name}: the copy differs from the lock file's hash")
EOF
sa_build() {
    local sdk src="$work/sa-src"
    sdk="$(sed -n 's/^FROM \(mcr\.microsoft\.com\/dotnet\/sdk:[^ ]*@sha256:[0-9a-f]*\) AS build$/\1/p' "$repo/src/dotnet/AetherSpark.Ingester/Dockerfile")"
    [ -n "$sdk" ] || { echo "no pinned SDK image in the ingester's Dockerfile"; return 1; }
    ls "$sa_feed"/ostium.serviceaccounts.*.nupkg >/dev/null 2>&1 \
        || { echo "no Ostium.ServiceAccounts package in $sa_feed (just ostium-feed local-sync)"; return 1; }
    rm -rf "$src" "$work/sa-out" "$work/sa-feed"
    mkdir -p "$src/tests/dotnet" "$work/sa-out" || return 1
    # Only the packages the lock files name, each with its hash, into a fresh folder: nothing else
    # in the given folder (older versions, or a file the lock files do not cover) reaches the build
    python3 -I "$work/sa_feed.py" "$repo" "$sa_feed" "$work/sa-feed" || return 1
    cp "$repo/global.json" "$repo/.editorconfig" "$repo/Directory.Build.props" "$repo/Directory.Packages.props" "$src/" || return 1
    cp -r "$repo/$sa_project" "$src/tests/dotnet/" && rm -rf "$src/$sa_project/bin" "$src/$sa_project/obj" || return 1
    printf '%s\n' '<?xml version="1.0" encoding="utf-8"?>' '<configuration>' '  <packageSources>' '    <clear />' \
        '    <add key="ostium-folder" value="/feed" />' '  </packageSources>' '</configuration>' >"$src/nuget.config"
    chmod -R a+rwX "$src" "$work/sa-out"
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges:true \
        --user "$AETHERSPARK_UID:$AETHERSPARK_GID" --tmpfs /tmp:exec -e HOME=/tmp -e NUGET_PACKAGES=/tmp/nuget \
        -e DOTNET_CLI_TELEMETRY_OPTOUT=1 -e DOTNET_NOLOGO=1 -e DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE=1 \
        -e NUGET_CERT_REVOCATION_MODE=offline -v "$src:/src" -v "$work/sa-feed:/feed:ro" -v "$work/sa-out:/out" -w /src \
        "$sdk" dotnet publish "$sa_project" -c Release -o /out -p:RestoreLockedMode=true --disable-build-servers \
        || return 1
    [ -f "$work/sa-out/AetherSpark.ServiceAccounts.Check.dll" ] || { echo "no program after the publish"; return 1; }
}
check "the check builds with no network, its Ostium packages from the folder, each with the lock file's hash" sa_build
# Two test clients and two test audiences, as the block's README sets them up: a confidential
# client per agent with service accounts only and full scope off; a client scope per resource
# server with an audience mapper, assigned as optional only. agent2 has a's audience only.
cat >"$work/service_accounts.py" <<'EOF'
import json, os, secrets, sys
sys.path.insert(0, sys.argv[1] + "/deploy/keycloak")
import admin as kc
out = sys.argv[2]
a = kc.admin_route()
kc.sign_in_config(a)
R = "/admin/realms/aetherspark"
def post(path, body):
    status, _ = a.call("POST", R + path, body)
    if status != 201:
        sys.exit(f"{path}: HTTP {status}")
for s in ("a", "b"):
    post("/client-scopes", {
        "name": f"stack-test-audience-{s}", "protocol": "openid-connect",
        "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "false"},
        "protocolMappers": [{"name": "audience", "protocol": "openid-connect",
                             "protocolMapper": "oidc-audience-mapper",
                             "config": {"included.custom.audience": f"stack-test-{s}",
                                        "access.token.claim": "true", "id.token.claim": "false",
                                        "introspection.token.claim": "true"}}]})
_, found = a.call("GET", R + "/client-scopes")
scope = {s: next(x["id"] for x in found if x["name"] == f"stack-test-audience-{s}") for s in ("a", "b")}
secret = {}
for n, assigned in (("1", ("a", "b")), ("2", ("a",))):
    secret[n] = secrets.token_urlsafe(32)
    post("/clients", {
        "clientId": f"stack-test-agent-{n}", "enabled": True, "publicClient": False,
        "clientAuthenticatorType": "client-secret", "secret": secret[n],
        "serviceAccountsEnabled": True, "standardFlowEnabled": False, "implicitFlowEnabled": False,
        "directAccessGrantsEnabled": False, "fullScopeAllowed": False,
        "attributes": {"oauth2.device.authorization.grant.enabled": "false",
                       "oidc.ciba.grant.enabled": "false", "access.token.lifespan": "300"}})
    _, found = a.call("GET", R + f"/clients?clientId=stack-test-agent-{n}")
    for s in assigned:
        status, _ = a.call("PUT", R + f"/clients/{found[0]['id']}/optional-client-scopes/{scope[s]}")
        if status != 204:
            sys.exit(f"optional scope {s} for agent {n}: HTTP {status}")
endpoint = "https://auth-backchannel.aether.localhost:9443/realms/aetherspark/protocol/openid-connect/token"
names = ("TokenAcquired", "TokenRenewed", "TokenFailed", "IdentityProviderUnreachable")
instruments = ("TokenRequests", "CacheHits", "CacheMisses", "RenewalFailures", "TokenRequestDuration")
def write(mode, token_endpoint, secrets_, retry=None):
    accounts = {
        "TokenEndpoint": token_endpoint, "TrustedRootPath": "/test/root.crt",
        "Clients": {f"agent{n}": {"ClientId": f"stack-test-agent-{n}", "Authentication": "ClientSecret"} for n in ("1", "2")},
        "ResourceServers": {"a": {"Scope": "stack-test-audience-a", "Resource": "https://a.stack-test.aether.localhost/mcp"},
                            "b": {"Scope": "stack-test-audience-b", "Resource": "https://b.stack-test.aether.localhost:8443/api"}},
        "Events": {e: {"Name": f"aetherspark.check.{e.lower()}", "Id": 7001 + i} for i, e in enumerate(names)},
        "Metrics": {m: f"aetherspark.check.{m.lower()}" for m in instruments}}
    if retry:
        accounts["Retry"] = retry
    with open(os.path.join(out, f"{mode}.json"), "w") as f:
        json.dump({"ServiceAccounts": accounts, "Check": {"Audiences": {"a": "stack-test-a", "b": "stack-test-b"}}}, f)
    os.mkdir(os.path.join(out, f"secrets-{mode}"))
    for n, value in secrets_.items():
        with open(os.path.join(out, f"secrets-{mode}", f"ServiceAccounts__Clients__agent{n}__ClientSecret"), "w") as f:
            f.write(value)
quick = {"Attempts": 2, "AttemptTimeoutSeconds": 5, "FirstBackoffSeconds": 1}
write("works", endpoint, secret)
write("wrong-secret", endpoint, {"1": secrets.token_urlsafe(32), "2": secret["2"]})
write("unreachable", endpoint.replace(":9443/", ":9444/"), secret, quick)  # no entrypoint there
write("paused", endpoint, secret, quick)
EOF
sa_setup() {
    rm -rf "$work/pg/sa" && mkdir "$work/pg/sa" || return 1
    ( umask 077; python3 -I "$work/service_accounts.py" "$repo" "$work/pg/sa" ) || return 1
    chmod -R a+rX "$work/pg/sa"
}
check "two test clients and two test audiences (client scopes, optional only), as the block's README sets them up" sa_setup
sa_secrets() { local f; for f in "$work"/pg/sa/secrets-*/*; do [ -f "$f" ] && { cat "$f"; echo; }; done; }
sa_leaks() { # text: a client secret, or anything shaped like a JWT, in it (never shown)
    if printf '%s' "$1" | grep -qF -f <(sa_secrets); then echo "a client secret in the output (not shown)"; return 0; fi
    if printf '%s' "$1" | grep -qE 'eyJ[A-Za-z0-9_-]{20,}\.'; then echo "a token in the output (not shown)"; return 0; fi
    return 1
}
sa_docker() { # docker run options...: the check's container, then its mode follows
    docker run --network "${COMPOSE_PROJECT_NAME}_auth-edge" --read-only --tmpfs /tmp --cap-drop ALL \
        --security-opt no-new-privileges:true --user "$AETHERSPARK_UID:$AETHERSPARK_GID" \
        -v "$work/sa-out:/check:ro" -v "$work/pg:/test:ro" --entrypoint dotnet "$@"
}
sa_run() { # mode: the check's lines; it fails on a failed check, or on a secret in its output
    local out rc=0
    out="$(sa_docker --rm aetherspark/ingester:local /check/AetherSpark.ServiceAccounts.Check.dll "$1" /test/sa 2>&1)" || rc=$?
    sa_leaks "$out" && return 1
    printf '%s\n' "$out" | tee "$work/sa-lines-$1.txt"
    return "$rc"
}
check "the block: tokens with one audience each, the cache, renewal, a refused scope, requests outside a Resource refused, no secret or token in a Trace log" \
    sa_run works
check "the block: a wrong client secret is refused once, not retried" sa_run wrong-secret
check "the block: a token endpoint nothing listens on is unreachable, retried within the bound" sa_run unreachable
# Keycloak paused, not stopped: a stopped Keycloak's name is unknown to Docker's resolver, which
# then asks upstream from Traefik's network, and the egress rules drop that (E14). Paused, it keeps
# its name and address and answers nothing, as a hung identity provider would.
sa_paused() { # the old token until it expires while Keycloak answers nothing; Keycloak again afterwards
    local sig="$work/sa-signal" id out rc
    rm -rf "$sig" && mkdir "$sig" && chmod 0777 "$sig" || return 1
    id="$(sa_docker -d -v "$sig:/signal" aetherspark/ingester:local /check/AetherSpark.ServiceAccounts.Check.dll paused /test/sa /signal)" \
        || return 1
    for _ in $(seq 1 60); do [ -f "$sig/ready" ] && break; sleep 1; done
    [ -f "$sig/ready" ] && dc pause keycloak >/dev/null 2>&1
    touch "$sig/paused"
    rc="$(timeout 120 docker wait "$id")" || rc=124
    out="$(docker logs "$id" 2>&1)"
    docker rm -f "$id" >/dev/null 2>&1
    dc unpause keycloak >/dev/null 2>&1
    sa_leaks "$out" && return 1
    printf '%s\n' "$out" | tee "$work/sa-lines-paused.txt"
    [ "$rc" = 0 ]
}
check "the block with Keycloak paused: the old token until it expires, then no token and Timeout, within the bound" sa_paused
check "... and Keycloak answers again" answers 200 "$auth" /realms/aetherspark/.well-known/openid-configuration
# The check's own lines, for the report in O-060 (checked for the secrets above; no token is printed)
for m in works wrong-secret unreachable paused; do
    [ -f "$work/sa-lines-$m.txt" ] && sed "s/^/      $m: /" "$work/sa-lines-$m.txt"
done

echo "--- C11: name constraints, per client (a test CA made with the real templates)"
c11="$work/c11"
mkdir -p "$c11" && chmod 0777 "$c11"
ca_py 'open(sys.argv[2] + "/root.tpl", "w").write(ca.ca_template("localhost", 1, True))
open(sys.argv[2] + "/int.tpl", "w").write(ca.ca_template("localhost", 0, False))' "$c11"
docker run --rm --network none -v "$c11:/c11" --entrypoint sh "$(step_image)" -c '
    set -e; cd /c11
    step certificate create "C11 root" root.crt root.key --template root.tpl --no-password --insecure
    step certificate create "C11 intermediate" int.crt int.key --template int.tpl \
        --ca root.crt --ca-key root.key --no-password --insecure
    for n in evil.example ok.aether.localhost; do
        step certificate create $n $n.crt $n.key --profile leaf --ca int.crt --ca-key int.key \
            --no-password --insecure --not-after 1h
        cat $n.crt int.crt > $n.chain
    done
    chmod 0644 ./*' >/dev/null 2>&1
# Without both chains every "refuses" below would pass on nothing
if [ -s "$c11/ok.aether.localhost.chain" ] && [ -s "$c11/evil.example.chain" ]; then
    pass "the C11 test CA is made with the real templates"
else
    fail "the C11 test CA is made with the real templates"
    exit 1
fi
c11_go() {
    docker run --rm --network none -v "$c11:/c11:ro" --entrypoint step "$(step_image)" \
        certificate verify "/c11/$1.chain" --roots /c11/root.crt
}
check "Go (step CLI; Traefik's library) accepts ok.aether.localhost" c11_go ok.aether.localhost
refuse "Go (step CLI; Traefik's library) refuses evil.example from the constrained intermediate" c11_go evil.example
c11_openssl() { openssl verify -CAfile "$c11/root.crt" -untrusted "$c11/int.crt" "$c11/$1.crt"; }
check "OpenSSL accepts ok.aether.localhost" c11_openssl ok.aether.localhost
refuse "OpenSSL refuses evil.example (outside the permitted subtree)" c11_openssl evil.example
c11_curl() { # serve the name's chain, then connect with curl trusting only the test root
    openssl s_server -quiet -accept 127.0.0.1:18443 -cert "$c11/$1.crt" -key "$c11/$1.key" \
        -cert_chain "$c11/int.crt" -www >/dev/null 2>&1 &
    local pid=$! rc
    sleep 1
    curl -sS --max-time 5 --resolve "$1:18443:127.0.0.1" --cacert "$c11/root.crt" "https://$1:18443/" >/dev/null
    rc=$?
    kill "$pid" 2>/dev/null
    wait "$pid" 2>/dev/null
    return "$rc"
}
check "curl accepts a server for ok.aether.localhost" c11_curl ok.aether.localhost
refuse "curl refuses a server for evil.example" c11_curl evil.example

echo "--- C9a: normal renewal (3-minute certificates)"
pg_first="$(pg_serial)"
tr_first="$(served_serial)"
kc_serial() {
    on_pki 'step certificate inspect /tls/keycloak/tls.crt --format json' \
        | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["serial_number"])'
}
kc_first="$(kc_serial)"
fingerprint() { on_pki "step certificate fingerprint /tls/$1/tls.crt" 2>/dev/null; }
fa_first="$(fingerprint forward-auth)"
wa_first="$(fingerprint whoami)"
nt_first="$(fingerprint ntfy)"
na_first="$(fingerprint ntfy-auth)"
errors=0 pg_errors=0 kc_errors=0
for _ in $(seq 1 30); do # 150 s: the renewers renew before 120 s, Traefik every minute
    [ "$(host_curl "https://$name/stack-test/" 2>/dev/null)" = OK ] || errors=$((errors + 1))
    pgc keycloak keycloak "$pg_tls" "select 1" >/dev/null 2>&1 || pg_errors=$((pg_errors + 1))
    [ "$(via "$auth" /realms/aetherspark/.well-known/openid-configuration 2>/dev/null)" = 200 ] \
        || kc_errors=$((kc_errors + 1))
    sleep 3
done
check "no failed connection to Traefik while its certificate was renewed" [ "$errors" -eq 0 ]
check "no failed connection to postgres-auth while its certificate was renewed" [ "$pg_errors" -eq 0 ]
check "no failed request to Keycloak through Traefik while its certificate was renewed" [ "$kc_errors" -eq 0 ]
pg_renewed() { [ "$pg_first" != "$(pg_serial)" ]; }
check "postgres-auth's renewer renewed its certificate (new serial)" pg_renewed
check "postgres-auth serves the renewed certificate after its reload" pg_reloaded
kc_renewed() { [ "$kc_first" != "$(kc_serial)" ]; }
check "Keycloak's renewer renewed its certificate (new serial)" kc_renewed
kc_reloaded() { # within two reload periods
    for _ in $(seq 1 16); do kc_tls - >/dev/null 2>&1 && return 0; sleep 5; done
    kc_tls -
}
check "Keycloak serves the renewed certificate after its reload" kc_reloaded
watched() { # service, port: renewed, and served after cert-watch's restart (two periods at most)
    local service=$1 port=$2 first=$3
    [ -n "$first" ] && [ "$first" != "$(fingerprint "$service")" ] || { echo "not renewed"; return 1; }
    for _ in $(seq 1 12); do
        tls_py edge "$service-tls" "$service.svc.aether.localhost" "$port" no /test/root.crt >/dev/null 2>&1 && return 0
        sleep 5
    done
    tls_py edge "$service-tls" "$service.svc.aether.localhost" "$port" no /test/root.crt
}
check "forward-auth was renewed and serves the new certificate (cert-watch restarted it)" watched forward-auth 4443 "$fa_first"
check "the test page was renewed and serves the new certificate (cert-watch restarted it)" watched whoami 8443 "$wa_first"
check "the alerts page was renewed and serves the new certificate (cert-watch restarted it)" watched ntfy 8443 "$nt_first"
check "its sign-in helper was renewed and serves the new certificate (cert-watch restarted it)" watched ntfy-auth 4443 "$na_first"
tr_renewed() { [ "$tr_first" != "$(served_serial)" ]; }
check "Traefik renewed its certificate (new serial)" tr_renewed
check "the renewer is healthy" renewer_healthy
# The overnight case: stopped past the renewal point (75 % of the lifetime), not yet expired. A
# fresh certificate first, so that the stop's length is known.
dc stop postgres-auth-renewer >/dev/null 2>&1
on_pki 'rm -f /tls/postgres-auth/tls.crt' >/dev/null 2>&1
dc run --rm cert-bootstrap >/dev/null 2>&1
dc stop >/dev/null 2>&1
overdue() { on_pki 'step certificate needs-renewal /tls/postgres-auth/tls.crt --expires-in 75%'; }
# Until the renewal point has passed, then at once: a fixed wait missed the 45-second window between
# the renewal point and expiry when the stop took long (desktop, 2026-11-10)
for _ in $(seq 1 40); do overdue >/dev/null 2>&1 && break; sleep 5; done
check "after the stop the certificate is past its renewal point" overdue
check "... and not expired" pg_valid
pg_first="$(pg_serial)"
check "just up after the stop reaches healthy" up
check "the certificate was renewed before the stack reported healthy (just up's bootstrap, past the renewal point)" pg_renewed
check "keycloak's data survived the restart (the probe table is there)" pg_is 1 keycloak keycloak \
    "$pg_tls" "select count(*) from pg_tables where tablename = 'stack_test_probe'"

echo "--- C9b: recovery after expiry"
dc stop >/dev/null 2>&1
sleep 190
refuse "after the stop the old certificate no longer verifies (expired)" pg_valid
# A rotated database password applies at the next start (postgres-auth sets it every start)
python3 -I "$repo/deploy/secret-store/secret_store.py" rotate keycloak-db-password >/dev/null
rebootstrapped() { up && grep -q 'cert-bootstrap: postgres-auth issued' "$work/up.log"; }
check "just up re-bootstraps the expired certificate and reaches healthy" rebootstrapped
check "the new certificate verifies" pg_valid
check "keycloak signs in with its rotated password" pg_is keycloak keycloak keycloak "$pg_tls" "select current_user"
check "... and Keycloak itself, through its regenerated configuration file" answers 200 "$auth" \
    /realms/aetherspark/.well-known/openid-configuration
# A short-lived intermediate, as if the 60-day warning had been missed
AETHERSPARK_CA_INTERMEDIATE_LIFETIME=1m ca renew-intermediate >/dev/null
sleep 70
refuse "ca status fails once the intermediate has expired" ca status
on_pki 'rm -f /tls/postgres-auth/tls.crt' >/dev/null 2>&1
refuse "with the intermediate expired, issuance fails visibly" dc run --rm cert-bootstrap
check "ca renew-intermediate (the runbook) signs a new one from the sealed root" ca renew-intermediate
check "just up then issues and reaches healthy" up
# The renewers had been failing while the intermediate was expired; one still running during the
# bootstrap could write a certificate for its old key over the new pair (#147)
keys_match() {
    on_pki 'for d in /tls/*/; do [ -f "$d/tls.crt" ] || continue
        [ "$(step certificate key "$d/tls.crt")" = "$(step crypto key public "$d/tls.key")" ] \
            || { echo "certificate and key differ: $d"; exit 1; }; done'
}
check "... and every certificate matches its key (the renewers were stopped for the bootstrap)" keys_match
year() { ca status | grep -q 'valid for 36[45] more days'; }
check "ca status reports the new intermediate (about a year)" year

echo "--- WP3.4: the backup job (backup-job.md, tests B1-B5, B7)"
# The target's stand-in: with the host rules, tests/stack/layer3.sh runs it outside Docker's bridges
# at the test NAS address and gives its login in a file; otherwise a container on `backup`, with a
# login made here. An "owner" key creates the repository, as the home infrastructure did on the NAS.
bk() { bash "$repo/deploy/backup/backup.sh" "$@" "${overlay[@]}"; }
# The job's containers mount the staging folder, which must exist (Docker may not create it); the
# test's own restic calls make it as backup.sh does, and backup.sh's next run removes it
bk_staging="$(dirname "$AETHERSPARK_SECRETS_DIR")/backup"
export AETHERSPARK_BACKUP_DIR="$bk_staging"
# Every snapshot here also holds the data stores, as on the Spark, where backup.sh forces it
# (cutover.md, stage 2, decision 8; PR 3a). The desktop's real repository keeps its four paths. The
# taxonomy store was emptied after the golden cases: a stand-in manifest stands for its anchor
export AETHERSPARK_BACKUP_DATA=1
printf '%064d  https/example.org/stand-in.xsd\n' 0 >"$AETHERSPARK_TAXONOMY_DIR/MANIFEST.sha256"
t_stage() { mkdir -p "$bk_staging/sealed" "$bk_staging/feed" "$AETHERSPARK_PACKAGE_FEED" && chmod 0700 "$bk_staging"; }
# The local folder feed (WP3.5) with one package in it; the snapshot must carry it
feed_pkg=ostium.stack-test.0.0.1.nupkg
mkdir -p "$AETHERSPARK_PACKAGE_FEED"
printf 'a stand-in package\n' >"$AETHERSPARK_PACKAGE_FEED/$feed_pkg"
restic_t() { t_stage && dc --profile backup run --rm --no-deps -T backup "$@"; }
standin_dir="$work/standin"
mkdir -p "$standin_dir/data" "$standin_dir/login" "$work/owner"
if [ -n "${AETHERSPARK_BACKUP_STANDIN:-}" ]; then
    standin_address=$AETHERSPARK_BACKUP_STANDIN
    { read -r bk_name; read -r bk_password; } <"$AETHERSPARK_STANDIN_LOGIN_FILE"
else
    standin_address=backup-standin:8000
    bk_name=stack-test
    bk_password="$(python3 -I -c 'import secrets; print(secrets.token_urlsafe(24))')"
    dc --profile standin build backup-standin >/dev/null 2>&1
    printf '%s\n' "$bk_password" | docker run --rm -i --network none --entrypoint bcrypt-login aetherspark/rest-server:local "$bk_name" \
        >"$standin_dir/login/.htpasswd"
    chmod 0644 "$standin_dir/login/.htpasswd"
    export AETHERSPARK_STANDIN_DIR="$standin_dir"
    dc --profile standin up -d backup-standin >/dev/null 2>&1
fi
python3 -I -c 'import secrets; print(secrets.token_urlsafe(32))' >"$work/owner/pw"
chmod 0644 "$work/owner/pw"
# Never `grep -q` at the end of a pipeline here (pipefail: an early exit reads as "not found")
no_login_yet() { bk run --if-due 2>&1 | grep 'skipped: no backup login' >/dev/null; }
check "B: just up before the login is entered warns and skips the backup" no_login_yet
enter_login() {
    enter backup-login-name "$bk_name" && enter backup-login-password "$bk_password" \
        && enter backup-address "$standin_address" && enter backup-repository-path "$bk_name/stack" \
        && python3 -I "$repo/deploy/secret-store/secret_store.py" unseal >/dev/null
}
check "B: the login is entered (four entered secrets) and unsealed" enter_login
owner_restic() { # restic with the owner's key (a file here; the owner types it on the NAS's)
    t_stage && dc --profile backup run --rm --no-deps -T -e RESTIC_PASSWORD_FILE=/owner/pw -v "$work/owner:/owner:ro" backup "$@"
}
owner_setup() {
    owner_restic init >/dev/null && owner_restic key add --new-password-file /run/secrets/backup-key-password >/dev/null
}
check "B: the owner creates the repository and adds AetherSpark's key (as key-add does)" owner_setup
writers() { dc ps --status running --services 2>/dev/null | grep -xE 'pipeline|ingester' | sort | tr '\n' ' '; }
writers_before="$(writers)"
rm -f "$work/backup-last-ok" "$work/backup-target-cert-end"
bk_out="$(bk run 2>&1)" && bk_rc=0 || bk_rc=$?
check "B: just backup makes a snapshot" [ "$bk_rc" -eq 0 ]
[ "$bk_rc" -eq 0 ] || printf '%s\n' "$bk_out" | tail -15 | sed 's/^/      /'
# For the Spark's health check (cutover.md, stage 2, decision 10): next to the day marker, the time
# of the last good snapshot, which only a successful run writes
ok_recent() { # file: a time written within the last 10 minutes, in the job's form
    python3 -I -c 'import datetime as dt, sys
t = dt.datetime.strptime(open(sys.argv[1]).read().strip(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
sys.exit(0 if dt.timedelta(0) <= dt.datetime.now(dt.timezone.utc) - t < dt.timedelta(minutes=10) else 1)' "$1"
}
check "B: ... and writes the time of the last good snapshot, for the health check" ok_recent "$work/backup-last-ok"
check "B: ... and, without TLS, no end date of a target's certificate" [ ! -e "$work/backup-target-cert-end" ]
snap="$(restic_t snapshots --json --host aetherspark-desktop --tag aetherspark-stack --latest 1 2>/dev/null \
    | python3 -I -c 'import json, sys; s = json.load(sys.stdin); print(s[-1]["id"] if s else "")')"
b1() { # exactly the seven paths; no TLS volume, no unsealed secret, no age key; the sealed files only
    restic_t ls --json "$snap" | python3 -I -c 'import json, sys
items = [json.loads(l) for l in sys.stdin if l.strip()]
paths = sorted(i["path"] for i in items if "node" in (i.get("struct_type"), i.get("message_type")) and "path" in i)
tops = {p.split("/")[2] for p in paths if p.startswith("/backup/") and p.count("/") >= 2}
bad = [p for p in paths if "-tls" in p or "/run/secrets" in p or p.endswith(".key")]
sealed = [p for p in paths if p.startswith("/backup/sealed/") and not p.endswith(".age")]
dump = "/backup/keycloak/keycloak.dump" in paths
ca = any(p.startswith("/backup/ca/certs/root_ca.crt") for p in paths)
feed = "/backup/feed/" + sys.argv[1] in paths
# The data stores (backup-job.md, the snapshot contents), with the files the restore reads
data = [f for f in ("/backup/postgres-data/research.dump", "/backup/postgres-data/checks.tsv",
        "/backup/clickhouse/backup/.backup", "/backup/clickhouse/checks.tsv", "/backup/taxonomies/MANIFEST.sha256")
        if f not in paths]
parts = any(p.startswith("/backup/clickhouse/backup/data/research/") for p in paths)
want = {"ca", "keycloak", "sealed", "feed", "postgres-data", "clickhouse", "taxonomies"}
ok = tops == want and not bad and not sealed and dump and ca and feed and not data and parts
print(sorted(tops), bad[:3], sealed[:3], dump, ca, feed, data, parts) if not ok else None
sys.exit(0 if ok else 1)' "$feed_pkg"
}
check "B1: the snapshot holds exactly ca, keycloak (the dump), sealed (*.age only), feed (its package) and the data stores" b1
snap_file() { restic_t dump "$snap" "$1"; }
# The reader sees every row: each table's count in the snapshot's checks is the migration owner's
# (row security binds neither here; no table has any, and the job refuses one that has). Wolverine's
# own tables are left out of this comparison only: the ingester, started again after the dumps,
# records its node there at once
pg_counts_live() {
    owner_sql "SELECT n.nspname || '.' || c.relname || ' ' || (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p') AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\_%'
            AND c.relname NOT LIKE 'wolverine\_%' ORDER BY 1"
}
b1_pg() {
    local snapped live
    snapped="$(snap_file /backup/postgres-data/checks.tsv | awk -F '\t' '$2 == "table" && $1 !~ /^ingest_ops\.wolverine_/ { print $1 " " $3 }' | LC_ALL=C sort)" || return 1
    live="$(pg_counts_live | LC_ALL=C sort)" || return 1
    [ -n "$snapped" ] && [ "$snapped" = "$live" ] || { diff <(printf '%s\n' "$snapped") <(printf '%s\n' "$live") | head -5; return 1; }
    snap_file /backup/postgres-data/checks.tsv | grep -qxP 'row-security\ttables\t0\t' || { echo "row security is not 0"; return 1; }
}
check "B1: the data Postgres's checks count every table's rows as its migration owner sees them" b1_pg
b1_rights() { # the rights in the snapshot name the roles and grant nothing to PUBLIC (an entry "=...")
    local rights
    rights="$(snap_file /backup/postgres-data/checks.tsv | awk -F '\t' '$2 == "rights"')" || return 1
    grep -qP '^relation ingest_ops\.job_runs\trights\t0\t.*pipeline=r' <<<"$rights" || { echo "no pipeline right on job_runs"; return 1; }
    grep -qP '^default data_owner ref r\trights\t0\t.*ingester=arwd' <<<"$rights" || { echo "no default right for the ingester"; return 1; }
    ! grep -qP '(\t|,)=[A-Za-z*]*/' <<<"$rights" || { echo "a right for PUBLIC"; return 1; }
}
check "B1: ... and the rights as they stand: the pipeline's and the ingester's, none for PUBLIC" b1_rights
b1_ch() {
    local snapped live
    snapped="$(snap_file /backup/clickhouse/checks.tsv | awk -F '\t' '{ print $1 " " $3 }' | LC_ALL=C sort)" || return 1
    live="$(owner_ch "SELECT database || '.' || name || ' ' || toString(total_rows) FROM system.tables WHERE database IN ('research', 'meta') AND engine LIKE '%MergeTree' ORDER BY 1" | LC_ALL=C sort)" || return 1
    [ -n "$snapped" ] && [ "$snapped" = "$live" ] || { diff <(printf '%s\n' "$snapped") <(printf '%s\n' "$live") | head -5; return 1; }
}
check "B1: ClickHouse's checks count every table's rows as its server does" b1_ch
b1_manifest() { cmp -s <(snap_file /backup/taxonomies/MANIFEST.sha256) "$AETHERSPARK_TAXONOMY_DIR/MANIFEST.sha256"; }
check "B1: the taxonomy store's manifest, as it is" b1_manifest
ch_volume_empty() { t_stage && dc --profile backup run --rm --no-deps -T --entrypoint sh backup-files -c '[ -z "$(ls -A /clickhouse-backup)" ]'; }
check "B1: ClickHouse's backup volume is empty again" ch_volume_empty
check "B1: the writers run as before the job (now: ${writers_before:-none})" [ "$(writers)" = "$writers_before" ]
check "B1: no list of stopped writers is left" [ ! -e "$(dirname "$AETHERSPARK_SECRETS_DIR")/backup-stopped" ]
check "B1: the job names the staging folder's peak" grep -q 'the staging folder held [0-9]* MB at its peak' <<<"$bk_out"
reader_only_local() { # backup_reader signs in on the socket only, and writes nothing there
    local c
    c="$(dc ps -q postgres-data)"
    docker exec -i "$c" sh -c '
        umask 077
        { printf "*:*:research:backup_reader:"; cat /run/secrets/postgres-data-backup-password; printf "\n"; } >/tmp/probe.pgpass
        trap "rm -f /tmp/probe.pgpass" EXIT
        export PGPASSFILE=/tmp/probe.pgpass
        psql -h "$(hostname -i | cut -d" " -f1)" -U backup_reader -d research -X -q -c "SELECT 1" 2>&1 \
            | grep -qE "pg_hba.conf rejects connection|no pg_hba.conf entry" || { echo "a network sign-in was not refused"; exit 1; }
        psql -h /var/run/postgresql -U backup_reader -d research -X -q -v ON_ERROR_STOP=1 \
            -c "UPDATE ref.issuers SET name = name WHERE false" 2>&1 | grep -q "permission denied" || { echo "the reader could write"; exit 1; }'
}
check "B1: the backup reader signs in only on the socket and writes nothing" reader_only_local
# B-P1 (prices.md, decision 2; ADR-0013 note of 2026-12-30): the licensed prices never enter a
# snapshot. The price section's rows are still in the store here
bp1_rows_live() { [ "$(owner_ch "SELECT count() FROM prices.daily")" -gt 0 ]; }
check "B-P1: the price store holds rows while the snapshot is taken" bp1_rows_live
bp1_no_prices() { # each list read whole first: a failed read fails, and no early exit hides a match
    local checks paths
    checks="$(snap_file /backup/clickhouse/checks.tsv)" && [ -n "$checks" ] || { echo "the snapshot's checks not read"; return 1; }
    paths="$(restic_t ls "$snap")" && [ -n "$paths" ] || { echo "the snapshot's paths not read"; return 1; }
    if grep -q '^prices\.' <<<"$checks"; then echo "a price table in the checks"; return 1; fi
    if grep -qE '/clickhouse/backup/.*prices|/prices(/|$)' <<<"$paths"; then echo "a price path in the snapshot"; return 1; fi
}
check "B-P1: the snapshot holds no price table and no price file" bp1_no_prices
bp1_dump_clean() { # the data Postgres's dump as plain SQL: the batches' rows, never a planted value
    local sql
    sql="$(snap_file /backup/postgres-data/research.dump | docker exec -i "$(dc ps -q postgres-data)" pg_restore -f -)" || return 1
    grep -qF 'price_ops' <<<"$sql" || { echo "no price_ops in the dump"; return 1; }
    ! grep -qF "$sentinel" <<<"$sql" || { echo "the planted value is in the dump"; return 1; }
}
check "B-P1: the data Postgres's dump holds the price batches' codes, never a planted value" bp1_dump_clean

echo "--- prices purge (prices.md, decision 3): the store, the folder, a copy a restore set aside, the reports"
purge_() { AETHERSPARK_LOG_DIR="$work/logs" AETHERSPARK_REPORTS_DIR="$work/reports" bash "$repo/deploy/compose/stack/prices.sh" "$@" "${overlay[@]}"; }
mkdir -p "$work/reports"
printf 'a made-up report\n' >"$work/reports/valuation-stack-test.html"
printf 'a made-up report\n' >"$work/reports/screen-stack-test.html"
docker volume create "${COMPOSE_PROJECT_NAME}_clickhouse-data-before-restore" >/dev/null
purge_unconfirmed() { # without --yes, on a folder that is not one of policy.json's: nothing deleted
    local out code=0
    out="$(setsid -w bash -c 'AETHERSPARK_LOG_DIR="$1" AETHERSPARK_REPORTS_DIR="$2" bash "$3" purge </dev/null' _ \
        "$work/logs" "$work/reports" "$repo/deploy/compose/stack/prices.sh" 2>&1)" || code=$?
    [ "$code" = 1 ] && grep -qF 'is not a price folder of deploy/compose/policy.json: nothing deleted' <<<"$out" \
        && [ "$(owner_ch "SELECT count() FROM prices.daily")" -gt 0 ] || { echo "exit $code: $out"; return 1; }
}
check "the purge deletes nothing on a folder that is not a price folder, unless told it is the test's (--yes)" purge_unconfirmed
refuse "just prices takes fetch or purge only" bash "$repo/deploy/compose/stack/prices.sh" drop
purge_all() {
    local out
    out="$(purge_ purge --yes 2>&1)" || { echo "$out" | tail -12; return 1; }
    grep -qF 'prices: purged; keep this record' <<<"$out" || { echo "$out" | tail -12; return 1; }
    grep -qF '1 deleted' <<<"$out" || { echo "no report counted: $out"; return 1; }
    ! grep -qF "$sentinel" <<<"$out" || { echo "the record quotes a planted value"; return 1; }
}
check "the purge, confirmed, ends with a dated record and names no value" purge_all
purged() {
    [ "$(owner_ch "SELECT count() FROM system.tables WHERE database = 'prices'")" = "$price_objects" ] || { echo "the price store was not created again"; return 1; }
    [ "$(owner_ch "SELECT count() FROM prices.daily") $(owner_ch "SELECT count() FROM prices.securities") $(owner_ch "SELECT count() FROM prices.actions")" = "0 0 0" ] || { echo "rows left"; return 1; }
    [ -z "$(find "$AETHERSPARK_PRICES_DIR" -mindepth 1)" ] || { echo "the price folder is not empty: $(find "$AETHERSPARK_PRICES_DIR" -mindepth 1 | head -5 | tr '\n' ' ')"; return 1; }
    ls "$work"/logs/check-consistency-*.log >/dev/null 2>&1 || { echo "the earlier owner logs are gone"; return 1; }
    ! docker volume inspect "${COMPOSE_PROJECT_NAME}_clickhouse-data-before-restore" >/dev/null 2>&1 || { echo "the set-aside volume is still there"; return 1; }
    [ ! -e "$work/reports/valuation-stack-test.html" ] && [ -e "$work/reports/screen-stack-test.html" ] || { echo "the reports"; return 1; }
    ls "$work"/logs/prices-purge-*.log >/dev/null 2>&1 || { echo "no record in $work/logs"; return 1; }
}
check "... the price store is empty again, the folder empty, the set-aside copy and the report with prices gone, other reports kept" purged
fetch_full() { # the store is empty after the purge, so the command asks for the full history
    local out batch
    out="$(fetch_ 2>&1)" || { tail -8 <<<"$out"; return 1; }
    grep -F -- '- the price store holds no prices: the full history' <<<"$out" >/dev/null || { tail -8 <<<"$out"; return 1; }
    grep -F 'queued, full history: tickers 2 rows' <<<"$out" >/dev/null || { tail -8 <<<"$out"; return 1; }
    batch="$(grep -oE 'batch [0-9]{8}T[0-9]{6}Z-[0-9a-f]{8} queued' <<<"$out" | cut -d' ' -f2)"
    [ -n "$batch" ] || { echo "no batch"; return 1; }
    printf '%s\n' "$batch" >"$work/price-full-batch"
}
check "after the purge, the next fetch starts over with the full history (decision 3)" fetch_full
# The worker was removed after the golden cases, so it is started for this batch alone and removed
# again: B8's snapshot must not hold a queued price batch, which B6's restore would bring back for
# the worker that just up starts then (its files are still in the price folder)
full_loaded() {
    local batch status=0
    batch="$(cat "$work/price-full-batch")" || return 1
    dc up -d --wait pipeline >/dev/null 2>&1 || { echo "the worker did not start"; status=1; }
    [ "$status" = 1 ] || price_batch_ends "$batch" "loaded tickers 1 actions 1 stocks 7 other 1" || status=1
    [ "$status" = 1 ] || [ "$(owner_ch "SELECT count() FROM prices.daily")" = 7 ] || { echo "the store holds other rows"; status=1; }
    dc rm -sf pipeline >/dev/null 2>&1
    return "$status"
}
check "... the worker loads it into the empty store (and is removed again)" full_loaded
check "... and no writer runs that did not before (now: $(writers))" [ "$(writers)" = "$writers_before" ]
docker rm -f "$price_stub_name" >/dev/null 2>&1
b2() { # the job's settings name files only; no secret value in its rendered Compose or its output.
    # The login's name, the address and the path are not secret (the name is part of this project's)
    local config f
    config="$(dc --profile backup config --format json)"
    for f in "$AETHERSPARK_SECRETS_DIR"/*; do
        case $(basename "$f") in backup-login-name | backup-address | backup-repository-path) continue ;; esac
        if grep -F -f "$f" <<<"$config$bk_out" >/dev/null; then echo "a value of $(basename "$f") is visible"; return 1; fi
    done
}
check "B2: no secret value in the job's configuration or output" b2
b3_forget() { ! restic_t forget "$snap" >/dev/null 2>&1; }
check "B3: the job's login cannot forget a snapshot (append-only)" b3_forget
still_there() { restic_t snapshots --json "$snap" | grep "$snap" >/dev/null; }
check "B3: ... and the snapshot is still there" still_there
if [ -n "${AETHERSPARK_BACKUP_STANDIN:-}" ]; then
    check "B3: an HTTP DELETE of the snapshot is refused (403), from the host" bk prove-append-only
else
    printf 'SKIP  B3: the HTTP DELETE runs from the host, which reaches the stand-in only in CI (layer 3)\n'
fi
count_snaps() { restic_t snapshots --json --host aetherspark-desktop --tag aetherspark-stack | python3 -I -c 'import json, sys; print(len(json.load(sys.stdin)))'; }
n_before="$(count_snaps)"
bk run --if-due >/dev/null 2>&1
check "B4: a second run the same day (just up's) makes no snapshot" [ "$(count_snaps)" = "$n_before" ]
rm -f "$AETHERSPARK_BACKUP_MARKER"
# With the host rules, the stand-in is a process the wrapper controls (AETHERSPARK_STANDIN_CTL)
standin() { if [ -n "${AETHERSPARK_STANDIN_CTL:-}" ]; then "$AETHERSPARK_STANDIN_CTL" "$1"; else dc --profile standin "$1" backup-standin >/dev/null 2>&1; fi; }
standin stop
unreachable() { bk run --if-due 2>&1 | grep 'skipped: the backup target does not answer' >/dev/null; }
check "B4: with the target unreachable, just up's run warns and goes on" unreachable
standin start
check "B5: step-ca is healthy after the jobs" [ "$(docker inspect -f '{{.State.Health.Status}}' "$(dc ps -q step-ca)")" = healthy ]
check "B5: no staging folder is left" [ ! -e "$(dirname "$AETHERSPARK_SECRETS_DIR")/backup" ]
dc stop postgres-auth >/dev/null 2>&1
dump_fails() { ! bk run >/dev/null 2>&1 && [ ! -e "$(dirname "$AETHERSPARK_SECRETS_DIR")/backup" ]; }
check "B5: a failed job (the dump) leaves no staging folder" dump_fails
check "B5: ... and step-ca running" [ "$(docker inspect -f '{{.State.Health.Status}}' "$(dc ps -q step-ca)")" = healthy ]
# A new container, as up.sh starts one: the B tests unsealed again since postgres-auth was created,
# and Docker Desktop keeps a secret file as it was at creation (the desktop run of 2026-11-17)
check "B5: postgres-auth is back after the failed job" dc up -d --wait --force-recreate postgres-auth
# A job killed while the writers were stopped and its BACKUP sat in ClickHouse's volume (PR 3a): the
# next run starts them first, as the same container, and empties the volume, else its BACKUP of the
# same name would fail
killed_job() {
    local id stopped
    stopped="$(dirname "$AETHERSPARK_SECRETS_DIR")/backup-stopped"
    id="$(dc ps -q --status running ingester)"
    dc stop ingester >/dev/null && printf '%s\n' "$id" >"$stopped" || return 1
    t_stage && dc --profile backup run --rm --no-deps -T --entrypoint sh backup-files \
        -c 'mkdir -p /clickhouse-backup/snapshot && echo left >/clickhouse-backup/snapshot/.backup' || return 1
    rm -f "$AETHERSPARK_BACKUP_MARKER"
    bk run >"$work/killed-job.log" 2>&1 || { tail -5 "$work/killed-job.log"; return 1; }
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$id")" = healthy ] || { echo "the ingester is not back"; return 1; }
    [ ! -e "$stopped" ] || { echo "the list of stopped writers is left"; return 1; }
}
if [ -n "$(dc ps -q --status running ingester)" ]; then
    check "B5: after a job killed with the writers stopped, the next run starts them first and makes its snapshot" killed_job
    check "B5: ... and leaves ClickHouse's backup volume empty" ch_volume_empty
else
    printf 'SKIP  B5: the killed job needs a running ingester\n'
fi
if [ -n "$layer3" ]; then
    b7() { # the job's network reaches the target and nothing else; the drop is logged
        local mark out
        mark="$(klog_mark)"
        out="$(docker run --rm --network "${COMPOSE_PROJECT_NAME}_backup" --read-only --cap-drop ALL "$curl_image_b7" \
            sh -c "curl -s -m 5 -o /dev/null -w '%{http_code}' http://$standin_address/ || true; echo; curl -s -m 5 -k -o /dev/null https://1.1.1.1/ && echo out || echo none")"
        printf '%s\n' "$out" | head -1 | grep -qE '^(200|401|404|405)$' || { echo "the target did not answer: $out"; return 1; }
        printf '%s\n' "$out" | tail -1 | grep -qx none || { echo "reached the internet"; return 1; }
        drops_since_b7 "$mark" | grep 'IN=as-backup ' >/dev/null || { echo "no drop logged on as-backup"; return 1; }
    }
    curl_image_b7="$(sed -n 's/^ *image: *\(curlimages\/curl:[^ ]*\) *$/\1/p' "$repo/tests/egress/compose.test.yaml" | head -1)"
    drops_since_b7() { klog | awk -F'[][]' -v since="$1" '$2 + 0 > since + 0' | grep -E 'aetherspark-[a-z]+:IN=as-backup '; }
    check "B7: from the backup network, the target answers, the internet does not, and the drop is logged" b7
else
    printf 'SKIP  B7: the backup network reaches only the target with the host rules (CI and the Spark)\n'
fi

echo "--- B8: over TLS by name, the Spark's way (cutover.md, decision 6)"
# The stand-in serves a certificate for backup.aether.localhost that the stack's CA signed with
# nas-backup, as the NAS will; the job reaches it by that name through its hosts entry, pinned to
# the stand-in's address, and trusts only the CA's root. The repository is the same as above.
tls_dir="$standin_dir/tls"
mkdir -p "$tls_dir"
on_nas none 'step certificate create backup.aether.localhost /nas/standin.csr /nas/standin.key --csr \
    --kty EC --curve P-256 --no-password --insecure >/dev/null 2>&1'
on_nas none 'cd /nas && step certificate create Foreign foreign-root.crt foreign-root.key --profile root-ca \
    --no-password --insecure >/dev/null 2>&1 && step certificate create backup.aether.localhost foreign.crt foreign.key \
    --profile leaf --ca foreign-root.crt --ca-key foreign-root.key --no-password --insecure >/dev/null 2>&1'
if [ -n "${AETHERSPARK_BACKUP_STANDIN:-}" ]; then tls_port="${AETHERSPARK_BACKUP_STANDIN##*:}"; else tls_port=8000; fi
standin_tls() { # certificate, key: the stand-in stopped, then started with TLS; prints its address
    standin stop
    cp "$1" "$tls_dir/tls.crt" && cp "$2" "$tls_dir/tls.key" && chmod 0644 "$tls_dir/tls.crt" && chmod 0600 "$tls_dir/tls.key"
    if [ -n "${AETHERSPARK_STANDIN_CTL:-}" ]; then
        "$AETHERSPARK_STANDIN_CTL" start-tls "$tls_dir/tls.crt" "$tls_dir/tls.key" >/dev/null || return 1
        printf '%s\n' "${AETHERSPARK_BACKUP_STANDIN%:*}"
    else
        dc --profile standin-tls up -d --force-recreate backup-standin-tls >/dev/null 2>&1 || return 1
        docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(dc ps -q backup-standin-tls)"
    fi
}
standin_plain() {
    if [ -z "${AETHERSPARK_STANDIN_CTL:-}" ]; then dc --profile standin-tls rm -sf backup-standin-tls >/dev/null 2>&1; else standin stop; fi
    standin start
}
# Each TLS run within five minutes: restic retries an unreachable target for many minutes, and a
# failure here must never hold the job until CI's limit (the first run of B8, 2026-12-19)
bk_tls() { AETHERSPARK_BACKUP_TLS=1 timeout 300 bash "$repo/deploy/backup/backup.sh" "$@" "${overlay[@]}"; }
# The target's address is set here, in the test's own shell: `check` runs its function in a
# subshell, so an export there is lost when the check ends (the first run of B8 resolved the name
# to the documentation address for that reason)
ca sign-request nas-backup "$nas/standin.csr" >/dev/null 2>&1
tls_address="$(standin_tls "$nas/standin.crt" "$nas/standin.key")" || tls_address=""
export AETHERSPARK_BACKUP_TARGET_ADDRESS="$tls_address"
tls_setup() {
    [ -s "$nas/standin.crt" ] || { echo "nas-backup signed no certificate for the stand-in"; return 1; }
    [ -n "$tls_address" ] || { echo "the stand-in did not start with TLS"; return 1; }
    # The name instead of the address, as the owner enters it on the Spark; the TLS repository
    # file is built from it
    enter backup-address "backup.aether.localhost:$tls_port" \
        && python3 -I "$repo/deploy/secret-store/secret_store.py" unseal >/dev/null \
        && grep -q '^rest:https://' "$AETHERSPARK_SECRETS_DIR/backup-repository-tls"
}
check "B8: the stand-in serves a certificate from nas-backup; the name is entered instead of the address" tls_setup
rm -f "$AETHERSPARK_BACKUP_MARKER"
bk_out="$(bk_tls run 2>&1)" && bk_rc=0 || bk_rc=$?
check "B8: a snapshot over TLS by name, trusting only the stack CA's root" [ "$bk_rc" -eq 0 ]
[ "$bk_rc" -eq 0 ] || printf '%s\n' "$bk_out" | tail -15 | sed 's/^/      /'
tls_snapshots() { bk_tls snapshots 2>/dev/null | grep -c aetherspark-desktop; }
check "B8: ... the repository now holds the earlier snapshots and this one" [ "$(tls_snapshots)" -gt "$n_before" ]
# The end date of the certificate the target serves, read by the job with openssl over its own
# network (decisions 6 and 10), compared with the certificate's own, read by the health check's
# parser: two separate readings of the same date
nas_end_recorded() {
    local want got
    want="$(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import health_check as h
print(h.iso(h.not_after(open(sys.argv[2]).read())))' "$repo/deploy/host" "$nas/standin.crt")" || return 1
    got="$(cat "$work/backup-target-cert-end" 2>/dev/null)"
    [ "$got" = "$want" ] || { echo "recorded '$got', the certificate ends $want"; return 1; }
}
check "B8: ... and records the end date of the certificate the target serves, for the health check" nas_end_recorded
ok_after_tls="$(cat "$work/backup-last-ok" 2>/dev/null)"
foreign_refused() {
    standin_tls "$nas/foreign.crt" "$nas/foreign.key" >/dev/null || return 1
    rm -f "$AETHERSPARK_BACKUP_MARKER"
    local out
    out="$(bk_tls run 2>&1)" && { echo "the run trusted a foreign root"; return 1; }
    # The run says only that the repository does not open; restic's own reason is the certificate
    out="$(bk_tls snapshots 2>&1)" && { echo "snapshots trusted a foreign root"; return 1; }
    grep -qi 'certificate signed by unknown authority' <<<"$out" || { printf '%s\n' "$out" | tail -5; return 1; }
}
check "B8: a certificate from another root fails the run" foreign_refused
check "B8: ... and the failed run writes no time of a good snapshot" [ "$(cat "$work/backup-last-ok" 2>/dev/null)" = "$ok_after_tls" ]
other_name_refused() { # a repository that names another host under the suffix: refused before restic
    standin_tls "$nas/standin.crt" "$nas/standin.key" >/dev/null || return 1
    enter backup-address "other.aether.localhost:$tls_port" \
        && python3 -I "$repo/deploy/secret-store/secret_store.py" unseal >/dev/null || return 1
    rm -f "$AETHERSPARK_BACKUP_MARKER"
    local out
    out="$(bk_tls run 2>&1)" && { echo "the run used another name"; return 1; }
    grep -q 'the TLS repository does not name backup.aether.localhost' <<<"$out" || { printf '%s\n' "$out" | tail -3; return 1; }
}
check "B8: a repository naming another host is refused" other_name_refused
no_address_refused() { # without the target's address the name points at a documentation address
    enter backup-address "backup.aether.localhost:$tls_port" \
        && python3 -I "$repo/deploy/secret-store/secret_store.py" unseal >/dev/null || return 1
    local out saved=$AETHERSPARK_BACKUP_TARGET_ADDRESS
    unset AETHERSPARK_BACKUP_TARGET_ADDRESS
    out="$(bk_tls run 2>&1)" && { export AETHERSPARK_BACKUP_TARGET_ADDRESS=$saved; echo "the run reached a target"; return 1; }
    export AETHERSPARK_BACKUP_TARGET_ADDRESS=$saved
    grep -q 'the backup target does not answer' <<<"$out" || { printf '%s\n' "$out" | tail -3; return 1; }
}
check "B8: without the target's address the run fails closed" no_address_refused
tls_back() {
    standin_plain && unset AETHERSPARK_BACKUP_TARGET_ADDRESS \
        && enter backup-address "$standin_address" \
        && python3 -I "$repo/deploy/secret-store/secret_store.py" unseal >/dev/null
}
check "B8: the stand-in and the address back as before (plain, for the restore drill below)" tls_back
unset AETHERSPARK_BACKUP_TARGET_ADDRESS
rm -rf "$(dirname "$AETHERSPARK_SECRETS_DIR")/backup"  # a timed-out run's staging folder, if any

echo "--- B9: one at a time (cutover.md, decision 5)"
lock_refuses() { # another run, a restore or a start holds the shared lock: a run is refused at once
    local lock holder out rc
    lock="$(dirname "$AETHERSPARK_SECRETS_DIR")/stack.lock"
    flock "$lock" sleep 30 &
    holder=$!
    sleep 1
    out="$(timeout 20 bash "$repo/deploy/backup/backup.sh" run "${overlay[@]}" 2>&1)" && rc=0 || rc=$?
    kill "$holder" 2>/dev/null
    wait "$holder" 2>/dev/null
    [ "$rc" -ne 0 ] && [ "$rc" -ne 124 ] || { echo "rc $rc"; return 1; }
    grep -q 'another backup, restore or start of the stack is running' <<<"$out" || { printf '%s\n' "$out" | tail -3; return 1; }
}
check "B9: a run while the lock is held is refused at once, not waited for" lock_refuses
check "B9: ... and it left no staging folder" [ ! -e "$(dirname "$AETHERSPARK_SECRETS_DIR")/backup" ]

echo "--- C6: the egress rules hold for the stack's own services (egress.md, Tests)"
# Each probe runs inside a service's own network namespace (--network container:), so it has the
# service's routes and resolver whatever tools the service's image has. Busybox's nslookup and curl
# from the egress tests' client image. Every "fail" has a control that must work from the same
# place: a name of the stack the service may resolve.
curl_image="$(sed -n 's/^ *image: *\(curlimages\/curl:[^ ]*\) *$/\1/p' "$repo/tests/egress/compose.test.yaml" | head -1)"
cat >"$work/pg/egress.sh" <<'EOF'
# One line per probe, "<name> ok" or "<name> fail". $1: a stack name the service may resolve
# (control); $2: its network's gateway, for the host-service probe (layer 3), or nothing. Docker's
# resolver is asked by its address: a container joining another's namespace may get another
# resolv.conf (CI's Docker Engine did, 2026-11-10), so the default resolver proves nothing.
t() { n=$1; shift; if "$@" >/dev/null 2>&1; then echo "$n ok"; else echo "$n fail"; fi; }
echo "resolv.conf $(awk '/^nameserver/ {printf "%s ", $2}' /etc/resolv.conf)"
t control nslookup "$1" 127.0.0.11
t https-address curl -s -m 5 -k -o /dev/null https://1.1.1.1/
t https-name curl -s -m 5 -o /dev/null https://www.sec.gov/
t dns-docker nslookup www.sec.gov 127.0.0.11
t dns-public nslookup www.sec.gov 1.1.1.1
t ipv6 curl -s -m 5 -g -6 -k -o /dev/null "https://[2606:4700:4700::1111]/"
if [ -n "${2:-}" ]; then t host-service curl -s -m 5 -o /dev/null "http://$2:8099/"; fi
EOF
chmod 0644 "$work/pg/egress.sh"
probe() { # service, control name, gateway or "": the probe lines from the service's namespace
    local id
    id="$(dc ps -q "$1")"
    [ -n "$id" ] || { echo "no container"; return 1; }
    docker run --rm --network "container:$id" --read-only --cap-drop ALL \
        --user "$AETHERSPARK_UID:$AETHERSPARK_GID" -v "$work/pg:/test:ro" \
        --entrypoint sh "$curl_image" /test/egress.sh "$2" "$3"
}
c6() { # service, control name, gateway (layer 3) or "": the control works, everything else fails
    local service=$1 out p want got said
    out="$(probe "$@" 2>&1)"
    for p in control https-address https-name dns-docker dns-public ipv6 ${3:+host-service}; do
        want=fail said=fails
        [ "$p" = control ] && want=ok said=works
        got="$(printf '%s\n' "$out" | awk -v p="$p" '$1 == p {print $2}')"
        if [ "$got" = "$want" ]; then
            pass "$service: $p $said"
        else
            fail "$service: $p (expected $want, got ${got:-nothing})" "$out"
        fi
    done
}
# Kernel log lines since a mark, from the stack's own bridges. Never `grep -q` at the end of a
# pipeline: it exits at the first match and, with pipefail, a found line would read as not found.
drops_since() { klog | awk -F'[][]' -v since="$1" '$2 + 0 > since + 0' | grep -E "aetherspark-[a-z]+:IN=$stack_bridges "; }
gw() { [ -n "$layer3" ] && echo "$1"; } # the host-service probe needs layer 3's host listener
if [ -z "$curl_image" ]; then
    fail "the egress tests' client image is found (tests/egress/compose.test.yaml)"
else
    host_pid=
    if [ -n "$layer3" ]; then
        # E14, adapted: the whole run so far (sign-ins, renewals, restarts) sent nothing that the
        # rules dropped from the stack's networks. Before the probes below, which are dropped on purpose.
        no_drops() {
            local lines
            lines="$(drops_since "$klog_start")"
            [ -z "$lines" ] && return 0
            printf '%s\n' "$lines" | grep -oE 'aetherspark-[a-z]+:IN=[^ ]+ OUT=[^ ]*|DST=[^ ]+|PROTO=[^ ]+|DPT=[0-9]+' \
                | paste -sd ' ' | fold -w 200 | head -10
            return 1
        }
        check "E14: nothing from the stack's networks was dropped during the whole run" no_drops
        # On a drop: when, the names asked around it and the containers' starts and stops before it
        e14_drops="$(drops_since "$klog_start")"
        if [ -n "$e14_drops" ]; then
            echo "      E14's detail (tests/stack/dns_watch.py):"
            printf '%s\n' "$e14_drops" \
                | python3 -I "$repo/tests/stack/dns_watch.py" report "$work/dns.log" "$work/events.log" \
                | head -60 | sed 's/^/        /'
        fi
        # E16: a host service on every address; containers must not reach it through a bridge
        python3 -m http.server 8099 --bind 0.0.0.0 >/dev/null 2>&1 &
        host_pid=$!
        sleep 1
        check "E16 control: the host service answers on the host" curl -s -m 5 -o /dev/null http://127.0.0.1:8099/
    fi
    probes_start="$( [ -n "$layer3" ] && klog_mark)"
    c6 step-ca traefik "$(gw 172.30.50.1)"
    c6 postgres-auth-renewer step-ca "$(gw 172.30.50.1)"
    c6 postgres-auth keycloak "$(gw 172.30.60.1)"
    c6 postgres-data "$pgd" "$(gw 172.30.70.1)"
    c6 clickhouse "$ch" "$(gw 172.30.70.1)"
    c6 ingester "$pgd" "$(gw 172.30.70.1)"
    c6 keycloak traefik "$(gw 172.30.61.1)"
    c6 forward-auth traefik "$(gw 172.30.63.1)"
    c6 whoami traefik "$(gw 172.30.63.1)"
    c6 ntfy traefik "$(gw 172.30.63.1)"
    c6 ntfy-auth traefik "$(gw 172.30.63.1)"
    if [ -n "$layer3" ]; then
        # Traefik is on ingress, a network with a route out: only the host rules stop it (E9)
        c6 traefik keycloak 172.30.30.1
        traefik_dropped() { drops_since "$probes_start" | grep 'IN=as-ingress ' >/dev/null; }
        check "E9: Traefik's attempts were dropped and logged on ingress" traefik_dropped
        # E14's detail works: the watcher saw both of the probe's lookups from Traefik's address,
        # the one Docker's resolver forwards from Traefik's namespace and the one to 1.1.1.1
        traefik_asked() {
            local lines
            lines="$(awk -F'\t' '$3 == "as-ingress" && $4 == "172.30.30.2" && $9 == "www.sec.gov"' "$work/dns.log")"
            printf '%s\n' "$lines" | awk -F'\t' '$6 != "1.1.1.1"' | grep . >/dev/null \
                && printf '%s\n' "$lines" | awk -F'\t' '$6 == "1.1.1.1"' | grep . >/dev/null \
                || { echo "seen: $(grep -vc '^#' "$work/dns.log") queries"; return 1; }
        }
        check "E14's detail: the DNS watcher saw Traefik's lookups on ingress (Docker's resolver and 1.1.1.1)" traefik_asked
        kill "$host_pid" 2>/dev/null
        wait "$host_pid" 2>/dev/null
    else
        printf 'SKIP  traefik: on ingress, a network with a route out; only the host rules (layer 3, CI and the Spark) stop it\n'
    fi
fi

echo "--- WP3.4: the restore drill (backup-job.md, test B6)"
# A clean state, as after losing the machine: no volumes, no sealed store, no in-memory secrets.
# Only the dev key stays, standing for its off-line copy. The owner enters the backup login again,
# restores the store with the repository's original key (the test's "owner" key, a file here), then
# everything else with AetherSpark's own. A user made before the backup must sign in after it.
root_fp() { ca status | sed -n 's/.*root fingerprint \([0-9a-f]*\).*/\1/p'; }
fp_before="$(root_fp)"
rm -f "$AETHERSPARK_BACKUP_MARKER"
check "B6: a fresh snapshot before the drill" bk run
# The data stores as the snapshot holds them, table by table (PR 3b): the restore must bring these
# back. Wolverine's own tables aside, as in B1 (the ingester records its node at every start)
ch_counts_live() {
    owner_ch "SELECT database || '.' || name || ' ' || toString(total_rows) FROM system.tables WHERE database IN ('research', 'meta') AND engine LIKE '%MergeTree' ORDER BY 1"
}
pg_rows_before="$(pg_counts_live | LC_ALL=C sort)"
ch_rows_before="$(ch_counts_live | LC_ALL=C sort)"
rows_to_restore() { [ -n "$pg_rows_before" ] && [ -n "$ch_rows_before" ]; }
check "B6: ... the data stores hold rows to restore" rows_to_restore
refuse "B6: just backup restore refuses while the stack runs" bk restore
dc down -v >/dev/null 2>&1
python3 -I "$repo/deploy/secret-store/secret_store.py" clear >/dev/null
rm -rf "$AETHERSPARK_SECRETS_STORE" "$AETHERSPARK_PACKAGE_FEED"
[ -n "${AETHERSPARK_STANDIN_CTL:-}" ] || dc --profile standin up -d backup-standin >/dev/null 2>&1
check "B6: nothing left: no volume, no sealed store, no local feed" bash -c "! docker volume inspect '${COMPOSE_PROJECT_NAME}_step-ca' >/dev/null 2>&1 && [ ! -e '$AETHERSPARK_SECRETS_STORE' ] && [ ! -e '$AETHERSPARK_PACKAGE_FEED' ]"
enter_only() {
    enter backup-login-name "$bk_name" && enter backup-login-password "$bk_password" \
        && enter backup-address "$standin_address" && enter backup-repository-path "$bk_name/stack"
}
check "B6: the owner enters the backup login again" enter_only
store_back() { AETHERSPARK_BACKUP_OWNER_PASSWORD_FILE="$work/owner/pw" bk restore-secrets; }
check "B6: restore-secrets brings the sealed store back with the owner's key" store_back
check "B6: ... every sealed secret of the manifest is there" python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import secret_store
m = secret_store.load_manifest(); s = secret_store.store_dir()
missing = [x.name for x in m if not x.derived and not (s / f"{x.name}.age").is_file()]
print(missing) if missing else None; sys.exit(1 if missing else 0)' "$repo/deploy/secret-store"
# Outside the manifest, like the root key: back with the store, the same file as before, so the
# restored ca.json's nas-backup key and its password still belong together
check "B6: ... and nas-backup's sealed password, as before" test "$(sha256sum "$sealed_nas")" = "$sealed_sum"
check "B6: ... and the local feed with its package" grep -qxF 'a stand-in package' "$AETHERSPARK_PACKAGE_FEED/$feed_pkg"
restore_all() {
    bk restore --expect-root "$fp_before" >"$work/restore.log" 2>&1 || { tail -12 "$work/restore.log"; return 1; }
}
rm -f "$AETHERSPARK_BACKUP_MARKER"
ok_before_restore="$(cat "$work/backup-last-ok" 2>/dev/null)"
check "B6: just backup restore brings back the CA and Keycloak's database (root fingerprint as before)" restore_all
check "B6: ... and counts as today's snapshot, so the just up after it adds none" [ "$(cat "$AETHERSPARK_BACKUP_MARKER" 2>/dev/null)" = "$(date -u +%F)" ]
check "B6: ... but writes no time of a good snapshot (only a successful run does)" \
    [ "$(cat "$work/backup-last-ok" 2>/dev/null)" = "$ok_before_restore" ]
check "B6: ... and the data stores, before their migrations: none applied, every table's rows, checksum and right as the snapshot's checks" \
    grep -F 'the data Postgres and ClickHouse restored: no migration applied' "$work/restore.log"
check "B6: just up after the restore reaches healthy" up
same_rows() { # label, before, now
    [ "$2" = "$3" ] && return 0
    echo "$1 differ:"; diff <(printf '%s\n' "$2") <(printf '%s\n' "$3") | head -6; return 1
}
check "B6: the data Postgres's rows are back, table by table" same_rows "rows" "$pg_rows_before" "$(pg_counts_live | LC_ALL=C sort)"
check "B6: ClickHouse's rows are back, table by table" same_rows "rows" "$ch_rows_before" "$(ch_counts_live | LC_ALL=C sort)"
prices_back_empty() { # B-P1: no snapshot holds prices, so the price store comes back from its own migrations, empty
    local tables migrations rows
    tables="$(owner_ch "SELECT count() FROM system.tables WHERE database = 'prices'")"
    migrations="$(owner_ch "SELECT count() FROM prices.migrations")"
    rows="$(owner_ch "SELECT count() + (SELECT count() FROM prices.securities) + (SELECT count() FROM prices.actions) FROM prices.daily")"
    [ "$tables $migrations $rows" = "$price_objects $price_files 0" ] \
        || { echo "tables $tables, migrations $migrations of $price_files, rows $rows"; return 1; }
}
check "B6: the price store is back after the restore, from its own migrations, empty (B-P1)" prices_back_empty
none_applied_at_up() {
    local s
    for s in postgres-data clickhouse; do
        dc logs --no-log-prefix "$s" 2>/dev/null | grep -F 'migrations up to date (0 applied now)' >/dev/null || { echo "$s applied migrations"; return 1; }
    done
}
check "B6: after just up, postgres-data and clickhouse ran their migrations with none to apply" none_applied_at_up
check "B6: the root CA is the same" [ "$(root_fp)" = "$fp_before" ]
on_nas none 'step certificate create backup.aether.localhost /nas/again.csr /nas/again.key --csr \
    --kty EC --curve P-256 --no-password --insecure >/dev/null 2>&1'
check "B6: nas-backup signs a new request after the restore" ca sign-request nas-backup "$nas/again.csr"
check "B6: a user made before the backup signs in (password and app code)" oidc "$work/user" stack-test-user
check "B6: keycloak apply reports the realm as the repository says" python3 -I "$repo/deploy/keycloak/admin.py" apply
dc stop >/dev/null 2>&1
future() { # a snapshot with a forged date, as a compromised desktop could add
    t_stage && mkdir -p "$bk_staging/feed" \
        && owner_restic backup --time "2099-01-01 00:00:00" --host aetherspark-desktop --tag aetherspark-stack /backup/feed --json \
        | python3 -I -c 'import json, sys
ids = [m["snapshot_id"] for m in map(json.loads, filter(None, sys.stdin.read().splitlines())) if m.get("message_type") == "summary"]
print(ids[-1] if ids else "")'
}
future_id="$(future)"
check "B6: a snapshot dated 2099 is made (the forgery to refuse)" [ -n "$future_id" ]
refuse "B6: a snapshot dated in the future is refused by name" bk restore --snapshot "$future_id"
not_over_live() {
    local out
    out="$(bk restore 2>&1)" && { echo "the restore ran over live volumes:"; printf '%s\n' "$out" | tail -8; return 1; }
    grep 'is not empty' <<<"$out" >/dev/null || { printf '%s\n' "$out" | tail -8; return 1; }
}
check "B6: ... and by default the newest real one is chosen, but never over live volumes" not_over_live

echo "--- B10: the drill's way back (cutover.md, stage 2, the session's step 5)"
# The Spark's drill restores over its live volumes with --replace, and restore-undo is its way
# back. A marker in each live volume, which no snapshot holds, shows which state came back: gone
# after the restore, there again after the undo, with every row and the same root. restore-undo
# refuses while the restore's own step-ca and postgres-auth still exist (a volume a container holds
# cannot be replaced); the stand-in backup server is not the stack.
b10_vols=(step-ca postgres-auth-data postgres-data-data clickhouse-data)
kept_list="$(dirname "$AETHERSPARK_BACKUP_MARKER")/restore-kept-aside"
in_volume() { # volume suffix, command: run in the job's image (root) with the volume at /v
    docker run --rm --network none -v "${COMPOSE_PROJECT_NAME}_$1:/v" --entrypoint sh aetherspark/restic:local -c "$2"
}
stack_down() { # every container of the stack removed, the volumes kept; the stand-in back up
    dc --profile '*' down >/dev/null 2>&1
    [ -n "${AETHERSPARK_STANDIN_CTL:-}" ] || dc --profile standin up -d backup-standin >/dev/null 2>&1
}
mark_live() {
    local v
    for v in "${b10_vols[@]}"; do in_volume "$v" 'echo b10 > /v/.b10-marker' || return 1; done
}
markers() { # yes or no: the marker in every volume, or in none
    local v n=0 want=0
    for v in "${b10_vols[@]}"; do in_volume "$v" 'test -f /v/.b10-marker' && n=$((n + 1)); done
    [ "$1" = yes ] && want="${#b10_vols[@]}"
    [ "$n" = "$want" ] || { echo "$n of ${#b10_vols[@]} volumes hold the marker, $want expected"; return 1; }
}
stack_down
check "B10: a marker in each live volume, which no snapshot holds" mark_live
replace_restore() {
    bk restore --replace --expect-root "$fp_before" >"$work/replace.log" 2>&1 || { tail -12 "$work/replace.log"; return 1; }
}
check "B10: restore --replace over the live volumes" replace_restore
listed_kept() {
    local v
    for v in "${b10_vols[@]}"; do
        grep -qxF "kept $v" "$kept_list" || { echo "the list does not name $v as kept:"; cat "$kept_list"; return 1; }
        grep -qF "is kept as volume ${COMPOSE_PROJECT_NAME}_$v-before-restore" "$work/replace.log" || { echo "no copy of $v reported"; return 1; }
    done
}
check "B10: ... it kept the four live volumes aside and listed them for restore-undo" listed_kept
check "B10: ... and the restored volumes hold the snapshot's state, without the markers" markers no
refuse "B10: restore-undo refuses while the restore's own step-ca and postgres-auth exist" bk restore-undo
check "B10: ... and kept its list for the next try" [ -s "$kept_list" ]
check "B10: ... and put nothing back then (still no marker)" markers no
stack_down
undo() { bk restore-undo >"$work/undo.log" 2>&1 || { tail -12 "$work/undo.log"; return 1; }; }
check "B10: restore-undo puts the kept volumes back" undo
check "B10: ... every marker is back" markers yes
check "B10: ... its list is gone" [ ! -e "$kept_list" ]
refuse "B10: ... so a second restore-undo finds nothing to undo" bk restore-undo
check "B10: just up after the undo reaches healthy" up
check "B10: the data Postgres's rows are as before the restore, table by table" same_rows "rows" "$pg_rows_before" "$(pg_counts_live | LC_ALL=C sort)"
check "B10: ClickHouse's rows are as before the restore, table by table" same_rows "rows" "$ch_rows_before" "$(ch_counts_live | LC_ALL=C sort)"
check "B10: the root CA is the same" [ "$(root_fp)" = "$fp_before" ]
check "B10: a user made before the backup still signs in (password and app code)" oidc "$work/user" stack-test-user
remove_copies() {
    docker volume ls -q --filter "name=${COMPOSE_PROJECT_NAME}_" | grep -- '-before-restore$' | xargs -r docker volume rm >/dev/null
    [ -z "$(docker volume ls -q --filter "name=${COMPOSE_PROJECT_NAME}_" | grep -- '-before-restore$')" ]
}
check "B10: the copies kept aside are removed, as the runbook's step 6 does" remove_copies

# Last, the stop as the boot service's ExecStop does it (down.sh, the same way as the setup's
# start): containers removed, volumes kept, the in-memory secrets emptied. Nothing runs after it: a
# container that mounts a secret file while the folder is empty makes Docker put a root-owned
# folder in its place (2026-12-05, when this check ran before C9b)
service_stop() {
    as_service bash "$repo/deploy/compose/stack/down.sh" "${overlay[@]}" >"$work/down.log" 2>&1 \
        || { tail -8 "$work/down.log"; return 1; }
    ! missing_settings "$work/down.log" || return 1
    [ -z "$(dc --profile '*' ps -aq)" ] || { echo "containers left: $(dc --profile '*' ps -a --format '{{.Name}}' | tr '\n' ' ')"; return 1; }
    [ -z "$(ls -A "$AETHERSPARK_SECRETS_DIR" 2>/dev/null)" ] || { echo "secrets left in memory"; return 1; }
    # A stack stopped on purpose: the health check looks at no container (cutover.md, decision 10)
    [ ! -e "$(dirname "$AETHERSPARK_SECRETS_DIR")/stack-services.json" ] || { echo "up.sh's list of services is left"; return 1; }
}
check "down.sh, the boot service's stop, the same way: no container, no secret in memory and no list of services left (#182)" service_stop

echo "stack-test: $fails failed"
[ "$fails" -eq 0 ]
