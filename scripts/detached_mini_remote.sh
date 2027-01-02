#!/bin/bash
set -uo pipefail

MODE=${1:?mode rehearsal or walk required}
LABEL=${2:?evidence label required}
RUN_ID=${3:?candidate run id required}
DMG=${4:?candidate DMG path required}
DMG_SHA=${5:?candidate DMG SHA required}
HEAD=${6:?instrument head required}
ROOT=${OSTLER_DETACHED_ROOT:-$HOME/walkdriver}
REPO=${OSTLER_DETACHED_REPO:-$ROOT/checkouts/CM051-detached}
DRIVER=$ROOT/driver
EVIDENCE=$ROOT/detached-evidence/$LABEL
HOST=${OSTLER_DETACHED_LOOPBACK_HOST:-}
WALK_USER=${OSTLER_DETACHED_WALK_USER:-}
COLD_MIN_FREE=${OSTLER_COLD_RESET_MIN_FREE_KB:-}
POWER_WATCH=$ROOT/mailbox/mini_power_watch.sh
export OSTLER_DRIVER_VENV=$ROOT/studio-driver-venv
export PLAYWRIGHT_BROWSERS_PATH=$ROOT/playwright-browsers
export OSTLER_MACBOOK_SERIAL=$(system_profiler SPHardwareDataType | awk '$1 == "Serial" {print $NF}')
export OSTLER_SCREENS_PYTHON="$OSTLER_DRIVER_VENV/bin/python"
mkdir -p "$EVIDENCE"
[ ! -e "$EVIDENCE/runner.rc" ] && [ ! -e "$EVIDENCE/finished" ] || exit 90
INSTALL_RC=PENDING
PROBE_RC=PENDING
WALK_RC=PENDING
finish() {
    rc=$?
    if [ -n "${POWER_PID:-}" ]; then kill "$POWER_PID" 2>/dev/null || true; fi
    if [ -n "${DISK_PID:-}" ]; then kill "$DISK_PID" 2>/dev/null || true; fi
    printf 'runner_rc=%s\ninstall_rc=%s\nprobe_rc=%s\nwalk_rc=%s\n' "$rc" "$INSTALL_RC" "$PROBE_RC" "$WALK_RC" > "$EVIDENCE/runner.rc"
    printf '%s\n' "$rc" > "$EVIDENCE/finished"
}
trap finish EXIT
trap 'exit 143' TERM INT
for path in "$EVIDENCE/runner.rc" "$EVIDENCE/finished" "$EVIDENCE/install.log" "$EVIDENCE/probes.log" "$EVIDENCE/walk.log"; do
    [ ! -e "$path" ] || exit 90
done
[ -n "$HOST" ] && [ -n "$WALK_USER" ] && [ -n "$COLD_MIN_FREE" ] || exit 92
[ "$(shasum -a 256 "$DMG" | awk '{print $1}')" = "$DMG_SHA" ] || exit 91
[ "$(git -C "$REPO" rev-parse HEAD)" = "$HEAD" ] || exit 91
[ -z "$(git -C "$REPO" status --porcelain)" ] || exit 91
[ "$MODE" = rehearsal ] || [ "$MODE" = walk ] || exit 92
printf 'mode=%s\nrun_id=%s\nhead=%s\n' "$MODE" "$RUN_ID" "$HEAD" > "$EVIDENCE/bound-inputs"
bash "$POWER_WATCH" "$HOST" $$ "$EVIDENCE/power-watch.log" "$EVIDENCE/power-abort" &
POWER_PID=$!
if [ "$MODE" = rehearsal ]; then
    "$DRIVER/studio_walk.sh" "$REPO" --driver macbook --host "$HOST" \
        --expect-name "$(scutil --get ComputerName)" --expect-model Mac16,10 --expect-user "$WALK_USER" \
        --reset --cold-reset-min-free "$COLD_MIN_FREE" --from-dmg "$DMG" --no-record > "$EVIDENCE/install.log" 2>&1
    INSTALL_RC=$?
    [ "$INSTALL_RC" -eq 0 ] || exit "$INSTALL_RC"
    mkdir -p "$EVIDENCE/mnt"
    hdiutil attach -nobrowse -readonly -mountpoint "$EVIDENCE/mnt" "$DMG" >/dev/null || exit 94
    export OSTLER_CM019_BUNDLE="$EVIDENCE/mnt/OstlerInstaller.app/Contents/Resources/cm019_preferences"
    [ -d "$OSTLER_CM019_BUNDLE" ] || exit 95
    bash "$DRIVER/mini_disk_watch.sh" "$HOST" $$ "$EVIDENCE/disk-watch.log" "$EVIDENCE/disk-abort" &
    DISK_PID=$!
    cd "$REPO" || exit 96
    env -u OSTLER_BOX_HOST bash scripts/box_walk_probes/run_box_walk.sh --allow-writes > "$EVIDENCE/probes.log" 2>&1
    PROBE_RC=$?
    kill "$DISK_PID" 2>/dev/null || true
    hdiutil detach "$EVIDENCE/mnt" >/dev/null 2>&1 || true
    exit "$PROBE_RC"
fi
WALK_RC=RUNNING
cd "$REPO" || exit 96
bash "$REPO/scripts/bounded_step.sh" 86400 "$EVIDENCE/deadline.progress" -- \
    "$DRIVER/studio_walk.sh" "$REPO" --driver macbook --host "$HOST" \
    --expect-name "$(scutil --get ComputerName)" --expect-model Mac16,10 --expect-user "$WALK_USER" \
    --reset --cold-reset-min-free "$COLD_MIN_FREE" --from-dmg "$DMG" > "$EVIDENCE/walk.log" 2>&1
WALK_RC=$?
exit "$WALK_RC"
