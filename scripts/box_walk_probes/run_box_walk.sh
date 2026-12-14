#!/usr/bin/env bash
# scripts/box_walk_probes/run_box_walk.sh
# ============================================================================
# THE BOX WALK RUNNER
#
# Runs every probe against a freshly installed Hub and reports four counts,
# never one. Usage:
#
#   ./run_box_walk.sh                        # run on this machine
#   OSTLER_BOX_HOST=andy@192.168.1.215 ./run_box_walk.sh
#   ./run_box_walk.sh --list                 # what each probe asks
#   ./run_box_walk.sh --only pair_state      # single probe, substring match
#
# WHAT MAKES THIS DIFFERENT FROM A TEST RUNNER
#
# Phase 1 tries to BREAK every probe before trusting any of them. Each probe is
# invoked with --self-test, which runs its body against a known-bad fixture.
# A probe that does not come back FAIL is marked BROKEN and its real result is
# discarded, because a probe that cannot produce a FAIL has not earned a PASS.
#
# This is the direct lesson of the stub that used to be the entire QA estate:
#
#     echo "STUB -- full probe deferred"; exit 0
#
# Under this runner that file is caught in phase 1, not believed in phase 2.
#
# THE HEADLINE IS NEVER "ALL GREEN". It is four numbers. A run with 9 passes
# and 3 CANNOT-RUN measured nine things and did not measure three, and an
# operator who reads that as "green" has been misled by the report, not by the
# box. So CANNOT-RUN is printed in its own block with the missing prerequisite
# named, every time.
#
# EXIT: 0 clean; 1 any FAIL or BROKEN; 3 nothing failed but a probe that is NOT
# declared console-only could not run. The third one is explained at the bottom.
#
# BASH 3.2 (macOS system bash). No associative arrays, no mapfile.
# ============================================================================

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROBE_DIR="$HERE/probes"

EX_CANNOT_RUN=78

ONLY=""
LIST_ONLY=0
SKIP_SELFTEST=0
READ_ONLY=0
READ_ONLY_EXPLICIT=0
ALLOW_WRITES=0

while [ $# -gt 0 ]; do
    case "$1" in
        --only) ONLY="${2:-}"; shift 2 ;;
        --list) LIST_ONLY=1; shift ;;
        --no-self-test)
            # Present so that a human debugging a single probe can bypass
            # phase 1. It prints a loud banner because a run without the
            # negative controls is exactly the kind of green this suite
            # exists to distrust.
            SKIP_SELFTEST=1; shift ;;
        --read-only)
            # CM051 #2564. Skip every seed, every write and every kickstart
            # below, regardless of --only. Explicit, so it is also the thing
            # `--allow-writes` refuses to be combined with.
            READ_ONLY=1; READ_ONLY_EXPLICIT=1; shift ;;
        --allow-writes)
            # The only way to get writes AND --only in the same run, and the
            # only way past the walk_in_use refusal below.
            ALLOW_WRITES=1; shift ;;
        -h|--help) sed -n '3,40p' "$0"; exit 0 ;;
        *) printf 'unknown argument: %s\n' "$1"; exit 2 ;;
    esac
done

if [ "$READ_ONLY_EXPLICIT" -eq 1 ] && [ "$ALLOW_WRITES" -eq 1 ]; then
    printf 'FATAL: --read-only and --allow-writes contradict each other.\n'
    exit 2
fi

if [ ! -d "$PROBE_DIR" ]; then
    printf 'FATAL: no probe directory at %s\n' "$PROBE_DIR"
    printf 'That is an empty suite, which would otherwise report a perfect score.\n'
    exit 2
fi

# Direct probe runs get the same verified oracle as ttywalk; never rely on a
# manually copied Studio checkout. Listing probes is read-only and skips setup.
if [ "$LIST_ONLY" -eq 0 ]; then
    if [ -n "${OSTLER_SEED_DIR:-}" ]; then
        python3 "$HERE/seed_oracle_setup.py" verify --source "$OSTLER_SEED_DIR" >/dev/null || exit 2
    else
        _seed_scratch="${OSTLER_SEED_ORACLE_SCRATCH:-$HOME/Developer/orm/scratch/ostler-walk-setup}"
        OSTLER_SEED_DIR="$(python3 "$HERE/seed_oracle_setup.py" stage \
            --destination "$_seed_scratch/seed-oracle" --scratch-root "$_seed_scratch")" || exit 2
        unset _seed_scratch
    fi
    export OSTLER_SEED_DIR
fi

