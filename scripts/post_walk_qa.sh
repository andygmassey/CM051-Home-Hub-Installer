#!/usr/bin/env bash
#
# POST-WALK QA — run this against a box the moment a DMG walk finishes.
#
# ── WHY THIS FILE EXISTS ─────────────────────────────────────────────────
#
# Andy, 2026-08-21: "There's supposed to be something that runs automatically
# after a DMG test walk and checks everything."
#
# There wasn't. Searched OS003, CM051 and HR015 for "deep dive", "QA suite",
# "box walk", "acceptance": the only hits are a 2026-05-22 audit doc. What
# DOES exist is two harnesses that were never joined and were never invoked:
#
#   scripts/box_walk_probes/run_box_walk.sh   every probe in probes/, four-count verdict
#   scripts/verify_cut_manifest.py            cut rows, --require-runtime-proofs
#
# #719: nothing invokes run_box_walk.sh at all. #713: every box_walk_probe
# manifest row had ALWAYS returned SKIP, and SKIP does not fail a cut. So the
# suite was not missing — it was BUILT AND DARK, which is this project's most
# frequent defect shape and the reason a human kept finding things by hand.
#
# This is the join. One command, one box, four counts, non-zero exit if the
# walk was not clean.
#
# ── USAGE ────────────────────────────────────────────────────────────────
#
#   scripts/post_walk_qa.sh <box-host> [cut-version]
#
#   scripts/post_walk_qa.sh andy@192.0.2.10
#   scripts/post_walk_qa.sh <user>@<hub-host> v1.0.38
#
# <box-host> is anything ssh accepts. It is REQUIRED and there is deliberately
# no default: a suite that silently falls back to "this machine" is how the
# installed-bundle-seal probe ran its self-test on the wrong computer, found no
# Ostler bundles, and reported BROKEN instead of a verdict.
#
# ── WHAT "CLEAN" MEANS, AND WHAT IT DOES NOT ─────────────────────────────
#
# FOUR counts, never one:
#   PASS        measured, and the measurement was good
#   FAIL        measured, and the measurement was bad          -> exit 1
#   CANNOT-RUN  a prerequisite was absent; NOT a pass          -> exit 2
#   BROKEN      the probe failed its own negative control      -> exit 2
#
# A run with 0 FAIL and 5 CANNOT-RUN is NOT a clean walk; it is a partial one,
# and this script says so and exits non-zero. Coverage lost is not coverage
# passed. That distinction is the whole reason the box walk exists.
#
# EXIT CODES
#   0  every probe ran and passed, and the manifest rows agree
#   1  at least one real FAIL
#   2  at least one CANNOT-RUN or BROKEN (coverage lost), no hard FAIL
#   3  usage / could not reach the box at all
#
# ⚠️ THE PROBE SUITE WRITES. people_seed_and_retrieval seeds a synthetic person
# into the LIVE store and removes it on the happy path only (#829). Do not run
# this against a box you are mid-demo on.
#
# TERMINATION CONTRACT. A versioned run saves its run ID, expected probes and
# per-probe verdict path before starting work, and atomically writes PARTIAL with
# record_state=IN_PROGRESS. EXIT, HUP, INT and TERM re-enter THIS writer against that
# saved state, never the probe suite. The abnormal record keeps completed FAILs,
# names every probe without a verdict as not measured, and cannot become CLEAN.
# Normal completion replaces the same canonical path after the same privacy
# scans. A kill that cannot run a trap still leaves the in-progress record.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# WHICH PROBES ARE ABOUT TO GRADE THIS ARTEFACT.
#
# Resolved once, here, so the value in the record is the tree that actually ran
# rather than whatever the checkout looks like minutes later. Same idiom as
# version / version_source: the value, and how it was obtained, so a reader is
# never left inferring from an absent field.
#
# THREE OUTCOMES, and the third is the one that matters. A commit id that does
# not describe the probes that ran is worse than none, because it looks
# authoritative. Local edits under box_walk_probes are named.
_resolve_instrument_rev() {
    local _sha _rc=0 _dirty
    if ! command -v git >/dev/null 2>&1; then
        INSTRUMENT_REV="unavailable"
        INSTRUMENT_SOURCE="unavailable(git not on PATH)"
        return 0
    fi
    _sha="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null)" || _rc=$?
    if [ "$_rc" -ne 0 ] || [ -z "$_sha" ]; then
        INSTRUMENT_REV="unavailable"
        INSTRUMENT_SOURCE="unavailable(not a git checkout, or rev-parse rc=${_rc})"
        return 0
    fi
    INSTRUMENT_REV="$_sha"
    _dirty="$(git -C "$REPO_ROOT" status --porcelain -- scripts/box_walk_probes 2>/dev/null | /usr/bin/grep -c . || true)"
    if [ "${_dirty:-0}" -gt 0 ]; then
        INSTRUMENT_SOURCE="measured(git rev-parse HEAD) WITH ${_dirty} UNCOMMITTED change(s) under scripts/box_walk_probes -- the sha does NOT describe the probes that ran"
    else
        INSTRUMENT_SOURCE="measured(git rev-parse HEAD, scripts/box_walk_probes clean)"
    fi
}
_resolve_instrument_rev
BOX="${1:-}"
CUT_VERSION="${2:-}"
WALK_RECOVER=0
WALK_ABNORMAL=0
WALK_WRITE_COMPLETE=0
WALK_FALLBACK_LOG=0
WALK_STATE="${OSTLER_WALK_RECOVER_STATE:-}"
WALK_RUN_ID="${OSTLER_WALK_RUN_ID:-}"
WALK_STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
WALK_TERMINATION=COMPLETED
WALK_TERMINATION_REASON="normal adjudication completed"
MANIFEST_LOG=""
PHASE2_FAILED_NAMES=""
PHASE2_CANNOTRUN_NAMES=""
PHASE2_FAIL_TOTAL=0
PHASE2_CANNOT_TOTAL=0
if [[ -n "$WALK_STATE" ]]; then
    WALK_RECOVER=1
    WALK_TERMINATION="${OSTLER_WALK_TERMINATION:-ABNORMAL}"
    WALK_TERMINATION_REASON="${OSTLER_WALK_TERMINATION_REASON:-walk terminated before normal adjudication completed}"
elif [[ "${OSTLER_WALK_ABNORMAL:-0}" == "1" ]]; then
    WALK_ABNORMAL=1
    WALK_TERMINATION=ABNORMAL
    WALK_TERMINATION_REASON="ttywalk ended abnormally before normal adjudication completed"
fi

# TIER (OSTLER_WALK_TIER, set by ttywalk.sh --tier): full | smoke.
#   full  everything. REQUIRED before any console walk and any public tag. Writes walks/<v>.tsv.
#   smoke the BLOCKING probes + install-path probes + probes of components changed since the last FULL record
#         (scripts/walk_smoke_select.py, scripts/box_walk_probes/smoke_scope.tsv). Cut-manifest runtime proofs are NOT
#         run. It writes walks/<v>.smoke.tsv with `tier smoke` and a verdict of SMOKE-PASS / SMOKE-FAILED /
#         SMOKE-PARTIAL, NEVER CLEAN, so it cannot satisfy the launch directive or scripts/verify_walk_record.sh.
TIER="${OSTLER_WALK_TIER:-full}"
if [[ "$TIER" != "full" && "$TIER" != "smoke" ]]; then
    echo "usage: OSTLER_WALK_TIER must be full or smoke, not '${TIER}'." >&2
    exit 3
fi

# ── WHO WAS AT THE BOX. THIS RECORD AUTHORISES THE CUSTOMER DOWNLOAD ──────
#
# scripts/verify_walk_record.sh gates the repoint of ostler.ai/install.dmg, and
# its own header states the intended chain as "the cut publishes; A HUMAN WALKS;
# the walk writes evidence". Nothing in the record has ever said whether a human
# did, so the gate has been asserting a fact it could not read.
#
# THE ASSUMPTION THAT CARRIED IT, AND THE MEASUREMENT THAT KILLS IT. The belief
# was that a CLEAN verdict implies a console walk, because the TCC and GUI
# probes cannot run over ssh, would land in cannot_run, and any cannot_run makes
# the verdict PARTIAL rather than CLEAN. Measured 2026-09-17 across every
# committed record, denominator first -- 20 records, 20 FAILED, 0 CLEAN:
#
#   walks/v1.0.88.tsv   pass=25 fail=1 cannot_run=0
#   walks/v1.0.89.tsv   pass=25 fail=1 cannot_run=0
#
# Both were ssh thin walks. Both reached cannot_run=0. Had that single FAIL
# passed, a walk no human ever saw would have read CLEAN and would have
# authorised repointing the public customer download. The gate is also reachable
# on a FAILED or PARTIAL record whose every non-pass is advisory, so the belief
# was not even load-bearing only at CLEAN.
#
# THEREFORE THE KIND IS DECLARED, NEVER INFERRED, AND IT FAILS CLOSED. No
# declaration means `thin`. Console needs a SENTENCE and not a boolean, for the
# same reason PUBLISH_RELEASE_ALLOW_UNWALKED does: "=1" tells a reader a year
# later nothing at all, and this sentence is copied verbatim into the record.
WALK_KIND=thin
WALK_KIND_SOURCE='default (no OSTLER_CONSOLE_WALK declared) -- an ssh walk; this record does NOT authorise repointing the customer download'
if [[ -n "${OSTLER_CONSOLE_WALK:-}" ]]; then
    # Tabs and newlines would forge extra fields in a TSV record, so they are
    # flattened here rather than trusted.
    _console_decl="$(printf '%s' "$OSTLER_CONSOLE_WALK" | tr '\t\n\r' '   ')"
    if [[ "${#_console_decl}" -lt 20 ]]; then
        cat >&2 <<DECL
post_walk_qa: OSTLER_CONSOLE_WALK is set to '${_console_decl}', which is too short to be a declaration.

  It must be a SENTENCE naming who was at the console and what they did there,
  because it is written into walks/<version>.tsv verbatim and is the only
  evidence that a human granted the TCC and GUI permissions this walk graded.

  e.g. OSTLER_CONSOLE_WALK="Andy walked v1.0.100 at the console on 2026-09-17, granted Full Disk Access and Screen Recording, and completed the GUI install."

  Refusing rather than defaulting to console: a promote authorised by an
  unreadable declaration is the same as one authorised by nothing.
DECL
        exit 3
    fi
    WALK_KIND=console
    WALK_KIND_SOURCE="declared(OSTLER_CONSOLE_WALK): ${_console_decl}"
fi

if [[ -z "$BOX" ]]; then
    cat >&2 <<'USAGE'
usage: scripts/post_walk_qa.sh <box-host> [cut-version]

  <box-host>     ssh target of the box that was just walked (REQUIRED)
  [cut-version]  e.g. v1.0.38 -- also re-drives the cut manifest's runtime
                 proofs against that box. Omit to run the probes only.

No default host by design: a QA suite that quietly measures the wrong machine
is worse than one that refuses to run.
USAGE
    exit 3
fi

# ── 🔴 A VERSION TYPO IS NOT A MISSING MANIFEST ─────────────────────────
#
# MEASURED 2026-09-05. Driving the manifest branch directly:
#
#   1.0.71   -> "no cut-manifests/1.0.71.yaml"   COVERAGE LOST   overall=2
#   v9.9.99  -> "no cut-manifests/v9.9.99.yaml"  COVERAGE LOST   overall=2
#
# Identical state, and they are DIFFERENT FINDINGS. One is a cut with no
# manifest, which must block a promote. The other is an operator who typed
# the name wrong while the manifest sits on disk under its real name.
# Reporting the second as "coverage lost" hides a manifest that is present.
#
# It is malformed input, not absence: all 59 cut manifests are named
# v<N.N.N>.yaml and 0 are named without the leading v, so a bare 1.0.71
# cannot match a real file under any circumstances.
#
# IT ALSO FAILED LATE. This check sat AFTER the ssh and after the probe
# suite, and that suite WRITES to the live store (see the warning above).
# A typo therefore cost a full box walk before the operator learned the
# argument was wrong. The refusal now happens before anything runs.
#
# Deliberately looser than the observed names: leading v plus a dotted
# numeric body, so a future 4-component version is not falsely refused.
# The leading v is the load-bearing part, because that is what the real
# typo dropped.
if [[ -n "$CUT_VERSION" && ! "$CUT_VERSION" =~ ^v[0-9]+(\.[0-9]+)+$ ]]; then
    {
        echo "usage: cut-version must look like v1.0.38, not '${CUT_VERSION}'."
        if [[ -f "${REPO_ROOT}/cut-manifests/v${CUT_VERSION}.yaml" ]]; then
            echo
            echo "  cut-manifests/v${CUT_VERSION}.yaml EXISTS -- you are one"
            echo "  leading 'v' away. Re-run with: v${CUT_VERSION}"
        fi
        echo
        echo "Refusing before the probe suite runs, because that suite WRITES to"
        echo "the live store. This is a usage error, exit 3. It is NOT the same"
        echo "as a missing manifest, which is a coverage finding and exits 2."
    } >&2
    exit 3
