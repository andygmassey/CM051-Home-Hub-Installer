"""no_person_holds_two_contact_cards must RUN, not pass vacuously, on a cold walk box (CM051 #2545 gate).

v1.0.115 (walk34) graded the BLOCKING probe CANNOT-RUN on a cold account (no Contacts).
#3072 r1 wrote six cards straight into the graph: no syncer, no resolver, no vector,
every number unique. The probe then hit its own "GUARD IS UNEXERCISED" pass (now CANNOT-RUN), and the
six Persons had no Qdrant point (people_stores_reconcile red, people_count_agreement
over its cap). This is the redesign: the walk seeds through the SHIPPED paths.

WHAT RUNS FOR REAL (nothing below is a mock of the code under test):
  * the box-side seed script itself (lib/contact_cards_seed.sh), under bash, in a fake
    $HOME whose two venv pythons are wrappers onto this repo's vendored trees;
  * the vendored contact_syncer (`--vcf`, the installed command line), ostler_fda
    pwg_ingest.ingest_imessage and dedupe_merge.run;
  * the shipping probes (no_person_holds_two_contact_cards, people_stores_reconcile,
    people_count_agreement) against the result.
WHAT IS STOOD IN FOR: the three servers. Oxigraph is an rdflib graph over loopback HTTP,
the embedder is a deterministic /api/embed, Qdrant is a REST subset (collections, upsert,
retrieve, scroll, delete, count) over a dict. The Doctor's hydration status is derived
the way ical-server derives it (contacts count = Qdrant people points).

Every name, number and address is synthetic (registry cast tokens, example.com, the
Ofcom drama range).
"""
from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import site
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib", reason="rdflib backs the in-memory graph")
for _m in ("httpx", "vobject", "qdrant_client", "rapidfuzz", "phonenumbers"):
    pytest.importorskip(_m)

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "scripts" / "box_walk_probes" / "lib"
PROBES = ROOT / "scripts" / "box_walk_probes" / "probes"
SEED_SH = LIB / "contact_cards_seed.sh"
sys.path.insert(0, str(LIB))
import contact_cards_fixture as fx  # noqa: E402

PWG = "https://schema.ostler.ai/ontology#"
CUSTOMER = PWG + "person_customer_synthetic_1"
DIM = 8


