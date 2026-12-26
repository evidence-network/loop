"""Bounded retries for loop CI's github.com git calls (evidence-network/loop#648).

.github/scripts/git-retry.sh retries a command, .github/scripts/git-shim/git retries only git's network subcommands
through it, and the workflows wire both plus a second actions/checkout. A fake `git` that fails its first network
call stands in for a github.com timeout; the tests need no network.
"""
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RETRY = ROOT / ".github" / "scripts" / "git-retry.sh"
SHIM = ROOT / ".github" / "scripts" / "git-shim"
WORKFLOWS = ROOT / ".github" / "workflows"
CHECKOUT_FILES = ("loop.yml", "drivers.yml", "nodes.yml", "leak-lint.yml", "live-alerts.yml")


def sh(path, text):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.log = self.tmp / "calls.log"
        self.count = self.tmp / "count"

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_HTTP_LOW", "GIT_RETRY"))}
        env.update(GIT_RETRY_SLEEPS="0 0", **extra)
        return env

    def flaky(self, name, fail_first, stdout="ok"):
        """An executable that fails its first `fail_first` runs (after printing partial output), then prints `stdout`."""
        path = self.tmp / name
        sh(path, f'''#!/usr/bin/env bash
{{ printf '%s' "$0"; printf ' [%s]' "$@"; echo; }} >> "{self.log}"
echo "limits ${{GIT_HTTP_LOW_SPEED_LIMIT:-}} ${{GIT_HTTP_LOW_SPEED_TIME:-}}" >> "{self.log}"
n=$(cat "{self.count}" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "{self.count}"
if [ "$n" -le {fail_first} ]; then echo "partial-output-$n"; echo "timeout" >&2; exit $((100 + n)); fi
echo {stdout}
''')
        return path

    def calls(self):
        return [line for line in self.log.read_text().splitlines() if not line.startswith("limits ")]


class GitRetryTest(Base):
    def run_retry(self, cmd, **env):
        return subprocess.run([str(RETRY), *cmd], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env=self.env(**env))

    def test_success_first_try_runs_once(self):
        p = self.run_retry([str(self.flaky("c", 0)), "a b", "c"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self.calls()), 1)

    def test_first_attempt_fails_then_passes(self):
        p = self.run_retry([str(self.flaky("c", 1)), "ls-remote", "url with space"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.calls()[0].split(" ", 1)[1], self.calls()[1].split(" ", 1)[1], "same arguments each attempt")
        self.assertTrue(self.calls()[0].endswith("[ls-remote] [url with space]"), self.calls()[0])
        self.assertIn("attempt 1 of 3 failed", p.stderr)

    def test_always_failing_exits_with_the_last_status_after_three_attempts(self):
        p = self.run_retry([str(self.flaky("c", 99))])
        self.assertEqual(p.returncode, 103, "the last attempt's status")
        self.assertEqual(len(self.calls()), 3)

    def test_low_speed_limit_reaches_the_child(self):
        self.run_retry([str(self.flaky("c", 0))])
        self.assertIn("limits 1000 60", self.log.read_text().splitlines())

    def test_buffered_stdout_drops_the_failed_attempts_output(self):
        p = self.run_retry([str(self.flaky("c", 1))], GIT_RETRY_BUFFER_STDOUT="1")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout, "ok\n")

    def test_buffered_exhausted_retries_write_only_the_last_attempts_output(self):
        p = self.run_retry([str(self.flaky("c", 99))], GIT_RETRY_BUFFER_STDOUT="1")
        self.assertEqual(p.returncode, 103)
        self.assertEqual(p.stdout, "partial-output-3\n")

    def test_unbuffered_stdout_passes_through(self):
        p = self.run_retry([str(self.flaky("c", 1))])
        self.assertEqual(p.stdout, "partial-output-1\nok\n")


