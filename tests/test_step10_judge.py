"""steps/10-judge: a deterministic pack over a window of every record up to the as-of instant, its Results sealed and verified offline.

The base run is population/rehearsal/step10/run, the committed base run: four rehearsal step findings (05, 06,
07, 09) dated in September 2026 and step 08's manifest showing each reproduced, with 08 finished in October 2026.
Most tests copy it in as a run of their own (it has 08's manifest, so 10 judges it as that run). Sealing and verifying need
the pinned capsulectl and capsulectl-book (steps/10-judge.setup.sh); without them those tests SKIP, saying so,
and LOOP_REQUIRE_TOOLS=1 makes that an error. Each planted failure runs on a copy of the base run, and its mutant
check shows which part of 10 catches it: with that part of 10 switched off, the plant goes through.
"""
import datetime as dt
import fnmatch
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
STEPS = ROOT / "steps"
POPULATION = ROOT / "population" / "rehearsal"
BASE = POPULATION / "step10" / "run"

sys.path.insert(0, str(STEPS))
sys.path.insert(0, str(ROOT / "scripts"))
import finding  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("step10_judge", str(STEPS / "10-judge"))
_spec = importlib.util.spec_from_loader("step10_judge", _loader)
step = importlib.util.module_from_spec(_spec)
_loader.exec_module(step)

TOOLS_DIR = Path(os.environ.get("LOOP_TOOLS") or Path.home() / ".cache" / "evidence-network-loop")
def _has_pack():
    try:
        step.load_pack()
        return True
    except step.NotChecked:
        return False


def contract_file(pack):
    """The contract file the fetched pack's compiled.json names (its version moves with evidencebook-skills main)."""
    name, _, version = load(pack / step.COMPILED)["contract_ref"].partition("@")
    return pack / "contracts" / name / f"{version}.json"


HAS_TOOLS = all(p.is_file() for p in step.tools()) and _has_pack()
LIVE_CHAIN = ROOT / "tests" / "fixtures" / "step10" / "live-chain"


def _pack_packages():
    """The step runs under the pack venv's Python; this process imports the step instead, so it takes that venv's packages."""
    try:
        venv = step.pack_venv()
    except (RuntimeError, OSError, ValueError, KeyError):
        return
    sys.path.extend(str(d) for d in venv.glob("lib/python*/site-packages"))


_pack_packages()


def _has_evaluator():
    try:
        step.load_evaluator()
        return True
    except step.NotChecked:
        return False


HAS_EVALUATOR = _has_pack() and _has_evaluator()
NO_EVALUATOR = "SKIPPED LOUDLY: the pinned inference-deals evaluator is not fetched; steps/10-judge.setup.sh fetches it"
NO_TOOLS = ("SKIPPED LOUDLY: capsulectl, capsulectl-book and the pinned inference-deals pack are not installed; "
            "run steps/10-judge.setup.sh")
if not HAS_TOOLS:
    if os.environ.get("LOOP_REQUIRE_TOOLS") == "1":
        raise RuntimeError(f"LOOP_REQUIRE_TOOLS=1: {NO_TOOLS}")
    print(f"\ntest_step10_judge: {NO_TOOLS}", file=sys.stderr)

WINDOW_STEPS = ("05-deal", "06-settle", "07-ask", "09-dispute")


def load(path):
    return json.loads(Path(path).read_text())


