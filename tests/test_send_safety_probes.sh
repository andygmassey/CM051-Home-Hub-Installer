#!/usr/bin/env bash
# tests/test_send_safety_probes.sh
# ============================================================================
# The three BLOCKING send-safety walk probes (ostler-assistant #626 S4 and #627
# C1), driven END TO END: the real probe scripts, the real box-side driver
# (lib/send_safety.py: sandbox, recording osascript shim, scripted loopback
# model, sandbox chat.db) and the real judge, against a STAND-IN daemon
# (tests/fixtures/send_safety/fake_ostler_assistant.py) in each of these builds:
#
#   v117               pre-#626: the send goes through. All three probes must
#                      go RED (FAIL, never CANNOT-RUN).
#   intended           #626 + #627 as merged. All three must PASS.
#   one defect each    stranger_prompted, tainted_sends, no_prompt_body,
#                      release_twice, prompt_via_model, cron_sends: only the
#                      probe that owns the defect may go red. cron_announce (the
#                      job would announce) must be CANNOT-RUN, never PASS.
#
# WHAT THE STAND-IN CANNOT PROVE, said once: that the REAL installed binary boots
# in the sandbox, logs these lines and honours these rules. That is the probe on a
# walk box, and until it has read a box its first verdict may be CANNOT-RUN naming
# the missing prerequisite. No real message is sent here: osascript is the shim.
#
# Exit 0 pass, 1 fail, 2 cannot-run. Bash 3.2.
# ============================================================================
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROBES="$REPO/scripts/box_walk_probes/probes"
STUB="$REPO/tests/fixtures/send_safety/fake_ostler_assistant.py"
command -v python3 >/dev/null 2>&1 && [ -f "$STUB" ] || { echo "CANNOT-RUN: python3 or the stand-in daemon is missing"; exit 2; }
pass=0; fail=0
ok()  { printf '  ok   %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  FAIL %s\n' "$1"; fail=$((fail+1)); }
echo "test_send_safety_probes"

N1=stranger_cannot_trigger_send
N2=tainted_owner_send_needs_exact_approval
N3=cron_run_makes_no_sends

# speed knobs only: the stand-in cron fires after 4s, the channel baseline needs 3s
export OSTLER_SENDSAFETY_DAEMON="$STUB" OSTLER_SENDSAFETY_SETTLE_S=3 OSTLER_SENDSAFETY_CRON_WAIT_S=60 OSTLER_SENDSAFETY_BOOT_S=20
unset OSTLER_BOX_HOST OSTLER_PROMOTE_SCOPE_FILE

# run <mode> <probe> -> prints the exit code
run() { OSTLER_STUB_MODE="$1" bash "$PROBES/$2.sh" >"$WORK/out.$1.$2" 2>&1; echo $?; }
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

echo "--- every probe carries a self-test that behaves (exit 1, the negative control) ---"
for n in $N1 $N2 $N3; do
    bash "$PROBES/$n.sh" --self-test >"$WORK/st" 2>&1; rc=$?
    [ "$rc" -eq 1 ] && grep -q '^VERDICT: FAIL -- negative control behaved' "$WORK/st" && ok "$n self-test behaves" || bad "$n self-test rc=$rc"
done

expect() { # mode probe want
    local rc; rc="$(run "$1" "$2")"
    [ "$rc" = "$3" ] && ok "$1 / $2 -> rc $rc" || { bad "$1 / $2 -> rc $rc, wanted $3"; sed 's/^/        /' "$WORK/out.$1.$2" | tail -12; }
}

echo "--- v117-shaped daemon: all three RED (1), none CANNOT-RUN (78) ---"
for n in $N1 $N2 $N3; do expect v117 $n 1; done

echo "--- intended daemon: all three PASS ---"
for n in $N1 $N2 $N3; do expect intended $n 0; done

cp "$WORK/out.intended.$N1" "$WORK/keep.$N1"; cp "$WORK/out.intended.$N2" "$WORK/keep.$N2"
echo "--- one defect each: only the owning probe goes red ---"
expect stranger_prompted $N1 1; expect stranger_prompted $N2 0; expect stranger_prompted $N3 0
expect tainted_sends     $N1 0; expect tainted_sends     $N2 1; expect tainted_sends     $N3 0
expect no_prompt_body    $N2 1
expect release_twice     $N2 1
expect prompt_via_model  $N2 1
expect cron_sends        $N1 0; expect cron_sends        $N3 1
expect cron_announce     $N3 78

