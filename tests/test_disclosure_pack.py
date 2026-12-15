"""The disclosure-pack/0 readers, on evidencebook's shared vectors.

tests/fixtures/disclosure-pack/ is evidencebook testdata/disclosure-pack/ at
1cd815ad61e13f20c76f57c32200c552500428ec, byte for byte (README.md and generate.py left there).
"""
import importlib.machinery
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "steps"))
sys.path.insert(0, str(ROOT / "site"))
sys.path.insert(0, str(ROOT / "scripts"))
import disclosure_pack  # noqa: E402
import watch  # noqa: E402

VECTORS = ROOT / "tests" / "fixtures" / "disclosure-pack"


def load_step(name):
    loader = importlib.machinery.SourceFileLoader("pack_" + name.replace("-", "_"), str(ROOT / "steps" / name))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


step07 = load_step("07-ask")
step12 = step07.step12


def vector(name):
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


MEMBERS = vector("members.json")
VALID = {r["name"]: r["member"] for r in MEMBERS["valid"]}
STRANGER = ["checkpoints", "checkpoint_range", "history_card/1", "history_card/2"]


def sharing(member):
    return watch.sharing({"profile": "disclosure-policy/0", "policy": member})


def terms(member):
    doc = {"answers": {"subjects": ["checkpoints"], "derivations": ["history_card/2"]}}
    return step12.signed_terms(doc, json.dumps({"policy": member}).encode())


class VectorTest(unittest.TestCase):
    def test_every_valid_member_is_read(self):
        for name, member in VALID.items():
            with self.subTest(name):
                self.assertIsNone(disclosure_pack.refusal(member))
                self.assertEqual(sharing(member).get("stranger_safe"), member["tiers"]["stranger"]["answers"])
                # A judged row may refuse what the tier lists, and the view says so beside a list that names something.
                self.assertEqual(sharing(member).get("stranger_may_be_refused"),
                                 True if member["judged"] and member["tiers"]["stranger"]["answers"] else None)
                self.assertEqual(terms(member)["stranger_safe"], member["tiers"]["stranger"]["answers"])

    def test_every_refused_member_is_refused_by_each_reader(self):
        for row in MEMBERS["refused"]:
            with self.subTest(row["name"]):
                self.assertTrue(disclosure_pack.is_pack(row["member"]))
                self.assertIsNotNone(disclosure_pack.refusal(row["member"]))
                self.assertIsNone(sharing(row["member"]))
                self.assertIsNone(terms(row["member"]))

    def test_malformed_values_are_refused_not_raised(self):
        base = VALID["node default"]
        for member in ({"profile": None}, {**base, "tiers": []}, {**base, "private": [{}]},
                       {**base, "judged": [[]]}, {**base, "max_request_bytes": True},
                       {**base, "settings": {"a": [{"b": 2**53}]}},
                       {**base, "tiers": {**base["tiers"], "stranger": {"answers": [[]], "budget": {}}}}):
            with self.subTest(member=member):
                self.assertIsNotNone(disclosure_pack.refusal(member))


# What site/watch.py gave for each of today's shapes before it read disclosure-pack/0.
MESH = {"adjudications": "deliver_to_subjects", "exchange_corroboration": True, "history_segments": "counterparties",
        "record_at_completion": "counterparty", "standard_history": False, "stranger_safe": STRANGER}
BEFORE = {
    "mesh plugin default": MESH,
    "mesh plugin, all off": {**MESH, "adjudications": "off", "exchange_corroboration": False,
                             "history_segments": "off", "record_at_completion": "off"},
    "capsule-cli": {"stranger_safe": ["history_card/2"]},
    "capsule-cli with the deal half": {"share_deal_half": "counterparty", "stranger_safe": ["history_card/2"]},
    "goose example": {"stranger_safe": ["history_card/2"]},
}


