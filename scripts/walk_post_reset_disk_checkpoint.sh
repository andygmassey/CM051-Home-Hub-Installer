#!/bin/bash
# Build the reset-entry baseline, or compare measured post-reset free space.
# The caller measures free space; this script validates arithmetic and refuses.
set -uo pipefail

valid_kb() {
    case "${1:-}" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac
}

if [ "${1:-}" = "baseline" ]; then
    CURRENT="${2:-}"
    RECLAIM="${3:-}"
    if ! valid_kb "$CURRENT" || ! valid_kb "$RECLAIM" || [ "$CURRENT" -le 0 ]; then
        echo "CANNOT-RUN: reset-entry baseline requires positive current KiB and non-negative reclaim KiB" >&2
        exit 2
    fi
    printf '%s\n' "$((CURRENT + RECLAIM))"
    exit 0
fi

EXPECTED="${1:-}"
ACTUAL="${2:-}"
if ! valid_kb "$EXPECTED" || ! valid_kb "$ACTUAL" || [ "$EXPECTED" -le 0 ]; then
    echo "CANNOT-RUN: post-reset disk checkpoint requires positive expected KiB and non-negative actual KiB" >&2
    exit 2
fi

if [ "$ACTUAL" -lt "$EXPECTED" ]; then
    short=$((EXPECTED - ACTUAL))
    echo "REFUSED: post-reset free ${ACTUAL} KiB is below projected baseline ${EXPECTED} KiB by ${short} KiB" >&2
    exit 1
fi

printf 'POST-RESET DISK CHECKPOINT PASS: actual %s KiB >= projected baseline %s KiB\n' "$ACTUAL" "$EXPECTED"
exit 0
