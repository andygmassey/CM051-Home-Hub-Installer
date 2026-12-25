#!/usr/bin/env python3
"""load_seed.py -- put the synthetic seed person into a box's graph THROUGH THE
PRODUCT'S OWN WRITE ROUTE, then PROVE it is readable on the route the daemon reads.

WHY THIS FILE WAS REWRITTEN (2026-09-08, measured on the v1.0.75 tree, CM051 tag 8dc8c104)

The previous loader wrote a markdown person-note into OSTLER_SEED_VAULT_DIR
(default ~/.ostler/vault/people) and waited for "the compiler tick" to lift it
into the graph. Nothing on the product does that. Zero non-doc files at the
v1.0.75 tag reference that vault or a "person-note"; the only compiler shipped
is ostler-wiki-compiler, whose compose block mounts oxigraph_data and
qdrant_data READ-ONLY and writes markdown OUT to ~/Ostler/Wiki. The
vault is the compiler's output, not its input, so OSTLER_SEED_COMPILE_CMD had
no value that could work and the note was never consumed. By construction.

Its self-verify was blind as well. It polled GET /api/v1/people/search with no
credential and treated any non-200 as "not found". Since the store-auth
hardening (OS003 D003) that route answers 401 without `Authorization: Bearer
<service_token>`, so the poll returned False for 180 s whether or not the
person existed, and "NOT queryable" was a CANNOT-RUN reported as absence.

And /people/search would have been the wrong surface even with the token: it
is Qdrant semantic search, while the product's write route (below) writes
Oxigraph only and deliberately not Qdrant. CM051's own walk probe
(scripts/box_walk_probes/probes/people_seed_and_retrieval.sh) documents that
asserting a freshly minted person on /search is a guaranteed false RED and
retrieves via /people/context instead. This loader does the same.

WHAT THIS LOADER DOES

  Every request declares X-Ostler-Destination: owner_own_brief alongside the
  service token; an undeclared request is refused by the current privacy gate.

  1. POST /api/v1/memory/assert  {subject, fact_text, asserted_via}
     with the service token. The API mints `<person> a pwg:Person ;
     pwg:displayName ; pwg:source "user_asserted"` and a `pwg:PersonFact`
     carrying pwg:factText. First assert returns status "created_person",
     the rest "stored". One assert per fixture fact, each fact_text carrying
     the exact `gate.expect_fact` string so the gate's containment check has
     a literal to find (a fact's `sentence` is asserted verbatim when given).
  2. GET /api/v1/people/context?name=<display_name> with the token.
     person_context() SELECTs `?f a pwg:PersonFact ; pwg:aboutPerson <uri> ;
     pwg:factText ?text` and returns them as `facts[]`. That array is what
     ostler-assistant's pwg_people tool projects (b4118b45, in hub-v0.4.75),
     so proving the fact is in `facts[]` proves the daemon has it to read.
  3. Prints the values it saw (never the token) and exits:
       0  seeded AND expect_fact present in context.facts[]   (PROVEN LOADED)
       1  seeded, but expect_fact absent from context.facts[] (a real absence)
       2  CANNOT-RUN: no token, 401, transport failure, unparseable response.
          Never reported as absence.
  --forget  POST /api/v1/people/<slug>/forget for the seeded person, so the
            synthetic person does not persist on a customer's box after the
            gate has run. Exit 0 on 200, 2 otherwise.
  --self-test  Runs the loader against an in-process stub of the two routes,
            with controls both ways (see self_test()). No network, no box.

RUN IT ON THE BOX. The assistant API binds 127.0.0.1 and rejects any Host
header that is not loopback (DNS-rebind defence), so this cannot be driven
from an operator's machine over the LAN. ssh in and run it there.

ENV:
  OSTLER_PEOPLE_PORT          people-API port                     (default 8090)
  OSTLER_SERVICE_TOKEN        the bearer token itself             (wins if set)
  OSTLER_SERVICE_TOKEN_PATH   file holding the token              (default ~/.ostler/secrets/service_token)
  OSTLER_SEED_HTTP_TIMEOUT    seconds per request                 (default 15)
USAGE:
  python3 load_seed.py [path/to/seed_fixture.json]
  python3 load_seed.py --forget [path/to/seed_fixture.json]
  python3 load_seed.py --self-test
"""
import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FIXTURE = os.path.join(HERE, "seed_fixture.json")

