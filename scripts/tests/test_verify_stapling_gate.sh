#!/usr/bin/env bash
# ============================================================================
# test_verify_stapling_gate.sh -- prove the stapling gate FIRES + is not a no-op.
#
# Per feedback_gate_must_prove_it_fires_not_just_compile: every gate PR needs
# negative-case tests proving the gate REJECTS violations, not just CI-green.
# A silent no-op gate is worse than no gate.
#
# STRATEGY
# --------
# We can't fabricate real notarisation tickets in a shell fixture, so we
# route the stapler invocation through the $STAPLER_CMD env var and
# inject a shim binary whose exit code is chosen per fixture path.
#
# Layout:
#   fixture/
#     Fake.dmg-mount/
#       OstlerInstaller.app/                       (outer wrapper)
#         Contents/Resources/
#           Ostler.app/                            (nested Hub)
#             Contents/Resources/ostler-payload/assistant-agent/
#               OstlerAssistant.app/                 (deep upgrade payload)
#           assistant-agent/OstlerAssistant.app/   (nested daemon)
#
# We create a shim that reads a `STAPLER_FAKE_STATE` file whose lines
# are `<path-substring> <exit-code>`; matching is first-substring-wins.
# This gives fine-grained control per test case: "make the daemon
# report unstapled, the rest pass" and so on.
# ============================================================================
set -uo pipefail    # NOT -e: we WANT to run all cases even when one fails.

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS_DIR="$(cd "${TESTS_DIR}/.." && pwd)"
GATE="${SCRIPTS_DIR}/verify_stapling.sh"

[[ -x "${GATE}" ]] || { echo "FIXTURE: chmod +x ${GATE}"; chmod +x "${GATE}"; }

TMP="$(mktemp -d -t verify_stapling_gate_XXXXXX)"
trap 'rm -rf "${TMP}"' EXIT

# ----- fixture DMG-mount ----------------------------------------------------
MOUNT="${TMP}/Fake.dmg-mount"
mkdir -p "${MOUNT}/OstlerInstaller.app/Contents/Resources/Ostler.app/Contents/Resources/ostler-payload/assistant-agent/OstlerAssistant.app"
mkdir -p "${MOUNT}/OstlerInstaller.app/Contents/Resources/assistant-agent/OstlerAssistant.app"

# ----- stapler shim ---------------------------------------------------------
# Reads STAPLER_FAKE_STATE. Each line is `<pattern> <rc>`.
# Pattern grammar:
#   `foo`   -- substring match (`*foo*`) -- catches all paths containing foo
#   `=foo`  -- exact-endswith match (`*foo`) -- ONLY paths ending in foo
# First match wins; default rc is 0 (stapled).
SHIM="${TMP}/fake_stapler.sh"
cat > "${SHIM}" <<'SHIM_EOF'
#!/usr/bin/env bash
target="${1:-}"
state="${STAPLER_FAKE_STATE:-}"
[[ -z "${state}" || ! -f "${state}" ]] && exit 0
while IFS=' ' read -r pattern rc; do
    [[ -z "${pattern}" ]] && continue
    if [[ "${pattern}" = "="* ]]; then
        suffix="${pattern#=}"
        case "${target}" in *"${suffix}") exit "${rc}" ;; esac
    else
        case "${target}" in *"${pattern}"*) exit "${rc}" ;; esac
    fi
done < "${state}"
exit 0
SHIM_EOF
chmod +x "${SHIM}"

PASS=0; FAIL=0
run_case() {
    local name="$1" state_file="$2" expected_rc="$3"
    printf '\n=== CASE: %s (expect rc=%s) ===\n' "${name}" "${expected_rc}"
    STAPLER_CMD="${SHIM}" STAPLER_FAKE_STATE="${state_file}" \
        "${GATE}" --mount "${MOUNT}"
    local rc=$?
    if [[ "${rc}" -eq "${expected_rc}" ]]; then
        printf 'PASS: %s (rc=%s)\n' "${name}" "${rc}"
        PASS=$((PASS+1))
    else
        printf 'FAIL: %s got rc=%s, expected %s\n' "${name}" "${rc}" "${expected_rc}" >&2
        FAIL=$((FAIL+1))
    fi
}