def dump(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def utc(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test-step10-")
        self.run = Path(self.tmp.name) / "run"
        shutil.copytree(BASE, self.run)

    def tearDown(self):
        self.tmp.cleanup()

    def judge(self, population=POPULATION):
        """Run 10 in this process on the run; its finding."""
        out = self.run / "10-judge"
        step.main(["--population", str(population), "--out", str(out)])
        f = load(out / "finding.json")
        self.assertEqual(finding.check_record(out, f), [], f["detail"])
        return f

    def manifest(self):
        return load(self.run / "08-verify" / "verified.json")

    def reseal_manifest(self, m):
        """Write 08's manifest and its finding's proof digest again, as 08 would have."""
        v = self.run / "08-verify"
        dump(v / "verified.json", m)
        f = load(v / "finding.json")
        f["proof"] = [{"path": "verified.json", "sha256": finding.sha256(v / "verified.json")}]
        dump(v / "finding.json", f)

    def edit_step(self, base, **fields):
        """Change a step's finding and give 08's manifest its new digest."""
        f = load(self.run / base / "finding.json")
        f.update(fields)
        dump(self.run / base / "finding.json", f)
        m = self.manifest()
        for e in m["steps"]:
            if e["dir"] == base:
                e["files"][0]["sha256"] = finding.sha256(self.run / base / "finding.json")
        self.reseal_manifest(m)

    def window_records(self):
        """{dir/path: sha256} of every record file (binding.json `records`) 08 lists for the base run's four steps."""
        return records_of(self.manifest())

    def cited(self):
        """{dir/path: sha256} the finer bundles cite, read from their disclosed record capsules."""
        out = {}
        for path in (self.run / "10-judge" / "bundles").glob("*.bundle.json"):
            if path.name == "rollup.bundle.json":
                continue
            b = load(path)
            statement = b["disclosures"][b["root"]]["agent_input"]["statement"]
            for c in statement["claims"]:
                for e in c["evidence"]:
                    p = b["disclosures"][e["digest"]]["agent_input"]
                    out[f"{p['step']}/{p['path']}"] = p["sha256"]
        return out


@unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
class ManifestTest(Base):
    """What 10 reads before it seals anything; none of this needs capsulectl."""

    def test_a_step_finished_in_the_as_of_month_is_in_the_window(self):
        # No month boundary: a record made in the month 08 ran is judged the day it is made (Ethan, 2026-10-31).
        for i, base in enumerate(WINDOW_STEPS):
            self.edit_step(base, finished=f"2026-10-01T10:0{i}:30Z")
        f = self.judge()
        self.assertEqual(f["result"], "PASS", f["detail"])
        w = load(self.run / "10-judge" / "window.json")
        self.assertEqual({r["dir"] for r in w["records"]}, set(WINDOW_STEPS))
        self.assertNotIn("start", w)
        self.assertIn("every record up to the as-of instant", f["detail"])

    def test_the_as_of_instant_itself_is_in_the_window_and_a_second_later_is_not(self):
        as_of = load(self.run / "08-verify" / "finding.json")["finished"]
        self.edit_step("07-ask", finished=as_of)
        self.edit_step("09-dispute", finished="2026-10-02T09:01:01Z")
        w = self.judge() and load(self.run / "10-judge" / "window.json")
        dirs = {r["dir"] for r in w["records"]}
        self.assertIn("07-ask", dirs)
        self.assertNotIn("09-dispute", dirs)

    def test_a_run_without_08_is_not_checked(self):
        shutil.rmtree(self.run / "08-verify")
        f = self.judge()
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertIn("08-verify/verified.json", f["not_checked"][0]["why"])

    def test_a_manifest_edited_after_08_sealed_it_fails(self):
        m = self.manifest()
        m["steps"][0]["rederived"]["result"] = "FAIL"
        dump(self.run / "08-verify" / "verified.json", m)
        f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("does not match its sha256", f["detail"])

    def test_a_record_changed_after_08_fails(self):
        (self.run / "05-deal" / "deal.json").write_text('{"deal": "another"}\n')
        f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("05-deal/deal.json does not match the sha256 08's manifest gives it", f["detail"])

    def test_a_manifest_of_another_population_fails(self):
        m = self.manifest()
        m["population"] = "live"
        self.reseal_manifest(m)
        self.assertEqual(self.judge()["result"], "FAIL")

    def test_a_step_finished_after_the_as_of_is_outside_the_window(self):
        # A step that finished after 08's as-of instant is outside the window, whatever month it is in.
        for base in WINDOW_STEPS:
            self.edit_step(base, finished="2026-10-03T00:00:00Z")
        f = self.judge()
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertEqual(json.loads((self.run / "10-judge" / "window.json").read_text())["records"], [])
        for base in WINDOW_STEPS:
            self.assertIn(f"{base}: ", f["detail"])
        self.assertIn("outside the window", f["detail"])
        self.assertFalse((self.run / "10-judge" / "bundles").exists())


def records_of(manifest):
    """{dir/path: sha256} of the primary record files of each kind that the manifest lists."""
    kinds = json.loads((ROOT / "steps" / "10-judge.d" / "binding.json").read_text())["kinds"]
    return {f"{e['dir']}/{x['path']}": x["sha256"] for e in manifest["steps"] if e["step"] in kinds
            for x in e["files"] if any(fnmatch.fnmatchcase(x["path"], g) for g in kinds[e["step"]]["records"])}


@unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
class PinnedPackTest(Base):
    """The terms, tiers and window are the pinned pack's, read from where 10-judge.setup.sh fetches it."""

    def test_terms_tiers_and_window_come_from_the_pinned_pack(self):
        pack = step.load_pack()
        repo, ref = step.pin("inference-deals")
        self.assertEqual(pack["pin"], f"{repo} {ref}")
        terms = {t["id"]: t for k in pack["kinds"].values() for t in k["terms"] if not t.get("own")}
        self.assertEqual(sorted(terms), ["come_through.paid_as_agreed", "come_through.served_as_agreed",
                                         "come_through.served_named_model"])
        self.assertTrue(all(t["must_have"] for t in terms.values()))

    def test_no_copy_of_the_pack_is_left_in_the_step(self):
        for p in (ROOT / "steps").glob("10-judge*"):
            for x in ([p] if p.is_file() else [q for q in p.rglob("*") if q.is_file()]):
                self.assertNotIn("Paid as agreed", x.read_text(), x)
                if x.suffix == ".json":
                    self.assertNotIn("served the model it named", x.read_text().lower(), x)

    def pack_dir(self):
        repo, ref = step.pin("inference-deals")
        return step.tools_dir() / "packs" / f"inference-deals-{ref}"

    def with_pack(self, edit):
        """A scratch LOOP_TOOLS holding a copy of the fetched pack that `edit(dir)` has changed."""
        tools = Path(self.tmp.name) / "tools"
        shutil.copytree(self.pack_dir(), tools / "packs" / self.pack_dir().name)
        edit(tools / "packs" / self.pack_dir().name)
        return mock.patch.dict(os.environ, {"LOOP_TOOLS": str(tools)})

    def test_an_evaluator_file_that_is_not_the_recorded_blob_is_not_checked(self):
        if not HAS_EVALUATOR:
            self.skipTest(NO_EVALUATOR)
        def tamper(d):
            (d / "scripts" / "rollup.py").write_text("# changed after the fetch\n")
        with self.with_pack(tamper), self.assertRaises(step.NotChecked) as e:
            step.load_evaluator()
        self.assertIn("scripts/rollup.py", e.exception.args[1])

    def test_a_term_the_binding_does_not_bind_is_not_checked(self):
        def add(d):
            f = contract_file(d)
            c = load(f)
            c["requirements"].append({**c["requirements"][0], "id": "come_through.new_term"})
            dump(f, c)
        with self.with_pack(add), self.assertRaises(step.NotChecked) as e:
            step.load_pack()
        self.assertIn("come_through.new_term", e.exception.args[1])

    def test_a_term_that_is_not_must_have_is_not_checked(self):
        def soften(d):
            f = contract_file(d)
            c = load(f)
            c["requirements"][0]["tier"] = "informational"
            dump(f, c)
        with self.with_pack(soften), self.assertRaises(step.NotChecked) as e:
            step.load_pack()
        self.assertIn("must_have", e.exception.args[1])

    def test_the_loops_own_claims_do_not_carry_the_packs_contract(self):
        pack = step.load_pack()
        self.judge()
        refs = {}
        for path in (self.run / "10-judge" / "bundles").glob("*.bundle.json"):
            b = load(path)
            for c in b["disclosures"][b["root"]]["agent_input"]["statement"]["claims"]:
                refs[c["requirement_ref"]] = c["contract_ref"]
        self.assertEqual(refs["come_through.paid_as_agreed"], pack["contract_ref"])
        self.assertEqual(refs["ask-answered"], pack["own_contract_ref"])
        self.assertNotEqual(pack["own_contract_ref"], pack["contract_ref"])

    def test_a_pack_not_fetched_is_not_checked_not_a_pass(self):
        with tempfile.TemporaryDirectory() as empty, mock.patch.dict(os.environ, {"LOOP_TOOLS": empty}):
            f = self.judge()
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertIn("10-judge.setup.sh", json.dumps(f["not_checked"]))


@unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
class JudgeTest(Base):
    def test_passes_offline_citing_every_record_in_the_window(self):
        def no_network(*a, **k):
            raise OSError("network disabled by the test")
        with mock.patch.object(socket, "socket", side_effect=no_network), \
                mock.patch.object(socket, "create_connection", side_effect=no_network), \
                mock.patch.object(socket, "getaddrinfo", side_effect=no_network):
            f = self.judge()
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertEqual(f["not_checked"], [])
        self.assertEqual(sorted(f["pinned"]), ["capsulectl", "capsulectl-book", "inference-deals"])
        self.assertEqual(self.cited(), self.window_records())
        out = self.run / "10-judge"
        names = sorted(p.name for p in (out / "bundles").iterdir())
        self.assertEqual(names, [f"{b}.bundle.json" for b in WINDOW_STEPS] + ["rollup.bundle.json"])
        for p in (out / "verify").iterdir():
            self.assertEqual(load(p)["verdict"], "VALID", p.name)
        # The roll-up cites exactly the four finer Results.
        rollup = load(out / "bundles" / "rollup.bundle.json")
        cites = {e["digest"] for c in rollup["disclosures"][rollup["root"]]["agent_input"]["statement"]["claims"]
                 for e in c["evidence"]}
        self.assertEqual(cites, {load(out / "bundles" / f"{b}.bundle.json")["root"] for b in WINDOW_STEPS})
        statement = rollup["disclosures"][rollup["root"]]["agent_input"]["statement"]
        # The Result names its bound: the as-of instant, no month boundary.
        self.assertEqual(statement["x-window"], {"through": "2026-10-02T09:01:00Z", "pack": step.load_pack()["pack"]})
        self.assertEqual(finding.gaps(f["detail"])[0][1], step.GAP_ISSUE)

    def test_two_runs_over_one_manifest_give_the_same_bundles(self):
        """The book is stamped with the window end (SOURCE_DATE_EPOCH), not the wall clock (loop#177)."""
        out = self.run / "10-judge"
        first = {}
        self.assertEqual(self.judge()["result"], "PASS")
        for p in sorted((out / "bundles").glob("*.json")):
            first[p.name] = p.read_bytes()
        shutil.rmtree(out)
        time.sleep(1.1)  # a wall-clock stamp has second resolution
        self.assertEqual(self.judge()["result"], "PASS")
        second = {p.name: p.read_bytes() for p in sorted((out / "bundles").glob("*.json"))}
        self.assertEqual(sorted(first), [f"{b}.bundle.json" for b in WINDOW_STEPS] + ["rollup.bundle.json"])
        self.assertEqual(first, second)

    def test_term_3_reads_provider_states_without_model_attestation(self):
        self.judge()
        b = load(self.run / "10-judge" / "bundles" / "05-deal.bundle.json")
        claims = {c["requirement_ref"]: c for c in b["disclosures"][b["root"]]["agent_input"]["statement"]["claims"]}
        self.assertEqual(claims["come_through.served_as_agreed"]["verdict"], "met")
        self.assertEqual(claims["come_through.served_named_model"]["verdict"], "not_evaluable")
        self.assertEqual(claims["come_through.served_named_model"]["grade"], "self-attested")
        self.assertIn("provider states", claims["come_through.served_named_model"]["presentation"]["narrative"])
        # Never a judged match: not SATISFIED, and in no met or not_met bucket.
        self.assertNotEqual(claims["come_through.served_named_model"]["sufficiency"], "SATISFIED")
        buckets = b["disclosures"][b["root"]]["agent_input"]["statement"]["aggregate"]["buckets"]
        self.assertIn("05-deal:come_through.served_named_model", buckets["not_evaluable"])

    def test_term_3_with_model_attestation_is_not_checked(self):
        d = self.run / "05-deal" / "deal.json"
        dump(d, {**load(d), "model_attestation": {"model": "stand-in"}})
        m = self.manifest()
        for e in m["steps"]:
            for x in e["files"]:
                if e["dir"] == "05-deal" and x["path"] == "deal.json":
                    x["sha256"] = finding.sha256(d)
        self.reseal_manifest(m)
        f = self.judge()
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertEqual([x["issue"] for x in f["not_checked"]], [step.GAP_ISSUE])
        self.assertIn("come_through.served_named_model", f["not_checked"][0]["what"])

    def test_a_reproduced_step_with_no_record_file_fails(self):
        m = self.manifest()
        e05 = next(e for e in m["steps"] if e["dir"] == "05-deal")
        e05["files"] = [x for x in e05["files"] if x["path"] != "deal.json"]
        self.reseal_manifest(m)
        f = self.judge()
        self.assertEqual(f["result"], "FAIL", f["detail"])
        self.assertIn("05-deal: 08 lists no deal record (deal.json, */held-*[0-9].json)", f["detail"])

    def test_a_live_09_with_no_dispute_json_is_recorded_by_its_referee_outcome(self):
        # Mesh disputes are adjudications only: a live 09 keeps outcome.json, no dispute.json.
        m = self.manifest()
        m["population"] = "live"
        e09 = next(e for e in m["steps"] if e["dir"] == "09-dispute")
        e09["files"] = [x for x in e09["files"] if x["path"] != "dispute.json"]
        self.reseal_manifest(m)
        records, _, _, problems = step.select(self.run, m, utc(load(
            self.run / "08-verify" / "finding.json")["finished"]), step.load_pack())
        self.assertEqual(problems, [])
        self.assertEqual([r["path"] for r in records if r["dir"] == "09-dispute"], ["outcome.json"])

    def test_a_rehearsal_09_with_no_dispute_json_still_fails(self):
        m = self.manifest()
        e09 = next(e for e in m["steps"] if e["dir"] == "09-dispute")
        e09["files"] = [x for x in e09["files"] if x["path"] != "dispute.json"]
        _, _, _, problems = step.select(self.run, m, utc(load(
            self.run / "08-verify" / "finding.json")["finished"]), step.load_pack())
        self.assertEqual(problems, ["09-dispute: 08 lists no dispute record (dispute.json, outcome.json)"])

    def live_05(self, settlement_leg=True):
        """The base run's 05 as live 05 keeps it (loop#225): two nodes' held halves of one exchange (copied from
        findings/2026-10-31-live-8), their citing and inclusion files, and, with `settlement_leg`, a settlement leg
        a node also holds. No deal.json. Returns 08's manifest, resealed."""
        m = self.manifest()
        e05 = next(e for e in m["steps"] if e["dir"] == "05-deal")
        d = self.run / "05-deal"
        (d / "deal.json").unlink()
        e05["files"] = [x for x in e05["files"] if x["path"] != "deal.json"]
        live = ROOT / "findings" / "2026-10-31-live-8" / "05-deal"
        files = {"lab-a/held-1.json": live / "stevenmih-1" / "held-1.json",
                 "lab-a/held-1-citing.json": live / "stevenmih-1" / "held-1-citing.json",
                 "lab-a/held-1-inclusion.json": live / "stevenmih-1" / "held-1-inclusion.json",
                 "lab-b/held-1.json": live / "stevenmih-2" / "held-1.json"}
        for name, src in files.items():
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, d / name)
        if settlement_leg:
            leg = {**load(live / "stevenmih-1" / "held-1.json"), "action_id": "mesh/settlement/terms"}
            dump(d / "lab-a" / "held-31.json", leg)
        for name in sorted(str(p.relative_to(d)) for p in d.rglob("held-*.json")):
            e05["files"].append({"path": name, "sha256": finding.sha256(d / name)})
        self.reseal_manifest(m)
        return m

    def test_a_live_05_of_settlement_legs_only_has_no_deal_record_and_says_why(self):
        m = self.live_05()
        # A 05 whose held files are all settlement legs has no deal record, and says why.
        for p in (self.run / "05-deal").rglob("held-1.json"):
            dump(p, {**load(p), "action_id": "mesh/settlement/terms"})
        for x in m["steps"]:
            if x["dir"] == "05-deal":
                for f in x["files"]:
                    if f["path"].endswith("held-1.json"):
                        f["sha256"] = finding.sha256(self.run / "05-deal" / f["path"])
        self.reseal_manifest(m)
        _, _, _, problems = step.select(self.run, m, utc(load(
            self.run / "08-verify" / "finding.json")["finished"]), step.load_pack())
        self.assertTrue(any("the 3 files matching those names are not deal records (binding.json `only`)" in x
                            for x in problems), problems)

    def test_live_05s_host_served_halves_are_its_deal_records_and_settlement_legs_are_not(self):
        # Sherlock2 (loop#250): a held half is a deal record by what it is (a host-served capsule), never by its
        # file name; a settlement leg held beside it is not a deal.
        m = self.live_05()
        records, refused, _, problems = step.select(self.run, m, utc(load(
            self.run / "08-verify" / "finding.json")["finished"]), step.load_pack())
        self.assertEqual(problems, [])
        self.assertEqual(sorted(r["path"] for r in records if r["dir"] == "05-deal"),
                         ["lab-a/held-1.json", "lab-b/held-1.json"])
        self.assertTrue(any("05-deal/lab-a/held-31.json: not a deal record" in x for x in refused), refused)
        kind = step.load_pack()["kinds"]["05"]
        for name in ("a/b/held-1.json", "lab-a/held-1-2.json", "lab-a/held-x1.json", "lab-a/held-1-citing.json"):
            self.assertFalse(step.is_record(kind, name, self.run / "05-deal" / "lab-a" / "held-1.json"), name)
        if HAS_TOOLS:  # sealed and verified: each half cited by digest; the live halves carry model_attestation
            f = self.judge()
            self.assertEqual(f["result"], "NOT_CHECKED", f["detail"])
            self.assertEqual({x["issue"] for x in f["not_checked"]}, {step.GAP_ISSUE})
            cited = {k for k in self.cited() if k.startswith("05-deal/")}
            self.assertEqual(cited, {"05-deal/lab-a/held-1.json", "05-deal/lab-b/held-1.json"})

    def live_06(self):
        """The base run's 06 as live Lightning 06 keeps it: no ledger.jsonl, a recorded.json per node beside the
        checks and counterparty proof files. Returns 08's manifest, resealed."""
        m = self.manifest()
        e06 = next(e for e in m["steps"] if e["dir"] == "06-settle")
        d = self.run / "06-settle"
        (d / "ledger.jsonl").unlink()
        e06["files"] = [x for x in e06["files"] if x["path"] != "ledger.jsonl"]
        for name, doc in (("lab-a/recorded.json", {"settlement_legs": [], "settlement_observations": []}),
                          ("lab-b/recorded.json", {"settlement_legs": [], "settlement_observations": []}),
                          ("checks.json", {}), ("counterparty.json", [])):
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            dump(d / name, doc)
            e06["files"].append({"path": name, "sha256": finding.sha256(d / name)})
        self.reseal_manifest(m)
        return m

    def test_a_reproduced_live_06_is_read_from_its_per_node_recorded_json_not_failed(self):
        # loop#265 makes 08 list a live 06 as reproduced; it keeps recorded.json per node, never a ledger.jsonl.
        m = self.live_06()
        records, _, _, problems = step.select(self.run, m, utc(load(
            self.run / "08-verify" / "finding.json")["finished"]), step.load_pack())
        self.assertEqual(problems, [])
        self.assertEqual(sorted(r["path"] for r in records if r["dir"] == "06-settle"),
                         ["lab-a/recorded.json", "lab-b/recorded.json"])
        self.assertEqual({r["kind"] for r in records if r["dir"] == "06-settle"}, {"settlement"})
        if HAS_TOOLS:
            f = self.judge()
            self.assertNotEqual(f["result"], "FAIL", f["detail"])
            self.assertNotIn("08 lists no settlement record", f["detail"])
            self.assertEqual({k for k in self.cited() if k.startswith("06-settle/")},
                             {"06-settle/lab-a/recorded.json", "06-settle/lab-b/recorded.json"})

    def test_a_live_06_with_no_recorded_json_still_fails(self):
        m = self.live_06()
        e06 = next(e for e in m["steps"] if e["dir"] == "06-settle")
        e06["files"] = [x for x in e06["files"] if not x["path"].endswith("recorded.json")]
        self.reseal_manifest(m)
        _, _, _, problems = step.select(self.run, m, utc(load(
            self.run / "08-verify" / "finding.json")["finished"]), step.load_pack())
        self.assertTrue(any("06-settle: 08 lists no settlement record" in x for x in problems), problems)

    def with_chains(self):
        """live_05 plus each node's own chain copy (<node>/ledger/capsules.jsonl), as live 05 keeps it since loop#225:
        the exchange records, lifecycle observations and settlement legs of two lab nodes' October run, cut from
        live-14's copies to the records the evaluator reads (tests/fixtures/step10/live-chain). Returns 08's manifest."""
        m = self.live_05()
        e05 = next(e for e in m["steps"] if e["dir"] == "05-deal")
        d = self.run / "05-deal"
        for node, src in (("lab-a", "stevenmih-1"), ("lab-b", "stevenmih-2")):
            (d / node / "ledger").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(LIVE_CHAIN / f"{src}.capsules.jsonl", d / node / "ledger" / "capsules.jsonl")
            e05["files"].append({"path": f"{node}/ledger/capsules.jsonl",
                                 "sha256": finding.sha256(d / node / "ledger" / "capsules.jsonl")})
        self.reseal_manifest(m)
        return m

    def october(self, m):
        """select up to the base run's as-of, then the Results over October 2026, the month the chains hold."""
        records, _, _, problems = step.select(self.run, m, utc(load(
            self.run / "08-verify" / "finding.json")["finished"]), step.load_pack())
        self.assertEqual(problems, [])
        not_checked = []
        docs = step.judge_records(records, self.run, step.load_pack(), utc("2026-10-31T00:00:00Z"), not_checked)
        return records, {c["requirement_ref"]: c for c in docs["05-deal"]["claims"]}, not_checked

    @unittest.skipUnless(HAS_EVALUATOR, NO_EVALUATOR)
    def test_the_pinned_evaluator_decides_live_05s_terms_from_its_own_chains(self):
        # loop#157: the pack's own evaluator, at the pin, over each node's own chain; the GAP is gone where it ran.
        records, claims, not_checked = self.october(self.with_chains())
        inputs = sorted(r["path"] for r in records if r.get("role") == "input")
        self.assertEqual(inputs, ["lab-a/ledger/capsules.jsonl", "lab-b/ledger/capsules.jsonl"])
        self.assertEqual(not_checked, [])
        for term in ("come_through.served_as_agreed", "come_through.served_named_model"):
            self.assertEqual(claims[term]["verdict"], "met", claims[term])
            self.assertIn("the pinned pack's own evaluator, over the nodes' own chains, answers "
                          "this term for 3 of 6 deal sides: met 3 of 3", claims[term]["presentation"]["narrative"])
            self.assertEqual(claims[term]["presentation"]["status"], "SATISFIED")
            # every record of the step is cited, the chains beside the halves
            self.assertEqual(sorted(claims[term]["evidence"]), sorted(f"05-deal/{r['path']}" for r in records
                                                                     if r["dir"] == "05-deal"))
        self.assertIn("(provider_states)", claims["come_through.served_named_model"]["presentation"]["narrative"])

    @unittest.skipUnless(HAS_EVALUATOR, NO_EVALUATOR)
    def test_a_chain_is_in_the_window_as_its_step_is_not_by_its_entries_dates(self):
        # Sherlock2 (Buzz b1effd94): the step is in the window by its finding's `finished`; its chain is then read whole,
        # as its halves are, so a chain entry dated before the as-of is judged with them, never dropped.
        m = self.with_chains()
        records, _, _, problems = step.select(self.run, m, utc(load(
            self.run / "08-verify" / "finding.json")["finished"]), step.load_pack())
        self.assertEqual(problems, [])
        not_checked = []
        for as_of in (utc("2026-01-01T00:00:00Z"), utc("2026-10-29T00:00:00Z"), utc("2027-01-01T00:00:00Z")):
            # an as-of before every chain entry, one inside the chain (entries stamped after it), and one after all
            docs = step.judge_records(records, self.run, step.load_pack(), as_of, not_checked)
            self.assertEqual(docs["05-deal"]["x-evaluator"]["exchanges"], 6, (as_of, not_checked))

    @unittest.skipUnless(HAS_EVALUATOR, NO_EVALUATOR)
    def test_a_deal_the_evaluator_finds_not_met_is_not_met(self):
        m = self.with_chains()
        chain = self.run / "05-deal" / "lab-a" / "ledger" / "capsules.jsonl"
        lines = chain.read_text().splitlines()
        for i, line in enumerate(lines):
            doc = json.loads(line)
            inv = ((doc.get("model_attestation") or {}).get("compute_attestation") or {}).get("invocation")
            if isinstance(inv, dict) and inv.get("resolved_model_id"):  # the provider answered with another model
                inv["resolved_model_id"] = "another-model"
                lines[i] = json.dumps(doc)
        chain.write_text("\n".join(lines) + "\n")
        e05 = next(e for e in m["steps"] if e["dir"] == "05-deal")
        next(x for x in e05["files"] if x["path"] == "lab-a/ledger/capsules.jsonl")["sha256"] = finding.sha256(chain)
        self.reseal_manifest(m)
        _, claims, _ = self.october(m)
        self.assertEqual(claims["come_through.served_named_model"]["verdict"], "not_met")

    @unittest.skipUnless(HAS_EVALUATOR, NO_EVALUATOR)
    def test_a_shop_preauth_deal_is_not_counted_as_the_packs_own_run_does_not(self):
        m = self.with_chains()
        chain = self.run / "05-deal" / "lab-a" / "ledger" / "capsules.jsonl"
        lines = [json.loads(x) for x in chain.read_text().splitlines()]
        for doc in lines:  # every record of the provider's deals: a shop pre-authorisation, with another model
            doc["counterparty_class"] = "shop_preauth"
            inv = ((doc.get("model_attestation") or {}).get("compute_attestation") or {}).get("invocation")
            if isinstance(inv, dict) and inv.get("resolved_model_id"):
                inv["resolved_model_id"] = "another-model"
        chain.write_text("".join(json.dumps(x) + "\n" for x in lines))
        e05 = next(e for e in m["steps"] if e["dir"] == "05-deal")
        next(x for x in e05["files"] if x["path"] == "lab-a/ledger/capsules.jsonl")["sha256"] = finding.sha256(chain)
        self.reseal_manifest(m)
        _, claims, _ = self.october(m)
        self.assertEqual(claims["come_through.served_named_model"]["verdict"], "not_evaluable")
        self.assertIn("no deal in the chains carried this term", claims["come_through.served_named_model"]["presentation"]["narrative"])

    @unittest.skipUnless(HAS_EVALUATOR, NO_EVALUATOR)
    def test_a_chain_the_evaluator_cannot_read_is_not_checked(self):
        m = self.with_chains()
        chain = self.run / "05-deal" / "lab-a" / "ledger" / "capsules.jsonl"
        lines = [json.loads(x) for x in chain.read_text().splitlines()]
        lines[0]["timestamp"] = "not a time"
        chain.write_text("".join(json.dumps(x) + "\n" for x in lines))
        e05 = next(e for e in m["steps"] if e["dir"] == "05-deal")
        next(x for x in e05["files"] if x["path"] == "lab-a/ledger/capsules.jsonl")["sha256"] = finding.sha256(chain)
        self.reseal_manifest(m)
        _, claims, not_checked = self.october(m)
        self.assertTrue(any("did not run to the end" in x["why"] for x in not_checked), not_checked)

    @unittest.skipUnless(HAS_EVALUATOR and HAS_TOOLS, NO_EVALUATOR)
    def test_a_live_pass_names_only_the_steps_the_evaluator_did_not_judge(self):
        self.with_chains()
        f = self.judge()
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertIn("does not run on the rehearsal stand-ins", f["detail"])  # the rehearsal population's wording
        kinds = step.load_pack()["kinds"]
        self.assertEqual(step.evaluator_gap(["06-settle"], "live", kinds=kinds),
                         "the pinned pack's own evaluator does not run for 06-settle, whose kind binding.json gives no "
                         "evaluator inputs: this step applies the pack's terms there to the results 08 re-derived")
        self.assertEqual(step.evaluator_gap(["05-deal", "06-settle"], "live", kinds=kinds),
                         "the pinned pack's own evaluator does not run for 06-settle, whose kind binding.json gives no "
                         "evaluator inputs; nor for 05-deal, whose proof keeps no node's own chain: this step applies "
                         "the pack's terms there to the results 08 re-derived")
        statement = load(self.run / "10-judge" / "bundles" / "05-deal.bundle.json")
        root = statement["disclosures"][statement["root"]]["agent_input"]["statement"]
        self.assertEqual(root["x-evaluator"], {"inputs": 2, "exchanges": 6, "bounds": step.EVALUATOR_BOUNDS})
        self.assertIn("not the pack's weekly period_policy", root["x-evaluator"]["bounds"])

    def test_the_evaluator_not_held_to_its_pin_is_not_checked_not_a_crash(self):
        real_blobs = step.pack_blobs
        with mock.patch.object(step, "pack_blobs", lambda where: {f: "0" * 40 for f in real_blobs(where)}):
            _, claims, not_checked = self.october(self.with_chains())
        self.assertTrue(any(x["what"] == "05-deal: the pinned pack's own evaluator" and x["issue"] == step.GAP_ISSUE
                            for x in not_checked), not_checked)
        self.assertEqual(claims["come_through.served_named_model"]["verdict"], "not_evaluable")

    def test_without_chains_the_gap_stays(self):
        # No own chain in the proof (an older live 05, or the rehearsal stand-ins): the evaluator does not run.
        _, claims, not_checked = self.october(self.live_05())
        self.assertEqual({x["issue"] for x in not_checked}, {step.GAP_ISSUE})
        self.assertIn("this pack does not recompute it yet", claims["come_through.served_named_model"]["presentation"]["narrative"])

    def test_only_a_nodes_own_chain_is_an_evaluator_input(self):
        kind = step.load_pack()["kinds"]["05"]
        self.assertTrue(step.is_input(kind, "lab-a/ledger/capsules.jsonl"))
        for path in ("a/b/ledger/capsules.jsonl", "lab-a/ledger/received-capsules.jsonl", "lab-a/held-1.json",
                     "ledger/capsules.jsonl"):
            self.assertFalse(step.is_input(kind, path), path)
        self.assertFalse(step.is_input(step.load_pack()["kinds"]["06"], "lab-a/ledger/capsules.jsonl"))

    @unittest.skipUnless(HAS_EVALUATOR, NO_EVALUATOR)
    def test_loading_the_evaluator_leaves_the_path_and_modules_as_they_were(self):
        path, names = list(sys.path), set(sys.modules)
        step.load_evaluator()
        self.assertEqual(sys.path, path)
        self.assertEqual({"rollup", "result_v0", "capsulectl_calls", "inference_deals_pinned"} & (set(sys.modules) - names),
                         set())

    def test_the_evaluator_is_held_to_the_commit_the_run_resolved_and_its_blobs(self):
        self.assertEqual(step.pin("inference-deals"), finding.need("inference-deals"))
        self.assertEqual(step.git_blob(b""), "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")
        if HAS_EVALUATOR:
            where = TOOLS_DIR / "packs" / f"inference-deals-{finding.need('inference-deals')[1]}"
            blobs = step.pack_blobs(where)
            self.assertIn(step.EVALUATOR, blobs)
            self.assertTrue(all(f.startswith("scripts/") for f in blobs), sorted(blobs))
            for f, blob in blobs.items():
                self.assertEqual(step.git_blob((where / f).read_bytes()), blob, f)
        setup = (STEPS / "10-judge.setup.sh").read_text()
        self.assertIn(step.EVALUATOR, setup)
        self.assertIn(".blobs", setup)

    def test_a_verdict_comes_from_the_result_08_rederived(self):
        m = self.manifest()
        e06 = next(e for e in m["steps"] if e["dir"] == "06-settle")
        e06["rederived"]["result"] = "FAIL"
        self.reseal_manifest(m)
        f = self.judge()
        self.assertEqual(f["result"], "PASS", f["detail"])  # a not_met deal is a judged outcome, not a broken judge
        n06 = sum(1 for k in records_of(m) if k.startswith("06-settle/"))
        self.assertIn(f"06-settle: 1 claim(s), {n06} records cited, come_through.paid_as_agreed not_met", f["detail"])
        rollup = load(self.run / "10-judge" / "bundles" / "rollup.bundle.json")
        claims = rollup["disclosures"][rollup["root"]]["agent_input"]["statement"]["claims"]
        self.assertEqual({c["id"]: c["verdict"] for c in claims}["window:06-settle"], "not_met")

    def test_a_step_08_did_not_reproduce_is_outside_the_window(self):
        d = self.run / "12-join"
        d.mkdir()
        (d / "finding.json").write_text("{}\n")
        m = self.manifest()
        m["steps"].append({"step": "12", "name": "join", "dir": "12-join", "status": "not_reproduced",
                           "files": [{"path": "finding.json", "sha256": finding.sha256(d / "finding.json")}],
                           "recorded": {"result": "PASS", "not_checked": []}, "rederived": None, "problems": [],
                           "not_checked": {"what": "step 12", "why": "not reproduced", "issue": "evidence-network/loop#193"}})
        self.reseal_manifest(m)
        f = self.judge()
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertEqual(len(f["not_checked"]), 1)
        self.assertIn("step 12", f["not_checked"][0]["what"])
        self.assertEqual(f["not_checked"][0]["issue"], "evidence-network/loop#193")  # 08's issue for the step
        self.assertIn("12-join: 1 files, not_reproduced by 08", f["detail"])
        # The records that are in the window are still sealed, cited and VALID.
        self.assertEqual(self.cited(), {k: v for k, v in self.window_records().items()
                                        if not k.startswith("12-join/")})
        for p in (self.run / "10-judge" / "verify").iterdir():
            self.assertEqual(load(p)["verdict"], "VALID", p.name)

    def test_a_step_outside_the_window_is_refused_not_read(self):
        self.edit_step("07-ask", finished="2026-10-03T00:00:00Z")
        n07 = len(next(e for e in self.manifest()["steps"] if e["dir"] == "07-ask")["files"])  # files 08 lists, not records
        with mock.patch.object(step, "attested", wraps=step.attested) as read:
            f = self.judge()
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertIn(f"07-ask: {n07} files, finished 2026-10-03T00:00:00Z, outside the window", f["detail"])
        self.assertFalse(any(k.startswith("07-ask/") for k in self.cited()))
        self.assertFalse(any("07-ask" in str(c.args[0]) for c in read.call_args_list))
        self.assertFalse((self.run / "10-judge" / "bundles" / "07-ask.bundle.json").exists())

    def test_a_file_not_in_the_manifest_is_refused_not_read(self):
        (self.run / "06-settle" / "extra.json").write_text('{"not": "listed"}\n')
        f = self.judge()
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertIn("06-settle/extra.json: not in 08's manifest", f["detail"])
        self.assertNotIn("06-settle/extra.json", self.cited())

    # --- Planted failures, each with its mutant ---------------------------------------------------
    def omit_one(self):
        real = step.judge_records

        def omit(*a, **k):
            docs = real(*a, **k)
            for c in docs["07-ask"]["claims"]:
                c["evidence"] = [e for e in c["evidence"] if e != "07-ask/alice/asks/bob/exchange/request.json"]
            return docs
        return mock.patch.object(step, "judge_records", side_effect=omit)

    def test_planted_a_result_that_omits_one_record_fails(self):
        with self.omit_one():
            f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("no Result cites 07-ask/alice/asks/bob/exchange/request.json", f["detail"])

    def test_mutant_without_the_complete_check_the_omission_passes(self):
        with self.omit_one(), mock.patch.object(step, "check_complete", return_value=[]):
            self.assertEqual(self.judge()["result"], "PASS")

    def cite_twice(self):
        """05's Result cites deal.json with a wrong digest first, then the right one."""
        real = step.open_bundle

        def twice(path, verdict, key):
            root, statement, disclosed, problems = real(path, verdict, key)
            if path.name == "05-deal.bundle.json":
                fake = "ff" * 32
                disclosed = {**disclosed, fake: {"step": "05-deal", "path": "deal.json", "sha256": "0" * 64}}
                claim = statement["claims"][0]
                statement = {**statement, "claims": [{**claim, "evidence": [{"digest": fake}, *claim["evidence"]]},
                                                     *statement["claims"][1:]]}
            return root, statement, disclosed, problems
        return mock.patch.object(step, "open_bundle", side_effect=twice)

    def test_planted_a_record_cited_with_two_digests_fails(self):
        with self.cite_twice():
            f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("05-deal/deal.json is cited with two different sha256 digests", f["detail"])

    def test_mutant_without_the_cited_once_check_the_wrong_digest_passes(self):
        def last_wins(cited, key, sha, where):  # what the check replaced: a dict that keeps the last digest
            cited[key] = sha
            return []
        with self.cite_twice(), mock.patch.object(step, "check_cited_once", side_effect=last_wins):
            self.assertEqual(self.judge()["result"], "PASS")

    def cite_outside(self):
        # 07 finished outside the window; the planted pack cites its finding.json anyway.
        self.edit_step("07-ask", finished="2026-10-03T00:00:00Z")
        outside = {"dir": "07-ask", "step": "07", "path": "finding.json", "kind": "ask", "result": "PASS",
                   "sha256": finding.sha256(self.run / "07-ask" / "finding.json"), "finished": "2026-10-03T00:00:00Z"}
        real_judge, real_seal = step.judge_records, step.seal

        def extra(*a, **k):
            docs = real_judge(*a, **k)
            docs["06-settle"]["claims"][0]["evidence"].append("07-ask/finding.json")
            return docs

        def seal(book, records, *a, **k):
            return real_seal(book, records + [outside], *a, **k)
        return mock.patch.multiple(step, judge_records=mock.DEFAULT, seal=mock.DEFAULT), extra, seal

    def test_planted_a_result_that_cites_a_record_outside_the_window_fails(self):
        patch, extra, seal = self.cite_outside()
        with patch as m:
            m["judge_records"].side_effect, m["seal"].side_effect = extra, seal
            f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("a Result cites 07-ask/finding.json", f["detail"])
        self.assertIn("outside the window", f["detail"])

    def test_mutant_without_the_exact_check_the_outside_record_passes(self):
        patch, extra, seal = self.cite_outside()
        with patch as m, mock.patch.object(step, "check_exact", return_value=[]):
            m["judge_records"].side_effect, m["seal"].side_effect = extra, seal
            self.assertEqual(self.judge()["result"], "PASS")

    def stray_result(self):
        """The roll-up also cites a Result sealed in the book that no VALID bundle is rooted on."""
        real = step.Book.result

        def result(book, doc, name):
            if name == "rollup":
                stray = json.loads(json.dumps(doc["claims"][0]))
                twin = step.result_doc([{**stray, "id": "stray", "evidence": stray["evidence"]}],
                                       step.load_pack(), utc("2026-10-02T09:01:00Z"))
                twin["generated_at"] = "2026-10-02T00:00:00Z"
                rid = real(book, twin, "stray")
                doc["claims"].append({**doc["claims"][0], "id": "window:stray",
                                      "evidence": [{"digest_alg": "SHA-256", "digest": rid}]})
                doc["claims"][-1]["presentation"] = {**doc["claims"][0]["presentation"],
                                                     "evidence": doc["claims"][-1]["evidence"]}
                doc["aggregate"]["coverage"]["evaluated_population"] += 1
                doc["aggregate"]["buckets"][doc["claims"][-1]["verdict"]].append("window:stray")
            return real(book, doc, name)
        return mock.patch.object(step.Book, "result", result)

    def test_planted_a_rollup_that_cites_a_result_that_does_not_verify_fails(self):
        with self.stray_result():
            f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("a Result that does not verify", f["detail"])
        self.assertNotIn("no Result cites", f["detail"])

    def test_planted_a_rollup_over_a_finer_result_altered_after_sealing_fails(self):
        real = step.seal

        def tamper(book, records, docs, pack, as_of, out):
            sealed = real(book, records, docs, pack, as_of, out)
            p = out / "bundles" / "09-dispute.bundle.json"
            b = load(p)
            b["disclosures"][b["root"]]["agent_input"]["statement"]["claims"][0]["verdict"] = "not_met"
            dump(p, b)
            return sealed
        with mock.patch.object(step, "seal", side_effect=tamper):
            f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("09-dispute.bundle.json does not verify", f["detail"])
        self.assertIn("the roll-up cites", f["detail"])
        self.assertIn("a Result that does not verify", f["detail"])

    def test_mutant_without_the_rollup_check_the_stray_result_passes(self):
        with self.stray_result(), mock.patch.object(step, "check_rollup", return_value=[]):
            self.assertEqual(self.judge()["result"], "PASS")

    def alter_rollup(self):
        real = step.seal

        def tamper(book, records, docs, pack, as_of, out):
            sealed = real(book, records, docs, pack, as_of, out)
            p = out / "bundles" / "rollup.bundle.json"
            b = load(p)
            b["disclosures"][b["root"]]["agent_input"]["statement"]["claims"][0]["verdict"] = "not_met"
            dump(p, b)
            return sealed
        return mock.patch.object(step, "seal", side_effect=tamper)

    def test_planted_a_result_altered_after_sealing_fails(self):
        with self.alter_rollup():
            f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("rollup.bundle.json does not verify: INVALID", f["detail"])
        self.assertIn("disclosure_mismatch", f["detail"])

    def test_mutant_without_the_verifier_the_altered_result_passes(self):
        with self.alter_rollup(), mock.patch.object(step, "verify_bundle", return_value={"verdict": "VALID"}):
            self.assertEqual(self.judge()["result"], "PASS")

    def test_a_bundle_under_another_key_fails(self):
        # The Results are sealed under the judge key; the judge is told the repository's key is alice's.
        real_judge = step.judge
        alice = step.pub_hex(POPULATION / "keys" / "alice" / "node-key.pub.pem")
        with mock.patch.object(step, "judge", side_effect=lambda out, records, cap, key, tmp:
                               real_judge(out, records, cap, alice, tmp)):
            f = self.judge()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("is not under the repository's judge key", f["detail"])


def lab_key(src, dst):
    """A copy of a rehearsal TEST key at dst, mode 600, standing in for the lab's own key."""
    shutil.copy(src, dst)
    os.chmod(dst, 0o600)
    return Path(dst)


class LiveJudgeKeyTest(Base):
    """Live: the private key is the lab's own (LOOP_JUDGE_KEY, default $LAB_DIR/judge/judge.pem), never in the
    tree; the tree holds only its public key, population/live/step10/keys/judge.pub.pem (evidence-network/loop#189).
    The rehearsal TEST judge key stands in for the lab's."""

    def setUp(self):
        super().setUp()
        self.population = Path(self.tmp.name) / "live"
        (self.population / "step10" / "keys").mkdir(parents=True)
        dump(self.population / "population.json", {"population": "live", "nodes": [], "rail": None})
        self.lab = Path(self.tmp.name) / "lab"
        (self.lab / "judge").mkdir(parents=True)
        self.key = lab_key(POPULATION / "step10" / "keys" / "judge.pem", self.lab / "judge" / "judge.pem")
        shutil.copy(POPULATION / "step10" / "keys" / "judge.pub.pem", self.population / "step10" / "keys")
        m = self.manifest()
        m["population"] = "live"
        self.reseal_manifest(m)
        env = mock.patch.dict(os.environ, {"LOOP_JUDGE_KEY": str(self.key)})
        env.start()
        self.addCleanup(env.stop)

    def live(self):
        return self.judge(self.population)

    def not_checked(self):
        """judge_keys on the live population: the NotChecked it raises, as (what, why, issue). It runs before
        sealing and needs neither the pinned pack nor capsulectl, so these cases run wherever the tests do."""
        with self.assertRaises(step.NotChecked) as e:
            step.judge_keys("live", self.population / "step10" / "keys")
        self.assertEqual(e.exception.args[2], step.JUDGE_KEY_ISSUE)
        return e.exception.args

    @unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
    def test_live_seals_under_the_lab_key_and_says_who_holds_it(self):
        f = self.live()
        self.assertEqual(f["result"], "PASS", f["detail"])
        self.assertIn(step.LIVE_JUDGE, f["detail"])
        want = step.pub_hex(self.population / "step10" / "keys" / "judge.pub.pem")
        for b in (self.run / "10-judge" / "bundles").glob("*.bundle.json"):
            self.assertEqual(load(b)["extensions"]["producer-key/v1"]["public_key"], want, b.name)

    @unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
    def test_the_key_defaults_to_the_lab_dir(self):
        with mock.patch.dict(os.environ, {"LAB_DIR": str(self.lab)}):
            del os.environ["LOOP_JUDGE_KEY"]
            self.assertEqual(self.live()["result"], "PASS")

    def test_the_lab_key_signs_and_the_committed_key_is_trusted(self):
        keys = step.judge_keys("live", self.population / "step10" / "keys")
        pub = self.population / "step10" / "keys" / "judge.pub.pem"
        self.assertEqual(keys, {"judge": (self.key, pub), "checkpoint": (self.key, pub)})

    def test_no_key_named_is_not_checked(self):
        with mock.patch.dict(os.environ, {}):
            del os.environ["LOOP_JUDGE_KEY"]
            os.environ.pop("LAB_DIR", None)
            self.assertIn("neither LOOP_JUDGE_KEY nor LAB_DIR is set", self.not_checked()[1])

    def test_a_key_not_on_this_host_is_not_checked(self):
        self.key.unlink()
        self.assertIn("is not a readable file here", self.not_checked()[1])

    def test_a_key_others_can_read_is_not_checked(self):
        os.chmod(self.key, 0o644)
        self.assertIn("must be mode 600", self.not_checked()[1])

    def test_no_committed_public_key_is_not_checked(self):
        (self.population / "step10" / "keys" / "judge.pub.pem").unlink()
        self.assertIn("lists no judge public key", self.not_checked()[1])

    @unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
    def test_a_judge_key_not_on_the_host_leaves_the_step_not_checked(self):
        self.key.unlink()
        f = self.live()
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertEqual([n["issue"] for n in f["not_checked"]], [step.JUDGE_KEY_ISSUE])
        self.assertIn(step.LIVE_JUDGE, f["detail"])

    @unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
    def test_a_key_that_is_not_the_committed_one_fails(self):
        other = lab_key(POPULATION / "step10" / "keys" / "checkpoint.pem", Path(self.tmp.name) / "other.pem")
        os.environ["LOOP_JUDGE_KEY"] = str(other)
        f = self.live()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("not authorized by the profile trusted_keys", f["detail"])

    def test_a_node_key_is_refused(self):
        kid = step.pub_hex(self.population / "step10" / "keys" / "judge.pub.pem")
        empty = Path(self.tmp.name) / "no-nodes"
        empty.mkdir()
        self.assertEqual(step.node_key_problems({"nodes": []}, kid, empty), [])
        self.assertEqual(step.node_key_problems({"nodes": [{"node_id": kid}]}, kid, empty),
                         [f"the judge key {kid[:12]} is a node's key"])
        (empty / "n.json").write_text(json.dumps({"key_id": kid}))
        self.assertEqual(len(step.node_key_problems({"nodes": []}, kid, empty)), 1)

    @unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
    def test_a_node_key_as_judge_key_fails(self):
        kid = step.pub_hex(self.population / "step10" / "keys" / "judge.pub.pem")
        dump(self.population / "population.json",
             {"population": "live", "nodes": [{"name": "n", "node_id": kid}], "rail": None})
        f = self.live()
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("is a node's key", f["detail"])

    def test_rehearsal_ignores_the_live_key(self):
        os.environ["LOOP_JUDGE_KEY"] = str(Path(self.tmp.name) / "nowhere.pem")
        keys = step.judge_keys("rehearsal", POPULATION / "step10" / "keys")
        self.assertEqual(keys["judge"][0], POPULATION / "step10" / "keys" / "judge.pem")


class LiveTreeTest(unittest.TestCase):
    def test_the_live_population_commits_no_private_key(self):
        live = ROOT / "population" / "live"
        for f in live.rglob("*"):
            if f.is_file():
                self.assertNotIn(b"PRIVATE KEY", f.read_bytes(), f)
        self.assertFalse((live / "step10" / "keys" / "judge.pem").exists())

    def test_the_committed_live_judge_key_is_no_nodes_key(self):
        pub = ROOT / "population" / "live" / "step10" / "keys" / "judge.pub.pem"
        if not pub.is_file():
            self.skipTest("SKIPPED LOUDLY: no live judge public key is committed yet (lab/lab.sh judge-key)")
        self.assertEqual(step.node_key_problems(load(ROOT / "population" / "live" / "population.json"),
                                                step.pub_hex(pub)), [])


@unittest.skipUnless(HAS_TOOLS, NO_TOOLS)
class FixtureTest(unittest.TestCase):
    """The committed base run is what the real 08 gives the committed records."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test-step10-fixture-")

    def tearDown(self):
        self.tmp.cleanup()

    @unittest.skipUnless((TOOLS_DIR / "05-deal" / "bin" / "loop-step05-deal").is_file(),
                         "SKIPPED LOUDLY: step 05's driver is not installed; run steps/05-deal.setup.sh")
    def test_the_base_run_is_what_the_real_08_reproduces(self):
        """08 to 10: the committed manifest is the one the real 08 gives the committed records, not a hand-written one."""
        run = Path(self.tmp.name) / "run"  # named as the committed one: the manifest carries the run's name
        run.mkdir(exist_ok=True)
        shutil.copytree(POPULATION / "step10" / "run", run / "base", dirs_exist_ok=True)
        again = run / "base"
        committed = POPULATION / "step10" / "run" / "08-verify"
        shutil.rmtree(again / "08-verify")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([str(ROOT / "steps" / "08-verify"), "--population", str(POPULATION),
                            "--out", str(again / "08-verify")], env=env, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(load(again / "08-verify" / "finding.json")["result"], "NOT_CHECKED", r.stderr)  # steps of stage 1 not in the base run
        got = load(again / "08-verify" / "verified.json")
        want = load(committed / "verified.json")
        # The committed manifest is from before the fixed reader (steps/older_reader.py); it differs only in naming it.
        readers = {e["step"]: e.pop("older_reader") for e in got["steps"] if "older_reader" in e}
        self.assertEqual(set(map(tuple, readers.values())), {("evidence-interop/0",)}, readers)
        self.assertEqual({**got, "run": None}, {**want, "run": None})


class SetupTest(unittest.TestCase):
    """10-judge.setup.sh against a small pack in a local repository (loop#605): the whole scripts/ tree and a venv with what
    requirements.txt names, proved by loading the evaluator. No network: the one requirement is a wheel made here."""

    EVALUATOR_SOURCE = ("import pathlib, sys\nimport loopfake_dep\nassert loopfake_dep.WHERE == 'venv'\n"
                        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\nimport helper\n")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="10-setup-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # A tree holding only what the setup runs, with capsulectl's own setup stubbed out.
        self.root = self.tmp / "loop"
        (self.root / "steps").mkdir(parents=True)
        for name in ("10-judge", "10-judge.setup.sh", "deps.sh", "finding.py"):
            shutil.copy(STEPS / name, self.root / "steps" / name)
        shutil.copytree(STEPS / "10-judge.d", self.root / "steps" / "10-judge.d")
        shutil.copytree(ROOT / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(ROOT / "versions.lock", self.root / "versions.lock")
        stub = self.root / "steps" / "12-join.setup.sh"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        wheels = self.tmp / "wheels"
        wheels.mkdir()
        with zipfile.ZipFile(wheels / "loopfake_dep-1.0-py3-none-any.whl", "w") as z:
            z.writestr("loopfake_dep/__init__.py", "WHERE = 'venv'\n")
            z.writestr("loopfake_dep-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: loopfake_dep\nVersion: 1.0\n")
            z.writestr("loopfake_dep-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
            z.writestr("loopfake_dep-1.0.dist-info/RECORD", "")
        self.wheels = wheels

    def publish(self, **changed):
        """Commit the fake pack, with `changed` files over it, and return the run's dependency snapshot naming that commit."""
        deps = json.loads(Path(os.environ["LOOP_DEPS"]).read_text())
        row = next(d for d in deps["dependencies"] if d["name"] == "inference-deals")
        repo = self.tmp / "remote" / row["repository"]
        files = {
            "packs/inference-deals/compiled/compiled.json": '{"contract_ref": "c@1"}',
            "contracts/c/1.json": "{}",
            "requirements.txt": "# the scripts need these\nloopfake_dep  # comment\n"
                                "loopfake-tests-only @ git+https://example.invalid/x.git\n",
            "scripts/evaluators/inference_deals.py": self.EVALUATOR_SOURCE,
            # As the real pack does: a top-level module puts evaluators/ on the path and imports a module there, and a package.
            "scripts/helper.py": "import pathlib, sys\nsys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / 'evaluators'))\n"
                                 "import beside\nfrom pkg import part\n",
            "scripts/evaluators/beside.py": "X = 1\n",
            "scripts/pkg/__init__.py": "",
            "scripts/pkg/part.py": "Y = 2\n",
            "scripts/pkg/data.json": "{}",
            **changed,
        }
        for name, text in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
        def git(*a):
            return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                  check=True, capture_output=True, text=True).stdout.strip()
        if not (repo / ".git").exists():
            git("init", "-q")
            git("config", "uploadpack.allowAnySHA1InWant", "true")
        git("add", ".")
        git("commit", "-q", "--allow-empty", "-m", "pack")
        self.sha = git("rev-parse", "HEAD")
        row["sha"] = self.sha
        snapshot = self.tmp / "deps.json"
        snapshot.write_text(json.dumps(deps))
        self.pack = self.tmp / "tools" / "packs" / f"inference-deals-{self.sha}"
        return snapshot

    def setup_step(self, snapshot, **env):
        e = {**os.environ, "LOOP_DEPS": str(snapshot), "LOOP_TOOLS": str(self.tmp / "tools"), "LOOP_DEPS_BASE": str(self.tmp / "remote"),
             "PIP_NO_INDEX": "1", "PIP_FIND_LINKS": str(self.wheels), **env}
        return subprocess.run(["bash", str(self.root / "steps" / "10-judge.setup.sh")], env=e, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=300)

    def test_the_whole_tree_and_its_requirements_are_taken_and_the_evaluator_loads_from_a_venv_of_its_own(self):
        snapshot = self.publish()
        # A package of the same name on the host's path is not the one the evaluator gets.
        host = self.tmp / "host" / "loopfake_dep"
        host.mkdir(parents=True)
        (host / "__init__.py").write_text("WHERE = 'host'\n")
        # Nor does a pip setting of the host send the install elsewhere.
        elsewhere = self.tmp / "elsewhere"
        r = self.setup_step(snapshot, PYTHONPATH=str(host.parent), PIP_TARGET=str(elsewhere))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(elsewhere.exists())
        # Run with the venv's Python by hand, without -I, the step still starts over isolated.
        by_hand = subprocess.run([str(self.pack / "venv" / "bin" / "python"), str(self.root / "steps" / "10-judge"), "--check-evaluator"],
                                 env={**os.environ, "LOOP_DEPS": str(snapshot), "LOOP_TOOLS": str(self.tmp / "tools"),
                                      "PYTHONPATH": str(host.parent)}, capture_output=True, text=True, timeout=120)
        self.assertEqual(by_hand.returncode, 0, by_hand.stderr)
        self.assertIn("the pinned pack's evaluator loads", r.stderr)
        listed = {ln.split(None, 1)[1] for ln in (self.pack / ".blobs").read_text().splitlines()}
        self.assertTrue({"scripts/evaluators/inference_deals.py", "scripts/evaluators/beside.py", "scripts/pkg/part.py",
                         "scripts/pkg/data.json"} <= listed, listed)
        self.assertNotIn("example.invalid", (self.pack / "requirements.install.txt").read_text())
        r = self.setup_step(snapshot)  # again: kept, and proved again
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already in", r.stderr)
        (self.pack / "scripts" / "evaluators" / "planted.py").write_text("X = 1\n")  # a file the commit does not have
        r = self.setup_step(snapshot)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("scripts/evaluators/planted.py", r.stderr)
        (self.pack / "scripts" / "evaluators" / "planted.py").unlink()
        # A listed file, or a directory, swapped for a link to the same bytes elsewhere: it would resolve out of the pack.
        outside = self.tmp / "outside"
        for rel in ("scripts/evaluators/inference_deals.py", "scripts/pkg"):
            kept = self.pack / rel
            shutil.move(kept, outside)
            kept.symlink_to(outside)
            r = self.setup_step(snapshot)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn(rel, r.stderr)
            kept.unlink()
            shutil.move(outside, kept)
        r = self.setup_step(snapshot)
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.pack / "scripts" / "pkg" / "data.json").write_text("[]")  # a data file changed after the fetch
        r = self.setup_step(snapshot)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("scripts/pkg/data.json", r.stderr)

    def test_a_module_the_evaluator_needs_and_nothing_provides_fails_the_setup_by_name(self):
        r = self.setup_step(self.publish(**{"scripts/evaluators/beside.py": "import loop_nothing_provides_this\n"}))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("does not load", r.stderr)
        self.assertIn("loop_nothing_provides_this", r.stderr)
        self.assertEqual(list(self.pack.glob(".ready*")), [])

    def test_a_requirement_that_cannot_be_installed_fails_the_setup(self):
        r = self.setup_step(self.publish(**{"requirements.txt": "loopfake_dep\nloopfake_not_published\n"}))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("loopfake_not_published", r.stderr)
        self.assertIn("cannot install the pack's requirements", r.stderr)
        self.assertEqual(list(self.pack.glob(".ready*")), [])

    def test_a_directory_of_the_old_layout_for_the_same_commit_is_built_again(self):
        snapshot = self.publish()
        # What the earlier setup left: the pack's files and no venv, no mark.
        for name in ("packs/inference-deals/compiled/compiled.json", "contracts/c/1.json", "scripts/evaluators/inference_deals.py"):
            (self.pack / name).parent.mkdir(parents=True, exist_ok=True)
            (self.pack / name).write_text('{"contract_ref": "c@1"}')
        (self.pack / ".blobs").write_text("0 scripts/evaluators/inference_deals.py\n")
        r = self.setup_step(snapshot)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.pack / "venv" / "bin" / "python").exists())
        self.assertEqual(len(list(self.pack.glob(".ready*"))), 1)


if __name__ == "__main__":
    unittest.main()
