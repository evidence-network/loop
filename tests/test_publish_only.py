"""scripts/run_daily.sh --publish-only FROM TO (evidence-network/loop#575): publish days already on the reporter node's
loop-data checkout, asking no node, after repairing days settled without their kept first ask.
The days are written by the real reporter (the fake console of test_offline_retry), copied untracked into a scratch loop-data
checkout the way the 2026-11-20..22 days sit on the node, and the real check_reports.py, repair_first_ask.py and run_daily.sh
run against a local bare remote. The stand-in daily_report.py records any call: a publish-only run must never make one.
Run: python3 -B -m unittest tests.test_publish_only -v
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import check_reports  # noqa: E402
import report_layout as layout  # noqa: E402
import test_offline_retry as retry  # noqa: E402

DAYS = ("2026-11-20", "2026-11-21", "2026-11-22")
FIRST_ASK = "history_card.first-ask.json"
REFUSES = {"checkpoints": "verified", "history_card": "verified_history_card", "history_card_2": "refusal_derivation_unsupported"}
CALLED = "#!/usr/bin/env python3\nimport sys\nopen(sys.argv[0] + '.called', 'w').write(' '.join(sys.argv))\nsys.exit(1)\n"
FAILS = "import sys\nprint('reports/daily/x: email', file=sys.stderr)\nsys.exit(1)\n"
SCRIPTS = ("run_daily.sh", "loop_data.sh", "check_reports.py", "report_layout.py", "check_versions_lock.py", "repair_first_ask.py")


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class PublishOnlyTest(unittest.TestCase):
    def setUp(self):
        # The days, made by the real reporter.
        self.h = retry.OfflineRetryTest("run_day")
        self.h.setUp()
        self.addCleanup(self.h.tearDown)
        self.h.setup_nodes({retry.node_id(1): dict(REFUSES), retry.node_id(2): dict(REFUSES)})
        for day in DAYS:
            self.h.run_day(day)
        self.asked_before = list(self.h.console.asked)  # the days' own asks
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.held = base / "held"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CAPSULES_PEER_KEYS"))}
        self.env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@example.com", LOOP_HELD_DIR=str(self.held), HOME=str(base))
        loop_remote = base / "loop.git"
        self.git("init", "-q", "--bare", "-b", "main", str(loop_remote), cwd=base)
        self.loop = base / "loop"
        self.git("clone", "-q", str(loop_remote), str(self.loop), cwd=base)
        self.git("checkout", "-q", "-b", "main", cwd=self.loop)
        (self.loop / "scripts").mkdir()
        for name in SCRIPTS:
            shutil.copy(ROOT / "scripts" / name, self.loop / "scripts" / name)
        for name in ("daily_report.py", "resolve_deps.py"):  # a publish-only run must call neither
            (self.loop / "scripts" / name).write_text(CALLED)
        self.publish(self.loop, "base")
        self.remote = base / "loop-data.git"
        self.git("init", "-q", "--bare", "-b", "main", str(self.remote), cwd=base)
        self.clone = base / "loop-data"
        self.git("clone", "-q", str(self.remote), str(self.clone), cwd=base)
        self.git("checkout", "-q", "-b", "main")
        self.daily = self.clone / "reports" / "daily"
        self.daily.mkdir(parents=True)
        (self.daily / ".gitkeep").write_text("")
        self.publish(self.clone, "base")
        self.env["LOOP_DATA_DIR"] = str(self.clone)
        for day in DAYS:  # untracked, as on the node
            shutil.copytree(self.h.out / day, self.daily / day)
        self.base_head = self.git("rev-parse", "HEAD").strip()

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.clone, env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def publish(self, repo, msg):
        self.git("add", "-A", cwd=repo)
        self.git("commit", "-q", "-m", msg, cwd=repo)
        self.git("push", "-q", "-u", "origin", "HEAD:main", cwd=repo)

    def run_only(self, first=DAYS[0], last=DAYS[1]):
        return subprocess.run(["bash", "scripts/run_daily.sh", "--publish-only", first, last], cwd=self.loop, env=self.env,
                              capture_output=True, text=True)

    def remote_head(self):
        return self.git("ls-remote", str(self.remote), "main").split()[0]

    def remote_files(self):
        return set(self.git("ls-tree", "-r", "--name-only", self.remote_head(), cwd=self.remote).split())

    def no_node_asked(self):
        self.assertEqual(self.h.console.asked, self.asked_before)
        for name in ("daily_report.py", "resolve_deps.py"):
            self.assertFalse((self.loop / "scripts" / f"{name}.called").exists(), name)

    def unchanged(self):
        self.assertEqual(self.remote_head(), self.base_head)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.base_head)

    def lose_first_ask(self, day, keep_original=True):
        node = self.daily / day / retry.node_id(1)
        (node / FIRST_ASK).unlink()
        if not keep_original:
            (layout.attempts(node)[0] / FIRST_ASK).unlink()

    def test_the_window_is_published_and_no_node_is_asked(self):
        result = self.run_only()
        self.assertEqual(result.returncode, 0, result.stderr)
        files = self.remote_files()
        for day in DAYS[:2]:
            self.assertIn(f"reports/daily/{day}/RUN.json", files)
        self.assertFalse(any(DAYS[2] in f for f in files))  # outside the window: stays where it is
        self.assertIn("report: daily backfill 2026-11-20..2026-11-21", self.git("log", "-1", "--format=%s"))
        self.assertEqual(check_reports.check(self.daily)[0], [])
        self.no_node_asked()

    def test_a_second_run_changes_nothing(self):
        self.assertEqual(self.run_only().returncode, 0)
        head = self.remote_head()
        again = self.run_only()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.remote_head(), head)

    def test_a_day_that_lost_its_kept_first_ask_is_repaired_from_its_attempt_and_published(self):
        self.lose_first_ask(DAYS[0])
        result = self.run_only()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"reports/daily/{DAYS[0]}/{retry.node_id(1)}/{FIRST_ASK}", self.remote_files())
        self.no_node_asked()

    def test_a_day_with_no_kept_refusal_anywhere_is_published_as_missed_and_its_bytes_are_held(self):
        self.lose_first_ask(DAYS[0], keep_original=False)
        result = self.run_only()
        self.assertEqual(result.returncode, 0, result.stderr)
        files = self.remote_files()
        self.assertIn(f"reports/daily/{DAYS[0]}/MISSED", files)
        self.assertNotIn(f"reports/daily/{DAYS[0]}/RUN.json", files)
        self.assertTrue((self.held / DAYS[0] / "RUN.json").is_file())

    def test_a_day_missing_from_the_window_refuses_and_pushes_nothing(self):
        shutil.rmtree(self.daily / DAYS[1])
        result = self.run_only()
        self.assertEqual(result.returncode, 1)
        self.unchanged()

    def test_a_tracked_change_refuses_before_anything_is_pulled_or_repaired(self):
        (self.daily / ".gitkeep").write_text("changed")
        self.lose_first_ask(DAYS[0])
        result = self.run_only()
        self.assertEqual(result.returncode, 1)
        self.assertIn("tracked files are modified", result.stderr)
        self.unchanged()
        self.assertFalse((self.daily / DAYS[0] / retry.node_id(1) / FIRST_ASK).exists())  # the repair did not run

    def test_an_unpushed_commit_outside_the_window_is_never_pushed(self):
        (self.clone / "elsewhere.txt").write_text("x")
        self.publish_local("elsewhere")
        local = self.git("rev-parse", "HEAD").strip()
        result = self.run_only()
        self.assertEqual(result.returncode, 1)
        self.assertIn("outside", result.stderr)
        self.assertEqual(self.remote_head(), self.base_head)
        self.assertNotEqual(local, self.base_head)

    def publish_local(self, msg):
        self.git("add", "-A", "--", "elsewhere.txt")
        self.git("commit", "-q", "-m", msg)

    def test_a_commit_made_but_not_pushed_goes_out_on_the_next_run(self):
        for day in DAYS[:2]:
            self.git("add", f"reports/daily/{day}")
        self.git("commit", "-q", "-m", "report: daily backfill 2026-11-20..2026-11-21")
        self.assertEqual(self.remote_head(), self.base_head)
        result = self.run_only()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"reports/daily/{DAYS[0]}/RUN.json", self.remote_files())

    def test_a_personal_data_hit_commits_nothing_and_leaves_the_days_in_place(self):
        (self.loop / "scripts" / "check_personal_data.py").write_text(FAILS)
        before = sorted(str(p.relative_to(self.daily)) for p in self.daily.rglob("*"))
        result = self.run_only()
        self.assertEqual(result.returncode, 3, result.stderr)
        self.unchanged()
        self.assertEqual(sorted(str(p.relative_to(self.daily)) for p in self.daily.rglob("*")), before)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")

    def test_a_remote_that_moved_meanwhile_is_rebased_onto(self):
        other = Path(self.tmp.name) / "other"
        self.git("clone", "-q", str(self.remote), str(other), cwd=self.tmp.name)
        (other / "note.txt").write_text("n")
        self.git("add", "note.txt", cwd=other)
        self.git("commit", "-q", "-m", "other", cwd=other)
        self.git("push", "-q", "origin", "HEAD:main", cwd=other)
        result = self.run_only()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("note.txt", self.remote_files())
        self.assertIn(f"reports/daily/{DAYS[0]}/RUN.json", self.remote_files())

    def test_a_stray_file_beside_an_already_published_day_fails_the_check_and_nothing_is_pushed(self):
        # The remote already holds 2026-11-20 (another run published it); this node still has a residual copy with an extra file.
        # (The day is in git, so it is neither repaired nor re-added; the extra file is what the check refuses.)
        other = Path(self.tmp.name) / "other"
        self.git("clone", "-q", str(self.remote), str(other), cwd=self.tmp.name)
        (other / "reports" / "daily").mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.h.out / DAYS[0], other / "reports" / "daily" / DAYS[0])
        self.git("add", "reports", cwd=other)
        self.git("commit", "-q", "-m", "published elsewhere", cwd=other)
        self.git("push", "-q", "origin", "HEAD:main", cwd=other)
        shutil.rmtree(self.daily / DAYS[0])
        shutil.copytree(self.h.out / DAYS[0], self.daily / DAYS[0])
        (self.daily / DAYS[0] / "stray.txt").write_text("not a report")
        result = self.run_only()
        self.assertEqual(result.returncode, 1, result.stdout)  # the stray file makes the day fail the check: nothing is published
        self.assertNotIn(f"reports/daily/{DAYS[0]}/stray.txt", self.remote_files())

    def test_a_bad_window_is_refused(self):
        self.assertEqual(self.run_only(DAYS[1], DAYS[0]).returncode, 1)
        self.assertEqual(self.run_only("yesterday", DAYS[0]).returncode, 1)
        self.unchanged()


if __name__ == "__main__":
    unittest.main()
