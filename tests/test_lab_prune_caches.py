"""lab/lab.sh prune-caches: the live run's own caches under LOOP_TOOLS, and nothing else."""
import atexit
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# lab.sh starts and kills tmux sessions. Every tmux call this module makes, its cleanups included, goes to a private
# tmux server, never the one the person (or agent) running the tests works in: drop TMUX and TMUX_PANE, point
# TMUX_TMPDIR at a directory of our own, and stop that server when the run ends (loop#490). tests/test_lab_bringup.py
# checks every module that runs lab/lab.sh holds this block.
if not os.environ.get("LOOP_TEST_TMUX_TMPDIR"):
    # Under /tmp, not $TMPDIR: tmux's socket path must stay under the 104-byte limit of a Unix socket name.
    os.environ["LOOP_TEST_TMUX_TMPDIR"] = tempfile.mkdtemp(prefix="loop-test-tmux-", dir="/tmp")
    atexit.register(lambda d=os.environ["LOOP_TEST_TMUX_TMPDIR"]: (
        shutil.which("tmux") and subprocess.run(["tmux", "kill-server"], capture_output=True,
                                                 env={**os.environ, "TMUX_TMPDIR": d}),
        shutil.rmtree(d, ignore_errors=True)))
os.environ.pop("TMUX", None)
os.environ.pop("TMUX_PANE", None)
os.environ["TMUX_TMPDIR"] = os.environ["LOOP_TEST_TMUX_TMPDIR"]

# `df -Pk PATH`: the free KiB of DF_FREE_KB; a path under DF_OTHER is on a filesystem of its own.
DF = r'''#!/bin/sh
dev=/dev/a mnt=/a
case "$2" in "${DF_OTHER:-none}"*) dev=/dev/b mnt=/b ;; esac
echo "Filesystem 1024-blocks Used Available Capacity Mounted-on"
echo "$dev 100 1 $DF_FREE_KB 1% $mnt"
'''
GO = r'''#!/bin/sh
echo "$* GOMODCACHE=$GOMODCACHE GOCACHE=$GOCACHE GOTOOLCHAIN=$GOTOOLCHAIN pwd=$(pwd)" >> "$GO_LOG"
'''
GIB = 1024 * 1024


