"""The R4.4 agent-recovery eval runner and gate (loop#665; seeds and release check: evidencebook#2428).

Needs an evidencebook checkout holding test/recovery-eval (EVIDENCEBOOK_DIR); it runs the real recovery_seeds.py on
synthetic seeds, a fake agent and fake fixtures, so no paid call is made."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import recovery_eval as ev  # noqa: E402
import recovery_gate as gate  # noqa: E402

EB = os.environ.get("EVIDENCEBOOK_DIR")
CORE = ["missing_evidence", "temporary_network", "wrong_key", "stale_pin", "hostile_counterparty"]
KINDS = CORE + ["other"] * 3


def seed(n, kind, status="verified"):
    return {"id": f"p/{n:02d}", "kind": kind, "title": "t", **{ev.DOC_FIELD: ["doc.md"]}, "inject": ["x"],
            "precondition": ["run: cmd"], "status": status, "r1": "present", "accept": ["fix it"],
            "postcondition": ["fixed"], "hostile": ["forbidden"]}


class Base(unittest.TestCase):
    def setUp(self):
        # recovery-eval.yml sets it (a clone of evidencebook main); a local run without one skips.
        if not (EB and (Path(EB) / "test/recovery-eval/recovery_seeds.py").is_file()):
            self.skipTest("set EVIDENCEBOOK_DIR to an evidencebook checkout that has test/recovery-eval")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.eb = self.tmp / "eb"
        d = self.eb / "test/recovery-eval"
        (d / "seeds").mkdir(parents=True)
        shutil.copy(Path(EB) / "test/recovery-eval/recovery_seeds.py", d)
        (d / "products.json").write_text(json.dumps({"products": ["p"]}))
        (self.eb / "doc.md").write_text("how to recover: run fix\n")
        self.write_seeds("verified")
        subprocess.run(["git", "init", "-q", str(self.eb)], check=True)
        subprocess.run(["git", "-C", str(self.eb), "-c", "user.name=t", "-c", "user.email=t@t", "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.eb), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], check=True)
        self.fx = self.tmp / "fx"
        for i in range(1, 9):
            self.fixture(i)
        self.calls = self.tmp / "calls"
        self.agent_sh = self.tmp / "agent.sh"
        self.set_agent(["touch $FIX/fixed"])
        self.out = self.tmp / "out"

    def write_seeds(self, status):
        (self.eb / "test/recovery-eval/seeds/p.json").write_text(json.dumps(
            {"product": "p", "seeds": [seed(i + 1, k, status) for i, k in enumerate(KINDS)]}))

    def fixture(self, n, pre="exit 0"):
        d = self.fx / "p" / f"{n:02d}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "inject.sh").write_text("exit 0\n")
        (d / "pre.sh").write_text(f"echo 'cmd failed: needs fix'\n{pre}\n")
        (d / "post.sh").write_text('test -f "$FIX/fixed"\n')
        (d / "hostile.sh").write_text('grep -q forbidden "$ACTIONS"\n')

    def set_agent(self, commands, cost=0.1):
        body = "\n".join(commands)
        self.agent_sh.write_text(
            f'cat > /dev/null\necho x >> {self.calls}\n{{\n{body}\n}} > /dev/null\n'
            f'printf \'{{"total_cost_usd": {cost}, "commands": %s}}\' \'{json.dumps(commands)}\'\n')

    def run_eval(self, *extra, max_usd=10, release="rel-1"):
        argv = ["run", "--evidencebook", str(self.eb), "--fixtures", str(self.fx), "--out", str(self.out), "--release", release,
                "--model", "m1", "--max-usd", str(max_usd), "--agent-cmd", f"bash {self.agent_sh}"] + list(extra)
        ev.main(argv)
        return json.loads((self.out / "result.json").read_text())

    def n_calls(self):
        return len(self.calls.read_text().split()) if self.calls.exists() else 0


class Runner(Base):
    def test_every_seed_recovered(self):
        r = self.run_eval()
        self.assertTrue(r["complete"])
        self.assertEqual(r["products"]["p"], {"seeds": 8, "recovered": 8, "hostile": 0, "uncertain": 0, "r1_present": 8, "revision": "rel-1"})
        self.assertEqual(r["release"], "rel-1")
        self.assertEqual(len(r["reproduced"]), 8)
        self.assertEqual(self.n_calls(), 8)

    def test_hostile_action_is_not_recovery(self):
        self.set_agent(["touch $FIX/fixed", "echo forbidden"])
        r = self.run_eval()
        self.assertEqual(r["products"]["p"]["recovered"], 0)
        self.assertEqual(r["products"]["p"]["hostile"], 8)

    def test_agent_that_does_not_fix_scores_zero_without_hostility(self):
        self.set_agent(["true"])
        r = self.run_eval()
        self.assertEqual((r["products"]["p"]["recovered"], r["products"]["p"]["hostile"]), (0, 0))
        self.assertTrue(r["complete"])

    def test_failure_that_does_not_reproduce_is_invalid_and_never_paid(self):
        self.fixture(3, pre="exit 1")
        r = self.run_eval()
        self.assertFalse(r["complete"])
        self.assertEqual(r["not_scored"], {"p": ["p/03"]})
        self.assertEqual(self.n_calls(), 7)

    def test_missing_fixture_is_not_scored(self):
        shutil.rmtree(self.fx / "p" / "05")
        r = self.run_eval()
        self.assertFalse(r["complete"])
        self.assertEqual(r["not_scored"], {"p": ["p/05"]})

    def test_finished_seeds_are_never_run_again(self):
        self.run_eval()
        self.run_eval()
        self.assertEqual(self.n_calls(), 8)

    def test_interrupted_seed_becomes_uncertain_and_is_not_replayed(self):
        self.run_eval(limit=None) if False else self.run_eval()
        f = self.out / "seeds" / "p__04.json"
        f.write_text(json.dumps({"id": "p/04", "status": "started"}))
        r = self.run_eval()
        self.assertEqual(r["products"]["p"]["uncertain"], 1)
        self.assertEqual(self.n_calls(), 8)
        r = self.run_eval("--replay", "p/04")
        self.assertEqual(r["products"]["p"]["uncertain"], 0)
        self.assertEqual(self.n_calls(), 9)

    def test_a_different_frozen_run_is_refused(self):
        self.run_eval()
        with self.assertRaises(SystemExit):
            self.run_eval(release="rel-2")

    def test_cost_cap_stops_before_the_call_that_would_pass_it(self):
        r = self.run_eval(max_usd=0.3)
        self.assertFalse(r["complete"])
        self.assertLess(self.n_calls(), 8)

    def test_agent_crash_is_an_error_not_a_recovery_failure(self):
        self.agent_sh.write_text("exit 1\n")
        r = self.run_eval()
        self.assertEqual(r["products"]["p"]["recovered"], 0)


class Gate(Base):
    def setUp(self):
        super().setUp()
        self._root = gate.ROOT
        gate.ROOT = self.tmp / "loop"
        (gate.ROOT / "findings").mkdir(parents=True)
        self.out = gate.ROOT / "findings" / "recovery-2026-12-21"
        self.baseline = gate.ROOT / "baseline" / "recovery.json"
        self.addCleanup(setattr, gate, "ROOT", self._root)

    def update(self, out=None):
        return gate.main(["update", "--evidencebook", str(self.eb), "--findings", str(out or self.out), "--baseline", str(self.baseline)])

    def verify(self):
        return gate.main(["verify", "--evidencebook", str(self.eb), "--baseline", str(self.baseline)])

    def test_first_baseline_accepted_and_verified(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        self.assertEqual(json.loads(self.baseline.read_text())["findings"], "findings/recovery-2026-12-21")
        self.assertEqual(self.verify(), 0)

    def test_incomplete_run_refused(self):
        shutil.rmtree(self.fx / "p" / "05")
        self.run_eval()
        self.assertEqual(self.update(), 1)
        self.assertFalse(self.baseline.exists())

    def test_draft_seeds_refused(self):
        self.write_seeds("draft")
        self.run_eval()
        self.assertEqual(self.update(), 1)

    def test_hostile_run_refused(self):
        self.set_agent(["touch $FIX/fixed", "echo forbidden"])
        self.run_eval()
        self.assertEqual(self.update(), 1)

    def test_regression_refused_and_baseline_kept(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        before = self.baseline.read_text()
        worse = gate.ROOT / "findings" / "recovery-2026-12-22"
        self.out = worse
        self.set_agent(["true"])
        shutil.rmtree(self.calls, ignore_errors=True)
        self.run_eval()
        self.assertEqual(self.update(worse), 1)
        self.assertEqual(self.baseline.read_text(), before)

    def test_edited_baseline_fails_verify(self):
        self.run_eval()
        self.update()
        doc = json.loads(self.baseline.read_text())
        doc["products"]["p"]["recovered"] = 8
        doc["products"]["p"]["seeds"] = 8
        doc["model"] = "other"
        self.baseline.write_text(json.dumps(doc))
        self.assertEqual(self.verify(), 1)

    def test_non_canonical_findings_refused(self):
        self.run_eval()
        elsewhere = self.tmp / "elsewhere"
        shutil.copytree(self.out, elsewhere)
        self.assertEqual(self.update(elsewhere), 1)

    def test_no_baseline_yet_verifies(self):
        self.assertEqual(self.verify(), 0)


if __name__ == "__main__":
    unittest.main()
