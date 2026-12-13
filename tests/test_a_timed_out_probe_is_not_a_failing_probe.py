#!/usr/bin/env python3
"""A probe that exceeded its cap was reported as FAIL. It measured nothing.

WHY THIS EXISTS. MEASURED 2026-09-06, on the first run of this manifest against
a live box. `assistant_answers_grounded` was 1 of 12 FAILs, reported as:

    FAIL  box-walk-assistant-answers-grounded
          probe invocation failed: Command '[...]' timed out

Re-run directly with no cap, the same probe on the same box COMPLETES and
returns a precise, actionable verdict:

    asked #1: no_tool_call
    asked #2: memory_only
    asked #3: grounded
    VERDICT: 2 of 3 questions COMPLETED without reaching the customer's own data

So the cap replaced a diagnosis with an instrument error, and the summary line
counted it beside genuine defects. A probe that drives a real conversation over
a websocket against a local model is legitimately slow; the cap is right for a
probe that greps a file and wrong for that one.

CANNOT-RUN was ALREADY a first-class status in this file -- rendered, counted
separately, and excluded from the "ran" denominator. This arm simply never
used it.

THE DISTINCTION THAT MUST SURVIVE: a probe that is NOT ON DISK is still a FAIL.
The row names a runtime proof that does not exist, and that is a defect. Only
"it ran and did not finish" is CANNOT-RUN.

THREE STATES. 0 pass, 1 fail, 2 cannot-run.
"""
import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
SUBJECT = REPO / "scripts" / "verify_cut_manifest.py"

PASS = FAIL = 0


def ok(msg):
    global PASS
    PASS += 1
    print(f"  [PASS] {msg}")


def bad(msg):
    global FAIL
    FAIL += 1
    print(f"  [FAIL] {msg}")


def cant(msg):
    print(f"CANNOT-RUN: {msg}", file=sys.stderr)
    sys.exit(2)


if not SUBJECT.is_file():
    cant(f"no verify_cut_manifest.py at {SUBJECT}")

spec = importlib.util.spec_from_file_location("vcm", SUBJECT)
vcm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vcm)

work = pathlib.Path(tempfile.mkdtemp())
probe_dir = work / "scripts" / "box_walk_probes" / "probes"
probe_dir.mkdir(parents=True)


def write_probe(name: str, body: str) -> None:
    p = probe_dir / f"{name}.sh"
    p.write_text(body)
    p.chmod(0o755)


# A probe that cannot finish inside the cap, and one that finishes instantly.
write_probe("sleeper", "#!/bin/bash\nsleep 30\nexit 0\n")
write_probe("quick", "#!/bin/bash\necho 'VERDICT: PASS'\nexit 0\n")

ctx = {"cm051_dir": work}


def run(probe_name):
    entry = {"id": f"row-{probe_name}", "title": "t", "proof": {"probe": probe_name}}
    return vcm.check_box_walk_probe(entry, ctx)


# The primitive SKIPs unless the box env var is set, so set it: we are testing
# the invocation path, not the box.
os.environ["OSTLER_BOX_HOST"] = "probe@example.invalid"

# A non-PASS row now writes its full stdout/stderr to an evidence file (see
# _write_box_walk_evidence in verify_cut_manifest.py). Pointed at this test's
# own tmp dir, not the real ~/.ostler/walks/evidence -- an unset override
# would leave real files behind in whoever's home directory runs this test.
os.environ["OSTLER_BOX_WALK_EVIDENCE_DIR"] = str(work / "evidence")

# Squeeze the cap so "slow" is reachable in a test rather than in three minutes.
_original_cap = vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS
vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS = 2

print("== a probe that could not finish is CANNOT-RUN, not FAIL ==")

r = run("sleeper")
if r.status == "CANNOT-RUN":
    ok("a probe killed at the cap reports CANNOT-RUN")
elif r.status == "FAIL":
    bad("a probe killed at the cap still reports FAIL -- it is counted beside real defects "
        "and its diagnosis is replaced by an instrument error")
else:
    bad(f"a probe killed at the cap reports {r.status!r}")

if "NOTHING was measured" in (r.detail or ""):
    ok("the detail says NOTHING was measured, so the row cannot be read as a verdict")
else:
    bad("the detail does not say the probe measured nothing")

if "BOX_WALK_PROBE_TIMEOUT_SECONDS" in (r.detail or "") and "2" in (r.detail or ""):
    ok("the detail names the cap it exceeded, so the next reader can raise it or re-run uncapped")
else:
    bad("the detail does not name the cap that killed it")

print("== CONTROL: the statuses are not universal ==")

r = run("quick")
if r.status == "PASS":
    ok("CONTROL: a probe that exits 0 inside the cap still PASSES, so CANNOT-RUN above is a "
       "measurement and not a blanket")