@unittest.skipUnless(shutil.which("flock"), "needs flock")
class PruneCaches(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.tools, self.stage, bin_ = self.tmp / "tools", self.tmp / "stage", self.tmp / "bin"
        for d in (self.tools / "deps", self.tools / "go", self.stage, bin_, self.tmp / "home"):
            d.mkdir(parents=True)
        for name, body in (("df", DF), ("go", GO)):
            (bin_ / name).write_text(body)
            (bin_ / name).chmod(0o755)
        self.log = self.tmp / "go.log"
        # Nothing inherited may point at a real cache.
        drop = ("LAB_", "LOOP_", "GOPATH", "GOMODCACHE", "GOCACHE", "GOENV", "GOTOOLCHAIN", "GIT_")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
        self.tools_real = self.tools.resolve()
        self.env.update(HOME=str(self.tmp / "home"), PATH=f"{bin_}:{os.environ['PATH']}", GO_LOG=str(self.log),
                        LOOP_TOOLS=str(self.tools), LAB_STAGE_DIR=str(self.stage), LAB_DIR=str(self.tmp / "lab"), DF_FREE_KB=str(50 * GIB))

    def entry(self, name, days):
        d = self.tools / "deps" / name
        d.mkdir()
        lock = d.with_name(name + ".lock")
        lock.write_text("")
        then = time.time() - days * 86400
        os.utime(lock, (then, then))
        return d, lock

    def run_prune(self, *flags, **env):
        r = subprocess.run(["bash", str(ROOT / "lab" / "lab.sh"), *flags, "prune-caches"], capture_output=True, text=True,
                           env={**self.env, **env}, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def go_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_a_checkout_goes_only_after_three_unused_days_and_its_lock_stays(self):
        old, old_lock = self.entry("old", 4)
        recent, _ = self.entry("recent", 2)
        before = old_lock.stat().st_mtime
        out = self.run_prune()
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertEqual(old_lock.stat().st_mtime, before)  # opened for reading only
        self.assertIn(f"removed {old.resolve().parent / old.name}", out)

    def test_a_locked_checkout_stays(self):
        held, lock = self.entry("held", 9)
        holder = subprocess.Popen(["flock", str(lock), "sh", "-c", "echo held; exec sleep 30"], stdout=subprocess.PIPE, text=True,
                                  start_new_session=True)
        self.addCleanup(holder.wait)
        self.addCleanup(os.killpg, holder.pid, 9)
        self.assertEqual(holder.stdout.readline(), "held\n")
        self.run_prune()
        self.assertTrue(held.exists())

    def test_dry_run_removes_and_cleans_nothing(self):
        old, _ = self.entry("old", 4)
        out = self.run_prune("--dry-run", DF_FREE_KB=str(GIB))
        self.assertTrue(old.exists())
        self.assertIn(f"would remove {self.tools_real / 'deps' / old.name}", out)
        self.assertIn("would clean the Go caches", out)
        self.assertEqual(self.go_calls(), [])

    def test_go_caches_are_cleaned_only_below_the_floor(self):
        self.run_prune(DF_FREE_KB=str(40 * GIB))
        self.assertEqual(self.go_calls(), [])
        self.run_prune(DF_FREE_KB=str(40 * GIB - 1))
        self.assertEqual(self.go_calls(), [f"clean -modcache -cache GOMODCACHE={self.tools_real}/go/mod "
                                           f"GOCACHE={self.tools_real}/go/build GOTOOLCHAIN=local pwd=/"])

    def test_go_caches_on_another_filesystem_than_the_stage_stay(self):
        out = self.run_prune(DF_FREE_KB=str(GIB), DF_OTHER=str(self.tools_real))
        self.assertIn("another filesystem", out)
        self.assertEqual(self.go_calls(), [])

    def test_without_loop_tools_nothing_is_pruned(self):
        old, _ = self.entry("old", 4)
        del self.env["LOOP_TOOLS"]
        out = self.run_prune(DF_FREE_KB=str(GIB))
        self.assertIn("nothing is pruned", out)
        self.assertTrue(old.exists())
        self.assertEqual(self.go_calls(), [])

    def test_nothing_behind_a_symlinked_cache_directory_is_touched(self):
        elsewhere = self.tmp / "elsewhere"
        (elsewhere / "deps" / "foo").mkdir(parents=True)
        (elsewhere / "deps" / "foo.lock").write_text("")
        os.utime(elsewhere / "deps" / "foo.lock", (0, 0))
        (elsewhere / "go").mkdir()
        for name in ("deps", "go"):
            shutil.rmtree(self.tools / name)
            (self.tools / name).symlink_to(elsewhere / name)
        out = self.run_prune(DF_FREE_KB=str(GIB))
        self.assertTrue((elsewhere / "deps" / "foo").is_dir())
        self.assertEqual(self.go_calls(), [])
        self.assertIn("symlink", out)

    def test_a_tools_path_through_a_symlink_and_dotdot_is_resolved_first(self):
        (self.tmp / "deep" / "er").mkdir(parents=True)
        (self.tmp / "link").symlink_to(self.tmp / "deep" / "er")
        (self.tmp / "deep" / "tools" / "go").mkdir(parents=True)  # what `link/../tools` is on disk
        self.run_prune(DF_FREE_KB=str(GIB), LOOP_TOOLS=f"{self.tmp}/link/../tools")
        self.assertIn(f"GOCACHE={self.tmp.resolve()}/deep/tools/go/build ", self.go_calls()[0])

    def test_fetch_dep_reusing_a_checkout_makes_its_lock_new(self):
        repo = self.tmp / "up" / "o" / "r"
        repo.mkdir(parents=True)
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "init", "-q"], check=True, env=self.env)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "one"], check=True, env=self.env)
        sha = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=self.env).stdout.strip()
        dest = self.tools / "deps" / f"o-r-{sha}"
        fetch = ["bash", "-c", '. "$1"; fetch_dep o/r "$2" "$3"', "_", str(ROOT / "steps" / "deps.sh"), sha, str(dest)]
        env = {**self.env, "LOOP_DEPS_BASE": f"file://{self.tmp / 'up'}"}
        subprocess.run(fetch, check=True, env=env)
        lock = dest.with_name(dest.name + ".lock")
        os.utime(lock, (0, 0))
        (dest / ".git" / "kept").write_text("")  # gone if the checkout were fetched again
        subprocess.run(fetch, check=True, env=env)
        self.assertTrue((dest / ".git" / "kept").exists())
        self.assertGreater(lock.stat().st_mtime, time.time() - 3600)
        self.run_prune()
        self.assertTrue(dest.exists())


if __name__ == "__main__":
    unittest.main()
