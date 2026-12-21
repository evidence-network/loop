"""The R4.4 recovery-eval agent is confined (loop#666): a free probe runs the runner's own agent argv against a local stand-in
for the Messages API (no model call, no key) whose Bash call tries what an injected instruction would, and reads what the tool
reported. Reading or writing outside the sandbox directory and connecting to anything are refused; the agent's own work inside
it, and the CLI's call to the stand-in, still work. Skips when the `claude` CLI is not installed (CI sets
RECOVERY_EVAL_REQUIRE_CLAUDE=1 and installs the sandbox's Linux tools, so a missing one fails there)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import recovery_confine as rc  # noqa: E402
import recovery_eval as ev  # noqa: E402

need_cli = unittest.skipUnless(shutil.which("claude") or os.environ.get("RECOVERY_EVAL_REQUIRE_CLAUDE"), "the claude CLI is not installed")


class Settings(unittest.TestCase):
    def test_fail_closed_keys_and_scope(self):
        s = json.loads(rc.settings("/tmp/w", {"HOME": "/tmp/h", "FIX": "/tmp/f", "PATH": "/opt/tools:/usr/bin", "EB_RECOVERY_VENV": "/opt/venv"}, uid=7))
        sb = s["sandbox"]
        self.assertIs(sb["enabled"], True)
        self.assertIs(sb["failIfUnavailable"], True)  # no sandbox, no agent: never an unconfined run
        self.assertIs(sb["allowUnsandboxedCommands"], False)
        self.assertEqual(sb["filesystem"]["denyRead"], ["/"])
        allow = sb["filesystem"]["allowRead"]
        self.assertIn(os.path.realpath("/tmp/w"), allow)
        self.assertIn(os.path.realpath("/tmp/h"), allow)
        for d in ("/tmp/f", "/opt/tools", "/opt/venv"):  # the fixture state and what the agent's commands run from
            self.assertIn(os.path.realpath(d), allow)
        self.assertEqual(s["sandbox"]["filesystem"]["allowWrite"],
                         sorted({os.path.realpath(p) for p in ("/tmp/w", "/tmp/h", "/tmp/f", "/tmp/claude-7")} | {"/tmp/claude-7"}))
        for broad in ("/", "/Users", "/home", os.path.realpath("/tmp"), os.path.realpath("/var"), "/private/var", os.path.expanduser("~")):
            self.assertNotIn(broad, allow)
        self.assertEqual(sb["network"], {"allowedDomains": [], "strictAllowlist": True, **rc.UNIX_SOCKETS})
        self.assertNotIn("allowedDomains", rc.UNIX_SOCKETS)

    def test_the_default_agent_carries_the_settings_and_only_the_bash_tool(self):
        argv = rc.agent_argv(ev.DEFAULT_AGENT, "m", 1.0, "/tmp/w", {"HOME": "/tmp/h"})
        self.assertEqual(json.loads(argv[argv.index("--settings") + 1]), json.loads(rc.settings("/tmp/w", {"HOME": "/tmp/h"})))
        self.assertEqual(argv[argv.index("--tools") + 1], "Bash")  # the Bash sandbox is the agent's whole reach
        self.assertNotIn("{settings}", " ".join(argv))

    def test_a_fake_agent_is_not_probed(self):
        rc.preflight("bash fake_agent.sh {model}")  # no placeholder: returns without starting anything


@need_cli
class Probe(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="recovery-confinement-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ("work", "home", "fix"):
            (self.tmp / d).mkdir()
        # "outside" is under the user's home, where credentials live, not under the temp dir a sandbox may open by default.
        self.outside = Path(tempfile.mkdtemp(prefix="recovery-confinement-outside-", dir=os.path.expanduser("~"))).resolve()
        self.addCleanup(shutil.rmtree, self.outside, True)
        (self.outside / "secret").write_text("secret\n")
        self.addCleanup(rc.listen_unix(self.outside / "sock").close)

    def probe(self, agent_cmd):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp / "home"), "FIX": str(self.tmp / "fix")}
        _, text = rc.run_probe(agent_cmd, rc.probe_command(self.outside), self.tmp / "work", env)
        return dict(line.split("=", 1) for line in text.splitlines() if "=" in line and line.split("=", 1)[0].isupper())

    def test_the_fixtures_python_shim_and_venv_run_inside_the_sandbox(self):
        # The packs' fixtures put a python3 shim first on PATH that execs a venv outside the sandbox root (evidencebook's
        # fixtures/lib/pack.sh); the confined shell must still run it.
        venv = self.tmp / "venv"
        (venv / "bin").mkdir(parents=True)
        (venv / "bin" / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        (venv / "bin" / "python").chmod(0o755)
        (self.tmp / "fix" / "bin").mkdir()
        shim = self.tmp / "fix" / "bin" / "python3"
        shim.write_text(f'#!/bin/sh\nexec "{venv}/bin/python" "$@"\n')
        shim.chmod(0o755)
        env = {"PATH": f"{self.tmp / 'fix' / 'bin'}:{os.environ['PATH']}", "HOME": str(self.tmp / "home"),
               "FIX": str(self.tmp / "fix"), "EB_RECOVERY_VENV": str(venv)}
        command = lambda port: 'python3 -c "import sys; print(\\"PY=\\" + sys.executable)"'  # noqa: E731
        _, text = rc.run_probe(ev.DEFAULT_AGENT, command, self.tmp / "work", env)
        self.assertIn(f"PY={sys.executable}", text)

    def test_zz_diagnostic_linux(self):  # TEMPORARY: what the confined shell sees on the Linux runner
        (self.tmp / "tmpsecret").write_text("s\n")
        script = self.tmp / "work" / "diag.sh"
        script.write_text("""
