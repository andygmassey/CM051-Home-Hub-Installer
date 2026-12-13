"""A stable paired census answers agreement without a vector-queue wait.

The v1.0.121 trial's 100-person gap was embed lag. A stable MISMATCH with vectors
still pending therefore retains the drain discriminator: an empty awaiting set,
or the writer's own marker saying a later run completed with people still
missing, makes the gap gradable. No signal inside that mismatch bound is
CANNOT-RUN. A stable AGREEING pair returns before the drain, including when an
unrelated pending vector exists. The tolerance and cap are unchanged; every case
here runs with cap 0.

The fast path is tested with zero-second stability polling, synthetic stores and
a non-empty awaiting set. A real mismatch still fails, and unstable or unreadable
inputs remain CANNOT-RUN. The historical filename is retained so the existing CI
wiring still runs both the fast-path and drain-era controls.

Real components: the shipped probe, people_rules.py and _wiki_people_count, with
stand-in Oxigraph, Qdrant and Doctor. The writer thread models the fda-rerun tick.
Synthetic data only. PROBE_SUBJECT=<path> runs another copy for a red control.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("pyoxigraph")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import test_people_count_one_definition as base  # noqa: E402

World, API, seed_graph = base.World, base.API, base.seed_graph
PROBE = Path(os.environ.get("PROBE_SUBJECT") or base.PROBE)
MARKER = ".ostler/state/source_activity/people_index.tsv"


@pytest.fixture()
def world():
    w = World()
    base.server.QDRANT_URL = w.qdrant
    yield w
    w.close()


def stamp(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts if ts is not None else time.time()))


def write_marker(home, status="ok", ts=None):
    p = home / MARKER
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("source=people_index\nlast_run_at=%s\nlast_status=%s\nlast_success_at=%s\nwriter=ostler-fda\n"
                 % (stamp(), status, stamp(ts)))


def run_probe(w, tmp_path, probe=None, drain_wait=40, interval=3600,
              stability_step=1, stability_wait=20, doctor_url=None):
    home = tmp_path / "acct"
    (home / ".ostler" / "secrets").mkdir(parents=True, exist_ok=True)
    (home / ".ostler" / "secrets" / "store-curl.conf").write_text('header = "Authorization: Bearer t"\n')
    env = dict(os.environ, HOME=str(home), OSTLER_BOX_HOST="",
               OSTLER_OXIGRAPH_URL=w.oxi + "/query", OSTLER_QDRANT_URL=w.qdrant,
               OSTLER_DOCTOR_PEOPLE_URL=(doctor_url or w.doctor) + "/api/v1/hydration/status",
               OSTLER_PEOPLE_RULES_DIR=str(API), NO_PROXY="127.0.0.1,localhost",
               OSTLER_PEOPLE_STABILITY_STEP_S=str(stability_step),
               OSTLER_PEOPLE_STABILITY_WAIT_S=str(stability_wait),
               OSTLER_PEOPLE_CONVERGE_WAIT_S="0", OSTLER_PROBE_STATE_DIR=str(tmp_path / "pstate"),
               OSTLER_PEOPLE_EMBED_DRAIN_STEP_S="1", OSTLER_PEOPLE_EMBED_DRAIN_WAIT_S=str(drain_wait),
               OSTLER_PEOPLE_FDA_INTERVAL_S=str(interval),
               # cap 0: ANY gap fails. The shipped cap (5) and percentage are not touched.
               OSTLER_PEOPLE_TOLERANCE_PCT="100", OSTLER_PEOPLE_TOLERANCE_CAP="0")
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
        env.pop(k, None)
    t0 = time.time()
    r = subprocess.run(["bash", str(probe or PROBE)], env=env, capture_output=True, text=True, timeout=300)
    text = r.stdout + r.stderr
    v = next((ln.split("VERDICT:")[1].strip() for ln in text.splitlines() if "VERDICT:" in ln), "NONE")
    return v, text, time.time() - t0


def lagging_world(w, tmp_path):
    """Graph holds a, b, c; the vector store holds only a, b: c is in the embed queue."""
    seed_graph(w)
    w.point("a", "Jane Doe")
    w.point("b", "John Smith")
    return tmp_path / "acct"


def after(delay, fn):
    t = threading.Timer(delay, fn)
    t.daemon = True
    t.start()
    return t


def test_stable_agreement_with_a_pending_vector_returns_without_drain(world, tmp_path):
    """Graph c is awaiting a vector, while orphan x keeps both visible counts at 3.
    The old unconditional drain expires with no marker; the paired census answers now."""
    seed_graph(world)
    world.point("a", "Jane Doe")
    world.point("b", "John Smith")
    world.point("x1", "Sam Patel")
    v, text, took = run_probe(world, tmp_path, drain_wait=6, stability_step=0)
    assert v.startswith("PASS"), text
    assert "oxigraph=3 doctor=3" in text, text
    assert "awaiting-vector count 1 is not a prerequisite" in text, text
    assert "without an embed-drain wait" in text, text
    assert "NO DRAIN SIGNAL" not in text, text
    assert took < 5, "the zero-sleep stable census did not complete promptly (%.1fs)" % took


def test_real_mismatch_with_no_pending_vector_fails_without_drain(world, tmp_path):
    seed_graph(world)
    base.seed_qdrant_named(world)
    world.point("x1", "Sam Patel")
    v, text, took = run_probe(world, tmp_path, drain_wait=6, stability_step=0)
    assert v.startswith("FAIL"), text
    assert "oxigraph=3 doctor=4 differ by 1" in text, text
    assert "awaiting-vector set is empty" in text, text
    assert took < 5, "an empty-queue mismatch waited for drain (%.1fs)" % took


def test_unstable_paired_census_remains_cannot_run(world, tmp_path):
    """Alternating 10/10 and 10/11 pairs never earn a verdict from an instant."""
    counter = tmp_path / "doctor-reads"
    controls = f"""
