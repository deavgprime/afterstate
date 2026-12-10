#!/bin/sh
# Exit codes are part of the audit contract. Preserve them for CI callers.
set -eu
if [ "$#" -ne 2 ]; then
    echo 'usage: evaluate.sh AFTERSTATE_BINARY EVIDENCE_JSON' >&2
    exit 2
fi
exec "$1" evaluate --input "$2" --format json