# --------------------------------------------------------------------- servers
def _serve(handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


class Stores:
    def __init__(self):
        self.g = rdflib.Graph()
        self.points = {}          # qdrant id -> {"vector": [...], "payload": {...}}
        self.collections = set()
        self.embed_fails = False
        outer = self

        class Oxi(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                self.send_response(code)
                self.send_header("Content-Type", "application/sparql-results+json")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("query", [""])[0]
                self._send(200, outer.g.query(q).serialize(format="json"))

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                if self.path.startswith("/update"):
                    outer.g.update(body)
                    self._send(204, b"")
                    return
                if (self.headers.get("Content-Type") or "").startswith("application/x-www-form-urlencoded"):
                    body = urllib.parse.parse_qs(body).get("query", [""])[0]
                self._send(200, outer.g.query(body).serialize(format="json"))

        class Embed(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if outer.embed_fails:
                    self.send_response(500)
                    self.end_headers()
                    return
                texts = body.get("input") or []
                vecs = [[(hash((t, i)) % 1000) / 1000.0 for i in range(DIM)] for t in texts]
                out = json.dumps({"embeddings": vecs}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(out)

        class Qdrant(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _j(self, result, code=200):
                out = json.dumps({"result": result, "status": "ok", "time": 0.0}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(out)

            def _body(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                return json.loads(raw) if raw else {}

            @staticmethod
            def _match(pt, flt):
                for cond in (flt or {}).get("must", []):
                    if pt["payload"].get(cond["key"]) != cond["match"]["value"]:
                        return False
                return True

            def do_GET(self):
                p = urllib.parse.urlparse(self.path).path
                if p == "/":
                    return self._j({"title": "fake", "version": "1.9.0"})
                m = re.match(r"^/collections/([^/]+)(/exists)?$", p)
                if m and m.group(2):
                    return self._j({"exists": m.group(1) in outer.collections})
                if m:
                    if m.group(1) not in outer.collections:
                        return self._j({"error": "not found"}, 404)
                    return self._j({"status": "green", "points_count": len(outer.points),
                                    "vectors_count": len(outer.points),
                                    "config": {"params": {"vectors": {"size": DIM, "distance": "Cosine"}}}})
                self._j({"collections": [{"name": c} for c in sorted(outer.collections)]})

            def do_PUT(self):
                p = urllib.parse.urlparse(self.path).path
                b = self._body()
                m = re.match(r"^/collections/([^/]+)$", p)
                if m:
                    outer.collections.add(m.group(1))
                    return self._j(True)
                if re.match(r"^/collections/[^/]+/points$", p):
                    for pt in b.get("points", []):
                        outer.points[pt["id"]] = {"vector": pt.get("vector"), "payload": pt.get("payload") or {}}
                    return self._j({"operation_id": 0, "status": "completed"})
                if re.match(r"^/collections/[^/]+/index$", p):
                    return self._j({"operation_id": 0, "status": "completed"})
                self._j(True)

            def do_POST(self):
                p = urllib.parse.urlparse(self.path).path
                b = self._body()
                if p.endswith("/points/scroll"):
                    pts = [{"id": i, "payload": v["payload"]} for i, v in outer.points.items()
                           if self._match(v, b.get("filter"))]
                    return self._j({"points": pts[: int(b.get("limit") or 10)], "next_page_offset": None})
                if p.endswith("/points/delete"):
                    gone = [i for i, v in outer.points.items()
                            if (b.get("points") and i in b["points"]) or
                            (b.get("filter") and self._match(v, b["filter"]))]
                    for i in gone:
                        del outer.points[i]
                    return self._j({"operation_id": 0, "status": "completed"})
                if p.endswith("/points/count"):
                    return self._j({"count": sum(1 for v in outer.points.values() if self._match(v, b.get("filter")))})
                if p.endswith("/points"):
                    ids = b.get("ids") or []
                    return self._j([{"id": i, "payload": outer.points[i]["payload"], "vector": outer.points[i]["vector"]}
                                    for i in ids if i in outer.points])
                self._j(True)

        class Doctor(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                # ical-server api_hydration_status: contacts phase count = Qdrant people points.
                n = len(outer.points)
                out = json.dumps({"phases": [{"key": "contacts", "state": "done" if n else "pending",
                                              "count": n}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(out)

        self.srvs = []
        for name, h in (("oxi", Oxi), ("embed", Embed), ("qdrant", Qdrant), ("doctor", Doctor)):
            s, url = _serve(h)
            self.srvs.append(s)
            setattr(self, name, url)

    def close(self):
        for s in self.srvs:
            s.shutdown()

    def person_count(self):
        return len(list(self.g.query(
            "PREFIX p:<%s> SELECT DISTINCT ?x WHERE { ?x a p:Person }" % PWG)))


# TEST-HARNESS RNG CONTROL, nothing shipped is touched. contact_syncer mints a card's Person id
# from uuid4; dedupe_merge keeps the lexicographically first URI as survivor, and the iMessage
# node's URI is a fixed uuid5 ("person_c525..."). So which node survives is a coin flip per run
# (~23% the iMessage node). With CCS_CARD_ID=high the card id sorts after it, with =low before it.
CARD_ID_SHIM = """import importlib.machinery, importlib.util, os, sys, uuid
# chain to the NEXT sitecustomize first: Homebrew's own one is what puts its site-packages on the path
_here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.machinery.PathFinder.find_spec(
    "sitecustomize", [p for p in sys.path if os.path.abspath(p or ".") != _here])
if _spec and _spec.loader:
    _spec.loader.exec_module(importlib.util.module_from_spec(_spec))
_mode = os.environ.get("CCS_CARD_ID")
if _mode:
    _n = [0]
    def _fake():
        _n[0] += 1
        return uuid.UUID(("f" if _mode == "high" else "0") + "%03x" % _n[0] + "0" * 28)
    uuid.uuid4 = _fake
"""


@pytest.fixture(autouse=True)
def _pin_survivor_order(monkeypatch):
    """The iMessage-survivor order is the shape [116] fixes (see the negative control). Pin the order every test runs in (low = card node survives); the high-order tests
    set it explicitly, so nothing here is a coin flip."""
    monkeypatch.setenv("CCS_CARD_ID", "low")


@pytest.fixture()
def stores():
    s = Stores()
    yield s
    s.close()


@pytest.fixture()
def home(tmp_path, stores):
    """A fake box account: the two installed venv pythons are wrappers that run this
    repo's vendored trees, pointed at the stand-in servers."""
    h = tmp_path / "acct"
    secrets = h / ".ostler" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "store-curl.conf").write_text('header = "Authorization: Bearer testtoken"\n')
    # THE SHIPPED WRITER, WHERE THE INSTALL PUTS IT (install.sh: cp ostler_fda -> FDA_DIR).
    # people_stores_reconcile reads its service rule from here, so the box layout must hold.
    (h / ".ostler" / "fda-module").mkdir(parents=True)
    (h / ".ostler" / "fda-module" / "ostler_fda").symlink_to(ROOT / "vendor" / "ostler_fda")
    env = ("export OXIGRAPH_URL=%s QDRANT_URL=%s EMBED_OLLAMA_URL=%s DEFAULT_COUNTRY_CODE=44 "
           "USER_ID=walkowner STATE_FILE=%s NO_PROXY=127.0.0.1,localhost PYTHONDONTWRITEBYTECODE=1 "
           "PYTHONUSERBASE=%s\n"
           % (stores.oxi, stores.qdrant, stores.embed, h / "state.json", site.getuserbase()))
    shim = h / "pyshim"
    shim.mkdir()
    (shim / "sitecustomize.py").write_text(CARD_ID_SHIM)
    for rel, pp in ((".ostler/import-pipeline/.venv/bin/python", "vendor/cm041"),
                    (".ostler/services/email-ingest/.venv/bin/python", "vendor")):
        w = h / rel
        w.parent.mkdir(parents=True)
        if rel.startswith(".ostler/import-pipeline"):
            # FAITHFUL TO THE BOX (v1.0.116 walk34, "No module named contact_syncer"): the
            # installed pipeline venv does NOT carry contact_syncer on its path. The code
            # sits as packages in $PIPE (import-pipeline/), so it imports only when cwd or
            # PYTHONPATH says so. A wrapper that put vendor/cm041 on PYTHONPATH hid that.
            pipe = h / ".ostler" / "import-pipeline"
            for ent in (ROOT / "vendor" / "cm041").iterdir():
                if ent.is_dir() and not ent.name.startswith((".", "__")):
                    (pipe / ent.name).symlink_to(ent)
            pyp = str(shim)
        else:
            pyp = ":".join([str(shim)] + [str(ROOT / x) for x in (pp, "vendor/cm041")])
        w.write_text("#!/bin/bash\n%sexport PYTHONPATH=%s${PYTHONPATH:+:$PYTHONPATH}\nexec %s \"$@\"\n"
                     % (env, pyp, sys.executable))
        w.chmod(0o755)
    # the ingest module reads OXIGRAPH_URL at import; dedupe_merge too (os.getenv). Both come from env.
    return h


def _box_env(home, stores):
    return dict(os.environ, HOME=str(home), OSTLER_OXIGRAPH_URL=stores.oxi + "/query",
                OSTLER_QDRANT_URL=stores.qdrant, OSTLER_DOCTOR_PEOPLE_URL=stores.doctor + "/api/v1/hydration/status",
                OXIGRAPH_URL=stores.oxi, QDRANT_URL=stores.qdrant, OSTLER_BOX_HOST="", NO_PROXY="127.0.0.1,localhost",
                PYTHONDONTWRITEBYTECODE="1",
                # people_count_agreement imports the shipped people predicate
                # (#3202); on a box it lives in ~/.ostler/services/shared.
                OSTLER_PEOPLE_RULES_DIR=str(ROOT / "vendor" / "cm041" / "assistant_api"))


def seed_script(home, mutate=None):
    """The shipping box-side script, as _ccs_apply_script prints it, run under bash."""
    out = subprocess.run(["bash", "-c", 'source "%s"; _ccs_apply_script' % SEED_SH],
                         env=dict(os.environ, HOME=str(home)), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    script = out.stdout
    if mutate:
        before = script
        script = mutate(script)
        assert script != before, "mutant did not change the script"
    return script


def run_seed(home, stores, mutate=None):
    r = subprocess.run(["bash", "-c", seed_script(home, mutate)], env=_box_env(home, stores),
                       capture_output=True, text=True, timeout=180)
    state = (r.stdout.strip().splitlines() or ["<no output>"])[-1]
    return state, r.stdout + r.stderr


def forget_script(home, mutate=None):
    out = subprocess.run(["bash", "-c", 'source "%s"; _ccs_forget_script' % SEED_SH],
                         env=dict(os.environ, HOME=str(home)), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    script = out.stdout
    if mutate:
        before = script
        script = mutate(script)
        assert script != before, "mutant did not change the script"
    return script


def run_forget(home, stores, mutate=None):
    r = subprocess.run(["bash", "-c", forget_script(home, mutate)], env=_box_env(home, stores),
                       capture_output=True, text=True, timeout=120)
    return (r.stdout.strip().splitlines() or ["<no output>"])[-1]


def probe(name, home, stores, extra=None):
    env = _box_env(home, stores)
    env.update(extra or {})
    r = subprocess.run(["bash", str(PROBES / (name + ".sh"))], env=env, capture_output=True, text=True, timeout=300)
    text = r.stdout + r.stderr
    v = next((ln.split("VERDICT:")[1].strip() for ln in text.splitlines() if "VERDICT:" in ln), "NONE")
    return v, text


def live_persons(stores, phone):
    return len(list(stores.g.query(
        'PREFIX p:<%s> SELECT DISTINCT ?x WHERE { ?x a p:Person ; p:hasIdentifier ?i . '
        '?i p:identifierValue "%s" . FILTER NOT EXISTS { ?x p:mergedInto ?m } }' % (PWG, phone))))


# ------------------------------------------------------------------ the tests
def test_cold_graph_is_cannot_run_the_v1_0_115_shape(stores, home):
    v, text = probe("no_person_holds_two_contact_cards", home, stores)
    assert v.startswith("CANNOT-RUN"), text
    assert "ZERO icloud_contact_uid identifiers" in text


def test_the_seed_goes_through_the_shipped_paths_and_lands_every_property(stores, home):
    state, log = run_seed(home, stores)
    assert state == "seeded", log
    # vectors from the syncer's own embed + upsert, one per live card Person
    assert stores.person_count() == len(fx.CARDS)
    assert len(stores.points) == len(fx.CARDS)
    # the nameless number: exactly one live holder (card + handle folded)
    assert live_persons(stores, fx.NAMELESS_PHONE) == 1
    # the household landline: two people, kept apart (RULE 2) = a real opportunity
    assert live_persons(stores, fx.HOUSEHOLD_PHONE) == 2
    # the handle really arrived through ingest: an imessage-labelled identifier exists
    assert bool(stores.g.query('PREFIX p:<%s> ASK { ?i p:identifierLabel "IMESSAGE" ; p:identifierValue "%s" }'
                               % (PWG, fx.NAMELESS_PHONE)).askAnswer)


def test_seeded_run_exercises_the_guard_and_passes(stores, home):
    assert run_seed(home, stores)[0] == "seeded"
    v, text = probe("no_person_holds_two_contact_cards", home, stores)
    assert v.startswith("PASS"), text
    assert "ZERO candidate merge pairs" not in text, text
    assert "so the zero was earned, not vacuous" in text, text
    m = re.search(r"collision opportunities: (\d+) Person node", text)
    assert m and int(m.group(1)) >= 1, text
    assert "EXAMINED: %d icloud_contact_uid" % len(fx.CARDS) in text, text


def test_the_r1_direct_insert_is_cannot_run_not_a_vacuous_pass(stores, home):
    """The control for the finding: six cards written straight into the graph, unique
    numbers. The probe is CANNOT-RUN (it used to PASS), and says the guard was never asked."""
    t = []
    for n in range(1, 7):
        p = "<%sperson_direct%d>" % (PWG, n)
        i = "<%sid_direct%d>" % (PWG, n)
        t += ["%s a pwg:Person" % p, "%s pwg:hasIdentifier %s" % (p, i), "%s a pwg:PersonIdentifier" % i,
              '%s pwg:identifierType "icloud_contact_uid"' % i, '%s pwg:identifierValue "DIRECT-%d"' % (i, n)]
        j = "<%sid_directp%d>" % (PWG, n)
        t += ["%s pwg:hasIdentifier %s" % (p, j), '%s pwg:identifierType "phone"' % j,
              '%s pwg:identifierValue "+4477009002%02d"' % (j, n)]
    stores.g.update("PREFIX pwg: <%s> INSERT DATA { %s }" % (PWG, " . ".join(t)))
    v, text = probe("no_person_holds_two_contact_cards", home, stores)
    assert v.startswith("CANNOT-RUN"), text
    assert "ZERO candidate merge pairs" in text and "6 distinct icloud_contact_uid" in text, text
    assert len(stores.points) == 0, "and not one of those Persons has a vector"


def test_probe_still_fails_when_a_duplicate_card_is_forced(stores, home):
    assert run_seed(home, stores)[0] == "seeded"
    # force the defect: card 1's Person also holds card 2's uid
    stores.g.update(
        'PREFIX pwg: <%s> INSERT { ?p pwg:hasIdentifier <urn:x:dupuid> . <urn:x:dupuid> pwg:identifierType '
        '"icloud_contact_uid" ; pwg:identifierValue "%s" } WHERE { ?p pwg:hasIdentifier ?i . '
        '?i pwg:identifierValue "%s" }' % (PWG, fx.card_uid(2), fx.card_uid(1)))
    v, text = probe("no_person_holds_two_contact_cards", home, stores)
    assert v.startswith("FAIL"), text
    assert "1 Person node(s) each carry 2+ distinct icloud_contact_uid" in text


def test_people_stores_reconcile_passes_with_the_seed(stores, home):
    assert run_seed(home, stores)[0] == "seeded"
    v, text = probe("people_stores_reconcile", home, stores,
                    seed_knobs(home))
    assert v.startswith("PASS"), text


def test_people_stores_reconcile_is_red_for_the_r1_shape(stores, home):
    """Control: Persons in the graph with no vector read red on the SAME probe."""
    assert run_seed(home, stores)[0] == "seeded"
    stores.points.clear()
    v, text = probe("people_stores_reconcile", home, stores,
                    {"OSTLER_PROBE_RECONCILE_GAP_S": "0", "OSTLER_PROBE_TILE_GAP_S": "0"})
    assert not v.startswith("PASS"), text


def test_people_count_agreement_passes_with_the_seed_and_the_cap_is_a_probe_tolerance(stores, home):
    assert run_seed(home, stores)[0] == "seeded"
    knobs = {"OSTLER_PEOPLE_STABILITY_STEP_S": "1", "OSTLER_PEOPLE_STABILITY_WAIT_S": "10",
             "OSTLER_PEOPLE_CONVERGE_WAIT_S": "0", "OSTLER_PROBE_STATE_DIR": str(home / "pstate")}
    v, text = probe("people_count_agreement", home, stores, knobs)
    assert v.startswith("PASS"), text
    assert "oxigraph SPARQL count : %d" % len(fx.CARDS) in text, text
    assert "doctor api count      : %d" % len(fx.CARDS) in text, text
    # control: without vectors the Doctor count is 0 and the same probe is not a pass.
    # Every seeded person is now waiting for a vector (the embed queue, v1.0.121), and
    # no people_index run completes after they are seen, so there is no drain signal:
    # CANNOT-RUN after a short bound (the shipped bound is 70 minutes), never a PASS.
    stores.points.clear()
    v2, text2 = probe("people_count_agreement", home, stores,
                      dict(knobs, OSTLER_PEOPLE_EMBED_DRAIN_STEP_S="1", OSTLER_PEOPLE_EMBED_DRAIN_WAIT_S="4"))
    assert not v2.startswith("PASS"), text2
    assert v2.startswith("CANNOT-RUN") and "NO DRAIN SIGNAL ARRIVED" in text2, text2


def test_real_contacts_seed_only_the_two_lookalike_controls_and_cleanup_preserves_the_customer(stores, home):
    stores.g.update(
        'PREFIX pwg: <%s> INSERT DATA { <%s> a pwg:Person ; pwg:displayName "Sam Doe" ; '
        'pwg:hasIdentifier <urn:x:c> . <urn:x:c> pwg:identifierType "icloud_contact_uid" ; '
        'pwg:identifierValue "SYNTH-REAL" }' % (PWG, CUSTOMER))
    state, log = run_seed(home, stores)
    assert state == "seeded-lookalikes", log
    assert stores.person_count() == 3, log
    assert live_persons(stores, "+447700900109") == 1
    assert not stores.g.query(
        'PREFIX pwg: <%s> ASK { ?p pwg:hasIdentifier ?i . ?i pwg:identifierValue "%s" }'
        % (PWG, fx.card_uid(1))).askAnswer, "the full cold-box cast must not enter a real-contact box"
    assert uri_of(stores, LOOKALIKE) in embedded_uris(stores)
    assert uri_of(stores, LOOKALIKE_NOPHONE) in embedded_uris(stores)
    v, text = probe("people_stores_reconcile", home, stores, seed_knobs(home))
    assert v.startswith("PASS"), text
    assert "look-alike control, phone        : 1/1" in text, text
    assert run_forget(home, stores) == "removed"
    assert stores.person_count() == 1
    assert embedded_uris(stores) == {CUSTOMER}


def test_a_second_seed_is_idempotent(stores, home):
    assert run_seed(home, stores)[0] == "seeded"
    n_g, n_p = len(stores.g), len(stores.points)
    assert run_seed(home, stores)[0] == "seeded"
    assert stores.person_count() == len(fx.CARDS) and len(stores.points) == n_p


def test_forget_removes_the_cast_graph_and_vectors_and_spares_the_customer(stores, home):
    stores.g.update(
        'PREFIX pwg: <%s> INSERT DATA { <%s> a pwg:Person ; pwg:displayName "Bob Jones" }' % (PWG, CUSTOMER))
    cust_triples = len(stores.g)
    assert run_seed(home, stores)[0] == "seeded"
    # a customer point must survive too
    stores.points["cust-point"] = {"vector": [0.0] * DIM, "payload": {"person_uri": CUSTOMER}}
    seed_dir = home / ".ostler" / "walk-seed" / "contact-cards"
    assert seed_dir.is_dir() and (seed_dir / "cards.vcf").exists()
    assert run_forget(home, stores) == "removed"
    assert not seed_dir.exists(), "forget left ~/.ostler/walk-seed/contact-cards behind"
    assert len(stores.g) == cust_triples, "forget left or took triples that were not the cast's"
    # the shipped reconcile also embedded the customer's own Person; both customer points stay
    assert {v["payload"]["person_uri"] for v in stores.points.values()} == {CUSTOMER}
    assert "cust-point" in stores.points
    assert run_forget(home, stores) == "nothing-to-remove"


# ----------------------------------------------------------------- mutants
def test_mutant_without_the_merge_sweep_the_nameless_number_has_two_holders_and_the_seed_refuses(stores, home):
    state, log = run_seed(home, stores, mutate=lambda s: s.replace("m = dedupe_merge.run()", "m = {}"))
    assert state == "failed-nameless-number-held-by-2", log


def test_mutant_without_the_ingest_the_nameless_case_is_not_exercised_and_the_seed_refuses(stores, home):
    """Dropping the ingest leaves one holder trivially; the seed must still not claim the
    handle arrived. The read-back counts the IMESSAGE identifier, not just the holders."""
    state, log = run_seed(home, stores, mutate=lambda s: s.replace("r = pwg_ingest.ingest_imessage(Path(sys.argv[1]));", "r = {};"))
    assert state == "failed-handle-never-ingested", log


# CCS_CARD_ID=high makes dedupe_merge keep the iMessage-minted node as the survivor, so the
# contact_syncer vector on the merged-away card node is left behind (the macOS CI runner hit
# this shape unprompted: 9 vectors for 8 people).


def test_seed_runs_the_repair_after_dedupe_exactly_as_install_sh_does():
    """[116]: install.sh now runs repair_merge_consistency AFTER dedupe_merge. The seed runs its
    own dedupe after install, so it must follow the same order: dedupe, then repair."""
    script = seed_script(Path("/nonexistent-home"))
    assert script.index("dedupe_merge.run()") < script.index("repair_merge_consistency")
    install = (ROOT / "install.sh").read_text()
    dd = install.index("from ostler_fda.dedupe_merge import run")
    assert "MERGE-CONSISTENCY REPAIR, SECOND PASS" in install[dd:], "install.sh must repair after dedupe"


def test_without_the_post_dedupe_repair_the_iMessage_survivor_refuses_a_stale_vector(stores, home, monkeypatch):
    """Negative control (the pre-[116] order): drop the repair line and the seed refuses, and
    says why. 9 vectors for 8 people. Proves the read-back can see the defect [116] fixes."""
    monkeypatch.setenv("CCS_CARD_ID", "high")
    def drop_repair(script):
        return "\n".join(l for l in script.splitlines() if "repair_merge_consistency" not in l)
    state, log = run_seed(home, stores, mutate=drop_repair)
    assert state == "failed-stale-vector-1", log
    assert len(stores.points) == len(fx.CARDS) + 1, "9 vectors for 8 people"


def test_shipped_order_seeds_clean_and_the_reconcile_probe_passes(stores, home, monkeypatch):
    monkeypatch.setenv("CCS_CARD_ID", "high")
    assert run_seed(home, stores)[0] == "seeded"
    assert len(stores.points) == len(fx.CARDS)
    v, text = probe("people_stores_reconcile", home, stores,
                    seed_knobs(home))
    assert v.startswith("PASS"), text


def test_the_survivor_order_the_probes_pass_on_today_all_three_probes_pass(stores, home, monkeypatch):
    monkeypatch.setenv("CCS_CARD_ID", "low")
    assert run_seed(home, stores)[0] == "seeded"
    v, text = probe("people_stores_reconcile", home, stores,
                    seed_knobs(home))
    assert v.startswith("PASS"), text
    knobs = {"OSTLER_PEOPLE_STABILITY_STEP_S": "1", "OSTLER_PEOPLE_STABILITY_WAIT_S": "10",
             "OSTLER_PEOPLE_CONVERGE_WAIT_S": "0", "OSTLER_PROBE_STATE_DIR": str(home / "pstate")}
    v, text = probe("people_count_agreement", home, stores, knobs)
    assert v.startswith("PASS"), text
    v, text = probe("no_person_holds_two_contact_cards", home, stores)
    assert v.startswith("PASS") and "so the zero was earned, not vacuous" in text, text


def test_stderr_is_surfaced_not_discarded():
    """r3: stage, parse, forget and both ssh transports must not throw stderr away."""
    sh = SEED_SH.read_text() if hasattr(SEED_SH, "read_text") else open(SEED_SH).read()
    code = [ln for ln in sh.splitlines() if not ln.lstrip().startswith("#")]
    for ln in code:
        if "contact_cards_fixture.py stage" in ln or "/usr/bin/python3 -c" in ln:
            assert "2>/dev/null" not in ln and "2>&1" not in ln, ln
        if ln.lstrip().startswith("_ccs_box") or "_ccs_box \"" in ln:
            assert "2>/dev/null" not in ln, ln


def test_forget_mutant_without_the_rm_leaves_the_dir(stores, home):
    assert run_seed(home, stores)[0] == "seeded"
    run_forget(home, stores, mutate=lambda s: s.replace('rm -rf "$D"; ', ""))
    assert (home / ".ostler" / "walk-seed" / "contact-cards").exists()


def test_stage_failure_shows_its_stderr(stores, home):
    r = subprocess.run(["bash", "-c", seed_script(home, lambda s: s.replace(
        "contact_cards_fixture.py stage", "contact_cards_fixture.py stage-NOPE"))],
        env=_box_env(home, stores), capture_output=True, text=True, timeout=120)
    assert r.stdout.strip().splitlines()[-1] == "failed-stage-cards"
    assert r.stderr.strip(), "stage stderr was swallowed"


def test_the_other_survivor_order_seeds_clean_too(stores, home, monkeypatch):
    monkeypatch.setenv("CCS_CARD_ID", "low")
    assert run_seed(home, stores)[0] == "seeded"
    assert len(stores.points) == len(fx.CARDS)


def test_mutant_with_a_dead_embedder_the_seed_refuses_for_want_of_vectors(stores, home):
    stores.embed_fails = True
    state, log = run_seed(home, stores)
    assert state != "seeded", log
    assert state.startswith("failed-"), log


def test_verdict_names_every_arm():
    ok = {"cast_persons": len(fx.CARDS), "cast_without_vector": 0, "stale_vectors": 0, "nameless_holders": 1,
          "shared_holders": 2, "handle_ingested": 1}
    assert fx.verdict(ok) == "seeded"
    assert fx.verdict(dict(ok, cast_without_vector=3)) == "failed-no-vector-3"
    assert fx.verdict(dict(ok, nameless_holders=2)) == "failed-nameless-number-held-by-2"
    assert fx.verdict(dict(ok, nameless_holders=0)) == "failed-nameless-number-held-by-0"
    assert fx.verdict(dict(ok, stale_vectors=1)) == "failed-stale-vector-1"
    assert fx.verdict(dict(ok, handle_ingested=0)) == "failed-handle-never-ingested"
    assert fx.verdict(dict(ok, shared_holders=1)) == "failed-household-line-held-by-1"
    assert fx.verdict(dict(ok, cast_persons=2)).startswith("failed-cast-persons-2")


# ---------------------------------------------------------------- the cast
def test_cast_is_synthetic_and_has_a_real_collision_and_a_nameless_card():
    phones = [p for c in fx.CARDS for p in c[3]]
    assert all(p.startswith("+447700900") for p in phones)
    assert all(e.endswith("@example.com") for c in fx.CARDS for e in c[4])
    assert len(phones) - len(set(phones)) >= 1, "at least one number is on two cards"
    assert any(not c[1] and not c[2] for c in fx.CARDS), "a nameless card"
    assert fx.NAMELESS_PHONE == "+447700900107"
    assert len({fx.card_uid(c[0]) for c in fx.CARDS}) == len(fx.CARDS)


def test_the_runner_calls_the_seed_and_the_forget():
    """Unwired is the defect class: the walk must call both, flush left, as the
    sibling seed tests grep for."""
    runner = (ROOT / "scripts" / "box_walk_probes" / "run_box_walk.sh").read_text().splitlines()
    assert "contact_cards_apply || true" in runner
    assert "contact_cards_forget || true" in runner
    assert any(ln.strip().startswith("declare -F contact_cards_forget") for ln in runner)


def test_v1_0_116_the_guard_finds_contact_syncer_with_the_box_python(stores, home):
    """walk34 printed failed-guard: the fixture is run by path from the walk-seed dir, so
    sys.path[0] is that dir and contact_syncer (in $PIPE) was not importable."""
    state, text = run_seed(home, stores)
    assert state == "seeded", text
    assert "No module named" not in text, text


def test_failed_guard_surfaces_the_guard_stderr(stores, home):
    """The cause of failed-guard was in guard.err on the box and never reached the record."""
    state, text = run_seed(home, stores, mutate=lambda s: s.replace(
        "contact_cards_fixture.py guard", "contact_cards_fixture.py guard-NOPE"))
    assert state == "failed-guard", text
    assert "usage: contact_cards_fixture.py" in text, text


def test_probe_runs_not_cannot_run_over_the_seed_and_fails_on_two_cards(stores, home):
    """The point of the seed: the BLOCKING probe RUNS (PASS on the clean seed, FAIL on one
    person holding two cards). CANNOT-RUN here is the v1.0.116 symptom."""
    assert run_seed(home, stores)[0] == "seeded"
    v, text = probe("no_person_holds_two_contact_cards", home, stores)
    assert v.startswith("PASS"), text
    stores.g.update(
        'PREFIX pwg: <%s> INSERT { ?p pwg:hasIdentifier <urn:x:dupuid2> . <urn:x:dupuid2> pwg:identifierType '
        '"icloud_contact_uid" ; pwg:identifierValue "%s" } WHERE { ?p pwg:hasIdentifier ?i . '
        '?i pwg:identifierValue "%s" }' % (PWG, fx.card_uid(2), fx.card_uid(1)))
    v, text = probe("no_person_holds_two_contact_cards", home, stores)
    assert v.startswith("FAIL"), text


# v1.0.116 re-walk (walk34): once #3088 let this seed run, card 1 wrote a second
# "Jane Doe", the grounding seed's person (grounding_seed.sh, "seed: asserted 5
# fact(s) for 'Jane Doe'"). pwg_people resolved the card, not the seeded person,
# and assistant_grounds_the_opening_turn went 10/10 -> 0/10 on the same DMG. Card 4
# was "Raj Patel", which the owner-score persona also seeds. Seeds that share a
# box must not share a person's name.
GROUNDING_SEED_PERSON = "Jane Doe"


def _persona_names():
    text = (ROOT / "scripts" / "owner_score" / "persona.json").read_text(encoding="utf-8")
    return {m.lower() for m in re.findall(r"\b[A-Z][a-z]+ [A-Z][a-z]+\b", text)}


def _card_names(cards):
    return {("%s %s" % (c[1], c[2])).lower() for c in cards if c[1] or c[2]}


def test_no_card_shares_a_name_with_another_walk_seed():
    other = _persona_names() | {GROUNDING_SEED_PERSON.lower()}
    assert "raj patel" in other, "control: the persona must still read as names"
    assert not (_card_names(fx.CARDS) & other), sorted(_card_names(fx.CARDS) & other)


def test_the_name_check_goes_red_on_the_v1_0_116_cast():
    old = [(1, "Jane", "Doe", [], [], ""), (4, "Raj", "Patel", [], [], "")]
    hit = _card_names(old) & (_persona_names() | {GROUNDING_SEED_PERSON.lower()})
    assert hit == {"jane doe", "raj patel"}


# ── CB135: the writer's exclusion, judged by people_stores_reconcile ──────────
LOOKALIKE = "help@example.com"        # card 9: role mailbox AND a phone
LOOKALIKE_NOPHONE = "info@example.com"  # card 10: role mailbox, NO phone
SEED_BASELINE_ROW = "measured_on\twalk\tcorpus\tgraph\texcluded\tnote\n2026-01-01\tseed-fixture\tseed\t11577\t347\tfixture\n"


def seed_knobs(home):
    """The probe is told it is reading the SEED corpus and gets a seed-only baseline."""
    base = home / "seed_baseline.tsv"
    base.write_text(SEED_BASELINE_ROW, encoding="utf-8")
    return {"OSTLER_PROBE_RECONCILE_GAP_S": "0", "OSTLER_PROBE_TILE_GAP_S": "0",
            "OSTLER_PROBE_CORPUS": "seed", "OSTLER_PROBE_EXCL_BASELINE": str(base)}


def run_writer(home, stores):
    """The SHIPPED people writer (ingest_people_to_qdrant), run from the install's fda-module
    directory against the stand-in stores: it embeds what the service rule keeps and prunes
    what it excludes, which is the only thing that can move a look-alike out of the vectors."""
    env = dict(_box_env(home, stores), PYTHONPATH=str(home / ".ostler" / "fda-module"),
               EMBED_OLLAMA_URL=stores.embed, DEFAULT_COUNTRY_CODE="44", USER_ID="walkowner",
               STATE_FILE=str(home / "state.json"))
    code = ("import json; from ostler_fda import pwg_ingest as p; "
            "print('WRITER ' + json.dumps(p.ingest_people_to_qdrant()))")
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.split("WRITER ", 1)[1].splitlines()[0])


def uri_of(stores, email):
    rows = list(stores.g.query(
        "PREFIX pwg: <https://schema.ostler.ai/ontology#> "
        "SELECT ?u WHERE { ?u a pwg:Person ; pwg:hasIdentifier ?i . "
        "?i pwg:identifierType \"email\" ; pwg:identifierValue \"%s\" . }" % email))
    assert len(rows) == 1, "%s must be exactly one graph Person, found %d" % (email, len(rows))
    return str(rows[0][0])


def embedded_uris(stores):
    return {p["payload"].get("person_uri") for p in stores.points.values()}



def test_seed_reports_what_the_shipped_writer_does_with_both_lookalikes(stores, home, monkeypatch):
    """Measured. Both look-alikes are searchable: the phone one by the writer, the PHONELESS one
    by contact_syncer (source icloud_contacts, which the writer never prunes). The shipped
    selection rule would drop the phoneless one, so the probe prints the advisory CB136 line,
    and it PASSes because the customer CAN find that person."""
    monkeypatch.setenv("CCS_CARD_ID", "high")
    assert run_seed(home, stores)[0] == "seeded"
    assert run_writer(home, stores).get("status") == "ok"
    assert uri_of(stores, LOOKALIKE) in embedded_uris(stores), "phone look-alike must be embedded"
    assert uri_of(stores, LOOKALIKE_NOPHONE) in embedded_uris(stores), "phoneless look-alike must be searchable"
    v, text = probe("people_stores_reconcile", home, stores, seed_knobs(home))
    print("\n--- SEED WRITER, both look-alikes: probe output ---\n" + text)
    assert "look-alike control, phone        : 1/1" in text, text
    assert "NO phone     : 1/1 seeded real persons (role mailbox, no phone) are embedded (customer-visible)" in text, text
    assert "ADVISORY CB136-WRITER-DROPS-PHONELESS-ROLE-MAILBOX-PERSON" in text, text
    assert v.startswith("PASS"), text


def test_mutant_a_deleted_vector_of_a_real_person_is_red(stores, home, monkeypatch):
    monkeypatch.setenv("CCS_CARD_ID", "high")
    assert run_seed(home, stores)[0] == "seeded"
    assert run_writer(home, stores).get("status") == "ok"
    uri = uri_of(stores, LOOKALIKE)
    gone = [i for i, p in stores.points.items() if p["payload"].get("person_uri") == uri]
    assert len(gone) == 1
    for i in gone:
        del stores.points[i]
    v, text = probe("people_stores_reconcile", home, stores, seed_knobs(home))
    print("\n--- MUTANT a (delete the phone look-alike's vector): probe output ---\n" + text)
    assert v.startswith("FAIL"), text
    assert "C=1 named persons unsearchable" in text, text
    assert "LOOK-ALIKE CONTROL (phone): 1 of 1" in text, text


def test_mutant_b_widened_exclusion_swallows_the_lookalike_and_is_red(stores, home, monkeypatch):
    monkeypatch.setenv("CCS_CARD_ID", "high")
    # Reintroduce the removed pre-projection filter, then remove its phone
    # exemption. This preserves the original named-rule and share-jump controls.
    fda = home / ".ostler" / "fda-module"
    (fda / "ostler_fda").unlink()
    import shutil
    shutil.copytree(ROOT / "vendor" / "ostler_fda", fda / "ostler_fda")
    src = (fda / "ostler_fda" / "pwg_ingest.py").read_text(encoding="utf-8")
    needle = "        people = _load_people_from_oxigraph()\n"
    excluded = (
        "        _svc_skipped = [p for p in people if service_sender_reason("
        "p.get(\"display_name\") or \"\", p.get(\"phones\"), p.get(\"emails\")) is not None]\n"
        "        people = [p for p in people if p not in _svc_skipped]\n"
    )
    assert src.count(needle) == 1, "projection anchor not found in the shipped writer"
    src = src.replace(needle, needle + excluded)
    phone_needle = "    if [p for p in (phones or []) if p]:\n        return None\n"
    assert src.count(phone_needle) == 1, "phone-exemption anchor not found"
    (fda / "ostler_fda" / "pwg_ingest.py").write_text(
        src.replace(phone_needle, "    if False:\n        return None\n"), encoding="utf-8")
    assert run_seed(home, stores)[0] == "seeded"
    assert run_writer(home, stores).get("status") in ("ok", "partial_landing", "no_data")
    assert uri_of(stores, LOOKALIKE) not in embedded_uris(stores), \
        "the widened writer must have pruned the phone look-alike before the probe can judge it"
    v, text = probe("people_stores_reconcile", home, stores, seed_knobs(home))
    print("\n--- MUTANT b (phone exemption removed): probe output ---\n" + text)
    assert v.startswith("FAIL"), text
    assert "EXCLUDED SHARE JUMPED" in text, text
    assert "LOOK-ALIKE CONTROL (phone): 1 of 1" in text, text
    # Both role-mailbox records are excluded when the filter is reintroduced.
    assert re.search(r"service_mailbox\s*: 2\b", text), text
