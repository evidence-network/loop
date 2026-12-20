"""Steps 01, 02, 03 and 12 on the live population: each node's own key and book, or NOT_CHECKED.

On a population with every data_dir, book_dir and node_id null (the file before the
lab run, kept as tests/fixtures/live/null) each step writes NOT_CHECKED with a `live node <name>` entry, never a crash or a FAIL,
and `loop.sh --stage 1 --population live` exits 0. With a fixture LAB_DIR (the
TEST keys of tests/fixtures/step02 as each node's plugin keys, and a book join.sh
makes here with them), step 01 seals with each node's key and PASSes, and step 02
appends to each node's book and gives NOT_CHECKED for the witness part when the
book has no witness; with the lab test witness (Step02LiveWitnessTest) it PASSes
on a listed key's receipt and FAILs on an unlisted, node-owned or too-early one. The tests that need a real tool SKIP and say so when it is missing.
"""
import base64
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402
import live  # noqa: E402

LIVE = ROOT / "population" / "live"
FIXTURE = ROOT / "tests" / "fixtures" / "live" / "population.json"
NULL = ROOT / "tests" / "fixtures" / "live" / "null"
TEST_KEYS = ROOT / "tests" / "fixtures" / "step02" / "rehearsal" / "keys"
NODE_KEYS = {"lab-1": "alice", "lab-2": "bob"}  # TEST keys only: never a live node's
TOOLS = Path(os.environ.get("LOOP_TOOLS") or Path.home() / ".cache" / "evidence-network-loop")
SEAL_TOOLS = (TOOLS / "01-seal" / "venv" / "bin" / "python", TOOLS / "01-seal" / "bin" / "cross_language")
CAPSULECTL = TOOLS / "bin" / "capsulectl"
# Where capsulectl finds its book plugin, as join.sh and the steps resolve it.
CAPSULECTL_BOOK = Path(os.environ.get("CAPSULECTL_PLUGIN_ROOTS") or TOOLS / "bin") / "capsulectl-book"
DRIVER = Path(os.environ.get("LOOP_STEP02_BOOK_BIN") or TOOLS / "02-book" / "bin" / "loop-step02-book")
JSONL_PLUGIN_ROOTS = os.environ.get("LOOP_JSONL_PLUGIN_ROOTS", "")
UNSET_LAB_DIR = ("book_dir names $LAB_DIR, which this step's environment does not set "
                 "(export it, or run the loop through lab/lab.sh loop)")


def need(tool, setup, optional=False):
    """Skip, naming the set-up, when `tool` is missing. A tool a set-up builds is an error under LOOP_REQUIRE_TOOLS=1;
    an `optional` one, which no set-up builds, is only skipped."""
    if not tool.is_file():
        msg = f"SKIPPED LOUDLY: {tool} is not installed; run {setup} (needs network)"
        if not optional and os.environ.get("LOOP_REQUIRE_TOOLS") == "1":  # CI, after the setups: a missing tool is an error
            raise RuntimeError(f"LOOP_REQUIRE_TOOLS=1: {msg}")
        print(msg, file=sys.stderr)
        raise unittest.SkipTest(msg)


def run_step(step, population, out, env=None):
    r = subprocess.run([sys.executable, "-B", str(ROOT / "steps" / step), "--population", str(population),
                        "--out", str(out)], capture_output=True, text=True, env=env, cwd=ROOT)
    return r


class LiveCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.findings = self.tmp / "findings"

    def step(self, step, population=LIVE, env=None):
        out = self.findings / step
        r = run_step(step, population, out, env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(finding.check(self.findings), [])
        record = json.loads((out / "finding.json").read_text())
        if step == "02-book":
            self.assert_02_rederives(record, population, out, env)
        return record

    def assert_02_rederives(self, record, population, out, env):
        """02's judge_live on a copy of only the cited files gives the same finding: what step 08 checks."""
        work = self.tmp / "again" / "02-book"
        shutil.rmtree(work.parent, ignore_errors=True)
        for p in record["proof"]:
            (work / p["path"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out / p["path"], work / p["path"])
        saved = dict(os.environ)
        os.environ.update(env or {})  # before the module loads: it reads LOOP_WITNESS_LISTING then
        try:
            loader = importlib.machinery.SourceFileLoader("step02_again", str(ROOT / "steps" / "02-book"))
            mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("step02_again", loader))
            loader.exec_module(mod)
            pop = json.loads((Path(population) / "population.json").read_text())
            again = mod.judge_live(pop, work, record["started"])
        finally:
            os.environ.clear()
            os.environ.update(saved)
        self.assertEqual((again["result"], again["not_checked"], again["detail"]),
                         (record["result"], record["not_checked"], record["detail"]))

    def assert_null_nodes(self, r, field="data_dir"):
        self.assertEqual(r["result"], "NOT_CHECKED")
        self.assertEqual(r["population"], "live")
        for name in ("lab-1", "lab-2", "lab-3"):
            self.assertIn(live.not_checked(name, field), r["not_checked"])
            self.assertIn(name, r["detail"])

    def lab(self):
        """A fixture LAB_DIR: each node's plugin data dir holds its TEST key pair. Returns (population dir, env)."""
        lab = self.tmp / "lab"
        for name, test in NODE_KEYS.items():
            keys = lab / "nodes" / name / ".local" / "share" / "capsules" / "keys"
            keys.mkdir(parents=True)
            for f in ("node-key.pem", "node-key.pub.pem"):
                shutil.copy(TEST_KEYS / test / f, keys / f)
            os.chmod(keys / "node-key.pem", 0o600)
        pop = self.tmp / "population" / "live"
        pop.mkdir(parents=True)
        shutil.copy(FIXTURE, pop / "population.json")
        return pop, lab, dict(os.environ, LAB_DIR=str(lab))


class CommittedLiveTest(LiveCase):
    """The committed file names the three lab nodes, each listed in nodes/; the null file, no node.
    No step needs a tool to say so."""

    def test_committed_file_names_the_listed_lab_nodes(self):
        pop = json.loads((LIVE / "population.json").read_text())
        # The operator's labels; each node's directory on the lab host keeps its lab-N name.
        self.assertEqual([n["name"] for n in pop["nodes"]], ["stevenmih-1", "stevenmih-2", "stevenmih-3"])
        for i, n in enumerate(pop["nodes"], 1):
            self.assertRegex(n["node_id"], r"^[0-9a-f]{64}$")
            self.assertTrue((ROOT / "nodes" / f"{n['node_id']}.json").is_file(), n["name"])
            self.assertEqual(n["host"], "lab")
            self.assertTrue(n["data_dir"].startswith(f"$LAB_DIR/nodes/lab-{i}/"), n)
            self.assertTrue(n["book_dir"].startswith(f"$LAB_DIR/nodes/lab-{i}/"), n)

    def test_null_file_is_all_null(self):
        pop = json.loads((NULL / "population.json").read_text())
        for n in pop["nodes"]:
            self.assertEqual(n, {"name": n["name"], "node_id": None, "host": "lab", "data_dir": None,
                                 "book_dir": None})

    def test_01_null_data_dir_is_not_checked(self):
        self.assert_null_nodes(self.step("01-seal", NULL))

    def test_02_null_data_dir_is_not_checked(self):
        r = self.step("02-book", NULL)
        self.assert_null_nodes(r, "data_dir")
        self.assert_null_nodes(r, "book_dir")
        self.assertEqual(set(r["pinned"]), {"capsulectl", "capsulectl-book"})

    def test_03_is_not_checked(self):
        self.assertEqual(self.step("03-advertise", NULL)["result"], "NOT_CHECKED")

    def test_12_null_node_id_is_not_checked(self):
        # No node is asked, so no console is reached: an address nothing answers on.
        r = self.step("12-join", NULL, env=dict(os.environ, LOOP_CONSOLE="http://127.0.0.1:9"))
        self.assertEqual(r["result"], "NOT_CHECKED")
        for name in ("lab-1", "lab-2", "lab-3"):
            self.assertIn({"what": f"live node {name}", "why": "node_id not set, or no nodes/<node_id>.json",
                           "issue": live.ISSUE}, r["not_checked"])

    def test_02_unexpanded_lab_dir_is_not_checked_naming_the_variable(self):
        pop = self.tmp / "population" / "live"
        pop.mkdir(parents=True)
        shutil.copy(FIXTURE, pop / "population.json")
        env = {k: v for k, v in os.environ.items() if k != "LAB_DIR"}
        r = self.step("02-book", pop, env)
        self.assertEqual(r["result"], "NOT_CHECKED")
        self.assertIn(live.not_checked("lab-1", "book_dir", UNSET_LAB_DIR), r["not_checked"])
        self.assertIn(live.not_checked("lab-2", "data_dir", UNSET_LAB_DIR.replace("book_dir", "data_dir")),
                      r["not_checked"])
        self.assertIn(f"node lab-1: not checked, {UNSET_LAB_DIR.replace('book_dir', 'data_dir')}; {UNSET_LAB_DIR}",
                      r["detail"])
        self.assertNotIn("not set or unreadable", r["detail"])

    def test_unexpanded_lab_dir_is_not_checked(self):
        pop = self.tmp / "population" / "live"
        pop.mkdir(parents=True)
        shutil.copy(FIXTURE, pop / "population.json")
        env = {k: v for k, v in os.environ.items() if k != "LAB_DIR"}
        r = self.step("01-seal", pop, env)
        self.assertEqual(r["result"], "NOT_CHECKED")
        self.assertIn(live.not_checked("lab-1"), r["not_checked"])

    def test_loop_stage_1_live_exits_0_with_no_fail(self):
        out = self.tmp / "loop"
        r = subprocess.run([str(ROOT / "loop.sh"), "--stage", "1", "--population", "live", "--out", str(out)],
                           capture_output=True, text=True, env=dict(os.environ, LOOP_CONSOLE="http://127.0.0.1:9"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split("\n")[:4],
                         ["01 seal NOT_CHECKED", "02 book NOT_CHECKED", "03 advertise PASS",
                          "12 join NOT_CHECKED"])
        self.assertNotIn("FAIL", r.stdout)


class LiveHelperTest(unittest.TestCase):
    def test_worst_over_the_nodes(self):
        self.assertEqual(live.worst(["PASS", "NOT_CHECKED", "PASS"]), "NOT_CHECKED")
        self.assertEqual(live.worst(["NOT_CHECKED", "FAIL"]), "FAIL")
        self.assertEqual(live.worst(["PASS", "PASS"]), "PASS")

    def test_lab_dir_is_expanded_and_unreadable_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "keys").mkdir()
            (Path(d) / "keys" / "node-key.pem").write_text("x")
            os.environ["LOOP_TEST_LAB"] = d
            try:
                node = {"data_dir": "$LOOP_TEST_LAB"}
                self.assertEqual(live.readable(node, "data_dir", "keys/node-key.pem"), Path(d))
                self.assertIsNone(live.readable(node, "data_dir", "keys/node-key.pub.pem"))
                self.assertIsNone(live.readable({"data_dir": None}, "data_dir"))
                self.assertIsNone(live.readable({}, "data_dir"))
            finally:
                del os.environ["LOOP_TEST_LAB"]

    def test_why_not_names_an_unset_variable_then_a_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            node = {"book_dir": "$LOOP_TEST_UNSET_DIR/join-book"}
            os.environ.pop("LOOP_TEST_UNSET_DIR", None)
            self.assertEqual(live.unexpanded(node, "book_dir"), ["LOOP_TEST_UNSET_DIR"])
            self.assertIn("book_dir names $LOOP_TEST_UNSET_DIR, which this step's environment does not set",
                          live.why_not(node, "book_dir", "checkpoint.seed"))
            os.environ["LOOP_TEST_UNSET_DIR"] = d
            try:
                (Path(d) / "join-book" / "book" / "book" / "records").mkdir(parents=True)
                self.assertEqual(live.unexpanded(node, "book_dir"), [])
                self.assertEqual(live.why_not(node, "book_dir", "checkpoint.seed"),
                                 "book_dir has no readable checkpoint.seed")
                self.assertEqual(live.why_not({"book_dir": None}, "book_dir"), "book_dir not set or unreadable")
            finally:
                del os.environ["LOOP_TEST_UNSET_DIR"]


class Step01LiveTest(LiveCase):
    def setUp(self):
        super().setUp()
        for t in SEAL_TOOLS:
            need(t, "steps/01-seal.setup.sh")
        self.pop, self.lab_dir, self.env = self.lab()

    def publish(self, listed_keys=None):
        """Give each node a node_id and a nodes/<node_id>.json listing its TEST public key (or `listed_keys[name]`);
        returns the env that points the step at that directory."""
        import importlib.machinery, importlib.util
        loader = importlib.machinery.SourceFileLoader("step01_seal", str(ROOT / "steps" / "01-seal"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("step01_seal", loader))
        loader.exec_module(mod)
        pop = json.loads((self.pop / "population.json").read_text())
        nodes = self.tmp / "published-nodes"
        nodes.mkdir()
        for i, n in enumerate(pop["nodes"]):
            n["node_id"] = f"{i + 1:064x}"
            key = (listed_keys or {}).get(n["name"]) or mod.raw_public_hex(TEST_KEYS / NODE_KEYS[n["name"]] / "node-key.pub.pem")
            (nodes / f"{n['node_id']}.json").write_text(json.dumps({"node_id": n["node_id"], "key_id": key}))
        (self.pop / "population.json").write_text(json.dumps(pop))
        return dict(self.env, LOOP_NODES_DIR=str(nodes))

    def test_a_node_listing_another_key_fails(self):
        r = self.step("01-seal", self.pop, self.publish({"lab-2": "f" * 64}))
        self.assertEqual(r["result"], "FAIL")
        self.assertIn("node lab-2: signature: authored under key", r["detail"])
        self.assertIn("the node publishes in nodes/", r["detail"])

    def test_each_node_seals_with_its_own_key_and_passes(self):
        r = self.step("01-seal", self.pop, self.publish())
        self.assertEqual(r["result"], "PASS", r["detail"])
        for name, test in NODE_KEYS.items():
            self.assertIn(f"node {name}: Class 1 ok", r["detail"])
            self.assertIn(f"{name}/capsule.json", [p["path"] for p in r["proof"]])
            capsule = json.loads((self.findings / "01-seal" / name / "capsule.json").read_text())
            checks = json.loads((self.findings / "01-seal" / name / "checks.json").read_text())
            self.assertTrue(checks["checks"]["key"]["ok"])
            self.assertIn(capsule["key_id"], checks["checks"]["key"]["detail"])
        # The producer signature is verified in Go, so a PASS leaves nothing outside its assertion.
        self.assertEqual(r["not_checked"], [])
        self.assertIn("producer signature authored under", r["detail"])
        self.assertTrue(all(json.loads((self.findings / "01-seal" / n / "checks.json").read_text())
                            ["checks"]["signature"]["state"] == "ok" for n in NODE_KEYS))

    def test_a_node_with_no_published_listing_is_not_checked(self):
        pop = json.loads((self.pop / "population.json").read_text())
        for i, n in enumerate(pop["nodes"]):
            n["node_id"] = f"{i:064x}" if i else None  # one has a node_id with no listing, one has no node_id
        (self.pop / "population.json").write_text(json.dumps(pop))
        nodes = self.tmp / "no-nodes"
        nodes.mkdir()
        r = self.step("01-seal", self.pop, dict(self.env, LOOP_NODES_DIR=str(nodes)))
        self.assertEqual(r["result"], "NOT_CHECKED")
        self.assertEqual({n["what"] for n in r["not_checked"]},
                         {"the producer envelope signature, verified in a second language"})
        self.assertEqual(len(r["not_checked"]), len(NODE_KEYS))

    def test_a_node_with_another_nodes_public_key_fails(self):
        keys = self.lab_dir / "nodes" / "lab-2" / ".local" / "share" / "capsules" / "keys"
        shutil.copy(TEST_KEYS / "alice" / "node-key.pub.pem", keys / "node-key.pub.pem")
        r = self.step("01-seal", self.pop, self.env)
        self.assertEqual(r["result"], "FAIL")
        self.assertIn("node lab-2: key:", r["detail"])
        self.assertIn("node lab-1: Class 1 ok", r["detail"])

    def test_one_null_node_makes_the_finding_not_checked_and_lists_both(self):
        pop = json.loads((self.pop / "population.json").read_text())
        pop["nodes"][1]["data_dir"] = None
        (self.pop / "population.json").write_text(json.dumps(pop))
        r = self.step("01-seal", self.pop, self.env)
        self.assertEqual(r["result"], "NOT_CHECKED")
        self.assertIn("node lab-1: Class 1 ok", r["detail"])
        self.assertIn("node lab-2: not checked, data_dir not set or unreadable", r["detail"])
        self.assertIn(live.not_checked("lab-2"), r["not_checked"])
        self.assertNotIn(live.not_checked("lab-1"), r["not_checked"])


class JoinedLab(LiveCase):
    """Each node's book is made here by join.sh with its TEST key, as lab/lab.sh join makes it. A new book is a
    month-windowed shelf (book/book/shelf.db); join_env can make it the JSONL store the first lab nodes have."""
    join_env = {}
    store = "shelf.db"

    def setUp(self):
        super().setUp()
        need(CAPSULECTL, "steps/12-join.setup.sh")
        if "CAPSULECTL_PLUGIN_ROOTS" not in self.join_env:
            need(CAPSULECTL_BOOK, "steps/12-join.setup.sh")
        if shutil.which("openssl") is None:
            self.skipTest("SKIPPED LOUDLY: openssl is not installed; join.sh needs it")
        plugin = self.join_env.get("CAPSULECTL_PLUGIN_ROOTS")
        if plugin is not None:
            need(Path(plugin or "/nonexistent") / "capsulectl-book", "LOOP_JSONL_PLUGIN_ROOTS=<dir with a capsulectl-book built "
                 "before evidencebook#805, e.g. evidencebook d4515d78~1: go build ./cmd/capsulectl-book in capsulectl/ (report/go/ since evidencebook#2131)>",
                 optional=True)
        self.pop, self.lab_dir, self.env = self.lab()
        for name in NODE_KEYS:
            home = self.lab_dir / "nodes" / name
            ctl = self.tmp / f"{name}-controller.pem"  # a TEST controller key, made here
            subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(ctl)], check=True,
                           capture_output=True)
            r = subprocess.run([str(ROOT / "join.sh"), "--name", name, "--node-key",
                                str(home / ".local/share/capsules/keys/node-key.pem"), "--controller-key", str(ctl),
                                "--out", str(self.tmp / "join" / name), "--home", str(home / "join-book")],
                               capture_output=True, text=True, env=dict(self.env, **self.join_env))
            self.assertEqual(r.returncode, 0, r.stderr)
            (home / "join-book" / "node.seed").unlink()  # as lab/lab.sh join does