else:
    bad(f"CONTROL: a fast passing probe reports {r.status!r} ({r.detail!r})")

print("== a probe that is NOT ON DISK is still a FAIL, and must not be softened ==")

r = run("no_such_probe_anywhere")
if r.status == "FAIL":
    ok("an unregistered probe FAILs: the row names a runtime proof that does not exist")
else:
    bad(f"an unregistered probe reports {r.status!r} -- softening this would let a row "
        f"claim a proof it never had")

print("== MUST-MISS: the old single-except would score the timeout as FAIL ==")

# Prove the arm can fail: run the sleeper through a stand-in that reproduces the
# pre-fix handler. If this does NOT report FAIL, the arms above prove nothing
# about the change.
try:
    subprocess.run(["/bin/bash", str(probe_dir / "sleeper.sh")],
                   capture_output=True, check=False, timeout=2)
    bad("MUST-MISS: the sleeper did not time out at a 2s cap, so the timeout arms above "
        "never exercised a timeout")
except subprocess.TimeoutExpired:
    ok("MUST-MISS: the sleeper genuinely exceeds a 2s cap, so the arms above exercised a real "
       "timeout rather than a fast error")

vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS = _original_cap

# ============================================================================
# people_count_agreement's timeout SCALES WITH THE POPULATION.
#
# WHY THIS EXISTS. MEASURED: the customer's address book is about 8700 people.
# The flat cap above was sized for the largest book anyone had walked, about
# 1800, and people_count_agreement reported CANNOT-RUN against the real book --
# "exceeded BOX_WALK_PROBE_TIMEOUT_SECONDS", the exact instrument-error shape
# the arms above already guard for assistant_answers_grounded. A probe whose
# own internal wait (_await_converge, up to CONVERGE_WAIT_S plus
# STABILITY_WAIT_S) is bounded by the SAME install-time convergence install.sh
# measures at K=0.7 s/person needs a cap that scales the same way, not a
# bigger flat guess.
# ============================================================================

print()
print("== people_count_agreement's timeout scales with the population (#K derivation) ==")

floor_s = vcm.PEOPLE_COUNT_AGREEMENT_TIMEOUT_FLOOR_SECONDS
baseline = vcm.PEOPLE_COUNT_AGREEMENT_TIMEOUT_BASELINE_PERSONS
ceiling_s = vcm.PEOPLE_COUNT_AGREEMENT_TIMEOUT_CEILING_SECONDS

t_unreadable = vcm._people_count_agreement_timeout_seconds(None)
if t_unreadable == floor_s:
    ok(f"an unreadable count takes the floor ({floor_s}s), never a generous guess")
else:
    bad(f"an unreadable count computed {t_unreadable}s, not the floor {floor_s}s")

t_baseline = vcm._people_count_agreement_timeout_seconds(baseline)
if t_baseline == floor_s:
    ok(f"at the baseline ({baseline} persons, the largest book ever walked), the budget is "
       f"still the floor -- no scaling below the size that was already known to fit")
else:
    bad(f"at the baseline the budget computed {t_baseline}s, not the floor {floor_s}s")

# THE REAL BOOK. K = 0.7 s/person (7/10), install.sh's own measured value
# (0.504 s/person measured on 1822 persons / 919s, with install.sh's stated
# 1.5x margin) -- reused rather than re-derived, because this probe waits on
# the IDENTICAL identity-resolver convergence install.sh already measured.
persons_real = 8700
t_real = vcm._people_count_agreement_timeout_seconds(persons_real)
expected_minimum = floor_s + (persons_real - baseline) * 7 // 10

# THE PROBE'S OWN FIXED WAIT FLOOR: CONVERGE_WAIT_S(1800 default) +
# STABILITY_WAIT_S(300 default). A budget for 8700 real people that is not
# even past this fixed floor could not have been the intended fix.
probe_own_floor = 1800 + 300
if t_real > probe_own_floor:
    ok(f"8700 persons -> {t_real}s, past the probe's own fixed "
       f"CONVERGE_WAIT_S+STABILITY_WAIT_S floor ({probe_own_floor}s)")
else:
    bad(f"8700 persons -> {t_real}s, at or under the probe's own fixed wait floor "
        f"({probe_own_floor}s) -- this would still time out on the real book")

if t_real >= expected_minimum:
    ok(f"8700 persons -> {t_real}s, at least the K-derived minimum {expected_minimum}s "
       f"(floor {floor_s}s + {persons_real - baseline} persons past baseline * 7/10)")
else:
    bad(f"8700 persons -> {t_real}s, BELOW the K-derived minimum {expected_minimum}s -- "
        f"the budget is smaller than the work a large book implies")

if t_real > vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS:
    ok(f"the scaled budget ({t_real}s) exceeds the flat cap ({vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s) "
       f"that killed the real walk")