class GitShimTest(Base):
    def run_git(self, *args):
        """The shim with a fake real git (failing its first call) later on PATH."""
        real = self.tmp / "real"
        real.mkdir(exist_ok=True)
        fake = self.flaky("fakegit", 1, stdout="'sha\trefs/heads/main'")
        (real / "git").unlink(missing_ok=True)
        (real / "git").symlink_to(fake)
        path = f"{SHIM}:{real}:{os.environ['PATH']}"
        return subprocess.run(["git", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env=self.env(PATH=path))

    def test_ls_remote_is_retried_and_only_the_successful_output_is_printed(self):
        p = self.run_git("ls-remote", "https://example.invalid/r", "refs/heads/main")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, "sha\trefs/heads/main\n")
        self.assertEqual(len(self.calls()), 2)

    def test_fetch_behind_global_options_is_recognised(self):
        p = self.run_git("-C", "some dir", "-c", "advice.detachedHead=false", "fetch", "-q", "--depth", "1", "u", "ref")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self.calls()), 2)
        self.assertTrue(self.calls()[1].endswith("[-C] [some dir] [-c] [advice.detachedHead=false] [fetch] [-q] [--depth] [1] [u] [ref]"), self.calls()[1])

    def test_clone_and_pull_are_retried(self):
        for sub in ("clone", "pull"):
            self.count.unlink(missing_ok=True)
            self.log.unlink(missing_ok=True)
            p = self.run_git(sub, "u")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(len(self.calls()), 2, sub)

    def test_other_subcommands_run_once_and_unretried(self):
        for args in (("rev-parse", "HEAD"), ("-C", "d", "status", "--porcelain"), ("ls-tree", "--name-only", "HEAD", "x")):
            self.count.unlink(missing_ok=True)
            self.log.unlink(missing_ok=True)
            p = self.run_git(*args)
            self.assertEqual(p.returncode, 101, args)
            self.assertEqual(len(self.calls()), 1, args)

    def test_a_permanent_network_failure_still_fails_after_three_attempts(self):
        real = self.tmp / "real"
        real.mkdir()
        (real / "git").symlink_to(self.flaky("fakegit", 99))
        p = subprocess.run(["git", "fetch", "u"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env=self.env(PATH=f"{SHIM}:{real}:{os.environ['PATH']}"))
        self.assertEqual(p.returncode, 103)
        self.assertEqual(len(self.calls()), 3)

    def test_a_path_entry_spelled_with_a_trailing_slash_is_still_skipped(self):
        real = self.tmp / "real"
        real.mkdir()
        (real / "git").symlink_to(self.flaky("fakegit", 0))
        p = subprocess.run(["git", "fetch", "u"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env=self.env(PATH=f"{SHIM}/:{real}:{os.environ['PATH']}"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self.calls()), 1)


class WorkflowWiringTest(unittest.TestCase):
    """The workflows call the retry (a mistyped step would silently leave the failure mode in place)."""

    def steps(self, name):
        """Each step of a workflow file as its raw text (a block starting at `      - `)."""
        text = (WORKFLOWS / name).read_text()
        return re.split(r"(?m)^(?=      - )", text)

    @staticmethod
    def same_part(block):
        """What a checkout step does, without what only makes it a first or a retry attempt (id, continue-on-error, name, comments)."""
        keep = [ln.strip() for ln in block.splitlines()
                if ln.strip() and not ln.strip().startswith(("#", "id:", "continue-on-error:", "- name:", "name:"))]
        keep = [re.sub(r" && steps\.\w+\.outcome == 'failure'$", "", ln) for ln in keep]  # the retry's extra condition
        return [ln[2:] if ln.startswith("- ") else ln for ln in keep if not ln.startswith("if: steps.")]

    def test_resolve_step_runs_through_git_retry(self):
        text = (WORKFLOWS / "loop.yml").read_text()
        self.assertRegex(text, r"\.github/scripts/git-retry\.sh python3 -B scripts/resolve_deps\.py --out")
        self.assertNotRegex(text, r"(?m)^\s+python3 -B scripts/resolve_deps\.py")

    def test_setup_step_puts_the_shim_on_path_inside_the_step_only(self):
        text = (WORKFLOWS / "loop.yml").read_text()
        step = next(s for s in self.steps("loop.yml") if "Build each step's tools" in s)
        self.assertIn('export PATH="$PWD/.github/scripts/git-shim:$PATH"', step)
        self.assertNotIn("GITHUB_PATH", text)

    def test_every_checkout_has_its_retry(self):
        for name in CHECKOUT_FILES:
            blocks = self.steps(name)
            idx = [i for i, b in enumerate(blocks) if "uses: actions/checkout@" in b]
            firsts = [i for i in idx if "continue-on-error: true" in blocks[i]]
            self.assertTrue(firsts, name)
            for i in firsts:
                sid = re.search(r"(?m)^\s+id: (\w+)$", blocks[i]).group(1)
                cond = f"steps.{sid}.outcome == 'failure'"
                self.assertIn("sleep 15", blocks[i + 1], name)
                self.assertIn(cond, blocks[i + 1], name)
                self.assertIn("uses: actions/checkout@", blocks[i + 2], name)
                self.assertIn(cond, blocks[i + 2], name)
                self.assertNotIn("continue-on-error", blocks[i + 2], name)
                self.assertEqual(self.same_part(blocks[i]), self.same_part(blocks[i + 2]), f"{name}: the retry checkout differs from the first")
            # no checkout left without a retry: first attempts and their retries account for every one
            self.assertEqual(len(idx), 2 * len(firsts), name)


if __name__ == "__main__":
    unittest.main()
