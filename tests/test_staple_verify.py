"""scripts/staple_verify.py: the pinned capsule-cli's `verify --history` on a commitment's stapled history cards.

The mapping from capsulectl's per-property report to PASS / FAIL / NOT_CHECKED is tested with a stub
(tests/staple_stub.py). The real binary, when steps/capsule-cli.setup.sh has installed it (LOOP_REQUIRE_TOOLS=1
makes a missing one an error), checks the Goose rehearsal's real commitments and refuses a planted one.
Run: python3 -B -m unittest tests.test_staple_verify -v
"""
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import staple_stub  # noqa: E402
import staple_verify  # noqa: E402

# Copies of the Goose rehearsal's buyer and seller commitments (real evidence-commitment/1), so a later data commit cannot move them.
REHEARSAL = ROOT / "tests/fixtures/staple"
STUB = staple_stub.path()
REAL = Path(os.environ.get("LOOP_TOOLS", Path.home() / ".cache/evidence-network-loop")) / "capsule-cli/bin/capsulectl"


def commitment(name="buyer"):
    return json.loads((REHEARSAL / f"{name}.commitment.json").read_text())


STD_REQUEST = (REHEARSAL / "standard_history.request.json").read_bytes()
STD_REPLY = (REHEARSAL / "standard_history.reply.json").read_bytes()
# The key a real standard_history/1 staple (`capsulectl deal standard-history staple`, a throwaway test profile) is signed under.
STD_KEY = "34e3983a447bd86e65e82f9f315b739978e6bc133aed96b4af5ac4d5cda3d2eb"


class StandardMappingTest(unittest.TestCase):
    def test_a_served_answer_passing_every_property_it_can_carry_is_pass(self):
        got = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY, STUB)
        self.assertEqual((got["state"], got["errors"], got["not_checked"]), ("PASS", [], []))
        self.assertEqual(got["outside"], ["anchor_inclusion", "as_of", "counts_recompute", "responder_key_current",
                                          "verification_binding", "window_from_policy"])

    def test_the_pinned_book_plugin_is_put_in_the_user_root_capsulectl_loads_card_checkers_from(self):
        # capsulectl has no built-in Standard History check (capsule-evidence#962) and loads a checker only from its built-in
        # roots, never from CAPSULECTL_PLUGIN_ROOTS: without the plugin there it reports no history_properties (loop#650).
        with tempfile.TemporaryDirectory() as tools, tempfile.TemporaryDirectory() as home, \
                unittest.mock.patch.dict(os.environ, {"STUB_NEEDS_PLUGIN": "1", "LOOP_TOOLS": tools, "HOME": home,
                                                      "CAPSULECTL_PLUGIN_ROOTS": "/elsewhere"}):
            before = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY, STUB)  # no book installed: nothing to put
            self.assertEqual(before["state"], "FAIL")
            (Path(tools) / "bin").mkdir()
            book = Path(tools) / "bin/capsulectl-book"
            book.write_bytes(b"book")
            book.chmod(0o755)
            got = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY, STUB)
            self.assertEqual((got["state"], got["errors"], got["not_checked"]), ("PASS", [], []))
            with staple_verify.plugin_env() as env:  # a run's own HOME, the pinned plugin in its user root, mode kept, no override read
                installed = Path(env["HOME"]) / ".local/lib/capsulectl/plugins/capsulectl-book"
                self.assertEqual((installed.read_bytes(), installed.stat().st_mode & 0o777), (b"book", 0o755))
                self.assertEqual(Path(env["HOME"]).stat().st_mode & 0o022, 0)
            self.assertFalse(installed.exists())  # removed with the run
            self.assertEqual(os.listdir(tools), ["bin"])

    def test_the_production_verifier_does_not_fall_back_to_a_checker_installed_on_the_host(self):
        # With the pinned capsule-cli but no pinned capsulectl-book, a checker in the host's own user root must not stand in (loop#650).
        with tempfile.TemporaryDirectory() as tools, tempfile.TemporaryDirectory() as home, \
                unittest.mock.patch.dict(os.environ, {"LOOP_TOOLS": tools, "HOME": home}), \
                unittest.mock.patch.object(staple_verify, "binary", return_value=STUB), \
                unittest.mock.patch.object(staple_verify, "older", return_value=None):  # a current card: the built reader
            plugin = Path(home) / ".local/lib/capsulectl/plugins/capsulectl-book"
            plugin.parent.mkdir(parents=True)
            plugin.write_bytes(b"an ambient checker")
            os.environ.pop("CAPSULE_CLI", None)
            got = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY)
            os.environ["CAPSULE_CLI"] = str(STUB)  # a binary the run injected (the step 03 tests) is taken as it is
            injected = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY)
        self.assertEqual(injected["state"], "PASS")
        self.assertEqual(got["state"], "NOT_CHECKED")
        self.assertIn("capsulectl-book is not installed", got["not_checked"][0])
        self.assertTrue(any("capsulectl-book" in why for why in staple_verify.absent))  # step 08 does not call this reproduced

    def test_a_failing_property_is_a_failure(self):
        os.environ["STUB_MODE"] = "fail"
        self.addCleanup(os.environ.pop, "STUB_MODE", None)
        got = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY, STUB)
        self.assertEqual((got["state"], got["errors"]), ("FAIL", ["standard_history/1: envelope_signature FAIL"]))

    def mode(self, mode):
        os.environ["STUB_MODE"] = mode
        self.addCleanup(os.environ.pop, "STUB_MODE", None)
        return staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY, STUB)

    def test_a_property_capsule_cli_does_not_find_present_is_a_failure(self):
        got = self.mode("notpresent")
        self.assertEqual((got["state"], got["errors"]), ("FAIL", ["standard_history/1: envelope_signature NOT_PRESENT"]))

    def test_a_failure_in_an_outside_property_is_a_failure_not_an_outside_note(self):
        got = self.mode("outside")
        self.assertEqual((got["state"], got["errors"]), ("FAIL", ["standard_history/1: verification_binding FAIL"]))
        self.assertNotIn("verification_binding", got["outside"])

    def test_only_a_property_capsule_cli_calls_not_checked_stays_open(self):
        got = self.mode("nocheck")
        self.assertEqual((got["state"], got["errors"], got["not_checked"]),
                         ("NOT_CHECKED", [], ["standard_history/1: responder_trust NOT_CHECKED"]))

    def test_no_binary_and_unreadable_bytes_are_not_checked(self):
        with unittest.mock.patch.object(staple_verify, "binary", return_value=None), \
                unittest.mock.patch.object(staple_verify, "older", return_value=None):
            got = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY)
        self.assertEqual(got["state"], "NOT_CHECKED")
        self.assertIn(staple_verify.SETUP, got["not_checked"][0])
        got = staple_verify.verify_standard(b"\xff", STD_REPLY, STD_KEY, STUB)
        self.assertEqual(got["state"], "NOT_CHECKED")


class MappingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.path = self.tmp / "commitment.json"
        self.path.write_text(json.dumps(commitment()))
        self.log = self.tmp / "argv.log"
        env = {"STUB_LOG": str(self.log)}
        for k, v in env.items():
            os.environ[k] = v
            self.addCleanup(os.environ.pop, k, None)
        self.addCleanup(os.environ.pop, "STUB_MODE", None)

    def test_every_signature_property_passing_is_pass(self):
        got = staple_verify.verify(self.path, commitment()["key_id"], STUB)
        self.assertEqual((got["state"], got["errors"], got["not_checked"]), ("PASS", [], []))
        self.assertEqual(got["outside"], ["caller_invariance", "request_binding"])

    def test_the_keys_come_from_the_loop_not_the_staple(self):
        staple_verify.verify(self.path, "ab" * 32, STUB)
        argv = json.loads(self.log.read_text().splitlines()[0])
        self.assertEqual(argv[argv.index("--counterparty-key") + 1], "ab" * 32)
        self.assertEqual(argv[argv.index("--checkpoint-key") + 1],
                         "e47a24402b214b9c4eb7819a25f3abc7aa19f8a7911ee884fe94f3f3510c4b31")

    def test_each_card_is_judged_under_its_own_entrys_key_only(self):
        doc = commitment()
        other = dict(doc["history_cards"][0], stream="goose/other",
                     checkpoint_key=doc["history_cards"][0]["checkpoint_key"][:-3] + "AAA")
        nokey = {k: v for k, v in doc["history_cards"][0].items() if k != "checkpoint_key"}
        doc["history_cards"] = sorted(doc["history_cards"] + [other, dict(nokey, stream="goose/keyless")],
                                      key=lambda c: c["stream"])
        self.path.write_text(json.dumps(doc))
        got = staple_verify.verify(self.path, doc["key_id"], STUB)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 3)  # keyless, goose/node's key, goose/other's key
        self.assertEqual(sorted(c.count("--checkpoint-key") for c in calls), [0, 1, 1])
        self.assertEqual(got["report"]["capsule_cli_runs"], 3)
        # With the stub holding a card to its own entry's key, only the keyed cards verify; the keyless one does not.
        os.environ["STUB_KEYED"] = "1"
        self.addCleanup(os.environ.pop, "STUB_KEYED", None)
        keyed = staple_verify.verify(self.path, doc["key_id"], STUB)
        self.assertEqual(keyed["state"], "NOT_CHECKED")
        self.assertEqual(keyed["not_checked"], ["history_card/1 of goose/keyless: checkpoint_key NOT_CHECKED "
                                                "(no checkpoint_key on its entry, or no key given)"])
        self.assertEqual(sorted(s["stream"] for s in got["report"]["staples"]),
                         ["goose/keyless", "goose/node", "goose/other"])

    def test_a_failure_survives_a_later_group_that_gives_no_report(self):
        doc = commitment()
        other = dict(doc["history_cards"][0], stream="goose/other",
                     checkpoint_key=doc["history_cards"][0]["checkpoint_key"][:-3] + "AAA")
        doc["history_cards"] = sorted(doc["history_cards"] + [other], key=lambda c: c["stream"])
        self.path.write_text(json.dumps(doc))
        flaky = self.tmp / "flaky"  # fails the first run it is given (keys sort goose/node's before goose/other's)
        flaky.write_text(f"#!{sys.executable}\nimport os, sys\nn = os.path.exists('{self.tmp}/ran')\n"
                         f"open('{self.tmp}/ran', 'w')\nif n:\n    print('not json')\n    sys.exit(1)\n"
                         f"os.environ['STUB_MODE'] = 'fail'\nos.execv('{STUB}', ['{STUB}'] + sys.argv[1:])\n")
        flaky.chmod(0o755)
        got = staple_verify.verify(self.path, doc["key_id"], flaky)
        self.assertEqual(got["state"], "FAIL")
        self.assertTrue(got["errors"])
        self.assertTrue(any("gave no report" in m for m in got["not_checked"]), got["not_checked"])

    def history_card_2(self, **stub):
        """verify() on a commitment stapling a history_card/2, the stub answering with the STUB_* settings given."""
        doc = commitment()
        doc["history_cards"][0]["derivation"] = "history_card/2"
        self.path.write_text(json.dumps(doc))
        with unittest.mock.patch.dict(os.environ, stub):
            return staple_verify.verify(self.path, doc["key_id"], STUB)

    def test_a_report_of_kind_history_card_1_without_the_digest_property_is_pass(self):
        got = self.history_card_2()  # capsule-cli before #787/#788
        self.assertEqual((got["state"], got["errors"], got["not_checked"]), ("PASS", [], []))
        self.assertEqual(got["report"]["kind"], "history_card/1")
        self.assertTrue(self.log.exists(), "capsule-cli was not run on the /2 staple")

    def test_a_report_of_kind_history_card_2_is_judged_and_kept(self):
        got = self.history_card_2(STUB_KIND="history_card/2", STUB_DIGEST="PASS")
        self.assertEqual((got["state"], got["errors"], got["not_checked"]), ("PASS", [], []))
        self.assertEqual(got["report"]["kind"], "history_card/2")

    def test_a_failing_checkpoint_digest_is_a_failure_under_either_kind(self):
        for kind in ("history_card/2", "history_card/1"):  # /1: capsule-cli's kind for cards that differ
            got = self.history_card_2(STUB_KIND=kind, STUB_DIGEST="FAIL")
            self.assertEqual((got["state"], got["errors"], got["report"]["kind"]),
                             ("FAIL", ["history_card/2 of goose/node: commitment_checkpoint_digest FAIL"], kind))

    def test_a_report_of_another_kind_is_not_checked(self):
        got = self.history_card_2(STUB_KIND="history_card/3")
        self.assertEqual((got["state"], got["report"]), ("NOT_CHECKED", None))
        self.assertIn("does not evaluate it as history_card/1 or history_card/2", got["not_checked"][0])

    def test_a_malformed_stream_still_gives_a_result(self):
        doc = commitment()
        doc["history_cards"][0]["stream"] = []
        self.path.write_text(json.dumps(doc))
        self.assertEqual(staple_verify.verify(self.path, doc["key_id"], STUB)["state"], "NOT_CHECKED")

    def test_a_legacy_commitment_is_not_checked_and_marked_legacy(self):
        doc = commitment()
        doc["profile"] = "evidence-commitment/0"
        self.path.write_text(json.dumps(doc))
        got = staple_verify.verify(self.path, doc["key_id"], STUB)
        self.assertEqual((got["state"], got["legacy"]), ("NOT_CHECKED", True))
        with unittest.mock.patch.dict(os.environ, {"CAPSULE_CLI": str(self.tmp / "absent")}):  # not installed: still legacy
            self.assertTrue(staple_verify.verify(self.path, doc["key_id"])["legacy"])
        self.assertFalse(self.log.exists())

    def test_a_failing_property_is_a_failure(self):
        os.environ["STUB_MODE"] = "fail"
        got = staple_verify.verify(self.path, commitment()["key_id"], STUB)
        self.assertEqual(got["state"], "FAIL")
        self.assertIn("history_card/1 of goose/node: commitment_signature FAIL: the commitment's key_id is not "
                      "the counterparty key you hold", got["errors"])

    def test_a_property_that_cannot_run_is_not_checked(self):
        os.environ["STUB_MODE"] = "nokey"
        got = staple_verify.verify(self.path, commitment()["key_id"], STUB)
        self.assertEqual(got["state"], "NOT_CHECKED")
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["not_checked"], ["history_card/1 of goose/node: checkpoint_key NOT_CHECKED "
                                              "(no checkpoint_key on its entry, or no key given)"])

    def test_no_binary_is_not_checked_and_names_the_setup(self):
        with unittest.mock.patch.dict(os.environ, {"CAPSULE_CLI": str(self.tmp / "absent")}):
            got = staple_verify.verify(self.path, commitment()["key_id"])
        self.assertEqual(got["state"], "NOT_CHECKED")
        self.assertIn("steps/capsule-cli.setup.sh", got["not_checked"][0])
        self.assertIn(staple_verify.pinned_version(), got["not_checked"][0])

    def test_an_unreadable_commitment_is_not_checked(self):
        self.path.write_text("not json")
        self.assertEqual(staple_verify.verify(self.path, "ab" * 32, STUB)["state"], "NOT_CHECKED")

    def test_the_run_names_the_capsule_cli_commit_it_resolved(self):
        self.assertRegex(staple_verify.pinned_version(), r"^[0-9a-f]{40}$")


