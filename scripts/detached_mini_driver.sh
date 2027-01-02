#!/bin/bash
set -uo pipefail

HOST=${OSTLER_MINI_HOST:-}
ROOT=${OSTLER_DETACHED_ROOT:-$HOME/walkdriver}
SSH_BIN=${DETACHED_SSH:-ssh}
RSYNC_BIN=${DETACHED_RSYNC:-rsync}
SSH_OPTIONS='-o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=12 -o TCPKeepAlive=yes'

remote() {
    "$SSH_BIN" $SSH_OPTIONS "$HOST" "$1"
}

sync_evidence() {
    local label=$1 destination=$2
    "$RSYNC_BIN" -az --partial --timeout=30 -e "$SSH_BIN $SSH_OPTIONS" \
        "$HOST:$ROOT/detached-evidence/$label/" "$destination/"
}

launch_remote() {
    local label=$1 mode=$2 run_id=$3 dmg_sha=$4 head=$5
    local remote_dmg="$ROOT/detached-input/$label.dmg"
    remote "ROOT='$ROOT'; export OSTLER_DETACHED_ROOT='$ROOT'; export OSTLER_DETACHED_LOOPBACK_HOST='$loopback_host' OSTLER_DETACHED_WALK_USER='$walk_user' OSTLER_COLD_RESET_MIN_FREE_KB='$cold_min_free'; EVIDENCE=\"\$ROOT/detached-evidence/$label\"; mkdir -p \"\$EVIDENCE\"; if [ -e \"\$EVIDENCE/launch.lock\" ]; then exit 0; fi; : > \"\$EVIDENCE/launch.lock\"; nohup bash \"\$ROOT/mailbox/detached_mini_remote.sh\" '$mode' '$label' '$run_id' '$remote_dmg' '$dmg_sha' '$head' > \"\$EVIDENCE/console.log\" 2>&1 < /dev/null & echo \$! > \"\$EVIDENCE/pid\""
}

await_remote() {
    local label=$1 destination=$2
    while :; do
        synced=1
        sync_evidence "$label" "$destination" || synced=0
        if [ "$synced" -eq 1 ] && [ -f "$destination/finished" ]; then
            sync_evidence "$label" "$destination" || { sleep 15; continue; }
            return 0
        fi
        sleep 15
    done
}

bundle_repo() {
    local repo=$1 head=$2 destination=$3 bundled
    [ "$(git -C "$repo" rev-parse HEAD)" = "$head" ] || return 91
    git -C "$repo" bundle create "$destination" HEAD || return 1
    git bundle verify "$destination" >/dev/null || return 1
    bundled=$(git bundle list-heads "$destination" | awk '$2 == "HEAD" {print $1; exit}')
    [ "$bundled" = "$head" ]
}

