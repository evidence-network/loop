"""A stand-in for one mesh-llm node's two HTTP listeners, for tests/test_lab_roll.py (loop#535).

  python3 lab_roll_fake_node.py <console port> <api port> <node name> <home> <behave file>

Console: GET /api/status (llama_ready, publication_state, lab-1's invite token = a hash of its mesh key, so the same key
means the same mesh), GET /api/plugin-keys, POST /api/plugins/pay-lightning/tools/control (the buyer policy: it resets to
free_only at every start, as the real plugin does; {"command": "policy"} reads it, with a "value" sets it). API: GET /v1/models.
A behave file line "<node>: <word>" changes one node: badtoken (lab-1 reports another token), nopolicy (a set is accepted and
ignored), garbage (the policy read answers something with no policy in it), ui-invalid (the capsules web UI is reported invalid),
ui-404, ui-204, ui-302 (the capsules web UI entry script answers that status: only a plain 200 passes).
GET /api/plugins lists the capsules plugin with the web_ui state the host derives from the node's own install registration
(.mesh-llm/plugins/capsules/plugin-install.json): ready when the install says its web UI validated, invalid otherwise (loop#652);
GET /api/plugins/capsules/web-ui/assets/register-mesh-plugin-ui.js answers 200 only then (the lab nodes are headless: their UI routes answer 404).
"""
import hashlib
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from local_http import LocalHTTPServer  # noqa: E402

console_port, api_port, name, home, behave_file = sys.argv[1:]
behave = set()
if os.path.exists(behave_file):
    for line in open(behave_file):
        n, _, w = line.strip().partition(": ")
        if n == name:
            behave.add(w)
policy = {"mode": "free_only", "daily_budget_msat": None}
key = open(os.path.join(home, ".mesh-llm", "key")).read()
token = "tok-" + hashlib.sha256(key.encode()).hexdigest()[:24]
if "badtoken" in behave:
    token = "tok-another-mesh"


def capsules_web_ui():
    """The state mesh-llm reports for the capsules web UI: from the installed registration, never from a bare `command =` entry."""
    try:
        reg = json.load(open(os.path.join(home, ".mesh-llm", "plugins", "capsules", "plugin-install.json")))
        ok = reg["manifest"]["web_ui"]["validation"]["status"] == "valid" and "ui-invalid" not in behave
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if ok:
        return {"state": "ready", "available": True}
    return {"state": "invalid", "available": False, "unavailable_reason": "web UI bundle metadata is unavailable"}


class Console(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, doc, code=200):
        body = json.dumps(doc).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/status":
            doc = {"llama_ready": True, "publication_state": "private", "peers": []}
            if name == "lab-1":
                doc["token"] = token
            self.send(doc)
        elif self.path == "/api/plugins":
            self.send([{"name": "capsules", "web_ui": capsules_web_ui()}])
        elif self.path == "/api/plugins/capsules/web-ui/assets/register-mesh-plugin-ui.js":
            status = 200 if capsules_web_ui()["state"] == "ready" else 404
            for word, code in (("ui-404", 404), ("ui-204", 204), ("ui-302", 302)):
                if word in behave:
                    status = code
            self.send({"page": "evidence"}, status)
        elif self.path == "/api/plugin-keys":
            self.send({"peers": {f"p{i}": {"capsules": "ab" * 32} for i in range(2)}})
        else:
            self.send({}, 404)

    def do_POST(self):
        if self.path != "/api/plugins/pay-lightning/tools/control":
            return self.send({}, 404)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if isinstance(body.get("value"), dict):
            if "nopolicy" not in behave:
                policy.update(body["value"])
            return self.send({"ok": True})
        if "garbage" in behave:
            return self.send({"ok": True, "result": {"note": "no policy here"}})
        self.send({"ok": True, "result": dict(policy)})


# The id /v1/models lists: "lab-model", or what a model-id file beside the build's behave file holds (an HF ref's id carries an
# @revision the advertised name in run/model-name lacks, and each build may list another one, loop#543).
MODEL_ID_FILE = os.path.join(os.path.dirname(behave_file), "model-id")


class Api(Console):
    def do_GET(self):
        mid = open(MODEL_ID_FILE).read().strip() if os.path.exists(MODEL_ID_FILE) else "lab-model"
        self.send({"data": [{"id": mid}]} if self.path == "/v1/models" else {}, 200 if self.path == "/v1/models" else 404)


servers = [LocalHTTPServer(("127.0.0.1", int(console_port)), Console), LocalHTTPServer(("127.0.0.1", int(api_port)), Api)]
for s in servers[1:]:
    threading.Thread(target=s.serve_forever, daemon=True).start()
servers[0].serve_forever()