@unittest.skipUnless(REAL.is_file() or os.environ.get("LOOP_REQUIRE_TOOLS"),
                     f"capsule-cli not installed at {REAL}: run steps/capsule-cli.setup.sh (CI does)")
class RealBinaryTest(unittest.TestCase):
    def test_the_installed_binary_is_the_resolved_commit(self):
        built = (REAL.parent / "capsule-cli.built-from").read_text().split()
        self.assertEqual(built[1], staple_verify.pinned_version())

    def test_the_goose_rehearsals_real_commitments_verify(self):
        for name in ("buyer", "seller"):
            got = staple_verify.verify(REHEARSAL / f"{name}.commitment.json", commitment(name)["key_id"])
            self.assertEqual((got["state"], got["errors"], got["not_checked"]), ("PASS", [], []), name)

    def test_a_real_history_card_2_commitment_verifies(self):
        # A Goose node's published commitment. capsule-cli reports it as history_card/1 before #787, /2 from it.
        got = staple_verify.verify(REHEARSAL / "goose.commitment.json", commitment("goose")["key_id"])
        self.assertEqual((got["state"], got["errors"], got["not_checked"]), ("PASS", [], []))
        self.assertIn(got["report"]["kind"], staple_verify.KINDS)

    def test_a_real_standard_history_staple_verifies(self):
        got = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, STD_KEY)
        self.assertEqual((got["state"], got["errors"], got["not_checked"]), ("PASS", [], []))
        self.assertEqual(got["report"]["verdict"], "ACCEPTED")

    def test_the_published_octets_are_judged_as_they_are_not_reserialised(self):
        # request_binding hashes the request octets: a respaced copy of the same JSON is another request.
        respaced = json.dumps(json.loads(STD_REQUEST), indent=1).encode()
        got = staple_verify.verify_standard(respaced, STD_REPLY, STD_KEY)
        self.assertEqual((got["state"], got["errors"]), ("FAIL", ["standard_history/1: request_binding FAIL"]))

    def test_a_reply_with_its_signature_removed_is_a_failure(self):
        reply = json.loads(STD_REPLY)
        del reply["sig"]
        got = staple_verify.verify_standard(STD_REQUEST, json.dumps(reply).encode(), STD_KEY)
        self.assertEqual(got["state"], "FAIL", got)

    def test_bytes_that_are_not_a_staple_are_a_failure(self):
        for request, reply in ((b"not json", STD_REPLY), (STD_REQUEST, b"{}")):
            got = staple_verify.verify_standard(request, reply, STD_KEY)
            self.assertEqual(got["state"], "FAIL", got)

    def test_a_standard_history_staple_held_under_another_key_is_a_failure(self):
        got = staple_verify.verify_standard(STD_REQUEST, STD_REPLY, "0" * 64)
        self.assertEqual((got["state"], got["errors"]), ("FAIL", ["standard_history/1: responder_trust FAIL"]))

    def test_an_altered_standard_history_staple_is_a_failure(self):
        def flip(text):
            return text[:-1] + ("0" if text[-1] != "0" else "1")
        request, reply = json.loads(STD_REQUEST), json.loads(STD_REPLY)
        nonce = dict(request, nonce="00" * 16)  # another request than the one answered
        sig = dict(reply, sig=flip(reply["sig"]))
        anchor = dict(reply, anchor={"digest": flip(reply["anchor"]["digest"])})
        for name, (req, rep), want in (("nonce", (nonce, reply), "request_binding"), ("signature", (request, sig), "envelope_signature"),
                                       ("anchor", (request, anchor), "anchor_match")):
            got = staple_verify.verify_standard(json.dumps(req).encode(), json.dumps(rep).encode(), STD_KEY)
            self.assertEqual(got["state"], "FAIL", name)
            self.assertIn(f"standard_history/1: {want} FAIL", got["errors"], name)

    def test_another_nodes_key_is_a_failure(self):
        got = staple_verify.verify(REHEARSAL / "buyer.commitment.json", commitment("seller")["key_id"])
        self.assertEqual(got["state"], "FAIL")

    def test_a_card_altered_after_signing_is_a_failure(self):
        doc = commitment()
        card = json.loads(base64.b64decode(doc["history_cards"][0]["bytes"]))
        card["anchor"]["digest"] = card["anchor"]["digest"][:-1] + ("0" if card["anchor"]["digest"][-1] != "0" else "1")
        doc["history_cards"][0]["bytes"] = base64.b64encode(json.dumps(card).encode()).decode()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "commitment.json"
            path.write_text(json.dumps(doc))
            got = staple_verify.verify(path, doc["key_id"])
        self.assertEqual(got["state"], "FAIL")


