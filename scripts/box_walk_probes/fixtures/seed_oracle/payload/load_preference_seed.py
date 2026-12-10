#!/usr/bin/env python3
"""load_preference_seed.py -- put a synthetic PREFERENCE pair into a box's graph
THROUGH THE INSTALLER'S OWN INGEST ROUTE, then PROVE both rows are readable on
the route the interest-profile compiler reads.

WHY THIS EXISTS

`load_seed.py` beside this file proves the PEOPLE write route: assert a person,
read the fact back on /people/context. Nothing proved the PREFERENCE route. So
on a cold box an empty preference wiki and an empty interest profile were
indistinguishable from an absent fixture, and every preference probe was really
asking "did anyone put data on this box", not "does the route work".

WHAT THIS LOADER DOES

  1. Materialises two synthetic export files (preferences/exports/) into a
     temporary directory, substituting real timestamps for the __ENDTIME_n__
     tokens. The tokens exist because confidence carries a recency term: a
     committed date would make the fixture pass today and rot on a schedule
     nobody is watching.
  2. Counts the seed rows ALREADY in the graph. A non-zero pre-count is
     CANNOT-RUN, not a pass: it means a previous run was never forgotten and
     the post-count would prove nothing.
  3. Runs the preference leg of `ostler-import` VERBATIM:
       cd $CM019_DIR && QDRANT_COLLECTION=preferences \
         $CM019_PY -m services.ingest.src.cli ingest-dir <tmp> -u <user>
     deliberately without the enrich pass, which is a background drain and not
     part of the write route.
  4. COUNTS THE ROWS BACK OUT OF THE GRAPH, and that count is the verdict.
     THE INGEST EXIT CODE IS NOT THE VERDICT AND IS NEVER READ AS ONE.
     services/ingest/src/loaders/oxigraph_loader.py returns False when the
     SPARQL INSERT is refused and the caller neither raises nor propagates, so
     a lost write and a clean run exit identically. The rc is printed as
     context and nothing more.
  5. Prints every row it read -- subject, category, strength, source -- so a
     red run says WHICH row is missing rather than "the seed failed".

WHAT IT DELIBERATELY DOES NOT DO

  It does not run the interest-profile compiler and does not assert the 0.28
  confidence floor. That compiler ships in CM051 (vendor/cm059_editor), reads
  the graph over the same SPARQL surface, and its assertions belong in the
  CM051 harness step beside this one. This loader owns the WRITE side: two
  rows in, two rows out, with their categories and sources intact.

EXIT CODES -- three outcomes, and CANNOT-RUN is never a pass:
  0  both rows were absent, were ingested, and were read back with the right
     category and source                                      (PROVEN WRITTEN)
  1  the ingest ran and the rows are NOT in the graph, or came back with the
     wrong category or source                                (a real absence)
  2  CANNOT-RUN: no store credential, 401, transport failure, a non-zero
     pre-count, an excluded source, a missing cm019 venv, unparseable response.

ENV:
  OSTLER_PREF_SEED_CM019_DIGEST         REQUIRED. Digest of the cm019 bundle
                                        inside the artefact this box installed
                                        from. Get it with --digest <bundle-dir>.
  OSTLER_PREF_SEED_CM019_DIGEST_SOURCE  where that digest was read, printed
                                        beside the box's so a mismatch says
                                        which side moved.
  OSTLER_OXIGRAPH_URL          graph endpoint            (default http://127.0.0.1:7878)
  OSTLER_QDRANT_URL            vector endpoint           (default http://127.0.0.1:6333)
  OXIGRAPH_TOKEN               bearer token itself       (wins if set)
  QDRANT_API_KEY               api key itself            (wins if set)
  OSTLER_SECRETS_DIR           0600 secrets dir          (default ~/.ostler/secrets)
  OSTLER_DIR                   install root              (default ~/.ostler)
  OSTLER_USER                  cm019 user slug           (default ostler)
  OSTLER_PREF_SEED_TIMEOUT     seconds per request       (default 15)
  OSTLER_PREF_SEED_INGEST_S    seconds for the ingest    (default 300)
  EXCLUDED_SOURCES             comma list; naming spotify or twitter is CANNOT-RUN

USAGE:
  python3 load_preference_seed.py --digest <cm019-bundle-dir>   # the expected digest
  python3 load_preference_seed.py                 # seed and prove
  python3 load_preference_seed.py --forget        # remove the synthetic rows
  python3 load_preference_seed.py --self-test     # in-process stub, no box
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "preferences", "preference_fixture.json")

EXIT_OK, EXIT_ABSENT, EXIT_CANNOT_RUN = 0, 1, 2

PWG_NS = "https://schema.ostler.ai/ontology#"

# NO PROXY, EVER. Same reason as load_seed.py: a local proxy answers for
# 127.0.0.1 and its 503 reads as the product. Both stores are loopback-only by
# design, so there is never a legitimate proxy hop.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def say(msg):
    print("prefseed: " + msg, flush=True)


def cannot_run(msg):
    print("PREF-SEED CANNOT-RUN: " + msg, file=sys.stderr, flush=True)
    sys.exit(EXIT_CANNOT_RUN)


def absent(msg):
    print("PREF-SEED ABSENT: " + msg, file=sys.stderr, flush=True)
    sys.exit(EXIT_ABSENT)


# --------------------------------------------------------------------------
# credentials -- resolved exactly as lib/ostler_store_auth.py resolves them,
# because a bare python3 is outside every venv that carries the .pth shim and
# therefore gets no injected header. Never printed, only its presence.
# --------------------------------------------------------------------------
def _secret(env_var, filename):
    v = os.environ.get(env_var) or ""
    if v:
        return v
    secrets_dir = os.environ.get(
        "OSTLER_SECRETS_DIR", os.path.expanduser("~/.ostler/secrets"))
    try:
        with open(os.path.join(secrets_dir, filename), encoding="utf-8") as fh:
            return fh.read().strip()
    except Exception:
        return ""


def oxigraph_auth():
    tok = _secret("OXIGRAPH_TOKEN", "oxigraph_token")
    if not tok:
        cannot_run(
            "no Oxigraph token: set OXIGRAPH_TOKEN or place it in "
            "$OSTLER_SECRETS_DIR/oxigraph_token. The store rejects an "
            "unauthenticated request with 401 and 401 is not an empty graph.")
    return {"Authorization": "Bearer " + tok}


def qdrant_auth():
    key = _secret("QDRANT_API_KEY", "qdrant_api_key")
    return {"api-key": key} if key else {}


def timeout_s():
    return float(os.environ.get("OSTLER_PREF_SEED_TIMEOUT", "15"))


# --------------------------------------------------------------------------
# SPARQL
# --------------------------------------------------------------------------
def oxigraph_url():
    return os.environ.get("OSTLER_OXIGRAPH_URL", "http://127.0.0.1:7878").rstrip("/")


def _post(url, data, headers, timeout):
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        cannot_run("transport failure talking to " + url + ": " + type(e).__name__ + ": " + str(e))


def sparql_select(query):
    """-> list of dicts. 401 and every non-200 are CANNOT-RUN, never absence."""
    status, body = _post(
        oxigraph_url() + "/query",
        urllib.parse.urlencode({"query": query}).encode("utf-8"),
        dict(oxigraph_auth(), **{
            "Accept": "application/sparql-results+json",
            "Content-Type": "application/x-www-form-urlencoded"}),
        timeout_s())
    if status == 401:
        cannot_run("Oxigraph answered 401. The credential is wrong or absent; "
                   "a 401 is not an empty graph.")
    if status != 200:
        cannot_run("Oxigraph /query answered " + str(status) + ": " + body[:200])
    try:
        js = json.loads(body)
        cols = js["head"]["vars"]
        out = []
        for row in js["results"]["bindings"]:
            out.append({c: row.get(c, {}).get("value") for c in cols})
        return out
    except Exception as e:
        cannot_run("unparseable SPARQL result: " + type(e).__name__ + ": " + str(e))


def sparql_update(update):
    status, body = _post(
        oxigraph_url() + "/update", update.encode("utf-8"),
        dict(oxigraph_auth(), **{"Content-Type": "application/sparql-update"}),
        timeout_s())
    if status == 401:
        cannot_run("Oxigraph answered 401 on /update.")
    if status not in (200, 201, 204):
        cannot_run("Oxigraph /update answered " + str(status) + ": " + body[:200])
    return True


def _values_block(subjects):
    return "VALUES ?subject { " + " ".join(json.dumps(s) for s in subjects) + " }"


# The pattern below is the interest-profile compiler's own required pattern
# (compiler/interest_profile.py::_pref_query), not a looser one. A row this
# count cannot see is a row the profile cannot see either, so the count means
# what the gate needs it to mean.
def _seed_pattern(subjects):
    return (
        "  ?s a pwg:LikePreference ;\n"
        "     pwg:subject ?subject ;\n"
        "     pwg:category ?category ;\n"
        "     pwg:preferenceStrength ?strength ;\n"
        "     pwg:dataSource ?source .\n"
        "  " + _values_block(subjects) + "\n"
    )


def count_seed_rows(subjects):
    q = ("PREFIX pwg: <" + PWG_NS + ">\n"
         "SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE {\n"
         + _seed_pattern(subjects) + "}")
    rows = sparql_select(q)
    if not rows:
        return 0
    try:
        return int(rows[0].get("n") or 0)
    except ValueError:
        cannot_run("COUNT returned a non-integer: " + repr(rows[0].get("n")))


def read_seed_rows(subjects):
    q = ("PREFIX pwg: <" + PWG_NS + ">\n"
         "SELECT DISTINCT ?subject ?category ?strength ?source WHERE {\n"
         + _seed_pattern(subjects) + "}")
    return sparql_select(q)


def forget_graph(subjects):
    u = ("PREFIX pwg: <" + PWG_NS + ">\n"
         "DELETE { ?s ?p ?o } WHERE {\n"
         "  ?s a pwg:LikePreference ;\n"
         "     pwg:subject ?subject ;\n"
         "     ?p ?o .\n"
         "  " + _values_block(subjects) + "\n"
         "}")
    return sparql_update(u)


def forget_qdrant(subjects):
    """Delete the synthetic points too. A seed that cannot be fully removed is
    a liability on any box that is not a throwaway."""
    base = os.environ.get("OSTLER_QDRANT_URL", "http://127.0.0.1:6333").rstrip("/")
    coll = os.environ.get("QDRANT_COLLECTION", "preferences")
    body = json.dumps({"filter": {"should": [
        {"key": "subject", "match": {"value": s}} for s in subjects]}}).encode("utf-8")
    status, text = _post(
        base + "/collections/" + coll + "/points/delete?wait=true", body,
        dict(qdrant_auth(), **{"Content-Type": "application/json"}), timeout_s())
    if status == 401 or status == 403:
        cannot_run("Qdrant answered " + str(status) + " on the delete. The "
                   "synthetic rows are STILL on this box.")
    if status == 404:
        say("qdrant: collection " + coll + " does not exist, nothing to remove")
        return True
    if status != 200:
        cannot_run("Qdrant delete answered " + str(status) + ": " + text[:200])
    return True


# --------------------------------------------------------------------------
# the fixture and the exports
# --------------------------------------------------------------------------
def load_fixture(path=None):
    path = path or FIXTURE
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as e:
        cannot_run("cannot read the fixture " + path + ": " + str(e))


def subjects_of(fx):
    return [r["subject"] for r in fx["expect_rows"]]


def materialise(fx, dest):
    """Copy the exports into dest, substituting real timestamps. Returns the
    number of tokens replaced so a silent no-op cannot pass for a copy."""
    src = os.path.join(HERE, "preferences", fx.get("exports_dir", "exports"))
    if not os.path.isdir(src):
        cannot_run("exports directory missing: " + src)
    now = datetime.now(timezone.utc)
    replaced = 0
    names = sorted(os.listdir(src))
    if not names:
        cannot_run("exports directory is empty: " + src)
    for name in names:
        s, d = os.path.join(src, name), os.path.join(dest, name)
        with open(s, encoding="utf-8") as fh:
            text = fh.read()
        for i in range(int(fx.get("plays", 8))):
            token = "__ENDTIME_%d__" % i
            if token in text:
                stamp = (now - timedelta(days=1 + (i % 21), hours=i)
                         ).strftime("%Y-%m-%d %H:%M")
                text = text.replace(token, stamp)
                replaced += 1
        with open(d, "w", encoding="utf-8") as fh:
            fh.write(text)
    if "__ENDTIME_" in open(os.path.join(dest, names[0]), encoding="utf-8").read():
        cannot_run("an __ENDTIME_ token survived substitution in " + names[0])
    say("materialised " + str(len(names)) + " export files, "
        + str(replaced) + " timestamps substituted, into " + dest)
    return replaced


def guard_excluded_sources(fx):
    raw = os.environ.get("EXCLUDED_SOURCES", "")
    excluded = {p.strip().lower() for p in raw.replace(",", " ").split() if p.strip()}
    need = {r["source"].lower() for r in fx["expect_rows"]}
    clash = sorted(excluded & need)
    if clash:
        cannot_run("EXCLUDED_SOURCES names " + ", ".join(clash)
                   + "; the ingest would skip the seed and the empty graph "
                     "would read as a failed write.")


# --------------------------------------------------------------------------
# THE STAGED TREE IS THE TREE THE CUT DELIVERED.
#
# ingest_command() below tests that services/cm019/.venv/bin/python EXISTS and
# IS EXECUTABLE. That is exactly the predicate install.sh uses to decide
# whether to re-stage cm019:
#
#     if [[ -d "$CM019_BUNDLE" && -f "$CM019_BUNDLE/requirements.txt" ]]; then
#         if [[ ! -x "$CM019_PY" ]]; then          # install.sh, the guard
#             rm -rf "$CM019_DIR"; cp -R ...       # only then is code refreshed
#
# So on a box that had ever installed, the interpreter is executable, the
# staging is SKIPPED, and old code sits under a fresh-looking venv. The seed's
# precondition would be satisfied precisely when the staleness bug is present,
# and the run would report a clean result about code the cut never delivered.
# Measured on the 2026-09-09 box: the staged tree was from 2026-09-08.
#
# A PRESENCE TEST CANNOT SEE THIS AND NEITHER CAN AN MTIME. The venv is
# rebuilt, so its timestamp is honest and useless. The only thing that answers
# is CONTENT, so the caller passes the digest of the cm019 bundle INSIDE THE
# MOUNTED ARTEFACT the box installed from, and this compares it to the same
# digest computed over the staged tree.
#
# NOT A REPO CHECKOUT. A checkout can agree with the DMG while the box lags,
# and it can move past the cut and refuse a good box. The artefact the box was
# installed from is the only thing that is the cut.
#
# EVERY .py UNDER THE TREE, not a README and not a version stamp. A digest
# that can be identical across two different trees is a control that cannot
# fail. Dot-directories are skipped, which is what keeps .venv (thousands of
# site-packages files, created after the copy) out of the comparison.
# --------------------------------------------------------------------------
def cm019_tree_digest(root):
    """-> (digest, {relpath: sha256}). Every .py under root, dot-dirs skipped."""
    import hashlib
    files = {}
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if not d.startswith(".") and d != "__pycache__"]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            h = hashlib.sha256()
            with open(full, "rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    h.update(chunk)
            files[rel] = h.hexdigest()
    manifest = "".join("%s  %s\n" % (files[k], k) for k in sorted(files))
    return hashlib.sha256(manifest.encode("utf-8")).hexdigest(), files


def guard_staged_tree_is_the_bundle():
    """CANNOT-RUN unless the staged cm019 tree matches the artefact's bundle.

    Prints TWO numbers and their SOURCES, never a boolean: a mismatch has to
    say which side moved."""
    want = (os.environ.get("OSTLER_PREF_SEED_CM019_DIGEST") or "").strip()
    want_src = (os.environ.get("OSTLER_PREF_SEED_CM019_DIGEST_SOURCE")
                or "").strip() or "(source not stated)"
    ostler_dir = os.environ.get("OSTLER_DIR", os.path.expanduser("~/.ostler"))
    staged = os.path.join(ostler_dir, "services", "cm019")

    if not want:
        cannot_run(
            "no expected cm019 digest. Set OSTLER_PREF_SEED_CM019_DIGEST to the "
            "digest of the cm019 bundle inside the artefact this box installed "
            "from, and OSTLER_PREF_SEED_CM019_DIGEST_SOURCE to where you read "
            "it. Without it this seed cannot tell the delivered tree from a "
            "tree install.sh skipped re-staging, and a result about the wrong "
            "code is worse than no result. Compute it with:\n"
            "    python3 gates/seed/load_preference_seed.py --digest <bundle-dir>")

    if not os.path.isdir(staged):
        cannot_run("no staged cm019 tree at " + staged)

    got, files = cm019_tree_digest(staged)
    say("cm019 tree digest")
    say("  bundle  " + want + "  from " + want_src)
    say("  box     " + got + "  from " + staged
        + "  (" + str(len(files)) + " .py files)")
    if got == want:
        return

    lines = [
        "the staged cm019 tree is NOT the tree the artefact delivered.",
        "  bundle  " + want + "  from " + want_src,
        "  box     " + got + "  from " + staged,
        "Two numbers, two sources: read which one moved before blaming either.",
        "install.sh re-stages cm019 only when its interpreter is ABSENT, so a",
        "box that had ever installed keeps old code under a fresh venv (#1874).",
        "Nothing was seeded, and this is not a product FAIL.",
    ]
    cannot_run("\n".join(lines))


def ingest_command(exports_dir):
    ostler_dir = os.environ.get("OSTLER_DIR", os.path.expanduser("~/.ostler"))
    cm019_dir = os.path.join(ostler_dir, "services", "cm019")
    cm019_py = os.path.join(cm019_dir, ".venv", "bin", "python")
    if not os.path.isdir(cm019_dir):
        cannot_run("no cm019 service directory at " + cm019_dir)
    if not os.access(cm019_py, os.X_OK):
        cannot_run("no executable cm019 interpreter at " + cm019_py)
    user = os.environ.get("OSTLER_USER", "ostler")
    return cm019_dir, [cm019_py, "-m", "services.ingest.src.cli",
                       "ingest-dir", exports_dir, "-u", user]


def run_ingest(exports_dir):
    """Runs the installer's own preference leg. Returns its rc FOR THE RECORD
    ONLY -- the verdict is the graph read-back, never this number."""
    cwd, argv = ingest_command(exports_dir)
    env = dict(os.environ, QDRANT_COLLECTION="preferences")
    say("ingest: " + " ".join(argv[1:]) + "  (cwd " + cwd + ")")
    try:
        proc = subprocess.run(
            argv, cwd=cwd, env=env, capture_output=True, text=True,
            timeout=float(os.environ.get("OSTLER_PREF_SEED_INGEST_S", "300")))
    except subprocess.TimeoutExpired:
        cannot_run("the ingest did not finish inside "
                   + os.environ.get("OSTLER_PREF_SEED_INGEST_S", "300") + "s")
    except Exception as e:
        cannot_run("could not run the ingest: " + type(e).__name__ + ": " + str(e))
    rc = proc.returncode
    tail = (proc.stdout or "").strip().splitlines()[-6:]
    err = (proc.stderr or "").strip().splitlines()[-6:]
    for line in tail:
        say("  ingest out: " + line[:160])
    for line in err:
        say("  ingest err: " + line[:160])
    say("ingest rc=" + str(rc) + " (recorded, NOT the verdict: a refused "
        "SPARQL INSERT exits 0 too)")
    return rc


# --------------------------------------------------------------------------
def seed(fx):
    subjects = subjects_of(fx)
    guard_excluded_sources(fx)
    # BEFORE the pre-count: never touch the graph on a box running code the
    # cut did not deliver.
    guard_staged_tree_is_the_bundle()

    pre = count_seed_rows(subjects)
    say("graph pre-count for the seed subjects: " + str(pre))
    if pre != 0:
        cannot_run("expected 0 seed rows before the ingest, found " + str(pre)
                   + ". Run --forget first; a post-count measured against a "
                     "dirty graph proves nothing.")

    tmp = tempfile.mkdtemp(prefix="ostler-pref-seed-")
    try:
        materialise(fx, tmp)
        run_ingest(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    want = int(fx["graph_readback"]["post_count"])
    post = count_seed_rows(subjects)
    say("graph post-count for the seed subjects: " + str(post)
        + " (expected " + str(want) + ")")

    rows = read_seed_rows(subjects)
    for r in rows:
        say("  row subject=" + str(r.get("subject"))
            + " category=" + str(r.get("category"))
            + " strength=" + str(r.get("strength"))
            + " source=" + str(r.get("source")))

    if post == 0:
        absent("nothing was written. The ingest ran and the graph holds none "
               "of the seed subjects.")
    if post != want:
        absent("expected " + str(want) + " aggregated rows, read " + str(post)
               + ". " + fx["graph_readback"]["note"])

    by_subject = {r.get("subject"): r for r in rows}
    for expect in fx["expect_rows"]:
        got = by_subject.get(expect["subject"])
        if got is None:
            absent("no row for " + repr(expect["subject"]))
        if (got.get("category") or "") != expect["category"]:
            absent(repr(expect["subject"]) + " landed with category "
                   + repr(got.get("category")) + ", expected "
                   + repr(expect["category"]))
        if (got.get("source") or "") != expect["source"]:
            absent(repr(expect["subject"]) + " landed with source "
                   + repr(got.get("source")) + ", expected "
                   + repr(expect["source"]))

    say("PROVEN WRITTEN: " + str(post) + " rows, both categories and both "
        "sources intact. The confidence floor is asserted by the CM051 "
        "harness step, not here.")
    return EXIT_OK


def forget(fx):
    subjects = subjects_of(fx)
    forget_graph(subjects)
    forget_qdrant(subjects)
    left = count_seed_rows(subjects)
    say("after forget, seed rows remaining in the graph: " + str(left))
    if left != 0:
        absent("the forget left " + str(left) + " rows behind.")
    say("FORGOTTEN: the synthetic rows are gone from both stores.")
    return EXIT_OK


# --------------------------------------------------------------------------
# self-test: the loader against an in-process stub of the two stores, with
# controls BOTH WAYS. A gate that cannot fail is not a gate, so every arm
# below asserts a specific exit code, including the ones that must be red.
# --------------------------------------------------------------------------
def self_test():
    import http.server
    import stat

    state_path = os.path.join(tempfile.mkdtemp(prefix="prefseed-selftest-"), "state.json")

    def put_state(rows, code=200):
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump({"rows": rows, "code": code}, fh)

    def get_state():
        with open(state_path, encoding="utf-8") as fh:
            return json.load(fh)

    class Stub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            st = get_state()
            n = int(self.headers.get("Content-Length") or 0)
            payload = self.rfile.read(n).decode("utf-8")
            if st["code"] != 200:
                self._send(st["code"], '{"error":"stubbed"}')
                return
            # Qdrant carries its own header, and the loader must send THAT one
            # here: an arm that accepted the graph token would never notice the
            # loader deleting from the vector store unauthenticated.
            if self.path.startswith("/collections/"):
                if self.headers.get("api-key") != "stub-key":
                    self._send(401, '{"error":"no api-key"}')
                    return
                self._send(200, '{"result":{},"status":"ok"}')
                return
            if self.headers.get("Authorization") != "Bearer stub-token":
                self._send(401, '{"error":"no credential"}')
                return
            if self.path.startswith("/update"):
                put_state([], 200)
                self._send(204, "")
                return
            rows = st["rows"]
            if "COUNT(" in payload or "COUNT%28" in payload:
                res = {"head": {"vars": ["n"]},
                       "results": {"bindings": [
                           {"n": {"type": "literal", "value": str(len(rows))}}]}}
            else:
                res = {"head": {"vars": ["subject", "category", "strength", "source"]},
                       "results": {"bindings": [
                           {k: {"type": "literal", "value": str(v)} for k, v in r.items()}
                           for r in rows]}}
            self._send(200, json.dumps(res))

    srv = http.server.HTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]

    fx = load_fixture()
    good = [{"subject": r["subject"], "category": r["category"],
             "strength": "0.29", "source": r["source"]} for r in fx["expect_rows"]]

    # a fake cm019 tree whose "interpreter" writes the rows the arm wants
    fake_root = tempfile.mkdtemp(prefix="prefseed-cm019-")
    staged = os.path.join(fake_root, "services", "cm019")
    venv_bin = os.path.join(staged, ".venv", "bin")
    os.makedirs(venv_bin)

    # A staged tree with real .py content, so the digest arms measure the same
    # walk the box would. The .venv above sits INSIDE it on purpose: that is
    # where install.sh puts it, and a digest that counted it could never match
    # a bundle.
    def _write_tree(where, parser_body):
        d = os.path.join(where, "services", "ingest", "src", "parsers")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "spotify.py"), "w", encoding="utf-8") as fh:
            fh.write(parser_body)
        with open(os.path.join(where, "services", "ingest", "src", "pipeline.py"),
                  "w", encoding="utf-8") as fh:
            fh.write("PIPELINE = 1\n")
    _write_tree(staged, "CATEGORY = 'music'\n")
    BUNDLE_DIGEST = cm019_tree_digest(staged)[0]

    # The same tree with ONE parser byte changed: this is the shape the guard
    # exists for, and it must be refused.
    drift_root = tempfile.mkdtemp(prefix="prefseed-drift-")
    drift_staged = os.path.join(drift_root, "services", "cm019")
    os.makedirs(os.path.join(drift_staged, ".venv", "bin"))
    _write_tree(drift_staged, "CATEGORY = 'music'  # one byte\n")
    with open(os.path.join(drift_staged, ".venv", "bin", "python"), "w") as fh:
        fh.write("#!/bin/sh\nexit 0\n")
    os.chmod(os.path.join(drift_staged, ".venv", "bin", "python"), 0o755)
    fake_py = os.path.join(venv_bin, "python")
    outcome_path = os.path.join(fake_root, "outcome.json")

    with open(fake_py, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n"
                 "/usr/bin/env python3 -c \"import json,os,shutil,sys;"
                 "o=json.load(open(os.environ['PREFSEED_OUTCOME']));"
                 "json.dump({'rows':o['rows'],'code':200},open(os.environ['PREFSEED_STATE'],'w'));"
                 "print('stub ingest wrote', len(o['rows']), 'rows');"
                 "sys.exit(o['rc'])\"\n")
    os.chmod(fake_py, os.stat(fake_py).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def arm(name, want, rows_after, rc=0, pre=None, env=None, call=seed):
        put_state(pre if pre is not None else [], 200)
        with open(outcome_path, "w", encoding="utf-8") as fh:
            json.dump({"rows": rows_after, "rc": rc}, fh)
        saved = dict(os.environ)
        os.environ.update({
            "OSTLER_OXIGRAPH_URL": base, "OSTLER_QDRANT_URL": base,
            "OXIGRAPH_TOKEN": "stub-token", "QDRANT_API_KEY": "stub-key",
            "OSTLER_DIR": fake_root, "OSTLER_USER": "selftest",
            "PREFSEED_STATE": state_path, "PREFSEED_OUTCOME": outcome_path,
            "EXCLUDED_SOURCES": "",
            "OSTLER_PREF_SEED_CM019_DIGEST": BUNDLE_DIGEST,
            "OSTLER_PREF_SEED_CM019_DIGEST_SOURCE": "stub bundle (self-test)",
        })
        os.environ.update(env or {})
        try:
            got = call(fx)
        except SystemExit as e:
            got = e.code
        finally:
            os.environ.clear()
            os.environ.update(saved)
        ok = (got == want)
        print(("  PASS  " if ok else "  FAIL  ") + name
              + "  want=" + str(want) + " got=" + str(got), flush=True)
        return ok

    print("self-test: the loader against an in-process stub of both stores")
    results = [
        arm("happy path: two rows in, two rows out", EXIT_OK, good),
        arm("MUST-FAIL a dirty graph is CANNOT-RUN, not a pass",
            EXIT_CANNOT_RUN, good, pre=good),
        arm("MUST-FAIL nothing written is a real absence", EXIT_ABSENT, []),
        arm("MUST-FAIL nine rows means aggregation did not run",
            EXIT_ABSENT, good + good[:1] * 7),
        arm("MUST-FAIL a wrong category is an absence, not a pass",
            EXIT_ABSENT,
            [dict(good[0], category="podcast"), good[1]]),
        arm("MUST-FAIL a wrong source is an absence, not a pass",
            EXIT_ABSENT,
            [good[0], dict(good[1], source="foursquare")]),
        arm("the ingest exiting non-zero does NOT decide the verdict",
            EXIT_OK, good, rc=3),
        arm("MUST-FAIL no credential is CANNOT-RUN", EXIT_CANNOT_RUN, good,
            env={"OXIGRAPH_TOKEN": "", "OSTLER_SECRETS_DIR": fake_root}),
        arm("MUST-FAIL a 401 is CANNOT-RUN, never an empty graph",
            EXIT_CANNOT_RUN, good, env={"OXIGRAPH_TOKEN": "wrong-token"}),
        arm("MUST-FAIL a refused connection is CANNOT-RUN", EXIT_CANNOT_RUN, good,
            env={"OSTLER_OXIGRAPH_URL": "http://127.0.0.1:1"}),
        arm("MUST-FAIL an excluded source is CANNOT-RUN", EXIT_CANNOT_RUN, good,
            env={"EXCLUDED_SOURCES": "spotify,email"}),
        arm("MUST-FAIL a missing cm019 venv is CANNOT-RUN", EXIT_CANNOT_RUN, good,
            env={"OSTLER_DIR": tempfile.mkdtemp(prefix="prefseed-empty-")}),
        arm("forget clears both stores and reads back zero",
            EXIT_OK, [], pre=good, call=forget),
        # ARCHIE, 2026-09-09: the presence test in ingest_command() is the SAME
        # predicate that makes install.sh skip re-staging, so the seed's
        # precondition is satisfied precisely when the staleness bug is
        # present. These two arms are that finding, made executable.
        arm("MUST-FAIL a staged tree differing by ONE PARSER BYTE is CANNOT-RUN",
            EXIT_CANNOT_RUN, good, env={"OSTLER_DIR": drift_root}),
        arm("MUST-FAIL no expected digest at all is CANNOT-RUN, not a pass",
            EXIT_CANNOT_RUN, good,
            env={"OSTLER_PREF_SEED_CM019_DIGEST": ""}),
    ]

    # a control on the CONTROLS: prove the stub can be seen to hold rows at all,
    # so a green suite cannot be a suite that never reached the store.
    put_state(good, 200)
    os.environ["OSTLER_OXIGRAPH_URL"] = base
    os.environ["OXIGRAPH_TOKEN"] = "stub-token"
    seen = count_seed_rows(subjects_of(fx))
    control_ok = (seen == len(good))
    print(("  PASS  " if control_ok else "  FAIL  ")
          + "control: the stub is readable and holds " + str(seen)
          + " rows (expected " + str(len(good)) + ")", flush=True)
    results.append(control_ok)

    srv.shutdown()
    bad = results.count(False)
    print("self-test: " + str(len(results) - bad) + " passed, " + str(bad) + " failed")
    return EXIT_OK if bad == 0 else EXIT_ABSENT


def main(argv):
    args = list(argv[1:])
    if "--self-test" in args:
        return self_test()
    if "--digest" in args:
        # Print the digest of a cm019 bundle so the caller can pass it back in.
        # The caller points this at the bundle INSIDE the mounted artefact,
        # never at a repo checkout.
        i = args.index("--digest")
        if i + 1 >= len(args):
            cannot_run("--digest needs a directory (the cm019 bundle)")
        root = args[i + 1]
        if not os.path.isdir(root):
            cannot_run("--digest: not a directory: " + root)
        digest, files = cm019_tree_digest(root)
        # STDOUT IS EXACTLY THE DIGEST AND NOTHING ELSE. A caller substitutes
        # this into an env var; a chatty stdout would put a whole sentence in
        # the variable and the comparison would fail for the wrong reason.
        print(digest)
        print("prefseed: " + str(len(files)) + " .py files under "
              + os.path.abspath(root), file=sys.stderr, flush=True)
        return EXIT_OK
    fx = load_fixture()
    if "--forget" in args:
        return forget(fx)
    return seed(fx)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