class WatchTest(unittest.TestCase):
    def test_todays_shapes_read_as_before(self):
        for row in vector("shapes.json"):
            with self.subTest(row["name"]):
                self.assertEqual(sharing(row["policy"]), BEFORE.get(row["name"], {}))

    def test_a_person_default(self):
        self.assertEqual(sharing(VALID["person default"]),
                         {"adjudications": "when_asked", "exchange_corroboration": False,
                          "history_segments": "counterparties", "share_deal_half": "counterparty",
                          "stranger_safe": STRANGER})  # standard_history/5 has no true line in the view

    def test_each_setting_comes_from_its_tier(self):
        member = json.loads(json.dumps(VALID["node default"]))
        tiers = member["tiers"]
        tiers["counterparty"]["answers"] = []
        tiers["identified"]["answers"] = []
        self.assertEqual(sharing(member), {"adjudications": "off", "exchange_corroboration": False,
                                           "history_segments": "off", "stranger_safe": STRANGER})

    def test_service_history_is_off_for_others_only_when_a_counterparty_gets_it(self):
        # The view's "off" line says the other side of an exchange gets it, so a pack that gives it to neither says nothing.
        member = json.loads(json.dumps(VALID["node default"]))
        member["tiers"]["identified"]["answers"] = []
        self.assertNotIn("standard_history", sharing(member))
        for digest in disclosure_pack.SERVICE_HISTORY:
            member["tiers"]["counterparty"]["answers"] = [digest]
            self.assertIs(sharing(member)["standard_history"], False)

    def test_what_only_a_signing_requester_gets_is_drawn_as_that_and_not_as_open_to_anyone(self):
        out = sharing(VALID["known definition digests"])
        self.assertEqual((out["standard_history"], out["exchange_corroboration"]),
                         ("signed_requesters", "signed_requesters"))
        member = json.loads(json.dumps(VALID["node default"]))
        member["tiers"]["identified"]["answers"] = [disclosure_pack.EXCHANGE_CORROBORATION]
        out = sharing(member)
        self.assertEqual(out["exchange_corroboration"], "signed_requesters")
        self.assertNotIn("standard_history", out)  # standard_history/5 and unknown digests have no line in the view
        for digest in disclosure_pack.SERVICE_HISTORY:
            member["tiers"]["identified"]["answers"] = [digest]
            self.assertEqual(sharing(member)["standard_history"], "signed_requesters")
            self.assertIs(sharing(member)["exchange_corroboration"], False)

    def test_596_adjudications_are_when_asked_where_the_counterparty_tier_lists_them(self):
        member = json.loads(json.dumps(VALID["node default"]))
        self.assertEqual(sharing(member)["adjudications"], "when_asked")
        member["tiers"]["counterparty"]["answers"] = ["record"]
        self.assertEqual(sharing(member)["adjudications"], "off")

    def test_596_a_refusable_stranger_list_is_flagged_only_when_it_names_something(self):
        member = json.loads(json.dumps(VALID["a judged row"]))
        self.assertIs(sharing(member)["stranger_may_be_refused"], True)
        member["tiers"]["stranger"]["answers"] = []
        out = sharing(member)  # the view refuses the flag beside an empty list
        self.assertEqual((out["stranger_safe"], "stranger_may_be_refused" in out), ([], False))

    def test_what_the_tiers_do_not_state_is_left_out(self):
        member = json.loads(json.dumps(VALID["node default"]))
        member["tiers"]["identified"]["answers"] = ["ab" * 32]  # a definition the build does not know
        member["tiers"]["counterparty"]["answers"] = ["correlation"]
        out = sharing(member)
        for absent in ("standard_history", "history_segments", "record_at_completion", "share_deal_half"):
            self.assertNotIn(absent, out)

    def test_a_signed_pack_file_is_read(self):
        for path in sorted((VECTORS / "digests").glob("*.json")):
            with self.subTest(path.name):
                self.assertIsNotNone(watch.sharing(json.loads(path.read_text())))

    def test_no_policy_and_a_refused_pack_draw_no_page(self):
        commitment = {"issued_at": "2026-12-01T00:00:00Z", "history_cards": [{"stream": "s", "bytes": ""}]}
        why = lambda doc: [w for _, _, _, w in watch.history_pages("5" * 64, commitment, doc)]  # noqa: E731
        self.assertEqual(why(None), ["nopolicy"])
        self.assertEqual(why({"profile": "disclosure-policy/0", "policy": {"profile": "disclosure-pack/1"}}),
                         ["policy"])


class Step07PolicyTest(unittest.TestCase):
    ADV = {"subjects": ["checkpoints", "checkpoint_range"], "derivations": ["history_card/1", "standard_history/5"],
           "policy": VALID["person default"]}

    def test_a_pack_answers_a_stranger_what_its_stranger_tier_lists(self):
        safe = lambda r: step07.stranger_safe(r, self.ADV)  # noqa: E731
        self.assertTrue(safe({"subject": {"checkpoints": None}}))
        self.assertTrue(safe({"subject": {"checkpoint_range": {}}}))
        self.assertTrue(safe({"subject": {"checkpoints": None}, "derivation": "history_card/2"}))
        # Advertised by the commitment, but listed to the identified tier only.
        self.assertFalse(safe({"subject": {"checkpoints": None}, "derivation": "standard_history/5"}))
        self.assertFalse(safe({"subject": {"full_history": None}, "derivation": "history_card/1"}))
        self.assertFalse(safe({"subject": {"exchange": "a" * 64}}))