# Collect probes. nullglob so a non-matching glob yields nothing rather than a
# literal "*.sh" -- and an explicit count check below, because an empty list
# must be a hard failure and not a clean run.
#
# THIS GLOB IS THE WHOLE SUITE. A probe file that is not in PROBE_DIR does not
# exist as far as a box walk is concerned, however good it is, and nothing
# anywhere prints the names of files it skipped. people_seed_and_retrieval.sh
# spent its whole life one level up on exactly that basis: 735 lines, graded
# exit codes, the only assertion in the estate that semantic people search
# actually works, and eleven probes reported over the top of it every time.
shopt -s nullglob
PROBES=""
for f in "$PROBE_DIR"/*.sh; do
    b="$(basename "$f" .sh)"
    if [ -n "$ONLY" ]; then
        # --only takes ONE substring or a COMMA-SEPARATED LIST of them; a probe
        # is selected when ANY item is a substring of its name. One item (no
        # comma) takes exactly the old path.
        _only_hit=0
        _only_rest="$ONLY,"
        while [ -n "$_only_rest" ]; do
            _only_item="${_only_rest%%,*}"
            _only_rest="${_only_rest#*,}"
            [ -n "$_only_item" ] || continue
            case "$b" in *"$_only_item"*) _only_hit=1; break ;; esac
        done
        [ "$_only_hit" -eq 1 ] || continue
    fi
    PROBES="$PROBES $f"
done
shopt -u nullglob

# A LIST IS AN EXPLICIT CLAIM THAT EACH ITEM EXISTS. An item that matches no
# probe is refused by name, never dropped: a dropped item reads as "that probe
# passed" to anyone who asked for it. (Single-item behaviour is unchanged: it
# already ends in the 0-probes FATAL below.)
if [ -n "$ONLY" ] && [ -n "${PROBES// /}" ]; then
    _only_rest="$ONLY,"
    while [ -n "$_only_rest" ]; do
        _only_item="${_only_rest%%,*}"
        _only_rest="${_only_rest#*,}"
        [ -n "$_only_item" ] || continue
        _only_found=0
        for f in $PROBES; do
            case "$(basename "$f" .sh)" in *"$_only_item"*) _only_found=1; break ;; esac
        done
        if [ "$_only_found" -eq 0 ]; then
            printf 'FATAL: --only item "%s" matches no probe.\n' "$_only_item"
            printf 'Refusing to run the rest and report a list that quietly lost an entry.\n'
            exit 2
        fi
    done
fi

# DETERMINISTIC ORDER, PINNED TO C. A glob sorts by LC_COLLATE, so the order this
# suite executes in has been whatever locale the operator happens to have.
#
# THAT ORDER IS LOAD-BEARING. pairing_recovers_without_a_repair_storm performs a
# REAL pair against :8443 and, on success, persists a bearer token that nothing
# in the tree revokes; pair_state_agreement READS pairing state. Today the reader
# sorts first and sees the box as installed -- but only because "_" precedes "i"
# in the C collation. A locale that ignores punctuation at the primary level
# compares "pairstate" against "pairingrecovers", where "i" precedes "s", and the
# two INVERT. The reader would then be measuring what this suite just did.
#
# Pinned so the order is a property of the filenames and not of the environment.
# tests/test_a_pairing_reader_runs_before_the_pairing_mutator.sh asserts the
# read-before-mutate relation under BOTH C and the runner's own collation.
if [ -n "${PROBES// /}" ]; then
    PROBES="$(printf '%s\n' $PROBES | LC_ALL=C sort | tr '\n' ' ')"
fi

PROBE_COUNT=0
for _ in $PROBES; do PROBE_COUNT=$((PROBE_COUNT + 1)); done

if [ "$PROBE_COUNT" -eq 0 ]; then
    printf 'FATAL: 0 probes matched.\n'
    printf 'An empty suite passes every assertion it does not make. Refusing to report a result.\n'
    exit 2
fi

if [ "$LIST_ONLY" -eq 1 ]; then
    printf 'BOX WALK PROBES (%s)\n\n' "$PROBE_COUNT"
    for p in $PROBES; do
        bash "$p" --describe 2>/dev/null || printf '%s: (no --describe)\n' "$(basename "$p" .sh)"
    done
    exit 0
fi

printf '============================================================\n'
printf 'BOX WALK -- %s probes\n' "$PROBE_COUNT"
if [ -n "${OSTLER_BOX_HOST:-}" ]; then
    printf 'TARGET: %s\n' "$OSTLER_BOX_HOST"
else
    printf 'TARGET: this machine (OSTLER_BOX_HOST unset)\n'
fi
printf '============================================================\n\n'

# -------------------------------------------------------------------------
# CM051 #2564 -- READ-ONLY MODE.
#
# Between phase 1 and phase 2 this runner used to run four seeds, a
# LaunchAgent kickstart and a convergence wait UNCONDITIONALLY -- they are
# plain top-to-bottom statements with no relation to which probes `--only`
# selected. `--only grounding_seed_apply` and `--only pair_state` ran every
# one of them identically. On a live walk this wrote a synthetic person
# into Andy's own box while he was using it for something else entirely:
# `--only` read as "just check this one thing", and it seeded the graph
# anyway.
#
# DEFAULT FOR --only IS NOW READ-ONLY. A single named probe is almost always
# someone debugging or re-checking one answer against a box that already has
# state on it, not a fresh install earning its one-time seed. A full run
# (no --only) keeps seeding by default, because that is the shape a real
# box walk has always had and the seeds exist for IT.
if [ -n "$ONLY" ] && [ "$ALLOW_WRITES" -ne 1 ]; then
    READ_ONLY=1
fi

# THE SECOND, INDEPENDENT GUARD: a box can be marked in-use regardless of
# `--only`. A full, unfiltered walk pointed by mistake at Andy's daily-driver
# Hub must refuse exactly the same as a filtered one -- the marker names the
# BOX, not the invocation. Checked on the box under test (OSTLER_BOX_HOST,
# same as every probe), never on the operator's own machine.
OSTLER_WALK_IN_USE_MARKER="${OSTLER_WALK_IN_USE_MARKER:-\$HOME/.ostler/state/walk_in_use}"

_walk_box_exec() {
    if [ -n "${OSTLER_BOX_HOST:-}" ]; then
        ssh -o ConnectTimeout="${OSTLER_SSH_TIMEOUT:-8}" -o BatchMode=yes \
            -o ServerAliveInterval="${OSTLER_SSH_ALIVE_S:-15}" -o ServerAliveCountMax="${OSTLER_SSH_ALIVE_N:-4}" \
            -o StrictHostKeyChecking=accept-new \
            "$OSTLER_BOX_HOST" "$1" 2>/dev/null
    else
        bash -lc "$1" 2>/dev/null
    fi
}

#   Set by _walk_box_marked_in_use: MARKED | ABSENT | UNKNOWN. The caller
#   reads this to print an honest reason, never "the marker exists" for a
#   box it could not actually reach.
_WALK_BOX_MARK_STATE=""

_walk_box_marked_in_use() {
    # NOT `producer | grep -q` as a condition's last statement: moved into a
    # function it still inherits the pipefail/SIGPIPE inversion risk the
    # `if|while` form is banned for (CM051 #1471,
    # tests/test_a_condition_function_must_not_short_circuit_its_own_pipeline.sh).
    # Capture first, branch on the captured TEXT.
    #
    # 🔴 FAILED OPEN. The previous form asked the remote to print MARKED
    # when the marker exists and print NOTHING when it does not, then
    # returned "not marked" on anything but an exact MARKED match -- so an
    # ssh transport failure (exit 255, empty stdout) and a genuinely absent
    # marker produced the IDENTICAL empty $_out, and a box this runner could
    # not even reach read as safe to write to. CHECK THE SHAPE OF A ZERO:
    # "found nothing" and "could not look" must never print the same thing.
    #
    # The remote now prints MARKED or ABSENT explicitly, in BOTH branches of
    # its own `if`, so silence can only mean the remote command never ran at
    # all. Anything other than an exact MARKED or ABSENT -- empty output,
    # a transport failure, a truncated or garbled response -- is UNKNOWN,
    # and UNKNOWN is treated exactly like MARKED: refuse. "No credential /
    # no connection to measure this" is not evidence the box is free to
    # write to; it is evidence nobody looked.
    local _out
    _out="$(_walk_box_exec "if test -e \"${OSTLER_WALK_IN_USE_MARKER}\"; then printf MARKED; else printf ABSENT; fi")"
    case "$_out" in
        MARKED) _WALK_BOX_MARK_STATE="MARKED"; return 0 ;;
        ABSENT) _WALK_BOX_MARK_STATE="ABSENT"; return 1 ;;
        *)      _WALK_BOX_MARK_STATE="UNKNOWN"; return 0 ;;
    esac
}

if [ "$READ_ONLY" -eq 0 ] && [ "$ALLOW_WRITES" -ne 1 ]; then
    if _walk_box_marked_in_use; then
        if [ "$_WALK_BOX_MARK_STATE" = "UNKNOWN" ]; then
            printf 'FATAL: could not determine whether %s exists on the target box\n' "$OSTLER_WALK_IN_USE_MARKER"
            printf '(the check over ssh/bash did not come back with a clear answer --\n'
            printf 'transport failure, timeout, or a garbled response). Refusing to run\n'
            printf 'seeds/writes without proof the box is not in use.\n'
        else
            printf 'FATAL: %s exists on the target box.\n' "$OSTLER_WALK_IN_USE_MARKER"
            printf 'That marker means a person is using this box right now. Refusing to\n'
            printf 'run seeds/writes against it.\n'
        fi
        printf 'Pass --allow-writes to proceed anyway, or --read-only to skip writes.\n'
        exit 2
    fi
fi

# WRITE MODE IS THE RUNNER'S DECISION, NOT THE OPERATOR'S SHELL.
# Both hub_screens_render_for_a_customer and no_l3_in_tool_results have measured
# synthetic writers with teardown. A full run may use them; a read-only run hands
# both 0 and never trusts an inherited 1.
if [ "$READ_ONLY" -eq 0 ]; then
    OSTLER_SCREENS_ALLOW_WRITE=1
    OSTLER_NO_L3_ALLOW_WRITE=1
else
    OSTLER_SCREENS_ALLOW_WRITE=0
    OSTLER_NO_L3_ALLOW_WRITE=0
fi
export OSTLER_SCREENS_ALLOW_WRITE OSTLER_NO_L3_ALLOW_WRITE

# THE ICAL PIN. no_l3_in_tool_results needs EXPECTED_ICAL_SHA256 from the cut.
# Derived from cut/<OSTLER_CUT_VERSION> here, so every entry point (post_walk_qa.sh,
# a hand run) passes the same value to the probes. lib/ical_pin.sh says why.
. "$HERE/lib/ical_pin.sh"
ical_pin_export "$(cd "$HERE/../.." && pwd)"

# -------------------------------------------------------------------------
# PHASE 1 -- negative controls. Try to make every probe fail.
# -------------------------------------------------------------------------
# A SELF-TEST IS FIXTURES ONLY, SO IT RUNS WITH THE BOX VARIABLES CLEARED (#2362).
# With OSTLER_BOX_HOST exported, lib/probe.sh box_run() sends any call a
# self-test makes to the live box. Five self-tests do make one, and on the
# v1.0.102 walk four of them came back BROKEN while the box was busy settling
# its install: the same self-tests pass on any quiet host. A negative control
# whose verdict depends on the state of the thing under test is not a control.
# Measured: freshness_panel_has_dates, ingest_coverage, no_unexpected_egress,
# people_stores_reconcile and usage_journal_producers each return a different
# code with OSTLER_BOX_HOST pointed at an unreachable host than without it.
run_probe_self_test() {
    env -u OSTLER_BOX_HOST -u OSTLER_BOX_WALK_EVIDENCE_DIR bash "$1" --self-test 2>&1
}

BROKEN_LIST=""
BROKEN=0

if [ "$SKIP_SELFTEST" -eq 1 ]; then
    printf '!! PHASE 1 SKIPPED (--no-self-test).\n'
    printf '!! No probe in this run has demonstrated it can return FAIL.\n'
    printf '!! Treat every PASS below as unverified.\n\n'
else
    printf -- '--- PHASE 1: negative controls (each probe must be able to FAIL) ---\n'
    for p in $PROBES; do
        b="$(basename "$p" .sh)"
        out="$(run_probe_self_test "$p")"
        rc=$?
        # THE EXIT CODE IS NOT THE ONLY SIGNAL, and reading it alone is how a
        # broken probe passes phase 1.
        #
        # probe_fail() and the contract's own refusals BOTH exit 1. So a probe
        # that reports a verdict without a denominator prints
        #   VERDICT: BROKEN -- <name> reported a verdict without calling
        #   probe_examined.
        # and exits 1, and an rc-only test counts that as "goes red on
        # known-bad input". The framework catches the fault, announces it, and
        # is then overruled by its own caller.
        #
        # Found 2026-08-20 by tripping it while writing fda_tick_can_import:
        # its self_test omitted probe_examined, the contract refused, and this
        # loop was about to award it an ok. Same class as CM051 #897, where the
        # swift namer and counter disagreed and the exit code was believed.
        #
        # No pipe into a short-circuiting consumer here: under pipefail that
        # inverts a successful match (#895). grep -q on a herestring is safe.
        if grep -q 'VERDICT: BROKEN' <<< "$out"; then
            printf '  BROKEN   %s  (self-test exited %s but its own output says BROKEN)\n' "$b" "$rc"
            printf '%s\n' "$out" | sed 's/^/             /'
            BROKEN_LIST="$BROKEN_LIST $b"
            BROKEN=$((BROKEN + 1))
        elif [ "$rc" -eq 1 ]; then
            printf '  ok       %s  (goes red on known-bad input)\n' "$b"
        else
            printf '  BROKEN   %s  (self-test returned %s, expected 1)\n' "$b" "$rc"
            printf '%s\n' "$out" | sed 's/^/             /'
            BROKEN_LIST="$BROKEN_LIST $b"
            BROKEN=$((BROKEN + 1))
        fi
    done
    printf '\n'
fi

# -------------------------------------------------------------------------
# THE GROUNDING SEED, between the controls and the measurements.
#
# assistant_answers_grounded is BLOCKING and its content assertion exists only
# when OSTLER_GATE_KNOWN_PERSON and OSTLER_GATE_EXPECT_FACT are set. Nothing
# set them, so a bare walk ran that probe against an empty graph with no
# fixture and no content assertion. That is the configuration recorded FAILED
# in walks/v1.0.74.tsv; the probe has passed once, on v1.0.75, and only
# because the seed was run by hand first.
#
# HERE, not in ttywalk.sh, because ttywalk does not invoke this runner at all
# (measured: zero references), so a seed wired there would not reach these
# probes. And AFTER phase 1, because the self-tests never touch the box: this
# is the last moment before anything is measured.
#
# SOURCED AT THE POINT OF USE rather than beside PROBE_DIR at the top. Sibling
# tests and workflows cite this file by line number (:42 PROBE_DIR, :44
# EX_CANNOT_RUN, :100 the probe glob) and those three stay true only while
# nothing is inserted above them. A fourth citation, ":201-204 the BROKEN skip"
# in test_walk_record_states_measured_count.sh and cut-manifest.yml, was ALREADY
# WRONG on origin/main before this branch existed: the skip is at :249 there. It
# is prose in both places, nothing executes a line lookup into this file, so it
# is left for its owners rather than fixed under a freeze.
# ── EVERY FORGET RUNS FROM A TRAP (walk #27 shape sweep S7c) ──
# The forgets used to run only at the end of a walk that reached the end, so an
# aborted walk (Ctrl-C, a dropped ssh, a crash) kept everything it had seeded.
# walk_cleanup runs once, from the normal path below or from this trap on EXIT,
# INT or TERM; each forget is gated on its own seed state, and nothing writes in
# a read-only run.
WALK_CLEANUP_DONE=0
WALK_TEMP_FILES=""
walk_cleanup() {
    [ "$WALK_CLEANUP_DONE" -eq 0 ] || return 0
    WALK_CLEANUP_DONE=1
    if [ "$READ_ONLY" -eq 0 ]; then
        declare -F grounding_seed_forget >/dev/null && { grounding_seed_forget || true; }
        declare -F preference_seed_forget >/dev/null && { preference_seed_forget || true; }
        declare -F conversation_seed_forget >/dev/null && { conversation_seed_forget || true; }
        declare -F usage_seed_forget >/dev/null && { usage_seed_forget || true; }
        declare -F owner_employer_seed_forget >/dev/null && { owner_employer_seed_forget || true; }
        declare -F smart_prefs_seed_forget >/dev/null && { smart_prefs_seed_forget || true; }
        declare -F conversation_capture_seed_forget >/dev/null && { conversation_capture_seed_forget || true; }
        declare -F scale_fixture_forget >/dev/null && { scale_fixture_forget || true; }
        declare -F contact_cards_forget >/dev/null && { contact_cards_forget || true; }
        declare -F companion_walk_unpair >/dev/null && { companion_walk_unpair || true; }
    fi
}
_walk_exit_trap() {
    local rc=$?
    walk_cleanup
    # shellcheck disable=SC2086
    [ -z "$WALK_TEMP_FILES" ] || rm -f $WALK_TEMP_FILES
    return $rc
}
trap _walk_exit_trap EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
. "$HERE/lib/grounding_seed.sh"
# Swap and pageout curve: the whole-walk sampler is started by post_walk_qa.sh;
# this file only brackets the chat-battery probes (no-op when no sampler runs).
. "$HERE/lib/swap_curve.sh"

# 🔴 THE SEED STATE REACHED NOTHING, AND THAT IS WHY 17 OF 21 COMMITTED WALKS
# CANNOT BE READ. grounding_seed.sh has always set GROUNDING_SEED_STATE to one
# of five values -- unrun, seeded, skipped, absent, failed -- and NOTHING
# anywhere consumed it. The `|| true` below then discarded the exit code too,
# so a walk whose seed never applied looked identical to one whose seed worked.
#
# assistant_answers_grounded is red on 17 of the 21 committed walk records. An
# unseeded box and a broken product produce THE SAME RED, and the record could
# not tell them apart, so every one of those reds has been ambiguous.
#
# The `|| true` behaviour is KEPT deliberately: a missing seed oracle is not a
# product defect and must not abort the walk. What changes is that the outcome
# is now WRITTEN DOWN instead of thrown away. Same shape as the
# stores-provenance marker, which post_walk_qa.sh reads back over ssh.
#
# CM051 #2564: gated on READ_ONLY. This is the exact seed that wrote a
# synthetic person into a box mid-use -- see the READ-ONLY MODE block above.
if [ "$READ_ONLY" -eq 0 ]; then
    _gs_rc=0
    # FLUSH LEFT, NOT A TYPO. tests/test_the_walk_seeds_the_grounded_probe.sh
    # (and its preference/conversation/usage/wiki_summaries siblings) grep
    # this file for '^grounding_seed_apply' as proof the runner actually
    # calls it -- anchored at column 0 because that is what tells a real
    # invocation apart from a mention in a comment. Re-indenting this line
    # under the `if` hides it from that grep exactly the way an unwired
    # seed would, which is the literal defect CM051 #2569's review caught.
grounding_seed_apply || _gs_rc=$?
    _gs_state="${GROUNDING_SEED_STATE:-unrun}"
else
    printf '  SKIPPED (read-only): grounding seed not applied.\n\n'
    _gs_rc=0
    _gs_state="skipped-read-only"
fi
if printf '%s rc=%s\n' "${_gs_state}" "${_gs_rc}" > "${HOME}/.walk-grounding-seed-run"; then
    printf '  seed state recorded for the walk record: %s (rc=%s)\n\n' \
        "${_gs_state}" "${_gs_rc}"
else
    # NOT silent, and NOT a clean value. A marker that could not be written
    # must reach the record as an absence, which post_walk_qa.sh reports as
    # NOT RECORDED rather than inventing a state.
    printf '  WARNING: could not write the grounding-seed marker to %s\n' \
        "${HOME}/.walk-grounding-seed-run"
    printf '  The walk record will say NOT RECORDED rather than guess.\n\n'
fi

# ── AND THE PREFERENCE SEED, the same discipline on the other write route ──
#
# The seed above puts a PERSON in the graph. Nothing put a PREFERENCE there,
# so an empty preference wiki, an ingest that never ran and a broken write
# route were three faults wearing one face. On v1.0.81 the root cause turned
# out to be the first of those: cm019_setup logged "already set up" with
# elapsed_s=0 and install.log holds no ingest-dir and no "Files processed".
#
# BELOW the grounding seed, not above it, so the line citations at the top of
# this file (:42 PROBE_DIR, :44 EX_CANNOT_RUN, :100 the probe glob) keep their
# line numbers. Nothing executes a line lookup into this file, but three
# places quote those three, and an insertion above them would rot all three
# for no gain.
#
# `|| true` for the same reason the seed above carries it: this step reports
# its own outcome in words, and every path it can fail on is either a named
# CANNOT-RUN or a named FINDING. Neither should abort a walk that has not
# measured anything yet.
. "$HERE/lib/preference_seed.sh"
if [ "$READ_ONLY" -eq 0 ]; then
    # Flush left: see the grounding seed's comment above this same shape.
preference_seed_apply || true
OSTLER_PREF_SEED_STATE="${PREFERENCE_SEED_STATE:-unrun}"; export OSTLER_PREF_SEED_STATE
else
    printf '  SKIPPED (read-only): preference seed not applied.\n\n'
fi

# ── AND THE SMART PREFERENCES FIXTURE (v1.0.118, five BLOCKING probes) ──
# derived_preferences_{runs,breadth,dislike,not_others} and
# dislike_respected_in_brief measure what the derive engine made of a known,
# synthetic fixture: ten broad categories of evidence, an owner dislike, the
# owner's own like (the control) and ANOTHER person's like. Without this step
# they would read whatever the box happened to hold. lib/smart_prefs_seed.sh
# writes it, reads it back out of the stores, kicks the derive agent and waits
# for a pass; a disabled box skips those writes and proves its disclosure instead.
# A seed that fails leaves the enabled-path probes at CANNOT-RUN naming why.
. "$HERE/lib/smart_prefs_seed.sh"
if [ "$READ_ONLY" -eq 0 ]; then
    # Flush left: see the grounding seed's comment above this same shape.
smart_prefs_seed_apply || true
else
    OSTLER_SMARTPREFS_SEED_STATE="skipped-read-only"; export OSTLER_SMARTPREFS_SEED_STATE
    printf '  SKIPPED (read-only): smart-preferences seed not applied.\n\n'
fi

# ── AND THE OWNER'S EMPLOYER, through the customer's own import path ──
# owner_digest_knows_the_owner (v1.0.107 #10) asks the chat "Where have I
# worked?" and needs a known answer. Gated on READ_ONLY like every writer.
. "$HERE/lib/owner_employer_seed.sh"
if [ "$READ_ONLY" -eq 0 ]; then
    # Flush left: see the grounding seed's comment above this same shape.
owner_employer_seed_apply || true
else
    OSTLER_OWNER_SEED_STATE="skipped-read-only"; export OSTLER_OWNER_SEED_STATE
    printf '  SKIPPED (read-only): owner employer seed not applied.\n\n'
fi

# ── AND TWO CONVERSATIONS THROUGH THE PAIRED GATEWAY, the device-facing path ──
# conversation_capture_end_to_end (v1.0.107 #10, CORE to the product) asks
# whether a paired iPhone or Watch, calling the network API it actually
# calls, gets a working conversation out the other end. lib/conversation_seed.sh
# above already exercises the pipeline through a direct CLI call for
# reasons that file documents; it never touches :8443, so nothing before
# this seed had put a conversation through the device-facing door. Gated on
# READ_ONLY like every writer: it mints a device bearer and POSTs two
# synthetic transcripts.
# Walk #27 item 5a: record the walk start and whether a passkey existed
# BEFORE anything pairs, so the cleanup after the probes revokes only the
# walk's own synthetic companion (lib/companion_unpair.sh).
. "$HERE/lib/companion_unpair.sh"
if [ "$READ_ONLY" -eq 0 ]; then
companion_walk_baseline || true
fi
. "$HERE/lib/conversation_capture_seed.sh"
if [ "$READ_ONLY" -eq 0 ]; then
    # Flush left: see the grounding seed's comment above this same shape.
conversation_capture_seed_apply || true
else
    OSTLER_CONVCAP_SEED_STATE="skipped-read-only"; export OSTLER_CONVCAP_SEED_STATE
    printf '  SKIPPED (read-only): conversation capture seed not applied.\n\n'
fi

# ── AND THE CONVERSATION SEED, the third write route, and the only one that
#    needs a model call ──
#
# The two seeds above write a PERSON and a PREFERENCE. Nothing had ever put a
# CONVERSATION through the conversation pipeline, and the pipeline is the only
# writer of two things three probes read: the conversations Qdrant collection,
# which the installer pre-creates EMPTY (install.sh:18448) and which
# ingest_coverage scores EMPTY at 0, and the pwg:ConversationTopic nodes that
# /api/v1/topics serves to pwg_topics. Nothing is processed at install time
# (install.sh:19178-19180 checks --help and an import, and that is all), so on
# a cold box those probes measure an empty store and cannot tell that from a
# broken one.
#
# BELOW the two seeds above, so the line citations at the top of this file
# (:42 PROBE_DIR, :44 EX_CANNOT_RUN, :100 the probe glob) keep their line
# numbers, for the reason the block above gives.
#
# IT IS THE SLOWEST STEP IN THE WALK, ON PURPOSE. It makes six sequential model
# calls, measured around 100 s each on a shipped box, and it is bounded at
# OSTLER_CONVO_SEED_BUDGET_S (default 900). That cost buys the only assertion
# in this suite that the conversation pipeline runs at all.
#
# `|| true` for the same reason the two above carry it: it reports its own
# outcome in words, and every path it can fail on is either a named CANNOT-RUN
# or a named FINDING.
. "$HERE/lib/conversation_seed.sh"
if [ "$READ_ONLY" -eq 0 ]; then
conversation_seed_apply || true
else
    printf '  SKIPPED (read-only): conversation seed not applied (no model calls made).\n\n'
fi

# ── AND THE USAGE SEED, on the producer that had nothing to write ──
#
# The two seeds above put CONTENT in front of a probe. This one puts WORK in
# front of one: usage_journal_producers asks whether every declared producer
# has written a record, and on v1.0.81 cm051_ostler_fda_ingest had not, into a
# journal holding 557 parsed rows. Not because the writer is missing -- it is
# vendored and proven by execution -- but because a row is written only on a
# MEASURED embedding call (pwg_ingest.py:65-66), and the one ingest leg with
# guaranteed input on a wiped box was SKIPPED by a surviving hydrate sentinel
# (install.sh:26392-26413 gating :29374).
#
# So the step below runs install.sh:29420-29424 verbatim and counts the
# producer's rows either side of it. It states in its own output, every time,
# that the sweep was run BY HAND, because that converts the probe from "the
# install exercises the ingest" to "the ingest can write when run by hand" and
# the record has to be readable by someone who was not here.
#
# LAST OF THE FOUR, and below the conversation seed in particular: that seed
# makes six sequential model calls under its own budget, and this step reads a
# journal those calls also write into. Counting the before edge after it has
# finished keeps this delta attributable to THIS sweep. The line citations at
# the top of this file (:42 PROBE_DIR, :44 EX_CANNOT_RUN, :100 the probe glob)
# also keep their line numbers only while nothing is inserted above them.
#
# `|| true` for the reason both seeds above carry it: every path this step can
# return 1 on is a named CANNOT-RUN or a named FINDING, and neither should
# abort a walk that has not measured anything yet.
. "$HERE/lib/usage_seed.sh"
if [ "$READ_ONLY" -eq 0 ]; then
usage_seed_apply || true
else
    printf '  SKIPPED (read-only): usage seed not applied (install.sh ingest sweep not run by hand).\n\n'
fi

# ── AND THE SCALE FIXTURE, the volume that exhausted Qdrant on the #16 walk ──
# lib/scale_fixture_seed.sh: thousands of synthetic reminders and notes through
# the INSTALLED hydrate path, so qdrant_has_fd_headroom_and_writes_land reads a
# box that has carried real volume. Long by design; OSTLER_WALK_SCALE=0 skips it
# and the skip is recorded. Gated on READ_ONLY like every writer.
. "$HERE/lib/scale_fixture_seed.sh"
if [ "$READ_ONLY" -eq 0 ]; then
scale_fixture_apply || true
else
    printf '  SKIPPED (read-only): scale fixture not replayed.\n\n'
fi

# ── AND THE CONTACT CARDS, so no_person_holds_two_contact_cards can run ──
# lib/contact_cards_seed.sh: v1.0.115 (walk34) graded that BLOCKING probe
# CANNOT-RUN, "ZERO icloud_contact_uid identifiers in the graph", because a cold
# account has no Contacts. Six synthetic cards are written when the graph holds
# none; real contacts are never touched. Gated on READ_ONLY like every writer.
. "$HERE/lib/contact_cards_seed.sh"
if [ "$READ_ONLY" -eq 0 ]; then
contact_cards_apply || true
else
    printf '  SKIPPED (read-only): contact cards not seeded.\n\n'
fi

# ── AND WAIT FOR THE WIKI SUMMARY BACKFILL, so cm044_wiki_compiler has written ──
#
# The four seeds above give the box a person, a preference, a conversation and
# one measured embedding call. usage_journal_producers also needs
# cm044_wiki_compiler to have written, and on the wiped v1.0.82 box it had not:
# the compiler writes a cm044-compile- row only from its summary pass, which
# wiki-recompile-tick.sh:410-531 runs as a DETACHED background backfill. Measured
# at 18:53:06Z on that walk: the install-time tick had launched the backfill at
# 18:48:11Z, wiki-recompile-summaries.log was still 0 bytes, and the probe had
# read the journal at about 18:51Z. Asked too early, the same shape as the two
# count-reading probes below.
#
# And at 19:08Z on the same box, twenty minutes after that launch, the log was
# STILL 0 bytes, no process of ours was alive, both LaunchAgents read "not
# running, runs 1, last exit code 0", and the journal held 290 rows with
# cm044-compile- 0: the backfill was gone and had written nothing while every
# liveness signal read green, because the tick exits 0 for having LAUNCHED it.
#
# So this kickstarts the recompile LaunchAgent (after the seeds, so the compile
# sees what they wrote) and waits, bounded by OSTLER_WIKI_WAIT_BUDGET_S, for
# every sign of life to end: the wrapper pid in
# ~/.ostler/.wiki-recompile-summaries.pid, the summaries log GROWING, the slot
# lock's holder, the processes of this account naming the compiler, and the
# compile container once the wrapper is gone. Never the pid alone, and an empty
# log is never "complete": 0 bytes for the whole wait is the FINDING "the
# backfill wrote nothing", a growing log at the budget is CANNOT-RUN "not
# converged in time", and a finished compile with no row names the producer.
# Then it counts the cm044-compile- rows either side. BELOW the usage seed, so
# the line citations at the top of this file (:42 PROBE_DIR, :44 EX_CANNOT_RUN,
# :100 the probe glob) keep their line numbers, and so the usage seed's own delta
# stays attributable to its sweep.
#
# `|| true` for the reason the seeds carry it: every path this step can return 1
# on is a named CANNOT-RUN or a named FINDING. No forget: the compile is the
# product's own.
. "$HERE/lib/wiki_summaries_wait.sh"
# The real person for hub_screens_render_for_a_customer is the runner's choice
# (DMG #23); sourced here, called late, right before that probe.
. "$HERE/lib/real_person_choose.sh"
if [ "$READ_ONLY" -eq 0 ]; then
printf -- '--- WAIT CHANGE vs before: the wiki-summaries recompile is kickstarted HERE with no wait; it is waited for ONCE, before the first of data_conservation or usage_journal_producers, with the same predicate and a budget of %ss (was: a blocking wait of %ss here, plus a second wait of %ss when the first ended cannot-run) ---\n' \
    "${OSTLER_WIKI_WAIT_SECOND_BUDGET_S:-2700}" "${OSTLER_WIKI_WAIT_BUDGET_S:-900}" "${OSTLER_WIKI_WAIT_SECOND_BUDGET_S:-2700}"
OSTLER_WIKI_WAIT_MODE=kick wiki_summaries_wait || true
else
    printf '  SKIPPED (read-only): wiki recompile LaunchAgent not kickstarted.\n\n'
fi
_WIKI_WAIT_DONE=0

# ── AND WAIT FOR THE GRAPH TO SETTLE, for the two probes that read counts ──
#
# The install-time converge is SIGKILLed at a flat budget and the catch-up agent
# does not tick for ten minutes, then runs for twenty to forty more. The v1.0.78
# walk measured inside that window: contacts read 1629 during the walk and 1920
# an hour later, on the same box, untouched. people_count_agreement and
# people_stores_reconcile were not wrong about what they saw; they were asked
# too early, and a disagreement measured mid-convergence is not a store defect.
#
# Sourced at the point of use for the same reason as the seed above: sibling
# tests and workflows cite this file by line number.
#
# SOURCED HERE, CALLED LATE. The wait itself is deferred to the moment the first
# gated probe is about to run (see the loop below). It used to be called right
# here, which put a wait of up to 2700 s in front of EVERY probe in phase 2,
# including the twenty-odd that never read a count and cannot be affected by a
# moving graph. On a walk where the graph never settles that is 45 minutes
# charged to probes that did not need it. Deferring also means a filtered run
# that collects neither gated probe waits for nothing at all.
. "$HERE/lib/converge_wait.sh"
_CONVERGE_WAIT_DONE=0

# -------------------------------------------------------------------------
# PHASE 2 -- the real measurements.
# -------------------------------------------------------------------------
printf -- '--- PHASE 2: measurements ---\n'
PASS=0
FAIL=0
CANNOT=0
FAIL_LIST=""
CANNOT_LIST=""
# ADVISORY: a probe whose scope row is `advisory` reported a red it is allowed to
# report without making the walk unclean. Counted and named, never as a FAIL.
ADVISORY=0
ADVISORY_LIST=""
# The scope of a probe from scripts/walk_promote_scope.tsv. FAIL-CLOSED: a missing
# file, a missing row, or anything but exactly `advisory` is blocking.
# WHICH PROBES MAY CANNOT-RUN WITHOUT LOSING COVERAGE. An explicit, named list
# (Archie's policy call): `advisory` in the scope row says a RED does not refuse a
# promote; it does NOT say an unmeasured probe is fine. converge_kill_is_recorded
# and assistant_sends_over_whatsapp_and_email are advisory and their CANNOT-RUN
# stays CANNOT-RUN (rc 3, not clean). owner_knowledge_score is exempt because it
# refuses, by design, to swap CONTEXT.md on a box carrying real-person data. An
# exempt probe is honoured only while its row is still `advisory`: flip it to
# blocking and its CANNOT-RUN is coverage lost again.
ADVISORY_CANNOT_RUN_EXEMPT="owner_knowledge_score"
_advisory_cannot_run_exempt() {
    case " $ADVISORY_CANNOT_RUN_EXEMPT " in *" $1 "*) ;; *) return 1 ;; esac
    [ "$(_probe_scope "$1")" = "advisory" ]
}
_probe_scope() {
    local f="${OSTLER_PROMOTE_SCOPE_FILE:-$HERE/../walk_promote_scope.tsv}"
    [ -r "$f" ] || { echo blocking; return 0; }
    awk -F'\t' -v want="$1" 'substr($0,1,1)=="#"{next} $1==want{print $2; found=1; exit} END{if(!found)print "blocking"}' "$f"
}

# WHY A PROBE DID NOT RUN, NOT ONLY WHICH ONE DID NOT.
#
# lib/probe.sh's probe_cannot_run() prints
#     VERDICT: CANNOT-RUN -- <the missing prerequisite>
# and its own comment says it MUST name that prerequisite "so the operator can
# fix it rather than guess". The header of THIS file promises the same thing:
# "CANNOT-RUN is printed in its own block with the missing prerequisite named,
# every time". It was not. Only the basename reached CANNOT_LIST, and the
# reason was discarded here.
#
# MEASURED 2026-08-29 on walks/v1.0.50.tsv: 6 probes did not run, and no
# reason for any of them is recoverable -- not from the record, not from the
# summary. Dispositioning those six took a hand audit of four probe sources.
#
# bash 3.2 (macOS system bash) has no associative arrays, so the name/reason
# pairs go to a file rather than a map.
CANNOT_REASONS="$(mktemp)"
# WHY A PROBE FAILED, NOT ONLY WHICH ONE DID. The same defect as the block
# above, on the other verdict class: FAIL_LIST carried basenames and the
# VERDICT line was discarded here, so the summary an operator scrolls to and
# copies named the probe and not the finding. Recovering it costs a whole walk
# -- a published DMG, a box and a reset -- which is what assistant_answers_
# grounded cost across walks 9 and 10, red both times and undiagnosed both
# times.
FAIL_REASONS="$(mktemp)"
PROBE_TIMINGS="$(mktemp)"
# Removed by _walk_exit_trap (one EXIT trap: a second `trap ... EXIT` here
# would replace the cleanup trap above).
WALK_TEMP_FILES="$CANNOT_REASONS $FAIL_REASONS $PROBE_TIMINGS"

# OSTLER_PHASE1_VERDICTS: when set, every verdict the loop below reaches is
# appended there as <probe>\t<PASS|FAIL|CANNOT-RUN|BROKEN>\t<utc>\t<reason>\t<fixture>,
# so the cut-manifest replay (verify_cut_manifest.py, box_walk_probe rows) can
# take the verdict measured HERE, against the seed fixture and after each
# probe's negative control, instead of running the script again after the
# forgets at the end of this file. v1.0.89: the replay re-ran
# assistant_answers_grounded after SEED-FORGET OK and read tool_found_nothing
# on stores it had emptied.
#
# The fifth column says whether the probe's verdict DEPENDS on that fixture, and
# the replay takes only rows that read seed-fixture. The grounding seed
# (OSTLER_GATE_*) and the preference seed feed assistant_answers_grounded; the
# conversation seed feeds ingest_coverage's conversations count and the
# grounded probe's pwg_topics; the usage seed feeds usage_journal_producers
# (each lib's header names its consumer). Every other probe reads live state,
# and its phase 2 re-run stays an independent second measurement: on v1.0.89
# that second reading is what caught the stores diverging by 44 mid-tick.
# conversation_capture_end_to_end reads OSTLER_CONVCAP_SEED_STATE and the two
# conversations lib/conversation_capture_seed.sh posts; owner_digest_knows_the_owner
# reads OSTLER_OWNER_SEED_STATE (lib/owner_employer_seed.sh). Both seeds are
# forgotten before the replay, so a phase 2 re-run reads "unrun" and reports
# CANNOT-RUN over a measured phase 1 verdict (walk #10, v1.0.107).
SEED_DEPENDENT_PROBES="assistant_answers_grounded assistant_grounds_the_opening_turn ingest_coverage usage_journal_producers conversation_capture_end_to_end owner_digest_knows_the_owner derived_preferences_reach_digest_and_tool"
_record_verdict() {
    [ -n "${OSTLER_PHASE1_VERDICTS:-}" ] || return 0
    local fixture=live
    case " $SEED_DEPENDENT_PROBES " in *" $1 "*) fixture=seed-fixture ;; esac
    printf '%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        "$(printf '%s' "${3:-}" | tr '\n\t' '  ')" "$fixture" >> "$OSTLER_PHASE1_VERDICTS"
}

# ── PREVIOUS FAILS FIRST, in a full walk, after the seeds ──────────────────
# So a repeat failure shows early in the probe run. ORDER ONLY: no probe is
# added, dropped or re-run, and the verdicts are unchanged. Names come from the
# same source as the early pass (the operator walk store, via
# scripts/early_repeat_fail_pass.sh --names-only). If they cannot be read this
# says CANNOT-RUN and leaves the C-sorted order alone. A writer is
# never promoted: a probe that declares "# WALK_WRITES:" keeps its place, because
# moving a writer changes what later probes read. OSTLER_PROMOTE_PREV_FAILS=0
# turns this off.
. "$HERE/lib/promote_order.sh"
if [ -z "$ONLY" ] && [ "${OSTLER_PROMOTE_PREV_FAILS:-1}" = "1" ]; then
    _pf_rc=0
    _pf_names="$(bash "$HERE/../early_repeat_fail_pass.sh" --names-only --host "${OSTLER_BOX_HOST:-local}" \
        ${OSTLER_CURRENT_WALK_LOG:+--exclude-log "$OSTLER_CURRENT_WALK_LOG"})" || _pf_rc=$?
    if [ "$_pf_rc" -ne 0 ]; then
        printf '  PROMOTION: CANNOT-RUN (rc=%s), probe order left as C-sorted.\n\n' "$_pf_rc"
    elif [ -z "$_pf_names" ]; then
        printf '  PROMOTION: the previous walk named no failed probe; probe order left as C-sorted.\n\n'
    else
        _pf_new="$(promote_order "$_pf_names")"
        for _pf_w in $(promote_writers_named "$_pf_names"); do
            printf '  PROMOTION: %s not moved (writes)\n' "$_pf_w"
        done
        printf '  PROMOTION: previous FAILs moved to the front (order only): %s\n' \
            "$(printf '%s' "$_pf_names" | tr '\n' ' ')"
        PROBES="$_pf_new"
        printf '  probe order now:'
        for _pf_p in $PROBES; do printf ' %s' "$(basename "$_pf_p" .sh)"; done
        printf '\n\n'
    fi
fi

# THE OWNER-KNOWLEDGE SCORE RUNS LAST. It seeds a synthetic persona into the
# graph and the conversation store (and purges it before it returns), so any
# probe that counts or reads people after it would be measuring the seed.
# Applied after promotion on purpose: the probe declares WALK_WRITES, so
# promotion never moves it, and this puts it behind the p..z probes that the C
# sort would otherwise run after it. tests/test_owner_score_instrument_is_valid.sh
# asserts the order.
# A pairing mutator runs after the pairing-state readers: apply_pins puts
# gateway_never_serves_a_stored_secret behind pair_state_agreement (the C sort
# has it ahead). tests/test_a_pairing_reader_runs_before_the_pairing_mutator.sh
# asserts the order.
PROBES="$(apply_pins)"
PROBES="$(pin_last owner_knowledge_score)"
# The probe seeds only on a walk that may write: --only implies --read-only, and
# the probe reads this to leave the graph alone.
export OSTLER_WALK_READ_ONLY="$READ_ONLY"

for p in $PROBES; do
    b="$(basename "$p" .sh)"

    case " $BROKEN_LIST " in
        *" $b "*)
            printf '\n[%s]\n  SKIPPED -- probe failed its own negative control in phase 1.\n' "$b"
            _record_verdict "$b" BROKEN "failed its own negative control in phase 1"
            continue
            ;;
    esac

    # A COUNT READ MID-CONVERGENCE IS NOT A STORE DEFECT. If the graph never
    # settled, the two probes that read counts cannot measure the thing they
    # exist to measure, so they are CANNOT-RUN with the cause named: never
    # FAIL, never PASS. This is a coverage statement, and it is counted in the
    # same four numbers as every other CANNOT-RUN rather than hidden.
    # THE STATE THIS COMPARES AGAINST MUST BE ONE THE LIB CAN ACTUALLY SET.
    # This read `!= "done"` until Aesop's review of #1849 caught it. converge_
    # wait sets exactly five values -- unrun, skipped, stable, unreadable,
    # unstable (lib/converge_wait.sh:59, 125, 170, 183-184) -- and "done" is
    # not among them: it is the last remnant of the marker-file design that
    # this lib deliberately abandoned. So the comparison was true for every
    # value the lib can produce, and BOTH gated probes were CANNOT-RUN
    # unconditionally, including after a wait that succeeded. The gate did not
    # delay the two probes, it deleted them. The lib's own 21-arm suite could
    # not see it because that suite tests the lib and this line is the wiring,
    # which is why the arms added in test_the_walk_waits_for_converge.sh drive
    # THIS block rather than converge_wait().
    #
    # The screens probe's "a real person's compiled page renders" assertion needs a
    # real person WITH a compiled page, and pages exist only once the wiki has
    # compiled, so the choice is made here, late, with a wait. Env only; the name
    # is never printed (real_person_choose.sh logs sha256(name)[:8] and depth).
    case "$b" in hub_screens_render_for_a_customer*) real_person_choose ;; esac

    # ── WAIT ONCE, BEFORE THE FIRST CONSUMER OF THE COMPILE ──
    # data_conservation reads the product-written people and preference counts;
    # usage_journal_producers reads the compiler's measured model calls. Both
    # need the full compile kicked above to have finished. Waiting only for the
    # later usage probe let conservation read stale counts and wait another 900s
    # for a convergence that could not arrive. The first consumer now performs
    # the one bounded wait and the later one reuses its state. No second compile.
    case "$b" in
        data_conservation|usage_journal_producers)
            if [ "$READ_ONLY" -eq 0 ] && [ "$_WIKI_WAIT_DONE" -eq 0 ]; then
                printf '\n  wiki summaries: the one wait for the recompile kicked off earlier in this walk, before %s, budget %ss\n' \
                    "$b" "${OSTLER_WIKI_WAIT_SECOND_BUDGET_S:-2700}"
                OSTLER_WIKI_WAIT_MODE=wait OSTLER_WIKI_WAIT_BUDGET_S="${OSTLER_WIKI_WAIT_SECOND_BUDGET_S:-2700}" wiki_summaries_wait || true
                _WIKI_WAIT_DONE=1
            fi
            export OSTLER_WIKI_WAIT_STATE="${WIKI_WAIT_STATE:-unrun}"
            export OSTLER_WIKI_WAIT_DETAIL="${WIKI_WAIT_DETAIL:-}"
            ;;
    esac

    # PASS ONLY ON "stable". Every other value, including unrun, means the
    # graph was not measured to have stopped moving.
    if converge_gates_probe "$b"; then
        # The wait happens once, here, immediately before the first probe that
        # needs it, rather than in front of all of phase 2.
        if [ "$_CONVERGE_WAIT_DONE" -eq 0 ]; then
            printf '\n'
            _cw_t0=$SECONDS
            converge_wait || true
            printf '  TIMING wait=converge seconds=%s\n' "$((SECONDS - _cw_t0))"
            _CONVERGE_WAIT_DONE=1
        fi
        if [ "$CONVERGE_STATE" != "stable" ]; then
            printf '\n[%s]\n' "$b"
            printf '  VERDICT: CANNOT-RUN -- %s\n' "$CONVERGE_DETAIL" | sed 's/^/  /'
            CANNOT=$((CANNOT + 1)); CANNOT_LIST="$CANNOT_LIST $b"
            printf '%s\t%s\n' "$b" "$CONVERGE_DETAIL" >> "$CANNOT_REASONS"
            _record_verdict "$b" CANNOT-RUN "$CONVERGE_DETAIL"
            continue
        fi
    fi

    printf '\n[%s]\n' "$b"
    _probe_t0=$SECONDS
    swap_bracket_begin "$b"
    # Last-resort external bound, independent of every probe's own waits. The
    # watchdog dump is preserved and converted to an unmeasured row on expiry.
    _probe_bound="${OSTLER_PROBE_BOUND_S:-9000}"
    [ "$b" != "people_count_agreement" ] || _probe_bound="${OSTLER_PEOPLE_COUNT_BOUND_S:-$_probe_bound}"
    _probe_progress="${TMPDIR:-/tmp}/ostler-probe-${b}.$$.progress"
    if [ ! -f "$HERE/../bounded_step.sh" ]; then
        out="VERDICT: CANNOT-RUN -- the external probe watchdog is absent at $HERE/../bounded_step.sh"
        rc="$EX_CANNOT_RUN"
    else
        out="$(bash "$HERE/../bounded_step.sh" "$_probe_bound" "$_probe_progress" -- bash "$p" 2>&1)"
        rc=$?
        if [ -s "${_probe_progress}.dump" ]; then
            out="${out}"$'\n'"VERDICT: CANNOT-RUN -- probe exceeded the harness deadline of ${_probe_bound}s; watchdog evidence is ${_probe_progress}.dump"
            rc="$EX_CANNOT_RUN"
        fi
    fi
    if [ "$rc" -eq 0 ]; then
        rm -f "$_probe_progress" "${_probe_progress}.pgid" "${_probe_progress}.expired" "${_probe_progress}.dump"
    fi
    swap_bracket_end "$b"
    printf '%s\n' "$out" | sed 's/^/  /'
    # Seconds this probe took (phase 2). One line per probe, a sorted top 15 below.
    printf '  TIMING probe=%s seconds=%s\n' "$b" "$((SECONDS - _probe_t0))"
    printf '%s\t%s\n' "$((SECONDS - _probe_t0))" "$b" >> "$PROBE_TIMINGS"

    if [ "$rc" -eq 0 ] && [ "$(printf '%s\n' "$out" | grep -c '^VERDICT: ADVISORY -- ')" -gt 0 ]; then
        ADVISORY=$((ADVISORY + 1)); ADVISORY_LIST="$ADVISORY_LIST $b"
        _why="$(printf '%s\n' "$out" | awk '/^VERDICT: ADVISORY -- /{sub(/^VERDICT: ADVISORY -- /, ""); print; exit}')"
        _record_verdict "$b" ADVISORY "$_why"
    elif [ "$rc" -eq 0 ]; then
        PASS=$((PASS + 1))
        _record_verdict "$b" PASS ""
    elif [ "$rc" -eq "$EX_CANNOT_RUN" ] && _advisory_cannot_run_exempt "$b"; then
        # A NAMED exemption (see ADVISORY_CANNOT_RUN_EXEMPT), not a consequence of
        # the scope row: this probe could not run, and the walk must not be
        # unclean for it. Still announced, with the reason, and still in the record.
        _why="$(printf '%s\n' "$out" \
                | awk '/^VERDICT: CANNOT-RUN -- /{sub(/^VERDICT: CANNOT-RUN -- /, ""); f=1} f' \
                | tr '\n' ' ' | sed 's/  */ /g; s/ *$//')"
        [ -n "$_why" ] || _why="UNRECORDED -- exited ${EX_CANNOT_RUN} with no 'VERDICT: CANNOT-RUN --' line"
        printf '  VERDICT: ADVISORY (cannot-run: %s)\n' "$_why"
        ADVISORY=$((ADVISORY + 1)); ADVISORY_LIST="$ADVISORY_LIST $b"
        _record_verdict "$b" ADVISORY "cannot-run: $_why"
    elif [ "$rc" -eq "$EX_CANNOT_RUN" ]; then
        CANNOT=$((CANNOT + 1)); CANNOT_LIST="$CANNOT_LIST $b"
        # Everything from the marker to the END of the probe's output is the
        # reason: probe_cannot_run() prints it last and exits immediately. A
        # reason can span lines ($detail is passed whole by several probes),
        # so this takes the tail rather than one line, then flattens it.
        _why="$(printf '%s\n' "$out" \
                | awk '/^VERDICT: CANNOT-RUN -- /{sub(/^VERDICT: CANNOT-RUN -- /, ""); f=1} f' \
                | tr '\n' ' ' | sed 's/  */ /g; s/ *$//')"
        # An unparseable reason is ANNOUNCED, never left blank. A blank here
        # would read as "no reason was given" when what it means is "this
        # probe exited 78 without going through probe_cannot_run", which is a
        # contract breach and a different problem entirely.
        [ -n "$_why" ] || _why="UNRECORDED -- exited ${EX_CANNOT_RUN} with no 'VERDICT: CANNOT-RUN --' line, so it bypassed probe_cannot_run and named no prerequisite"
        printf '%s\t%s\n' "$b" "$_why" >> "$CANNOT_REASONS"
        _record_verdict "$b" CANNOT-RUN "$_why"
    else
        FAIL=$((FAIL + 1)); FAIL_LIST="$FAIL_LIST $b"
        # Same extraction as CANNOT-RUN above: probe_fail() prints its detail
        # last and exits, and several probes pass a multi-line $detail, so take
        # the tail from the marker and flatten it.
        _why="$(printf '%s\n' "$out" \
                | awk '/^VERDICT: FAIL -- /{sub(/^VERDICT: FAIL -- /, ""); f=1} f' \
                | tr '\n' ' ' | sed 's/  */ /g; s/ *$//')"
        # Blank is ANNOUNCED, never left empty: a probe that exits non-zero
        # without a 'VERDICT: FAIL --' line bypassed probe_fail and asserted
        # nothing, which is a contract breach, not a finding without a reason.
        [ -n "$_why" ] || _why="UNRECORDED -- exited ${rc} with no 'VERDICT: FAIL --' line, so it bypassed probe_fail and named no finding"
        printf '%s\t%s\n' "$b" "$_why" >> "$FAIL_REASONS"
        _record_verdict "$b" FAIL "$_why"
    fi