# --- CASE 1: everything stapled -> gate GREEN (rc 0) ------------------------
STATE1="${TMP}/state_all_stapled"
: > "${STATE1}"    # empty state => shim always returns 0
run_case "all stapled" "${STATE1}" 0

# --- CASE 2: Ostler.app unstapled (the actual #221 bug) -> gate RED (rc 1) --
STATE2="${TMP}/state_ostler_unstapled"
cat > "${STATE2}" <<EOF
/Ostler.app 65
EOF
run_case "Ostler.app unstapled (bug #221 shape)" "${STATE2}" 1

# --- CASE 3: OstlerAssistant.app unstapled -> gate RED ---------------------
STATE3="${TMP}/state_daemon_unstapled"
cat > "${STATE3}" <<EOF
OstlerAssistant.app 65
EOF
run_case "OstlerAssistant.app unstapled" "${STATE3}" 1

# --- CASE 4: only the OstlerInstaller.app OUTER unstapled -> gate RED ------
# Uses the `=` exact-endswith pattern so the shim ONLY marks the outer
# unstapled (nested apps' paths don't end in `/OstlerInstaller.app`).
STATE4="${TMP}/state_outer_unstapled_only"
cat > "${STATE4}" <<EOF
=/OstlerInstaller.app 65
EOF
run_case "outer OstlerInstaller.app unstapled (only)" "${STATE4}" 1

# --- CASE 5: multiple failures at once -> gate RED, both listed ------------
STATE5="${TMP}/state_multi_unstapled"
cat > "${STATE5}" <<EOF
/Ostler.app 65
OstlerAssistant.app 65
EOF
run_case "Ostler.app AND OstlerAssistant.app both unstapled" "${STATE5}" 1

# --- CASE 6: only the deep upgrade payload is invalid -> gate RED ------------
# The exact suffix leaves both the Hub and primary daemon green. A depth cap
# hides this app and therefore turns this required failure into a false pass.
STATE6="${TMP}/state_upgrade_payload_unstapled"
cat > "${STATE6}" <<EOF
=/ostler-payload/assistant-agent/OstlerAssistant.app 65
EOF
run_case "nested upgrade-payload assistant unstapled (only)" "${STATE6}" 1

# The production recipe must staple the payload while its parent can still be
# resealed. The control removes that one operation and must invalidate the order.
if python3 - "${SCRIPTS_DIR}/../gui/Makefile" <<'PY'
from pathlib import Path
import sys

makefile = Path(sys.argv[1]).read_text()
hub = makefile.split("notarise-hub:", 1)[1].split("\nnotarise-app:", 1)[0]
tokens = [
    'xcrun stapler staple "$$PAYLOAD_DAEMON"',
    'Sealing Ostler.app again around the stapled upgrade payload',
    'Notarising Ostler.app round 2 for its resealed CDHash',
]

def ordered(recipe):
    positions = [recipe.find(token) for token in tokens]
    return all(pos >= 0 for pos in positions) and positions == sorted(positions)

if not ordered(hub):
    print("FAIL: notarise-hub does not staple, reseal and re-notarise in order")
    sys.exit(1)
print("PASS: production notarise-hub staples the payload before the Hub round-2 seal")
mutant = hub.replace(tokens[0], "true  # CONTROL: payload staple removed", 1)
if ordered(mutant):
    print("FAIL: control with the payload staple removed still satisfies the order")
    sys.exit(1)
print("PASS: control without the payload staple is rejected")
apps = makefile.split("staple-apps:", 1)[1].split("\nnotarise-dmg:", 1)[0]
if "[expected-unstapled]" in apps or '[ "$$CHECKED" -ge 4 ]' not in apps:
    print("FAIL: staple-apps excludes a nested payload or lost its four-app denominator")
    sys.exit(1)
print("PASS: staple-apps validates every app with no nested-payload exclusion")
PY
then
    PASS=$((PASS+1))
else
    FAIL=$((FAIL+1))
fi

printf '\n============================================================\n'
printf 'Stapling-gate self-test: %d passed, %d failed\n' "${PASS}" "${FAIL}"
printf '============================================================\n'
exit "${FAIL}"
