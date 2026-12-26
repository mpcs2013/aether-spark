#!/usr/bin/env bash
# What holds host TCP ports (#252). layer3.sh prints this when its test stack does not start:
# Docker then says only "address already in use" for a published port, never what holds it.
# For each port: every TCP socket on the host whose local port it is, in any state, with its
# process (as root, ss names every process). Then every running container that publishes host
# ports. Only prints; exits 0 once given at least one port.
set -u
[ "$#" -gt 0 ] || { echo "usage: port-holders.sh PORT..." >&2; exit 2; }
for port in "$@"; do
    echo "      host TCP port $port, every socket on it:"
    if ! command -v ss >/dev/null; then echo "        (no ss on this host)"; continue; fi
    out=$(ss -Htanp "sport = :$port" 2>&1)
    printf '%s\n' "${out:-none}" | sed 's/^/        /'
done
echo "      running containers that publish host ports:"
if ! out=$(docker ps --format '{{.Names}}  {{.Status}}  {{.Ports}}' 2>&1); then
    printf '%s\n' "(docker ps failed: $out)" | sed 's/^/        /'
    exit 0
fi
out=$(printf '%s\n' "$out" | grep -e '->')
printf '%s\n' "${out:-none}" | sed 's/^/        /'
exit 0