done

printf '\n'
# Every measurement is taken by here, so removing the synthetic person cannot
# change a verdict in THIS run. It never fails the walk.
grounding_seed_forget || true
preference_seed_forget || true
conversation_seed_forget || true
usage_seed_forget || true
owner_employer_seed_forget || true
smart_prefs_seed_forget || true
conversation_capture_seed_forget || true
if [ "$READ_ONLY" -eq 0 ]; then
scale_fixture_forget || true
contact_cards_forget || true
companion_walk_unpair || true
fi
# Done on the normal path: the EXIT trap (walk_cleanup, above) only acts on an
# abort. tests/test_walk_cleanup_runs_on_abort.sh pins that the two lists match.
WALK_CLEANUP_DONE=1

# But post_walk_qa.sh replays probes against this box AFTER this script exits
# (the cut manifest's runtime proofs), and the compiled wiki still counts the
# rows just removed. v1.0.87: graph 1838, vectors 1838, tile 1839, two FAIL
# rows on a box with no defect. Recompile so the replay reads the box the
# probes read. Never fails the walk; see lib/wiki_summaries_wait.sh.
if [ "$READ_ONLY" -eq 0 ]; then
wiki_baseline_resync || true
else
    # It kickstarts the recompile LaunchAgent and waits up to 900 s, which is a
    # write the forgets above (all state-gated) never made in a read-only run.
    printf -- '--- WIKI BASELINE ---\n  SKIPPED (read-only): recompile LaunchAgent not kickstarted.\n\n'
