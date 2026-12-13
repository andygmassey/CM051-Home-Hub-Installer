#!/usr/bin/env bash
# Kill a synthetic walk during its third probe. The canonical record must first
# exist while the walk is live, then become an abnormal adjudication containing
# the completed verdicts and the unmeasured probe. No real box or store is used.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)" || exit 2
trap 'rm -rf "$WORK"' EXIT
PASS=0
FAIL=0
ok() { PASS=$((PASS + 1)); printf '  PASS  %s\n' "$1"; }
bad() { FAIL=$((FAIL + 1)); printf '  FAIL  %s\n' "$1" >&2; }
check() { if [ "$2" -eq 0 ]; then ok "$1"; else bad "$1"; fi; }

FAKE="$WORK/repo"
mkdir -p "$FAKE" "$WORK/home" "$WORK/store" "$WORK/bin"
cp -R "$ROOT/scripts" "$FAKE/scripts"
mkdir -p "$FAKE/walks"
rm -rf "$FAKE/scripts/box_walk_probes/probes"
mkdir -p "$FAKE/scripts/box_walk_probes/probes"
for p in alpha_probe beta_probe gamma_probe; do : > "$FAKE/scripts/box_walk_probes/probes/$p.sh"; done

cat > "$FAKE/scripts/box_walk_probes/run_box_walk.sh" <<'STUB'
#!/usr/bin/env bash
printf 'run\n' >> "$STUB_CALLS"
if [ "${STUB_NORMAL:-0}" = 1 ]; then
    printf 'RESULT\n  PASS        3\n  FAIL        0\n  CANNOT-RUN  0\n  BROKEN      0\n  ADVISORY    0\n  of          3 probes\n'
    exit 0
fi
printf 'alpha_probe\tPASS\t2026-01-01T00:00:00Z\t\tlive\n' >> "$OSTLER_PHASE1_VERDICTS"
if [ "${STUB_FAIL:-1}" = 1 ]; then
    printf 'beta_probe\tFAIL\t2026-01-01T00:00:01Z\tsynthetic failure\tlive\n' >> "$OSTLER_PHASE1_VERDICTS"
else
    printf 'beta_probe\tPASS\t2026-01-01T00:00:01Z\t\tlive\n' >> "$OSTLER_PHASE1_VERDICTS"
fi
printf '[gamma_probe]\n'
: > "$STUB_READY"
trap 'exit 143' TERM
while :; do sleep 1; done
STUB
chmod +x "$FAKE/scripts/box_walk_probes/run_box_walk.sh"

cat > "$WORK/bin/ssh" <<'SSH'
#!/usr/bin/env bash
[ -z "${SSH_DOWN:-}" ] || [ ! -e "$SSH_DOWN" ] || exit 255
cmd="${*: -1}"
case "$cmd" in
    *walk-artefact-version*) printf 'v9.9.9\n' ;;
esac
exit 0
SSH
chmod +x "$WORK/bin/ssh"

git -C "$FAKE" init -q || exit 2
git -C "$FAKE" add scripts || exit 2
git -C "$FAKE" -c user.name=Fixture -c user.email=fixture@example.invalid commit -qm fixture || exit 2
INSTRUMENT="$(git -C "$FAKE" rev-parse HEAD)"
ARTEFACT="$(printf 'synthetic aborted-walk artefact\n' | shasum -a 256 | awk '{print $1}')"
EXPECTED_BOX_FP="$(printf '%s' 'stub@example.invalid' | shasum -a 256 | cut -c1-16)"

cat > "$WORK/kill_mid_probe.py" <<'PY'
import os
import signal
import subprocess
import sys
import time

ready, record, output = sys.argv[1:4]
signal_name = sys.argv[4] if len(sys.argv) > 4 else "TERM"
with open(output, "wb") as out:
    proc = subprocess.Popen(
        ["bash", os.environ["FAKE"] + "/scripts/post_walk_qa.sh", "stub@example.invalid", "v9.9.9"],
        env=os.environ.copy(), stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
    )
    try:
        deadline = time.time() + 30
        initial = False
        while time.time() < deadline:
            if os.path.exists(ready) and os.path.exists(record):
                with open(record, encoding="utf-8") as f:
                    initial = "record_state\tIN_PROGRESS\n" in f.read()
                if initial:
                    break
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        if not initial:
            print("the in-progress record did not land before the third probe", file=sys.stderr)
            sys.exit(1)
        if os.environ.get("SSH_DOWN"):
            open(os.environ["SSH_DOWN"], "wb").close()
        os.killpg(proc.pid, getattr(signal, "SIG" + signal_name))
        rc = proc.wait(timeout=30)
        print("terminated walk rc=%s" % rc)
        expected_rc = 129 if signal_name == "HUP" else 143
        sys.exit(0 if rc == expected_rc else 1)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
