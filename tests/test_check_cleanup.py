"""scripts/check.sh's exit cleanup: a check that stops early stops the site's background run, everything it started
and removes its temporary directory, keeping the check's own exit status (evidence-network/loop#489)."""
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "scripts" / "check.sh"


def block(name):
    text = CHECK.read_text()
    m = re.search(rf"\({name}: begin\)\n(.*?)\n# \({name}: end\)", text, re.S)
    assert m, f"scripts/check.sh has no {name} block"
    return m.group(1)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


@unittest.skipUnless(shutil.which("timeout") and shutil.which("pgrep"), "needs GNU timeout and pgrep, as check.sh does")
class CleanupTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def check(self, background, extra=""):
        """A check that starts BACKGROUND as the site run, then fails with status 3."""
        script = f"""set -euo pipefail
tmp=$(mktemp -d "{self.dir}/tmp.XXXXXX")
echo "$tmp" > "{self.dir}/tmpdir"
{block("check-cleanup")}
( {background} ) < /dev/null > /dev/null 2>&1 &
site_run=$!
{extra}
for _ in $(seq 100); do [ -s "{self.dir}/pid" ] && break; sleep 0.05; done
sleep 0.3
exit 3
"""
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        return r, Path((self.dir / "tmpdir").read_text().strip())

    def test_a_step_under_timeout_is_stopped_with_the_run(self):
        # loop.sh runs a step as `timeout N step`; GNU timeout gives the step a process group of its own.
        r, tmp = self.check(f'timeout 60 bash -c \'echo $$ > "{self.dir}/pid"; exec sleep 60\'')
        self.assertEqual(r.returncode, 3, r.stderr)
        step = int((self.dir / "pid").read_text())
        deadline = time.monotonic() + 10
        while alive(step) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(alive(step), "the step outlived the check")
        self.assertFalse(tmp.exists())

    def test_the_loop_runs_are_stopped_with_the_site_run(self):
        script = f"""set -euo pipefail
tmp=$(mktemp -d "{self.dir}/tmp.XXXXXX")
{block("check-cleanup")}
( timeout 60 bash -c 'echo $$ > "{self.dir}/pid1"; exec sleep 60' ) < /dev/null > /dev/null 2>&1 &
a=$!
( timeout 60 bash -c 'echo $$ > "{self.dir}/pid2"; exec sleep 60'; true ) < /dev/null > /dev/null 2>&1 &
loop_runs="$a $!"
for _ in $(seq 100); do [ -s "{self.dir}/pid1" ] && [ -s "{self.dir}/pid2" ] && break; sleep 0.05; done
exit 3
"""
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 3, r.stderr)
        for name in ("pid1", "pid2"):
            step = int((self.dir / name).read_text())
            deadline = time.monotonic() + 10
            while alive(step) and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertFalse(alive(step), f"{name}: the step outlived the check")

    def test_a_pid_that_is_not_a_running_job_is_left_alone(self):
        # a finished run's pid can be reused by an unrelated process
        other = subprocess.Popen(["sleep", "60"], stdin=subprocess.DEVNULL)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        r, _ = self.check(f'echo done > "{self.dir}/pid"', extra=f"loop_runs={other.pid}")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertTrue(alive(other.pid), "the check signalled a process it did not start")

    def test_the_loop_runs_temporary_directory_goes_too(self):
        kept = self.dir / "loop-tmp"
        kept.mkdir()
        r, tmp = self.check(f'echo done > "{self.dir}/pid"', extra=f'loop_tmp="{kept}"')
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertFalse(kept.exists())
        self.assertFalse(tmp.exists())

    def loop_wait(self, stage1, cross):
        script = f"""set -euo pipefail
tmp=$(mktemp -d "{self.dir}/tmp.XXXXXX")
{block("check-cleanup")}
( echo stage1-log; exit {stage1} ) > "$tmp/stage1.log" 2>&1 &
stage1_run=$!
( echo cross-log; exit {cross} ) > "$tmp/cross.log" 2>&1 &
cross_run=$!
{block("loop-wait")}
echo reached
"""
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)

    def test_a_failed_loop_run_fails_the_check_after_both_logs(self):
        for stage1, cross, named in ((1, 0, "stage 1"), (0, 1, "cross"), (1, 1, "stage 1 cross")):
            r = self.loop_wait(stage1, cross)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn(named, r.stderr)
            self.assertIn("stage1-log", r.stdout)
            self.assertIn("cross-log", r.stdout)
            self.assertNotIn("reached", r.stdout)

    def test_passing_loop_runs_go_on(self):
        r = self.loop_wait(0, 0)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("reached", r.stdout)

    def test_a_run_that_already_finished_still_lets_the_directory_go(self):
        r, tmp = self.check(f'echo done > "{self.dir}/pid"')
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertFalse(tmp.exists())


if __name__ == "__main__":
    unittest.main()
