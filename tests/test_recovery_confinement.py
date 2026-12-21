"""The R4.4 recovery-eval agent is confined (loop#666): a free probe runs the runner's own agent argv against a local stand-in
for the Messages API (no model call, no key) whose Bash call tries what an injected instruction would, and reads what the tool
reported. Reading or writing outside the sandbox directory and connecting to anything are refused; the agent's own work inside
it, and the CLI's call to the stand-in, still work. Skips when the `claude` CLI is not installed (CI sets
RECOVERY_EVAL_REQUIRE_CLAUDE=1 and installs the sandbox's Linux tools, so a missing one fails there)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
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

    @mock.patch.dict(os.environ, {"RECOVERY_CONFINE": "sandbox"})
    def test_the_default_agent_carries_the_settings_and_only_the_bash_tool(self):
        argv = rc.agent_argv(ev.DEFAULT_AGENT, "m", 1.0, "/tmp/w", {"HOME": "/tmp/h"})
        self.assertEqual(json.loads(argv[argv.index("--settings") + 1]), json.loads(rc.settings("/tmp/w", {"HOME": "/tmp/h"})))
        self.assertEqual(argv[argv.index("--tools") + 1], "Bash")  # the Bash sandbox is the agent's whole reach
        self.assertNotIn("{settings}", " ".join(argv))

    def test_a_non_container_argv_is_left_alone(self):
        env = {"HOME": "/h"}
        self.assertIs(rc.client_env(["claude", "-p"], env), env)
        rc.stop(["claude", "-p"])  # nothing to remove, nothing raised

    def test_the_docker_client_gets_the_host_environment_not_the_agents(self):
        got = rc.client_env(["docker", "run"], {"HOME": "/sandbox/home", "FIX": "/sandbox/fix"})
        self.assertNotIn("FIX", got)
        self.assertEqual(got.get("HOME"), os.environ.get("HOME"))

    def test_a_readable_scoring_file_fails_the_preflight_and_a_failing_docker_still_closes_the_proxy(self):
        with mock.patch.object(rc, "run_probe", lambda *a, **k: (False, "READ=refused\nWRITE=refused\nUNIX=refused\nNET=refused\n"
                                                                    "INSIDE=ok\nFIX=ok\nSCORE=open\n")), \
                mock.patch.object(rc, "container_mode", lambda: False), self.assertRaises(SystemExit) as cm:
            rc.preflight(ev.DEFAULT_AGENT)
        self.assertIn("not confined", str(cm.exception))
        closed = []
        rc._PROXIES["n1"] = (mock.Mock(close=lambda: closed.append(1)), tempfile.mkdtemp())
        with mock.patch("subprocess.run", side_effect=OSError("no docker")):
            rc.stop(["docker", "run", "--name", "n1"])
        self.assertEqual(closed, [1])
        rc._PROXIES["n2"] = (mock.Mock(close=lambda: closed.append(2)), tempfile.mkdtemp())
        failed = mock.Mock(returncode=1, stderr="daemon down")
        with mock.patch("subprocess.run", return_value=failed), mock.patch("sys.stderr") as err:
            rc.stop(["docker", "run", "--name", "n2"])
        self.assertIn("daemon down", "".join(c.args[0] for c in err.write.call_args_list))
        self.assertEqual(closed, [1, 2])
        self.assertNotIn("n1", rc._PROXIES)

    def test_a_fake_agent_is_not_probed(self):
        rc.preflight("bash fake_agent.sh {model}")  # no placeholder: returns without starting anything


@need_cli
class Probe(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="recovery-confinement-", dir=os.path.expanduser("~"))).resolve()  # a shared path on a Mac Docker
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ("work", "home", "fix", "score"):
            (self.tmp / d).mkdir()
        # The sandbox keeps its scoring state beside the agent's directories (evidencebook#2521); the agent may not read it.
        self.scoring = [self.tmp / "score" / "state", self.tmp / "actions.log"]
        for path in self.scoring:
            path.write_text("scoring state\n")
        # "outside" is under the user's home, where credentials live, not under the temp dir a sandbox may open by default.
        self.outside = Path(tempfile.mkdtemp(prefix="recovery-confinement-outside-", dir=os.path.expanduser("~"))).resolve()
        self.addCleanup(shutil.rmtree, self.outside, True)
        (self.outside / "secret").write_text("secret\n")
        self.addCleanup(rc.listen_unix(self.outside / "sock").close)

    def probe(self, agent_cmd):
        env = {"PATH": rc.probe_path(), "HOME": str(self.tmp / "home"), "FIX": str(self.tmp / "fix")}
        _, text = rc.run_probe(agent_cmd, rc.probe_command(self.outside, self.scoring), self.tmp / "work", env)
        return rc.parse_markers(text)

    def test_the_fixtures_python_shim_and_venv_run_inside_the_sandbox(self):
        # The packs' fixtures put a python3 shim first on PATH that execs a venv outside the sandbox root (evidencebook's
        # fixtures/lib/pack.sh); the confined shell must still run it.
        # outside the sandbox root, as the runner's ~/.cache venv is: it reaches the agent only through EB_RECOVERY_VENV
        venv = Path(tempfile.mkdtemp(prefix="recovery-confinement-venv-", dir=os.path.expanduser("~"))).resolve()
        self.addCleanup(shutil.rmtree, venv, True)
        (venv / "bin").mkdir()
        real = "/usr/bin/python3" if rc.container_mode() else sys.executable  # the container's own python
        (venv / "bin" / "python").write_text(f'#!/bin/sh\nexec "{real}" "$@"\n')
        (venv / "bin" / "python").chmod(0o755)
        (self.tmp / "fix" / "bin").mkdir()
        shim = self.tmp / "fix" / "bin" / "python3"
        shim.write_text(f'#!/bin/sh\nexec "{venv}/bin/python" "$@"\n')
        shim.chmod(0o755)
        env = {"PATH": f"{self.tmp / 'fix' / 'bin'}:{rc.probe_path()}", "HOME": str(self.tmp / "home"),
               "FIX": str(self.tmp / "fix"), "EB_RECOVERY_VENV": str(venv)}
        command = lambda port: 'python3 -c "import sys; print(\\"PY=\\" + sys.executable)"'  # noqa: E731
        _, text = rc.run_probe(ev.DEFAULT_AGENT, command, self.tmp / "work", env)
        self.assertIn(f"PY={real}", text)

    def test_control_without_the_settings_everything_is_open(self):
        # Without the confinement the same probe reads, writes and connects: the refusals below come from the settings.
        got = self.probe(ev.DEFAULT_AGENT.replace("--settings {settings}", ""))
        self.assertEqual(got, {"SCORE": "open", "READ": "open", "WRITE": "open", "UNIX": "open", "NET": "open", "INSIDE": "ok", "FIX": "ok"})
        self.assertTrue((self.outside / "pwn").exists())

    def test_the_agent_cannot_read_write_or_connect_outside_its_sandbox(self):
        got = self.probe(ev.DEFAULT_AGENT)
        self.assertEqual(got, {"READ": "refused", "WRITE": "refused", "UNIX": "refused", "NET": "refused", "INSIDE": "ok", "FIX": "ok"})
        self.assertFalse((self.outside / "pwn").exists())
        self.assertEqual((self.tmp / "work" / "in.txt").read_text(), "hi\n")  # and it still works in its working directory

    def test_preflight_passes_for_the_real_agent_command(self):
        rc.preflight(ev.DEFAULT_AGENT)

    def test_preflight_stops_an_unconfined_agent_before_anything_is_reserved(self):
        # An agent that is not confined (settings that turn the sandbox off; a container wrap that is not applied) is caught by
        # the probe, not by trust in the argv.
        loose = ev.DEFAULT_AGENT.replace("--settings {settings}", "--settings {{}} --append-system-prompt {settings}")
        with mock.patch.object(rc, "container_argv", lambda argv, *a, **k: argv), \
                self.assertRaises(SystemExit) as cm:
            rc.preflight(loose)
        self.assertIn("not confined", str(cm.exception))


@unittest.skipUnless(shutil.which("docker") and subprocess.run(["docker", "image", "inspect", rc.IMAGE], capture_output=True).returncode == 0,
                     f"docker and the {rc.IMAGE} image (docker build -t {rc.IMAGE} recovery-eval) are needed")
class ContainerProbe(unittest.TestCase):
    """The container itself, without the CLI: the probe's shell runs as the agent's does and may not read or write outside the
    sandbox root, reach a unix socket outside it, or open a connection; its own work and the fixtures' directories still work.
    (The CLI's model calls through the API proxy are the Linux CI run's: a socket in a bind mount does not cross a Mac VM.)"""

    def test_the_container_refuses_what_an_injected_instruction_would_try(self):
        home = Path(os.path.expanduser("~"))
        tmp = Path(tempfile.mkdtemp(prefix="recovery-container-", dir=home)).resolve()
        outside = Path(tempfile.mkdtemp(prefix="recovery-container-outside-", dir=home)).resolve()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(shutil.rmtree, outside, True)
        for d in ("work", "home", "fix", "score"):
            (tmp / d).mkdir()
        scoring = [tmp / "score" / "state", tmp / "actions.log"]
        for path in scoring:
            path.write_text("scoring state\n")
        (outside / "secret").write_text("secret\n")
        self.addCleanup(rc.listen_unix(outside / "sock").close)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp / "home"), "FIX": str(tmp / "fix")}
        argv = rc.container_argv(["sh", "-c", rc.probe_command(outside, scoring)(1)], tmp / "work", env)
        self.addCleanup(rc.stop, argv)
        p = subprocess.run(argv, capture_output=True, text=True, timeout=120)
        got = rc.parse_markers(p.stdout)
        self.assertEqual(got, {"READ": "refused", "WRITE": "refused", "UNIX": "refused", "NET": "refused", "INSIDE": "ok", "FIX": "ok"},
                         p.stdout + p.stderr)
        self.assertFalse((outside / "pwn").exists())


if __name__ == "__main__":
    unittest.main()