class Step02LiveTest(JoinedLab):
    def records(self, name):
        """The headers of the node's book records, through capsulectl (`cll list --all` for the entries and the
        book's own store for what they carry), so the same read serves a windowed shelf and a JSONL store."""
        home = self.lab_dir / "nodes" / name / "join-book"
        env = dict(os.environ, XDG_CONFIG_HOME=str(home / "config"),
                   CAPSULECTL_PLUGIN_ROOTS=os.environ.get("CAPSULECTL_PLUGIN_ROOTS", str(CAPSULECTL.parent)))
        r = subprocess.run([str(CAPSULECTL), "cll", "list", "--profile", name, "--all", "--limit", "1000"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return [{"header": {"subject_ref": e.get("capsule_id")}, "record_id": e["record_id"]}
                for e in json.loads(r.stdout)["entries"]]

    def test_each_node_appends_to_its_own_book_and_only_the_witness_is_not_checked(self):
        before = {name: len(self.records(name)) for name in NODE_KEYS}
        r = self.step("02-book", self.pop, self.env)
        self.assertEqual(r["result"], "NOT_CHECKED", r["detail"])
        self.assertEqual([n["what"] for n in r["not_checked"]],
                         ["a witness receipt on the book's checkpoint, and its verification"])
        for name in NODE_KEYS:
            checks = json.loads((self.findings / "02-book" / name / "checks.json").read_text())["checks"]
            self.assertTrue(all(c["ok"] for c in checks.values()), checks)
            self.assertEqual(set(checks), {"bundle", "membership", "record", "position", "signer", "checkpoint",
                                           "node_key"})
            self.assertIn(f"node {name}: book {name}-book", r["detail"])
            self.assertGreater(len(self.records(name)), before[name])
            capsule = json.loads((self.findings / "02-book" / name / "capsule.json").read_text())
            self.assertIn(capsule["capsule_id"], [rec["header"].get("subject_ref") for rec in self.records(name)])
        self.assertFalse(list(self.findings.rglob("*.seed")), "the node key's seed copy stayed in the findings")

    def test_another_nodes_key_on_a_book_fails(self):
        # lab-2's data_dir now holds lab-1's key: it is not the key lab-2's book was bound to.
        keys = self.lab_dir / "nodes" / "lab-2" / ".local" / "share" / "capsules" / "keys"
        shutil.copy(TEST_KEYS / "alice" / "node-key.pem", keys / "node-key.pem")
        r = self.step("02-book", self.pop, self.env)
        self.assertEqual(r["result"], "FAIL")
        self.assertIn("node lab-2", r["detail"])
        self.assertIn("node_key (node key", r["detail"])

    def test_a_null_book_dir_is_not_checked_for_that_node(self):
        pop = json.loads((self.pop / "population.json").read_text())
        pop["nodes"][0]["book_dir"] = None
        (self.pop / "population.json").write_text(json.dumps(pop))
        r = self.step("02-book", self.pop, self.env)
        self.assertEqual(r["result"], "NOT_CHECKED")
        self.assertIn(live.not_checked("lab-1", "book_dir"), r["not_checked"])
        self.assertIn("node lab-1: not checked, book_dir not set or unreadable", r["detail"])
        self.assertIn("node lab-2: book lab-2-book", r["detail"])

    def test_a_book_profile_named_lab_n_is_found_under_an_operator_label(self):
        # lab/lab.sh join names each book profile lab-N; population.json names the node by its operator's label.
        pop = json.loads((self.pop / "population.json").read_text())
        for i, n in enumerate(pop["nodes"], 1):
            n["name"] = f"operator-{i}"
        (self.pop / "population.json").write_text(json.dumps(pop))
        r = self.step("02-book", self.pop, self.env)
        self.assertEqual(r["result"], "NOT_CHECKED", r["detail"])
        self.assertEqual([n["what"] for n in r["not_checked"]],
                         ["a witness receipt on the book's checkpoint, and its verification"])
        self.assertIn("node operator-1: book lab-1-book", r["detail"])
        self.assertIn("node operator-2: book lab-2-book", r["detail"])


class Step02LiveJsonlBookTest(Step02LiveTest):
    """The same assertions on a JSONL book, the store lab-1..4 were created with. A current capsulectl-book writes a
    live book only as a windowed shelf (a SOURCE_DATE_EPOCH book is JSONL but refuses live writes), so the join runs
    with a capsulectl-book built before evidencebook#805, in LOOP_JSONL_PLUGIN_ROOTS; the test skips without it."""
    join_env = {"CAPSULECTL_PLUGIN_ROOTS": JSONL_PLUGIN_ROOTS}
    store = "records"

    def test_the_book_is_a_jsonl_store(self):
        book = self.lab_dir / "nodes" / "lab-1" / "join-book" / "book" / "book"
        self.assertTrue((book / "records" / "records.jsonl").is_file())
        self.assertFalse((book / "shelf.db").exists())


class Step02LiveWindowedBookTest(JoinedLab):
    def test_a_fresh_join_is_a_windowed_shelf_and_step_02_records_its_window(self):
        book = self.lab_dir / "nodes" / "lab-1" / "join-book" / "book" / "book"
        self.assertTrue((book / "shelf.db").is_file())
        self.assertFalse((book / "records").exists())
        r = self.step("02-book", self.pop, self.env)
        self.assertEqual([n["what"] for n in r["not_checked"]],
                         ["a witness receipt on the book's checkpoint, and its verification"], r["detail"])
        inputs = json.loads((self.findings / "02-book" / "lab-1" / "inputs.json").read_text())
        self.assertEqual(inputs["book_id"], "lab-1-book")
        self.assertRegex(inputs["window"], r"^lab-1-book/\d{4}-\d{2}$")
        self.assertIn(inputs["window"], inputs["windows"])


class Step02LiveChecksWindowTest(unittest.TestCase):
    """live_checks holds a windowed book's header, coordinates and checkpoint to the window of that book."""

    def setUp(self):
        loader = importlib.machinery.SourceFileLoader("step02_for_window", str(ROOT / "steps" / "02-book"))
        self.m = importlib.util.module_from_spec(importlib.util.spec_from_loader("step02_for_window", loader))
        loader.exec_module(self.m)

    def checks(self, window, windows):
        import hashlib
        header = {"book_id": "lab-1-book/2026-11", "seq": 5, "subject_ref": "cap"}
        digest = hashlib.sha256(self.m.jcs(header)).hexdigest()
        bundle = {"root": "rec", "records": [{"capsule_id": "rec", "key_id": "n", "model_attestation": {
                      "compute_attestation": {"agent_input_digest": digest}}}],
                  "completeness_certificate": {"memberships": {"rec": {"log_coordinates": {
                      "log_id": "lab-1-book/2026-11", "seq": 5}}}},
                  "extensions": {"producer-key/v1": {"public_key": "n"}},
                  "checkpoint": {"key_id": "k", "log_id": "lab-1-book/2026-11", "mmr_size": 9}}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "verify.json").write_text(json.dumps({"verdict": "VALID"}))
            (Path(d) / "bundle.json").write_text(json.dumps(bundle))
            (Path(d) / "book-record.json").write_text(json.dumps({"record_id": "rec", "header": header}))
            return self.m.live_checks(0, Path(d), "cap", {"sequence": 5}, "n", "lab-1-book", "k", window, windows)

    def test_the_book_s_own_listed_window_holds(self):
        c = self.checks("lab-1-book/2026-11", ["lab-1-book/2026-10", "lab-1-book/2026-11"])
        self.assertTrue(all(c[k]["ok"] for k in ("record", "position", "signer", "checkpoint")), c)

    def test_another_books_window_a_bad_month_or_an_unlisted_one_holds_nothing(self):
        for window, windows in (("lab-2-book/2026-11", ["lab-2-book/2026-11"]),
                                ("lab-1-book/2026-13", ["lab-1-book/2026-13"]),
                                ("lab-1-book/2026-11", ["lab-1-book/2026-10"])):
            c = self.checks(window, windows)
            self.assertFalse(any(c[k]["ok"] for k in ("record", "position", "checkpoint")), window)


class Step02LiveVerifyTest(JoinedLab):
    """Step 08 re-derives live step 02 from its proof alone, on books join.sh made here (loop#188)."""

    def setUp(self):
        super().setUp()
        self.recorded = self.step("02-book", self.pop, self.env)
        (self.findings / "run.json").write_text(json.dumps({"population": "live", "stage": "1",
                                                            "started": "2026-10-31T00:00:00Z", "steps": ["02", "08"]}))
        loader = importlib.machinery.SourceFileLoader("step08_for_02", str(ROOT / "steps" / "08-verify"))
        self.v = importlib.util.module_from_spec(importlib.util.spec_from_loader("step08_for_02", loader))
        loader.exec_module(self.v)

    def verify(self):
        out = self.findings / "08-verify"
        shutil.rmtree(out, ignore_errors=True)
        self.v.main(["--population", str(self.pop), "--out", str(out)])
        return (json.loads((out / "finding.json").read_text()),
                {e["dir"]: e for e in json.loads((out / "verified.json").read_text())["steps"]})

    def plant(self, edit):
        d = self.findings / "02-book"
        edit(d)
        rec = json.loads((d / "finding.json").read_text())
        for p in rec["proof"]:
            p["sha256"] = finding.sha256(d / p["path"])
        (d / "finding.json").write_text(json.dumps(rec, indent=2, sort_keys=True) + "\n")
        return self.verify()

    def test_live_02_is_reproduced_from_its_proof(self):
        f, entries = self.verify()
        e = entries["02-book"]
        self.assertEqual(e["status"], "reproduced", e["problems"])
        self.assertEqual(e["rederived"]["result"], self.recorded["result"])
        # Every node read, nothing missing: nodes.json is borne out. The scratch nodes have no nodes/ listing, so
        # each one's key and book are 02's reading, and only that is named.
        named = [nc["what"] for nc in f["not_checked"] if nc["what"].startswith("step 02")]
        self.assertEqual(named, ["step 02: node lab-1's key, book and trusted keys", "step 02: node lab-2's key, book and trusted keys"])

    def test_a_bundle_altered_after_the_run_fails(self):
        def forge(d):
            b = json.loads((d / "lab-1" / "bundle.json").read_text())
            b["checkpoint"]["mmr_size"] = 999
            (d / "lab-1" / "bundle.json").write_text(json.dumps(b))
        f, entries = self.plant(forge)
        self.assertEqual(f["result"], "FAIL", f["detail"])

    def test_a_node_key_not_bound_to_its_book_fails(self):
        def forge(d):
            i = json.loads((d / "lab-1" / "inputs.json").read_text())
            i["bound"] = ["00" * 32]
            (d / "lab-1" / "inputs.json").write_text(json.dumps(i))
        f, entries = self.plant(forge)
        self.assertEqual(f["result"], "FAIL", f["detail"])

    def test_a_node_dropped_from_nodes_json_fails(self):
        def drop(d):
            n = json.loads((d / "nodes.json").read_text())
            n["nodes"].pop("lab-1")
            (d / "nodes.json").write_text(json.dumps(n))
        f, entries = self.plant(drop)
        self.assertEqual(f["result"], "FAIL", f["detail"])

    def test_a_cited_checks_file_the_judge_does_not_give_fails(self):
        def forge(d):
            c = json.loads((d / "lab-1" / "checks.json").read_text())
            c["checks"]["signer"]["detail"] = "x"
            (d / "lab-1" / "checks.json").write_text(json.dumps(c))
        f, entries = self.plant(forge)
        self.assertEqual(f["result"], "FAIL", f["detail"])
        self.assertIn("lab-1/checks.json re-derived is not the recorded", f["detail"])

    def test_a_node_key_its_listing_does_not_publish_fails(self):
        nodes = self.tmp / "nodes"
        nodes.mkdir()
        node_id = json.loads((self.pop / "population.json").read_text())["nodes"][0].get("node_id") or "n1"
        pop = json.loads((self.pop / "population.json").read_text())
        pop["nodes"][0]["node_id"] = node_id
        (self.pop / "population.json").write_text(json.dumps(pop))
        (nodes / f"{node_id}.json").write_text(json.dumps({"node_id": node_id, "key_id": "ab" * 32}))
        saved = os.environ.get("LOOP_NODES_DIR")
        os.environ["LOOP_NODES_DIR"] = str(nodes)
        try:
            f, entries = self.verify()
        finally:
            os.environ.pop("LOOP_NODES_DIR") if saved is None else os.environ.__setitem__("LOOP_NODES_DIR", saved)
        self.assertEqual(f["result"], "FAIL", f["detail"])
        self.assertIn("node_pub is not the key", f["detail"])

    def test_an_unlisted_node_key_is_named_as_02s_reading(self):
        f, entries = self.verify()
        self.assertTrue(any(x["what"].startswith("step 02: node lab-1's key") for x in f["not_checked"]), f["not_checked"])

    def test_a_witness_listing_not_the_repositorys_fails(self):
        def forge(d):
            (d / "witnesses.json").write_text('{"witnesses": []}\n')
            rec = json.loads((d / "finding.json").read_text())
            if "witnesses.json" not in [p["path"] for p in rec["proof"]]:
                rec["proof"].append({"path": "witnesses.json", "sha256": ""})
            (d / "finding.json").write_text(json.dumps(rec))
        f, entries = self.plant(forge)
        self.assertEqual(f["result"], "FAIL", f["detail"])
        self.assertIn("witnesses.json is not the repository's", f["detail"])

    def test_a_failed_stage_reproduces_its_fail(self):
        keys = self.lab_dir / "nodes" / "lab-2" / ".local" / "share" / "capsules" / "keys"
        (keys / "node-key.pem").write_text("not a key")
        self.recorded = self.step("02-book", self.pop, self.env)
        self.assertEqual(self.recorded["result"], "FAIL")
        f, entries = self.verify()
        self.assertEqual(entries["02-book"]["status"], "reproduced", entries["02-book"]["problems"])

    def test_an_old_shape_bundle_is_not_reproduced_even_after_the_listing_changes(self):
        shutil.rmtree(self.findings / "02-book")
        shutil.copytree(ROOT / "findings" / "2026-10-31-live-6" / "02-book", self.findings / "02-book")
        other = self.tmp / "other-witnesses.json"
        other.write_text('{"witnesses": []}\n')
        saved = os.environ.get("LOOP_WITNESS_LISTING")
        os.environ["LOOP_WITNESS_LISTING"] = str(other)
        try:
            f, entries = self.verify()
        finally:
            os.environ.pop("LOOP_WITNESS_LISTING") if saved is None else os.environ.__setitem__("LOOP_WITNESS_LISTING", saved)
        self.assertEqual(entries["02-book"]["status"], "not_reproduced", entries["02-book"]["problems"])

    def test_a_malformed_append_fails_its_node_not_the_step(self):
        loader = importlib.machinery.SourceFileLoader("step02_append", str(ROOT / "steps" / "02-book"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("step02_append", loader))
        loader.exec_module(mod)
        real = mod.subprocess.run

        def run(cmd, *a, **k):
            r = real(cmd, *a, **k)
            if "append" in cmd[1:3]:
                r = subprocess.CompletedProcess(r.args, 0, "[]\n", r.stderr)
            return r
        out = self.tmp / "m" / "02-book"
        saved = dict(os.environ)
        os.environ.update(self.env)
        try:
            mod.subprocess = types.SimpleNamespace(**{**vars(subprocess), "run": run})
            pop = json.loads((self.pop / "population.json").read_text())
            self.assertEqual(mod.main_live(pop, out, "2026-10-31T00:00:00Z"), 0)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        f = json.loads((out / "finding.json").read_text())
        self.assertEqual(f["result"], "FAIL", f["detail"])
        self.assertIn("the node's key or book could not be read", f["detail"])
        again = mod.judge_live(pop, out, f["started"])
        self.assertEqual(again["detail"], f["detail"])

    def test_an_old_shape_live_02_bundle_is_not_reproduced(self):
        shutil.rmtree(self.findings / "02-book")
        shutil.copytree(ROOT / "findings" / "2026-10-31-live-6" / "02-book", self.findings / "02-book")
        f, entries = self.verify()
        self.assertEqual(entries["02-book"]["status"], "not_reproduced")
        self.assertIn("its proof holds no nodes.json", entries["02-book"]["not_checked"]["why"])


LIVE8_02 = ROOT / "findings" / "2026-10-31-live-8" / "02-book"


class Step02ReceiptOfflineTest(unittest.TestCase):
    """02's offline receipt check (loop#219), on the real live-8 receipts the lab test witness gave: the step 02
    driver's lab-check verifies each under the listed key over the book's COSE checkpoint statement."""

    def setUp(self):
        need(DRIVER, "steps/02-book.setup.sh")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.out = self.tmp / "02-book"
        shutil.copytree(LIVE8_02, self.out)
        loader = importlib.machinery.SourceFileLoader("step02_receipt", str(ROOT / "steps" / "02-book"))
        self.m = importlib.util.module_from_spec(importlib.util.spec_from_loader("step02_receipt", loader))
        self.env = mock_env(LOOP_STEP02_BOOK_BIN=str(DRIVER))
        self.env.start()
        self.addCleanup(self.env.stop)
        loader.exec_module(self.m)
        self.node = self.out / "stevenmih-1"
        self.entries = json.loads((self.out / "witnesses.json").read_text())["witnesses"]

    def check(self):
        status = json.loads((self.node / "witness-status.json").read_text())
        return self.m.receipt_signature(DRIVER, self.node, status, self.entries, self.m.appended_checkpoint(self.node))

    def test_a_real_receipt_verifies_offline(self):
        c = self.check()
        self.assertTrue(c["ok"], c)

    def test_a_receipt_with_a_flipped_byte_fails(self):
        p = self.node / "witness-status.json"
        st = json.loads(p.read_text())
        raw = bytearray(base64.b64decode(st["receipt"]["Bytes"]))
        raw[-1] ^= 1  # the signature's last byte
        st["receipt"]["Bytes"] = base64.b64encode(bytes(raw)).decode()
        p.write_text(json.dumps(st))
        self.assertFalse(self.check()["ok"])

    def test_a_listing_with_another_key_under_the_receipts_id_fails(self):
        kid = self.entries[0]["key_id"]
        p = self.node / "witness-status.json"
        st = json.loads(p.read_text())
        # Only the listed key verifies: re-pointing the entry at another key id leaves the receipt unlisted.
        self.entries = [dict(self.entries[0], key_id="ab" * 32)]
        self.assertFalse(self.check()["ok"])
        self.entries = [dict(self.entries[0], key_id=kid)]
        self.assertTrue(self.check()["ok"])

    def test_a_statement_not_the_bundles_checkpoint_fails(self):
        p = self.node / "bundle.json"
        b = json.loads(p.read_text())
        b["checkpoint"]["mmr_size"] += 2
        p.write_text(json.dumps(b))
        c = self.check()
        self.assertFalse(c["ok"])
        self.assertIn("not the one the bundle carries", c["detail"])

    def test_another_nodes_receipt_fails_lab_check(self):
        shutil.copy(self.out / "stevenmih-2" / "witness-status.json", self.node / "witness-status.json")
        c = self.check()
        self.assertFalse(c["ok"])
        self.assertIn("does not verify under witness key", c["detail"])  # lab-check's own verdict, not only openssl's

    def mark_and_judge(self):
        for p in self.out.glob("*/inputs.json"):  # the live-8 receipts, judged as a run with the offline check
            i = json.loads(p.read_text())
            i["receipt_check"] = self.m.RECEIPT_CHECK
            p.write_text(json.dumps(i, indent=2, sort_keys=True) + "\n")
        return self.judge()

    def judge(self):
        pop = json.loads((ROOT / "population" / "live" / "population.json").read_text())
        self.m.judge_live(pop, self.out, json.loads((self.out / "finding.json").read_text())["started"])
        return json.loads((self.out / "finding.json").read_text())

    def test_a_marked_run_without_the_driver_or_openssl_is_not_checked(self):
        need(CAPSULECTL, "steps/12-join.setup.sh")  # judging the run needs it before it comes to the driver
        from unittest import mock
        for tool in ("driver", "openssl_ed25519"):
            with mock.patch.object(self.m, tool, return_value=None if tool == "driver" else False):
                f = self.mark_and_judge()
            self.assertEqual(f["result"], "NOT_CHECKED", tool)
            self.assertTrue(any("witness receipt's signature" in x["what"] for x in f["not_checked"]), tool)
            for name in ("stevenmih-1", "stevenmih-2", "stevenmih-3"):
                checks = json.loads((self.out / name / "checks.json").read_text())["checks"]
                self.assertNotIn("witness_signature", checks)

    def test_08_names_an_unmarked_run_and_holds_a_marked_one(self):
        (self.tmp / "run.json").write_text(json.dumps({"population": "live", "stage": "1",
                                                       "started": "2026-10-31T00:00:00Z", "steps": ["02", "08"]}))
        loader = importlib.machinery.SourceFileLoader("step08_receipt", str(ROOT / "steps" / "08-verify"))
        v = importlib.util.module_from_spec(importlib.util.spec_from_loader("step08_receipt", loader))
        loader.exec_module(v)

        def verify():
            shutil.rmtree(self.tmp / "08-verify", ignore_errors=True)
            v.main(["--population", str(ROOT / "population" / "live"), "--out", str(self.tmp / "08-verify")])
            return (json.loads((self.tmp / "08-verify" / "finding.json").read_text()),
                    {e["dir"]: e for e in json.loads((self.tmp / "08-verify" / "verified.json").read_text())["steps"]})
        # 08 compares verify.json byte for byte, and live-8's is what the capsulectl of its day printed: judge the
        # unmarked run again with the installed one, leaving its receipts as live-8 found them.
        self.judge()
        f, entries = verify()  # before the offline check, its receipts are capsulectl's reading
        self.assertEqual(entries["02-book"]["status"], "reproduced", entries["02-book"]["problems"])
        receipts = "step 02: each witness receipt's verified state"  # its issue also names 08's other gaps
        self.assertIn((receipts, v.WITNESS_ISSUE), {(x["what"], x["issue"]) for x in f["not_checked"]})
        self.mark_and_judge()
        f, entries = verify()
        self.assertEqual(entries["02-book"]["status"], "reproduced", entries["02-book"]["problems"])
        self.assertNotIn(receipts, {x["what"] for x in f["not_checked"]})
        from unittest import mock
        with mock_env(LOOP_STEP02_BOOK_BIN=str(self.tmp / "no-driver")):  # a marked run is never held on trust
            _, entries = verify()
        self.assertEqual(entries["02-book"]["status"], "not_reproduced")
        with mock.patch.object(v, "openssl_ed25519", return_value=False):
            _, entries = verify()
        self.assertEqual(entries["02-book"]["status"], "not_reproduced")


class Step02ReceiptOpensslTest(unittest.TestCase):
    """02's check of each receipt apart from the Rust crates that sign lab receipts (loop#219): the signed bytes are
    rebuilt from bundle.json's checkpoint and openssl verifies them. The fixed vectors are the live-8 receipts the lab
    test witness gave, committed with their key in findings/2026-10-31-live-8/02-book; no driver is needed."""

    def setUp(self):
        loader = importlib.machinery.SourceFileLoader("step02_openssl", str(ROOT / "steps" / "02-book"))
        self.m = importlib.util.module_from_spec(importlib.util.spec_from_loader("step02_openssl", loader))
        loader.exec_module(self.m)
        if not self.m.openssl_ed25519():
            self.skipTest("openssl 3.0 or later is not installed")
        self.key = json.loads((LIVE8_02 / "witnesses.json").read_text())["witnesses"][0]["key_id"]
        self.nodes = sorted(p.parent for p in LIVE8_02.glob("*/witness-status.json"))

    def held(self, node, receipt=None, key=None, cp=None):
        receipt = receipt or json.loads((node / "witness-status.json").read_text())["receipt"]
        return self.m.receipt_openssl(receipt, key or self.key, cp or self.m.appended_checkpoint(node))

    def test_each_live8_receipt_verifies_under_the_listed_key(self):
        self.assertEqual(len(self.nodes), 3)
        for node in self.nodes:
            ok, detail = self.held(node)
            self.assertTrue(ok, (node.name, detail))

    def test_a_flipped_signature_byte_fails(self):
        receipt = json.loads((self.nodes[0] / "witness-status.json").read_text())["receipt"]
        raw = bytearray(base64.b64decode(receipt["Bytes"]))
        raw[-1] ^= 1
        self.assertFalse(self.held(self.nodes[0], dict(receipt, Bytes=base64.b64encode(bytes(raw)).decode()))[0])

    def test_another_key_fails(self):
        self.assertFalse(self.held(self.nodes[0], key="ab" * 32)[0])

    def test_another_checkpoint_fails(self):
        cp = self.m.appended_checkpoint(self.nodes[0])
        for k, v in (("root", "00" * 32), ("mmr_size", cp["mmr_size"] + 2), ("timestamp", "2026-10-31T00:00:00Z")):
            ok, detail = self.held(self.nodes[0], cp=dict(cp, **{k: v}))
            self.assertFalse(ok, k)
            self.assertIn("entry hash", detail)

    def test_another_nodes_receipt_fails(self):
        other = json.loads((self.nodes[1] / "witness-status.json").read_text())["receipt"]
        self.assertFalse(self.held(self.nodes[0], receipt=other)[0])

    def test_a_receipt_not_for_a_one_entry_tree_fails(self):
        receipt = json.loads((self.nodes[0] / "witness-status.json").read_text())["receipt"]
        for k, v in (("TreeSize", 2), ("LeafIndex", 5)):
            ok, detail = self.held(self.nodes[0], receipt=dict(receipt, **{k: v}))
            self.assertFalse(ok, k)
            self.assertIn("one-entry", detail)

    def test_the_signing_body_is_written_as_cll_writes_it(self):
        # checkpointed-local-log's json_escape: below 0x20 and from 0x7f up as lowercase \\uXXXX, a surrogate pair
        # beyond the BMP, the usual short escapes.
        self.assertEqual(self.m.cll_json('a"\\\n\x01\x7fé\U0001f600'),
                         '"a\\"\\\\\\n\\u0001\\u007f\\u00e9\\ud83d\\ude00"')
        self.assertEqual(self.m.cll_json(97), "97")


def mock_env(**values):
    from unittest import mock
    return mock.patch.dict(os.environ, values)


class Step02LiveWitnessTest(JoinedLab):
    """The lab test witness (lab/witness.py, signing with step 02's driver) gives each book's checkpoint a
    receipt; step 02 checks it against a listing made here. Every key is a TEST key made here."""

    def setUp(self):
        super().setUp()
        need(DRIVER, "steps/02-book.setup.sh")
        self.keys = self.tmp / "witness"
        self.keys.mkdir(mode=0o700)
        self.cert, tls = self.keys / "tls-cert.pem", self.keys / "tls-key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-keyout", str(tls), "-out", str(self.cert), "-days", "1", "-subj", "/CN=test",
                        "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
        self.tls = tls
        self.listing = self.tmp / "witnesses.json"
        self.env = dict(self.env, LOOP_WITNESS_LISTING=str(self.listing), LOOP_WITNESS_CA=str(self.cert),
                        LOOP_STEP02_BOOK_BIN=str(DRIVER))

    def key(self, name, source=None):
        """A witness key (a new TEST key, or a copy of `source`) and its public key id."""
        pem = self.keys / f"{name}.pem"
        if source:
            shutil.copy(source, pem)
        else:
            subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(pem)], check=True,
                           capture_output=True)
        os.chmod(pem, 0o600)
        der = subprocess.run(["openssl", "pkey", "-in", str(pem), "-pubout", "-outform", "DER"],
                             check=True, capture_output=True).stdout
        return pem, der[12:].hex()

    def list_keys(self, *entries):
        self.listing.write_text(json.dumps({"witnesses": [
            {"name": "lab-test-witness", "key_id": k, "not_before": nb} for k, nb in entries]}))

    def serve(self, pem, at=None):
        """Start the witness with this key; returns its port."""
        p = subprocess.Popen([sys.executable, "-B", str(ROOT / "lab" / "witness.py"), "serve", "--key", str(pem),
                              "--cert", str(self.cert), "--tls-key", str(self.tls), "--port", "0",
                              "--driver", str(DRIVER), *(["--at", at] if at else [])],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.terminate)
        return int(p.stdout.readline().rsplit(":", 1)[1])

    def configure(self, port, key_id):
        """Point each node's book profile at the witness, as lab/lab.sh witness does."""
        for name in NODE_KEYS:
            r = subprocess.run([str(CAPSULECTL), "profile", "update", "--profile", name, "--checkpoint-endpoint",
                                f"https://127.0.0.1:{port}", "--checkpoint-public-key", key_id],
                               capture_output=True, text=True,
                               env=dict(self.env, XDG_CONFIG_HOME=str(self.lab_dir / "nodes" / name / "join-book" /
                                                                     "config")))
            self.assertEqual(r.returncode, 0, r.stderr)

    def witnessed(self, pem, key_id, at=None):
        self.configure(self.serve(pem, at), key_id)
        return self.step("02-book", self.pop, self.env)

    def test_08_names_a_verified_receipt_as_capsulectls_reading(self):
        pem, kid = self.key("w1")
        self.list_keys((kid, "2026-01-01T00:00:00Z"))
        r = self.witnessed(pem, kid)
        self.assertEqual(r["result"], "PASS", r["detail"])
        (self.findings / "run.json").write_text(json.dumps({"population": "live", "stage": "1",
                                                            "started": "2026-10-31T00:00:00Z", "steps": ["02", "08"]}))
        saved = dict(os.environ)
        os.environ.update(self.env)
        try:
            loader = importlib.machinery.SourceFileLoader("step08_w", str(ROOT / "steps" / "08-verify"))
            v = importlib.util.module_from_spec(importlib.util.spec_from_loader("step08_w", loader))
            loader.exec_module(v)
            v.main(["--population", str(self.pop), "--out", str(self.findings / "08-verify")])
        finally:
            os.environ.clear()
            os.environ.update(saved)
        f = json.loads((self.findings / "08-verify" / "finding.json").read_text())
        entries = {e["dir"]: e for e in json.loads((self.findings / "08-verify" / "verified.json").read_text())["steps"]}
        self.assertEqual(entries["02-book"]["status"], "reproduced", entries["02-book"]["problems"])
        # The receipt is held offline from the proof (loop#219), so 08 no longer rests on capsulectl's state.
        # (WITNESS_ISSUE and TRUST_ISSUE name the same issue, which these scratch nodes' missing nodes/ listing cites
        # for their keys, so the entry itself is what must be absent.)
        self.assertNotIn("step 02: each witness receipt's verified state", {x["what"] for x in f["not_checked"]})
        for name in NODE_KEYS:
            checks = json.loads((self.findings / "02-book" / name / "checks.json").read_text())["checks"]
            self.assertTrue(checks["witness_signature"]["ok"], checks["witness_signature"])

    def test_a_receipt_proof_with_its_listing_cut_fails_in_08(self):
        pem, kid = self.key("w2")
        self.list_keys((kid, "2026-01-01T00:00:00Z"))
        self.witnessed(pem, kid)
        d = self.findings / "02-book"
        rec = json.loads((d / "finding.json").read_text())
        rec["proof"] = [p for p in rec["proof"] if p["path"] != "witnesses.json"]
        (d / "finding.json").write_text(json.dumps(rec))
        (d / "witnesses.json").unlink()
        (self.findings / "run.json").write_text(json.dumps({"population": "live", "stage": "1",
                                                            "started": "2026-10-31T00:00:00Z", "steps": ["02", "08"]}))
        saved = dict(os.environ)
        os.environ.update(self.env)
        try:
            loader = importlib.machinery.SourceFileLoader("step08_cut", str(ROOT / "steps" / "08-verify"))
            v = importlib.util.module_from_spec(importlib.util.spec_from_loader("step08_cut", loader))
            loader.exec_module(v)
            v.main(["--population", str(self.pop), "--out", str(self.findings / "08-verify")])
        finally:
            os.environ.clear()
            os.environ.update(saved)
        f = json.loads((self.findings / "08-verify" / "finding.json").read_text())
        self.assertEqual(f["result"], "FAIL", f["detail"])
        self.assertIn("cites no witnesses.json", f["detail"])

    def test_a_listed_witness_receipt_passes(self):
        pem, kid = self.key("witness")
        self.list_keys((kid, "2026-01-01T00:00:00Z"))
        r = self.witnessed(pem, kid)
        self.assertEqual(r["result"], "PASS", r["detail"])
        self.assertEqual(r["not_checked"], [])
        self.assertIn("witnesses.json", [p["path"] for p in r["proof"]])
        for name in NODE_KEYS:
            checks = json.loads((self.findings / "02-book" / name / "checks.json").read_text())["checks"]
            self.assertTrue(all(c["ok"] for c in checks.values()), checks)
            self.assertEqual({k for k in checks if k.startswith("witness")},
                             {"witness_listed", "witness_not_node", "witness_not_before", "witness_receipt",
                              "witness_signature"})
            self.assertIn(f"{name}/witness-status.json", [p["path"] for p in r["proof"]])

    def test_a_receipt_the_book_rejects_fails_as_a_permanent_delivery_failure(self):
        # The witness signs with one key while the profile pins another: the book's verifier rejects the receipt,
        # which capsulectl reports as state "failed" (a witness that does not answer is "pending").
        pem, _ = self.key("witness")
        _, pinned = self.key("pinned")
        self.list_keys((pinned, "2026-01-01T00:00:00Z"))
        r = self.witnessed(pem, pinned)
        self.assertEqual(r["result"], "FAIL", r["detail"])
        self.assertIn("witness_receipt (the book's delivery of checkpoint", r["detail"])
        for name in NODE_KEYS:
            published = json.loads((self.findings / "02-book" / name / "publish.json").read_text())
            self.assertEqual((published["state"], published["receipt"]), ("failed", None))

    def test_a_receipt_under_a_key_the_listing_does_not_name_fails(self):
        pem, kid = self.key("witness")
        _, other = self.key("listed")
        self.list_keys((other, "2026-01-01T00:00:00Z"))
        r = self.witnessed(pem, kid)
        self.assertEqual(r["result"], "FAIL")
        self.assertIn(f"witness_listed (receipt key id {kid}", r["detail"])
        self.assertNotIn("witness_receipt (", r["detail"])

    def test_a_receipt_signed_by_the_witnessed_node_itself_fails(self):
        # lab-1's own plugin key signs as the witness, and is even listed: it is still a node's key.
        pem, kid = self.key("node", TEST_KEYS / "alice" / "node-key.pem")
        self.list_keys((kid, "2026-01-01T00:00:00Z"))
        r = self.witnessed(pem, kid)
        self.assertEqual(r["result"], "FAIL")
        self.assertIn(f"witness_not_node (receipt key id {kid}; a node's own key)", r["detail"])
        self.assertNotIn("witness_listed (", r["detail"])

    def test_a_book_whose_witness_gives_no_receipt_is_not_checked_saying_why(self):
        _, kid = self.key("witness")
        self.list_keys((kid, "2026-01-01T00:00:00Z"))
        with socket.socket() as s:  # a port nothing answers on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.configure(port, kid)
        r = self.step("02-book", self.pop, self.env)
        self.assertEqual(r["result"], "NOT_CHECKED", r["detail"])
        for name in NODE_KEYS:
            gap = next(n for n in r["not_checked"] if n["what"].startswith(f"a witness receipt on node {name}'s"))
            self.assertIn("to its witness and holds no receipt: ", gap["why"])
            published = json.loads((self.findings / "02-book" / name / "publish.json").read_text())
            self.assertEqual((published["state"], published["receipt"]), ("pending", None))

    def test_an_old_receipt_under_a_rotated_out_key_still_passes(self):
        old, old_id = self.key("old")
        _, new_id = self.key("new")
        self.list_keys((old_id, "2026-01-01T00:00:00Z"), (new_id, "2026-06-01T00:00:00Z"))
        r = self.witnessed(old, old_id, at="2026-03-01T00:00:00Z")
        self.assertEqual(r["result"], "PASS", r["detail"])

    def test_a_receipt_signed_before_its_keys_not_before_fails(self):
        _, old_id = self.key("old")
        new, new_id = self.key("new")
        self.list_keys((old_id, "2026-01-01T00:00:00Z"), (new_id, "2026-06-01T00:00:00Z"))
        r = self.witnessed(new, new_id, at="2026-03-01T00:00:00Z")
        self.assertEqual(r["result"], "FAIL")
        self.assertIn("witness_not_before (signed at 2026-03-01T00:00:00Z; the entry's not_before "
                      "2026-06-01T00:00:00Z)", r["detail"])



