"""Step 03 Advertise: the commitment is published, fetched back and verified; the CI check refuses counts.

Fixtures: tests/fixtures/step03/ (made by its make_fixtures.py). The keys there are TEST keys.
Run: python3 -B -m unittest tests.test_step03_advertise -v
"""
import base64
import hashlib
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
sys.path.insert(0, str(ROOT / "tests"))
import staple_stub  # noqa: E402

# The pinned capsule-cli is a stub for this module; tests/test_staple_verify.py runs the real one.
setUpModule, tearDownModule = staple_stub.module_hooks()
FIXTURES = ROOT / "tests" / "fixtures" / "step03"
POPULATION = FIXTURES / "population" / "rehearsal"
ALICE_KEY = POPULATION / "keys" / "alice" / "node-key.pem"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "steps"))
import check_commitment as cc  # noqa: E402
import finding  # noqa: E402

TOOLS = shutil.which("openssl") and shutil.which("git")
SKIP_WHY = "SKIPPED LOUDLY: step 03 signs and verifies with the openssl command and publishes with git; one is missing"


def load_step(name="03-advertise"):
    loader = importlib.machinery.SourceFileLoader("step_" + name.replace("-", "_"), str(ROOT / "steps" / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def alice_node_id():
    pem = (POPULATION / "keys" / "alice" / "node-key.pub.pem").read_text()
    return cc.key_id_of(cc.spki_from_pem(pem))


def on_alice(change):
    """A publish hook applying change(commitment_path, policy_path) to alice's files only."""
    node_id = alice_node_id()

    def hook(carrier):
        tree = carrier / "nodes" / "commitments"
        path = tree / f"{node_id}.json"
        if path.exists() and not getattr(hook, "done", False):
            hook.done = True
            change(path, tree / "policies" / f"{node_id}.json")
    return hook


def add_record_count(path, _policy):
    doc = json.loads(path.read_text())
    doc["record_count"] = 12
    path.write_text(json.dumps(cc.sign(doc, ALICE_KEY), indent=2))  # re-signed: only the count is wrong


def flip_signature_byte(path, _policy):
    doc = json.loads(path.read_text())
    raw = bytearray(cc.unb64url(doc["sig"]["value"]))
    raw[0] ^= 0x01
    doc["sig"]["value"] = cc.b64url(bytes(raw))
    path.write_text(json.dumps(doc, indent=2))


def alter_policy(_path, policy):
    doc = json.loads(policy.read_text())
    doc["policy"]["stranger_safe"] = ["checkpoints", "history_card/1", "selections"]
    policy.write_text(json.dumps(doc, indent=2))  # the commitment's digest no longer matches


@unittest.skipUnless(TOOLS, SKIP_WHY)
class StepTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.step = load_step()

    def run_step(self, hook=None):
        self.step.PUBLISH_HOOK = hook
        out = self.tmp / "findings" / "03-advertise"
        self.assertEqual(self.step.main(["--population", str(POPULATION), "--out", str(out)]), 0)
        return json.loads((out / "finding.json").read_text()), out

    def nodes(self, out):
        return {n["name"]: n for n in json.loads((out / "verification.json").read_text())["nodes"]}

    def test_rehearsal_passes_and_the_finding_checks(self):
        f, out = self.run_step()
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertEqual(finding.check(out.parent), [])
        nodes = self.nodes(out)
        self.assertEqual({n["result"] for n in nodes.values()}, {"PASS"})
        self.assertIn("HEAD:nodes/commitments/", nodes["alice"]["carrier"])
        self.assertEqual(nodes["alice"]["inputs"], "advertise/alice")
        self.assertEqual(nodes["bob"]["inputs"], "stand-in")
        # The staple's signature and the checkpoint are outside the assertion: named in detail, never passed.
        self.assertEqual(f["not_checked"], [])
        # alice's commitment is an evidence-commitment/0, which capsule-cli takes no keys for; bob's staple is a stand-in.
        self.assertEqual([w.split(" is not verified")[0] for w, _ in finding.gaps(f["detail"])],
                         ["the stapled history_card/1 signature (alice)", "the stapled history_card/1 signature (bob)"])
        self.assertEqual({i for _, i in finding.gaps(f["detail"])}, {"evidence-network/loop#410"})
        self.assertIn("evidence-commitment/1 only", f["detail"])
        self.assertIn("a rehearsal stand-in in an evidence-commitment/0", f["detail"])
        # A stand-in staple is the /0 gap, owned by loop#410 (the closed plugin issue #266 owns nothing now).
        self.assertNotIn("staple-reader", f["pinned"])
        self.assertIn(f"The stapled checkpoint of alice, bob: {self.step.CHECKPOINT_BY_DESIGN}.", f["detail"])
        self.assertIn("its signature is not verified here, by design", f["detail"])
        self.assertIn("The staple of bob is a rehearsal stand-in.", f["detail"])
        # The bytes fetched back are the bytes in the carrier bundle's HEAD.
        repo = self.tmp / "clone"
        subprocess.run(["git", "-c", "advice.detachedHead=false", "clone", "-q", str(out / "carrier.bundle"), str(repo)], check=True)
        path = f"nodes/commitments/{alice_node_id()}.json"
        shown = subprocess.run(["git", "-C", str(repo), "show", f"HEAD:{path}"], capture_output=True, check=True).stdout
        self.assertEqual(shown, (out / "alice.commitment.json").read_bytes())
        doc = json.loads(shown)
        self.assertEqual(doc["human_gated"], True)
        self.assertEqual(doc["answers_within"], "PT24H")
        self.assertEqual(cc.verify(doc, lambda uri: (out / "alice.policy.json").read_bytes()), ([], []))

    def test_planted_record_count_is_refused(self):
        f, out = self.run_step(on_alice(add_record_count))
        self.assertEqual(f["result"], "FAIL")
        alice = self.nodes(out)["alice"]
        self.assertIn("record_count: a key named as a count; a commitment carries no counts", alice["errors"])
        self.assertNotIn("signature does not verify under spki", alice["errors"])
        self.assertEqual(self.nodes(out)["bob"]["result"], "PASS")
        self.assertEqual(finding.check(out.parent), [])

    def test_planted_flipped_signature_byte_fails(self):
        f, out = self.run_step(on_alice(flip_signature_byte))
        self.assertEqual(f["result"], "FAIL")
        self.assertEqual(self.nodes(out)["alice"]["errors"], ["signature does not verify under spki"])
        self.assertEqual(finding.check(out.parent), [])
        # bob passed, so the run lists what it did not verify of bob's checkpoint.
        self.assertIn({"what": "bob: the stapled checkpoint attestation verifies",
                       "why": "its bytes are not empty and match the committed digest; its signature is not verified "
                              "here, by design: AAC carriers v0 reads it for nothing else, a checkpoint_key the same "
                              "commitment names is one its signer chose, which binds nothing, and checkpoint trust is the "
                              "asker's admission pack's (section 7)",
                       "issue": "evidence-network/loop#619"}, f["not_checked"])

    def verified_as(self, **got):
        """Run the step with scripts/staple_verify.verify answering `got` for every real (not stand-in) staple."""
        base = {"state": "PASS", "errors": [], "not_checked": [], "outside": [], "report": {"staples": []}, "legacy": False,
                "by": "capsulectl stub"}
        return unittest.mock.patch.object(self.step.sv_, "verify", return_value={**base, **got})

    def test_a_staple_the_pinned_verifier_refuses_fails_the_node(self):
        with self.verified_as(state="FAIL", errors=["history_card/1 of x: commitment_signature FAIL: planted"]):
            f, out = self.run_step()
        self.assertEqual(f["result"], "FAIL")
        alice = self.nodes(out)["alice"]
        self.assertEqual((alice["result"], alice["errors"]), ("FAIL", ["history_card/1 of x: commitment_signature FAIL: planted"]))
        self.assertTrue((out / "alice.staple-verify.json").is_file())
        self.assertEqual(finding.check(out.parent), [])

    def test_a_verified_staple_is_a_sentence_and_pins_capsule_cli(self):
        with self.verified_as():
            f, out = self.run_step()
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertIn("The stapled history_card/1 of alice verifies with capsulectl ", f["detail"])
        self.assertEqual([w.split(" is not verified")[0] for w, _ in finding.gaps(f["detail"])],
                         ["the stapled history_card/1 signature (bob)"])  # bob's is a stand-in
        self.assertIn("staple-reader", f["pinned"])
        self.assertIn("no stapled history card fails its checks", f["asserts"])
        self.assertEqual(finding.check(out.parent), [])

    def test_a_card_that_cannot_be_checked_stays_not_checked(self):
        why = "history_card/1 of x: checkpoint_key NOT_CHECKED (no checkpoint_key on its entry, or no key given)"
        with self.verified_as(state="NOT_CHECKED", not_checked=[why]):
            f, out = self.run_step()
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertIn(why, f["detail"])
        # Every unchecked history_card/1 staple signature, /0 stand-in or not, is owned by loop#410.
        self.assertEqual({w.split(" is not verified")[0]: i for w, i in finding.gaps(f["detail"])},
                         {"the stapled history_card/1 signature (alice)": "evidence-network/loop#410",
                          "the stapled history_card/1 signature (bob)": "evidence-network/loop#410"})
        self.assertIn("staple-reader", f["pinned"])  # it ran, and gave a report

    def test_planted_policy_digest_mismatch_fails(self):
        f, out = self.run_step(on_alice(alter_policy))
        self.assertEqual(f["result"], "FAIL")
        self.assertEqual(self.nodes(out)["alice"]["errors"],
                         ["lcap.policy_digest is not the sha256 of the policy bytes at lcap.policy_uri"])
        self.assertEqual(finding.check(out.parent), [])


def staple_parts(key_id):
    """A standard_history/1 staple as evidencebook's Book.Staple builds it: (request bytes, reply bytes)."""
    request = json.dumps({"derivation": "standard_history/1", "subject": {"full_history": None},
                          "nonce": "00" * 16, "profile": "evidence-interop/0"}, sort_keys=True).encode()
    artifact = b'{"standard_history":"test"}'
    reply = json.dumps({"profile": cc.STAPLE_PROFILES[0], "derivation": "standard_history/1", "responder": key_id,
                        "request_digest": hashlib.sha256(request).hexdigest(), "artifact": cc.b64url(artifact),
                        "artifact_digest": hashlib.sha256(artifact).hexdigest(), "sig": "test"},
                       sort_keys=True).encode()
    return request, reply


def cbor(v):
    """The little CBOR a checkpoint statement needs: unsigned ints, byte and text strings, arrays, maps."""
    def head(major, n):
        return bytes([major << 5 | n]) if n < 24 else bytes([major << 5 | 25]) + n.to_bytes(2, "big")
    if isinstance(v, int):
        return head(0, v)
    if isinstance(v, (bytes, str)):
        raw = v.encode() if isinstance(v, str) else v
        return head(2 if isinstance(v, bytes) else 3, len(raw)) + raw
    if isinstance(v, list):
        return head(4, len(v)) + b"".join(map(cbor, v))
    return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())


def statement_of(log):
    """A checkpoint statement (COSE_Sign1) of `log`; its signature is junk, as nothing here reads it."""
    return b"\xd2" + cbor([cbor({4: b"k" * 32, 15: {1: log, 2: log}}), {}, b"", b""])


def goose_commitment(key_pem, out_dir, standard=None, checkpoint=None, stream="goose/node"):
    """A /1 commitment as G1's loop_advertise writes it (node book goose/node, community goose), signed by key_pem,
    with its signed policy: {commitment, policy} paths under out_dir. TEST keys only. `standard` is a function
    (request, reply) -> (request, reply) applied to the staple parts after the member's digests are taken from
    the originals: the commitment then names a standard_history staple and the paths carry the (altered) bytes."""
    spki = cc.spki_from_pem(Path(str(key_pem).replace("node-key.pem", "node-key.pub.pem")).read_text())
    key_id = cc.key_id_of(spki)
    statement = checkpoint or b"goose node book checkpoint statement"
    artifact = json.dumps({"evidence_stream": stream, "history": []}, separators=(",", ":")).encode()
    card = json.dumps({"profile": cc.STAPLE_PROFILES[0], "subject": {"full_history": None}, "derivation": "history_card/1",
                       "anchor": {"digest": hashlib.sha256(statement).hexdigest()}, "responder": key_id,
                       "artifact_digest": hashlib.sha256(artifact).hexdigest(), "artifact": cc.b64url(artifact),
                       "issued_at": "2026-11-01T00:00:00Z", "sig": "test"}, sort_keys=True).encode()
    policy = cc.sign({"profile": cc.POLICY_PROFILE, "key_id": key_id,
                      "policy": {"stranger_safe": ["history_card/1"], "share_deal_half": "counterparty"}}, key_pem)
    policy_bytes = (json.dumps(policy, indent=2, sort_keys=True) + "\n").encode()
    b64 = lambda raw: base64.b64encode(raw).decode()
    member = {}
    paths = {}
    if standard is not None:
        request, reply = staple_parts(key_id)
        member = {"standard_history": {"derivation": "standard_history/1",
                                       "request_sha256": hashlib.sha256(request).hexdigest(),
                                       "reply_sha256": hashlib.sha256(reply).hexdigest()}}
        request, reply = standard(request, reply)
        out_dir.mkdir(parents=True, exist_ok=True)
        for part, raw in (("request", request), ("reply", reply)):
            if raw is not None:
                (out_dir / f"standard_history.{part}.json").write_bytes(raw)
                paths[f"standard_history_{part}"] = str(out_dir / f"standard_history.{part}.json")
    doc = cc.sign({
        "profile": cc.PROFILE_1, "node_id": key_id, "key_id": key_id, "spki": b64(spki),
        "issued_at": "2026-11-01T00:00:00Z",
        "ask": {"endpoint": "book:goose/node", "bindings": ["evidencebook/respond"]},
        "answers": {"subjects": ["full_history"], "derivations": ["history_card/1"]},
        "lcap": {"policy_digest": hashlib.sha256(policy_bytes).hexdigest(), "policy_uri": f"policies/{key_id}.json",
                 "predicate_classes": ["performed:counterparty_half"]},
        "checkpoint": {"sha256": hashlib.sha256(statement).hexdigest(), "bytes": b64(statement)},
        "human_gated": True, "answers_within": "PT24H",
        "history_cards": [{"stream": stream, "community": "goose", "derivation": "history_card/1",
                           "sha256": hashlib.sha256(card).hexdigest(), "bytes": b64(card)}],
        **member,
    }, key_pem)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "commitment.json").write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    (out_dir / "policy.json").write_bytes(policy_bytes)
    return {"commitment": str(out_dir / "commitment.json"), "policy": str(out_dir / "policy.json"), **paths}


