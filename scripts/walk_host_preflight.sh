#!/bin/bash
set -uo pipefail

HOST=${1:?walk host required}
EXPECTED_USER=${2:?expected console user required}
SSH_BIN=${WALK_PREFLIGHT_SSH:-ssh}
"$SSH_BIN" -o BatchMode=yes -o ConnectTimeout=10 \
    -o ServerAliveInterval=15 -o ServerAliveCountMax=12 -o TCPKeepAlive=yes \
    "$HOST" "EXPECTED_USER='$EXPECTED_USER' /bin/bash -s" <<'REMOTE'
set -uo pipefail
failed=0
console_uid=$(stat -f %u /dev/console 2>/dev/null || echo unavailable)
expected_uid=$(id -u "$EXPECTED_USER" 2>/dev/null || echo unavailable)
if [ "$console_uid" != "$expected_uid" ] || [ "$expected_uid" = unavailable ]; then
    printf 'FAIL console session: console uid=%s required user uid=%s\n' "$console_uid" "$expected_uid"
    failed=1
else
    printf 'PASS console session: user=%s uid=%s\n' "$EXPECTED_USER" "$expected_uid"
fi
idle=$(defaults read com.apple.screensaver idleTime 2>/dev/null || echo unavailable)
if [ "$idle" != 0 ]; then
    printf 'FAIL auto-lock: com.apple.screensaver idleTime=%s, required 0\n' "$idle"
    failed=1
else
    printf 'PASS auto-lock: screen-saver idleTime=0\n'
fi
power=$(pmset -g custom 2>/dev/null)
for key in sleep displaysleep; do
    value=$(printf '%s\n' "$power" | awk -v key="$key" '$1 == key {print $2; exit}')
    if [ "$value" != 0 ]; then
        printf 'FAIL power: %s=%s, required 0\n' "$key" "${value:-unavailable}"
        failed=1
    else
        printf 'PASS power: %s=0\n' "$key"
    fi
done
keychain="$HOME/Library/Keychains/login.keychain-db"
if info=$(security show-keychain-info "$keychain" 2>/dev/null); then
    printf 'PASS keychain availability: login keychain is readable and unlocked\n'
    case "$info" in
        *no-timeout*) printf 'PASS keychain auto-lock: no-timeout\n' ;;
        *) printf 'FAIL keychain auto-lock: timeout is not disabled\n'; failed=1 ;;
    esac
else
    printf 'FAIL keychain availability: login keychain is locked or unavailable\n'
    failed=1
fi
exit "$failed"
REMOTE