else:
    bad(f"the scaled budget ({t_real}s) does not exceed the flat cap -- the real defect "
        f"would still reproduce")

t_huge = vcm._people_count_agreement_timeout_seconds(50_000_000)
if t_huge == ceiling_s:
    ok(f"an absurd population clamps at the ceiling ({ceiling_s}s) rather than growing without bound")
else:
    bad(f"an absurd population computed {t_huge}s, not the ceiling {ceiling_s}s")

print("== MUST-MISS: a formula that ignores persons (the pre-fix shape) fails the K-derived-minimum arm ==")

# A mutant standing in for "the budget was bumped to a bigger flat number"
# rather than actually scaled -- the launch directive's own warning ("do not
# simply multiply the number until it passes"). If this mutant still clears
# the K-derived-minimum check above, that check proves nothing.
_mutant_flat_bigger = max(floor_s, 3000)  # "just raise the constant" -- still population-blind
if _mutant_flat_bigger < expected_minimum:
    ok(f"MUST-MISS: a flat-bigger-number mutant ({_mutant_flat_bigger}s) is BELOW the "
       f"K-derived minimum ({expected_minimum}s) for 8700 persons, so the arm above would "
       f"have caught it")
else:
    bad(f"MUST-MISS: a flat-bigger-number mutant ({_mutant_flat_bigger}s) still clears the "
        f"K-derived minimum ({expected_minimum}s) -- the check above cannot tell a real "
        f"per-person scaling from a bigger guess")

print("== end-to-end: check_box_walk_probe uses the scaled timeout for THIS probe, and only this probe ==")

captured = {}


class _FakeCompleted:
    returncode = 0
    stdout = b"VERDICT: PASS -- ok\n"
    stderr = b""


def _fake_run(args, capture_output=True, check=False, timeout=None):
    captured["timeout"] = timeout
    return _FakeCompleted()


write_probe("people_count_agreement", "#!/bin/bash\necho 'VERDICT: PASS'\nexit 0\n")
write_probe("some_other_probe", "#!/bin/bash\necho 'VERDICT: PASS'\nexit 0\n")

_orig_subprocess_run = subprocess.run
_orig_people_count_for_timeout = vcm._people_count_for_timeout
vcm._people_count_for_timeout = lambda cm051_dir: persons_real   # no real ssh in a test

vcm.subprocess.run = _fake_run
try:
    r = run("people_count_agreement")
finally:
    vcm.subprocess.run = _orig_subprocess_run

expected_scaled = vcm._people_count_agreement_timeout_seconds(persons_real)
if captured.get("timeout") == expected_scaled:
    ok(f"check_box_walk_probe invoked people_count_agreement with the population-scaled "
       f"timeout ({captured.get('timeout')}s for {persons_real} persons)")
else:
    bad(f"check_box_walk_probe invoked the probe with timeout={captured.get('timeout')!r}, "
        f"expected the scaled {expected_scaled}s")

captured.clear()
vcm.subprocess.run = _fake_run
try:
    run("some_other_probe")
finally:
    vcm.subprocess.run = _orig_subprocess_run
vcm._people_count_for_timeout = _orig_people_count_for_timeout

if captured.get("timeout") == vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS:
    ok("CONTROL: an unrelated probe still takes the flat BOX_WALK_PROBE_TIMEOUT_SECONDS, so "
       "the per-probe budgets are scoped to the probes that declare one and do not leak")
else:
    bad(f"CONTROL: an unrelated probe took timeout={captured.get('timeout')!r}, expected the "
        f"flat {vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s -- the scaling leaked to a probe it "
        f"should not touch")

print("== REAL TIMING: unfixed vs fixed, against an actual clock (small durations standing in "
      "for the real ~117-minute wait 8700 persons implies) ==")

# A probe that outlasts a small, population-blind cap but fits comfortably
# under an explicit stand-in for the scaled one. 2.5s here plays the role
# ~117 minutes plays against the real ~600s flat cap.
write_probe("people_count_agreement", "#!/bin/bash\nsleep 2.5\necho 'VERDICT: PASS'\nexit 0\n")

_orig_scale_fn = vcm._people_count_agreement_timeout_seconds
_orig_flat_cap = vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS
vcm._people_count_for_timeout = lambda cm051_dir: persons_real

# UNFIXED: reproduce the pre-fix shape exactly -- the per-probe formula is not
# consulted at all, every probe (this one included) takes the flat cap, and
# the flat cap is sized the way BOX_WALK_PROBE_TIMEOUT_SECONDS was sized
# before this fix: for the largest book ever walked, not the real one.
vcm._people_count_agreement_timeout_seconds = lambda persons: vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS
vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS = 1
r_unfixed = run("people_count_agreement")
if r_unfixed.status == "CANNOT-RUN":
    ok(f"UNFIXED: a population-blind cap kills the probe before it can finish "
       f"(status={r_unfixed.status})")