EXIT_OK, EXIT_ABSENT, EXIT_CANNOT_RUN = 0, 1, 2

# NO PROXY, EVER. urllib honours http_proxy/HTTPS_PROXY from the environment and
# a local proxy (measured: every loopback
# request came back "503 Forwarding failure (Privoxy@localhost)") will answer
# for 127.0.0.1 and be read as the product. The people-API is loopback-only by
# design, so there is never a legitimate proxy hop. Build an opener with an
# empty proxy map so the environment cannot put one in the path.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def say(msg):
    print(f"seed: {msg}", flush=True)


def cannot_run(msg):
    print(f"SEED-LOAD CANNOT-RUN: {msg}", file=sys.stderr, flush=True)
    sys.exit(EXIT_CANNOT_RUN)


def resolve_token():
    """The bearer token, from OSTLER_SERVICE_TOKEN or the secrets file. Never printed."""
    tok = os.environ.get("OSTLER_SERVICE_TOKEN", "").strip()
    if tok:
        return tok, "OSTLER_SERVICE_TOKEN"
    path = os.environ.get(
        "OSTLER_SERVICE_TOKEN_PATH",
        os.path.expanduser("~/.ostler/secrets/service_token"),
    )
    try:
        with open(path, encoding="utf-8") as fh:
            tok = fh.read().strip()
    except OSError as exc:
        cannot_run(
            f"no service token: OSTLER_SERVICE_TOKEN unset and {path} unreadable "
            f"({exc.__class__.__name__}). The people-API answers 401 without it, so nothing "
            f"below could be measured."
        )
    if not tok:
        cannot_run(f"service token file {path} is empty")
    return tok, path


def api(base, token, method, path, body=None, timeout=15.0):
    """One request. Returns (status, parsed_json_or_None, raw_text).
    Transport failure -> CANNOT-RUN here: it is never evidence about the graph."""
    data = None
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json",
               "X-Ostler-Destination": "owner_own_brief"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        status = e.code
    except (urllib.error.URLError, OSError) as exc:
        cannot_run(
            f"{method} {base}{path}: no HTTP answer at all ({exc}). Transport, not the "
            f"product: is the assistant API up on this port, and are you ON the box?"
        )
    try:
        parsed = json.loads(raw) if raw.strip() else None
    except ValueError:
        parsed = None
    return status, parsed, raw


def guard_auth(status, what):
    if status in (401, 403):
        cannot_run(
            f"{what}: HTTP {status}. The credential was rejected or is not the one this box "
            f"expects. That is an AUTH failure, not evidence about the graph."
        )


def fact_sentences(person):
    """Each fixture fact becomes one asserted sentence carrying its literal value."""
    out = []
    for f in person.get("facts", []):
        pred, val = f["predicate"], f["value"]
        if f.get("sentence"):
            out.append(f["sentence"])
        elif pred == "employer":
            out.append(f"Works at {val}.")
        elif pred == "role":
            out.append(f"Job title: {val}.")
        elif pred == "city":
            out.append(f"Based in {val}.")
        else:
            out.append(f"{pred}: {val}.")
    for r in person.get("relationships", []):
        out.append(f"{r['type'].capitalize()} of {r['name']}.")
    for e in person.get("events", []):
        out.append(f"{e['kind'].capitalize()} on {e['observed_at']}: {e['title']}.")
    return out