fi

walk_state_value() {
    awk -F'\t' -v k="$2" '$1 == k {print substr($0, length(k) + 2); exit}' "$1" 2>/dev/null
}

# An abnormal hand-off from ttywalk reuses this run's saved QA state. The run ID
# prevents a previous walk of the same version on the same box being mistaken
# for the walk that just terminated.
if [[ "$WALK_ABNORMAL" -eq 1 && -n "$WALK_RUN_ID" && -n "$CUT_VERSION" ]]; then
    _state_dir="${OSTLER_WALK_STORE:-${HOME}/.ostler/walks}"
    _box_fp="$(printf '%s' "$BOX" | shasum -a 256 | cut -c1-16)"
    while IFS= read -r _candidate; do
        [[ -n "$_candidate" && -r "$_candidate" ]] || continue
        [[ "$(walk_state_value "$_candidate" run_id)" == "$WALK_RUN_ID" ]] || continue
        [[ "$(walk_state_value "$_candidate" version)" == "$CUT_VERSION" ]] || continue
        [[ "$(walk_state_value "$_candidate" box_fp)" == "$_box_fp" ]] || continue
        WALK_STATE="$_candidate"
        WALK_RECOVER=1
        break
    done < <(ls -t "${_state_dir}/${CUT_VERSION}-"*.log.state 2>/dev/null)
fi
if [[ "$WALK_ABNORMAL" -eq 1 && "$WALK_RECOVER" -eq 0 ]]; then
    echo "CANNOT-RUN: abnormal recording requires saved state matching this run ID, version and box fingerprint; no run is invented" >&2
    exit 2
fi

echo "════════════════════════════════════════════════════════════"
echo " POST-WALK QA"
echo "   box     : ${BOX}"
echo "   cut     : ${CUT_VERSION:-(probes only, no manifest rows)}"
if [[ "$TIER" == "smoke" ]]; then
    echo "   tier    : smoke (NOT a full walk: cannot produce CLEAN; full is required before any console walk and any public tag)"
else
    echo "   tier    : full (required before any console walk and any public tag)"
fi
echo "   started : $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "════════════════════════════════════════════════════════════"

# Reachability first, and as its own outcome. Without this, every probe
# independently reports CANNOT-RUN and the summary reads like 13 separate
# defects instead of one unplugged cable.
if [[ "$WALK_RECOVER" -eq 0 && "$WALK_ABNORMAL" -eq 0 ]]; then
    if ! ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$BOX" 'true' 2>/dev/null; then
        echo
        echo "CANNOT REACH ${BOX} over ssh."
        echo "Nothing was measured. This is not a pass and not a failure -- it is"
        echo "no data. Check the host, then re-run."
        exit 3
    fi
    echo "  ssh to ${BOX}: OK"
fi

overall=0
[[ "$WALK_TERMINATION" == "COMPLETED" ]] || overall=2

echo
echo "──── 1. BOX-WALK PROBES ────────────────────────────────────"
echo "     (phase 1 runs each probe's negative control BEFORE trusting"
echo "      any phase 2 measurement -- a probe that cannot fail is BROKEN)"
echo
# Output is CAPTURED, not just streamed, because the counts are needed twice:
# once for the verdict here and once for the walk record at the end. The suite
# is NOT run a second time to get them -- people_seed_and_retrieval writes a
# synthetic person into the LIVE store (#829), so a second run is a second
# write, and a second chance to leave the seed behind.
# THE LOG SURVIVES THE RUN. It used to be `mktemp` + `trap rm EXIT`, so the
# moment the walk finished the only record of WHICH probes failed was deleted.
#
# MEASURED 2026-08-26: walks/v1.0.47.tsv says fail=5 cannot_run=4 verdict=FAILED
# and names not one probe. The counts gate the customer download; the detail
# that would let anyone ACT on them was destroyed by this script. The only way
# back to it is to re-walk a physical box, which is the most expensive step we
# have. A gate that refuses a cut and then discards its reasons makes the
# refusal unactionable.
#
# NOT IN THE REPO, DELIBERATELY. This repo is PUBLIC, which is the whole reason
# the walk record stores the box as a hash (box_fp) rather than a hostname. The
# raw probe log is the opposite: real hostname, real paths, real output. It goes
# to the operator's own machine and never becomes a tracked file. Do not "helpfully"
# move this under walks/.
#
# If the durable path cannot be created we fall back to mktemp and SAY SO,
# rather than silently returning to the old behaviour.
PROBE_LOG=""
EXPECTED_FILE=""
OSTLER_PHASE1_VERDICTS=""
if [[ "$WALK_RECOVER" -eq 1 ]]; then
    [[ -r "$WALK_STATE" ]] || { echo "CANNOT-RUN: saved walk state is unreadable: ${WALK_STATE}" >&2; exit 2; }
    _state_version="$(walk_state_value "$WALK_STATE" version)"
    _state_box_fp="$(walk_state_value "$WALK_STATE" box_fp)"
    _state_run_id="$(walk_state_value "$WALK_STATE" run_id)"
    [[ "$_state_version" == "$CUT_VERSION" ]] || { echo "CANNOT-RUN: saved walk state is for ${_state_version:-unknown}, not ${CUT_VERSION}" >&2; exit 2; }
    [[ "$_state_box_fp" == "$(printf '%s' "$BOX" | shasum -a 256 | cut -c1-16)" ]] || { echo "CANNOT-RUN: saved walk state names a different box fingerprint" >&2; exit 2; }
    if [[ -n "$WALK_RUN_ID" ]]; then
        [[ "$_state_run_id" == "$WALK_RUN_ID" ]] || { echo "CANNOT-RUN: saved walk state names a different run ID" >&2; exit 2; }
    fi
    WALK_RUN_ID="$_state_run_id"
    PROBE_LOG="$(walk_state_value "$WALK_STATE" probe_log)"
    EXPECTED_FILE="$(walk_state_value "$WALK_STATE" expected_probes)"
    OSTLER_PHASE1_VERDICTS="$(walk_state_value "$WALK_STATE" phase1_verdicts)"
    WALK_STARTED_AT="$(walk_state_value "$WALK_STATE" started_at)"
    MANIFEST_LOG="${PROBE_LOG}.manifest"
    [[ -n "$PROBE_LOG" && -n "$EXPECTED_FILE" && -n "$OSTLER_PHASE1_VERDICTS" && -n "$WALK_RUN_ID" && -n "$WALK_STARTED_AT" ]] || {
        echo "CANNOT-RUN: saved walk state is incomplete; no evidence will be invented" >&2; exit 2;
    }
    [[ -r "$PROBE_LOG" ]] || printf '# recovered with the original probe log unavailable\n' > "$PROBE_LOG"
    [[ -r "$OSTLER_PHASE1_VERDICTS" ]] || : > "$OSTLER_PHASE1_VERDICTS"
    echo "  recovering adjudication from saved run ${WALK_RUN_ID}; no probe is re-run"
else
    _walk_logdir="${OSTLER_WALK_STORE:-${HOME}/.ostler/walks}"
    if mkdir -p "$_walk_logdir" 2>/dev/null; then
        PROBE_LOG="${_walk_logdir}/${CUT_VERSION:-unversioned}-$(date -u +%Y%m%dT%H%M%SZ).log"
        : > "$PROBE_LOG" 2>/dev/null || PROBE_LOG=""
    fi
    if [[ -z "$PROBE_LOG" ]]; then
        PROBE_LOG="$(mktemp)"
        WALK_FALLBACK_LOG=1
        echo "  ⚠️ could not write ${_walk_logdir}; probe detail is TEMPORARY and dies with this run"
    else
        # THE LOG NAMES THE BOX IN PLAINTEXT. The walk record cannot: it stores
        # sha256(host)[0:16], because it is committed to a PUBLIC repo.
        # This file is operator-local and never tracked, so it is the correct
        # place for the plaintext. Public record: hash. Local log: host.
        {
            printf '# ostler box walk\n'
            printf '# host      %s\n' "$BOX"
            printf '# box_fp    %s\n' "$(printf '%s' "$BOX" | shasum -a 256 | cut -c1-16)"
            printf '# version   %s\n' "${CUT_VERSION:-(none given)}"
            printf '# started   %s\n' "$WALK_STARTED_AT"
            printf '# tier      %s\n' "${TIER:-full}"
            printf '# run_id    %s\n' "${WALK_RUN_ID:-pending}"
            printf '#\n'
        } > "$PROBE_LOG"
        echo "  probe detail will be kept at: ${PROBE_LOG}"
    fi
fi
WALK_STATE="${WALK_STATE:-${PROBE_LOG}.state}"
EXPECTED_FILE="${EXPECTED_FILE:-${PROBE_LOG}.expected}"
# Phase 2's box_walk_probe rows take the verdict phase 1 reaches for the same
# probe (verify_cut_manifest.py, _phase1_verdict): run_box_walk.sh appends each
# verdict to this file as it goes, with the seed fixture present, and the replay
# below reads it instead of running the script again after the forgets.
if [[ "$WALK_RECOVER" -eq 0 ]]; then
    OSTLER_PHASE1_VERDICTS="$(mktemp "${TMPDIR:-/tmp}/ostler-phase1-verdicts.XXXXXX")"
fi
export OSTLER_PHASE1_VERDICTS
# THIS WALK'S IDENTITY, written at the top of the verdicts file and re-measured
# independently before the manifest replay (verify_cut_manifest.py, _live_reuse).
# A live-state probe that PASSED in this full pass is reused by its manifest row
# only if walk id, box and installed version all still match; anything else
# re-runs the probe. The version is read off the box, not taken from the
# argument. An empty read writes no header, which makes the replay re-run.
_read_installed_version_for_reuse() {
    local v
    v="$(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$BOX" \
        'cat ~/.walk-artefact-version 2>/dev/null' 2>/dev/null | tr -d '[:space:]')"
    if [[ -z "$v" ]]; then
        v="$(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$BOX" \
            '/usr/libexec/PlistBuddy -c "Print CFBundleShortVersionString" /Applications/OstlerInstaller.app/Contents/Info.plist 2>/dev/null' 2>/dev/null \
            | tr -d '[:space:]')"
    fi
    [[ "$v" =~ ^v?[0-9]+(\.[0-9]+)*$ ]] && printf '%s' "$v"
    return 0
}
[[ -n "$WALK_RUN_ID" ]] || WALK_RUN_ID="$(basename "$PROBE_LOG")"
OSTLER_WALK_ID="$WALK_RUN_ID"
OSTLER_WALK_BOX_FP="$(printf '%s' "$BOX" | shasum -a 256 | cut -c1-16)"
_walk_ver_p1=""
[[ "$WALK_RECOVER" -eq 1 ]] || _walk_ver_p1="$(_read_installed_version_for_reuse)"
export OSTLER_WALK_ID OSTLER_WALK_BOX_FP
if [[ "$WALK_RECOVER" -eq 0 ]]; then
    {
        printf '# walk_id %s\n' "$OSTLER_WALK_ID"
        printf '# box_fp %s\n' "$OSTLER_WALK_BOX_FP"
        [[ -n "$_walk_ver_p1" ]] && printf '# installed_version %s\n' "$_walk_ver_p1"
    } >> "$OSTLER_PHASE1_VERDICTS"
fi
echo "  walk identity for verdict reuse: id=${OSTLER_WALK_ID} box_fp=${OSTLER_WALK_BOX_FP} installed_version=${_walk_ver_p1:-UNREADABLE (manifest rows will re-run)}"
# This walk's own log exists by now; the runner's previous-FAIL promotion must not
# mistake it for an unrecorded earlier walk. (Separate line: tests anchor on the
# OSTLER_BOX_HOST= line below at column 0.)
export OSTLER_CURRENT_WALK_LOG="$PROBE_LOG"
RUN_ARGS=()
SMOKE_SELECTED=""
SMOKE_NOTES=""
if [[ "${TIER:-full}" == "smoke" ]]; then
    _sel_err="$(mktemp)"
    SMOKE_SELECTED="$(python3 "${REPO_ROOT}/scripts/walk_smoke_select.py" --repo-root "$REPO_ROOT" --target-version "${CUT_VERSION}" 2>"$_sel_err")"
    _sel_rc=$?
    tee -a "$PROBE_LOG" < "$_sel_err"
    SMOKE_NOTES="$(cat "$_sel_err")"
    rm -f "$_sel_err"
    if [[ "$_sel_rc" -ne 0 || -z "$SMOKE_SELECTED" ]]; then
        echo "CANNOT-RUN: the smoke scope could not be selected (rc=${_sel_rc}). Nothing was measured; this is not a pass." | tee -a "$PROBE_LOG"
        exit 2
    fi
    printf '%s\n' "$SMOKE_SELECTED" | awk -F'\t' '{printf "  smoke probe: %s (%s)\n", $1, $3}' | tee -a "$PROBE_LOG"
    # --allow-writes: the blocking probes need their seeds, and --only alone implies read-only (no seeds).
    RUN_ARGS=(--allow-writes --only "$(printf '%s\n' "$SMOKE_SELECTED" | cut -f1 | paste -sd, -)")