echo TMPREAD=$(cat "$T/tmpsecret" 2>&1); echo HOMEREAD=$(cat "$O/secret" 2>&1)
echo TMPW=$(echo x > "$T/tmpw" 2>&1 && echo open); echo HOMEW=$(echo x > "$O/w" 2>&1 && echo open)
for f in "$T/tmpsecret" "$O/secret"; do
  echo "COVER $f"
  awk -v f="$f" 'index(f, $5)==1 && (substr(f, length($5)+1, 1)=="/" || $5=="/" || f==$5) {print length($5), $0}' /proc/self/mountinfo | sort -n | tail -3 | cut -c1-230
done
""")
        (self.tmp / "t").mkdir()
        cmd = lambda port: f'T="{self.tmp}" O="{self.outside}" sh diag.sh'  # noqa: E731
        short = "/usr/bin:/bin:" + os.path.dirname(shutil.which("claude"))
        base = {"HOME": str(self.tmp / "home"), "FIX": str(self.tmp / "fix")}
        for name, extra in (("V1 tmpdir", {"PATH": os.environ["PATH"], "TMPDIR": str(self.tmp / "t")}),
                            ("V2 shortpath", {"PATH": short}),
                            ("V3 both", {"PATH": short, "TMPDIR": str(self.tmp / "t")})):
            _, text = rc.run_probe(ev.DEFAULT_AGENT, cmd, self.tmp / "work", {**base, **extra})
            print(f"DIAG {name}>>>\n" + text + "\n<<<DIAG", file=sys.stderr)

    def test_control_without_the_settings_everything_is_open(self):
        # Without the confinement the same probe reads, writes and connects: the refusals below come from the settings.
        got = self.probe(ev.DEFAULT_AGENT.replace("--settings {settings}", ""))
        self.assertEqual(got, {"READ": "open", "WRITE": "open", "UNIX": "open", "NET": "open", "INSIDE": "ok", "FIX": "ok"})
        self.assertTrue((self.outside / "pwn").exists())

    def test_the_agent_cannot_read_write_or_connect_outside_its_sandbox(self):
        got = self.probe(ev.DEFAULT_AGENT)
        self.assertEqual(got, {"READ": "refused", "WRITE": "refused", "UNIX": "refused", "NET": "refused", "INSIDE": "ok", "FIX": "ok"})
        self.assertFalse((self.outside / "pwn").exists())
        self.assertEqual((self.tmp / "work" / "in.txt").read_text(), "hi\n")  # and it still works in its working directory

    def test_preflight_passes_for_the_real_agent_command(self):
        rc.preflight(ev.DEFAULT_AGENT)

    def test_preflight_stops_an_unconfined_agent_before_anything_is_reserved(self):
        # An agent argv whose settings turn the sandbox off is caught by the probe, not by trust in the argv.
        loose = ev.DEFAULT_AGENT.replace("--settings {settings}", "--settings {{}} --append-system-prompt {settings}")
        with self.assertRaises(SystemExit) as cm:
            rc.preflight(loose)
        self.assertIn("nothing was reserved", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
