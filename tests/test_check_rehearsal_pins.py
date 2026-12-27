"""Tests for scripts/check_rehearsal_pins.py: a stale rehearsal pin is caught (loop#523).

Run: python3 -m unittest tests.test_check_rehearsal_pins -v
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_rehearsal_pins  # noqa: E402

REPO = "action-state-group/actionstate"
LOCK = f"# c\ncapsulectl {REPO} capsulectl/v0.1.3\nother x/y {'a' * 40}\n"


class PinsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "versions.lock").write_text(LOCK)

    def finding(self, step, body):
        d = self.tmp / "population/rehearsal/s/run" / step
        d.mkdir(parents=True, exist_ok=True)
        (d / "finding.json").write_text(body if isinstance(body, str) else json.dumps(body))

    def pins(self, ref="capsulectl/v0.1.3", repo=REPO):
        return {"pinned": {"capsulectl": {"repository": repo, "ref": ref}, "unlocked": {"repository": "z/z", "ref": "1"}}}

    def test_matching_and_unlocked_names_pass(self):
        self.finding("08-verify", self.pins())
        self.finding("09-dispute", {"pinned": {}})
        self.finding("06-settle", {"result": "PASS"})
        self.assertEqual(check_rehearsal_pins.check(self.tmp), [])

    def test_stale_ref_names_the_file(self):
        self.finding("07-ask", self.pins("capsulectl/v0.1.2"))
        self.finding("08-verify", self.pins())
        errs = check_rehearsal_pins.check(self.tmp)
        self.assertEqual(len(errs), 1)
        self.assertIn("population/rehearsal/s/run/07-ask/finding.json", errs[0])
        self.assertIn("capsulectl/v0.1.2", errs[0])

    def test_a_floating_lock_row_accepts_any_commit_or_release_of_its_repository(self):
        (self.tmp / "versions.lock").write_text(f"# c\ncapsulectl {REPO} main\n")
        for ref in ("capsulectl/v0.1.1", "a" * 40):
            self.finding("08-verify", self.pins(ref))
            self.assertEqual(check_rehearsal_pins.check(self.tmp), [], ref)
        for ref in ("main", "lab/asg-*", "a" * 12, ""):
            self.finding("08-verify", self.pins(ref))
            self.assertEqual(len(check_rehearsal_pins.check(self.tmp)), 1, ref)
        self.finding("08-verify", self.pins("capsulectl/v0.1.3", repo="other/repo"))
        self.assertEqual(len(check_rehearsal_pins.check(self.tmp)), 1)

    def test_the_name_a_renamed_repository_had_passes(self):
        self.finding("08-verify", self.pins(repo="action-state-group/evidencebook"))
        self.assertEqual(check_rehearsal_pins.check(self.tmp), [])

    def test_stale_repository(self):
        self.finding("08-verify", self.pins(repo="other/repo"))
        self.assertEqual(len(check_rehearsal_pins.check(self.tmp)), 1)

    def test_unreadable_finding(self):
        self.finding("08-verify", "{not json")
        self.assertIn("unreadable", check_rehearsal_pins.check(self.tmp)[0])

    def test_malformed_pinned_is_an_error_not_a_pass(self):
        self.finding("07-ask", {"pinned": ["capsulectl"]})
        self.finding("08-verify", {"pinned": {"capsulectl": "capsulectl/v0.1.3"}})
        self.finding("09-dispute", [1])
        errs = check_rehearsal_pins.check(self.tmp)
        self.assertEqual(len(errs), 3)
        self.assertTrue(all("finding.json" in e for e in errs))

    def run_cli(self):
        return subprocess.run([sys.executable, "-B", str(ROOT / "scripts/check_rehearsal_pins.py"), "--root", str(self.tmp)],
                              capture_output=True, text=True)

    def test_cli_exit_codes(self):
        self.finding("08-verify", self.pins())
        self.assertEqual(self.run_cli().returncode, 0)
        self.finding("08-verify", self.pins("capsulectl/v0.1.2"))
        r = self.run_cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("08-verify/finding.json", r.stderr)

    def test_committed_fixture_matches_the_lock(self):
        self.assertEqual(check_rehearsal_pins.check(ROOT), [])


if __name__ == "__main__":
    unittest.main()