fi
if [[ "$WALK_RECOVER" -eq 0 ]]; then
    if [[ "$TIER" == "smoke" ]]; then
        printf '%s\n' "$SMOKE_SELECTED" | cut -f1 > "$EXPECTED_FILE"
    else
        for _expected in "${REPO_ROOT}/scripts/box_walk_probes/probes/"*.sh; do
            basename "$_expected" .sh
        done | LC_ALL=C sort > "$EXPECTED_FILE"
    fi
fi

_post_walk_qa_on_exit() {
    local _rc=$?
    if [[ "$WALK_WRITE_COMPLETE" -eq 0 && "$WALK_RECOVER" -eq 0 && -n "$CUT_VERSION" && -r "$WALK_STATE" ]]; then
        OSTLER_WALK_RECOVER_STATE="$WALK_STATE" \
        OSTLER_WALK_RUN_ID="$WALK_RUN_ID" \
        OSTLER_WALK_TERMINATION=ABNORMAL \
        OSTLER_WALK_TERMINATION_REASON="post-walk QA exited ${_rc} before normal adjudication completed" \
            bash "$0" "$BOX" "$CUT_VERSION" >> "${PROBE_LOG}.adjudication" 2>&1 || true
        _recovered_record="${OSTLER_WALK_RECORD_DIR:-${REPO_ROOT}/walks}/${CUT_VERSION}.tsv"
        [[ "$TIER" == "smoke" ]] && _recovered_record="${OSTLER_WALK_RECORD_DIR:-${REPO_ROOT}/walks}/${CUT_VERSION}.smoke.tsv"
        if [[ ! -r "$_recovered_record" ]] || ! awk -F'\t' '$1=="record_state" && $2=="ABNORMAL" {ok=1} END {exit !ok}' "$_recovered_record"; then
            printf 'walk-record: CANNOT-RUN -- abnormal adjudication could not be persisted\n' >&2
        fi
    fi
    [[ "$WALK_FALLBACK_LOG" -eq 0 ]] || rm -f "$PROBE_LOG"
    return "$_rc"
}

if [[ -n "$CUT_VERSION" && "$WALK_RECOVER" -eq 0 ]]; then
    _state_tmp="${WALK_STATE}.tmp.$$"
    {
        printf 'version\t%s\n' "$CUT_VERSION"
        printf 'box_fp\t%s\n' "$OSTLER_WALK_BOX_FP"
        printf 'run_id\t%s\n' "$WALK_RUN_ID"
        printf 'started_at\t%s\n' "$WALK_STARTED_AT"
        printf 'probe_log\t%s\n' "$PROBE_LOG"
        printf 'phase1_verdicts\t%s\n' "$OSTLER_PHASE1_VERDICTS"
        printf 'expected_probes\t%s\n' "$EXPECTED_FILE"
    } > "$_state_tmp"
    if ! mv -f "$_state_tmp" "$WALK_STATE"; then
        rm -f "$_state_tmp"
        echo "CANNOT-RUN: could not persist walk state before the probes; refusing to run without a recovery anchor" >&2
        exit 2
    fi
    trap _post_walk_qa_on_exit EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    if [[ "$WALK_ABNORMAL" -eq 0 ]]; then
        OSTLER_WALK_RECOVER_STATE="$WALK_STATE" \
        OSTLER_WALK_RUN_ID="$WALK_RUN_ID" \
        OSTLER_WALK_TERMINATION=IN_PROGRESS \
        OSTLER_WALK_TERMINATION_REASON="walk is running; adjudication has not completed" \
            bash "$0" "$BOX" "$CUT_VERSION" > "${PROBE_LOG}.adjudication" 2>&1 || true
        _initial_record="${OSTLER_WALK_RECORD_DIR:-${REPO_ROOT}/walks}/${CUT_VERSION}.tsv"
        [[ "$TIER" == "smoke" ]] && _initial_record="${OSTLER_WALK_RECORD_DIR:-${REPO_ROOT}/walks}/${CUT_VERSION}.smoke.tsv"
        if [[ ! -r "$_initial_record" ]] || ! awk -F'\t' '$1=="record_state" && $2=="IN_PROGRESS" {ok=1} END {exit !ok}' "$_initial_record"; then
            echo "CANNOT-RUN: no fresh in-progress canonical record; no probe was run" >&2
            exit 2
        fi
    fi
fi

if [[ "$WALK_RECOVER" -eq 0 && "$WALK_ABNORMAL" -eq 0 ]]; then
    # SWAP AND PAGEOUT CURVE, FOR THE WHOLE WALK. The sampler stops itself if
    # this shell dies, so no exit path can leave it running.
    . "${REPO_ROOT}/scripts/box_walk_probes/lib/swap_curve.sh"
    _swap_saved_host="${OSTLER_BOX_HOST-}"
    OSTLER_BOX_HOST="$BOX" swap_curve_start "${PROBE_LOG%.log}.evidence"
    OSTLER_BOX_HOST="$_swap_saved_host"
    # The cut version names the ical-server pin (lib/ical_pin.sh reads cut/<version>).
    export OSTLER_CUT_VERSION="${CUT_VERSION}"
    OSTLER_BOX_HOST="$BOX" OSTLER_WALK_REMOTE_HOST="$BOX" "${REPO_ROOT}/scripts/box_walk_probes/run_box_walk.sh" ${RUN_ARGS[@]+"${RUN_ARGS[@]}"} 2>&1 | tee -a "$PROBE_LOG"
    probe_rc="${PIPESTATUS[0]}"
else
    probe_rc=2
fi

# THE COUNTS, NOT THE RETURN CODE. run_box_walk.sh exits 0 whenever
# FAIL == 0 && BROKEN == 0 -- so a walk where five probes never ran returns
# the same 0 as a walk where fourteen passed. This file's own header promises
# that a partial walk "exits non-zero", and until the counts were read that
# promise could not be kept: the verdict was invariant to coverage loss, the
# one distinction the box walk exists to make.
# THE SUMMARY LINE, NOT THE FIRST LINE THAT STARTS WITH THE WORD.
#
# This was `awk '$1 == k {print $2; exit}'` and it under-reported BROKEN to ZERO
# on every walk that had one.
#
# PASS / FAIL / CANNOT-RUN appear ONLY in the closing summary, so they parsed by
# luck. BROKEN is also a PER-PROBE LABEL in phase 1 -- "BROKEN  <name>  (self-test
# returned 0, expected 1)" -- and phase 1 comes first. So the match landed on the
# probe line, returned the probe's NAME as the count, failed the ^[0-9]+$ guard
# below, and was coerced to empty, which reads downstream as 0.
#
# MEASURED on the 2026-08-26T14:17:14Z walk of andy@192.168.1.228:
#     line  20  BROKEN   app_signature_survives_first_run  (...)   <- matched this
#     line 206  BROKEN      2                                      <- meant this
#     count_of BROKEN -> "app_signature_survives_first_run" -> record wrote 0
#
# BROKEN is the most serious state the suite has: a probe that fails its own
# negative control is measuring NOTHING, and phase 2 skips it. It was the one
# count that read zero exactly when it mattered, in the record that gates the
# customer download. Two probes were broken that run and the record said none.
#
# THE DISCRIMINATOR IS SHAPE, NOT POSITION. Summary lines are exactly two fields
# with a numeric second field. Per-probe lines carry the name and a parenthetical,
# so they are 7 or 13 fields. Anchoring on "NF == 2 && $2 is a number" cannot be
# fooled by a probe whose name happens to sort earlier, and does not depend on
# the summary staying at the bottom.
count_of() { awk -v k="$1" '$1 == k && NF == 2 && $2 ~ /^[0-9]+$/ { print $2; exit }' "$PROBE_LOG"; }
n_pass="$(count_of PASS)";       n_fail="$(count_of FAIL)"
n_cannot="$(count_of CANNOT-RUN)"; n_broken="$(count_of BROKEN)"
# ADVISORY: a probe whose walk_promote_scope.tsv row is `advisory` reported a red
# it may report without making the walk unclean. It is a measurement (so it is in
# `measured`) but is not a FAIL. Absent on an older runner: stays empty -> 0.
n_advisory="$(count_of ADVISORY)"
for v in n_pass n_fail n_cannot n_broken n_advisory; do
    [[ "${!v}" =~ ^[0-9]+$ ]] || printf -v "$v" '%s' ""
done

if [[ "$WALK_TERMINATION" != "COMPLETED" ]]; then
    # The closing summary does not exist on an interrupted run. The runner's
    # durable per-probe verdicts are the primary evidence instead.
    n_pass="$(awk -F'\t' '$2=="PASS" {n++} END {print n+0}' "$OSTLER_PHASE1_VERDICTS")"
    n_fail="$(awk -F'\t' '$2=="FAIL" {n++} END {print n+0}' "$OSTLER_PHASE1_VERDICTS")"
    n_cannot="$(awk -F'\t' '$2=="CANNOT-RUN" {n++} END {print n+0}' "$OSTLER_PHASE1_VERDICTS")"
    n_broken="$(awk -F'\t' '$2=="BROKEN" {n++} END {print n+0}' "$OSTLER_PHASE1_VERDICTS")"
    n_advisory="$(awk -F'\t' '$2=="ADVISORY" {n++} END {print n+0}' "$OSTLER_PHASE1_VERDICTS")"
fi

# THE DENOMINATOR, WHICH count_of CANNOT REACH.
#
# The runner closes with
#     of          21 probes
# which is THREE fields, so the NF==2 anchor above skips it by construction. It
# needs its own shape anchor rather than a loosened one: widening count_of to
# NF>=2 would let a per-probe line back in, which is the exact defect the NF==2
# rule was added to kill.
#
# Empty is left empty. A fabricated denominator is worse than an absent one --
# it would let the coverage line below state a ratio nobody measured.
n_probes="$(awk '$1 == "of" && NF == 3 && $2 ~ /^[0-9]+$/ && $3 == "probes" { print $2; exit }' "$PROBE_LOG")"
[[ "$n_probes" =~ ^[0-9]+$ ]] || n_probes=""
UNRUN_NAMES=""
if [[ "$WALK_TERMINATION" != "COMPLETED" ]]; then
    UNRUN_NAMES="$(awk -F'\t' 'NR==FNR {if ($1 !~ /^#/ && NF >= 2) seen[$1]=1; next} $1 ~ /^[A-Za-z0-9._-]+$/ && !seen[$1] {print $1}' \
        "$OSTLER_PHASE1_VERDICTS" "$EXPECTED_FILE")"
    _unrun_count="$(printf '%s\n' "$UNRUN_NAMES" | sed '/^$/d' | grep -c . || true)"
    n_cannot=$(( ${n_cannot:-0} + _unrun_count ))
    n_probes="$(sed '/^$/d' "$EXPECTED_FILE" | grep -c . || true)"
fi

if [[ -z "$n_pass$n_fail$n_cannot$n_broken" ]]; then
    # The summary block could not be parsed at all. That is CANNOT-RUN for
    # this script, not a pass for the box: fall back to the rc and say so.
    echo "  probes: could not parse the summary block -- falling back to rc=${probe_rc}"
    echo "  ⚠️ COUNTED AS COVERAGE LOST. A verdict nobody could read is not a clean one."
    [[ "$probe_rc" -ne 0 ]] && overall=1 || overall=2
elif [[ "${n_fail:-0}" -gt 0 || "${n_broken:-0}" -gt 0 ]]; then
    echo "  probes: REAL FAILURES (fail=${n_fail:-0} broken=${n_broken:-0})"
    overall=1
elif [[ "${n_cannot:-0}" -gt 0 ]]; then
    echo "  probes: coverage lost (cannot-run=${n_cannot})"
    echo "  ⚠️ run_box_walk.sh returned ${probe_rc} for this, which is why the"
    echo "     counts are read rather than the exit code."
    [[ "$overall" -eq 0 ]] && overall=2
else
    echo "  probes: clean (pass=${n_pass})"
fi

