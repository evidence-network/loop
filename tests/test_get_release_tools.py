"""scripts/get_release_tools.py: the latest published release, digest-checked, for people outside ASG.

Run: python3 -m unittest discover -s tests -p test_get_release_tools.py -v
"""
import fcntl
import hashlib
import json
import os
import stat
import sys
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import get_release_tools as grt  # noqa: E402

SUFFIX = "linux-amd64"

HOLDER = ("import fcntl, os, sys\n"
          "fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT, 0o644)\n"
          "fcntl.flock(fd, fcntl.LOCK_EX)\n"
          "print('held', flush=True)\n"
          "sys.stdin.read()\n")  # releases when the test closes stdin, or when it dies (flock goes with the process)


def sha(b):
    return hashlib.sha256(b).hexdigest()


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = {}

    def release(self, tag, version, draft=False, pre=False, bad_sum=False, drop=None):
        core, plug = f"core {version}".encode(), f"book {version}".encode()
        names = {f"capsulectl-{version}-{SUFFIX}": core, f"capsulectl-book-{version}-{SUFFIX}": plug}
        sums = "".join(f"{('0' * 64) if bad_sum else sha(b)}  {n}\n" for n, b in names.items())
        self.files[f"{tag}/SHA256SUMS"] = sums.encode()
        for n, b in names.items():
            self.files[f"{tag}/{n}"] = b
        assets = [{"name": n, "browser_download_url": f"{tag}/{n}"} for n in (*names, "SHA256SUMS") if n != drop]
        return {"tag_name": tag, "draft": draft, "prerelease": pre, "assets": assets}

    def run_install(self, releases, suffix=SUFFIX):
        def fetch(url, timeout=60):
            if url == "api":
                return json.dumps(releases).encode()
            return self.files[url]
        return grt.install(self.tmp / "dest", fetch=fetch, api="api", suffix=suffix)

    def test_the_newest_published_capsulectl_release_is_installed_not_a_pinned_one(self):
        rels = [self.release("capsulectl/v0.1.4", "v0.1.4"), self.release("capsulectl/v0.1.3", "v0.1.3")]
        tag, paths = self.run_install(rels)
        self.assertEqual(tag, "capsulectl/v0.1.4")
        self.assertEqual(paths["capsulectl"].read_bytes(), b"core v0.1.4")
        self.assertEqual(paths["capsulectl-book"].read_bytes(), b"book v0.1.4")
        for p in paths.values():
            self.assertEqual(p.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH), 0)
            self.assertTrue(os.access(p, os.X_OK))

    def test_a_source_builds_stamp_is_removed_and_the_default_is_where_join_sh_looks(self):
        dest = self.tmp / "dest"
        dest.mkdir()
        (dest / "capsulectl.built-from").write_text("repo ref commit capsule-cli sha\n")
        self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3")])
        self.assertFalse((dest / "capsulectl.built-from").exists())
        join = (ROOT / "join.sh").read_text()
        self.assertIn('tools="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/bin"', join)
        old = os.environ.pop("LOOP_TOOLS", None)
        try:
            self.assertEqual(grt.default_dest(), Path.home() / ".cache" / "evidence-network-loop" / "bin")
            os.environ["LOOP_TOOLS"] = str(self.tmp / "tools")
            self.assertEqual(grt.default_dest(), self.tmp / "tools" / "bin")
        finally:
            os.environ.pop("LOOP_TOOLS", None)
            if old is not None:
                os.environ["LOOP_TOOLS"] = old

    STAMPS = ("capsulectl.built-from", "capsulectl.viewer-built")

    def stamp(self):
        dest = self.tmp / "dest"
        dest.mkdir(exist_ok=True)
        for name in self.STAMPS:
            (dest / name).write_text("a source build's stamp\n")
        return dest

    def left(self, dest):
        return [name for name in self.STAMPS if (dest / name).exists()]

    def test_both_source_build_stamps_are_removed(self):
        dest = self.stamp()
        self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3")])
        self.assertEqual(self.left(dest), [])

    def test_a_write_that_fails_before_any_replace_keeps_the_stamps_and_leaves_no_temporary_file(self):
        dest = self.stamp()
        with mock.patch.object(grt.os, "chmod", side_effect=[None, OSError("disk full")]), self.assertRaises(OSError):
            self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3")])
        self.assertEqual(sorted(p.name for p in dest.iterdir()), sorted(self.STAMPS))

    def test_a_replace_that_fails_partway_leaves_no_stamp(self):
        dest = self.stamp()
        real, done = os.replace, []

        def second_fails(src, dst):
            if done:
                raise OSError("disk full")
            done.append(dst)
            real(src, dst)

        with mock.patch.object(grt.os, "replace", second_fails), self.assertRaises(OSError):
            self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3")])
        self.assertEqual(self.left(dest), [])

    def test_a_stamp_written_during_the_replaces_is_removed(self):
        dest = self.tmp / "dest"
        real = os.replace

        def build_stamps_meanwhile(src, dst):
            self.stamp()
            real(src, dst)

        with mock.patch.object(grt.os, "replace", build_stamps_meanwhile):
            self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3")])
        self.assertEqual(self.left(dest), [])

    def test_a_digest_failure_keeps_the_stamps_with_the_binaries_they_name(self):
        dest = self.stamp()
        with self.assertRaises(ValueError):
            self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3", bad_sum=True)])
        self.assertEqual(self.left(dest), list(self.STAMPS))

    def hold(self, lock_path):
        """A source build in progress: another process holding the lock steps/12-join.setup.sh holds, named here independently of the code under test."""
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(lock_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.stdin.close)
        self.addCleanup(holder.stdout.close)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        return holder

    def assert_install_waits_for(self, lock_path, dest_arg):
        """An install started while a build holds the lock replaces nothing and removes no stamp until the build lets go."""
        dest = self.stamp()
        for name in ("capsulectl", "capsulectl-book"):
            (dest / name).write_text("built from source\n")
        holder = self.hold(lock_path)
        done = []
        rels = [self.release("capsulectl/v0.1.3", "v0.1.3")]

        def fetch(url, timeout=60):
            return json.dumps(rels).encode() if url == "api" else self.files[url]

        reached, real_flock = threading.Event(), fcntl.flock

        def flock_seen(fd, op):
            reached.set()  # the install is at the lock: what follows is its wait, not a slow start
            return real_flock(fd, op)

        with mock.patch.object(grt.fcntl, "flock", flock_seen):
            t = threading.Thread(target=lambda: done.append(grt.install(dest_arg, fetch=fetch, api="api", suffix=SUFFIX)))
            t.start()
            self.assertTrue(reached.wait(30), "the install never asked for the lock")
            time.sleep(0.5)
        self.assertTrue(t.is_alive(), "the install did not wait for the build's lock")
        self.assertEqual((dest / "capsulectl").read_text(), "built from source\n")
        self.assertEqual(self.left(dest), list(self.STAMPS))
        holder.stdin.close()
        t.join(30)
        self.assertFalse(t.is_alive())
        self.assertEqual((dest / "capsulectl").read_bytes(), b"core v0.1.3")
        self.assertEqual(self.left(dest), [])

    def test_an_install_waits_for_a_source_build_holding_the_setup_lock(self):
        self.assert_install_waits_for(self.tmp / "dest.setup.lock", self.tmp / "dest")

    def test_a_symlinked_dest_shares_the_lock_of_the_directory_it_names(self):
        (self.tmp / "dest").mkdir()
        (self.tmp / "link").symlink_to(self.tmp / "dest")
        self.assert_install_waits_for(self.tmp / "dest.setup.lock", self.tmp / "link")

    def test_a_lock_that_cannot_be_opened_installs_nothing_and_names_the_path(self):
        dest = self.stamp()
        lock = self.tmp / "dest.setup.lock"
        lock.mkdir()  # not openable as a file
        with self.assertRaises(ValueError) as cm:
            self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3")])
        self.assertIn(str(lock), str(cm.exception))
        self.assertEqual(self.left(dest), list(self.STAMPS))

    def test_the_lock_is_the_one_step_12_takes(self):
        setup = (ROOT / "steps" / "12-join.setup.sh").read_text()
        self.assertIn('exec 8>"$bin_real.setup.lock"', setup)
        self.assertEqual(grt.setup_lock_path(self.tmp / "bin"), Path(os.path.realpath(self.tmp)) / "bin.setup.lock")

    def test_the_highest_version_wins_whatever_the_lists_order(self):
        # a backport (v0.1.4) published after v0.2.0 is listed first by GitHub, and must not win
        rels = [self.release("capsulectl/v0.1.4", "v0.1.4"), self.release("capsulectl/v0.2.0", "v0.2.0"),
                self.release("capsulectl/v0.1.10", "v0.1.10"), self.release("capsulectl/v0.1.9", "v0.1.9")]
        self.assertEqual(self.run_install(rels)[0], "capsulectl/v0.2.0")
        self.assertEqual(self.run_install(rels[:1] + rels[2:])[0], "capsulectl/v0.1.10")  # 10 > 9 as numbers, not as text

    def test_drafts_prereleases_and_other_series_are_skipped(self):
        rels = [self.release("capsulectl/v0.2.0", "v0.2.0", draft=True), self.release("capsulectl/v0.1.5", "v0.1.5", pre=True),
                {"tag_name": "crates/evidencebook-v0.0.30", "draft": False, "prerelease": False, "assets": []},
                {"tag_name": "capsulectl/v0.1.0-rc53", "draft": False, "prerelease": False, "assets": []},
                self.release("capsulectl/v0.1.3", "v0.1.3")]
        self.assertEqual(self.run_install(rels)[0], "capsulectl/v0.1.3")

    def test_a_binary_whose_digest_is_not_in_sha256sums_installs_nothing(self):
        with self.assertRaises(ValueError) as cm:
            self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3", bad_sum=True)])
        self.assertIn("nothing installed", str(cm.exception))
        self.assertFalse((self.tmp / "dest" / "capsulectl").exists())

    def test_a_release_without_the_platforms_binary_or_with_no_release_says_so(self):
        with self.assertRaises(ValueError) as cm:
            self.run_install([self.release("capsulectl/v0.1.3", "v0.1.3", drop=f"capsulectl-book-v0.1.3-{SUFFIX}")])
        self.assertIn("build from source", str(cm.exception))
        with self.assertRaises(ValueError) as cm:
            self.run_install([])
        self.assertIn("no published", str(cm.exception))
        with self.assertRaises(ValueError) as cm:  # a platform with no released binary names the source build
            self.run_install(
                [self.release("capsulectl/v0.1.3", "v0.1.3")], suffix="plan9-mips")
        self.assertIn("build from source", str(cm.exception))

    def test_an_unreachable_release_list_stops_with_a_message(self):
        def fetch(url, timeout=60):
            raise OSError("network down")
        with self.assertRaises(ValueError) as cm:
            grt.install(self.tmp / "dest", fetch=fetch, api="api", suffix=SUFFIX)
        self.assertIn("cannot read the release list", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