def load(fixture_path, base, token, timeout):
    with open(fixture_path, encoding="utf-8") as fh:
        fx = json.load(fh)
    person, gate = fx["person"], fx["gate"]
    name, expect = person["display_name"], gate["expect_fact"]
    sentences = fact_sentences(person)
    if not any(expect in s for s in sentences):
        cannot_run(
            f"fixture defect: gate.expect_fact {expect!r} does not appear verbatim in any "
            f"asserted sentence, so the gate could never find it. Fix seed_fixture.json."
        )

    # 1. Seed through the product's write route, one fact per assert.
    slug, statuses = None, []
    for s in sentences:
        body = {"subject": name, "fact_text": s, "asserted_via": "ostler-seed"}
        status, js, raw = api(base, token, "POST", "/api/v1/memory/assert", body, timeout)
        guard_auth(status, "memory/assert")
        if status != 200 or not isinstance(js, dict):
            cannot_run(f"memory/assert answered HTTP {status} with {raw[:200]!r}; nothing proven")
        statuses.append(js.get("status"))
        slug = slug or js.get("slug") or js.get("person_slug")
    say(f"asserted {len(sentences)} fact(s) for '{name}' via POST /api/v1/memory/assert; "
        f"statuses = {statuses}")
    if "created_person" not in statuses and "stored" not in statuses:
        cannot_run(f"memory/assert never reported created_person or stored: {statuses}")

    # 2. Prove it on the route the daemon reads.
    q = urllib.parse.quote(name)
    status, js, raw = api(base, token, "GET", f"/api/v1/people/context?name={q}", None, timeout)
    guard_auth(status, "people/context")
    if status != 200:
        cannot_run(f"people/context answered HTTP {status}: {raw[:200]!r}")
    facts = _facts_of(js)
    if facts is None:
        cannot_run(f"people/context returned no recognisable person record: {raw[:200]!r}")
    say(f"people/context for '{name}': {len(facts)} fact(s) in facts[]")
    for f in facts:
        say(f"  fact: {f!r}")
    hit = any(expect.lower() in str(f).lower() for f in facts)
    if not hit:
        print(
            f"SEED-LOAD FAIL: '{name}' resolves on /api/v1/people/context but facts[] does NOT "
            f"carry {expect!r}. The person is in the graph; the fact is not. (Gate input is RED.)",
            file=sys.stderr, flush=True,
        )
        sys.exit(EXIT_ABSENT)
    print(f"SEED-LOAD OK: '{name}' is in the graph and /api/v1/people/context facts[] carries "
          f"{expect!r} (slug {slug or _slug_of(js) or '?'}).")
    print(f"  gate inputs -> OSTLER_GATE_KNOWN_PERSON='{gate['known_person']}' "
          f"OSTLER_GATE_EXPECT_FACT='{expect}'")
    sys.exit(EXIT_OK)


def _facts_of(js):
    """people/context answers either a person dict or a list of them. Return facts[]
    of the first record that has one, [] if the record exists without facts,
    None if there is no person record at all."""
    recs = js if isinstance(js, list) else [js] if isinstance(js, dict) else []
    recs = [r for r in recs if isinstance(r, dict)]
    if not recs:
        return None
    for r in recs:
        if isinstance(r.get("facts"), list):
            return [f.get("text") or f.get("fact_text") or f.get("value") or f.get("statement")
                    if isinstance(f, dict) else f for f in r["facts"]]
    if any(k in recs[0] for k in ("name", "display_name", "slug", "person_uri")):
        return []
    return None


def _slug_of(js):
    recs = js if isinstance(js, list) else [js]
    for r in recs:
        if isinstance(r, dict) and r.get("slug"):
            return r["slug"]
    return None


def forget(fixture_path, base, token, timeout):
    with open(fixture_path, encoding="utf-8") as fh:
        fx = json.load(fh)
    name = fx["person"]["display_name"]
    q = urllib.parse.quote(name)
    status, js, raw = api(base, token, "GET", f"/api/v1/people/context?name={q}", None, timeout)
    guard_auth(status, "people/context (forget lookup)")
    slug = _slug_of(js) if status == 200 else None
    slug = slug or fx["person"]["slug"]
    status, js, raw = api(base, token, "POST", f"/api/v1/people/{slug}/forget", {}, timeout)
    guard_auth(status, "people/forget")
    if status != 200:
        cannot_run(f"people/{slug}/forget answered HTTP {status}: {raw[:200]!r}")
    print(f"SEED-FORGET OK: '{name}' (slug {slug}) removed via POST /api/v1/people/{slug}/forget")
    sys.exit(EXIT_OK)


