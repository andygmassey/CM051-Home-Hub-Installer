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

# Execute the real notarise-hub recipe with synthetic signing tools. This catches
# recipe-line shell scoping, which a static ordered-token assertion cannot see.
RUNTIME_FIXTURE="${TMP}/notarise-runtime"
mkdir -p "${RUNTIME_FIXTURE}/bin" "${RUNTIME_FIXTURE}/state" "${RUNTIME_FIXTURE}/build"
RUNTIME_APP="${RUNTIME_FIXTURE}/Ostler.app"
RUNTIME_PAYLOAD="${RUNTIME_APP}/Contents/Resources/ostler-payload/assistant-agent/OstlerAssistant.app"
mkdir -p "${RUNTIME_PAYLOAD}"
STAPLE_OUTER="${RUNTIME_FIXTURE}/OstlerInstaller.app"
STAPLE_HUB="${STAPLE_OUTER}/Contents/Resources/Ostler.app"
STAPLE_PAYLOAD="${STAPLE_HUB}/Contents/Resources/ostler-payload/assistant-agent/OstlerAssistant.app"
STAPLE_PRIMARY="${STAPLE_OUTER}/Contents/Resources/assistant-agent/OstlerAssistant.app"
mkdir -p "${STAPLE_PAYLOAD}" "${STAPLE_PRIMARY}"
export STUB_LOG="${RUNTIME_FIXTURE}/operations"
export STUB_STATE="${RUNTIME_FIXTURE}/state"
cat > "${RUNTIME_FIXTURE}/bin/xcrun" <<'SHIM_EOF'
#!/usr/bin/env bash
set -u
case "${1:-}" in
    stapler)
        action="${2:-}"; target="${3:-}"
        key="$(printf '%s' "${target}" | shasum -a 256 | awk '{print $1}')"
        if [[ "${action}" = staple ]]; then
            printf 'staple:%s\n' "${target}" >> "${STUB_LOG}"
            : > "${STUB_STATE}/${key}"
            exit 0
        fi
        if [[ "${action}" = validate ]]; then
            printf 'validate:%s\n' "${target}" >> "${STUB_LOG}"
            [[ -f "${STUB_STATE}/${key}" ]]
            exit $?
        fi
        exit 64
        ;;
    notarytool)
        [[ "${2:-}" = submit ]] || exit 64
        for last in "$@"; do :; done
        printf 'notary:%s\n' "${3}" >> "${STUB_LOG}"
        printf '{"status":"Accepted","id":"synthetic"}\n'
        ;;
    *) exit 64 ;;
esac
SHIM_EOF
cat > "${RUNTIME_FIXTURE}/bin/codesign" <<'SHIM_EOF'
#!/usr/bin/env bash
set -u
for last in "$@"; do :; done
force=0
for arg in "$@"; do [[ "${arg}" = --force ]] && force=1; done
[[ "${force}" -eq 1 ]] && printf 'seal:%s\n' "${last}" >> "${STUB_LOG}"
[[ "${1:-}" = -dv ]] && printf 'TeamIdentifier=V95N2B8X7A\n'
exit 0
SHIM_EOF
cat > "${RUNTIME_FIXTURE}/bin/ditto" <<'SHIM_EOF'
#!/usr/bin/env bash
set -u
for last in "$@"; do :; done
: > "${last}"
SHIM_EOF
chmod +x "${RUNTIME_FIXTURE}/bin/xcrun" "${RUNTIME_FIXTURE}/bin/codesign" "${RUNTIME_FIXTURE}/bin/ditto"

