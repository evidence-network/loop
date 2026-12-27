"""steps/02-book: the record's place in the book is checked by the capsule-evidence-store crate on the proof bytes.

The step's verdicts come from the driver steps/02-book.setup.sh installs (a
Rust build against the capsule-evidence-store crate). Without it these tests
SKIP, saying so: they never pass without the verifier. With LOOP_REQUIRE_TOOLS=1
(CI, after the setups ran) a missing driver is an error instead.
"""
import os
import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STEP = ROOT / "steps" / "02-book"
POPULATION = ROOT / "tests" / "fixtures" / "step02" / "rehearsal"

sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("step02_book", str(STEP))
_spec = importlib.util.spec_from_loader("step02_book", _loader)
step = importlib.util.module_from_spec(_spec)
_loader.exec_module(step)

BIN = step.driver()
NO_DRIVER = ("SKIPPED LOUDLY: step 02's driver is not installed, so the store crate's verifier cannot run; "
             "run steps/02-book.setup.sh (needs cargo and crates.io)")
if BIN is None:
    if os.environ.get("LOOP_REQUIRE_TOOLS") == "1":
        raise RuntimeError(f"LOOP_REQUIRE_TOOLS=1: {NO_DRIVER}")
    print(f"\ntest_step02_book: {NO_DRIVER}", file=sys.stderr)


