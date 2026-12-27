"""scripts/goose_summary.py: what a person reads at the end of a Goose rehearsal run (loop#470, loop#471)."""
import base64
import contextlib
import io
import json
import shlex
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
        # loop#559: both sides by their short keys, and what the item is
        self.assertIn("Purchase: yes (simulated payment, no money moved). Bought: 1k tokens of AI-written text (a token is "
                      "part of a word) for 0.50 USD (simulated). The buyer (key starting bbbbbbbbbbbb) paid the seller (key "
                      "starting 555555555555); both are Goose nodes this simulated run started.", text)
        # loop#568: what each number counts and what a witness receipt is
        self.assertIn("The seller's history card (the seller's own statement): since Nov 29, 2026 the seller has signed 3 "
                      "summaries of its own record book; the latest covers 6 entries (an entry is one thing the seller wrote "
                      "down, not one sale). The card does not say how many sales the seller has made, or whether this "
                      "purchase is one of the entries it covers. This purchase is shown "
                      "by the receipt above, not by the card. It carries no witness receipt (an outside party's signed note that it saw a "
                      "summary), so this run has nothing from outside the seller confirming these summaries.", text)
        # loop#558: where the page is and how to see it from a machine with no browser
        status = self.out / "status.html"
        self.assertIn(f"a file on the computer that ran this demo: {status}", text)
        self.assertIn(f"docker cp {shlex.quote(f'CONTAINER:{status}')} .", text)
        self.assertNotIn("deal-cadence", text)  # no stream token in the lines a person reads; it is on the page
        self.assertNotIn("fee", text.lower())
        self.assertTrue(text.splitlines()[-1].startswith("DONE: a simulated purchase happened and 8 of the 12 steps passed; the other 4 are not wired for Goose yet"))
        page = (self.out / "status.html").read_text()
        for want in ("1k tokens of AI-written text", "0.50 USD (simulated)", "history_card/2", "deal-cadence/abc",
                     "simulated payment, no money moved", "What it says (the seller&#x27;s own statement)",
                     # loop#548: each side named in plain words, its full key beside it as the exact identifier
                     "<th>Paid by</th><td>the buyer, a Goose node this simulated run started</td>",
                     f"<th>Buyer&#x27;s key (its exact identifier)</th><td><code>{BUYER}</code>",
                     "<th>Paid to</th><td>the seller, a Goose node this simulated run started</td>",
                     f"<th>Seller&#x27;s key (its exact identifier)</th><td><code>{SELLER}</code>"):
            self.assertIn(want, page)
        self.assertNotIn("(key)", page)
        self.assertIn('<meta name=viewport content="width=device-width,initial-scale=1">', page)  # loop#550

    def test_the_receipt_says_when_and_is_printed_whole_with_references_under_technical_details(self):
        work = work_dir(self.root)
        (work / "run" / "buyer-statement.json").write_text(json.dumps(
            {"record": {"payload": {"x-deal-v1": {"at": "2026-12-07T09:05:00Z"}}}}))
        code, text = self.run_summary("ran", "--work", str(work), "--results", str(results_file(self.root)))
        for want in ("\n  Bought on: Dec 7, 2026 at 09:05 UTC\n", f"\n  Buyer's key (its exact identifier): {BUYER}\n",
                     "\n  Technical details\n", "Purchase reference (the number both sides file this purchase under): deal-1",
                     goose_summary.STRANGERS):
            self.assertIn(want, text)
        page = (self.out / "status.html").read_text()
        self.assertIn("<th>Bought on</th><td>Dec 7, 2026 at 09:05 UTC</td>", page)
        self.assertIn("<details><summary>Technical details</summary>", page)

    def test_without_a_stated_time_or_a_passed_step_07_neither_is_claimed(self):
        work = work_dir(self.root)
        _, text = self.run_summary("ran", "--work", str(work), "--results",
                                   str(results_file(self.root, **{"07": "FAIL"})))
        self.assertIn("\nReceipt\n", text)
        self.assertNotIn("Bought on:", text)
        self.assertNotIn(goose_summary.STRANGERS, text)
        self.assertNotIn(goose_summary.STRANGERS.split(",")[0], (self.out / "status.html").read_text())

    def test_a_failed_install_says_the_purchase_never_started(self):
        log = self.root / "install.log"
        log.write_text("goose_tools: the goose setup failed (steps/goose.setup.sh, output above); fix that\n")
        code, text = self.run_summary("failed", "--log", str(log), "--install-failed")
        self.assertEqual(code, 3)
        last = text.splitlines()[-1]
        self.assertTrue(last.startswith("FAILED: the Goose tools could not be installed, so the purchase never started"), last)
        self.assertIn("goose setup failed", last)
        self.assertIn("report it at https://github.com/evidence-network/loop/issues and attach that log (remove any keys or passwords "
                      "from it first).", last)  # loop#571

    def not_run(self, state, work, *extra):
        """The summary of a run that stopped: loop.sh records FAIL for each step that needed it."""
        res = results_file(self.root, **{n: "FAIL" for n in DRIVEN.split()})
        _, text = self.run_summary(state, "--work", str(work), "--results", str(res), *extra)
        return text, (self.out / "status.html").read_text()

    def test_a_step_that_did_not_run_names_the_log_of_what_stopped_it(self):
        log = self.out / "05-deal" / "goose-rehearsal.log"
        log.parent.mkdir(parents=True)
        log.write_text("boom\n")
        text, _ = self.not_run("failed", self.root / "none")
        self.assertIn(f"05 deal: not run, because the purchase did not complete \u2014 see {log}", text)

    def test_a_step_that_did_not_run_says_why_and_never_reads_as_checked(self):  # loop#572
        for extra, why in ((["--install-failed"], "the install failed, so the purchase never started"),
                           ([], "the purchase did not complete")):
            with self.subTest(why=why):
                work = self.root / "none"
                text, page = self.not_run("failed", work, *extra)
                for shown in (text, page):
                    self.assertIn(f"05 deal: not run, because {why}", shown)
                    self.assertNotIn("05 deal: failed", shown)
                    self.assertIn("08 verify: not checked yet", shown)  # a step the run never feeds keeps its own words

    def test_a_run_that_stopped_after_the_purchase_keeps_the_receipt(self):  # loop#572
        text, page = self.not_run("failed", work_dir(self.root))
        self.assertIn("Purchase: yes", text)
        self.assertIn("<h2>Receipt</h2>", page)
        for shown in (text, page):
            self.assertIn("05 deal: not run, because the run stopped after the purchase", shown)
            self.assertNotIn("never started", shown)
            self.assertNotIn("purchase did not complete", shown)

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