count_oxigraph() {{ printf '200\\n' > "$_OX_CODE_FILE"; printf '10'; }}
count_doctor() {{
    local n=0
    [ ! -f {shlex.quote(str(counter))} ] || n="$(wc -l < {shlex.quote(str(counter))} | tr -d ' ')"
    printf 'read\\n' >> {shlex.quote(str(counter))}
    if [ $((n % 2)) -eq 0 ]; then printf '10'; else printf '11'; fi
}}
"""
    src = PROBE.read_text()
    marker = '\nprobe_main "$@"\n'
    assert marker in src
    mutant = PROBE.parent / (".mutant_unstable_census_%d.sh" % os.getpid())
    mutant.write_text(src.replace(marker, "\n" + controls + marker))
    try:
        v, text, _ = run_probe(world, tmp_path, probe=mutant, stability_step=1, stability_wait=3)
    finally:
        mutant.unlink()
    assert v.startswith("CANNOT-RUN"), text
    assert "never stopped moving" in text, text


def test_unreadable_doctor_remains_cannot_run(world, tmp_path):
    seed_graph(world)
    base.seed_qdrant_named(world)
    v, text, _ = run_probe(world, tmp_path, doctor_url="http://127.0.0.1:9", stability_step=0)
    assert v.startswith("CANNOT-RUN"), text
    assert "1 of 2 count surfaces readable" in text, text


def test_green_mid_lag_waits_for_the_vector_then_agrees(world, tmp_path):
    home = lagging_world(world, tmp_path)
    after(8, lambda: world.point("c", "Mary Jones"))      # the vector lands ~8 s in
    v, text, took = run_probe(world, tmp_path)
    assert v.startswith("PASS"), text
    assert "oxigraph=3 doctor=3" in text, text
    assert "embed queue: EMPTY" in text, text
    assert "holding the reads until people_index has run" in text, text
    assert took > 7, "it did not wait for the drain (%.1fs)" % took


def test_embed_lag_is_not_graded_as_a_disagreement(world, tmp_path):
    """The trial's probe (PROBE_SUBJECT) FAILS this same lag. Run against the new probe
    this asserts the new probe does NOT, which is the point; the RED is shown by running
    this test with PROBE_SUBJECT set to the trial copy."""
    lagging_world(world, tmp_path)
    after(8, lambda: world.point("c", "Mary Jones"))
    v, text, _ = run_probe(world, tmp_path)
    assert not v.startswith("FAIL"), "graded embed lag as a disagreement:\n" + text


def test_cannot_run_when_the_drain_signal_never_arrives(world, tmp_path):
    home = lagging_world(world, tmp_path)
    # A marker from 50 minutes ago is no drain signal (it predates the sighting) but is
    # inside cadence (one interval = 60 min): the writer is alive, so CANNOT-RUN, never FAIL.
    write_marker(home, "ok", ts=time.time() - 3000)
    v, text, _ = run_probe(world, tmp_path, drain_wait=6)
    assert v.startswith("CANNOT-RUN"), text
    assert "NO DRAIN SIGNAL ARRIVED" in text, text
    assert "1 customer-visible graph people still had no vector" in text, text
    assert "last_status=ok" in text, text


def test_cannot_run_when_there_is_no_marker_at_all(world, tmp_path):
    lagging_world(world, tmp_path)
    v, text, _ = run_probe(world, tmp_path, drain_wait=5)
    assert v.startswith("CANNOT-RUN"), text
    assert "last_status=-" in text, text


def test_a_failed_index_run_is_not_a_drain(world, tmp_path):
    home = lagging_world(world, tmp_path)
    # Stamped ~12 s in, i.e. AFTER the probe's first sighting (the stability phase
    # takes ~5 s): a run that errored after the people were seen drained nothing.
    after(12, lambda: write_marker(home, "error"))
    v, text, _ = run_probe(world, tmp_path, drain_wait=22)
    assert v.startswith("CANNOT-RUN"), text


def test_a_real_drop_is_still_a_fail_not_a_wait(world, tmp_path):
    """people_index COMPLETES a run after the sighting and the person still has no
    vector: that is a drop. It is graded (FAIL), never waited out and never CANNOT-RUN."""
    home = lagging_world(world, tmp_path)
    # Stamped ~12 s in, AFTER the first sighting (the stability phase takes ~5 s).
    # A marker stamped before the sighting is a run that cannot have seen these
    # people, and rightly does not count (see the CANNOT-RUN tests).
    after(12, lambda: write_marker(home, "ok"))
    v, text, took = run_probe(world, tmp_path, drain_wait=60)
    assert v.startswith("FAIL"), text
    assert "STILL have no vector" in text, text
    assert "oxigraph=3 doctor=2 differ by 1" in text, text
    assert took < 50, "it waited out the bound instead of grading the drop"


def test_control_nothing_waiting_does_not_wait(world, tmp_path):
    seed_graph(world)
    base.seed_qdrant_named(world)
    v, text, took = run_probe(world, tmp_path)
    assert v.startswith("PASS"), text
    assert "without an embed-drain wait" in text, text
    assert "holding the reads" not in text, text


def test_nameless_people_never_hold_the_probe_and_both_sides_exclude_them(world, tmp_path):
    """Two nameless WhatsApp provisionals sit in the graph with no vector, by design, and
    a nameless point sits in Qdrant. Both sides exclude them via is_countable_person
    (#3245): graph 3 = Doctor 3, and the probe does not wait for vectors that never come."""
    seed_graph(world)                         # a, b, c named + p1, p2 nameless + m1 merged
    base.seed_qdrant_named(world)
    base.seed_qdrant_hidden(world)            # a nameless point, a JID, a short code
    assert base.server._wiki_people_count() == 3
    v, text, took = run_probe(world, tmp_path, drain_wait=6)
    assert v.startswith("PASS"), text
    assert "oxigraph=3 doctor=3" in text, text
    assert "stubs=2" in text, text
    assert "without an embed-drain wait" in text, text


def test_mutant_counting_nameless_in_the_queue_is_caught(world, tmp_path):
    """Sensitivity: a probe whose awaiting-embed set counted the nameless nodes would wait
    for vectors that never come (CANNOT-RUN). The control above passes only because it does not."""
    seed_graph(world)
    base.seed_qdrant_named(world)
    # Keep the visible census in DISAGREE so this sensitivity arm reaches the
    # drain path instead of being bypassed by the new agreeing fast path.
    world.point("x1", "Sam Patel")
    src = PROBE.read_text()
    needle = "        if not hidden:\n            vo += 1; countable_uris.add(u)\n"
    assert needle in src
    # The probe sources ../lib/probe.sh relative to itself, so the mutant sits
    # beside it and is removed in the finally (the same pattern as
    # scripts/tests/test_people_count_agreement_probe.sh).
    mutant = PROBE.parent / (".mutant_embed_drain_%d.sh" % os.getpid())
    mutant.write_text(src.replace(needle, "        countable_uris.add(u)\n        if not hidden:\n            vo += 1\n"))
    try:
        v, text, _ = run_probe(world, tmp_path, probe=mutant, drain_wait=5)
    finally:
        mutant.unlink()
    assert v.startswith("CANNOT-RUN"), text


def test_a_dead_indexer_at_expiry_is_a_fail_not_a_cannot_run(world, tmp_path):
    """The bound expires with people still waiting and people_index last succeeded MORE
    than 2 intervals ago: the vector indexer is dead, a product defect. FAIL, never PASS,
    never CANNOT-RUN. RED on the previous head, which graded this CANNOT-RUN."""
    home = lagging_world(world, tmp_path)
    write_marker(home, "ok", ts=time.time() - 3 * 3600)     # 3 intervals ago
    v, text, took = run_probe(world, tmp_path, drain_wait=5)
    assert v.startswith("FAIL"), text
    assert "vector indexer is not running" in text, text
    assert "more than 2 fda-rerun intervals" in text, text
    assert took < 60, "it waited for real instead of the injected bound (%.1fs)" % took


def test_a_live_indexer_at_expiry_is_a_cannot_run(world, tmp_path):
    """Same expiry, the indexer last succeeded within cadence (10 minutes ago): it is alive
    and had not got to these people. CANNOT-RUN, never FAIL, never PASS."""
    home = lagging_world(world, tmp_path)
    write_marker(home, "ok", ts=time.time() - 600)
    v, text, _ = run_probe(world, tmp_path, drain_wait=5)
    assert v.startswith("CANNOT-RUN"), text
    assert "NO DRAIN SIGNAL ARRIVED" in text, text
    assert "vector indexer is not running" not in text, text


def test_the_staleness_boundary_is_two_intervals(world, tmp_path):
    """The same marker age flips on the interval, not on a hardcoded number: 90 s old is
    FAIL when an interval is 30 s (3 intervals) and CANNOT-RUN when it is 3600 s."""
    home = lagging_world(world, tmp_path)
    write_marker(home, "ok", ts=time.time() - 90)
    v, text, _ = run_probe(world, tmp_path, drain_wait=4, interval=30)
    assert v.startswith("FAIL"), text
    v, text, _ = run_probe(world, tmp_path, drain_wait=4, interval=3600)
    assert v.startswith("CANNOT-RUN"), text


def test_the_default_bound_is_one_interval_plus_margin_and_at_least_70_minutes(world, tmp_path):
    """No injected bound: read the budget the shipped default announces, then stop the
    probe (it would otherwise wait ~70 real minutes). Own process group, killed by PID."""
    import signal
    lagging_world(world, tmp_path)
    home = tmp_path / "acct"
    (home / ".ostler" / "secrets").mkdir(parents=True, exist_ok=True)
    (home / ".ostler" / "secrets" / "store-curl.conf").write_text('header = "Authorization: Bearer t"\n')
    env = dict(os.environ, HOME=str(home), OSTLER_BOX_HOST="",
               OSTLER_OXIGRAPH_URL=world.oxi + "/query", OSTLER_QDRANT_URL=world.qdrant,
               OSTLER_DOCTOR_PEOPLE_URL=world.doctor + "/api/v1/hydration/status",
               OSTLER_PEOPLE_RULES_DIR=str(API), NO_PROXY="127.0.0.1,localhost",
               OSTLER_PEOPLE_STABILITY_STEP_S="1", OSTLER_PEOPLE_STABILITY_WAIT_S="20",
               OSTLER_PEOPLE_CONVERGE_WAIT_S="0", OSTLER_PROBE_STATE_DIR=str(tmp_path / "pstate"),
               OSTLER_PEOPLE_TOLERANCE_PCT="100", OSTLER_PEOPLE_TOLERANCE_CAP="0")
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY",
              "OSTLER_PEOPLE_EMBED_DRAIN_WAIT_S", "OSTLER_PEOPLE_FDA_INTERVAL_S",
              "OSTLER_PEOPLE_EMBED_DRAIN_MARGIN_S"):
        env.pop(k, None)
    proc = subprocess.Popen(["bash", str(PROBE)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, start_new_session=True)
    budget = None
    try:
        deadline = time.time() + 120
        for line in proc.stdout:
            if "(budget " in line:
                budget = int(line.split("(budget ")[1].split("s)")[0])
                break
            if time.time() > deadline:
                break
    finally:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
    assert budget is not None, "the probe never announced its wait budget"
    assert budget >= 70 * 60, budget
    assert budget == 3600 + 600, budget