fi

# -------------------------------------------------------------------------
# REPORT -- four numbers, never one.
# -------------------------------------------------------------------------
printf '\n============================================================\n'
printf '\n--- TIMING: the slowest probes of phase 2 (seconds) ---\n'
sort -rn "$PROBE_TIMINGS" | head -15 | awk -F'\t' '{printf "  TIMING top15 probe=%s seconds=%s\n", $2, $1}'
awk -F'\t' '{t+=$1} END {printf "  TIMING phase2_probes_total seconds=%d (probes only; waits are not in it)\n", t}' "$PROBE_TIMINGS"
printf 'RESULT\n'
printf '  PASS        %s\n' "$PASS"
printf '  FAIL        %s\n' "$FAIL"
printf '  CANNOT-RUN  %s\n' "$CANNOT"
printf '  BROKEN      %s\n' "$BROKEN"
printf '  ADVISORY    %s\n' "$ADVISORY"
printf '  ----------------\n'
printf '  of          %s probes\n' "$PROBE_COUNT"
printf '============================================================\n'

if [ -n "$ADVISORY_LIST" ]; then
    printf '\nADVISORY (reported, NOT counted as FAIL; the scope row says advisory):\n'
    for b in $ADVISORY_LIST; do printf '  ADVISORY  %s\n' "$b"; done