else:
    bad(f"UNFIXED arm did not reproduce the timeout (status={r_unfixed.status}) -- the "
        f"demonstration proves nothing")

# FIXED: restore the real per-probe formula. OSTLER_BOX_WALK_PEOPLE_COUNT_TIMEOUT_SECONDS
# is the explicit override the fix itself ships (same "the env override still
# wins" rule install.sh's own converge budget follows); used here only to keep
# this arm's real sleep short, standing in for the ~7030s the formula itself
# already proved it computes for 8700 persons above.
vcm._people_count_agreement_timeout_seconds = _orig_scale_fn
vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS = _orig_flat_cap
os.environ["OSTLER_BOX_WALK_PEOPLE_COUNT_TIMEOUT_SECONDS"] = "5"
try:
    r_fixed = run("people_count_agreement")
finally:
    os.environ.pop("OSTLER_BOX_WALK_PEOPLE_COUNT_TIMEOUT_SECONDS", None)
    vcm._people_count_for_timeout = _orig_people_count_for_timeout

if r_fixed.status == "PASS":
    ok(f"FIXED: the same probe, the same {persons_real}-person book, completes under the "
       f"population-scaled budget (status={r_fixed.status})")
else:
    bad(f"FIXED arm did not pass (status={r_fixed.status}, detail={r_fixed.detail!r})")

# ---------------------------------------------------------------------------
# #1601's OWN PROBE: assistant_answers_grounded inherited the FLAT cap.
#
# The timeout arm above fixed the misreporting (FAIL -> CANNOT-RUN). It did
# not fix the cause. This probe's own file declares a 420s per-turn ceiling
# and a 3-question battery, and its own runtime note draws the conclusion:
# "The default battery of 3 is therefore up to ~15 minutes". 15 minutes is
# 900s against a flat cap of 600s, so the probe's DOCUMENTED worst case did
# not fit its cap and a slow-but-normal walk was guaranteed to lose it.
#
# These arms check the derived budget, and every input is read from the probe
# file rather than asserted here, so the test cannot drift from the probe.
# ---------------------------------------------------------------------------
print()
print("--- #1601: the grounded probe's cap is derived from its own file ---")

_turns, _per_turn = vcm._assistant_grounded_declarations(REPO)

if isinstance(_turns, int) and _turns > 0:
    ok(f"the battery was READ from the probe file ({_turns} questions), not assumed")
else:
    bad(f"could not read the battery from the probe file (got {_turns!r}); "
        f"every arm below would be running on the floor instead of a measurement")

if _per_turn == 420:
    ok(f"the per-turn ceiling was READ from the probe file ({_per_turn}s)")
else:
    bad(f"per-turn ceiling read as {_per_turn!r}, expected the probe's declared 420")

_derived = vcm._assistant_answers_grounded_timeout_seconds(_turns, _per_turn)

# THE DEFECT, stated as an inequality rather than a number: the probe's own
# documented worst case must fit inside its cap.
_probe_worst_case = 900   # the probe file's own "up to ~15 minutes"
if vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS < _probe_worst_case:
    ok(f"PRE-FIX SHAPE CONFIRMED: the flat cap ({vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s) is "
       f"SMALLER than the probe's own documented worst case ({_probe_worst_case}s), which "
       f"is why it could not fit")
else:
    bad(f"the flat cap is {vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s, no longer smaller than the "
        f"probe's documented {_probe_worst_case}s -- this arm no longer describes the tree")

if _derived >= _probe_worst_case:
    ok(f"the derived cap ({_derived}s) fits the probe's own documented worst case")
else:
    bad(f"the derived cap ({_derived}s) is still below the probe's documented "
        f"{_probe_worst_case}s")

if _derived > vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS:
    ok(f"and it is larger than the flat cap it replaces "
       f"({_derived}s > {vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s)")
else:
    bad(f"the derived cap did not raise anything ({_derived}s vs flat "
        f"{vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s)")

# The formula, driven directly with no filesystem behind it.
if vcm._assistant_answers_grounded_timeout_seconds(3, 420) == 3 * 420 + 420 + 120:
    ok("the formula is (battery + 1 seeded) * per-turn + overhead, driven directly")
else:
    bad(f"formula mismatch: got {vcm._assistant_answers_grounded_timeout_seconds(3, 420)}")

# AN UNREADABLE PROBE TAKES THE FLOOR, never a generous guess.
if vcm._assistant_answers_grounded_timeout_seconds(None, None) == \
        vcm.ASSISTANT_GROUNDED_TIMEOUT_FLOOR_SECONDS:
    ok("CONTROL: an unreadable probe takes the FLOOR, not a guess in the generous direction")