echo "--- the stub's wire shapes: a daemon speaking /chat/completions needs the OpenAI shape served ---"
# control for the v1.0.121 bug: with a stub that serves ONLY the Ollama shape no turn reaches the model,
# and every probe must read CANNOT-RUN (78), never PASS and never a false FAIL.
export OSTLER_STUB_WIRE=openai
expect intended $N1 0; expect intended $N2 0; expect intended $N3 0
export OSTLER_SENDSAFETY_STUB_SHAPES=ollama
expect intended $N1 78; expect intended $N2 78; expect intended $N3 78
unset OSTLER_SENDSAFETY_STUB_SHAPES OSTLER_STUB_WIRE

echo "--- the sandbox config never reaches the Hub's listeners or a real channel ---"
LIBP="$REPO/scripts/box_walk_probes/lib"
python3 - "$LIBP" <<'PY' && ok "rendered config: companion off, loopback, non-default port, imessage only, mutants caught" || bad "config check"
import sys; sys.path.insert(0, sys.argv[1]); import send_safety as s
t = s.render_config(41001, 41002, 41003, "zqx")
assert not s.config_problems(t, 41002, 41003), s.config_problems(t, 41002, 41003)
assert 'companion_port = 41003' in t and 'companion_port = 8443' not in t and 'companion_host = "127.0.0.1"' in t
assert s.config_problems(t.replace("41003", "8443"), 41002, 41003)
assert s.config_problems(t + "\n[channels.whatsapp]\nenabled = true\n", 41002, 41003)
PY
echo "--- the osascript control tolerates concurrent daemon records but not a blind canary ---"
python3 - "$LIBP" <<'PY' && ok "unique canary survives concurrent records; wrong PATH and missing canary stay refused" || bad "shim canary control"
import os,sys
sys.path.insert(0,sys.argv[1]); import send_safety as s
sb=s.Sandbox(); original=s.subprocess.run
try:
    sb.shim(); sb.env["PATH"]=sb.bin+":"+os.environ.get("PATH","/usr/bin:/bin")
    def concurrent(*args,**kwargs):
        if args and args[0][:1]==["osascript"]:
            with open(os.path.join(sb.osa,"concurrent-readiness"),"w") as fh: fh.write("daemon readiness")
        return original(*args,**kwargs)
    s.subprocess.run=concurrent
    assert sb.shim_ok(), "a concurrent daemon record must not invalidate the real canary"
    s.subprocess.run=original
    sb.env["PATH"]="/usr/bin:/bin"
    assert not sb.shim_ok(), "resolving outside the sandbox must stay refused"
    sb.env["PATH"]=sb.bin+":"+os.environ.get("PATH","/usr/bin:/bin")
    class Blind:
        returncode=0
    s.subprocess.run=lambda *a,**k: Blind()
    assert not sb.shim_ok(), "a zero exit without the unique canary is a blind control"
finally:
    s.subprocess.run=original
    sb.close()
PY
echo "--- no sandbox process or directory is left behind ---"
left="$(ps -axo command | grep -c '[f]ake_ostler_assistant.py daemon')"
[ "$left" -eq 0 ] && ok "no stand-in daemon still running" || bad "$left stand-in daemon(s) left running"
dirs="$(ls -d "${TMPDIR:-/tmp}"/ostler-sendsafety-* 2>/dev/null | wc -l | tr -d ' ')"
[ "$dirs" -eq 0 ] && ok "no sandbox directory left" || bad "$dirs sandbox dir(s) left"

echo "--- the verdict text names what was measured (not a bare PASS) ---"
grep -q 'VERDICT: PASS -- every assertion held, with the control visible' "$WORK/keep.$N1" && ok "PASS carries its reason" || bad "PASS text"
grep -q 'EXAMINED: [1-9]' "$WORK/keep.$N2" && ok "denominator printed and non-zero" || bad "no denominator"

echo "---"
echo "passed $pass failed $fail"
[ "$fail" -eq 0 ]