fi

if [ -n "$FAIL_LIST" ]; then
    printf '\nFAILED:\n'
    for b in $FAIL_LIST; do printf '  %s\n' "$b"; done

    # A SEPARATE BLOCK, FOR THE SAME TWO REASONS AS THE ONE UNDER NOT MEASURED.
    #
    # post_walk_qa.sh parses the list above with an awk that accepts only
    # `^  [A-Za-z0-9._-]+$` and EXITS on the first line that is not a bare
    # probe name. A reason printed under each name would end that parse at the
    # first one and walks/<version>.tsv would carry a single failed_probe row,
    # silently dropping the rest. The blank line printf'd below terminates the
    # parse before this block starts, and this header does not contain the
    # string section_names() keys on ("FAILED:").
    #
    # CONSOLE ONLY. probe_fail details interpolate ${OSTLER_BOX_HOST}, store
    # URLs, ~/.ostler/... paths and record counts. walks/ is committed to a
    # PUBLIC repo -- which is why box_fp is a hash and why the record carries
    # names and never probe output. These belong in front of the operator
    # running the walk, and nowhere else.
    printf '\nWHAT EACH FAILURE FOUND (console only -- never written to walks/):\n'
    while IFS="$(printf '\t')" read -r _b _why; do
        [ -n "$_b" ] || continue
        printf '  %s\n      %s\n' "$_b" "$_why"
    done < "$FAIL_REASONS"
