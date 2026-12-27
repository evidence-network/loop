"""steps/deps.sh: where a dependency's checkout and version come from (loop#518).

Run: python3 -m unittest discover -s tests -p test_deps_sh.py -v
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402
import test_deps  # noqa: E402

test_deps.ensure()


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                          capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()


def sh(script, **env):
    return subprocess.run(["bash", "-c", f'ROOT="{ROOT}"; . "{ROOT}/steps/deps.sh"; {script}'], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, env={**os.environ, **env})


class FetchDepTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.tmp / "remote" / "o" / "r"
        self.repo.mkdir(parents=True)
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "f").write_text("one\n")
        git(self.repo, "add", "f")
        git(self.repo, "commit", "-q", "-m", "one")
        self.sha = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "tag", "v1.2.3")
        self.base = {"LOOP_DEPS_BASE": str(self.tmp / "remote")}

    def test_a_commit_is_fetched_and_a_clean_checkout_is_reused(self):
        d = self.tmp / "co"
        self.assertEqual(sh(f'fetch_dep o/r {self.sha} "{d}"', **self.base).returncode, 0)
        self.assertEqual(git(d, "rev-parse", "HEAD"), self.sha)
        (d / ".git" / "marker").write_text("inside .git: not part of the tree\n")
        self.assertEqual(sh(f'fetch_dep o/r {self.sha} "{d}"', **self.base).returncode, 0)
        self.assertTrue((d / ".git" / "marker").exists())  # kept: the same commit, nothing changed or added

    def test_a_checkout_with_an_added_build_input_is_made_again(self):
        d = self.tmp / "co"
        sh(f'fetch_dep o/r {self.sha} "{d}"', **self.base)
        (d / "build.rs").write_text("fn main() {}\n")  # untracked, but a build would read it under the recorded commit
        (d / ".cargo").mkdir()
        (d / ".cargo" / "config.toml").write_text("[build]\n")
        self.assertEqual(sh(f'fetch_dep o/r {self.sha} "{d}"', **self.base).returncode, 0)
        self.assertFalse((d / "build.rs").exists())
        self.assertFalse((d / ".cargo").exists())

    def test_two_cold_fetches_of_one_checkout_both_succeed(self):
        d = self.tmp / "shared" / "co"
        procs = [subprocess.Popen(["bash", "-c", f'ROOT="{ROOT}"; . "{ROOT}/steps/deps.sh"; fetch_dep o/r {self.sha} "{d}"'],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  env={**os.environ, **self.base}) for _ in range(4)]
        outs = [p.communicate() for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0, 0, 0], outs)
        self.assertEqual(git(d, "rev-parse", "HEAD"), self.sha)

    def test_a_checkout_with_a_tracked_change_is_made_again_from_the_commit(self):
        d = self.tmp / "co"
        sh(f'fetch_dep o/r {self.sha} "{d}"', **self.base)
        (d / "f").write_text("changed after the fetch\n")
        self.assertEqual(sh(f'fetch_dep o/r {self.sha} "{d}"', **self.base).returncode, 0)
        self.assertEqual((d / "f").read_text(), "one\n")

    def test_a_release_tag_is_fetched_and_a_missing_one_fails_naming_it(self):
        d = self.tmp / "tag"
        self.assertEqual(sh(f'fetch_dep o/r v1.2.3 "{d}"', **self.base).returncode, 0)
        self.assertEqual(git(d, "rev-parse", "HEAD"), self.sha)
        r = sh(f'fetch_dep o/r v9.9.9 "{self.tmp / "none"}"', **self.base)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("v9.9.9", r.stderr)

    def test_dep_version_is_the_tags_own_or_main_plus_twelve_hex(self):
        self.assertEqual(sh("dep_version capsulectl/v0.1.3").stdout.strip(), "v0.1.3")
        self.assertEqual(sh(f"dep_version {self.sha}").stdout.strip(), f"v0.0.0-main.{self.sha[:12]}")
        self.assertEqual(finding.dep_version(self.sha), f"v0.0.0-main.{self.sha[:12]}")
        self.assertEqual(finding.dep_version("capsulectl/v0.1.3"), "v0.1.3")

    def test_a_floating_row_with_no_snapshot_fails_naming_it(self):
        env = {k: v for k, v in os.environ.items() if k != "LOOP_DEPS"}
        r = subprocess.run(["bash", "-c", f'ROOT="{ROOT}"; . "{ROOT}/steps/deps.sh"; dep capsulectl'], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("capsulectl", r.stderr)


class DriverCurrentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.tmp / "loop-step02-book"
        self.bin.write_text("#!/bin/sh\n")

    def stamp(self, **rows):
        (self.tmp / "loop-step02-book.commits").write_text("".join(f"{k.replace('_', '-')} {v}\n" for k, v in rows.items()))

    def test_a_driver_built_at_the_snapshot_commits_is_current(self):
        self.stamp(**{"capsule-evidence-store": finding.need("capsule-evidence-store")[1]}, checkpointed_local_log=finding.need("checkpointed-local-log")[1])
        self.assertTrue(finding.driver_current(self.bin, "capsule-evidence-store", "checkpointed-local-log"))

    def test_a_driver_built_when_only_the_aac_crates_moved_is_not_current(self):
        self.stamp(**{"capsule-evidence-store": finding.need("capsule-evidence-store")[1]}, checkpointed_local_log=finding.need("checkpointed-local-log")[1],
                   aac_rust="e" * 40, evidence_request=finding.need("evidence-request")[1])
        self.assertFalse(finding.driver_current(self.bin, "capsule-evidence-store", "checkpointed-local-log"))

    def test_a_driver_from_another_commit_or_with_no_record_is_not(self):
        self.assertFalse(finding.driver_current(self.bin, "capsule-evidence-store"))  # no .commits
        self.stamp(evidencebook="f" * 40)
        self.assertFalse(finding.driver_current(self.bin, "capsule-evidence-store"))
        self.stamp(**{"capsule-evidence-store": finding.need("capsule-evidence-store")[1]})
        self.assertFalse(finding.driver_current(self.bin, "capsule-evidence-store", "checkpointed-local-log"))  # a row the record lacks


if __name__ == "__main__":
    unittest.main()