PY

export FAKE HOME="$WORK/home" PATH="$WORK/bin:$PATH"
export OSTLER_WALK_STORE="$WORK/store" OSTLER_WALK_RECORD_DIR="$FAKE/walks"
export OSTLER_UNDER_TEST=1 OSTLER_WALK_STAGED_ARTEFACT_SHA256="$ARTEFACT"
export OSTLER_WALK_RUN_ID="synthetic-run-abort" STUB_CALLS="$WORK/runner-calls"
: > "$STUB_CALLS"
RECORD="$FAKE/walks/v9.9.9.tsv"
field() { awk -F'\t' -v k="$2" '$1 == k {print $2; exit}' "$1"; }
reset_record() {
    printf 'version\tv9.9.9\nverdict\tCLEAN\n' > "$RECORD"
    rm -f "$STUB_READY"
}

export STUB_READY="$WORK/ready.failed" SSH_DOWN="$WORK/down.failed"
reset_record
python3 "$WORK/kill_mid_probe.py" "$STUB_READY" "$RECORD" "$WORK/aborted.out"
ABORT_RC=$?
if [ "$ABORT_RC" -ne 0 ]; then cat "$WORK/aborted.out"; cat "$RECORD"; fi
check "TERM during a probe reaches the real post-walk recovery path" "$ABORT_RC"
[ "$(field "$RECORD" record_state)" = ABNORMAL ]
check "the killed walk has a final abnormal adjudication" $?
[ "$(field "$RECORD" verdict)" = FAILED ] && [ "$(field "$RECORD" qa_exit)" = 1 ]
check "a known failed probe is FAILED, never CLEAN" $?
[ "$(field "$RECORD" pass)" = 1 ] && [ "$(field "$RECORD" fail)" = 1 ] && [ "$(field "$RECORD" cannot_run)" = 1 ]
check "partial counts come from durable verdicts plus the unrun probe" $?
[ "$(field "$RECORD" failed_probe)" = beta_probe ] && [ "$(field "$RECORD" not_measured_probe)" = gamma_probe ]
check "known failure and unmeasured coverage are named" $?
[ "$(field "$RECORD" walk_id)" = synthetic-run-abort ] && [ "$(field "$RECORD" instrument_rev)" = "$INSTRUMENT" ]
check "run and instrument identity survive the kill" $?
[ "$(field "$RECORD" artefact_sha256)" = "$ARTEFACT" ] && [ "$(field "$RECORD" box_fp)" = "$EXPECTED_BOX_FP" ]
check "known artefact and box identity survive an unavailable box re-hash" $?
grep -q 'saved by ttywalk.*box could not remeasure' <<< "$(field "$RECORD" version_source)"
check "the saved version is not mislabelled as a fresh box measurement after the link drops" $?
[ "$(field "$RECORD" coverage_complete)" != yes ]
check "coverage is explicitly incomplete" $?
if grep -q 'stub@example.invalid' "$RECORD"; then
    bad "the public record contains a raw host"
elif grep -q "$WORK/home" "$RECORD"; then
    bad "the public record contains a raw home path"
else
    ok "the recovery record retains host and path privacy"
fi
if [ -n "$(find "$FAKE/walks" -name '*.tmp.*' -print -quit)" ]; then
    bad "an atomic temporary record was left as canonical clutter"
else
    ok "the canonical record was atomically renamed"
fi
bash "$ROOT/scripts/verify_walk_record.sh" v9.9.9 "$ARTEFACT" > "$WORK/gate.out" 2>&1
[ "$?" -ne 0 ]
check "the existing release gate refuses the abnormal record" $?

OSTLER_POST_WALK_QA="$FAKE/scripts/post_walk_qa.sh" \
    bash "$ROOT/scripts/record_walk.sh" --host stub@example.invalid --version v9.9.9 \
        --walk-verdict 2 --abnormal > "$WORK/record-walk.out" 2>&1