@unittest.skipUnless(TOOLS, SKIP_WHY)
class NodeSignedTest(unittest.TestCase):
    """The Goose rehearsal (scripts/goose_rehearsal.py): a node's commitment is the one it signed, published as is."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.step = load_step()
        shutil.copytree(FIXTURES / "population", self.tmp / "population")
        self.pop = self.tmp / "population" / "rehearsal"
        self.keys = self.pop / "keys"

    def run_with(self, signed, rev=None):
        doc = json.loads((self.pop / "population.json").read_text())
        doc["goose"] = {"commitments": signed, "rev": rev or finding.pins()["goose-g1"][1]}
        (self.pop / "population.json").write_text(json.dumps(doc))
        out = self.tmp / "findings" / "03-advertise"
        self.assertEqual(self.step.main(["--population", str(self.pop), "--out", str(out)]), 0)
        nodes = {n["name"]: n for n in json.loads((out / "verification.json").read_text())["nodes"]}
        return json.loads((out / "finding.json").read_text()), nodes, out

    def test_the_node_signed_commitment_is_published_byte_for_byte_and_passes(self):
        signed = goose_commitment(self.keys / "alice" / "node-key.pem", self.tmp / "alice-signed")
        f, nodes, out = self.run_with({"alice": signed})
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertEqual(finding.check(out.parent), [])
        self.assertEqual(nodes["alice"]["inputs"], "signed by the node")
        self.assertIn("never the harness", nodes["alice"]["signed_by"])
        self.assertEqual((out / "alice.commitment.json").read_bytes(), Path(signed["commitment"]).read_bytes())
        self.assertEqual([c["stream"] for c in nodes["alice"]["history_cards"]], ["goose/node"])
        self.assertEqual(nodes["bob"]["inputs"], "stand-in")  # a node without one is signed by the harness as before
        # The Goose rehearsal's commitments are G1's: the finding pins goose-g1, and the key they must be under is kept.
        self.assertEqual(sorted(f["pinned"]), ["goose-g1", "staple-reader"])
        self.assertIn("alice.node-key.pub.pem", [x["path"] for x in f["proof"]])
        self.assertEqual((out / "alice.node-key.pub.pem").read_bytes(),
                         (self.keys / "alice" / "node-key.pub.pem").read_bytes())

    def staple_run(self, standard):
        signed = goose_commitment(self.keys / "alice" / "node-key.pem", self.tmp / "alice-signed", standard)
        return self.run_with({"alice": signed})

    def refusals(self, standard):
        f, nodes, _ = self.staple_run(standard)
        self.assertEqual(f["result"], "FAIL")
        return nodes["alice"]["errors"]

    def test_a_standard_history_staple_is_checked_when_its_bytes_are_published(self):
        f, nodes, out = self.staple_run(lambda req, rep: (req, rep))
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertEqual(nodes["alice"]["errors"], [])
        self.assertTrue(nodes["alice"]["standard_history"]["bytes_checked"])
        self.assertIn("checked from the published bytes", f["detail"])
        self.assertEqual(finding.check(out.parent), [])
        self.assertTrue((out / "alice.standard_history.reply.json").is_file())

    def test_a_standard_history_staple_is_verified_with_capsule_cli_and_the_detail_says_so(self):
        f, nodes, out = self.staple_run(lambda req, rep: (req, rep))
        self.assertTrue(nodes["alice"]["standard_history"]["verified"])
        self.assertEqual(nodes["alice"]["standard_verify"]["state"], "PASS")
        self.assertIn("standard_history/1 staple of alice verifies with capsulectl ", f["detail"])
        self.assertNotIn("CheckStaple", f["detail"])
        self.assertTrue((out / "alice.standard-verify.json").is_file())
        self.assertEqual(finding.check(out.parent), [])

    def test_a_standard_history_staple_capsule_cli_fails_is_refused(self):
        with unittest.mock.patch.dict("os.environ", {"STUB_MODE": "fail"}):
            errs = self.refusals(lambda req, rep: (req, rep))
        self.assertIn("standard_history/1: envelope_signature FAIL", errs)

    def test_a_standard_history_staple_without_capsule_cli_passes_and_says_it_is_not_verified(self):
        with unittest.mock.patch.dict("os.environ", {"CAPSULE_CLI": "/nonexistent/capsulectl", "LOOP_TOOLS": "/nonexistent"}):
            f, nodes, out = self.staple_run(lambda req, rep: (req, rep))
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertFalse(nodes["alice"]["standard_history"]["verified"])
        self.assertIn("its signature, anchor and nonce are not verified", f["detail"])
        self.assertEqual(finding.check(out.parent), [])

    def test_a_standard_history_property_capsule_cli_does_not_find_present_is_refused(self):
        with unittest.mock.patch.dict("os.environ", {"STUB_MODE": "notpresent"}):
            errs = self.refusals(lambda req, rep: (req, rep))
        self.assertIn("standard_history/1: envelope_signature NOT_PRESENT", errs)

    def test_a_standard_history_without_bytes_passes_and_says_the_staple_is_not_checked(self):
        f, nodes, out = self.staple_run(lambda req, rep: (None, None))
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertFalse(nodes["alice"]["standard_history"]["bytes_checked"])
        self.assertIn("the bytes were not published", f["detail"])
        self.assertEqual(finding.check(out.parent), [])

    def test_one_published_part_without_the_other_is_refused_by_name(self):
        for standard in (lambda req, rep: (req, None), lambda req, rep: (None, rep)):
            errs = self.refusals(standard)
            self.assertEqual([e.split(":")[0] for e in errs], [cc.STD_BYTES])
            self.assertIn("both parts are needed", errs[0])

    def test_the_cli_reads_the_staple_beside_the_commitment(self):
        signed = goose_commitment(ALICE_KEY, self.tmp / "cli", lambda req, rep: (req, rep))
        doc = json.loads(Path(signed["commitment"]).read_text())
        beside = self.tmp / "carrier"
        (beside / "standard_history").mkdir(parents=True)
        (beside / "policies").mkdir()
        shutil.copy(signed["commitment"], beside / f"{doc['node_id']}.json")
        shutil.copy(signed["policy"], beside / "policies" / f"{doc['node_id']}.json")
        for part in ("request", "reply"):
            shutil.copy(signed[f"standard_history_{part}"], beside / "standard_history" / f"{doc['node_id']}.{part}.json")
        self.assertEqual(cc.check_file(beside / f"{doc['node_id']}.json"), ([], []))
        (beside / "standard_history" / f"{doc['node_id']}.reply.json").write_bytes(b"{}")
        errs, _ = cc.check_file(beside / f"{doc['node_id']}.json")
        self.assertEqual([e.split(":")[0] for e in errs], [cc.STD_BYTES])

    def test_standard_history_bytes_that_do_not_match_the_digest_are_refused_by_name(self):
        errs = self.refusals(lambda req, rep: (req, rep + b" "))
        self.assertEqual([e.split(":")[0] for e in errs], [cc.STD_BYTES])

    def test_a_standard_card_presented_by_another_key_is_refused_by_name(self):
        key_id = alice_node_id()
        request, reply = staple_parts(key_id)
        reply_other = json.dumps(dict(json.loads(reply), responder="b" * 64), sort_keys=True).encode()
        doc = {"key_id": key_id, "standard_history": {"derivation": "standard_history/1",
                                                      "request_sha256": hashlib.sha256(request).hexdigest(),
                                                      "reply_sha256": hashlib.sha256(reply_other).hexdigest()}}
        errs = cc.standard_errors(doc, request, reply_other)
        self.assertEqual([e.split(":")[0] for e in errs], [cc.STD_NOT_SUBJECT])

    def test_the_derivation_the_request_and_the_answer_name_must_be_the_standard_card(self):
        key_id = alice_node_id()
        request, reply = staple_parts(key_id)
        wrong_request = json.dumps(dict(json.loads(request), derivation="history_card/1")).encode()
        wrong_reply = json.dumps(dict(json.loads(reply), derivation="history_card/1")).encode()
        for asked, answered in ((wrong_request, reply), (request, wrong_reply)):
            doc = {"key_id": key_id, "standard_history": {"derivation": "standard_history/1",
                                                          "request_sha256": hashlib.sha256(asked).hexdigest(),
                                                          "reply_sha256": hashlib.sha256(answered).hexdigest()}}
            errs = cc.standard_errors(doc, asked, answered)
            self.assertIn(cc.STD_DERIVATION, [e.split(":")[0] for e in errs])

    def test_an_answer_to_another_request_is_refused_by_name(self):
        key_id = alice_node_id()
        request, reply = staple_parts(key_id)
        other = json.dumps(dict(json.loads(request), nonce="11" * 16), sort_keys=True).encode()
        doc = {"key_id": key_id, "standard_history": {"derivation": "standard_history/1",
                                                      "request_sha256": hashlib.sha256(other).hexdigest(),
                                                      "reply_sha256": hashlib.sha256(reply).hexdigest()}}
        self.assertEqual([e.split(":")[0] for e in cc.standard_errors(doc, other, reply)], [cc.STD_REQUEST])

    def test_a_standard_history_staple_is_read_under_each_accepted_profile_and_no_other(self):
        v0, v1, v3 = "evidence-interop/0", "evidence-interop/1", "evidence-interop/3"
        key_id = alice_node_id()
        asked, answered = map(json.loads, staple_parts(key_id))
        absent = object()  # a request with no profile member is a /0 one; a null or empty one is not
        cases = ((v0, v0, []), (v3, v3, []), (absent, v0, []), (absent, v3, [cc.STD_REQUEST]),
                 (v0, v3, [cc.STD_REQUEST]), (v3, v0, [cc.STD_REQUEST]),
                 (None, v0, [cc.STD_REQUEST]), ("", v0, [cc.STD_REQUEST]),
                 (v1, v1, [cc.STD_NOT_ANSWER]), (v0, None, [cc.STD_NOT_ANSWER]))
        for of_request, of_reply, want in cases:
            question = {**asked, "profile": of_request}
            if of_request is absent:
                del question["profile"]
            request = json.dumps(question).encode()
            reply = json.dumps({**answered, "profile": of_reply,
                                "request_digest": hashlib.sha256(request).hexdigest()}).encode()
            doc = {"key_id": key_id, "standard_history": {"derivation": "standard_history/1",
                                                          "request_sha256": hashlib.sha256(request).hexdigest(),
                                                          "reply_sha256": hashlib.sha256(reply).hexdigest()}}
            with self.subTest(request="absent" if of_request is absent else of_request, reply=of_reply):
                self.assertEqual([e.split(":")[0] for e in cc.standard_errors(doc, request, reply)], want)

    def test_a_reply_that_is_not_an_answer_is_refused_by_name(self):
        key_id = alice_node_id()
        request = staple_parts(key_id)[0]
        for reply in (b"not json", b"[]", json.dumps({"profile": "other/0"}).encode()):
            doc = {"key_id": key_id, "standard_history": {"derivation": "standard_history/1",
                                                          "request_sha256": hashlib.sha256(request).hexdigest(),
                                                          "reply_sha256": hashlib.sha256(reply).hexdigest()}}
            self.assertEqual([e.split(":")[0] for e in cc.standard_errors(doc, request, reply)], [cc.STD_NOT_ANSWER])

    def test_a_goose_checkout_other_than_the_pin_is_not_checked(self):
        signed = goose_commitment(self.keys / "alice" / "node-key.pem", self.tmp / "alice-signed")
        f, nodes, out = self.run_with({"alice": signed}, rev="0" * 40)
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertEqual([x["what"] for x in f["not_checked"] if x["what"] == "goose-g1"], ["goose-g1"])
        self.assertIn("goose-g1 " + "0" * 40, nodes["alice"]["signed_by"])
        self.assertEqual(finding.check(out.parent), [])

    def test_a_commitment_under_another_key_than_the_nodes_fails(self):
        signed = goose_commitment(self.keys / "bob" / "node-key.pem", self.tmp / "bob-signed")
        f, nodes, out = self.run_with({"alice": signed})
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("the commitment is not under this node's key", nodes["alice"]["errors"])
        self.assertEqual(finding.check(out.parent), [])

    def test_a_hostile_or_missing_node_id_is_published_under_the_key_and_refused(self):
        key = self.keys / "alice" / "node-key.pem"
        key_id = cc.key_id_of(cc.spki_from_pem((self.keys / "alice" / "node-key.pub.pem").read_text()))
        for change in (lambda d: d.__setitem__("node_id", "../../escape"), lambda d: d.pop("node_id")):
            with self.subTest(change=change):
                shutil.rmtree(self.tmp / "findings", ignore_errors=True)
                signed = goose_commitment(key, self.tmp / "alice-signed")
                path = Path(signed["commitment"])
                doc = json.loads(path.read_text())
                change(doc)
                path.write_text(json.dumps(cc.sign(doc, key)))
                f, nodes, out = self.run_with({"alice": signed})
                self.assertEqual(f["result"], "FAIL")
                self.assertEqual(nodes["alice"]["node_id"], key_id)
                self.assertTrue(any("node_id" in e for e in nodes["alice"]["errors"]), nodes["alice"]["errors"])
                repo = self.tmp / "clone"
                shutil.rmtree(repo, ignore_errors=True)
                subprocess.run(["git", "clone", "-q", str(out / "carrier.bundle"), str(repo)], check=True)
                files = sorted(str(p.relative_to(repo)) for p in repo.rglob("*.json"))
                self.assertTrue(all(p.startswith("nodes/commitments/") for p in files), files)
                self.assertIn(f"nodes/commitments/{key_id}.json", files)

    def uncovered(self):
        return goose_commitment(self.keys / "alice" / "node-key.pem", self.tmp / "alice-signed",
                                checkpoint=statement_of("goose/node"), stream="deal-cadence/0413")

    def test_a_checkpoint_of_a_log_no_card_covers_fails_the_node_and_step_08_reproduces_it(self):
        f, nodes, out = self.run_with({"alice": self.uncovered()})
        self.assertEqual(f["result"], "FAIL")
        self.assertEqual(nodes["alice"]["checkpoint_coverage"], "UNCOVERED")
        self.assertEqual(nodes["alice"]["errors"], [
            "checkpoint.uncovered: the carried checkpoint is of log goose/node, which no stapled card covers (AAC carriers "
            "v0 section 3; the cards cover deal-cadence/0413); signed 2026-11-01, before the producer's fix of 2026-12-10 "
            "(action-state-group/evidencebook#1466, d9969682)"])
        self.assertIn("checkpoint.uncovered", f["detail"])
        self.assertIn("name their logs, the checkpoint is of a log", f["asserts"])
        self.assertEqual(finding.check(out.parent), [])
        doc = json.loads((self.pop / "population.json").read_text())
        for n in doc["nodes"]:  # 08 reads the repository's keys: point it at this copy's
            n["key_dir"] = str(self.keys / n["name"])
        (self.pop / "population.json").write_text(json.dumps(doc))
        step08 = load_step("08-verify")
        step08.STAGES["t-0308"] = ["03", "08"]
        (out.parent / "run.json").write_text(json.dumps(
            {"population": "rehearsal", "stage": "t-0308", "started": f["started"], "steps": ["03", "08"]}))
        step08.main(["--population", str(self.pop), "--out", str(out.parent / "08-verify")])
        manifest = json.loads((out.parent / "08-verify" / "verified.json").read_text())
        self.assertEqual([(e["status"], e["rederived"]["result"]) for e in manifest["steps"]], [("reproduced", "FAIL")])

    def test_an_unreadable_checkpoint_passes_and_the_detail_names_the_gap(self):
        signed = goose_commitment(self.keys / "alice" / "node-key.pem", self.tmp / "alice-signed")
        f, nodes, _ = self.run_with({"alice": signed})
        self.assertEqual((f["result"], nodes["alice"]["checkpoint_coverage"]), ("PASS", "NOT_CHECKED"), f["detail"])
        self.assertIn(("whether a stapled card covers the carried checkpoint's log (alice), where one side names no log",
                       "evidence-network/loop#621"), finding.gaps(f["detail"]))

    def test_a_node_signed_commitment_with_an_extra_member_fails(self):
        signed = goose_commitment(self.keys / "alice" / "node-key.pem", self.tmp / "alice-signed")
        path = Path(signed["commitment"])
        doc = json.loads(path.read_text())
        doc["deals"] = "several"
        path.write_text(json.dumps(cc.sign(doc, self.keys / "alice" / "node-key.pem")))
        f, nodes, _ = self.run_with({"alice": signed})
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("unknown field deals", nodes["alice"]["errors"])


@unittest.skipUnless(TOOLS, SKIP_WHY)
class LiveTest(unittest.TestCase):
    """Live: the harness never signs; it reads a commitment the node published, or reports NOT_CHECKED on the
    gap still open: the pinned plugin makes the commitment (capsules-plugin PR #75), nobody has published it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.step = load_step()
        self.step.PUBLISH_HOOK = None

    def run_live(self, population, carrier):
        def never(*_a, **_k):
            raise AssertionError("the harness signed or published for a live node")
        self.step.build = self.step.publish = never
        out = self.tmp / "findings" / "03-advertise"
        argv = ["--population", str(FIXTURES / "population" / population), "--out", str(out), "--carrier", str(carrier)]
        self.assertEqual(self.step.main(argv), 0)
        self.assertEqual(finding.check(out.parent), [])
        record = json.loads((out / "finding.json").read_text())
        # judge_live on a copy of only the cited files gives the same finding: what step 08 checks (loop#188).
        pop = json.loads((FIXTURES / "population" / population / "population.json").read_text())
        work = self.tmp / "again" / "03-advertise"
        shutil.rmtree(work.parent, ignore_errors=True)
        for p in record["proof"]:
            (work / p["path"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out / p["path"], work / p["path"])
        again = self.step.judge_live(pop, work, record["started"])
        self.assertEqual((again["result"], again["not_checked"], again["detail"]),
                         (record["result"], record["not_checked"], record["detail"]))
        return record, out

    def published_carrier(self, key_id=None):
        """A repository where alice's test key, playing the node, published its commitment, listed under key_id."""
        out = self.tmp / "rehearsal" / "03-advertise"
        self.step.main(["--population", str(POPULATION), "--out", str(out)])
        repo = self.tmp / "carrier"
        subprocess.run(["git", "clone", "-q", str(out / "carrier.bundle"), str(repo)], check=True)
        node_id = alice_node_id()
        (repo / "nodes" / f"{node_id}.json").write_text(json.dumps({"node_id": node_id, "key_id": key_id or node_id}))
        subprocess.run(["git", "-C", str(repo), *self.step.GIT_ID, "add", "nodes"], check=True)
        subprocess.run(["git", "-C", str(repo), *self.step.GIT_ID, "commit", "-qm", "list"], check=True)
        return repo

    def test_live_today_is_not_checked_on_the_node_side_issue(self):
        f, out = self.run_live("live", ROOT)
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertEqual({x["issue"] for x in f["not_checked"]}, {self.step.LIVE_ISSUE})
        self.assertEqual(self.step.LIVE_ISSUE, "no open issue yet (to be filed)")
        for x in f["not_checked"]:
            self.assertIn("capsules-plugin PR #75, in the pin", x["why"])
            self.assertIn("not been published to nodes/commitments/", x["why"])
        self.assertFalse(list(out.glob("*.commitment.json")))
        self.assertNotIn("carrier.bundle", [p["path"] for p in f["proof"]])

    def test_live_node_without_a_published_commitment_is_not_checked(self):
        f, _ = self.run_live("live-published", ROOT)  # this repository's HEAD lists no commitments yet
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertEqual([x["issue"] for x in f["not_checked"]], [self.step.LIVE_ISSUE])
        self.assertIn(self.step.LIVE_GAP, f["not_checked"][0]["why"])

    def test_live_node_signed_commitment_verifies(self):
        carrier = self.published_carrier()
        f, out = self.run_live("live-published", carrier)
        self.assertEqual(f["result"], "PASS", f["detail"])
        node = json.loads((out / "verification.json").read_text())["nodes"][0]
        self.assertEqual(node["signed_by"], "the node (never the harness)")

    def test_live_commitment_under_another_key_than_listed_fails(self):
        f, out = self.run_live("live-published", self.published_carrier(key_id="ab" * 32))
        self.assertEqual(f["result"], "FAIL")
        node = json.loads((out / "verification.json").read_text())["nodes"][0]
        self.assertEqual(node["errors"], ["the commitment is not under this node's key"])


    def uncovered_carrier(self):
        repo = self.published_carrier()
        signed = goose_commitment(ALICE_KEY, self.tmp / "signed", checkpoint=statement_of("goose/node"),
                                  stream="deal-cadence/0413")
        tree = repo / "nodes" / "commitments"
        shutil.copyfile(signed["commitment"], tree / f"{alice_node_id()}.json")
        shutil.copyfile(signed["policy"], tree / "policies" / f"{alice_node_id()}.json")
        subprocess.run(["git", "-C", str(repo), *self.step.GIT_ID, "commit", "-qam", "uncovered"], check=True)
        return repo

    def test_live_an_uncovered_checkpoint_fails_a_run_started_since_the_rule(self):
        carrier = self.uncovered_carrier()
        self.step.CHECKPOINT_COVERAGE_SINCE = "2000-01-01T00:00:00Z"
        f, out = self.run_live("live-published", carrier)  # run_live re-runs judge_live on the proof: the FAIL reproduces
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("checkpoint.uncovered", f["detail"])

    def test_live_a_run_started_before_the_rule_reproduces_as_recorded(self):
        carrier = self.uncovered_carrier()
        self.step.CHECKPOINT_COVERAGE_SINCE = "9999-01-01T00:00:00Z"
        f, out = self.run_live("live-published", carrier)
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertNotIn("checkpoint_coverage", json.loads((out / "verification.json").read_text())["nodes"][0])
        self.assertNotIn("name their logs", f["asserts"])

    def stapled_carrier(self, standard, drop=()):
        """A carrier where alice's key published a commitment naming a standard_history/1 staple, with the parts
        `standard` makes (a part it returns as None is not published) and none of those named in `drop`."""
        repo = self.published_carrier()
        signed = goose_commitment(ALICE_KEY, self.tmp / "signed", standard)
        node_id = alice_node_id()
        tree = repo / "nodes" / "commitments"
        shutil.copyfile(signed["commitment"], tree / f"{node_id}.json")
        shutil.copyfile(signed["policy"], tree / "policies" / f"{node_id}.json")
        (tree / "standard_history").mkdir()
        for part in ("request", "reply"):
            if part not in drop and f"standard_history_{part}" in signed:
                shutil.copyfile(signed[f"standard_history_{part}"], tree / "standard_history" / f"{node_id}.{part}.json")
        subprocess.run(["git", "-C", str(repo), *self.step.GIT_ID, "add", "nodes"], check=True)
        subprocess.run(["git", "-C", str(repo), *self.step.GIT_ID, "commit", "-qm", "stapled"], check=True)
        return repo

    def test_live_standard_history_staple_is_kept_and_verified(self):
        carrier = self.stapled_carrier(lambda req, rep: (req, rep))
        f, out = self.run_live("live-published", carrier)
        self.assertEqual(f["result"], "PASS", f["detail"])
        held = json.loads((out / "carrier.json").read_text())["nodes"]["lab-1"]["paths"]
        node_id = alice_node_id()
        for part in ("request", "reply"):
            self.assertTrue(held[f"nodes/commitments/standard_history/{node_id}.{part}.json"])
            self.assertIn(f"lab-1.standard_history.{part}.json", [x["path"] for x in f["proof"]])
        node = json.loads((out / "verification.json").read_text())["nodes"][0]
        self.assertTrue(node["standard_history"]["bytes_checked"])
        self.assertEqual(node["standard_verify"]["state"], "PASS")

    def test_live_tampered_standard_history_staple_fails(self):
        carrier = self.stapled_carrier(lambda req, rep: (req, rep.replace(b"test", b"evil")))
        f, out = self.run_live("live-published", carrier)
        self.assertEqual(f["result"], "FAIL")
        node = json.loads((out / "verification.json").read_text())["nodes"][0]
        self.assertTrue(any("standard_history" in e for e in node["errors"]), node["errors"])

    def test_live_one_part_standard_history_staple_fails(self):
        carrier = self.stapled_carrier(lambda req, rep: (req, rep), drop=("reply",))
        f, out = self.run_live("live-published", carrier)
        self.assertEqual(f["result"], "FAIL")
        node = json.loads((out / "verification.json").read_text())["nodes"][0]
        self.assertTrue(any("only the staple's request is published" in e for e in node["errors"]), node["errors"])
        held = json.loads((out / "carrier.json").read_text())["nodes"]["lab-1"]["paths"]
        self.assertTrue(held[f"nodes/commitments/standard_history/{alice_node_id()}.request.json"])
        self.assertFalse(held[f"nodes/commitments/standard_history/{alice_node_id()}.reply.json"])

    def test_live_standard_history_staple_with_no_bytes_published_says_they_were_not_published(self):
        carrier = self.stapled_carrier(lambda req, rep: (req, rep), drop=("request", "reply"))
        f, out = self.run_live("live-published", carrier)
        self.assertEqual(f["result"], "PASS", f["detail"])
        node = json.loads((out / "verification.json").read_text())["nodes"][0]
        self.assertFalse(node["standard_history"]["bytes_checked"])
        self.assertIn("were not published", f["detail"])
        self.assertNotIn("live collector", f["detail"])
        self.assertNotIn("evidence-network/loop#413", f["detail"])

    def commit_change(self, repo, path, edit):
        doc = json.loads((repo / path).read_text())
        edit(doc)
        (repo / path).write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
        subprocess.run(["git", "-C", str(repo), *self.step.GIT_ID, "commit", "-qam", "change"], check=True)

    def test_a_commitment_the_checker_stops_on_still_cites_its_policy(self):
        # A commitment missing a required field: the checker returns before it reads the policy, but the policy
        # collect_live kept is cited, so step 08 re-derives the FAIL from the proof (run_live re-runs judge_live).
        carrier = self.published_carrier()
        self.commit_change(carrier, f"nodes/commitments/{alice_node_id()}.json", lambda d: d.pop("answers"))
        f, out = self.run_live("live-published", carrier)
        self.assertEqual(f["result"], "FAIL", f["detail"])
        self.assertIn("lab-1.policy.json", [p["path"] for p in f["proof"]])

    def test_collect_reads_every_path_at_the_one_commit_it_records(self):
        carrier = self.published_carrier()
        first = subprocess.run(["git", "-C", str(carrier), "rev-parse", "HEAD"], capture_output=True,
                               text=True).stdout.strip()
        real, moved = self.step.fetch, []

        def fetch_then_move(repo, path, ref="HEAD"):
            got = real(repo, path, ref)
            if not moved:  # the carrier moves on after the first read
                moved.append(1)
                self.commit_change(carrier, f"nodes/commitments/{alice_node_id()}.json",
                                   lambda d: d.update(answers_within="PT9H"))
            return got
        self.step.fetch = fetch_then_move
        try:
            f, out = self.run_live("live-published", carrier)
        finally:
            self.step.fetch = real
        self.assertEqual(json.loads((out / "carrier.json").read_text())["head"], first)
        at_first = subprocess.run(["git", "-C", str(carrier), "show", f"{first}:nodes/commitments/{alice_node_id()}.json"],
                                  capture_output=True).stdout
        self.assertEqual((out / "lab-1.commitment.json").read_bytes(), at_first)
        self.assertEqual(f["result"], "PASS", f["detail"])


@unittest.skipUnless(TOOLS, SKIP_WHY)
class CheckpointCoverageTest(unittest.TestCase):
    """cc.checkpoint_coverage: AAC carriers v0 section 3, "Which checkpoint", the responder's MUST NOT."""

    def coverage(self, carried, streams):
        cards = [{"stream": s} for s in streams]
        doc = {"profile": cc.PROFILE_1, "history_cards": cards,
               "checkpoint": {"bytes": base64.b64encode(carried).decode()}}
        return cc.checkpoint_coverage(doc)

    def test_the_statement_itself_and_join_shs_attestation_name_the_log(self):
        statement = statement_of("alice-book/2026-12")
        attestation = json.dumps({"book_id": "not read", "statement": base64.b64encode(statement).decode()}).encode()
        for carried in (statement, attestation):
            self.assertEqual(self.coverage(carried, ["alice-book/2026-12", "alice-ledger"]), ("COVERED", ""))
            state, why = self.coverage(carried, ["alice-book/2026-11"])  # another window is another log
            self.assertEqual(state, "UNCOVERED")
            self.assertTrue(why.startswith(cc.CHECKPOINT_UNCOVERED + ":"), why)

    def test_a_side_that_names_no_log_is_not_checked_never_a_breach(self):
        for carried in (b"rehearsal stand-in", b'{"statement": "!"}', b"[1]", b"\xd2\x84"):
            self.assertEqual(self.coverage(carried, ["goose/node"])[0], "NOT_CHECKED", carried)
        self.assertEqual(self.coverage(statement_of(""), ["goose/node"])[0], "NOT_CHECKED")  # an empty name names no log
        self.assertEqual(self.coverage(statement_of("goose/node"), [None])[0], "NOT_CHECKED")
        self.assertEqual(self.coverage(statement_of("goose/node"), [])[0], "NOT_CHECKED")
        self.assertEqual(self.coverage(statement_of("goose/node"), ["goose/node", None])[0], "COVERED")

    def test_the_commitment_verifier_does_not_apply_the_responders_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            signed = goose_commitment(ALICE_KEY, Path(tmp), checkpoint=statement_of("x/y"))
            errs, _ = cc.check_file(signed["commitment"])
        self.assertEqual([e for e in errs if "uncovered" in e], [])

    def test_every_published_commitment_is_covered(self):
        states = {p.name[:12]: cc.checkpoint_coverage(json.loads(p.read_text()))[0]
                  for p in sorted((ROOT / "nodes" / "commitments").glob("*.json"))}
        self.assertEqual(set(states.values()), {"COVERED"}, states)


@unittest.skipUnless(TOOLS, SKIP_WHY)
class CheckCommitmentTest(unittest.TestCase):
    """scripts/check_commitment.py, as CI runs it on a nodes/commitments directory."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        step = load_step()
        step.PUBLISH_HOOK = None
        out = self.tmp / "f" / "03-advertise"
        step.main(["--population", str(POPULATION), "--out", str(out)])
        self.dir = self.tmp / "nodes" / "commitments"
        (self.dir / "policies").mkdir(parents=True)
        self.node_id = alice_node_id()
        self.path = self.dir / f"{self.node_id}.json"
        shutil.copy(out / "alice.commitment.json", self.path)
        shutil.copy(out / "alice.policy.json", self.dir / "policies" / f"{self.node_id}.json")

    def cli(self):
        return subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "check_commitment.py"), str(self.dir)],
                              capture_output=True, text=True)

    def edit(self, change, resign=True):
        doc = json.loads(self.path.read_text())
        change(doc)
        self.path.write_text(json.dumps(cc.sign(doc, ALICE_KEY) if resign else doc, indent=2))

    def test_a_good_commitment_is_accepted(self):
        r = self.cli()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 commitment ok", r.stdout)

    def test_record_count_is_refused(self):
        self.edit(lambda d: d.__setitem__("record_count", 12))
        r = self.cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("record_count: a key named as a count", r.stderr)

    def test_flipped_signature_is_refused(self):
        def flip(d):
            raw = bytearray(cc.unb64url(d["sig"]["value"]))
            raw[-1] ^= 0x80
            d["sig"]["value"] = cc.b64url(bytes(raw))
        self.edit(flip, resign=False)
        r = self.cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("signature does not verify under spki", r.stderr)

    def test_missing_field_is_refused(self):
        for field in ("human_gated", "answers_within", "history_card", "checkpoint", "lcap"):
            with self.subTest(field=field):
                self.setUp()
                self.edit(lambda d: d.pop(field))
                r = self.cli()
                self.assertEqual(r.returncode, 1)
                self.assertIn(f"missing {field}", r.stderr)

    def test_a_controller_binding_digest_is_accepted_and_optional(self):
        digest = "ab" * 32
        self.edit(lambda d: d.__setitem__("controller_binding", {"digest": digest}))
        r = self.cli()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 commitment ok", r.stdout)
        self.edit(lambda d: d.pop("controller_binding"))
        self.assertEqual(self.cli().returncode, 0)

    def test_a_malformed_controller_binding_is_refused(self):
        for value, says in [({"digest": "AB" * 32}, "controller_binding.digest is not a sha256"),
                            ({"digest": "ab" * 32 + "\n"}, "controller_binding.digest is not a sha256"),
                            ({}, "missing controller_binding.digest"),
                            ({"digest": "ab" * 32, "keys": ["ab" * 32]}, "unknown field controller_binding.keys"),
                            ("ab" * 32, "controller_binding must be an object")]:
            with self.subTest(value=value):
                self.setUp()
                self.edit(lambda d: d.__setitem__("controller_binding", value))
                r = self.cli()
                self.assertEqual(r.returncode, 1)
                self.assertIn(says, r.stderr)

    def test_missing_policy_field_is_refused(self):
        self.edit(lambda d: d["lcap"].pop("policy_digest"))
        r = self.cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing lcap.policy_digest", r.stderr)

    def test_policy_digest_must_match_the_policy_bytes(self):
        policy = self.dir / "policies" / f"{self.node_id}.json"
        policy.write_bytes(policy.read_bytes() + b"\n")
        r = self.cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("lcap.policy_digest is not the sha256", r.stderr)

    def test_a_staple_presented_by_another_key_is_refused(self):
        def swap(d):
            card = json.loads(base64.b64decode(d["history_card"]["bytes"]))
            card["responder"] = "0" * 63 + "1"
            raw = json.dumps(card).encode()
            d["history_card"] = {"derivation": "history_card/1", "sha256": cc.hashlib.sha256(raw).hexdigest(),
                                 "bytes": base64.b64encode(raw).decode()}
        self.edit(swap)
        r = self.cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("not presented by its subject", r.stderr)

    def test_check_nodes_still_reads_only_the_entries(self):
        # nodes/commitments/ sits beside the entries; check_nodes globs nodes/*.json only.
        nodes = self.tmp / "nodes"
        for f in (ROOT / "tests" / "nodes" / "good").glob("*.json"):
            shutil.copy(f, nodes / f.name)
        r = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "check_nodes.py"), str(nodes)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class CountRuleTest(unittest.TestCase):
    """The count rule on its own: names and values."""

    def test_count_names_are_refused(self):
        for key in ("record_count", "count", "totalDeals", "nodes-total", "n_answers", "answer.tally", "num_records",
                    "size", "dealCount"):
            with self.subTest(key=key):
                self.assertTrue(cc.count_errors({"ask": {key: "x"}}), key)

    def test_count_values_are_refused(self):
        for value in (3, 0, 2.5, "12", ["7"]):
            with self.subTest(value=value):
                self.assertTrue(cc.count_errors({"answers": {"subjects": value}}))

    def test_schema_names_and_values_are_not_counts(self):
        doc = {"answers_within": "PT24H", "human_gated": False, "answers": {"subjects": ["record"]},
               "lcap": {"predicate_classes": ["performed:counterparty_half"], "policy_uri": "policies/x.json"},
               "account": "a", "country": "c", "discount": "d"}
        self.assertEqual(cc.count_errors(doc), [])

    def test_the_opaque_staple_and_checkpoint_bytes_are_not_scanned(self):
        doc = {"history_card": {"bytes": "123", "sha256": "ab"}, "checkpoint": {"bytes": "456"}}
        self.assertEqual(cc.count_errors(doc), [])
        self.assertTrue(cc.count_errors({"history_card": {"sha256": "123"}}))

    def test_canonical_form_is_jcs_for_this_schema(self):
        self.assertEqual(cc.canonical({"b": [1, True, None], "a": "é\n"}), '{"a":"é\\n","b":[1,true,null]}'.encode())
        with self.assertRaises(ValueError):
            cc.canonical({"a": 1.5})


@unittest.skipUnless(TOOLS, SKIP_WHY)
class StandardHistoryShapeTest(unittest.TestCase):
    """The member's shape is refused by name; /0 has no such member; the count rule holds."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        signed = goose_commitment(ALICE_KEY, self.tmp, lambda req, rep: (None, None))
        self.doc = json.loads(Path(signed["commitment"]).read_text())

    def refused(self, change, profile=None):
        doc = json.loads(json.dumps(self.doc))
        change(doc)
        if profile:
            doc["profile"] = profile
        errs, _ = cc.verify(cc.sign(doc, ALICE_KEY), lambda uri: None)
        return errs

    def test_the_member_verifies(self):
        self.assertEqual(self.refused(lambda d: None), [])

    def test_each_refusal_is_named(self):
        cases = {
            "derivation": (lambda d: d["standard_history"].__setitem__("derivation", "history_card/1"), cc.STD_DERIVATION),
            "digest": (lambda d: d["standard_history"].__setitem__("reply_sha256", "xyz"), cc.STD_SHAPE),
            "missing": (lambda d: d["standard_history"].pop("request_sha256"), cc.STD_SHAPE),
            "extra": (lambda d: d["standard_history"].__setitem__("bytes", "AA=="), cc.STD_SHAPE),
            "not an object": (lambda d: d.__setitem__("standard_history", "x"), cc.STD_SHAPE),
        }
        for name, (change, code) in cases.items():
            with self.subTest(name):
                errs = self.refused(change)
                self.assertTrue([e for e in errs if e.startswith(code + ":")], errs)

    def test_a_zero_commitment_has_no_standard_history(self):
        errs = self.refused(lambda d: None, profile=cc.PROFILE)
        self.assertIn("unknown field standard_history", errs)

    def test_a_count_named_member_beside_it_is_still_refused(self):
        errs = self.refused(lambda d: d["standard_history"].__setitem__("card_count", "x"))
        self.assertTrue([e for e in errs if "card_count" in e], errs)


if __name__ == "__main__":
    unittest.main()
