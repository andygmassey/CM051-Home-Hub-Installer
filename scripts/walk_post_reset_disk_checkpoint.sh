#!/bin/bash
# Compare measured post-reset free space with the required capacity floor.
# Reset bookkeeping has completed before the caller measures ACTUAL.
set -uo pipefail

MINIMUM="${1:-}"
ACTUAL="${2:-}"
valid_kb() {
    case "${1:-}" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac
}

if ! valid_kb "$MINIMUM" || ! valid_kb "$ACTUAL" || [ "$MINIMUM" -le 0 ]; then
    echo "CANNOT-RUN: post-reset capacity checkpoint requires positive minimum KiB and non-negative actual KiB" >&2
    exit 2
fi

if [ "$ACTUAL" -lt "$MINIMUM" ]; then
    short=$((MINIMUM - ACTUAL))
    echo "REFUSED: post-reset free ${ACTUAL} KiB is below required capacity floor ${MINIMUM} KiB by ${short} KiB" >&2
    exit 1
fi

printf 'POST-RESET CAPACITY CHECKPOINT PASS: actual %s KiB >= required floor %s KiB\n' "$ACTUAL" "$MINIMUM"
exit 0
