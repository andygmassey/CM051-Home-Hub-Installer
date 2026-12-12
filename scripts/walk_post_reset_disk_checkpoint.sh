#!/bin/bash
# Compare measured post-reset free space with the projected baseline.
# The caller must measure both operands; this script only refuses or admits.
set -uo pipefail

EXPECTED="${1:-}"
ACTUAL="${2:-}"

valid_kb() {
    case "${1:-}" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac
}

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
