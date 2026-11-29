"""scripts/goose_summary.py: what a person reads at the end of a Goose rehearsal run (loop#470, loop#471)."""
import base64
import contextlib
import io
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import goose_summary  # noqa: E402

BUYER, SELLER = "b" * 64, "5" * 64
DRIVEN = "01 02 03 04 05 06 07 12"


def work_dir(root, *, complete=True, ledger=True, card=True, item="inference: 1k tokens"):
    """The files a rehearsal leaves: the offer, the seller's card, the files a closed deal leaves, the rail's ledger."""
    run = root / "work" / "run"
    (root / "work" / "population" / "rail").mkdir(parents=True)
    run.mkdir(parents=True)
    (run / "offer.json").write_text(json.dumps({"agent_input": {"body": {"terms": {
        "currency": "USD", "item": item, "price_minor": 50}}}}))
    artifact = {"derivation": "history_card/2", "evidence_stream": "deal-cadence/abc", "history": [{}, {}, {}]}
    raw = base64.urlsafe_b64encode(json.dumps(artifact).encode()).decode().rstrip("=")
    if card:
        (run / "seller-history-card.json").write_text(json.dumps({"reply": {"artifact": raw, "responder": SELLER}}))
    if complete:
        for f in goose_summary.CLOSED:
            (run / f).write_text("{}")
    if ledger:
        row = {"amount_atomic": 50, "currency": "USD", "decimals": 2, "fee_atomic": 1, "final": True,
               "exchange_id": "deal-1", "payer": BUYER, "payee": SELLER, "rail": "mock", "settlement_id": "s" * 64}
        (root / "work" / "population" / "rail" / "ledger.jsonl").write_text(json.dumps(row) + "\n")
    return root / "work"


def results_file(root, **over):
    names = {"01": "seal", "02": "book", "03": "advertise", "04": "admit", "05": "deal", "06": "settle", "07": "ask",
             "09": "dispute", "10": "judge", "11": "report", "12": "join", "08": "verify"}
    res = {n: ("PASS" if n in DRIVEN.split() else "NOT_CHECKED") for n in names}
    res.update(over)
    f = root / "results.txt"
    f.write_text("".join(f"{n} {names[n]} {res[n]}\n" for n in names))
    return f


class GooseSummaryTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        self.out = self.root / "out"

    def tearDown(self):
        self._t.cleanup()

    def run_summary(self, state, *extra):
        buf = io.StringIO()
        args = ["--out", str(self.out), "--state", state, *extra]
        if "--driven" not in extra:
            args += ["--driven", DRIVEN]
        with contextlib.redirect_stdout(buf):
            code = goose_summary.main(args)
        return code, buf.getvalue()

    def test_a_completed_purchase_shows_the_receipt_and_the_sellers_card_and_ends_done(self):
        work = work_dir(self.root)
        cps = [{"issued_at": "2026-11-29T14:32:39Z", "log_size": n} for n in (3, 4, 6)]
        with mock.patch.object(goose_summary.history_cards, "card_checkpoints", return_value=cps):
            code, text = self.run_summary("ran", "--work", str(work), "--results", str(results_file(self.root)))
        self.assertEqual(code, 0, text)
        self.assertIn("Purchase: yes (simulated payment, no money moved). Bought inference: 1k tokens for 0.50 USD, "
                      "paid by the buyer (key bbbbbbbbbbbb…) to the seller (key 555555555555…).", text)
        self.assertIn("The seller's history card: the seller's own statement, not recounted here: 3 checkpoint(s) from "
                      "2026-11-29, the latest covering a log of 6 entries (it holds records), no witness receipts.", text)
        self.assertNotIn("deal-cadence", text)  # no stream token in the lines a person reads; it is on the page
        self.assertNotIn("fee", text.lower())
        self.assertTrue(text.splitlines()[-1].startswith("DONE: a simulated purchase happened and 8 of the 12 steps passed; the other 4 are not wired for Goose yet"))
        page = (self.out / "status.html").read_text()
        for want in ("inference: 1k tokens", "0.50 USD", BUYER, SELLER, "history_card/2", "deal-cadence/abc",
                     "simulated payment, no money moved", "the seller&#x27;s own statement, not recounted here"):
            self.assertIn(want, page)

    def test_a_failed_install_says_the_purchase_never_started(self):
        log = self.root / "install.log"
        log.write_text("goose_tools: the goose setup failed (steps/goose.setup.sh, output above); fix that\n")
        code, text = self.run_summary("failed", "--log", str(log), "--install-failed")
        self.assertEqual(code, 3)
        last = text.splitlines()[-1]
        self.assertTrue(last.startswith("FAILED: the Goose tools could not be installed, so the purchase never started"), last)
        self.assertIn("goose setup failed", last)

    def test_the_run_that_stopped_before_the_end_made_no_purchase_even_with_a_ledger_row(self):
        # The ledger is written before the buyer's call that records the payment, so it alone proves nothing.
        work = work_dir(self.root, complete=False)
        log = self.root / "log.txt"
        log.write_text("goose_rehearsal: the scripted run failed; the end of its log:\nboom: the seller refused\n")
        code, text = self.run_summary("failed", "--work", str(work), "--log", str(log))
        self.assertEqual(code, 3)
        self.assertIn("Purchase: no.", text)
        last = text.splitlines()[-1]
        self.assertTrue(last.startswith("FAILED: the simulated purchase did not complete, so no purchase was made"), last)
        self.assertIn("boom: the seller refused", last)
        self.assertIn(f"Next: read {log}", last)
        self.assertNotIn("Receipt", (self.out / "status.html").read_text())

    def test_a_closed_deal_is_a_purchase_even_when_the_run_stopped_before_deal_json(self):
        # deal.json is written after the reports, probes and cards; a failure there must not deny the purchase.
        work = work_dir(self.root)
        self.assertFalse((work / "run" / "deal.json").exists())
        self.assertIsNotNone(goose_summary.purchase(work))

    def test_a_seller_card_that_cannot_be_read_fails_the_run_after_the_purchase(self):
        work = work_dir(self.root, card=False)
        code, text = self.run_summary("ran", "--work", str(work), "--results", str(results_file(self.root)))
        self.assertEqual(code, 3)
        self.assertIn("Purchase: yes", text)
        self.assertIn("but the seller's history card could not be read", text.splitlines()[-1])

    def test_a_selected_subset_counts_only_what_ran_and_a_missing_result_is_a_failure(self):
        work = work_dir(self.root)
        res = self.root / "results.txt"
        res.write_text("01 seal PASS\n08 verify NOT_CHECKED\n")
        code, text = self.run_summary("ran", "--work", str(work), "--results", str(res), "--driven", "01")
        self.assertEqual(code, 0)
        self.assertIn("all 1 selected steps passed", text.splitlines()[-1])
        code, text = self.run_summary("ran", "--work", str(work), "--results", str(res))  # eight driven, one result
        self.assertEqual(code, 3)
        self.assertIn("02  MISSING", text.splitlines()[-1])

    def test_findings_that_did_not_check_never_end_in_done(self):
        work = work_dir(self.root)
        code, text = self.run_summary("ran", "--work", str(work), "--results", str(results_file(self.root)),
                                      "--checks-failed")
        self.assertEqual(code, 3)
        self.assertTrue(text.splitlines()[-1].startswith("FAILED: the purchase happened (receipt above), but loop.sh's own check"))

    def test_a_purchase_followed_by_a_failed_run_says_it_happened_and_what_stopped(self):
        work = work_dir(self.root)
        log = self.root / "log.txt"
        log.write_text("goose_rehearsal: the ask session failed; the end of its log:\nask timed out\n")
        code, text = self.run_summary("failed", "--work", str(work), "--log", str(log))
        self.assertEqual(code, 3)
        self.assertIn("Purchase: yes", text)
        self.assertIn("FAILED: the purchase happened (receipt above), but the run stopped after it: ask timed out", text)

    def test_a_driven_step_that_is_not_pass_fails_the_run_and_names_it(self):
        work = work_dir(self.root)
        res = results_file(self.root, **{"06": "FAIL", "02": "NOT_CHECKED"})
        code, text = self.run_summary("ran", "--work", str(work), "--results", str(res))
        self.assertEqual(code, 3)
        last = text.splitlines()[-1]
        self.assertTrue(last.startswith("FAILED: the purchase happened (receipt above), but a check did not pass: "), last)
        self.assertIn("02 book NOT_CHECKED", last)
        self.assertIn("06 settle FAIL", last)
        self.assertNotIn("09 dispute", last)  # steps not wired for Goose are not a failure

    def test_missing_tools_say_nothing_ran_and_the_one_step_that_fixes_it(self):
        code, text = self.run_summary("no_tools", "--work", str(self.root / "none"))
        self.assertEqual(code, 4)
        self.assertIn("Purchase: no.", text)
        self.assertEqual(text.splitlines()[-1], "NOTHING RAN: the Goose tools are not installed on this machine, so no "
                         "purchase was made. Next: run scripts/goose_tools.sh, then this command again.")
        code, text = self.run_summary("no_tools", "--no-install")
        self.assertIn("and --no-install was given", text.splitlines()[-1])

    def test_an_installed_but_still_missing_tool_does_not_say_to_run_the_install_again(self):
        code, text = self.run_summary("no_tools", "--installed")
        self.assertEqual(code, 4)
        last = text.splitlines()[-1]
        self.assertIn("the install finished but the Goose tools are still missing", last)
        self.assertNotIn("Next: run scripts/goose_tools.sh, then", last)

    def test_a_failure_after_the_purchase_with_an_empty_log_does_not_print_a_bare_colon(self):
        work = work_dir(self.root)
        log = self.root / "empty.log"
        log.write_text("")
        code, text = self.run_summary("failed", "--work", str(work), "--log", str(log))
        self.assertIn("stopped after it (its log says nothing more). Next:", text.splitlines()[-1])

    def test_nothing_in_the_page_is_markup_a_node_could_inject(self):
        work = work_dir(self.root, item="<script>alert(1)</script>")
        self.run_summary("ran", "--work", str(work), "--results", str(results_file(self.root)))
        page = (self.out / "status.html").read_text()
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)


if __name__ == "__main__":
    unittest.main()