main() {
    local mode=${1:?mode required}
    local label=${2:?label required}
    local run_id=${3:?candidate run id required}
    local dmg=${4:?candidate DMG required}
    local dmg_sha=${5:?candidate DMG SHA required}
    local head=${6:?instrument head required}
    local product_head=${7:?product head required}
    local walk_user=${OSTLER_WALK_USER:?walk user required}
    local loopback_host=${OSTLER_LOOPBACK_HOST:?loopback host required}
    local cold_min_free=${OSTLER_COLD_RESET_MIN_FREE_KB:?cold reset minimum required}
    local repo=${OSTLER_WALK_REPO:-$ROOT/checkouts/CM051-v137-email-shadow-exception}
    local driver=${OSTLER_WALK_DRIVER:-$ROOT/driver}
    local venv=${OSTLER_WALK_VENV:-$ROOT/studio-driver-venv}
    local browsers=${OSTLER_WALK_BROWSERS:-$ROOT/playwright-browsers}
    local python_dist=${OSTLER_WALK_PYTHON_DIST:-$HOME/.local/share/uv/python/cpython-3.11.14-macos-aarch64-none}
    local destination="$ROOT/logs/$label"
    local work
    [ "$mode" = rehearsal ] || [ "$mode" = walk ] || exit 2
    [ -n "$HOST" ] || { printf 'OSTLER_MINI_HOST is required\n' >&2; exit 2; }
    [ ! -e "$destination" ] || exit 90
    [ "$(git -C "$repo" rev-parse HEAD)" = "$head" ] || exit 91
    [ -z "$(git -C "$repo" status --porcelain)" ] || exit 91
    [ "$(shasum -a 256 "$dmg" | awk '{print $1}')" = "$dmg_sha" ] || exit 91
    [ "$(gh run view "$run_id" --repo andygmassey/CM051-Home-Hub-Installer --json headSha,status,conclusion --jq '.headSha + " " + .status + " " + .conclusion')" = "$product_head completed success" ] || exit 91
    if [ "$mode" = walk ]; then
        screen_pass=${OSTLER_SCREEN_PASS:-$ROOT/mailbox/SCREEN_SHARING_LIVE_PASS_4A3CB84D.md}
        grep -q 'confirmed visible desktop and responsive keyboard/trackpad input' "$screen_pass" || exit 97
        grep -q "^HEAD: $product_head\$" "$screen_pass" || exit 97
    fi
    bash "$repo/scripts/walk_host_preflight.sh" "$HOST" "$walk_user" || exit 93
    if ps -axo args= | awk '/[t]tywalk.sh|[s]tudio_walk.sh|[r]un_box_walk.sh|[d]etached_mini_remote.sh/ {found=1} END {exit found?0:1}'; then exit 92; fi
    remote 'if ps -axo args= | awk '\''/[t]tywalk.sh|[s]tudio_walk.sh|[r]un_box_walk.sh|[d]etached_mini_remote.sh/ {found=1} END {exit found?0:1}'\''; then exit 92; fi' || exit 92
    remote "test ! -e '$ROOT/detached-evidence/$label'" || exit 90
    mkdir -p "$destination" || exit 94
    work=$(mktemp -d "${TMPDIR:-/tmp}/ostler-detached.XXXXXX") || exit 94
    trap 'rm -rf "$work"' EXIT
    bundle_repo "$repo" "$head" "$work/repo.bundle" || exit 94
    remote "mkdir -p '$ROOT/detached-input' '$ROOT/mailbox' '$ROOT/checkouts' '$ROOT/logs' '$python_dist' '$HOME/.local/bin'" || exit 94
    "$RSYNC_BIN" -az --partial -e "$SSH_BIN $SSH_OPTIONS" "$work/repo.bundle" "$HOST:$ROOT/detached-input/$label.repo.bundle" || exit 94
    "$RSYNC_BIN" -az --partial -e "$SSH_BIN $SSH_OPTIONS" "$dmg" "$HOST:$ROOT/detached-input/$label.dmg" || exit 94
    "$RSYNC_BIN" -az --partial -e "$SSH_BIN $SSH_OPTIONS" "$driver/" "$HOST:$ROOT/driver/" || exit 94
    "$RSYNC_BIN" -az --partial -e "$SSH_BIN $SSH_OPTIONS" "$venv/" "$HOST:$ROOT/studio-driver-venv/" || exit 94
    "$RSYNC_BIN" -az --partial -e "$SSH_BIN $SSH_OPTIONS" "$browsers/" "$HOST:$ROOT/playwright-browsers/" || exit 94
    "$RSYNC_BIN" -az --partial -e "$SSH_BIN $SSH_OPTIONS" "$python_dist/" "$HOST:$python_dist/" || exit 94
    "$RSYNC_BIN" -az --partial -e "$SSH_BIN $SSH_OPTIONS" \
        "$repo/scripts/detached_mini_remote.sh" \
        "$repo/scripts/walk_host_preflight.sh" \
        "$ROOT/mailbox/mini_power_watch.sh" "$HOST:$ROOT/mailbox/" || exit 94
    remote "if [ ! -x '$HOME/.local/bin/python3.11' ]; then ln -s '$python_dist/bin/python3.11' '$HOME/.local/bin/python3.11'; fi; if [ ! -d '$ROOT/checkouts/CM051-detached' ]; then git clone --quiet '$ROOT/detached-input/$label.repo.bundle' '$ROOT/checkouts/CM051-detached'; fi; test \"\$(git -C '$ROOT/checkouts/CM051-detached' rev-parse HEAD)\" = '$head'; test -z \"\$(git -C '$ROOT/checkouts/CM051-detached' status --porcelain)\"; '$ROOT/studio-driver-venv/bin/python' -c 'import playwright,yaml,rdflib,httpx,cryptography,qdrant_client,pyshacl'; ssh -o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=10 '$loopback_host' true" || exit 95
    while :; do
        launch_remote "$label" "$mode" "$run_id" "$dmg_sha" "$head" && break
        sleep 15
    done
    printf 'DETACHED: Mini run %s started; local transport only syncs evidence\n' "$label"
    await_remote "$label" "$destination"
    rc=$(cat "$destination/finished")
    printf 'DETACHED: Mini run %s complete rc=%s; evidence synced to %s\n' "$label" "$rc" "$destination"
    exit "$rc"
}

if [ "${DETACHED_MINI_LIBRARY_ONLY:-0}" != 1 ]; then
    main "$@"
fi