class ReaderChoiceTest(unittest.TestCase):
    """Which capsulectl reads a commitment's cards: by the interop version each reply was written under."""

    def setUp(self):
        env = unittest.mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CAPSULE_CLI", None)
        built = unittest.mock.patch.object(staple_verify, "binary", return_value=Path("/built/capsulectl"))
        built.start()
        self.addCleanup(built.stop)

    def test_a_new_card_is_read_by_the_built_capsulectl(self):
        exe, reader, why = staple_verify.reader_for([{"profile": "evidence-interop/3"}] * 2)
        self.assertEqual((exe, reader, why), (Path("/built/capsulectl"), None, None))

    def test_an_older_card_and_one_naming_no_version_are_read_by_the_older_reader(self):
        old = staple_verify.older_reader.Reader(Path("/old/capsulectl"), "/old", "evidence-interop/0")
        for reply in ({"profile": "evidence-interop/0"}, {"profile": "evidence-interop/1"}, {}, None):
            with unittest.mock.patch.object(staple_verify.older_reader, "choose", return_value=old):
                self.assertEqual(staple_verify.reader_for([reply]), (old.core, old, None), reply)

    def test_cards_that_need_different_readers_are_not_checked(self):
        exe, reader, why = staple_verify.reader_for([{"profile": "evidence-interop/3"}, {"profile": "evidence-interop/0"}])
        self.assertIsNone(exe)
        self.assertIn("different interop versions", why)

    def test_a_missing_older_reader_is_not_checked_and_says_how_to_get_it(self):
        missing = staple_verify.older_reader.Missing("no reader: run steps/older-reader.setup.sh")
        with unittest.mock.patch.object(staple_verify.older_reader, "choose", side_effect=missing):
            exe, _, why = staple_verify.reader_for([{"profile": "evidence-interop/0"}])
        self.assertIsNone(exe)
        self.assertIn("older-reader.setup.sh", why)

    def test_a_card_left_unread_for_want_of_a_reader_is_recorded(self):
        self.addCleanup(staple_verify.absent.clear)
        staple_verify.absent.clear()
        missing = staple_verify.older_reader.Missing("run steps/older-reader.setup.sh")
        with unittest.mock.patch.object(staple_verify.older_reader, "choose", side_effect=missing):
            staple_verify.reader_for([{}])
        self.assertEqual(staple_verify.absent, ["run steps/older-reader.setup.sh"])

    def test_an_injected_binary_reads_everything(self):
        self.assertEqual(staple_verify.reader_for([{}], "/stub"), ("/stub", None, None))


if __name__ == "__main__":
    unittest.main()
