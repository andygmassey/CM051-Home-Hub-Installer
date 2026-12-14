#!/usr/bin/env bash
# scripts/tests/test_full_walk_hands_screens_probe_write_mode.sh
# DMG #22 and the e13 v1.0.137 walk: the screens and L3 probes reported their
# measured synthetic-write arms NOT MEASURED because their write flags depended
# on the operator's shell. The runner owns both answers: a full run hands 1; a
# read-only run hands 0 and never trusts an inherited 1.
# Oracle: a stub probe records the env it was given. ARM 0 is the positive
# control (full run must record 1), so "0" elsewhere is not a stub that never ran.
# EXIT 0 pass, 1 fail, 2 CANNOT-RUN. BASH 3.2.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="${HERE}/../box_walk_probes"
[ -f "${SRC}/run_box_walk.sh" ] || { echo "CANNOT-RUN: no runner"; exit 2; }
WORK="$(mktemp -d)" || exit 78
trap 'rm -rf "$WORK"' EXIT
PASS=0; FAIL=0
ok()  { printf '  [PASS] %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  [FAIL] %s\n' "$1"; FAIL=$((FAIL+1)); }

SSHD="${WORK}/sshbin"; mkdir -p "$SSHD"
printf '#!/bin/sh\nprintf ABSENT\n' > "${SSHD}/ssh"; chmod +x "${SSHD}/ssh"

_stage() {
    local t="${WORK}/$1"
    cp -R "$SRC" "$t"; cp "$SRC/../bounded_step.sh" "${WORK}/bounded_step.sh"; rm -f "$t"/probes/*.sh
    cat > "$t/probes/stub_env.sh" <<EOS
#!/usr/bin/env bash
[ "\${1:-}" = "--self-test" ] && exit 1
printf '%s' "\${OSTLER_SCREENS_ALLOW_WRITE:-unset}" > "${t}/seen"
printf '%s' "\${OSTLER_NO_L3_ALLOW_WRITE:-unset}" > "${t}/seen_no_l3"
echo "VERDICT: PASS -- stub"
exit 0
EOS
    chmod +x "$t"/probes/*.sh
    for l in grounding_seed preference_seed conversation_seed usage_seed; do
        printf '%s_apply() { return 0; }\nGROUNDING_SEED_STATE=unrun\n' "$l" > "$t/lib/$l.sh"
    done
    printf 'wiki_summaries_wait() { WIKI_WAIT_STATE=unrun; WIKI_WAIT_DETAIL=""; return 0; }\n' > "$t/lib/wiki_summaries_wait.sh"
    printf '%s' "$t"
}
_runargs() {
    local t="$1"; shift
    ( cd "$t" && PATH="${SSHD}:${PATH}" OSTLER_BOX_HOST=fake.invalid \
        perl -e 'alarm 120; exec @ARGV' bash ./run_box_walk.sh "$@" ) > "$t/out.txt" 2>&1
}
_seen() { cat "$1/$2" 2>/dev/null || printf 'NEVER-RAN'; }
_check_arm() {
    local t="$1" label="$2" want="$3" got=""
    got="$(_seen "$t" seen)"
    [ "$got" = "$want" ] && ok "$label: screens write flag $want" || bad "$label: screens saw '$got', want $want"
    got="$(_seen "$t" seen_no_l3)"
    [ "$got" = "$want" ] && ok "$label: L3 write flag $want" || bad "$label: L3 saw '$got', want $want"
}

t="$(_stage full)"; _runargs "$t"
_check_arm "$t" "arm 0 full run" 1

t="$(_stage only)"; _runargs "$t" --only stub_env
_check_arm "$t" "arm 1 --only read-only" 0

t="$(_stage onlyw)"; _runargs "$t" --only stub_env --allow-writes
_check_arm "$t" "arm 2 --only --allow-writes" 1

t="$(_stage ro)"; ( cd "$t" && OSTLER_SCREENS_ALLOW_WRITE=1 OSTLER_NO_L3_ALLOW_WRITE=1 PATH="${SSHD}:${PATH}" OSTLER_BOX_HOST=fake.invalid perl -e 'alarm 120; exec @ARGV' bash ./run_box_walk.sh --read-only ) > "$t/out.txt" 2>&1
_check_arm "$t" "arm 3 --read-only ignores inherited 1" 0

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