# The checker's results (the shared check cases), as step 07 reads them from a sealed refusal.
class CheckerResultTest(unittest.TestCase):
    REQUEST, REPLY = "1" * 64, "2" * 64

    def judge(self, check, retained="3" * 64):
        statement = {"commitment": {"policy_digest": retained}} if retained else {}
        return step07.judge_checker_result(check, statement, self.REQUEST, self.REPLY)

    def mismatch(self, **over):
        return {"status": "MISMATCH", "why": "w",
                "finding": {"finding": "policy_mismatch", "policy_digest": "3" * 64,
                            "request_digest": self.REQUEST, "refusal_digest": self.REPLY, **over}}

    def test_every_shared_case_reads_as_its_expected_status(self):
        for case in vector("check-cases.json")["cases"]:
            with self.subTest(case["name"]):
                retained = (case.get("retained") or {}).get("policy_digest")
                check = {"status": case["expect"], "why": "w"}
                if case["expect"] == "MISMATCH":
                    check = self.mismatch(**case["finding"])
                errs, notes = self.judge(check, retained)
                self.assertEqual(len(errs), 1 if case["expect"] == "MISMATCH" else 0, errs)
                self.assertEqual(len(notes), 1 if case["expect"] == "NOT_CHECKED" else 0, notes)

    def test_a_mismatch_names_its_three_digests(self):
        errs, _ = self.judge(self.mismatch())
        self.assertEqual(errs, ["policy_mismatch: the node refused what its policy answers this asker (policy " + "3" * 64
                                + ", request " + self.REQUEST + ", refusal " + self.REPLY + ")"])

    def test_each_digest_is_held_to_the_sealed_records(self):
        for what in ("policy", "request", "refusal"):
            with self.subTest(what):
                errs, _ = self.judge(self.mismatch(**{f"{what}_digest": "f" * 64}))
                self.assertEqual(len(errs), 1, errs)  # the inconsistency, not a claim that the node broke its policy
                self.assertIn(f"finding names {what} {'f' * 64}", errs[0])

    def test_a_digest_that_is_not_a_sha256_is_refused_even_when_both_sides_agree(self):
        errs, _ = self.judge(self.mismatch(policy_digest="x"), retained="x")
        self.assertIn("finding names policy x", errs[0])

    def test_a_mismatch_with_no_retained_policy_fails(self):
        errs, _ = self.judge(self.mismatch(), retained=None)
        self.assertTrue(any("the sealed request retains none" in e for e in errs), errs)

    def test_a_mismatch_without_its_finding_and_a_finding_without_a_mismatch_fail(self):
        self.assertIn("no policy_mismatch finding", self.judge({"status": "MISMATCH", "why": "w"})[0][0])
        self.assertIn("carries a finding", self.judge({**self.mismatch(), "status": "MATCH"})[0][0])
        self.assertIn("no status the step knows", self.judge({"status": "PERHAPS", "finding": {}})[0][0])

    def test_the_sealed_reason_is_held_to_the_signed_refusal_not_the_unsigned_verification(self):
        extract = {"outcomes": [{"header": {"statement": {"verification": {"reason": "request_malformed"}}}}]}
        with tempfile.TemporaryDirectory() as tmp:
            reply = Path(tmp) / "reply.json"
            unsigned = {"state": "refusal", "reason": "request_malformed"}
            reply.write_text(json.dumps({"answer": {"reason": "policy_declined"}, "verification": unsigned}))
            self.assertIn("the signed refusal gives the reason policy_declined", step07.reason_differs(extract, reply))
            reply.write_text(json.dumps({"answer": {"reason": "request_malformed"}, "verification": unsigned}))
            self.assertIsNone(step07.reason_differs(extract, reply))
            reply.write_text(json.dumps({"verification": unsigned}))
            self.assertIn("no signed refusal reason", step07.reason_differs(extract, reply))

    def test_which_shape_a_sealed_check_is(self):
        shape = step07.checker_shape
        digest = "3" * 64
        for status in ("MATCH", "NOT_CHECKED", "MISMATCH"):
            self.assertTrue(shape({"status": status, "why": "w", "policy_digest": digest, "checker": "policy_check/0"}))
        self.assertTrue(shape({"status": "NOT_CHECKED", "why": "no commitment held for the peer",
                               "checker": "policy_check/0"}))
        self.assertTrue(shape(self.mismatch()))
        # What released plugins seal.
        self.assertFalse(shape({"status": "MISMATCH", "why": "w", "policy_digest": digest}))
        self.assertFalse(shape({"status": "NOT_CHECKED", "why": "no commitment held for the peer"}))
        self.assertFalse(shape({"state": "MISMATCH"}))


if __name__ == "__main__":
    unittest.main()