if [[ -n "$CUT_VERSION" && "$TIER" == "smoke" ]]; then
    echo
    echo "──── 2. CUT MANIFEST, RUNTIME PROOFS: NOT RUN (tier smoke) ──"
    echo "     A smoke walk does not replay the manifest rows. That is why it can never be CLEAN."
elif [[ -n "$CUT_VERSION" ]]; then
    echo
    echo "──── 2. CUT MANIFEST, RUNTIME PROOFS ───────────────────────"
    echo "     (these rows returned SKIP on every cut before #713 -- SKIP is"
    echo "      not a pass, so they are driven against the real box here)"
    echo
    if [[ -f "${REPO_ROOT}/cut-manifests/${CUT_VERSION}.yaml" || ( "$WALK_RECOVER" -eq 1 && -r "$MANIFEST_LOG" ) ]]; then
        # THIS RUN'S OUTPUT SURVIVES THE RUN, THE SAME WAY PROBE_LOG DOES.
        #
        # Until now this command's stdout went straight to whatever terminal
        # or CI log happened to be listening, and NOTHING here read it back --
        # so a phase-2 FAIL or CANNOT-RUN (a box_walk_probe row re-run live,
        # independently of phase 1) never reached the walk record below. That
        # is the "failed_probe_names_recorded 0 of 0" defect: a blocking probe
        # failed here, this script never looked at the output, and the record
        # named nobody. MANIFEST_LOG is that missing read-back, kept next to
        # PROBE_LOG for the same reason PROBE_LOG itself is kept: this repo is
        # public and the record can only carry NAMES, never a probe's output.
        MANIFEST_LOG="${PROBE_LOG}.manifest"
        if [[ "$WALK_RECOVER" -eq 0 ]]; then
            : > "$MANIFEST_LOG" 2>/dev/null || MANIFEST_LOG="$(mktemp)"
        fi
        # Colocates a failing probe's full stdout+stderr with this run's own
        # logs -- see scripts/verify_cut_manifest.py's _box_walk_evidence_dir.
        # Unset falls back to ~/.ostler/walks/evidence, which is correct but
        # not tied to this particular run.
        export OSTLER_BOX_WALK_EVIDENCE_DIR="${PROBE_LOG%.log}.evidence"
        # --version, NOT a positional. The first version of this line passed
        # the version positionally, argparse rejected it, and the script
        # reported "manifest: rows FAILED" -- a usage error dressed up as a
        # product defect. Caught by running it against a real box, which is
        # the only reason it is not still in here.
        #
        # PIPED THROUGH tee, NOT `$?` ON A BARE COMMAND: piping also makes
        # sys.stdout.isatty() false inside the gate, so it never emits ANSI
        # colour codes into MANIFEST_LOG -- the same reason run_box_walk.sh's
        # own PROBE_LOG capture above is plain text. PIPESTATUS[0] is the
        # gate's own exit code, not tee's.
        if [[ "$WALK_RECOVER" -eq 0 && "$WALK_ABNORMAL" -eq 0 ]]; then
            OSTLER_WALK_INSTALLED_VERSION="$(_read_installed_version_for_reuse)"
            export OSTLER_WALK_INSTALLED_VERSION
            OSTLER_BOX_HOST="$BOX" python3 "${REPO_ROOT}/scripts/verify_cut_manifest.py" \
                --version "$CUT_VERSION" --require-runtime-proofs 2>&1 | tee -a "$MANIFEST_LOG"
            manifest_rc="${PIPESTATUS[0]}"
        else
            manifest_rc=2
            echo "  manifest: recovering only the rows already present; no row is re-run"
        fi

        # NAME WHICH ROWS FAILED, THE SAME WAY THE PROBE_LOG PARSE ABOVE DOES.
        #
        # verify_cut_manifest.py prints one line per entry as
        #   "  <STATUS>  <id>  <title>"
        # and, for anything but PASS, the entry's own detail on the NEXT line.
        # Every box_walk_probe detail this file builds now starts `probe=NAME`
        # (scripts/verify_cut_manifest.py, check_box_walk_probe) precisely so
        # that name can be read back here -- the same identifier
        # walk_promote_scope.tsv and run_box_walk.sh both key on, not the
        # cut-manifest row id (which the scope file has never heard of).
        #
        # A non-box_walk_probe row (no "probe=" on the line beneath it) is
        # counted in manifest_summary_count() below but cannot be named here --
        # left unnamed, on purpose: the summary count comes from the gate's own
        # closing line, independently of this per-row parse, so a row this
        # parse cannot attribute still shows up as a gap between "named" and
        # "total" instead of silently disappearing.
        #
        # NAMED FUNCTIONS, NOT INLINE, so a test can lift them the same way
        # tests/test_walk_record_names_the_failing_probes.sh already lifts
        # section_names() out of this file.
        manifest_probe_names() { # $1 = badge (FAIL|CANNOT-RUN), $2 = log path
            awk -v want="$1" '
                $1=="FAIL" || $1=="CANNOT-RUN" {
                    badge = $1
                    if ((getline line) > 0 && index(line, "probe=") > 0) {
                        rest = substr(line, index(line, "probe=") + 6)
                        sub(/ .*/, "", rest)
                        if (rest != "" && badge == want) print rest
                    }
                    next
                }
            ' "$2"
        }
        # The independent total: the gate's own closing
        #   === Summary: N PASS  N FAIL  N SKIP  N CANNOT-RUN  (N total) ===
        # parsed the same way count_of() reads run_box_walk.sh's summary above.
        manifest_summary_count() { # $1 = badge (FAIL|CANNOT-RUN), $2 = log path
            awk -v want="$1" '
                /^=== Summary:/ {
                    for (i = 2; i <= NF; i++) {
                        if ($i == want && $(i-1) ~ /^[0-9]+$/) { print $(i-1); exit }
                    }
                }' "$2"
        }
        PHASE2_FAILED_NAMES="$(manifest_probe_names FAIL "$MANIFEST_LOG")"
        PHASE2_CANNOTRUN_NAMES="$(manifest_probe_names CANNOT-RUN "$MANIFEST_LOG")"
        PHASE2_FAIL_TOTAL="$(manifest_summary_count FAIL "$MANIFEST_LOG")"
        PHASE2_CANNOT_TOTAL="$(manifest_summary_count CANNOT-RUN "$MANIFEST_LOG")"
        [[ "$PHASE2_FAIL_TOTAL" =~ ^[0-9]+$ ]] || PHASE2_FAIL_TOTAL=0
        [[ "$PHASE2_CANNOT_TOTAL" =~ ^[0-9]+$ ]] || PHASE2_CANNOT_TOTAL=0

        if [[ "$WALK_TERMINATION" != "COMPLETED" ]]; then
            if [[ -n "$PHASE2_FAILED_NAMES" ]]; then overall=1; else overall=2; fi
        elif [[ "$manifest_rc" -ne 0 ]]; then
            echo "  manifest: rows FAILED"
            overall=1
        else
            echo "  manifest: all rows satisfied"
        fi
    else
        echo "  no cut-manifests/${CUT_VERSION}.yaml -- skipping manifest rows."
        echo "  ⚠️ COUNTED AS COVERAGE LOST, not as a pass."
        [[ "$overall" -eq 0 ]] && overall=2
    fi
fi

if [[ "$WALK_TERMINATION" != "COMPLETED" && "$overall" -eq 0 ]]; then
    overall=2
fi

echo
echo "════════════════════════════════════════════════════════════"
case "$overall" in
    0) VERDICT=CLEAN;   echo " RESULT: CLEAN WALK — everything ran and everything passed." ;;
    1) VERDICT=FAILED;  echo " RESULT: FAILED — at least one real defect on the box." ;;
    2) VERDICT=PARTIAL; echo " RESULT: PARTIAL — nothing failed, but not everything ran."
       echo "         Coverage was LOST. Do not report this as a clean walk." ;;
esac
if [[ "$TIER" == "smoke" ]]; then
    # A smoke walk is never CLEAN, whatever it measured. The verdict word itself carries the tier, so no reader that
    # looks only at `verdict` can mistake it for the launch directive's deliverable.
    case "$VERDICT" in
        CLEAN)   VERDICT=SMOKE-PASS;    echo " RESULT (tier smoke): SMOKE-PASS: the smoke scope passed. NOT a clean walk; a FULL walk is still required." ;;
        FAILED)  VERDICT=SMOKE-FAILED ;;
        PARTIAL) VERDICT=SMOKE-PARTIAL ;;
    esac
fi
echo "   finished: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "════════════════════════════════════════════════════════════"

