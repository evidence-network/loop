"""scripts/check.sh's exit cleanup: a check that stops early stops the site's background run, everything it started
and removes its temporary directory, keeping the check's own exit status (evidence-network/loop#489)."""
import os
import re
import shutil
import signal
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
        """A check that starts BACKGROUND as a run, then fails with status 3."""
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

    def steps_dead(self, *names):
        for name in names:
            step = int((self.dir / name).read_text())
            deadline = time.monotonic() + 10
            while alive(step) and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertFalse(alive(step), f"{name}: the step outlived the check")

    def runs_script(self, then):
        """A check with two runs started as check.sh starts them, each a step under timeout, then THEN."""
        return f"""set -euo pipefail
tmp=$(mktemp -d "{self.dir}/tmp.XXXXXX")
{block("check-cleanup")}
one() {{ timeout 60 bash -c 'echo $$ > "{self.dir}/pid1"; exec sleep 60' | cat; }}
two() {{ timeout 60 bash -c 'echo $$ > "{self.dir}/pid2"; exec sleep 60'; true; }}
start_run one "$tmp/one.log"
start_run two "$tmp/two.log"
for _ in $(seq 100); do [ -s "{self.dir}/pid1" ] && [ -s "{self.dir}/pid2" ] && break; sleep 0.05; done
{then}
"""

    def test_every_run_is_stopped(self):
        r = subprocess.run(["bash", "-c", self.runs_script("exit 3")], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.steps_dead("pid1", "pid2")

    def test_a_run_that_finishes_during_the_cleanup_is_not_signalled(self):
        # its pid may be another process's by then: here stopping the first run ends the second
        script = f"""set -euo pipefail
tmp=$(mktemp -d "{self.dir}/tmp.XXXXXX")
{block("check-cleanup")}
nap() {{ exec sleep 60; }}
start_run nap "$tmp/one.log"; one=$run_pid
start_run nap "$tmp/two.log"; two=$run_pid
tree() {{ echo "$1" >> "{self.dir}/seen"; kill -KILL "$two"; sleep 0.5; echo "$1"; }}
exit 3
"""
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(len((self.dir / "seen").read_text().split()), 1)

    def test_a_signal_to_the_checks_process_group_leaves_no_step(self):
        # Every way a check is stopped from outside (asg-gate's SIGTERM, Ctrl-C, a closed terminal), while a step of its
        # own runs or while it waits for a background run, once or again during the cleanup (evidence-network/loop#590).
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            for then in ("sleep 60", 'wait "$run_pid"'):
                for again in (False, True):
                    with self.subTest(signal=signum.name, then=then, again=again):
                        self.signalled(signum, then, again)

    def signalled(self, signum, then, again):
        for f in self.dir.glob("[pr]*"):
            f.unlink()
        # AGAIN: the cleanup is held at its start, so the second signal arrives while it runs
        held = f'tree() {{ touch "{self.dir}/cleaning"; sleep 0.5; real_tree "$@"; }}'
        slow = 'eval "$(declare -f tree | sed "1s/tree/real_tree/; s/ tree / real_tree /")"; ' + held if again else ":"
        (self.dir / "cleaning").unlink(missing_ok=True)
        p = subprocess.Popen(["bash", "-c", self.runs_script(f'{slow}\ntouch "{self.dir}/ready"; {then}')],
                             start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)

        def seen(name):
            deadline = time.monotonic() + 30
            while not (self.dir / name).exists() and time.monotonic() < deadline:
                time.sleep(0.05)

        seen("ready")
        time.sleep(0.2)
        os.killpg(p.pid, signum)
        if again:
            seen("cleaning")
            os.killpg(p.pid, signum)
        self.assertEqual(p.wait(timeout=30) % 128, signum % 128)
        self.steps_dead("pid1", "pid2")
        self.assertEqual(list(self.dir.glob("tmp.*")), [])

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
stage1_job() {{ echo stage1-log; exit {stage1}; }}
cross_job() {{ (echo cross-log; exit {cross}) | cat; echo cross-checked; }}
start_run stage1_job "$tmp/stage1.log"
stage1_run=$run_pid
start_run cross_job "$tmp/cross.log"
cross_run=$run_pid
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
            self.assertEqual("cross-checked" in r.stdout, cross == 0)
            self.assertNotIn("reached", r.stdout)

    def test_passing_loop_runs_go_on(self):
        r = self.loop_wait(0, 0)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("reached", r.stdout)

    def test_a_run_that_already_finished_still_lets_the_directory_go(self):
        r, tmp = self.check(f'echo done > "{self.dir}/pid"')
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertFalse(tmp.exists())


class ToolsDirTest(unittest.TestCase):
    """The default tool directory is the checkout's own, so one check's setups never touch another's (loop#500)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.home = self.dir / "home"
        self.shared = self.home / ".cache" / "evidence-network-loop"
        self.shared.mkdir(parents=True)
        (self.shared / "tool").write_text("another checkout's")
        self.a, self.b = self.dir / "a", self.dir / "b"
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run([*git, "init", "-q", str(self.a)], check=True)
        subprocess.run([*git, "-C", str(self.a), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run([*git, "-C", str(self.a), "worktree", "add", "-q", str(self.b)], check=True)

    def setup_then_read(self, checkout, built, **env):
        """check.sh's tool directory block, then a stub setup that builds a tool there and a step that reads it."""
        stub = 'mkdir -p "$LOOP_TOOLS" && printf %s "$1" > "$LOOP_TOOLS/tool"'
        script = f"""set -euo pipefail
{block("check-tools")}
bash -c '{stub}' setup {built}
bash -c 'cat "$LOOP_TOOLS/tool"; echo; echo "$LOOP_TOOLS"'
"""
        e = {k: v for k, v in os.environ.items() if k != "LOOP_TOOLS"}
        r = subprocess.run(["bash", "-c", script], cwd=checkout, capture_output=True, text=True,
                           env=dict(e, HOME=str(self.home), **env))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.split()

    def test_two_checkouts_build_apart_and_leave_the_shared_tools_alone(self):
        (read_a, dir_a), (read_b, dir_b) = self.setup_then_read(self.a, "pin-a"), self.setup_then_read(self.b, "pin-b")
        self.assertEqual((read_a, read_b), ("pin-a", "pin-b"))
        self.assertEqual((Path(dir_a) / "tool").read_text(), "pin-a")  # b's setup did not rebuild a's
        self.assertNotEqual(dir_a, dir_b)
        self.assertEqual((self.shared / "tool").read_text(), "another checkout's")

    def test_a_given_loop_tools_is_used(self):
        given = self.dir / "given"
        self.assertEqual(self.setup_then_read(self.a, "pin-a", LOOP_TOOLS=str(given)), ["pin-a", str(given)])


if __name__ == "__main__":
    unittest.main()