fi

if [ -n "$CANNOT_LIST" ]; then
    printf '\nNOT MEASURED (prerequisite absent -- this is coverage lost, not a pass):\n'
    for b in $CANNOT_LIST; do printf '  %s\n' "$b"; done

    # A SEPARATE BLOCK, AND THAT IS DELIBERATE -- DO NOT FOLD IT INTO THE ONE
    # ABOVE.
    #
    # post_walk_qa.sh parses the block above with an awk that accepts only
    # `^  [A-Za-z0-9._-]+$` and EXITS on the first line that is not a bare
    # probe name. Printing a reason underneath each name would end that parse
    # at the first one, so walks/<version>.tsv would carry a single
    # not_measured_probe row and silently drop the rest -- the exact blindness
    # this estate exists to prevent, reintroduced by the fix for it. The blank
    # line printf'd below terminates that parse before this block begins, and
    # this header does not contain the string it keys on.
    #
    # CONSOLE ONLY. These strings interpolate ${OSTLER_BOX_HOST}, $LOG_PATH,
    # ~/.ostler/... and in one case raw transport stderr. walks/ is committed
    # to a PUBLIC repo -- which is why box_fp is a hash and why the record
    # carries names and never probe output. Measured across the 90
    # probe_cannot_run call sites in 21 of 21 probes: the reasons are
    # saturated with operator paths and private addresses. They belong in
    # front of the operator running the walk, and nowhere else.
    printf '\nPREREQUISITES THAT WERE ABSENT (console only -- never written to walks/):\n'
    while IFS="$(printf '\t')" read -r _b _why; do
        [ -n "$_b" ] || continue
        printf '  %s\n      %s\n' "$_b" "$_why"
    done < "$CANNOT_REASONS"
