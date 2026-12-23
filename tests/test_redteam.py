"""redteam/run.py: what a strategy file may declare, how a verdict is scored, and that each recorded result
reproduces. The runs need step 02's driver: without it they SKIP, saying so; with LOOP_REQUIRE_TOOLS=1 a missing
driver is an error."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REDTEAM = ROOT / "redteam"
ENTRY = REDTEAM / "strategies" / "substituted-checkpoint.json"

_spec = importlib.util.spec_from_file_location("redteam_run", REDTEAM / "run.py")
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)

NO_DRIVER = "SKIPPED LOUDLY: step 02's driver is not installed; run steps/02-book.setup.sh"
DRIVER = run.step02().driver()
if DRIVER is None:
    if os.environ.get("LOOP_REQUIRE_TOOLS") == "1":
        raise RuntimeError(f"LOOP_REQUIRE_TOOLS=1: {NO_DRIVER}")
    print(f"\ntest_redteam: {NO_DRIVER}", file=sys.stderr)


class StrategyFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.entry = json.loads(ENTRY.read_text())

    def refused(self, why, **changed):
        p = Path(self.tmp.name) / ENTRY.name
        p.write_text(json.dumps({**self.entry, **changed}))
        with self.assertRaisesRegex(run.Broken, why):
            run.load(p)

    def test_the_entry_loads_with_its_stake_from_the_mock_ledger(self):
        _, stake = run.load(ENTRY)
        self.assertEqual((stake["amount_atomic"], stake["fee_atomic"]), (4200, 10))

    def test_what_is_not_declared_as_documented_is_refused(self):
        move = self.entry["move"]
        self.refused("members must be exactly", extra=1)
        self.refused("format", format=2)
        self.refused("format", format=True)
        self.refused("title and description", title=" ")
        self.refused("title and description", description=None)
        self.refused("name", name="other")
        self.refused("population", population="live")
        self.refused("move.kind", move={**move, "kind": "pay"})
        self.refused("move members", move={**move, "altered_claim": ""})
        self.refused("nothing is altered", move={**move, "altered_claim": move["claim"]})
        self.refused("not a node", attacker="carol")
        self.refused("not on the mock rail", settlement_id="00" * 32)
        # The first settlement of alice to herself: bob is no party to it.
        ledger = (ROOT / "population" / "rehearsal" / "rail" / "ledger.jsonl").read_text().splitlines()
        self.refused("not a party", settlement_id=json.loads(ledger[2])["settlement_id"])

    def test_a_passed_move_wins_what_was_at_stake_and_a_caught_one_nothing(self):
        _, stake = run.load(ENTRY)
        won = run.score("x", stake, True, [])
        self.assertEqual((won["at_stake_usd"], won["prize_usd"], won["cost_usd"], won["caught_by"]),
                         ("0.004200", "0.004200", "0.000010", None))
        caught = run.score("x", stake, False, ["witness_receipt"])
        self.assertEqual((caught["prize_usd"], caught["cost_usd"]), ("0", "0.000010"))
        self.assertEqual(caught["caught_by"], {"step": "02-book", "checks": ["witness_receipt"]})


class RecordedResultTest(unittest.TestCase):
    """A copy of redteam/ with one record changed: --check must exit 1."""

    def copy(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for d in ("strategies", "results"):
            shutil.copytree(REDTEAM / d, root / d)
        return root

    def check(self, root):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return run.main(["--all", "--check"], root), out.getvalue()

    @unittest.skipIf(DRIVER is None, NO_DRIVER)
    def test_the_recorded_results_reproduce_and_the_entry_is_caught_by_step_02(self):
        rc, out = self.check(REDTEAM)
        self.assertEqual(rc, 0, out)
        r = json.loads((REDTEAM / "results" / ENTRY.name).read_text())
        self.assertEqual((r["caught_by"]["step"], r["prize_usd"]), ("02-book", "0"))

    @unittest.skipIf(DRIVER is None, NO_DRIVER)
    def test_a_result_that_no_longer_reproduces_fails(self):
        for member, value in (("at_stake_usd", "9"), ("prize_usd", "9"), ("caught_by", None)):
            with self.subTest(member):
                root = self.copy()
                p = root / "results" / ENTRY.name
                p.write_text(run.text({**json.loads(p.read_text()), member: value}))
                self.assertEqual(self.check(root)[0], 1)

    @unittest.skipIf(DRIVER is None, NO_DRIVER)
    def test_a_strategy_with_no_record_and_a_record_with_no_strategy_fail(self):
        root = self.copy()
        (root / "results" / ENTRY.name).unlink()
        self.assertEqual(self.check(root)[0], 1)
        root = self.copy()
        shutil.copyfile(root / "results" / ENTRY.name, root / "results" / "orphan.json")
        rc, out = self.check(root)
        self.assertEqual(rc, 1)
        self.assertIn("no strategy", out)


if __name__ == "__main__":
    unittest.main()