def run_store_commit():
    """The store crate's commit the run resolved (versions.lock's capsule-evidence-store row floats on main): the drivers name it in verify.json."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "steps"))
    import finding
    return finding.need("capsule-evidence-store")[1]


@unittest.skipIf(BIN is None, NO_DRIVER)
class Step02BookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.findings = Path(self.tmp.name) / "findings"
        self.out = self.findings / "02-book"
        self.population, self.key, self.pub = step.node(POPULATION, "alice")
        self.book_id = f"{self.population}-alice"

    def tearDown(self):
        self.tmp.cleanup()

    def run_step(self):
        r = subprocess.run([sys.executable, "-B", str(STEP), "--population", str(POPULATION),
                            "--out", str(self.out)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads((self.out / "finding.json").read_text())

    def checks(self):
        v = json.loads((self.out / "verify.json").read_text())
        return {c["check"]: c["ok"] for c in v["checks"]}

    def booked(self, witness=True):
        """The proof files of Alice's book, made the way the step makes them, the witness's receipt included."""
        started = finding.now()
        self.out.mkdir(parents=True)
        step.book(BIN, self.key, self.book_id, self.out, started)
        if witness:
            step.witnessed(BIN, step.witness_of(POPULATION), self.out)
        return started

    def receipt_from(self, key, checkpoint):
        """A receipt from `key` (as the rehearsal witness URL) for the checkpoint in `checkpoint`."""
        w = step.witness_of(POPULATION)
        r = subprocess.run([str(BIN), "witness", "--key", str(key), "--url", w["url"],
                            "--checkpoint", str(checkpoint)], capture_output=True, text=True, check=True)
        return json.loads(r.stdout)

    def carry(self, *receipts):
        """Replace the receipts checkpoint.json carries."""
        p = self.out / "checkpoint.json"
        cp = json.loads(p.read_text())
        cp["witnesses"] = list(receipts)
        p.write_text(json.dumps(cp))

    def assert_only_failed(self, failed):
        c = self.checks()
        self.assertEqual({k for k, ok in c.items() if not ok}, set(failed), c)

    def decide(self, started):
        return step.decide(BIN, self.out, population=self.population, book_id=self.book_id,
                           pub=self.pub, started=started)

    def assert_clean(self):
        self.assertEqual(finding.check(self.findings), [])

    # (a) the rehearsal population
    def test_rehearsal_passes_with_the_witness_receipt_verified(self):
        r = self.run_step()
        self.assertEqual(r["result"], "PASS", r["detail"])
        self.assertEqual(r["not_checked"], [])
        self.assertTrue(all(self.checks().values()), self.checks())
        for c in ("inclusion", "checkpoint_signature", "checkpoint_signer", "record_seal", "witness_receipt"):
            self.assertIn(c, r["detail"])
        self.assertIn("position 1", r["detail"])
        self.assertIn("capsule-evidence-store found", r["detail"])
        self.assertIn("https://witness.rehearsal.invalid", r["detail"])
        v = json.loads((self.out / "verify.json").read_text())
        self.assertEqual(v["witnesses_verified"], ["https://witness.rehearsal.invalid"])
        self.assertIn(run_store_commit(), v["verifier"])
        self.assertEqual(set(r["pinned"]), {"capsule-evidence-store", "checkpointed-local-log", "evidence-request", "aac-rust"})
        paths = [p["path"] for p in r["proof"]]
        for p in ("checkpoint.json", "checkpoint.cose", "witness-receipt.json", "witnesses.json", "verify.json"):
            self.assertIn(p, paths)
        self.assert_clean()  # (c)

    def test_a_second_run_into_the_same_directory_is_clean(self):
        self.run_step()
        self.assertEqual(self.run_step()["result"], "PASS")
        self.assert_clean()

    def test_a_population_without_a_witness_is_not_checked_for_the_witness_only(self):
        pop = Path(self.tmp.name) / "no-witness"
        pop.mkdir()
        doc = json.loads((POPULATION / "population.json").read_text())
        del doc["witness"]
        (pop / "population.json").write_text(json.dumps(doc))
        r = subprocess.run([sys.executable, "-B", str(STEP), "--population", str(pop), "--out", str(self.out)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        f = json.loads((self.out / "finding.json").read_text())
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertEqual([n["what"] for n in f["not_checked"]], [step.WITNESS_NOT_CHECKED["what"]])
        self.assertTrue(all(self.checks().values()), self.checks())
        self.assertNotIn("witness_receipt", self.checks())
        self.assertNotIn("witnessed", json.dumps(f).lower())
        self.assert_clean()

    # (b) planted failures
    def test_a_receipt_from_a_witness_the_directory_does_not_list_fails(self):
        started = self.booked()
        unlisted = POPULATION / "keys" / "unlisted-witness" / "witness-key.pem"
        self.carry(self.receipt_from(unlisted, self.out / "checkpoint.json"))
        f = self.decide(started)
        self.assertEqual(f["result"], "FAIL")
        self.assert_only_failed(["witness_receipt"])
        self.assertIn("witness_receipt", f["detail"])
        self.assert_clean()

    def test_a_receipt_for_another_checkpoint_fails(self):
        started = self.booked()
        other = Path(self.tmp.name) / "other"
        step.book(BIN, self.key, self.book_id, other, started, note="another book's record")
        self.carry(self.receipt_from(step.witness_of(POPULATION)["key"], other / "checkpoint.json"))
        self.assertEqual(self.decide(started)["result"], "FAIL")
        self.assert_only_failed(["witness_receipt"])
        self.assert_clean()

    def test_a_checkpoint_carrying_no_receipt_fails_when_a_witness_is_named(self):
        started = self.booked()
        self.carry()
        self.assertEqual(self.decide(started)["result"], "FAIL")
        self.assert_only_failed(["witness_receipt"])
        self.assert_clean()

    def test_a_record_altered_after_append_and_resealed_fails_inclusion(self):
        started = self.booked()
        rec = self.out / "record.json"
        r = json.loads(rec.read_text())
        r["header"]["statement"]["note"] = "rewritten after append"
        rec.write_text(json.dumps(r))
        # Its own producer re-seals it, so only the book can tell.
        subprocess.run([str(BIN), "reseal", "--key", str(self.key), "--record", str(rec)], check=True)
        f = self.decide(started)
        self.assertEqual(f["result"], "FAIL")
        self.assert_only_failed(["inclusion"])
        self.assertIn("inclusion", f["detail"])
        self.assert_clean()

    def test_a_record_altered_after_append_fails(self):
        started = self.booked()
        rec = self.out / "record.json"
        r = json.loads(rec.read_text())
        r["header"]["committed_at"] = "2020-01-01T00:00:00Z"
        rec.write_text(json.dumps(r))
        self.assertEqual(self.decide(started)["result"], "FAIL")
        self.assertFalse(self.checks()["inclusion"])
        self.assert_clean()

    def test_a_checkpoint_from_a_different_book_fails(self):
        started = self.booked()
        # Another book with the same id and signer but other records: only the root differs.
        other = Path(self.tmp.name) / "other"
        step.book(BIN, self.key, self.book_id, other, started, note="another book's record")
        step.witnessed(BIN, step.witness_of(POPULATION), other)
        for p in ("checkpoint.json", "checkpoint.cose"):
            (self.out / p).write_bytes((other / p).read_bytes())
        f = self.decide(started)
        self.assertEqual(f["result"], "FAIL")
        self.assert_only_failed(["inclusion"])
        self.assert_clean()

    def test_bobs_checkpoint_fails(self):
        started = self.booked()
        _, bob_key, _ = step.node(POPULATION, "bob")
        other = Path(self.tmp.name) / "bob"
        step.book(BIN, bob_key, "rehearsal-bob", other, started)
        (self.out / "checkpoint.json").write_bytes((other / "checkpoint.json").read_bytes())
        self.assertEqual(self.decide(started)["result"], "FAIL")
        c = self.checks()
        self.assertFalse(c["checkpoint_signer"])
        self.assertFalse(c["checkpoint_book"])
        self.assertFalse(c["inclusion"])
        self.assert_clean()

    def test_a_wrong_position_fails(self):
        started = self.booked()
        p = self.out / "placement.json"
        r = json.loads(p.read_text())
        r["position"] = 0
        p.write_text(json.dumps(r))
        self.assertEqual(self.decide(started)["result"], "FAIL")
        self.assertFalse(self.checks()["inclusion"])


class Step02WithoutDriverTest(unittest.TestCase):
    def test_no_driver_is_a_broken_step_not_a_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run([sys.executable, "-B", str(STEP), "--population", str(POPULATION),
                                "--out", str(Path(tmp) / "02-book")], capture_output=True, text=True,
                               env={"PATH": "/usr/bin:/bin", "LOOP_STEP02_BOOK_BIN": str(Path(tmp) / "none")})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("02-book.setup.sh", r.stderr)
            self.assertFalse((Path(tmp) / "02-book" / "finding.json").exists())


class LiveToolPinsTest(unittest.TestCase):
    """capsulectl(): the installed core and plugin against the commit the run resolved, from the stamp setup writes (loop#503, loop#518)."""

    def tools(self, stamp_ref, plugin_version=None):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_ = tmp / "bin"
        bin_.mkdir()
        plugin_version = plugin_version or finding.dep_version(finding.need("capsulectl-book")[1])
        (bin_ / "capsulectl").write_text("#!/bin/sh\n")
        (bin_ / "capsulectl-book").write_text(f"#!/bin/sh\necho capsulectl-book {plugin_version} 0000000\n")
        for name in ("capsulectl", "capsulectl-book"):
            (bin_ / name).chmod(0o755)
        (bin_ / "capsulectl.built-from").write_text(
            f"{finding.need('capsulectl')[0]} {stamp_ref} {stamp_ref} capsule-cli {'0' * 40}\n")
        self.enterContext(unittest.mock.patch.dict(os.environ, {"LOOP_TOOLS": str(tmp), "CAPSULECTL": "",
                                                                "CAPSULECTL_PLUGIN_ROOTS": ""}))
        return step.capsulectl()[1]

    def test_tools_built_at_the_resolved_commit_are_at_their_pins(self):
        self.assertEqual(self.tools(finding.need("capsulectl")[1]), [])

    def test_a_plugin_of_another_version_beside_a_correctly_stamped_core_is_off_pin(self):
        missing = self.tools(finding.need("capsulectl")[1], plugin_version="v0.0.0-main.000000000000")
        self.assertEqual([m["what"] for m in missing], ["capsulectl-book"], missing)
        self.assertIn("plugin --version", missing[0]["why"])

    def test_tools_built_at_another_commit_are_both_off_pin(self):
        missing = self.tools("f" * 40)
        self.assertEqual([m["what"] for m in missing], ["capsulectl", "capsulectl-book"], missing)
        self.assertIn("the run resolved", missing[0]["why"])

    def test_tools_with_no_stamp_are_off_pin_not_skipped(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / "bin").mkdir()
        for name in ("capsulectl", "capsulectl-book"):
            (tmp / "bin" / name).write_text("#!/bin/sh\n")
            (tmp / "bin" / name).chmod(0o755)
        self.enterContext(unittest.mock.patch.dict(os.environ, {"LOOP_TOOLS": str(tmp), "CAPSULECTL": "",
                                                                "CAPSULECTL_PLUGIN_ROOTS": ""}))
        self.assertEqual([m["what"] for m in step.capsulectl()[1]], ["capsulectl", "capsulectl-book"])


if __name__ == "__main__":
    unittest.main()
