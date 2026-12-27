"""scripts/tool_cache.py: step 08's tests refuse a tool cache older than the run's commits (loop#620).

Run: python3 -B -m unittest tests.test_step08_tool_cache -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402
import tool_cache  # noqa: E402

OVERRIDES = ("LOOP_STEP02_BOOK_BIN", "LOOP_STEP05_DEAL_BIN", "LOOP_LEDGER_CHECK_BIN", "CAPSULECTL",
             "CAPSULECTL_PLUGIN_ROOTS", "CAPSULE_CLI", "LOOP_DEPS")
NEW, OLD = "a" * 40, "b" * 40


class StaleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tools = self.tmp / "tools"
        env = {k: v for k, v in os.environ.items() if k not in OVERRIDES}
        env["LOOP_TOOLS"] = str(self.tools)
        self.enterContext(mock.patch.dict(os.environ, env, clear=True))

    def snapshot(self):
        """A run snapshot with every floating row of versions.lock (`main` or a `prefix*` branch glob) at NEW."""
        rows = [{"name": name, "repository": repo, "ref": ref, "branch": "main", "sha": NEW if ref == "main" or ref.endswith("*") else ref}
                for name, (repo, ref) in finding.pins().items()]
        path = self.tmp / "deps.json"
        path.write_text(json.dumps({"schema": 1, "dependencies": rows}))
        os.environ["LOOP_DEPS"] = str(path)

    def program(self, path, text="#!/bin/sh\n"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
        return path

    def driver(self, commit, name="02-book"):
        path = self.program(self.tools / name / "bin" / f"loop-step{name[:2]}-{name[3:]}")
        Path(f"{path}.commits").write_text(f"capsule-evidence-store {commit}\ncheckpointed-local-log {commit}\n")
        return path

    def capsulectl(self, core, plugin):
        bin_ = self.tools / "bin"
        self.program(bin_ / "capsulectl")
        self.program(bin_ / "capsulectl-book", f"#!/bin/sh\necho capsulectl-book {finding.dep_version(plugin)}\n")
        (bin_ / "capsulectl.built-from").write_text(f"repo {core} {core} capsule-cli {core}\n")

    def test_no_tools_is_not_stale_with_or_without_a_snapshot(self):
        self.assertEqual(tool_cache.stale(), [])
        self.snapshot()
        self.assertEqual(tool_cache.stale(), [])

    def test_a_tool_with_no_snapshot_is_stale(self):
        self.driver(NEW)
        self.assertEqual(tool_cache.stale(), [tool_cache.NO_SNAPSHOT])

    def test_drivers_and_capsulectl_at_the_runs_commits_are_current(self):
        self.snapshot()
        self.driver(NEW)
        self.driver(NEW, "05-deal")
        self.capsulectl(NEW, NEW)
        self.assertEqual(tool_cache.stale(), [])

    def test_a_driver_at_an_older_commit_or_with_no_record_is_named_with_its_setup(self):
        self.snapshot()
        self.driver(OLD)
        os.remove(f"{self.driver(NEW, '05-deal')}.commits")
        found = tool_cache.stale()
        self.assertEqual(len(found), 2, found)
        self.assertIn("steps/02-book.setup.sh", found[0])
        self.assertIn("steps/05-deal.setup.sh", found[1])

    def test_an_override_the_step_takes_is_not_judged(self):
        self.snapshot()
        self.driver(OLD)
        os.environ["LOOP_STEP02_BOOK_BIN"] = str(self.program(self.tmp / "mine"))
        self.assertEqual(tool_cache.stale(), [])

    def test_a_current_core_with_an_old_plugin_is_stale(self):
        self.snapshot()
        self.capsulectl(NEW, OLD)
        found = tool_cache.stale()
        self.assertEqual(len(found), 1, found)
        self.assertIn("capsulectl-book", found[0])
        self.assertIn("steps/12-join.setup.sh", found[0])

    def test_a_plugin_that_cannot_run_is_stale_not_a_traceback(self):
        self.snapshot()
        self.capsulectl(NEW, NEW)
        (self.tools / "bin" / "capsulectl-book").write_text("#!/no/such/interpreter\n")
        found = tool_cache.stale()
        self.assertEqual(len(found), 1, found)
        self.assertIn("capsulectl-book: " + str(self.tools / "bin" / "capsulectl-book") + " cannot be run", found[0])

    def test_a_plugin_that_hangs_is_named_and_does_not_stop_the_caller(self):
        self.snapshot()
        self.capsulectl(NEW, NEW)
        self.program(self.tools / "bin" / "capsulectl-book", "#!/bin/sh\nexec sleep 30\n")
        with mock.patch.object(tool_cache, "VERSION_TIMEOUT", 0.2):
            found = tool_cache.stale()
        self.assertEqual(len(found), 1, found)
        self.assertIn("did not answer --version", found[0])

    def test_an_old_or_unstamped_capsulectl_is_stale(self):
        self.snapshot()
        self.capsulectl(OLD, OLD)
        self.assertEqual(len(tool_cache.stale()), 3)  # both binaries, and the capsule-cli the core was built with
        (self.tools / "bin" / "capsulectl.built-from").unlink()
        self.assertIn("unstamped", tool_cache.stale()[0])

    def test_a_core_built_with_an_older_capsule_cli_is_stale(self):
        self.snapshot()
        self.capsulectl(NEW, NEW)
        stamp = self.tools / "bin" / "capsulectl.built-from"
        stamp.write_text(f"repo {NEW} {NEW} capsule-cli {OLD}\n")
        found = tool_cache.stale()
        self.assertEqual(len(found), 1, found)
        self.assertIn(f"built with capsule-cli {OLD}", found[0])

    def test_the_installed_capsule_cli_is_judged_unless_overridden(self):
        self.snapshot()
        deps = Path(os.environ["LOOP_DEPS"])
        snap = json.loads(deps.read_text())
        for row in snap["dependencies"]:  # its own commit, so judging it against another row would show
            if row["name"] == "staple-reader":
                row["sha"] = "3" * 40
        deps.write_text(json.dumps(snap))
        cli = self.program(self.tools / "capsule-cli" / "bin" / "capsulectl")
        want = finding.need("staple-reader")[1]
        (cli.parent / "capsule-cli.built-from").write_text(f"repo {want} {want}\n")
        self.assertEqual(tool_cache.stale(), [])
        (cli.parent / "capsule-cli.built-from").write_text(f"repo {OLD} {OLD}\n")
        self.assertIn("steps/capsule-cli.setup.sh", tool_cache.stale()[0])
        os.environ["CAPSULE_CLI"] = str(cli)
        self.assertEqual(tool_cache.stale(), [])

    def test_step_08s_tests_refuse_a_stale_cache_with_one_error(self):
        self.snapshot()
        self.driver(OLD)
        r = subprocess.run([sys.executable, "-B", "-m", "unittest", "tests.test_step08_verify"], cwd=ROOT,
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Ran 1 test", r.stderr)
        self.assertIn("FAILED (errors=1)", r.stderr)
        self.assertIn("stale tools, so no test here is run", r.stderr)
        self.assertIn("steps/02-book.setup.sh", r.stderr)


if __name__ == "__main__":
    unittest.main()
