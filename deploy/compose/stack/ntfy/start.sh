#!/bin/sh
# ntfy's start (docs/architecture/cutover.md, stage 2, decision 9): writes the server's configuration
# into memory (/tmp, a tmpfs) from the opened secrets, then runs the server. cert-watch.sh runs this
# script again after each certificate renewal.
#
# Two senders, each a user that may only write to its own topic, with a token sealed with the other
# secrets: the NAS (topic `nas`) and the Spark's health check (topic `spark`). Everybody may read
# those two topics, nothing else: the read route is behind the stack's Keycloak sign-in (Traefik,
# traefik/dynamic/ntfy.yml), and the publish routes admit only their sender's address. Sign-up,
# sign-in, reservations, attachments, mail, web push and any upstream relay are off; messages are
# kept 7 days.
set -eu
umask 077
place="${AETHERSPARK_PLACE:?AETHERSPARK_PLACE is not set}"
fail() { echo "ntfy-start: $*" >&2; exit 1; }

# A token is tk_ and 29 characters of [-_A-Za-z0-9] (ntfy's form); the secret's first 29 characters
# (the store makes 30 of that alphabet). The health check builds it the same way.
token() {
    v="$(head -c 29 "/run/secrets/$1")" || fail "$1 cannot be read"
    [ "${#v}" -eq 29 ] || fail "$1 is shorter than 29 characters"
    case "$v" in *[!A-Za-z0-9_-]*) fail "$1 holds characters a token cannot" ;; esac
    printf 'tk_%s' "$v"
}

# A user needs a password hash; the senders sign in with their tokens only, so the password is a
# random one that nobody keeps, made new at each start
hash() {
    pw="$(head -c 24 /dev/urandom | base64 | tr -d '\n')"
    h="$(printf '%s\n%s\n' "$pw" "$pw" | ntfy user hash 2>/dev/null | tail -n 1)"
    case "$h" in '$2'*) printf '%s' "$h" ;; *) fail "ntfy user hash gave no bcrypt hash" ;; esac
}

nas="$(token ntfy-nas-token)"
health="$(token ntfy-health-token)"
nas_hash="$(hash)"
health_hash="$(hash)"

cat >/tmp/server.yml <<EOF
base-url: "https://ntfy.aether.${place}"
listen-http: "-"
listen-https: ":8443"
cert-file: /tls/tls.crt
key-file: /tls/tls.key
behind-proxy: true
cache-file: /var/cache/ntfy/cache.db
cache-duration: "168h"
auth-file: /tmp/user.db
auth-default-access: deny-all
auth-users:
  - "nas:${nas_hash}:user"
  - "health-check:${health_hash}:user"
auth-access:
  - "nas:nas:wo"
  - "health-check:spark:wo"
  - "everyone:nas:ro"
  - "everyone:spark:ro"
auth-tokens:
  - "nas:${nas}:NAS"
  - "health-check:${health}:health check"
enable-signup: false
enable-login: false
enable-reservations: false
require-login: false
log-level: info
EOF

exec ntfy serve --config /tmp/server.yml