else:
    bad("an unreadable probe did not take the floor")

# THE ENV THE PROBE ITSELF READS MUST MOVE THE CAP, or a walk that lengthens
# every turn re-creates the defect at the new value.
os.environ["OSTLER_PROBE_CHAT_TIMEOUT"] = "900"
try:
    _raised = vcm._assistant_answers_grounded_timeout_seconds(3, 420)
finally:
    os.environ.pop("OSTLER_PROBE_CHAT_TIMEOUT", None)
if _raised == 4 * 900 + 120:
    ok(f"CONTROL: raising OSTLER_PROBE_CHAT_TIMEOUT moves the cap with it ({_raised}s), "
       f"so the defect cannot reappear at a longer per-turn ceiling")
else:
    bad(f"the cap ignored OSTLER_PROBE_CHAT_TIMEOUT (got {_raised}s)")

# MUST-MISS: the ceiling clamps, so an absurd declaration cannot buy an
# unbounded budget.
if vcm._assistant_answers_grounded_timeout_seconds(10_000, 420) == \
        vcm.ASSISTANT_GROUNDED_TIMEOUT_CEILING_SECONDS:
    ok("MUST-MISS: an absurd battery is clamped at the ceiling, not granted a boundless cap")
else:
    bad("the ceiling did not clamp an absurd battery")

# And the other probes must be UNAFFECTED: this is a per-probe cap, not a
# global raise. A change that quietly lengthened every probe would be a
# different and worse defect.
if vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS == 600:
    ok("CONTROL: the flat cap every other probe uses is untouched at 600s")
else:
    bad(f"the flat cap changed to {vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s; this was meant to "
        f"be per-probe, not a global raise")

# END TO END, because a correct formula that nothing calls is the defect this
# whole board is about. Drive check_box_walk_probe itself and read the timeout
# it actually handed to subprocess.run.
#
# The fixture probe carries the SAME two declarations the real one does, so the
# reader is exercised against a realistic file rather than being handed numbers
# directly. check_box_walk_probe resolves the probe from ctx["cm051_dir"], which
# is this test's tmp tree, so the declarations must live there.
# ⚠️ THE FIXTURE CARRIES THE SHAPE THE REAL PROBE SHIPS, tabs and all. Since
# #1125 each row is "<question>\t<store set>" and the heredoc is UNQUOTED so
# ${_TOOL_REGISTRY} expands on the box. A fixture still carrying the old quoted
# single-column form would keep this arm green while the reader had stopped
# matching the shipped file -- which is exactly what happened, and it was the
# read-the-real-probe arm below that caught it, not this one.
write_probe("assistant_answers_grounded", """#!/bin/bash
CHAT_TIMEOUT="${OSTLER_PROBE_CHAT_TIMEOUT:-420}"
_TOOL_REGISTRY='pwg_overview pwg_people pwg_person_timeline pwg_preferences pwg_knowledge_search pwg_decisions pwg_topics pwg_commitments'
_questions() {
    cat <<QEOF
What do you know about me?\t${_TOOL_REGISTRY}
What are my interests?\tpwg_preferences
Who have I been in contact with recently?\tpwg_people pwg_person_timeline
QEOF
}
echo 'VERDICT: PASS'
exit 0
""")

_fx_turns, _fx_per_turn = vcm._assistant_grounded_declarations(work)
if _fx_turns == 3 and _fx_per_turn == 420:
    ok("the reader recovers both declarations from a probe file on disk (3 turns, 420s)")
else:
    bad(f"the reader got turns={_fx_turns!r} per_turn={_fx_per_turn!r} from the fixture")

_fx_expected = vcm._assistant_answers_grounded_timeout_seconds(_fx_turns, _fx_per_turn)
captured.clear()
vcm.subprocess.run = _fake_run
try:
    run("assistant_answers_grounded")
finally:
    vcm.subprocess.run = _orig_subprocess_run

if captured.get("timeout") == _fx_expected:
    ok(f"check_box_walk_probe invoked assistant_answers_grounded with the DERIVED timeout "
       f"({captured.get('timeout')}s), not the flat {vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s")
else:
    bad(f"check_box_walk_probe invoked it with timeout={captured.get('timeout')!r}, expected "
        f"the derived {_fx_expected}s -- the budget is computed and not used")

# MUST-FAIL on that very arm: a probe file with NO declarations must fall to
# the floor, so the arm above cannot pass just because any number was plumbed.
write_probe("assistant_answers_grounded", "#!/bin/bash\necho 'VERDICT: PASS'\nexit 0\n")
captured.clear()
vcm.subprocess.run = _fake_run
try:
    run("assistant_answers_grounded")
finally:
    vcm.subprocess.run = _orig_subprocess_run
