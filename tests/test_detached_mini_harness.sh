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

mkdir -p "$WORK/source"
git -C "$WORK/source" init -q
git -C "$WORK/source" config user.email synthetic@example.com
git -C "$WORK/source" config user.name Synthetic
printf 'synthetic\n' > "$WORK/source/file"
git -C "$WORK/source" add file
git -C "$WORK/source" commit -qm initial
source_head=$(git -C "$WORK/source" rev-parse HEAD)
if bundle_repo "$WORK/source" "$source_head" "$WORK/source.bundle" \
   && git clone -q "$WORK/source.bundle" "$WORK/cloned" \
   && [ "$(git -C "$WORK/cloned" rev-parse HEAD)" = "$source_head" ]; then
    printf 'PASS real bundle clone resolves the exact source head\n'
    pass=$((pass + 1))
else
    printf 'FAIL real bundle/clone exact-head control\n'
    fail=$((fail + 1))
fi

mkdir -p "$WORK/fakebin"
cat > "$WORK/fakebin/nohup" <<'EOF'
#!/bin/bash
printf 'root=%s args=%s\n' "$OSTLER_DETACHED_ROOT" "$*" > "$LAUNCH_CAPTURE"
EOF
chmod +x "$WORK/fakebin/nohup"
ROOT="$WORK/remote-root"
loopback_host=loopback.invalid
walk_user=operator
cold_min_free=1000
export LAUNCH_CAPTURE="$WORK/launch.capture"
remote() { PATH="$WORK/fakebin:$PATH" /bin/bash -c "$1"; }
launch_remote synthetic-launch rehearsal 123456 synthetic-sha "$source_head"
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    [ -f "$WORK/launch.capture" ] && break
    /bin/sleep 0.05
done
if [ -f "$ROOT/detached-evidence/synthetic-launch/pid" ] \
   && grep -q "root=$ROOT" "$WORK/launch.capture" \
   && grep -q "$ROOT/mailbox/detached_mini_remote.sh" "$WORK/launch.capture" \
   && ! grep -q '/detached-evidence' "$WORK/launch.capture"; then
    printf 'PASS fake-SSH launch resolves the staged root and remote script path\n'
    pass=$((pass + 1))
else
    printf 'FAIL fake-SSH launch path control\n'
    fail=$((fail + 1))
fi

set +e
env OSTLER_DETACHED_ROOT="$WORK/early-root" OSTLER_DETACHED_REPO="$WORK/early-root/repo" \
    OSTLER_DETACHED_LOOPBACK_HOST= OSTLER_DETACHED_WALK_USER= OSTLER_COLD_RESET_MIN_FREE_KB= \
    bash "$REMOTE" rehearsal early-failure 123456 "$WORK/absent.dmg" synthetic-sha "$source_head" > "$WORK/early.out" 2>&1
early_rc=$?
set -e
if [ "$early_rc" -ne 0 ] && [ -f "$WORK/early-root/detached-evidence/early-failure/finished" ] \
   && grep -q "runner_rc=$early_rc" "$WORK/early-root/detached-evidence/early-failure/runner.rc"; then
    printf 'PASS early validation failure still writes finished and matching runner.rc\n'
    pass=$((pass + 1))
else
    printf 'FAIL early-failure evidence rc=%s output=%s\n' "$early_rc" "$(cat "$WORK/early.out")"
    fail=$((fail + 1))
fi
printf '%s passed, %s failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ] && [ "$pass" -eq 7 ]