class ProgressTest(unittest.TestCase):
    def test_a_long_wait_prints_that_it_is_still_working_and_keeps_the_output(self):  # loop#476
        import goose_rehearsal
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = goose_rehearsal.run_showing_progress(
                [sys.executable, "-c", "import time; print('a'); time.sleep(0.5); print('b')"], None, every=0.1)
        self.assertEqual((r.returncode, r.stdout.split()), (0, ["a", "b"]))
        self.assertIn("still working (", err.getvalue())


class StepLinesTest(unittest.TestCase):
    """The step list in plain words (loop#549): in step order, what each passed step checked, what each unchecked step
    leaves unchecked, a failed step's log, and whether the purchase and the card were checked, from the steps that passed."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = Path(self._t.name)
        self.out = self.root / "out"

    def summary(self, results):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = goose_summary.main(["--out", str(self.out), "--state", "ran", "--work", str(work_dir(self.root)),
                                       "--results", str(results), "--driven", DRIVEN])
        return code, buf.getvalue()

    def test_a_full_run_lists_every_step_in_order_in_plain_words(self):
        code, text = self.summary(results_file(self.root))
        self.assertEqual(code, 0, text)
        lines = text.splitlines()
        steps = [x for x in lines if x[:3] in {f"{n:02d} " for n in range(1, 13)}]
        self.assertEqual([x[:2] for x in steps], ["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "12"])
        self.assertIn("01 seal: checked: a record the buyer's node signed checks out in a separate checker", steps)
        self.assertIn("08 verify: not checked yet: nobody outside this run has re-checked its results from its records "
                      "alone (not built for Goose yet)", steps)
        self.assertIn("09 dispute: not checked: a Goose node cannot raise a dispute over a deal yet, so none was tried", steps)
        self.assertNotIn("NOT_CHECKED", text)
        self.assertNotIn(" PASS", text)
        self.assertIn("Purchase (steps 05 and 06): checked.", lines)
        self.assertIn("Seller's history card (steps 07 and 12): checked.", lines)
        page = (self.out / "status.html").read_text()
        self.assertIn("<li>08 verify: not checked yet: nobody outside this run has re-checked", page)
        self.assertIn("<p>Purchase (steps 05 and 06): checked.</p>", page)

    def test_a_failed_or_malformed_step_says_what_failed_and_where_its_log_is(self):
        log = self.out / "12-join" / "loop-step.log"
        log.parent.mkdir(parents=True)
        log.write_text("boom\n")
        code, text = self.summary(results_file(self.root, **{"12": "FAIL", "05": "MALFORMED"}))
        self.assertEqual(code, 3)
        self.assertIn(f"12 join: failed: could not confirm that each node joined, and a stranger's request for its history "
                      f"card was answered with a card that checks out \u2014 see {log}", text)
        self.assertIn(f"05 deal: failed: could not confirm that both sides signed their half of the same deal and each holds "
                      f"the other's \u2014 see "
                      f"{self.out / '05-deal' / 'finding.json'}", text)
        self.assertIn("Purchase (steps 05 and 06): not checked, step 05 did not pass.", text)
        self.assertIn("Seller's history card (steps 07 and 12): not checked, step 12 did not pass.", text)
        self.assertNotIn("What this run checked", text)

    def test_a_step_that_did_not_run_is_never_said_to_be_checked(self):
        res = self.root / "results.txt"
        res.write_text("01 seal PASS\n05 deal PASS\n")
        lines = goose_summary.checked_lines([tuple(x.split()) for x in res.read_text().splitlines()])
        self.assertEqual(lines, ["Purchase (steps 05 and 06): not checked, step 06 did not pass.",
                                 "Seller's history card (steps 07 and 12): not checked, steps 07 and 12 did not pass."])
        # A step with no plain sentence of its own that was not checked still says where the reason is.
        line = goose_summary.step_line("03", "advertise", "NOT_CHECKED", self.out)
        self.assertEqual(line, f"03 advertise: not checked in this run (the reason is in {self.out / '03-advertise' / 'finding.json'})")


if __name__ == "__main__":
    unittest.main()
