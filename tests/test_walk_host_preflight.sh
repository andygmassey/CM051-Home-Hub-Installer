#!/bin/bash
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WATCH=$ROOT/scripts/walk_host_preflight.sh
WORK=$(mktemp -d "${TMPDIR:-/tmp}/walk-host-preflight.XXXXXX") || exit 2
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin" "$WORK/home"
cat > "$WORK/ssh" <<'EOF'
#!/bin/bash
HOME="$FAKE_HOME" EXPECTED_USER=operator PATH="$FAKE_BIN:/usr/bin:/bin" /bin/bash -s
EOF
for command in stat id pmset security sysadminctl plutil launchctl; do
    cat > "$WORK/bin/$command" <<EOF
#!/bin/bash
case "$command" in
    stat) printf '%s\n' "\${FAKE_CONSOLE_UID:-501}" ;;
    id) printf '%s\n' "501" ;;
    pmset) printf ' sleep 0\n displaysleep 0\n' ;;
    sysadminctl) printf 'screenLock is %s\n' "\${FAKE_SCREEN_LOCK:-off}" ;;
    plutil) exit 0 ;;
    security)
        [ "\${FAKE_KEYCHAIN_RC:-0}" -eq 0 ] || exit "\${FAKE_KEYCHAIN_RC}"
        if [ "\${FAKE_KEYCHAIN_TIMEOUT:-0}" = 0 ]; then printf 'Keychain synthetic no-timeout\n'; else printf 'Keychain synthetic timeout=300\n'; fi
        ;;
    launchctl)
        if [ "\${1:-}" = bootstrap ]; then
            out=\$(sed -n 's/.*StandardOutPath<\\/key><string>\\([^<]*\\).*/\\1/p' "\$3" | head -1)
            security > "\$out" 2>&1 || true
        fi
        ;;
esac
EOF
done
chmod +x "$WORK/ssh" "$WORK/bin/"*
pass=0
fail=0
run_case() {
    name=$1 expected=$2 console=$3 screen_lock=$4 keychain_rc=$5 timeout=$6
    FAKE_HOME="$WORK/home" FAKE_BIN="$WORK/bin" FAKE_CONSOLE_UID="$console" FAKE_SCREEN_LOCK="$screen_lock" \
        FAKE_KEYCHAIN_RC="$keychain_rc" FAKE_KEYCHAIN_TIMEOUT="$timeout" WALK_PREFLIGHT_SSH="$WORK/ssh" \
        bash "$WATCH" fake.invalid operator > "$WORK/out" 2>&1
    rc=$?
    if [ "$rc" -eq "$expected" ]; then
        printf 'PASS %s\n' "$name"
        pass=$((pass + 1))
    else
        printf 'FAIL %s rc=%s expected=%s: %s\n' "$name" "$rc" "$expected" "$(cat "$WORK/out")"
        fail=$((fail + 1))
    fi
}
run_case 'console, disabled auto-lock and GUI-session unlocked keychain pass' 0 501 off 0 0
run_case 'wrong console user refuses' 1 502 off 0 0
run_case 'screen lock enabled refuses' 1 501 on 0 0
run_case 'GUI-session locked keychain refuses' 1 501 off 36 0
run_case 'keychain timeout refuses' 1 501 off 0 300
printf '%s passed, %s failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ] && [ "$pass" -eq 5 ]