RECORD_JOIN_RC=$?
[ "$RECORD_JOIN_RC" -eq 0 ] && grep -q 'walk-record: RECORDED' "$WORK/record-walk.out" && \
    [ "$(field "$RECORD" record_state)" = ABNORMAL ]
check "record_walk accepts an explicit abnormal hand-off and lands the same canonical record" $?
[ "$(grep -c . "$STUB_CALLS")" = 1 ]
check "the abnormal hand-off recovers saved evidence without rerunning any probe" $?

export STUB_READY="$WORK/ready.partial" STUB_FAIL=0 OSTLER_WALK_RUN_ID="synthetic-run-partial"
export SSH_DOWN="$WORK/down.partial"
reset_record
python3 "$WORK/kill_mid_probe.py" "$STUB_READY" "$RECORD" "$WORK/partial.out" HUP > /dev/null
check "HUP during a probe reaches recovery without a known failure" $?
[ "$(field "$RECORD" verdict)" = PARTIAL ] && [ "$(field "$RECORD" qa_exit)" = 2 ] && [ "$(field "$RECORD" fail)" = 0 ]
check "an abnormal walk without a measured defect is PARTIAL, not FAILED or CLEAN" $?

PARTIAL_STATE=""
for _state in "$WORK/store"/v9.9.9-*.log.state; do
    if awk -F'\t' '$1=="run_id" && $2=="synthetic-run-partial" {found=1} END {exit !found}' "$_state"; then
        PARTIAL_STATE="$_state"
        break
    fi
done
[ -n "$PARTIAL_STATE" ] || exit 2
PARTIAL_LOG="$(awk -F'\t' '$1=="probe_log" {print $2; exit}' "$PARTIAL_STATE")"
cat > "$PARTIAL_LOG.manifest" <<'MANIFEST'
  FAIL  box-walk-beta_probe  synthetic manifest-only failure
        probe=beta_probe exit=1
MANIFEST
CALLS_BEFORE="$(grep -c . "$STUB_CALLS")"
OSTLER_POST_WALK_QA="$FAKE/scripts/post_walk_qa.sh" \
    bash "$ROOT/scripts/record_walk.sh" --host stub@example.invalid --version v9.9.9 \
        --walk-verdict 2 --abnormal > "$WORK/partial-manifest.out" 2>&1
[ "$?" -eq 0 ] && [ "$(field "$RECORD" verdict)" = FAILED ] && \
    [ "$(field "$RECORD" failed_probe)" = beta_probe ]
check "a partial manifest log contributes its named failure to the canonical adjudication" $?
grep -q 'interrupted before its closing summary' <<< "$(field "$RECORD" not_measured_coverage)"
check "unfinished manifest coverage is named rather than treated as complete" $?
[ "$(grep -c . "$STUB_CALLS")" = "$CALLS_BEFORE" ]
check "partial manifest recovery also runs no probe" $?

export STUB_NORMAL=1 OSTLER_WALK_RUN_ID="synthetic-run-normal"
export SSH_DOWN="$WORK/down.normal"
reset_record
env -u STUB_FAIL bash "$FAKE/scripts/post_walk_qa.sh" stub@example.invalid v9.9.9 > "$WORK/normal.out" 2>&1
NORMAL_RC=$?
[ "$NORMAL_RC" -eq 2 ] && [ "$(field "$RECORD" record_state)" = COMPLETED ] && [ "$(field "$RECORD" pass)" = 3 ]
check "a normal run replaces the in-progress record with its completed adjudication" $?
[ "$(field "$RECORD" coverage_complete)" = "yes; normal adjudication reached the end of the selected phases" ]
check "normal coverage is not marked incomplete by the recovery logic" $?

mkdir -p "$WORK/empty-store" "$WORK/empty-records"
env OSTLER_WALK_STORE="$WORK/empty-store" OSTLER_WALK_RECORD_DIR="$WORK/empty-records" \
    OSTLER_WALK_RUN_ID=synthetic-run-no-state OSTLER_POST_WALK_QA="$FAKE/scripts/post_walk_qa.sh" \
    bash "$ROOT/scripts/record_walk.sh" --host stub@example.invalid --version v9.9.9 \
        --walk-verdict 2 --abnormal > "$WORK/no-state.out" 2>&1