# ---------------------------------------------------------------------------
# --self-test: the loader against a stub of the two routes, with controls both
# ways. A loader that cannot be made to fail is not a measurement.
# ---------------------------------------------------------------------------
def self_test():
    import http.server
    import socketserver
    import subprocess
    import tempfile

    TOKEN = "stub-token-for-self-test"

    class Stub(http.server.BaseHTTPRequestHandler):
        mode = "ok"          # ok | fact_missing | reject_token | no_person
        forgot = []
        asserted = []

        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authed(self):
            ok = self.headers.get("Authorization") == f"Bearer {TOKEN}" and self.mode != "reject_token"
            if not ok:
                self._send(401, {"error": "Unauthorized: missing or invalid service token"})
                return False
            if self.headers.get("X-Ostler-Destination") != "owner_own_brief":
                self._send(403, {"error": "owner destination not declared"})
                return False
            return True

        def do_POST(self):
            if not self._authed():
                return
            n = int(self.headers.get("Content-Length") or 0)
            js = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/v1/memory/assert":
                first = not Stub.asserted
                Stub.asserted.append(js["fact_text"])
                self._send(200, {"status": "created_person" if first else "stored",
                                 "slug": "jane-doe", "person_uri": "urn:p:seed"})
            elif self.path.startswith("/api/v1/people/") and self.path.endswith("/forget"):
                Stub.forgot.append(self.path.split("/")[4])
                self._send(200, {"status": "forgotten"})
            else:
                self._send(404, {"error": "no route"})

        def do_GET(self):
            if not self._authed():
                return
            if self.path.startswith("/api/v1/people/context"):
                if self.mode == "no_person":
                    self._send(200, {"error": "I don't have any information about that person."})
                    return
                facts = list(Stub.asserted)
                if self.mode == "fact_missing":
                    facts = [f for f in facts if "cable engineer" not in f]
                self._send(200, {"name": "Jane Doe", "slug": "jane-doe",
                                 "person_uri": "urn:p:seed", "facts": facts})
            else:
                self._send(404, {"error": "no route"})

    class Srv(socketserver.TCPServer):
        allow_reuse_address = True

    srv = Srv(("127.0.0.1", 0), Stub)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    fixture = {
        "person": {"display_name": "Jane Doe", "slug": "jane-doe",
                   "facts": [{"predicate": "employer", "value": "example.com",
                              "sentence": "Works as a submarine cable engineer at example.com."},
                             {"predicate": "city", "value": "Riverside"}]},
        "gate": {"known_person": "Jane Doe", "expect_fact": "cable engineer at example.com"},
    }
    fxdir = tempfile.mkdtemp(prefix="seed-selftest-")
    fxpath = os.path.join(fxdir, "fixture.json")
    with open(fxpath, "w") as fh:
        json.dump(fixture, fh)
    bad = dict(fixture); bad["gate"] = dict(fixture["gate"], expect_fact="Not In Any Sentence")
    badpath = os.path.join(fxdir, "bad.json")
    with open(badpath, "w") as fh:
        json.dump(bad, fh)

    def run(mode, *args, token=TOKEN, port_=None):
        Stub.mode = mode
        Stub.asserted.clear(); Stub.forgot.clear()
        env = dict(os.environ, OSTLER_PEOPLE_PORT=str(port_ or port), OSTLER_SERVICE_TOKEN=token,
                   OSTLER_SEED_HTTP_TIMEOUT="5")
        p = subprocess.run([sys.executable, os.path.abspath(__file__), *args],
                           env=env, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr

    results = []

    def arm(label, cond, detail):
        results.append((label, cond, detail))
        print(f"  [{'PASS' if cond else 'FAIL'}] {label}" + ("" if cond else f" -- {detail}"))

    rc, out = run("ok", fxpath)
    arm("stub carrying the fact -> exit 0, SEED-LOAD OK, gate inputs printed",
        rc == 0 and "SEED-LOAD OK" in out and "OSTLER_GATE_EXPECT_FACT='cable engineer at example.com'" in out, out[-400:])
    arm("the fact reached the write route verbatim (an assert carried the literal)",
        any("cable engineer at example.com" in s for s in Stub.asserted), repr(Stub.asserted))
    arm("the loader read the values back and printed them (predicate carries content, not a label)",
        "fact: 'Works as a submarine cable engineer at example.com.'" in out, out[-400:])

    undeclared = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/people/context?name=Jane+Doe",
        headers={"Authorization": f"Bearer {TOKEN}"})
    try:
        with urllib.request.urlopen(undeclared, timeout=5) as response:
            undeclared_status = response.status
    except urllib.error.HTTPError as exc:
        undeclared_status = exc.code
    arm("an authenticated but undeclared request is refused, not served",
        undeclared_status == 403, f"HTTP {undeclared_status}")

    rc, out = run("fact_missing", fxpath)
    arm("MUST-FAIL: context resolves the person but facts[] lacks the fact -> exit 1, not 0",
        rc == 1 and "facts[] does NOT carry" in out, f"rc={rc} {out[-300:]}")

    rc, out = run("reject_token", fxpath)
    arm("MUST-REFUSE: 401 -> exit 2 CANNOT-RUN naming AUTH, never 'not found'",
        rc == 2 and "AUTH failure" in out and "NOT carry" not in out, f"rc={rc} {out[-300:]}")

    rc, out = run("ok", fxpath, token="")
    arm("MUST-REFUSE: no token anywhere -> exit 2 before any request",
        rc == 2 and "no service token" in out and not Stub.asserted, f"rc={rc} {out[-300:]}")

    dead = socketserver.TCPServer(("127.0.0.1", 0), Stub); dead_port = dead.server_address[1]; dead.server_close()
    rc, out = run("ok", fxpath, port_=dead_port)
    arm("MUST-REFUSE: connection refused -> exit 2 naming transport, not the graph",
        rc == 2 and "no HTTP answer" in out, f"rc={rc} {out[-300:]}")

    rc, out = run("no_person", fxpath)
    arm("context answers the confabulation shape (no person record) -> exit 2, not a false fact-absent",
        rc == 2 and "no recognisable person record" in out, f"rc={rc} {out[-300:]}")

    rc, out = run("ok", badpath)
    arm("fixture defect: expect_fact not in any asserted sentence -> exit 2 before seeding",
        rc == 2 and "fixture defect" in out and not Stub.asserted, f"rc={rc} {out[-300:]}")

    rc, out = run("ok", "--forget", fxpath)
    arm("--forget POSTs /api/v1/people/<slug>/forget for the seeded slug -> exit 0",
        rc == 0 and Stub.forgot == ["jane-doe"] and "SEED-FORGET OK" in out, f"rc={rc} forgot={Stub.forgot} {out[-200:]}")

    srv.shutdown()
    n_pass = sum(1 for _, c, _ in results if c)
    print(f"== {n_pass} pass / {len(results) - n_pass} fail / {len(results)} total ==")
    sys.exit(0 if n_pass == len(results) else 1)


def main(argv):
    if "--self-test" in argv:
        self_test()
        return
    do_forget = "--forget" in argv
    args = [a for a in argv if not a.startswith("--")]
    fixture = args[0] if args else DEFAULT_FIXTURE
    if not os.path.isfile(fixture):
        cannot_run(f"fixture not found: {fixture}")
    port = int(os.environ.get("OSTLER_PEOPLE_PORT", "8090"))
    timeout = float(os.environ.get("OSTLER_SEED_HTTP_TIMEOUT", "15"))
    base = f"http://127.0.0.1:{port}"
    token, where = resolve_token()
    say(f"people-API {base}; credential from {where} (never printed)")
    if do_forget:
        forget(fixture, base, token, timeout)
    load(fixture, base, token, timeout)


if __name__ == "__main__":
    main(sys.argv[1:])
