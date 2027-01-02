#!/bin/bash
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
DRIVER=$ROOT/scripts/detached_mini_driver.sh
REMOTE=$ROOT/scripts/detached_mini_remote.sh
WORK=$(mktemp -d "${TMPDIR:-/tmp}/detached-mini-test.XXXXXX") || exit 2
trap 'rm -rf "$WORK"' EXIT
pass=0
fail=0
export DETACHED_MINI_LIBRARY_ONLY=1
. "$DRIVER"
sleep() { :; }
mkdir -p "$WORK/recovery"
attempts=0
sync_evidence() {
    attempts=$((attempts + 1))
    if [ "$attempts" -le 3 ]; then return 255; fi
    printf '0\n' > "$WORK/recovery/finished"
    printf 'runner_rc=0\n' > "$WORK/recovery/runner.rc"
}
await_remote synthetic "$WORK/recovery"
rc=$?
if [ "$rc" -eq 0 ] && [ "$attempts" -eq 5 ] && [ "$(cat "$WORK/recovery/finished")" = 0 ]; then
    printf 'PASS transport outage delays sync and recovery preserves completed green evidence\n'
    pass=$((pass + 1))
else
    printf 'FAIL recovery rc=%s attempts=%s\n' "$rc" "$attempts"
    fail=$((fail + 1))
fi
mkdir -p "$WORK/red"
sync_evidence() {
    printf '1\n' > "$WORK/red/finished"
    printf 'runner_rc=1\nprobe_rc=1\n' > "$WORK/red/runner.rc"
}
await_remote synthetic-red "$WORK/red"
if [ "$(cat "$WORK/red/finished")" = 1 ] && grep -q 'probe_rc=1' "$WORK/red/runner.rc"; then
    printf 'PASS completed red evidence syncs without being converted or erased\n'
    pass=$((pass + 1))
else
    printf 'FAIL red evidence was not preserved\n'
    fail=$((fail + 1))
fi
if ! grep -q 'kill ' "$DRIVER" && grep -q 'ServerAliveInterval=15' "$DRIVER" \
   && grep -q 'ServerAliveCountMax=12' "$DRIVER" && grep -q 'TCPKeepAlive=yes' "$DRIVER"; then
    printf 'PASS local transport cannot kill the Mini run and keepalives are hardened\n'
    pass=$((pass + 1))
else
    printf 'FAIL transport isolation or keepalive configuration\n'
    fail=$((fail + 1))
fi
if [ "$(grep -c 'trap .* EXIT' "$REMOTE")" -eq 1 ] && grep -q 'trap finish EXIT' "$REMOTE" \
   && grep -q 'finished' "$REMOTE" && grep -q 'launch.lock' "$DRIVER"; then
    printf 'PASS one finalising trap writes completion and launch lock prevents duplicates\n'
    pass=$((pass + 1))
else
    printf 'FAIL completion trap or idempotent launch contract\n'
    fail=$((fail + 1))
fi
printf '%s passed, %s failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ] && [ "$pass" -eq 4 ]
