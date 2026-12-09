"""scripts/repair_first_ask.py (evidence-network/loop#575): days settled without history_card.first-ask.json.
The days are made by the real reporter against the fake console of test_offline_retry (a node whose plugin refuses
history_card/2 as derivation_unsupported, so its day holds the /1 request and the kept refusal), then the settled copy of the
refusal is taken away the way the 2026-11-20..22 days lacked it.
Run: python3 -B -m unittest tests.test_repair_first_ask -v
"""
import contextlib
import datetime as dt
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import check_reports  # noqa: E402
import repair_first_ask as repair  # noqa: E402
import report_layout as layout  # noqa: E402
import test_offline_retry as retry  # noqa: E402

DAYS = ("2026-11-20", "2026-11-21")
FIRST_ASK = "history_card.first-ask.json"
REFUSES = {"checkpoints": "verified", "history_card": "verified_history_card", "history_card_2": "refusal_derivation_unsupported"}


class RepairTest(unittest.TestCase):
    def setUp(self):
        self.h = retry.OfflineRetryTest("run_day")
        self.h.setUp()
        self.addCleanup(self.h.tearDown)
        self.held = Path(tempfile.mkdtemp(prefix="held-"))
        self.addCleanup(shutil.rmtree, self.held, True)
        self.h.setup_nodes({retry.node_id(1): dict(REFUSES), retry.node_id(2): dict(REFUSES)})
        for day in DAYS:
            self.h.run_day(day)
        self.reports = self.h.out
        self.assertEqual(check_reports.check(self.reports)[0], [])

    def settled(self, n, day=DAYS[0]):
        return self.h.node(n, day) / FIRST_ASK

    def kept(self, n, day=DAYS[0]):
        return layout.attempts(self.h.node(n, day))[0] / FIRST_ASK

    def lose_settled(self, n, day=DAYS[0]):
        self.settled(n, day).unlink()

    def run_repair(self, *extra, first=DAYS[0], last=DAYS[1]):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = repair.main(["repair_first_ask.py", str(self.reports), "--from", first, "--to", last,
                                "--held-dir", str(self.held), *extra])
        return code, out.getvalue() + err.getvalue()

    def snapshot(self):
        return {str(p.relative_to(self.reports)): p.read_bytes() for p in sorted(self.reports.rglob("*")) if p.is_file()}

    def test_the_real_run_keeps_the_first_ask_so_losing_it_is_what_the_check_refuses(self):
        self.assertTrue(self.settled(1).is_file() and self.kept(1).is_file())
        self.lose_settled(1)
        self.assertIn("first-ask.json", "\n".join(check_reports.check(self.reports)[0]))

    def test_a_dry_run_changes_nothing_and_says_what_it_would_do(self):
        self.lose_settled(1)
        before, asked = self.snapshot(), list(self.h.console.asked)
        code, out = self.run_repair()
        self.assertEqual(code, 0, out)
        self.assertIn("copy", out)
        self.assertIn("dry run", out)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.h.console.asked, asked)

    def test_a_node_whose_attempt_kept_the_refusal_gets_it_back_byte_for_byte(self):
        self.lose_settled(1)
        self.lose_settled(2, DAYS[1])
        code, out = self.run_repair("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.settled(1).read_bytes(), self.kept(1).read_bytes())
        self.assertEqual(self.settled(2, DAYS[1]).read_bytes(), self.kept(2, DAYS[1]).read_bytes())
        self.assertEqual(check_reports.check(self.reports)[0], [])
        self.assertEqual(list(self.held.iterdir()), [])
        again = self.snapshot()
        self.assertEqual(self.run_repair("--apply")[0], 0)
        self.assertEqual(self.snapshot(), again)

    def test_no_kept_refusal_anywhere_makes_the_whole_day_missed_and_keeps_every_byte(self):
        self.lose_settled(1)
        self.kept(1).unlink()  # node 1 cannot be repaired; node 2 still could be, but the day is one unit
        self.lose_settled(2)
        original = {str(p.relative_to(self.reports / DAYS[0])): p.read_bytes()
                    for p in (self.reports / DAYS[0]).rglob("*") if p.is_file()}
        code, out = self.run_repair("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual([p.name for p in (self.reports / DAYS[0]).iterdir()], ["MISSED"])
        self.assertIn("was not kept", (self.reports / DAYS[0] / "MISSED").read_text())
        held = {str(p.relative_to(self.held / DAYS[0])): p.read_bytes() for p in (self.held / DAYS[0]).rglob("*") if p.is_file()}
        self.assertEqual(held, original)
        self.assertTrue((self.reports / DAYS[1] / "RUN.json").is_file())  # the other day is not touched
        self.assertEqual(check_reports.check(self.reports)[0], [])

    def test_an_interrupted_missed_is_finished_by_the_next_run(self):
        self.lose_settled(1)
        self.kept(1).unlink()
        real_rename = os.rename
        calls = []

        def crash_on_second(src, dst):
            calls.append(src)
            if len(calls) == 2:
                raise OSError("crash between the held rename and the MISSED mark")
            return real_rename(src, dst)

        os.rename = crash_on_second
        try:
            with self.assertRaises(OSError):
                self.run_repair("--apply")
        finally:
            os.rename = real_rename
        self.assertFalse((self.reports / DAYS[0]).exists())  # state b: the day is in the held directory only
        self.assertTrue((self.held / DAYS[0] / "RUN.json").is_file())
        code, out = self.run_repair("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual([p.name for p in (self.reports / DAYS[0]).iterdir()], ["MISSED"])
        # The reason is decided again from the held bytes: it names the node, as an uninterrupted run's would.
        self.assertIn(retry.node_id(1)[:12], (self.reports / DAYS[0] / "MISSED").read_text())
        self.assertEqual(check_reports.check(self.reports)[0], [])

    def test_a_half_written_copy_is_replaced_whole_on_the_rerun(self):
        self.lose_settled(1)
        (self.settled(1).with_name(f".{FIRST_ASK}.tmp")).write_text("{half")
        self.assertEqual(self.run_repair("--apply")[0], 0)
        self.assertEqual(self.settled(1).read_bytes(), self.kept(1).read_bytes())
        self.assertEqual(check_reports.check(self.reports)[0], [])

    def test_an_existing_held_copy_is_never_overwritten(self):
        self.lose_settled(1)
        self.kept(1).unlink()
        (self.held / DAYS[0]).mkdir()
        before = self.snapshot()
        with self.assertRaises(SystemExit):
            self.run_repair("--apply")
        self.assertEqual(self.snapshot(), before)

    def test_a_day_that_is_missed_or_still_under_way_is_left_alone(self):
        (self.reports / DAYS[1] / "RUN.json").unlink()
        code, out = self.run_repair("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("no RUN.json", out)

    def test_days_before_the_rule_began_are_refused(self):
        code, out = self.run_repair(first="2026-11-18", last="2026-11-19")
        self.assertEqual(code, 1)
        self.assertIn("2026-11-20", out)


# The three nodes of the already published day 2026-11-19 (loop-data 8c28a74): its run began at 00:35:50Z, 40 minutes before
# loop#460 merged (01:15:23Z), so it asked history_card/1 only and never had a refused /2 ask to keep (loop#575).
PUBLISHED_1119 = ("16a607c33006dd4243cb2347c4bdbaa5129a590b5257eea62ac5047abcf87864",
                  "2b800a2158c380666493fe83faddccfd882fae61af37639a168c6361704f03ac",
                  "91abddbcdf24bfa5920edb467fa125a4506f8a7bad204880b68f92675f62e2d9")


class BeforeTheRuleTest(unittest.TestCase):
    def setUp(self):
        self.h = retry.OfflineRetryTest("run_day")
        self.h.setUp()
        self.addCleanup(self.h.tearDown)
        self.h.setup_nodes({nid: dict(REFUSES) for nid in PUBLISHED_1119})

    def as_old_reporter_made_it(self, day):
        """The day as a reporter that never asked /2 first left it: a /1 request and no kept refusal anywhere."""
        self.h.run_day(day)
        for nid in PUBLISHED_1119:
            node = self.h.out / day / nid
            (node / FIRST_ASK).unlink()
            for a in layout.attempts(node):
                (a / FIRST_ASK).unlink()

    def test_the_published_day_of_the_three_nodes_passes_the_window_check(self):
        self.as_old_reporter_made_it("2026-11-19")
        self.assertEqual(check_reports.check(self.h.out, through=dt.date(2026, 11, 19))[0], [])

    def test_the_next_day_without_the_refusal_is_still_refused_for_each_of_the_three_nodes(self):
        self.as_old_reporter_made_it("2026-11-20")
        errs = [e for e in check_reports.check(self.h.out, through=dt.date(2026, 11, 20))[0] if "history_card was asked as /1" in e]
        self.assertEqual(len(errs), 3, errs)
        self.assertEqual(sorted(e.split(":")[0].split("/")[1] for e in errs), sorted(PUBLISHED_1119))

    def test_the_repair_leaves_the_published_day_alone_and_refuses_to_start_before_the_rule(self):
        self.as_old_reporter_made_it("2026-11-19")
        before = {str(p): p.read_bytes() for p in sorted(self.h.out.rglob("*")) if p.is_file()}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = repair.main(["repair_first_ask.py", str(self.h.out), "--from", "2026-11-19", "--to", "2026-11-19", "--apply"])
        self.assertEqual(code, 1)
        self.assertIn("2026-11-20", err.getvalue())
        self.assertEqual({str(p): p.read_bytes() for p in sorted(self.h.out.rglob("*")) if p.is_file()}, before)


if __name__ == "__main__":
    unittest.main()