def cose_receipt(kid, iat):
    """COSE_Sign1 bytes whose protected header is {alg: EdDSA, 395: 1, kid, 15: {iat}} (signature zeroed: the step
    reads the header, capsulectl checks the signature)."""
    protected = (bytes.fromhex("a4" "0127" "19018b01" "045820") + bytes.fromhex(kid)
                 + bytes.fromhex("0fa1061a") + iat.to_bytes(4, "big"))
    return (bytes.fromhex("d284") + bytes([0x58, len(protected)]) + protected + bytes.fromhex("a0f6")
            + bytes.fromhex("5840") + bytes(64))


class WitnessChecksTest(unittest.TestCase):
    """steps/02-book's checks on a stored receipt, on receipts made here: no tool needed."""
    KID, NODE = "ab" * 32, "cd" * 32
    AT = 1772323200  # 2026-03-01T00:00:00Z

    def setUp(self):
        loader = importlib.machinery.SourceFileLoader("step02_live", str(ROOT / "steps" / "02-book"))
        spec = importlib.util.spec_from_loader("step02_live", loader)
        self.step = importlib.util.module_from_spec(spec)
        loader.exec_module(self.step)
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        self.step.LISTING = tmp / "witnesses.json"
        self.step.LISTING.write_text(json.dumps({"witnesses": [
            {"name": "lab-test-witness", "key_id": self.KID, "not_before": "2026-01-01T00:00:00Z"}]}))

    def checks(self, kid=KID, rc=0, state="verified", profile_key=KID):
        receipt = base64.b64encode(cose_receipt(kid, self.AT)).decode()
        return self.step.witness_checks(rc, {"state": state, "receipt": {"Bytes": receipt}}, profile_key, {self.NODE})

    def failed(self, checks):
        return {k for k, c in checks.items() if not c["ok"]}

    def test_a_listed_key_under_its_not_before_and_reverified_holds(self):
        c = self.checks()
        self.assertEqual(self.failed(c), set(), c)
        self.assertIn("signed at 2026-03-01T00:00:00Z", c["witness_not_before"]["detail"])

    def test_a_receipt_naming_a_listed_key_id_but_verified_under_another_key_fails(self):
        self.assertEqual(self.failed(self.checks(profile_key=self.NODE)), {"witness_receipt"})

    def test_a_receipt_capsulectl_does_not_reverify_fails(self):
        self.assertEqual(self.failed(self.checks(rc=1)), {"witness_receipt"})
        self.assertEqual(self.failed(self.checks(state="pending")), {"witness_receipt"})

    def test_an_unlisted_key_id_fails(self):
        self.assertEqual(self.failed(self.checks(kid="ef" * 32, profile_key="ef" * 32)),
                         {"witness_listed", "witness_not_before"})

    def test_a_receipt_signed_before_the_entrys_not_before_fails(self):
        self.step.LISTING.write_text(json.dumps({"witnesses": [
            {"name": "lab-test-witness", "key_id": self.KID, "not_before": "2026-06-01T00:00:00Z"}]}))
        self.assertEqual(self.failed(self.checks()), {"witness_not_before"})

    def test_a_node_key_id_fails_even_listed(self):
        self.step.LISTING.write_text(json.dumps({"witnesses": [
            {"name": "lab-test-witness", "key_id": self.NODE, "not_before": "2026-01-01T00:00:00Z"}]}))
        self.assertEqual(self.failed(self.checks(kid=self.NODE, profile_key=self.NODE)), {"witness_not_node"})



# The JSONL store the first lab nodes have, under the tests that PASS on a witness receipt and the ones that step 08
# re-derives from the proof: the same assertions as on the default windowed shelf (loop#521).
class Step02LiveVerifyJsonlBookTest(Step02LiveVerifyTest):
    join_env = {"CAPSULECTL_PLUGIN_ROOTS": JSONL_PLUGIN_ROOTS}
    store = "records"


class Step02LiveWitnessJsonlBookTest(Step02LiveWitnessTest):
    join_env = {"CAPSULECTL_PLUGIN_ROOTS": JSONL_PLUGIN_ROOTS}
    store = "records"


if __name__ == "__main__":
    unittest.main()
