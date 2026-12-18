#!/usr/bin/env bash
# derived_preferences_runs -- on enabled boxes, prove the derive engine runs; on
# this release's disabled boxes, prove the agent is absent and the state discloses it.
# (smart-prefs, v1.0.118, BLOCKING. OS003 docs/SMART_PREFERENCES_SPEC.md "Done means PROVEN".)
#
# WALK_READ_ONLY: imports in the cm019 venv, reads the status file, the log and the LaunchAgent plist.
# Judged by lib/smart_prefs.py from counts and yes/no facts only; no real
# preference label, digest line or brief sentence leaves the box. Enabled boxes
# seed the synthetic fixture before phase 2; disabled boxes write no fixture.
# Nothing it could not measure is a pass: CANNOT-RUN names the missing prerequisite.
# RED today (v1.0.116 shape): no pyyaml / no derive tree in the cm019 venv, or no completed pass.
set -u
. "$(dirname "$0")/../lib/probe.sh"
. "$(dirname "$0")/../lib/smart_prefs_seed.sh"

PROBE_NAME="derived_preferences_runs"
PROBE_QUESTION="do imports and a completed derive pass with a scheduled agent hold when enabled, or does the disabled release have no agent and an explicit disabled state record?"

self_test() {
    smart_prefs_self_test
}

run_probe() {
    smart_prefs_run "derived_preferences_runs" "box-runs" "cm019"
}

probe_main "$@"