fi

if [ -n "$BROKEN_LIST" ]; then
    printf '\nBROKEN (probe could not demonstrate a FAIL, so its result is not trusted):\n'
    for b in $BROKEN_LIST; do printf '  %s\n' "$b"; done
fi

if [ "$FAIL" -eq 0 ] && [ "$BROKEN" -eq 0 ] && [ "$CANNOT" -gt 0 ]; then
    printf '\nNOTE: nothing failed, but %s of %s probes did not run.\n' "$CANNOT" "$PROBE_COUNT"
    printf 'This is NOT a clean box walk. It is a partial one. Fix the prerequisites and re-run.\n'
fi

# -------------------------------------------------------------------------
# WAS EVERY CANNOT-RUN ONE WE ACCEPT FROM AN SSH WALK?
#
# ⚠️ THE EXIT 3 BELOW IS NEW AND IT USED TO BE A 0. This file ended
#
#     if [ "$FAIL" -gt 0 ] || [ "$BROKEN" -gt 0 ]; then exit 1; fi
#     exit 0
#
# so the run exited 0 whatever CANNOT was, and the header above said that was
# deliberate: "CANNOT-RUN does not fail the run -- it is a coverage statement,
# not a defect". The four-number headline printed the truth and the one number
# a caller can act on threw it away. A walk where half the instruments shrugged
# reported the same success as a walk where all of them measured, so a probe
# that refuses instead of failing cost nothing, and refusing became the cheap
# path.
#
# THE RULE WAS ALREADY DECIDED, IN WRITING, AND ONLY THE CODE DISAGREED.
# LAUNCH DIRECTIVE item 3 (CLAUDE.md, Andy, 2026-09-07), verbatim: "Andy is
# asked to walk ONLY when the thin walk reports 0 FAIL and the only CANNOT-RUNs
# are TCC/GUI items. Never before." Nothing is invented here. The exit code is
# made to say what the directive says.
#
# WHICH PROBES ARE TCC/GUI IS DECLARED, NEVER INFERRED. It is read from
# console_only_probes.tsv beside this file. It is NOT inferred from a probe's
# name and NOT from the words in its refusal message, because the message is
# written by the same hand that chose to refuse, and a classifier keyed on it
# would be asking the accused. An unlisted probe is not exempt; nor is one
# whose surface column says anything but tcc or gui; nor is any probe at all
# when the register cannot be read. Every failure direction lands on "this walk
# is not clean", which is the only safe one.
#
# ⚠️ THIS BLOCK MUST STAY BELOW EVERY SECTION post_walk_qa.sh PARSES, AND ITS
# HEADERS MUST NOT START WITH THE STRINGS THAT FUNCTION KEYS ON.
# section_names() there matches with index($0, hdr) == 1 on "FAILED:",
# "NOT MEASURED" and "BROKEN (", grabs the bare probe names beneath, and EXITS
# at the first line that is not one. Every header printed below begins with
# "COVERAGE", so none can be mistaken for a section start, and each of those
# sections has already been terminated by a blank line by the time this runs.
# count_of() there anchors on NF == 2 with a numeric second field, which no
# line below satisfies either. tests/test_a_cannot_run_is_not_a_clean_walk.sh
# runs the REAL parser over this output and requires every name to survive.
# -------------------------------------------------------------------------