if captured.get("timeout") == vcm.ASSISTANT_GROUNDED_TIMEOUT_FLOOR_SECONDS:
    ok(f"MUST-FAIL: a probe declaring nothing falls to the floor "
       f"({vcm.ASSISTANT_GROUNDED_TIMEOUT_FLOOR_SECONDS}s), so the arm above reads real "
       f"declarations rather than any plumbed constant")
else:
    bad(f"an undeclared probe took timeout={captured.get('timeout')!r}, expected the floor "
        f"{vcm.ASSISTANT_GROUNDED_TIMEOUT_FLOOR_SECONDS}s")

print()
print("--- walk126: data_conservation's cap is its own collect budget plus a margin ---")
for _k in ("OSTLER_CONSERVATION_COLLECT_BUDGET_S", "OSTLER_BOX_WALK_DATA_CONSERVATION_TIMEOUT_SECONDS"):
    os.environ.pop(_k, None)
# Run first, and read the margin with a default, so this arm goes RED (not a crash) on a tree without the fix:
# there check_box_walk_probe hands data_conservation the flat 600 s.
_DC_MARGIN = getattr(vcm, "DATA_CONSERVATION_TIMEOUT_MARGIN_SECONDS", 300)
# END TO END: check_box_walk_probe must hand the derived cap to subprocess.run.
write_probe("data_conservation", '#!/bin/bash\nDC_BUDGET_S="${OSTLER_CONSERVATION_COLLECT_BUDGET_S:-1800}"\necho "VERDICT: PASS"\nexit 0\n')
captured.clear()
vcm.subprocess.run = _fake_run
try:
    run("data_conservation")
finally:
    vcm.subprocess.run = _orig_subprocess_run
if captured.get("timeout") == 1800 + _DC_MARGIN:
    ok(f"check_box_walk_probe invoked data_conservation with the derived timeout "
       f"({captured.get('timeout')}s), not the flat {vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS}s")
else:
    bad(f"check_box_walk_probe invoked data_conservation with timeout={captured.get('timeout')!r}, "
        f"expected {1800 + _DC_MARGIN}s")
_dc_declared = vcm._data_conservation_declared_budget(REPO)
if isinstance(_dc_declared, int) and _dc_declared > 0:
    ok(f"the collect budget was READ from the real probe file ({_dc_declared}s)")
else:
    bad(f"could not read the collect budget from the probe file (got {_dc_declared!r})")
_dc_cap = vcm._data_conservation_timeout_seconds(_dc_declared)
if isinstance(_dc_declared, int) and _dc_cap > _dc_declared:
    ok(f"the cap ({_dc_cap}s) is above the probe's own budget ({_dc_declared}s), so the probe's "
       f"CANNOT-RUN-BUDGET fires first and phase 2 never kills it mid-collect")
else:
    bad(f"the cap ({_dc_cap}s) does not clear the probe's own budget ({_dc_declared!r}s)")
os.environ["OSTLER_CONSERVATION_COLLECT_BUDGET_S"] = "5400"
try:
    _dc_raised = vcm._data_conservation_timeout_seconds(_dc_declared)
finally:
    os.environ.pop("OSTLER_CONSERVATION_COLLECT_BUDGET_S", None)
if _dc_raised == 5400 + vcm.DATA_CONSERVATION_TIMEOUT_MARGIN_SECONDS:
    ok(f"CONTROL: the walk's raised collect budget (5400s) moves the cap with it ({_dc_raised}s)")
else:
    bad(f"the cap ignored OSTLER_CONSERVATION_COLLECT_BUDGET_S (got {_dc_raised}s)")
if vcm._data_conservation_timeout_seconds(None) == vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS:
    ok("CONTROL: an unreadable declaration takes the flat cap, not a generous guess")
else:
    bad("an unreadable declaration did not take the flat cap")
if vcm._data_conservation_timeout_seconds(10_000_000) == vcm.DATA_CONSERVATION_TIMEOUT_CEILING_SECONDS:
    ok("MUST-MISS: an absurd budget is clamped at the ceiling")
else:
    bad("the ceiling did not clamp an absurd budget")
# and a probe with the cap the walk 124 saw: a timeout is still CANNOT-RUN, never PASS.
def _dc_timeout_run(args, capture_output=True, check=False, timeout=None):
    raise subprocess.TimeoutExpired(args, timeout)
vcm.subprocess.run = _dc_timeout_run
try:
    _dc_res = run("data_conservation")
finally:
    vcm.subprocess.run = _orig_subprocess_run
if getattr(_dc_res, "status", None) == "CANNOT-RUN":
    ok("a data_conservation that outruns even the derived cap is CANNOT-RUN, never PASS")
else:
    bad(f"a timed-out data_conservation read {getattr(_dc_res, 'status', _dc_res)!r}")