run_notary_case() {
    local name="$1" source_mk="$2" expected_rc="$3"
    local target="${4:-notarise-hub}"
    local app="${5:-${RUNTIME_APP}}"
    local payload="${6:-${RUNTIME_PAYLOAD}}"
    local case_dir="${RUNTIME_FIXTURE}/${name}"
    local mk="${case_dir}/Makefile"
    mkdir -p "${case_dir}"
    cp "${source_mk}" "${mk}"
    cat >> "${mk}" <<'MAKE_EOF'
guard-local-cut:
	@:
check-tools:
	@:
MAKE_EOF
    : > "${STUB_LOG}"
    rm -f "${STUB_STATE}"/*
    PATH="${RUNTIME_FIXTURE}/bin:${PATH}" \
        make --no-print-directory -f "${mk}" "${target}" \
        OSTLER_APP_PATH="${RUNTIME_APP}" APP_PATH="${app}" \
        BUILD_DIR="${RUNTIME_FIXTURE}/build" \
        NOTARY_PROFILE=synthetic CODESIGN_ID=synthetic TEAM_ID=V95N2B8X7A \
        > "${case_dir}/make.log" 2>&1
    local make_rc=$?
    python3 - "${make_rc}" "${STUB_LOG}" "${app}" "${payload}" "${RUNTIME_FIXTURE}/build"
    local rc=$?
    if [[ "${rc}" -eq "${expected_rc}" ]]; then
        printf 'PASS: %s (validator rc=%s, make rc=%s)\n' "${name}" "${rc}" "${make_rc}"
        PASS=$((PASS+1))
    else
        printf 'FAIL: %s validator rc=%s, expected %s; make rc=%s\n' "${name}" "${rc}" "${expected_rc}" "${make_rc}" >&2
        /usr/bin/tail -n 30 "${case_dir}/make.log" >&2
        FAIL=$((FAIL+1))
    fi
}

run_notary_case "production-recipe" "${SCRIPTS_DIR}/../gui/Makefile" 0 <<'PY'
import sys
from pathlib import Path

make_rc = int(sys.argv[1])
operations = Path(sys.argv[2]).read_text().splitlines()
app, payload, build = sys.argv[3:]
required = [
    f"notary:{build}/Ostler-hub-notary.zip",
    f"staple:{payload}",
    f"seal:{app}",
    f"notary:{build}/Ostler-hub-notary-round2.zip",
    f"staple:{app}",
]
pos = -1
for token in required:
    try:
        pos = operations.index(token, pos + 1)
    except ValueError:
        print(f"FAIL: production recipe lacks ordered operation {token}")
        print(f"make rc={make_rc}; operations={operations}")
        sys.exit(1)
if make_rc != 0:
    print(f"FAIL: ordered operations present but make returned {make_rc}")
    sys.exit(1)
print("PASS: real recipe staples the payload between the two Hub notarisations")
PY

# Removing the Make-level binding must make the runtime proof fail. A separate
# shell-assignment experiment showed the backslash-joined recipe shares a shell,
# so that construction is not a valid negative control for this repair.
UNBOUND_MUTANT="${RUNTIME_FIXTURE}/unbound-control.mk"
python3 - "${SCRIPTS_DIR}/../gui/Makefile" "${UNBOUND_MUTANT}" <<'PY'
from pathlib import Path
import sys
text = Path(sys.argv[1]).read_text()
binding = next(line for line in text.splitlines() if line.startswith("notarise-hub: PAYLOAD_DAEMON ="))
text = text.replace(binding + "\n", "", 1)
text = text.replace("$(PAYLOAD_DAEMON)", "$$PAYLOAD_DAEMON")
Path(sys.argv[2]).write_text(text)
PY
run_notary_case "unbound-payload-control" "${UNBOUND_MUTANT}" 1 <<'PY'
import sys
from pathlib import Path
make_rc = int(sys.argv[1])
operations = Path(sys.argv[2]).read_text().splitlines()
payload = sys.argv[4]
if f"staple:{payload}" in operations:
    print("FAIL: unbound control unexpectedly stapled the payload")
    sys.exit(0)
print("CONTROL RED: removing the Make binding omitted the payload staple")
sys.exit(1)
PY

# Execute the real staple-apps target: the release-time payload is stapled, its
# parent Hub is resealed and re-notarised, then the outer installer follows.
run_notary_case "staple-apps-production" "${SCRIPTS_DIR}/../gui/Makefile" 0 staple-apps "${STAPLE_OUTER}" "${STAPLE_PAYLOAD}" <<'PY'
import sys
from pathlib import Path
make_rc = int(sys.argv[1])
operations = Path(sys.argv[2]).read_text().splitlines()
app, payload, build = sys.argv[3:]
hub = app + "/Contents/Resources/Ostler.app"
required = [
    f"staple:{payload}",
    f"seal:{hub}",
    f"notary:{build}/nested-parent-notary.zip",
    f"staple:{hub}",
    f"seal:{app}",
    f"notary:{build}/OstlerInstaller-notary-round2.zip",
    f"staple:{app}",
]
pos = -1
for token in required:
    try:
        pos = operations.index(token, pos + 1)
    except ValueError:
        print(f"FAIL: staple-apps lacks ordered operation {token}")
        print(f"make rc={make_rc}; operations={operations}")
        sys.exit(1)
if make_rc != 0:
    print(f"FAIL: ordered operations present but make returned {make_rc}")
    sys.exit(1)
print("PASS: staple-apps repairs the payload, parent Hub and outer installer in order")
PY

# Removing the parent seal must fail the runtime proof even if every ticket call
# still runs. This is the guard-bypassed-by-packaging regression.
PARENT_MUTANT="${RUNTIME_FIXTURE}/parent-reseal-control.mk"
python3 - "${SCRIPTS_DIR}/../gui/Makefile" "${PARENT_MUTANT}" <<'PY'
from pathlib import Path
import sys
text = Path(sys.argv[1]).read_text()
old = '--sign "$(CODESIGN_ID)" "$$NESTED_PARENT"'
assert text.count(old) == 1
Path(sys.argv[2]).write_text(text.replace(old, '--sign "$(CODESIGN_ID)" "$(APP_PATH)"', 1))
PY
run_notary_case "parent-reseal-control" "${PARENT_MUTANT}" 1 staple-apps "${STAPLE_OUTER}" "${STAPLE_PAYLOAD}" <<'PY'
import sys
from pathlib import Path
operations = Path(sys.argv[2]).read_text().splitlines()
app, payload = sys.argv[3:5]
hub = app + "/Contents/Resources/Ostler.app"
pos = -1
for token in [f"staple:{payload}", f"seal:{hub}"]:
    try:
        pos = operations.index(token, pos + 1)
    except ValueError:
        print("CONTROL RED: payload was stapled but its parent was not resealed")
        sys.exit(1)
print("FAIL: parent-reseal control unexpectedly resealed the Hub")
sys.exit(0)
PY

# The production recipe must staple the payload while its parent can still be
# resealed. The control removes that one operation and must invalidate the order.
if python3 - "${SCRIPTS_DIR}/../gui/Makefile" <<'PY'
from pathlib import Path
import sys

makefile = Path(sys.argv[1]).read_text()
hub = makefile.split("notarise-hub:", 1)[1].split("\nnotarise-app:", 1)[0]
tokens = [
    'xcrun stapler staple "$(PAYLOAD_DAEMON)"',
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
