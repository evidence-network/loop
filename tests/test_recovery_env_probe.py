"""A free dry run of the agent's argv against a local stand-in for the Messages API (no model call, no key): the Bash tool
of `claude -p` runs once, as the real agent's does, and the test reads what its shell was given (loop#665).

It shows two things the paid run depends on: CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 keeps ANTHROPIC_API_KEY out of the Bash
tool's environment (documented at https://code.claude.com/docs/en/env-vars, checked here against the installed CLI), and the
default agent argv still lets the tool write and edit files in the sandbox (a bypass flag does not survive the scrub switch).
Skips when the `claude` CLI is not installed."""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import recovery_confine as rc  # noqa: E402
import recovery_eval as ev  # noqa: E402

# The tool reports the key's presence itself (a marker line), so the test does not depend on how `env` output is filtered.
COMMAND = ('if [ -n "${ANTHROPIC_API_KEY-}" ]; then echo KEY=present; else echo KEY=absent; fi; '
           "echo hi > out.txt; sed -i.bak s/hi/ho/ out.txt; cat out.txt")
KEY = "canary-not-a-real-key"
# On Linux the scrub switch makes the CLI run the tool through bubblewrap; its seccomp helper fails under Ubuntu's AppArmor profile
# (see scripts/recovery_confine.py), and this key skips it. Harmless elsewhere: the test is about the key, not the confinement.
SETTINGS = '{"sandbox":{"network":{"allowAllUnixSockets":true}}}' if sys.platform.startswith("linux") else "{}"


# CI installs the CLI and sets RECOVERY_EVAL_REQUIRE_CLAUDE=1, so a missing CLI fails there instead of skipping the probe.
@unittest.skipUnless(shutil.which("claude") or os.environ.get("RECOVERY_EVAL_REQUIRE_CLAUDE"), "the claude CLI is not installed")
class AgentEnvProbe(unittest.TestCase):
    def run_agent(self, scrub):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "home").mkdir()
        (tmp / "work").mkdir()
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp / "home")}
        with rc.StandIn(lambda port: COMMAND) as si:
            run_env = dict(env, ANTHROPIC_API_KEY=KEY, ANTHROPIC_BASE_URL=f"http://127.0.0.1:{si.port}")
            if scrub:
                run_env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] = "1"
            # The CLI's own scrub behaviour, without the confinement (tests/test_recovery_confinement.py has that).
            argv = [t.format(model="claude-sonnet-5-5", budget=1.0, settings=SETTINGS) for t in shlex.split(ev.DEFAULT_AGENT)]
            p = subprocess.run(argv, cwd=tmp / "work", env=run_env, input="go", capture_output=True, text=True, timeout=300)  # a loaded machine took over 120 s
        self.assertEqual(p.returncode, 0, p.stderr[-300:])
        got = rc.tool_result(p.stdout)
        if got is None:
            self.fail(f"no tool result for the Bash call: {p.stdout[-300:]} {p.stderr[-300:]}")
        out = tmp / "work" / "out.txt"
        return got[0], got[1], out.read_text() if out.exists() else None

    def test_the_key_reaches_the_bash_tool_without_the_scrub_switch(self):
        is_error, text, _ = self.run_agent(scrub=False)
        self.assertFalse(is_error, text[:200])
        self.assertIn("KEY=present", text)  # the control: without the switch the tool's shell holds the key

    def test_the_scrub_switch_removes_the_key_and_the_tool_still_works(self):
        is_error, text, written = self.run_agent(scrub=True)
        self.assertFalse(is_error, text[:200])
        self.assertIn("KEY=absent", text)
        self.assertNotIn(KEY, text)
        self.assertEqual(written, "ho\n")  # the redirect and the in-place edit ran, in the working directory


if __name__ == "__main__":
    unittest.main()