print()
print("--- settling_json_refreshes: the cap fits its declared 1000-second wait ---")
for _k in ("OSTLER_SETTLING_REFRESH_WAIT_S", "OSTLER_BOX_WALK_SETTLING_JSON_TIMEOUT_SECONDS"):
    os.environ.pop(_k, None)
_settling_declared = vcm._settling_json_declared_wait(REPO)
if _settling_declared == 1000:
    ok("the 1000-second wait was READ from the real settling probe")
else:
    bad(f"settling wait read as {_settling_declared!r}, expected 1000")
_settling_cap = vcm._settling_json_timeout_seconds(_settling_declared)
if _settling_cap == 1000 + vcm.SETTLING_JSON_TIMEOUT_MARGIN_SECONDS:
    ok(f"the derived cap is the declared wait plus margin ({_settling_cap}s)")
else:
    bad(f"settling cap computed {_settling_cap}s")
if _settling_cap > vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS:
    ok(f"the derived cap clears the old flat 600-second kill ({_settling_cap}s)")
else:
    bad("the settling probe would still be killed before its second read")
os.environ["OSTLER_SETTLING_REFRESH_WAIT_S"] = "1200"
try:
    _settling_raised = vcm._settling_json_timeout_seconds(_settling_declared)
finally:
    os.environ.pop("OSTLER_SETTLING_REFRESH_WAIT_S", None)
if _settling_raised == 1200 + vcm.SETTLING_JSON_TIMEOUT_MARGIN_SECONDS:
    ok("the probe's own wait environment moves the cap with it")
else:
    bad(f"the cap ignored OSTLER_SETTLING_REFRESH_WAIT_S ({_settling_raised}s)")
if vcm._settling_json_timeout_seconds(None) == vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS:
    ok("an unreadable declaration takes the flat cap, not a generous guess")
else:
    bad("an unreadable settling declaration did not take the flat cap")
if vcm._settling_json_timeout_seconds(10_000_000) == vcm.SETTLING_JSON_TIMEOUT_CEILING_SECONDS:
    ok("MUST-MISS: an absurd wait is clamped at the bounded ceiling")
else:
    bad("the settling ceiling did not clamp an absurd wait")
write_probe("settling_json_refreshes", '#!/bin/bash\nWAIT_S="${OSTLER_SETTLING_REFRESH_WAIT_S:-1000}"\necho "VERDICT: PASS"\nexit 0\n')
captured.clear()
vcm.subprocess.run = _fake_run
try:
    run("settling_json_refreshes")
finally:
    vcm.subprocess.run = _orig_subprocess_run
if captured.get("timeout") == _settling_cap:
    ok(f"check_box_walk_probe actually uses the settling cap ({captured.get('timeout')}s)")
else:
    bad(f"settling invocation used timeout={captured.get('timeout')!r}, expected {_settling_cap}s")
captured.clear()
vcm.subprocess.run = _fake_run
try:
    run("some_other_probe")
finally:
    vcm.subprocess.run = _orig_subprocess_run
if captured.get("timeout") == vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS:
    ok("CONTROL: the global cap for unrelated probes remains 600 seconds")
else:
    bad("the settling-specific cap leaked to an unrelated probe")

print()
print("--- post-tag audit: only the two measured fast-read outliers are tightened ---")
_expected_measured = {
    "care_rules_present_in_workspace_agents_md": 40,
    "converge_kill_is_recorded": 40,
}
if vcm.BOX_WALK_MEASURED_TIMEOUT_SECONDS == _expected_measured:
    ok("the two caps are 40s, exactly 20x their 2s observed maxima")
else:
    bad(f"measured cap table drifted: {vcm.BOX_WALK_MEASURED_TIMEOUT_SECONDS!r}")

for _name, _cap in _expected_measured.items():
    write_probe(_name, "#!/bin/bash\nsleep 2\necho 'VERDICT: PASS'\nexit 0\n")
    vcm.BOX_WALK_MEASURED_TIMEOUT_SECONDS[_name] = 1
    try:
        _expired = run(_name)
    finally:
        vcm.BOX_WALK_MEASURED_TIMEOUT_SECONDS[_name] = _cap
    if (_expired.status == "CANNOT-RUN" and "NOTHING was measured" in _expired.detail
            and "measured-duration timeout" in _expired.detail):
        ok(f"{_name}: real expiry is CANNOT-RUN and names the measured cap")
    else:
        bad(f"{_name}: real expiry produced {_expired.status!r}: {_expired.detail!r}")

    write_probe(_name, "#!/bin/bash\necho 'VERDICT: PASS'\nexit 0\n")
    captured.clear()
    vcm.subprocess.run = _fake_run
    try:
        run(_name)
    finally:
        vcm.subprocess.run = _orig_subprocess_run
    if captured.get("timeout") == _cap:
        ok(f"{_name}: the replay path receives its {_cap}s cap")
    else:
        bad(f"{_name}: replay timeout={captured.get('timeout')!r}, expected {_cap}")

    _statuses = []
    for _rc in (0, 1, vcm.EX_CANNOT_RUN):
        class _StatusCompleted:
            returncode = _rc
            stdout = b"VERDICT: synthetic control\n"
            stderr = b""
        vcm.subprocess.run = lambda *args, **kwargs: _StatusCompleted()
        try:
            _statuses.append(run(_name).status)
        finally:
            vcm.subprocess.run = _orig_subprocess_run
    if _statuses == ["PASS", "FAIL", "CANNOT-RUN"]:
        ok(f"{_name}: exit 0/1/78 still mean PASS/FAIL/CANNOT-RUN")
    else:
        bad(f"{_name}: product verdict mapping changed: {_statuses!r}")