NO_STATE_RC=$?
[ "$NO_STATE_RC" -eq 2 ] && grep -q 'requires saved state matching' "$WORK/no-state.out" && \
    [ -z "$(find "$WORK/empty-records" -type f -print -quit)" ]
check "direct abnormal recording without saved state is CANNOT-RUN and creates no record" $?

mkdir -p "$WORK/wrong-run-records"
env OSTLER_WALK_RECORD_DIR="$WORK/wrong-run-records" \
    OSTLER_WALK_RUN_ID=synthetic-run-wrong OSTLER_POST_WALK_QA="$FAKE/scripts/post_walk_qa.sh" \
    bash "$ROOT/scripts/record_walk.sh" --host stub@example.invalid --version v9.9.9 \
        --walk-verdict 2 --abnormal > "$WORK/wrong-run.out" 2>&1
WRONG_RUN_RC=$?
[ "$WRONG_RUN_RC" -eq 2 ] && grep -q 'requires saved state matching' "$WORK/wrong-run.out" && \
    [ -z "$(find "$WORK/wrong-run-records" -type f -print -quit)" ]
check "a wrong run ID cannot bind another run's evidence or create a record" $?

sed '/^[[:space:]]*trap _post_walk_qa_on_exit EXIT$/d' "$FAKE/scripts/post_walk_qa.sh" > "$WORK/post.no-trap"
cp "$WORK/post.no-trap" "$FAKE/scripts/post_walk_qa.sh"
unset STUB_NORMAL
export STUB_FAIL=1 STUB_READY="$WORK/ready.control" OSTLER_WALK_RUN_ID="synthetic-run-control"
export SSH_DOWN="$WORK/down.control"
reset_record
python3 "$WORK/kill_mid_probe.py" "$STUB_READY" "$RECORD" "$WORK/control.out" > /dev/null 2>&1
CONTROL_RC=$?
CONTROL_STATE="$(field "$RECORD" record_state)"
[ "$CONTROL_RC" -eq 0 ] && [ "$CONTROL_STATE" = IN_PROGRESS ]
check "mutation control: removing the EXIT recovery leaves only IN_PROGRESS, so the test can detect the defect (rc=${CONTROL_RC}, state=${CONTROL_STATE:-absent})" $?

TTY_BLOCK="$WORK/tty-exit.sh"
awk '/^_ttywalk_on_exit\(\) \{$/{copy=1} copy{print} copy && /^\}$/{exit}' "$ROOT/scripts/ttywalk.sh" > "$TTY_BLOCK"
[ -s "$TTY_BLOCK" ] || exit 2
mkdir -p "$WORK/tty-repo/scripts"
cat > "$WORK/tty-repo/scripts/record_walk.sh" <<'TTYSTUB'
#!/usr/bin/env bash
printf '%s\n' "$*" > "$TTY_CALLS"
TTYSTUB
chmod +x "$WORK/tty-repo/scripts/record_walk.sh"
TTY_CALLS="$WORK/tty-calls"
export TTY_CALLS
(
    REPO_ROOT="$WORK/tty-repo"
    HOST=stub@example.invalid
    CANNOT_RUN=2
    WALK_LAUNCHED=1
    WALK_RECORD_ATTEMPTED=0
    NO_RECORD=0
    ARTEFACT_VERSION=9.9.9
    DMG_MNT=""
    LANG_STAGED=0
    say() { printf '%s\n' "$*"; }
    . "$TTY_BLOCK"
    _ttywalk_on_exit
)
grep -q -- '--abnormal' "$TTY_CALLS" && grep -q -- '--version v9.9.9' "$TTY_CALLS"
check "ttywalk's EXIT trap hands a launched, unrecorded walk to the abnormal recorder" $?
(
    REPO_ROOT="$WORK/tty-repo"
    HOST=stub@example.invalid
    CANNOT_RUN=2
    WALK_LAUNCHED=0
    WALK_RECORD_ATTEMPTED=0
    NO_RECORD=0
    ARTEFACT_VERSION=9.9.9
    DMG_MNT=""
    LANG_STAGED=0
    say() { printf '%s\n' "$*"; }
    . "$TTY_BLOCK"
    _ttywalk_on_exit
)
[ "$(wc -l < "$TTY_CALLS" | tr -d ' ')" = 1 ]
check "a walk that never launched does not fabricate an abnormal run record" $?

printf '\n%s passed, %s failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