# ── WRITE THE WALK RECORD (#844) ─────────────────────────────────────────
#
# Running this suite proved nothing about the release until the result could
# be CONSULTED. #844: nothing between "gates green" and "customer download"
# was a runtime proof, because the only runtime proof there is lived in a
# terminal that got closed. scripts/verify_walk_record.sh reads this file and
# scripts/publish_release.sh refuses to repoint ostler.ai/install.dmg without
# a CLEAN one for the exact version being published.
#
# Only written when a cut version was named: a probes-only run is a useful
# spot-check but it is not evidence about a release, and writing a record for
# "" would create a file that clears a gate for nothing.
if [[ -n "$CUT_VERSION" ]]; then
    WALK_DIR="${OSTLER_WALK_RECORD_DIR:-${REPO_ROOT}/walks}"
    mkdir -p "$WALK_DIR"
    RECORD_FINAL="${WALK_DIR}/${CUT_VERSION}.tsv"
    # A smoke record can never overwrite, or stand in for, the full record.
    [[ "$TIER" == "smoke" ]] && RECORD_FINAL="${WALK_DIR}/${CUT_VERSION}.smoke.tsv"
    RECORD="${RECORD_FINAL}.tmp.$$"
    rm -f "$RECORD"

    # THE HOST IS HASHED, NEVER RECORDED. This repo is PUBLIC and $BOX is an
    # ssh target -- routinely user@address. Writing it raw would commit an
    # operator's account name and their machine's address on every walk. The
    # hash still distinguishes "walked twice on the same box" from "walked on
    # two boxes", which is the only thing the field is for.
    BOX_FP="$(printf '%s' "$BOX" | shasum -a 256 | cut -c1-16)"

    # ── 🔴 THE VERSION MUST BE MEASURED, NOT ACCEPTED ─────────────────────
    #
    # This file gates the customer download. Until 2026-08-24 it recorded the
    # version it was TOLD -- `CUT_VERSION="${2:-}"`, written straight through --
    # and verified nothing. So a walk record could attribute real measurements
    # taken on a real box to a version that box had never run.
    #
    # It did. walks/v1.0.42.tsv says `version v1.0.42, walked_at
    # 2026-08-23T16:35:28Z, fail 4`. v1.0.42 was never installed anywhere by
    # anyone. The box held v1.0.38 -- its ~/Downloads DMG is 57,818,336 bytes,
    # the published v1.0.38 count, and the box carried exactly one install.sh
    # run header, from 21 Aug. I passed the wrong argument and the register
    # wrote it down without comment.
    #
    # A control proves your predicate, never your specimen. So: read the cut
    # version off the box and refuse to write a record that disagrees with it.
    # version_source records HOW the value was obtained, so a reader can tell a
    # measured version from an unverifiable one.
    #
    # 🔴 READ THE RIGHT BUNDLE. Three surfaces on a walked box carry a version
    # and only ONE of them is the cut. Measured on the Mini 2026-08-24:
    #
    #   /Applications/OstlerInstaller.app   1.0.43        <- THE CUT. Use this.
    #   /Applications/Ostler.app            0.7.1         hub app's own version
    #   ~/.ostler/VERSION                   hub-v0.4.61   the daemon, and stale
    #
    # The first draft of this block read Ostler.app and would have compared
    # "1.0.43" against "0.7.1" -- refusing every legitimate walk record while
    # looking like a rigorous check. A guard watching the wrong object is not a
    # weaker guard, it is a differently-wrong one.
    #
    # OstlerInstaller.app records which installer RAN, not whether it
    # succeeded. That is correct for this field: `version` says what was
    # walked; `verdict` and `fail` say how it went.
    # PREFER WHAT THE WALK SAYS IT RAN, over what happens to be in /Applications.
    #
    # 🔴 MEASURED 2026-09-04, v1.0.66 artefact walk. This gate refused to write
    # a record:
    #
    #     argument says : v1.0.66
    #     the box says  : v1.0.63  (CFBundleShortVersionString)
    #
    # The box was not lying. An ARTEFACT walk mounts the DMG and runs the
    # install.sh INSIDE it -- nothing is ever dragged to /Applications -- so
    # that path held an app a DIFFERENT run had left 13 hours earlier. The
    # DMG's own bundle was correctly stamped 1.0.66/6600.
    #
    # The comment below is right that this field means "which installer RAN".
    # On an artefact walk, /Applications cannot answer that question, and
    # reading it there is a guard watching the wrong object -- the exact
    # failure the note about 1.0.43-vs-0.7.1 already warns of, one object over.
    #
    # ttywalk.sh --from-dmg now writes ~/.walk-artefact-version from the bundle
    # it mounted. A repo walk leaves it EMPTY, so the /Applications fallback is
    # unchanged for every GUI walk, which is the flow that path was written for.
    # STORE PROVENANCE. ttywalk.sh's reset step already SAYS, in its own output,
    # that the graph, the vectors and the compiled wiki are carried over from the
    # previous install and that "any probe reading them is measuring history, not
    # this artefact". MEASURED 2026-09-05: that sentence was repeated NOWHERE
    # downstream -- 0 mentions across the probes, this file and
    # verify_walk_record.sh, against a control of 24 of 24 probes naming
    # probe_cannot_run. So a probe that failed on carried-over data arrived in
    # the record as evidence about the DMG, with nothing to say otherwise.
    #
    # An unreadable marker is recorded as unknown(...), never as a clean value.
    # An assumption here would be indistinguishable from a measurement.
    STORES_PROVENANCE="$(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$BOX" \
        'cat ~/.walk-stores-provenance 2>/dev/null' 2>/dev/null | tr -d '[:space:]')"
    case "$STORES_PROVENANCE" in
        carried-over-from-previous-install|unknown-no-reset-step|wiped-by-shipped-uninstaller*|wiped-by-explicit-store-wipe*) : ;;
        '') STORES_PROVENANCE="unknown(no ~/.walk-stores-provenance on the box; this walk predates the marker or the read failed)" ;;
        *)  STORES_PROVENANCE="unknown(marker held an unrecognised value)" ;;
    esac
    echo "  stores: ${STORES_PROVENANCE}"

    # COLD PROOF. ttywalk.sh --reset counts the files under ~/.ostler,
    # ~/Documents/Ostler and ~/Library/Application Support/Ostler* before and
    # after wiping them and writes PROVEN(...) only when 0 remain outside the
    # allowlist. v1.0.129 was walked on 123,775 carried-over files and nothing
    # in the record said so. Unreadable is NOT_COLD, never a clean value.
    COLD="$(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$BOX" \
        'cat ~/.walk-cold 2>/dev/null' 2>/dev/null | tr -d '\n\t')"
    case "$COLD" in
        PROVEN\(*|NOT_COLD\(*) : ;;
        '') COLD="NOT_COLD(no ~/.walk-cold on the box; this walk predates the marker or the read failed)" ;;
        *)  COLD="NOT_COLD(marker held an unrecognised value)" ;;
    esac
    echo "  cold:   ${COLD}"

    # GROUNDING SEED STATE. Same discipline as stores_provenance directly
    # above, and for the same reason one step further on: an unseeded box and a
    # broken product produce the SAME red from assistant_answers_grounded, and
    # until now the record could not tell them apart on any of the 17 walks
    # where that probe failed. An unreadable marker is recorded as
    # not-recorded(...), NEVER as a clean value.
    GROUNDING_SEED="$(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$BOX" \
        'cat ~/.walk-grounding-seed-run 2>/dev/null' 2>/dev/null | tr -s '[:space:]' ' ' | sed 's/ *$//')"
    case "$GROUNDING_SEED" in
        seeded*|skipped*|absent*|failed*|unrun*) : ;;
        '') GROUNDING_SEED="not-recorded(no ~/.walk-grounding-seed-run on the box; this walk predates the marker or the read failed)" ;;
        *)  GROUNDING_SEED="not-recorded(marker held an unrecognised value)" ;;
    esac
    echo "  seed:   ${GROUNDING_SEED}"

    INSTALLED_VERSION="$(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$BOX" \
        'cat ~/.walk-artefact-version 2>/dev/null' 2>/dev/null | tr -d '[:space:]')"
    if [[ -n "$INSTALLED_VERSION" ]]; then
        echo "  version source: the walk's own record of the bundle it ran (~/.walk-artefact-version)"
    else
        INSTALLED_VERSION="$(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$BOX" \
            '/usr/libexec/PlistBuddy -c "Print CFBundleShortVersionString" \
                 /Applications/OstlerInstaller.app/Contents/Info.plist 2>/dev/null' 2>/dev/null \
            | tr -d '[:space:]')"
    fi

    # A VERSION IS A SHAPE, NOT MERELY A NON-EMPTY STRING.
    #
    # PlistBuddy writes its failure to STDOUT, so `2>/dev/null` cannot suppress
    # it and the message survives `tr -d '[:space:]'` as one long token. It is
    # NON-EMPTY, so the -z check below passed and the string travelled on as a
    # version.
    #
    # With a CUT_VERSION argument that fails closed: the comparison mismatches
    # and the script refuses at exit 3. WITHOUT one -- which this script
    # explicitly invites, "or with no version argument at all and let it be
    # measured" -- the elif below records it as
    # version_source=measured(CFBundleShortVersionString), which is the one
    # thing that field exists to promise.
    #
    # Same fix as ttywalk.sh:346 and CM051 #1500/#1524: validate the shape.
    if [[ -n "$INSTALLED_VERSION" && ! "$INSTALLED_VERSION" =~ ^v?[0-9]+(\.[0-9]+)*$ ]]; then
        echo "  ⚠️  the box returned something that is not a version; discarding it." >&2
        INSTALLED_VERSION=""
    fi

    if [[ -z "$INSTALLED_VERSION" ]]; then
        VERSION_SOURCE="asserted-unverifiable(no Ostler.app on box)"
        if [[ "$WALK_TERMINATION" != "COMPLETED" ]]; then
            VERSION_SOURCE="asserted-unverifiable(version saved by ttywalk from the mounted bundle; box could not remeasure during abnormal recovery)"
        fi
        RECORDED_VERSION="$CUT_VERSION"
        echo "  ⚠️  could not read an installed version off ${BOX}."
        echo "      Recording version_source=${VERSION_SOURCE} -- a reader must NOT"
        echo "      treat this record's version as measured."
    elif [[ -z "$CUT_VERSION" ]]; then
        VERSION_SOURCE="measured(CFBundleShortVersionString)"
        RECORDED_VERSION="v${INSTALLED_VERSION#v}"
        echo "  version derived from the box: ${RECORDED_VERSION}"
    elif [[ "${CUT_VERSION#v}" == "${INSTALLED_VERSION#v}" ]]; then
        VERSION_SOURCE="measured(CFBundleShortVersionString, matches argument)"
        RECORDED_VERSION="$CUT_VERSION"
    else
        echo >&2
        echo "🔴 REFUSING TO WRITE THE WALK RECORD -- VERSION MISMATCH." >&2
        echo "   argument says : ${CUT_VERSION}" >&2
        echo "   the box says  : v${INSTALLED_VERSION#v}  (CFBundleShortVersionString)" >&2
        echo >&2
        echo "   This is the walks/v1.0.42.tsv mistake. Real measurements would be" >&2
        echo "   filed against a version this box has never run, in the file that" >&2
        echo "   gates the customer download." >&2
        echo >&2
        echo "   Re-run with the version the box actually holds, or with no version" >&2
        echo "   argument at all and let it be measured. NOT a failure of the walk --" >&2
        echo "   nothing was measured wrongly, only labelled wrongly. Exit 3." >&2
        exit 3
    fi

    # ── 🔴 ...AND A VERSION IS NOT AN IDENTIFIER OF A BUILD (#931) ────────
    #
    # Everything above measures the version harder. It cannot measure it more
    # USEFULLY, because the version does not distinguish builds of one cut:
    # CFBundleShortVersionString read "1.0.50" for eleven distinct assemblies,
    # and CFBundleVersion was frozen at 2500 for seven cuts (#703). Rigour
    # applied to the wrong quantity buys epistemic status, not discrimination.
    #
    # So record a CONTENT HASH of the artefact this box was walked with, and
    # let verify_walk_record.sh compare it to the sha256 of the file about to
    # be published. That is the only pair of values in the gate where both
    # sides are content.
    #
    # 🔴 STATE THE RESIDUAL, DO NOT BURY IT. The strongest thing reachable from
    # here is "a DMG named for this version is present on the walked box and
    # hashes to X". That is NOT proof it is the DMG that was opened: a file in
    # ~/Downloads may never have been mounted. What it does do -- and what the
    # version field cannot -- is discriminate between builds. An operator who
    # downloads a second build of the same version onto the box makes the field
    # ambiguous, and ambiguity is recorded as ambiguity below, never guessed.
    #
    # The value is written on every path so a reader is never left inferring
    # from an absent field; artefact_sha256_source says which path was taken,
    # and the gate refuses anything that is not measured(...).
    ARTEFACT_SHA="unavailable"
    ARTEFACT_SHA_SOURCE="asserted-unverifiable(not attempted)"

    _SSHQ=(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=4)
    _want_ver="${RECORDED_VERSION:-${CUT_VERSION:-}}"
    _want_ver="${_want_ver#v}"
    _want="OstlerInstaller-${_want_ver}.dmg"

    # ── FIRST: THE DMG THE WALK SAID IT STAGED (~/.walk-dmg) ─────────────
    #
    # MEASURED 2026-11-05, v1.0.124 tagged walk: the box held a STALE
    # OstlerInstaller-1.0.124.dmg in ~/Downloads (an earlier build of the same
    # version), while the walk ran --from-dmg on the release asset and staged
    # it as ~/Downloads/OstlerInstaller.dmg. The by-name search below hashed
    # the stale file and labelled it measured(...). Wrong build, right label.
    #
    # ttywalk.sh now writes one tab-separated line, version / path / sha256,
    # for the DMG it copied to the box (and removes the marker when it staged
    # nothing). That file is re-hashed HERE, on the box, and the record is
    # bound to it only when the digest equals the one the walk staged. Every
    # other outcome is asserted-unverifiable with its own reason; nothing
    # falls through to the by-name pick once a marker exists.
    #
    # RESIDUAL: the marker names the DMG an ssh walk STAGED. A console walk
    # that never ran ttywalk.sh inherits the last ssh walk's marker; the
    # version check below catches a different version, not a different build
    # of the same one.
    _mk_err="$(mktemp)"
    _marker="$("${_SSHQ[@]}" "$BOX" \
        '[ -e "$HOME/.walk-dmg" ] || exit 0; cat "$HOME/.walk-dmg"' 2>"$_mk_err")"
    _mk_rc=$?
    _mk_stderr="$(cat "$_mk_err")"
    rm -f "$_mk_err"

    if [[ "$_mk_rc" -ne 0 ]]; then
        ARTEFACT_SHA_SOURCE="asserted-unverifiable(box unreachable or walk-dmg marker unreadable, rc=${_mk_rc})"
        echo "  ⚠️  could not read the walk-dmg marker on ${BOX} (rc=${_mk_rc})."
        [[ -n "$_mk_stderr" ]] && echo "      ${_mk_stderr}"
    elif [[ -n "$_marker" ]]; then
        IFS=$'\t' read -r _mk_ver _mk_path _mk_sha <<< "$_marker"
        _mk_base="$(basename -- "${_mk_path:-none}")"
        if [[ -z "${_mk_path:-}" || ! "${_mk_sha:-}" =~ ^[0-9a-fA-F]{64}$ ]]; then
            ARTEFACT_SHA_SOURCE="asserted-unverifiable(walk-dmg marker on the box is malformed)"
            echo "  ⚠️  ~/.walk-dmg on ${BOX} is malformed; not guessing by name."
        elif [[ -n "$_want_ver" && "${_mk_ver:-}" != "$_want_ver" ]]; then
            ARTEFACT_SHA_SOURCE="asserted-unverifiable(walk-dmg marker names version ${_mk_ver:-none}, record is ${_want_ver}; stale marker)"
            echo "  ⚠️  ~/.walk-dmg names version ${_mk_ver:-none}, this record is ${_want_ver}."
        else
            _rh_out="$("${_SSHQ[@]}" "$BOX" \
                "[ -f '${_mk_path}' ] || { echo NO-FILE; exit 0; }; shasum -a 256 -- '${_mk_path}'")"
            _rh_rc=$?
            _rh="$(printf '%s' "$_rh_out" | awk 'NR==1{print $1}')"
            if [[ "$_rh_rc" -ne 0 ]]; then
                ARTEFACT_SHA_SOURCE="asserted-unverifiable(re-hash of the staged ${_mk_base} failed, rc=${_rh_rc})"
                echo "  ⚠️  could not re-hash ${_mk_base} on ${BOX} (rc=${_rh_rc})."
            elif [[ "$_rh" == "NO-FILE" ]]; then
                ARTEFACT_SHA_SOURCE="asserted-unverifiable(the staged ${_mk_base} named by the walk-dmg marker is missing from the box)"
                echo "  ⚠️  the walk staged ${_mk_base} but it is no longer on ${BOX}."
            elif [[ ! "$_rh" =~ ^[0-9a-fA-F]{64}$ ]]; then
                ARTEFACT_SHA_SOURCE="asserted-unverifiable(shasum of the staged ${_mk_base} returned no usable digest)"
                echo "  ⚠️  ${_mk_base} is on ${BOX} but shasum returned nothing usable."
            elif [[ "$_rh" != "$_mk_sha" ]]; then
                ARTEFACT_SHA_SOURCE="asserted-unverifiable(the staged ${_mk_base} now hashes ${_rh}, the walk staged ${_mk_sha}; replaced since the walk)"
                echo "  ⚠️  ${_mk_base} on ${BOX} no longer matches the DMG the walk staged."
            else
                ARTEFACT_SHA="$_rh"
                ARTEFACT_SHA_SOURCE="measured(shasum -a 256 of ${_mk_base} on the walked box, the DMG the walk staged per its walk-dmg marker; re-hash equals the staged sha)"
                echo "  artefact hashed on the box (the DMG the walk staged): ${_rh}"
            fi
        fi
    else
    # ── NO MARKER: FALL BACK TO THE FILENAME SEARCH ──────────────────────
    # A walk staged by an older ttywalk.sh, or a console walk. The by-name pick
    # is the defect above, so it is taken only when it is the ONLY candidate:
    # an unversioned OstlerInstaller.dmg (the release asset name) beside it
    # makes the field ambiguous, recorded as ambiguous rather than guessed.
    _dmg_err="$(mktemp)"
    _dmg_list="$("${_SSHQ[@]}" "$BOX" \
        'for d in "$HOME/Downloads" "$HOME/Desktop" "$HOME"; do
             [ -d "$d" ] && find "$d" -maxdepth 1 -type f \( -name "OstlerInstaller-*.dmg" -o -name "OstlerInstaller.dmg" \) -print
         done' 2>"$_dmg_err")"
    _dmg_rc=$?
    _dmg_stderr="$(cat "$_dmg_err")"
    rm -f "$_dmg_err"

    # A non-zero rc here is CANNOT-MEASURE, and its stderr is a diagnostic, not
    # a file list. Reading it as one is how rc=127 becomes a body.
    if [[ "$_dmg_rc" -ne 0 ]]; then
        ARTEFACT_SHA_SOURCE="asserted-unverifiable(box unreachable or find failed, rc=${_dmg_rc})"
        echo "  ⚠️  could not look for the walked DMG on ${BOX} (rc=${_dmg_rc})."
        [[ -n "$_dmg_stderr" ]] && echo "      ${_dmg_stderr}"
    else
        # grep -F: the pattern is a literal filename. -c is not used for the
        # decision because the empty-list case must count 0, not error.
        _matched="$(printf '%s\n' "$_dmg_list" | /usr/bin/grep -F -- "/${_want}")"
        _n_matched="$(printf '%s' "$_matched" | /usr/bin/grep -c .)"
        [[ -z "$_matched" ]] && _n_matched=0
        _bare="$(printf '%s\n' "$_dmg_list" | /usr/bin/grep -F -- "/OstlerInstaller.dmg")"
        _n_bare="$(printf '%s' "$_bare" | /usr/bin/grep -c .)"
        [[ -z "$_bare" ]] && _n_bare=0

        if [[ "$_n_matched" -eq 1 && "$_n_bare" -eq 0 ]]; then
            _hash="$("${_SSHQ[@]}" "$BOX" \
                "shasum -a 256 -- '${_matched}'" | awk '{print $1}')"
            if [[ "$_hash" =~ ^[0-9a-fA-F]{64}$ ]]; then
                ARTEFACT_SHA="$_hash"
                ARTEFACT_SHA_SOURCE="measured(shasum -a 256 of ${_want} on the walked box; presence, not proof of mount)"
                echo "  artefact hashed on the box: ${_hash}"
            else
                ARTEFACT_SHA_SOURCE="asserted-unverifiable(shasum on the box returned no usable digest)"
                echo "  ⚠️  ${_want} is on ${BOX} but shasum returned nothing usable."
            fi
        elif [[ "$_n_bare" -gt 0 ]]; then
            ARTEFACT_SHA_SOURCE="asserted-unverifiable(${_n_matched} ${_want} and ${_n_bare} unversioned OstlerInstaller.dmg on the box and no walk-dmg marker, cannot tell which was walked)"
            echo "  ⚠️  ${_n_matched} ${_want} plus ${_n_bare} OstlerInstaller.dmg on ${BOX}, no"
            echo "      walk-dmg marker. Ambiguous, so recorded as ambiguous rather than guessed."
        elif [[ "$_n_matched" -eq 0 ]]; then
            ARTEFACT_SHA_SOURCE="asserted-unverifiable(no ${_want} on the box)"
            echo "  ⚠️  no ${_want} found on ${BOX}. The walk is real; which BUILD it"
            echo "      walked cannot be established from here."
        else
            ARTEFACT_SHA_SOURCE="asserted-unverifiable(${_n_matched} copies of ${_want} on the box, cannot tell which was installed)"
            echo "  ⚠️  ${_n_matched} copies of ${_want} on ${BOX}. Ambiguous, so recorded"
            echo "      as ambiguous rather than guessed."
        fi
    fi
    fi

    if [[ "${WALK_TERMINATION:-COMPLETED}" != "COMPLETED" && "$ARTEFACT_SHA" == "unavailable" \
          && "${OSTLER_WALK_STAGED_ARTEFACT_SHA256:-}" =~ ^[0-9a-fA-F]{64}$ ]]; then
        ARTEFACT_SHA="$OSTLER_WALK_STAGED_ARTEFACT_SHA256"
        ARTEFACT_SHA_SOURCE="measured(shasum -a 256 on the driver before staging); abnormal record: the walked-box re-hash is unavailable"
    fi

    # Counts are the ones already parsed from the single probe run above --
    # the suite is deliberately not re-invoked. See the note at that call.
    # WHICH PROBES FAILED, NOT JUST HOW MANY.
    #
    # run_box_walk.sh already prints the names, under "FAILED:", "NOT MEASURED"
    # and "BROKEN". They were reaching a mktemp PROBE_LOG that this script
    # deletes on EXIT, while only the four counts were lifted into the record.
    # So the gate that decides whether customers get a build recorded `fail 5`
    # and nothing that could say which five. Two days after the v1.0.44 walk,
    # `fail 5` was the whole of what survived it.
    #
    # NAMES ONLY, never a probe's output. A probe's stdout carries paths and
    # hostnames, and this repo is public -- which is why box_fp is a hash. The
    # names are filenames under scripts/box_walk_probes/probes/ and carry
    # nothing about the box. The pattern below accepts only that shape, so a
    # line that is not a bare probe name is dropped rather than published.
    section_names() { # $1 = leading text of the section header
        awk -v hdr="$1" '
            index($0, hdr) == 1 { grab = 1; next }
            grab && $0 ~ /^[[:space:]]*$/ { exit }
            grab && $0 ~ /^  [A-Za-z0-9._-]+$/ { sub(/^  /, ""); print; next }
            grab { exit }
        ' "$PROBE_LOG"
    }
    FAILED_NAMES_P1="$(section_names 'FAILED:')"
    NOTMEAS_NAMES_P1="$(section_names 'NOT MEASURED')"
    BROKEN_NAMES="$(section_names 'BROKEN (')"
    if [[ "$WALK_TERMINATION" != "COMPLETED" ]]; then
        FAILED_NAMES_P1="$(awk -F'\t' '$2=="FAIL" && $1 ~ /^[A-Za-z0-9._-]+$/ {print $1}' "$OSTLER_PHASE1_VERDICTS")"
        NOTMEAS_NAMES_P1="$(awk -F'\t' '$2=="CANNOT-RUN" && $1 ~ /^[A-Za-z0-9._-]+$/ {print $1}' "$OSTLER_PHASE1_VERDICTS")"
        BROKEN_NAMES="$(awk -F'\t' '$2=="BROKEN" && $1 ~ /^[A-Za-z0-9._-]+$/ {print $1}' "$OSTLER_PHASE1_VERDICTS")"
        NOTMEAS_NAMES_P1="$(printf '%s\n%s\n' "$NOTMEAS_NAMES_P1" "$UNRUN_NAMES" | sed '/^$/d' | sort -u)"
    fi

    # PHASE 2 NAMES A FAILURE TOO, NOW.
    #
    # verify_cut_manifest.py re-runs every box_walk_probe row LIVE and
    # independently of phase 1 (a fixture-dependent row takes the phase 1
    # verdict instead; a live one, like no_unexpected_egress, does not), so a
    # probe can fail there without ever failing in phase 1 -- egress samples
    # network sockets on a schedule, and a real intermittent connection can
    # miss one sampling window and be caught by the other. Before this, that
    # phase-2 verdict flipped `verdict` to FAILED and named NOBODY:
    # `failed_probe_names_recorded` read "0 of 0" while a blocking probe was
    # red, and scripts/verify_walk_record.sh's promote gate could not scope
    # its decision against walk_promote_scope.tsv -- it refused unscoped,
    # correctly given what it could see, but for the wrong reason: the record
    # could have named the probe and did not.
    #
    # MERGED INTO THE SAME failed_probe/not_measured_probe ROWS AS PHASE 1,
    # not a parallel phase2_* field: scripts/verify_walk_record.sh's
    # `_NONPASS` reads exactly those two row names (`awk -F'\t' '$1=="failed_
    # probe" || $1=="not_measured_probe"'`), and a differently-named row would
    # be invisible to it. DEDUPED against phase 1 with sort -u: the same probe
    # failing in both phases is one broken probe, not two, in the promote
    # scope's eyes.
    # COUNT PROBES, NOT ROWS (v1.0.129: "7 of 11" was 7 distinct probes in 11 FAIL
    # rows, 4 of them the same probe reported by the main pass AND the manifest,
    # or by two manifest rows). Names are normalised (box-walk-, probe- prefixes
    # and hyphens) so one probe is one name wherever it was reported, and every
    # raw named row is kept as a failed_row so a reader can re-derive the count.
    FAILED_ROWS="$(printf '%s\n%s\n' "$FAILED_NAMES_P1" "${PHASE2_FAILED_NAMES:-}" | sed '/^$/d' | sed -e 's/^box-walk-//' -e 's/^probe-//' -e 's/-/_/g')"
    FAILED_NAMES="$(printf '%s\n' "$FAILED_ROWS" | sed '/^$/d' | sort -u)"
    NOTMEAS_NAMES="$(printf '%s\n%s\n' "$NOTMEAS_NAMES_P1" "${PHASE2_CANNOTRUN_NAMES:-}" | sed '/^$/d' | sort -u)"
    n_failed_named="$(printf '%s' "$FAILED_NAMES" | grep -c . || true)"
    # The denominator below is phase 1's own FAIL count PLUS phase 2's, the
    # latter read INDEPENDENTLY from the gate's closing summary line rather
    # than from the count of names just built -- deriving the denominator from
    # the same list as the numerator would make this reconciliation prove
    # nothing. A phase-2 FAIL this parse could not attribute to a named probe
    # (any manifest row that is not a box_walk_probe) still counts in
    # PHASE2_FAIL_TOTAL, so it shows up here as a gap instead of vanishing.
    n_fail_total=$(( ${n_fail:-0} + ${PHASE2_FAIL_TOTAL:-0} ))
    n_fail_rows="$n_fail_total"
    n_rows_named="$(printf '%s' "$FAILED_ROWS" | grep -c . || true)"
    n_unnamed_rows=$(( n_fail_rows - ${n_rows_named:-0} ))
    [ "$n_unnamed_rows" -lt 0 ] && n_unnamed_rows=0
    # DISTINCT probes: every distinct named probe plus every FAIL row this parse
    # could not attribute to a probe (each of those is its own unknown).
    n_fail_total=$(( ${n_failed_named:-0} + n_unnamed_rows ))

    {
        printf '# Ostler walk record -- written by scripts/post_walk_qa.sh\n'
        printf '# Read by scripts/verify_walk_record.sh, which gates the customer download.\n'
        printf '# The box is recorded as a hash: this repo is public.\n'
        printf '# version_source says how the version was obtained. Anything other than\n'
        printf '# measured(...) means the version is an assertion, not an observation.\n'
        printf '#\n'
        printf '# artefact_sha256 is the build this box was walked with. A version does\n'
        printf '# NOT identify a build -- "1.0.50" named eleven distinct assemblies -- so\n'
        printf '# this is the field the publish gate binds on. artefact_sha256_source\n'
        printf '# reads measured(...) only when the DMG was found on the box and hashed\n'
        printf '# there; that establishes WHICH BUILD, not that it was the one mounted.\n'
        printf '#\n'
        printf '# counts_scope says WHICH population pass/fail/cannot_run/broken describe.\n'
        printf '# They are phase 1 ONLY -- parsed from run_box_walk.sh. Phase 2 (the cut\n'
        printf '# manifest runtime proofs) contributes to verdict and qa_exit but emits no\n'
        printf '# counts, so it is deliberately absent from these four numbers.\n'
        printf '# failed_probe_names_recorded and the failed_probe/not_measured_probe rows\n'
        printf '# below are the EXCEPTION: those DO cover both phases, because a phase-2-\n'
        printf '# only failure still has to reach scripts/verify_walk_record.sh by name or\n'
        printf '# its promote gate cannot scope its decision and refuses unscoped.\n'
        printf '# READ verdict AND qa_exit FOR THE WHOLE-SUITE RESULT. The four counts are\n'
        printf '# a subset and summing them will not reconcile against the console tally --\n'
        printf '# 2026-08-24 that mismatch (13 here vs 33 on console) was carried for hours\n'
        printf '# as an unexplained discrepancy in a v1.0.44 verdict that was correct all\n'
        printf '# along, because these keys were unqualified.\n'
        printf 'walk_id\t%s\n' "$(printf '%s' "$WALK_RUN_ID" | tr '\t\n\r' '   ')"
        printf 'walk_started_at\t%s\n' "$WALK_STARTED_AT"
        printf 'record_state\t%s\n' "$WALK_TERMINATION"
        printf 'termination_reason\t%s\n' "$(printf '%s' "$WALK_TERMINATION_REASON" | tr '\t\n\r' '   ')"
        printf 'evidence_log\t%s\n' "$PROBE_LOG"
        printf 'version\t%s\n'        "$RECORDED_VERSION"
        printf 'version_source\t%s\n' "$VERSION_SOURCE"
        printf 'artefact_sha256\t%s\n'        "$ARTEFACT_SHA"
        printf 'artefact_sha256_source\t%s\n' "$ARTEFACT_SHA_SOURCE"
        printf 'walked_at\t%s\n'   "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        printf 'box_fp\t%s\n'      "$BOX_FP"
        # walk_kind is the field scripts/verify_walk_record.sh reads before it will
        # authorise a promote. `thin` is what an ssh walk writes and it is the
        # default, so a record that predates this field, or one written by a
        # walk that declared nothing, can never read as console.
        printf 'tier\t%s\n' "$TIER"
        if [[ "$TIER" == "smoke" ]]; then
            printf 'tier_note\tsmoke: blocking + install-path + changed-component probes only; cut-manifest runtime proofs NOT run; cannot be CLEAN; a full walk is required before any console walk and any public tag\n'
            printf '%s\n' "${SMOKE_NOTES:-}" | while IFS= read -r _sn; do [ -n "$_sn" ] && printf 'smoke_note\t%s\n' "$(printf '%s' "$_sn" | tr '\t' ' ')"; done
            printf '%s\n' "$SMOKE_SELECTED" | while IFS=$'\t' read -r _sp _sc _sw; do [ -n "$_sp" ] && printf 'smoke_probe\t%s\t%s\n' "$_sp" "$_sc"; done
        else
            printf 'tier_note\tfull: everything; required before any console walk and any public tag\n'
        fi
        printf 'walk_kind\t%s\n'        "$WALK_KIND"
        printf 'walk_kind_source\t%s\n' "$WALK_KIND_SOURCE"
        # Every change to a settle/wait budget, or removed wait, vs the previous instrument is stated in the record.
        printf 'wait_changes\twiki-summaries: waited once before usage_journal_producers (kickstart early, no early wait), budget %ss, same predicate; was a blocking early wait of %ss plus a second wait of %ss on cannot-run. early pass: off by default (full pass makes every assertion it makes). CONVERGE predicate and budget unchanged.\n' \
            "${OSTLER_WIKI_WAIT_SECOND_BUDGET_S:-2700}" "${OSTLER_WIKI_WAIT_BUDGET_S:-900}" "${OSTLER_WIKI_WAIT_SECOND_BUDGET_S:-2700}"
        if [[ -n "${OSTLER_WALK_NOTES:-}" ]]; then printf 'walk_notes\t%s\n' "$(printf '%s' "$OSTLER_WALK_NOTES" | tr '\t\n\r' '   ')"; fi
        printf '#\n'
        printf '# instrument_rev answers the question this record has never\n'
        printf '# answered: WHICH PROBES graded that artefact. The subject is\n'
        printf '# named six ways above -- version, version_source,\n'
        printf '# artefact_sha256, artefact_sha256_source, box_fp, walked_at --\n'
        printf '# and the instrument was named nowhere.\n'
        printf '#\n'
        printf '# It matters because the probes do NOT come from the artefact. In\n'
        printf '# --from-dmg mode ttywalk.sh copies the .app Resources verbatim,\n'
        printf '# and gui/project.yml bundles box_walk_probes ZERO times, so the\n'
        printf '# suite that runs is the one in THIS checkout. A walk is therefore\n'
        printf '# artefact X judged by instrument Y, and only X was recorded.\n'
        printf '#\n'
        printf '# The case that forced it: no_person_holds_two_contact_cards\n'
        printf '# gained a collision-opportunity measure in #1549. Before it, a\n'
        printf '# clean graph printed a bare pass; after it, the same graph prints\n'
        printf '# EARNED or UNEXERCISED. BOTH WRITE THE SAME `pass` HERE. Reading\n'
        printf '# this file later, nobody could tell an earned zero from a vacuous\n'
        printf '# one -- which is the exact distinction that probe exists to make.\n'
        printf '#\n'
        printf '# instrument_source says HOW the value was obtained, same idiom as\n'
        printf '# version_source. A sha that does not describe the probes that ran\n'
        printf '# is worse than no sha, so local edits under box_walk_probes are\n'
        printf '# named rather than hidden behind a clean-looking commit id.\n'
        printf '#\n'
        printf '# 🔴 A CLEAN SHA DOES NOT MEAN main. It means the probes are EXACTLY\n'
        printf '# that commit, which may be a branch, a tag or a detached head. The\n'
        printf '# v1.0.71 walk ran from a harness branch that was main plus five\n'
        printf '# reset fixes: a correct, clean, committed sha that was nonetheless\n'
        printf '# not main. Resolve the sha before assuming the lineage -- this\n'
        printf '# field answers WHICH probes ran, never WHERE they came from.\n'
        printf 'instrument_rev\t%s\n'    "$INSTRUMENT_REV"
        printf 'instrument_source\t%s\n' "$INSTRUMENT_SOURCE"
        printf '#\n'
        printf '# stores_provenance answers the question every store-reading probe\n'
        printf '# begs and none of them state: was the graph this walk measured\n'
        printf '# CREATED by this artefact, or CARRIED OVER from a previous install?\n'
        printf '# A red from no_person_holds_two_contact_cards, people_stores_reconcile\n'
        printf '# or people_count_agreement means something different in each case. A\n'
        printf '# reset does NOT wipe: ttywalk.sh runs the shipped uninstaller if it can\n'
        printf '# find one and says so when it cannot.\n'
        # %s, NOT %%s. `%%` is an ESCAPED percent, so the old line emitted the
        # LITERAL two characters "%s" and silently discarded $STORES_PROVENANCE.
        # Measured 2026-09-07 on the only two records written since this field
        # was added -- both v1.0.71 walks -- and both read `stores_provenance %s`.
        # The nine older committed records predate the field entirely, which is
        # why the estate looks clean: the denominator of records that COULD
        # carry the value is 2, and 2 of 2 are wrong.
        printf 'stores_provenance\t%s\n' "$STORES_PROVENANCE"
        printf '#\n'
        printf '# cold answers whether the box held NO Ostler state before the install:\n'
        printf '# PROVEN(...) carries the per-root file counts before and after the wipe;\n'
        printf '# NOT_COLD(...) means carried-over state may sit under every count in this\n'
        printf '# record. verify_walk_record.sh refuses verdict CLEAN without cold PROVEN.\n'
        printf 'cold\t%s\n' "$COLD"
        printf '#\n'
        printf '# grounding_seed answers the one question assistant_answers_grounded\n'
        printf '# begs and has never stated: was this box SEEDED before the probe\n'
        printf '# asked? An unseeded box and a broken product produce the SAME red.\n'
        printf '# That probe is red on 17 of the 21 committed records, and not one\n'
        printf '# of them says which kind of red it was. Five states: seeded,\n'
        printf '# skipped, absent, failed, unrun -- plus not-recorded when the\n'
        printf '# marker could not be read, which is NOT the same as unrun.\n'
        printf 'grounding_seed\t%s\n' "$GROUNDING_SEED"
        printf 'counts_scope\tbox_walk_probes_only(phase1); verdict+qa_exit+failed_probe_names_recorded+failed_probe+not_measured_probe cover all phases\n'
        if [[ "$WALK_TERMINATION" == "COMPLETED" ]]; then
            printf 'coverage_complete\tyes; normal adjudication reached the end of the selected phases\n'
        elif [[ "$WALK_TERMINATION" == "IN_PROGRESS" ]]; then
            printf 'coverage_complete\tno; walk still running, every probe without a durable verdict is named not_measured_probe\n'
        else
            printf 'coverage_complete\tno; abnormal termination, every probe without a durable verdict is named not_measured_probe\n'
            if [[ -z "${MANIFEST_LOG:-}" || ! -r "${MANIFEST_LOG:-/nonexistent}" ]]; then
                printf 'not_measured_coverage\tcut_manifest_runtime_proofs(no manifest output survived this run)\n'
            elif ! grep -q '^=== Summary:' "$MANIFEST_LOG"; then
                printf 'not_measured_coverage\tcut_manifest_runtime_proofs(interrupted before its closing summary; only named rows already in the log are reported)\n'
            fi
        fi
        printf 'pass\t%s\n'        "${n_pass:-0}"
        printf 'fail\t%s\n'        "${n_fail:-0}"
        printf 'cannot_run\t%s\n'  "${n_cannot:-0}"
        printf 'broken\t%s\n'      "${n_broken:-0}"
        printf 'advisory\t%s\n'    "${n_advisory:-0}"
        for _adv in $(awk '$1=="ADVISORY" && NF==2 && $2 !~ /^[0-9]+$/ {print $2}' "$PROBE_LOG"); do
            printf 'advisory_probe\t%s\n' "$_adv"
        done
        # COVERAGE, WHICH THE FOUR COUNTS ABOVE DO NOT CARRY.
        #
        # A BROKEN probe is counted in `broken` and then SKIPPED in phase 2 --
        # run_box_walk.sh:201-204 `case " $BROKEN_LIST " in ... continue`. It
        # therefore lands in exactly one bucket whether or not it measured
        # anything, so pass+fail+cannot_run+broken reaches the probe count
        # EITHER WAY.
        #
        # ⇒ that sum is a completeness check on ACCOUNTING and a bad one on
        # MEASUREMENT. On walks/v1.0.50.tsv it read 7+7+6+1 = 21 = the probe
        # count, as cleanly as if all 21 had run. Twenty had. The store-port
        # probe was broken, phase 2 stepped over it, and that walk took NO
        # store-port measurement at all -- on the STORE-EXPOSURE FINDING that
        # this probe exists to detect.
        #
        # DELIBERATELY NOT WRITTEN AS A BARE "#550". That integer means three
        # different things in three namespaces, and this file lives in the one
        # where GitHub turns it into a link:
        #     CM051 PR #550   "a kinship word is never a name"   <- what a
        #                      reader of this repo is sent to
        #     agent register  the store-exposure finding          <- what is meant
        # The probe's own header says "#550" five times and means the register.
        # Name the object, not the integer.
        #
        # The number that carries coverage is pass+fail+cannot_run, and it is
        # stated here rather than left to be derived, because a rising `broken`
        # silently converts measurements into non-measurements while the sum
        # stays perfect. Found by TNM 2026-08-30, sharpening my own reading of
        # the same reconciliation.
        _measured=$(( ${n_pass:-0} + ${n_fail:-0} + ${n_cannot:-0} + ${n_advisory:-0} ))
        if [ -n "$n_probes" ]; then
            # Reconcile IN THE FILE. If the buckets ever stop partitioning the
            # suite, the record says so instead of a reader assuming they did.
            if [ "$(( _measured + ${n_broken:-0} ))" -eq "$n_probes" ]; then
                _recon="buckets partition the suite"
            else
                _recon="DOES NOT RECONCILE -- $(( _measured + ${n_broken:-0} )) bucketed vs ${n_probes} probes"
            fi
            printf 'measured\t%s of %s (pass+fail+cannot_run+advisory; a broken probe is SKIPPED in phase 2 and measures nothing) -- %s\n' \
                   "$_measured" "$n_probes" "$_recon"
        else
            printf 'measured\t%s of UNKNOWN (probe total not parseable from the run log, so coverage cannot be stated -- this is not a claim that coverage was full)\n' \
                   "$_measured"
        fi
        # WHERE THE TIME GOES (names and seconds only, never probe output): the slowest phase-2 probes and the slowest
        # manifest-replay rows, as printed by run_box_walk.sh and verify_cut_manifest.py. Absent = that phase did not print any.
        sed -n 's/^ *TIMING top15 probe=\([A-Za-z0-9_]*\) seconds=\([0-9]*\).*/timing_phase2_probe\t\1\t\2/p' "$PROBE_LOG"
        sed -n 's/^ *TIMING phase2_probes_total seconds=\([0-9]*\).*/timing_phase2_probes_total\t\1/p' "$PROBE_LOG"
        if [[ -n "${MANIFEST_LOG:-}" && -r "${MANIFEST_LOG:-/nonexistent}" ]]; then
            sed -n 's/^ *TIMING manifest_top15 probe=\([A-Za-z0-9_-]*\) seconds=\([0-9.]*\).*/timing_manifest_row\t\1\t\2/p' "$MANIFEST_LOG"
            sed -n 's/^ *TIMING manifest_total rows=[0-9]* box_walk_rows=[0-9]* seconds=\([0-9.]*\).*/timing_manifest_total\t\1/p' "$MANIFEST_LOG"
        fi
        printf 'verdict\t%s\n'     "$VERDICT"
        printf 'qa_exit\t%s\n'     "$overall"
        # WHICH data_conservation RUN COUNTS (Archie ruling: the manifest replay; the
        # in-walk run is advisory). Two verdicts for one probe in one walk was walk 131's finding.
        # shellcheck source=../scripts/box_walk_probes/lib/counted_run.sh
        . "${REPO_ROOT}/scripts/box_walk_probes/lib/counted_run.sh"
        counted_run_row "${MANIFEST_LOG:-}"
        # RECONCILE THE NAMES AGAINST THE COUNT, IN THE FILE.
        # If the parser above ever stops matching -- a header reworded, an
        # indent changed -- it returns nothing and the record would quietly go
        # back to counts with no names, which is the exact blindness being
        # fixed and would look like a clean walk with nothing to report. This
        # line makes that visible to anyone reading the record.
        #
        # THE DENOMINATOR NOW COVERS BOTH PHASES (n_fail_total = phase 1's
        # n_fail + phase 2's PHASE2_FAIL_TOTAL), even though the `fail` row
        # two lines above stays phase-1-only -- see counts_scope. This field
        # answers a different question than that row: not "how many phase-1
        # probes failed" but "of everything that failed anywhere, how many did
        # we manage to name". Reading `fail` and `failed_probe_names_recorded`
        # as the same population is the mistake this comment exists to head
        # off.
        printf 'failed_probe_names_recorded\t%s of %s\n' "${n_failed_named:-0}" "${n_fail_total:-0}"
        printf '%s\n' "$FAILED_NAMES"  | while IFS= read -r _n; do [ -n "$_n" ] && printf 'failed_probe\t%s\n' "$_n"; done
        # 🔴 AND THE SAME COURTESY FOR THE FAILURES, WHICH NEVER GOT IT.
        #
        # MEASURED on walks/v1.0.68.tsv: the record carries
        # `not_measured_reasons` telling a reader where the CANNOT-RUN
        # explanations live, and for the five `failed_probe` rows it carries
        # nothing at all. So the record explains why it could not LOOK, and
        # says nothing about what it SAW -- and a FAIL is the more serious of
        # the two states.
        #
        # run_box_walk.sh has captured these since #1348: it builds FAIL_REASONS
        # and prints them under "WHAT EACH FAILURE FOUND". A reader of the
        # record has no way to know that block exists, and would reasonably
        # infer the reasons were never captured. That is the same wrong
        # inference the not_measured_reasons row was added to prevent.
        #
        # WITHHELD FOR THE SAME REASON, NOT A DIFFERENT ONE: probe_fail details
        # interpolate ${OSTLER_BOX_HOST}, store URLs, ~/.ostler/... paths and
        # record counts, and walks/ is a PUBLIC repo. This row is a pointer,
        # never the prose.
        #
        # NOW POINTS AT BOTH PHASES. A name in FAILED_NAMES can have come from
        # phase 1 (console, under "WHAT EACH FAILURE FOUND"), phase 2 ($MANIFEST_LOG,
        # operator-local, named earlier in this script), or both -- the reader
        # is sent to whichever survives on their own box rather than told which
        # phase produced which name, because that would mean publishing the
        # phase split itself, and the split carries no information a reader
        # needs that "check both logs" does not already give them.
        if [ -n "$FAILED_NAMES" ]; then
            printf 'failed_probe_reasons\twithheld(public repo); phase 1 -- run_box_walk.sh prints them under "WHAT EACH FAILURE FOUND"; phase 2 -- the cut-manifest gate'"'"'s own log on the walked box, and any full_output=... path it names\n'
        fi
        # THE REASONS ARE WITHHELD, AND THE RECORD SAYS SO RATHER THAN LEAVING
        # A READER TO CONCLUDE NONE EXIST.
        #
        # run_box_walk.sh now prints the missing prerequisite for every
        # CANNOT-RUN, because lib/probe.sh requires probe_cannot_run() to name
        # it. Those strings are NOT published here: measured across the 90
        # probe_cannot_run call sites in 21 of 21 probes, they interpolate
        # ${OSTLER_BOX_HOST}, $LOG_PATH, ~/.ostler/... and in one case raw ssh
        # stderr. walks/ is committed to a PUBLIC repo, which is the same
        # reason box_fp is a hash and the reason section_names() above accepts
        # bare probe names and nothing else.
        #
        # Redacting 90 free-prose sites would fail open on the first one that
        # gained a new path, so the reasons stay on the console and this row
        # says where to look. A reader who sees not_measured_probe rows and no
        # explanation would otherwise reasonably infer the reason was never
        # captured -- which was true until 2026-08-30 and is now not.
        # NOW POINTS AT BOTH PHASES, for the same reason failed_probe_reasons
        # does above.
        if [ -n "$NOTMEAS_NAMES" ]; then
            printf 'not_measured_reasons\twithheld(public repo); phase 1 -- run_box_walk.sh prints them under "PREREQUISITES THAT WERE ABSENT"; phase 2 -- the cut-manifest gate'"'"'s own log on the walked box, and any full_output=... path it names\n'
        fi
        printf '%s\n' "$FAILED_ROWS" | while IFS= read -r _n; do [ -n "$_n" ] && printf 'failed_row\t%s\n' "$_n"; done
        printf '%s\n' "$NOTMEAS_NAMES" | while IFS= read -r _n; do [ -n "$_n" ] && printf 'not_measured_probe\t%s\n' "$_n"; done
        printf '%s\n' "$BROKEN_NAMES"  | while IFS= read -r _n; do [ -n "$_n" ] && printf 'broken_probe\t%s\n' "$_n"; done
    } > "$RECORD"

    # ── CLASSIFY THE FAILURES AGAINST HISTORY, WHILE THE RECORD IS BEING BORN ──
    #
    # Andy, 2026-09-07: nobody goes back to the last successful walk to work out
    # what a failure is a regression OF, so the same ground gets reinvented. The
    # gate that now requires an answer is tests/test_a_walk_failure_is_classified.sh.
    # This is the half that makes complying free: the record arrives classified
    # rather than waiting for someone to remember.
    #
    # ⚠️ FAIL-SOFT, DELIBERATELY. A walk that completed must never be lost
    # because a classifier could not run. If it fails, the record keeps every
    # measurement it already has and says so in a row, and the GATE is what
    # refuses -- an unclassified record is caught where refusing is safe, not
    # here where it would throw away a walk.
    _triage="${REPO_ROOT}/scripts/walk_regression_triage.sh"
    if [ -x "$_triage" ] || [ -f "$_triage" ]; then
        if _rows="$(bash "$_triage" --emit-rows "$RECORDED_VERSION" 2>/dev/null)"; then
            if [ -n "$_rows" ]; then
                printf '%s\n' "$_rows" >> "$RECORD"
                echo "  classified $(printf '%s\n' "$_rows" | grep -c .) failing probe(s) against walk history"
            fi
        else
            printf 'regression_of_status\tCANNOT-RUN: walk_regression_triage.sh --emit-rows failed; classify by hand before committing\n' >> "$RECORD"
            echo "  ⚠️  could not classify the failures automatically -- run scripts/walk_regression_triage.sh ${RECORDED_VERSION}"
        fi
    else
        printf 'regression_of_status\tCANNOT-RUN: scripts/walk_regression_triage.sh not present in this tree\n' >> "$RECORD"
    fi

    # ── THE OWNER'S IDENTITY MUST NOT REACH A PUBLIC RECORD ──────────────
    #
    # walks/ is committed to a PUBLIC repo. Before this record can be
    # committed, count (never print) lines carrying any value from the
    # operator-local owner file, with a positive control that must match. A
    # hit moves the record OUT of the repo, so there is nothing to commit; a
    # scan that cannot run does the same and says CANNOT-RUN. (walk #31,
    # 2026-10-18; see scripts/lib_walk_owner.sh.)
    # ── NO HOME DIRECTORY IN ANY FIELD (v1.0.123, CM051 #3318) ──────────
    # A home path names the account. Rewritten to ~ over the WHOLE record,
    # then re-checked; a survivor refuses the record exactly as the owner
    # scan below does. See scripts/lib_walk_record_paths.sh.
    # shellcheck source=scripts/lib_walk_record_paths.sh
    source "${REPO_ROOT}/scripts/lib_walk_record_paths.sh"
    if ! walk_record_tildeize "$RECORD"; then
        rm -f "$RECORD"
        echo "  🔴 walk record DELETED: a home path could not be removed from it, and walks/ is public."
        echo "  This walk is NOT recorded: CANNOT-RUN."
        exit 2
    fi
    # shellcheck source=scripts/lib_walk_owner.sh
    source "${REPO_ROOT}/scripts/lib_walk_owner.sh"
    _owner_rc=0
    walk_owner_scan_record "$RECORD" "$(walk_owner_default_file)" || _owner_rc=$?
    if [[ "$_owner_rc" -ne 0 ]]; then
        _q="${OSTLER_WALK_QUARANTINE_DIR:-$HOME/.ostler-walk-quarantine}"
        mkdir -p "$_q" && chmod 700 "$_q"
        _qf="${_q}/$(basename "$RECORD").$(date -u +%Y%m%dT%H%M%SZ)"
        if mv "$RECORD" "$_qf"; then
            echo "  🔴 walk record QUARANTINED outside the repo: ${_qf}"
        else
            rm -f "$RECORD"
            echo "  🔴 walk record could not be moved and was DELETED; nothing is left to commit"
        fi
        [[ "$_owner_rc" -eq 1 ]] && echo "     it carries the operator's owner identity (count above, values not printed)." \
                                 || echo "     the owner-identity scan could not run, so the record is not safe to commit."
        echo "  This walk is NOT recorded: CANNOT-RUN."
        exit 2
    fi

    if ! mv -f "$RECORD" "$RECORD_FINAL"; then
        rm -f "$RECORD"
        echo "  walk record CANNOT-RUN: atomic rename to ${RECORD_FINAL} failed" >&2
        exit 2
    fi
    RECORD="$RECORD_FINAL"
    WALK_WRITE_COMPLETE=1

    echo
    echo "  walk record written: ${RECORD}"
    if [[ "$TIER" == "smoke" ]]; then
        echo "  This is a SMOKE record (verdict ${VERDICT}). It does not release anything and is not a clean walk."
        echo "  Run the FULL tier before any console walk and before any public tag."
    elif [[ "$overall" -eq 0 ]]; then
        echo "  ⚠️  COMMIT IT. The customer download for ${CUT_VERSION} stays pointed at"
        echo "      the PREVIOUS release until this file is on main:"
        echo "          git add ${RECORD#"${REPO_ROOT}/"} && git commit"
    else
        echo "  This record is NOT clean, so it will not release ${CUT_VERSION} to customers."
        echo "  Fix the box, re-walk, and let it overwrite this file."
    fi
fi

if declare -F swap_curve_stop >/dev/null; then
    OSTLER_BOX_HOST="$BOX" swap_curve_stop
    OSTLER_BOX_HOST="$_swap_saved_host"
fi
WALK_WRITE_COMPLETE=1
exit "$overall"