os.environ["OSTLER_BOX_WALK_PROBE_TIMEOUT_SECONDS"] = "7"
_original_global_cap = vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS
vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS = 7
captured.clear()
vcm.subprocess.run = _fake_run
try:
    run("care_rules_present_in_workspace_agents_md")
finally:
    vcm.subprocess.run = _orig_subprocess_run
    vcm.BOX_WALK_PROBE_TIMEOUT_SECONDS = _original_global_cap
    os.environ.pop("OSTLER_BOX_WALK_PROBE_TIMEOUT_SECONDS", None)
if captured.get("timeout") == 7:
    ok("an explicit global timeout still overrides the measured default")
else:
    bad(f"explicit global timeout was ignored: {captured.get('timeout')!r}")

print()
print("--- people-count timeout reader keeps curl config argv intact under zsh ---")
_fake_home = work / "fake-home"
_fake_conf = _fake_home / ".ostler" / "secrets" / "store-curl.conf"
_fake_conf.parent.mkdir(parents=True)
_fake_conf.write_text("# synthetic empty config\n")
_fake_bin = work / "fake-bin"
_fake_bin.mkdir()
_fake_curl = _fake_bin / "curl"
_fake_curl.write_text(
    "#!/bin/sh\n"
    "printf '%s\\n' \"$@\" > \"$CURL_ARGS\"\n"
    "printf '%s\\n' '{\"results\":{\"bindings\":[{\"n\":{\"value\":\"11866\"}}]}}'\n"
)
_fake_curl.chmod(0o755)
_captured_remote = []
def _capture_remote(args, capture_output=True, check=False, timeout=None):
    _captured_remote.append(args)
    return subprocess.CompletedProcess(
        args, 0,
        stdout=b'{"results":{"bindings":[{"n":{"value":"11866"}}]}}', stderr=b"")
vcm.subprocess.run = _capture_remote
os.environ["OSTLER_BOX_HOST"] = "synthetic.invalid"
os.environ["OSTLER_PROBE_STORE_CURL_CONF"] = "$HOME/.ostler/secrets/store-curl.conf"
try:
    _people_n = vcm._people_count_for_timeout(REPO)
finally:
    vcm.subprocess.run = _orig_subprocess_run
    os.environ.pop("OSTLER_BOX_HOST", None)
    os.environ.pop("OSTLER_PROBE_STORE_CURL_CONF", None)
if _people_n == 11866 and _captured_remote:
    ok("the aggregate reader parsed its synthetic SPARQL response")
else:
    bad(f"aggregate reader returned {_people_n!r} with capture={_captured_remote!r}")
_remote_people_cmd = _captured_remote[0][-1] if _captured_remote else ""
_shells = ["/bin/sh"]
if pathlib.Path("/bin/zsh").is_file():
    _shells.append("/bin/zsh")
else:
    print("  [SKIP] /bin/zsh is absent on this runner; the macOS job supplies the zsh arm")
for _shell in _shells:
    _args_out = work / ("curl-argv-" + pathlib.Path(_shell).name)
    _env = dict(os.environ, HOME=str(_fake_home), PATH=str(_fake_bin) + ":/usr/bin:/bin",
                CURL_ARGS=str(_args_out))
    _proc = _orig_subprocess_run([_shell, "-c", _remote_people_cmd], env=_env,
                                 capture_output=True, check=False, timeout=20)
    _argv = _args_out.read_text().splitlines() if _args_out.is_file() else []
    _separate = "-K" in _argv and _argv[_argv.index("-K") + 1] == str(_fake_conf)
    _combined = any(a.startswith("-K ") for a in _argv)
    if _proc.returncode == 0 and _separate and not _combined:
        ok(f"{_shell}: curl received -K and the config path as separate arguments")
    else:
        bad(f"{_shell}: rc={_proc.returncode} argv={_argv!r}")

print()
print(f"== {PASS} pass / {FAIL} fail / {PASS + FAIL} total ==")
sys.exit(1 if FAIL else 0)
