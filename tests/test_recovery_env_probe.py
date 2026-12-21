"""A free dry run of the agent's argv against a local stand-in for the Messages API (no model call, no key): the Bash tool
of `claude -p` runs once, as the real agent's does, and the test reads what its shell was given (loop#665).

It shows two things the paid run depends on: CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 keeps ANTHROPIC_API_KEY out of the Bash
tool's environment (documented at https://code.claude.com/docs/en/env-vars, checked here against the installed CLI), and the
default agent argv still lets the tool write and edit files in the sandbox (a bypass flag does not survive the scrub switch).
Skips when the `claude` CLI is not installed."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import recovery_eval as ev  # noqa: E402

COMMAND = "env; echo hi > out.txt; sed -i.bak s/hi/ho/ out.txt; cat out.txt"
KEY = "canary-not-a-real-key"


def sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def message(block, stop):
    ev_ = [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "m", "content": [],
                                                  "stop_reason": None, "usage": {"input_tokens": 1, "output_tokens": 1}}}]
    if block["type"] == "text":
        ev_ += [{"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": block["text"]}}]
    else:
        ev_ += [{"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}}]
    ev_ += [{"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                                         "usage": {"output_tokens": 5}}, {"type": "message_stop"}]
    return sse(ev_)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        done = any(isinstance(m.get("content"), list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in m["content"])
                   for m in body.get("messages", []))
        data = message({"type": "text", "text": "done"}, "end_turn") if (done or not body.get("tools")) \
            else message({"type": "tool_use", "input": {"command": COMMAND}}, "tool_use")
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@unittest.skipUnless(shutil.which("claude"), "the claude CLI is not installed")
class AgentEnvProbe(unittest.TestCase):
    def run_agent(self, scrub):
        srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "home").mkdir()
        (tmp / "work").mkdir()
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp / "home"), "ANTHROPIC_API_KEY": KEY,
               "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{srv.server_port}"}
        if scrub:
            env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] = "1"
        argv = [t.format(model="claude-sonnet-5-5", budget=1.0) for t in shlex.split(ev.DEFAULT_AGENT)]
        p = subprocess.run(argv, cwd=tmp / "work", env=env, input="go", capture_output=True, text=True, timeout=120)
        for line in p.stdout.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "user":
                c = e["message"]["content"][0]
                return bool(c.get("is_error")), c["content"] if isinstance(c["content"], str) else json.dumps(c["content"])
        self.fail(f"no tool result in the agent's output: {p.stdout[-300:]} {p.stderr[-300:]}")

    def test_the_key_reaches_the_bash_tool_without_the_scrub_switch(self):
        is_error, text = self.run_agent(scrub=False)
        self.assertFalse(is_error, text[:200])
        self.assertIn(KEY, text)  # the control: without the switch the tool's shell holds the key

    def test_the_scrub_switch_removes_the_key_and_the_tool_still_works(self):
        is_error, text = self.run_agent(scrub=True)
        self.assertFalse(is_error, text[:200])
        self.assertNotIn(KEY, text)
        self.assertNotIn("ANTHROPIC_API_KEY", text)
        self.assertTrue(text.rstrip().endswith("ho"), text[-100:])  # the redirect and the in-place edit ran


if __name__ == "__main__":
    unittest.main()