# Distinct from 1 (a real defect was measured) and from 2 (this script could
# not start: bad argument, empty suite), so a caller can tell the three apart.
EX_COVERAGE_LOST=3
CONSOLE_ONLY_REGISTER="$HERE/console_only_probes.tsv"

CONSOLE_ONLY_NOT_EXEMPT=""
NOT_EXEMPT=0

# Prints tcc or gui for a DECLARED console-only probe and nothing for any
# other. An unreadable register prints nothing for every probe, which is the
# safe direction: nothing is exempt and the walk says so out loud.
_console_only_surface() {
    [ -r "$CONSOLE_ONLY_REGISTER" ] || return 0
    awk -F'\t' -v want="$1" '
        substr($0, 1, 1) == "#" { next }
        $1 == want && ($2 == "tcc" || $2 == "gui") { print $2; exit }
    ' "$CONSOLE_ONLY_REGISTER"
}

if [ "$CANNOT" -gt 0 ]; then
    printf '\nCOVERAGE CLASSIFICATION, from %s\n' "$CONSOLE_ONLY_REGISTER"
    if [ ! -r "$CONSOLE_ONLY_REGISTER" ]; then
        printf '  THE REGISTER IS NOT READABLE, so no probe can be declared console-only\n'
        printf '  and every CANNOT-RUN below counts as coverage lost. An absent list is\n'
        printf '  not an empty one and must never read as a blanket exemption.\n'
    fi
    for b in $CANNOT_LIST; do
        _surface="$(_console_only_surface "$b")"
        if [ -n "$_surface" ]; then
            printf '  CONSOLE-ONLY (%s)  %s\n' "$_surface" "$b"
        else
            NOT_EXEMPT=$((NOT_EXEMPT + 1))
            CONSOLE_ONLY_NOT_EXEMPT="$CONSOLE_ONLY_NOT_EXEMPT $b"
            printf '  COVERAGE LOST      %s\n' "$b"
        fi
    done
fi

if [ "$FAIL" -gt 0 ] || [ "$BROKEN" -gt 0 ]; then
    exit 1
fi

if [ "$NOT_EXEMPT" -gt 0 ]; then
    printf '\nCOVERAGE LOST -- %s of %s probes could not be measured, and not one of\n' "$NOT_EXEMPT" "$PROBE_COUNT"
    printf 'them is declared console-only. NOTHING FAILED IS NOT EVERYTHING PASSED:\n'
    for b in $CONSOLE_ONLY_NOT_EXEMPT; do printf '  %s\n' "$b"; done
    printf 'Each named its missing prerequisite above. Being at the console fixes none\n'
    printf 'of them, which is why none is exempt. Fix the prerequisite and re-run, or\n'
    printf 'declare the probe in the register with a reason someone can argue with.\n'
    printf 'This walk is NOT clean and must not be reported as one.\n'
    exit "$EX_COVERAGE_LOST"
fi
exit 0
