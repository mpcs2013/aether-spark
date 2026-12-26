#!/usr/bin/env bash
# The advisor's first slice (docs/architecture/advisor-slice.md; WP4b.5): ask the Spark's model
# about one company's brief figures, as known at a moment. The figures are the brief's, read once
# (brief.sh --tsv: its argument checks, limits, read-only stores and cleaning); advisor.py then
# computes the derived values, hands the model a table that names no company, and checks every
# number of every answer before it is shown. On the Spark, with the stack running and the chat's
# model server started (docs/runbooks/llm-chat.md):
#
#   advisor.sh <CIK or ticker> [YYYY-MM-DD | YYYY-MM-DDTHH:MM:SS[.fff]Z]
#
# Who sees its output (ADR-0015): the owner only, in their own terminal. The development agent
# never runs this; its tests use stand-ins for the stores and the model.
#
# Exit status: the brief's own when the brief refused (1 refused, 2 a wrong call or a store not
# running); otherwise advisor.py's (0 after /exit; 1 records refused, the model server not running
# or not answering).
set -euo pipefail
export LC_ALL=C
here="$(cd "$(dirname "$0")" && pwd -P)"

[ "$#" -ge 1 ] && [ "$#" -le 2 ] || {
    echo "usage: advisor.sh <CIK or ticker> [YYYY-MM-DD | YYYY-MM-DDTHH:MM:SS[.fff]Z]" >&2
    exit 2
}
case "$1" in -*) echo "advisor: not a CIK or a ticker" >&2; exit 2 ;; esac

# The records stay in this shell's memory and reach advisor.py through a pipe on descriptor 3
status=0
records="$(bash "$here/brief.sh" --tsv "$@")" || status=$?
[ "$status" -eq 0 ] || exit "$status"
exec python3 -I "$here/advisor.py" --records-fd 3 3< <(printf '%s\n' "$records")
