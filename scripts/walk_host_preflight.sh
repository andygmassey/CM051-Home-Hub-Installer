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
lock_state=$(sysadminctl -screenLock status 2>&1 || echo unavailable)
if [ "${lock_state##*screenLock is }" != off ]; then
    printf 'FAIL auto-lock: %s, required screenLock is off\n' "$lock_state"
    failed=1
else
    printf 'PASS auto-lock: screenLock is off\n'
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
work=$(mktemp -d "${TMPDIR:-/tmp}/walk-keychain-preflight.XXXXXX") || exit 2
label=com.ostler.walk-preflight-keychain.$$
plist=$work/keychain.plist
out=$work/output.log
cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$label</string>
<key>ProgramArguments</key><array><string>/usr/bin/security</string><string>show-keychain-info</string><string>$keychain</string></array>
<key>RunAtLoad</key><true/>
<key>LimitLoadToSessionType</key><string>Aqua</string>
<key>ProcessType</key><string>Interactive</string>
<key>StandardOutPath</key><string>$out</string>
<key>StandardErrorPath</key><string>$out</string>
</dict></plist>
PLIST
uid=$(id -u)
if plutil -lint "$plist" >/dev/null 2>&1 && launchctl bootstrap "gui/$uid" "$plist" >/dev/null 2>&1; then
    for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
        [ -s "$out" ] && break
        sleep 0.25
    done
    launchctl bootout "gui/$uid/$label" >/dev/null 2>&1 || true
fi
info=$(cat "$out" 2>/dev/null || true)
case "$info" in
    *no-timeout*)
        printf 'PASS keychain availability: GUI-session login keychain is readable and unlocked\n'
        printf 'PASS keychain auto-lock: no-timeout\n'
        ;;
    *Keychain*)
        printf 'PASS keychain availability: GUI-session login keychain is readable and unlocked\n'
        printf 'FAIL keychain auto-lock: timeout is not disabled\n'
        failed=1
        ;;
    *)
        printf 'FAIL keychain availability: GUI-session login keychain is locked or unavailable\n'
        failed=1
        ;;
esac
rm -f "$plist" "$out"
rmdir "$work" 2>/dev/null || true
exit "$failed"
REMOTE
