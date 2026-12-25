#!/usr/bin/env python3
import http.server
import json
import os
import sys
import threading
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "box_walk_probes", "lib"))


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("X-Ostler-Destination") != "owner_own_brief":
            body = b'{"error":"destination required"}'
            self.send_response(403)
        else:
            body = b'{"debts":[],"degraded":false}'
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = http.server.HTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ["OSTLER_HUB_HOST"] = "http://127.0.0.1:%d" % server.server_port
os.environ["PWG_SERVICE_TOKEN"] = "synthetic-test-token"

failures = []
try:
    import wow_moments as moments
    code, body = moments._hub("/api/v1/reply-debt")
    if code != 200 or body != {"debts": [], "degraded": False}:
        failures.append("_hub did not declare owner_own_brief; HTTP %s" % code)

    request = urllib.request.Request(
        os.environ["OSTLER_HUB_HOST"] + "/api/v1/reply-debt",
        headers={"Authorization": "Bearer synthetic-test-token"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            direct_status = response.status
    except urllib.error.HTTPError as exc:
        direct_status = exc.code
    if direct_status != 403:
        failures.append("undeclared negative control returned HTTP %s, not 403" % direct_status)
finally:
    server.shutdown()

for failure in failures:
    print("FAIL", failure)
print("%d failure(s)" % len(failures))
sys.exit(1 if failures else 0)
