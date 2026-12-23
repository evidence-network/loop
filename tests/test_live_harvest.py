"""scripts/live_harvest.py and .github/harvest_allowlist.py (evidence-network/loop#309): a live run becomes a data-only
pull request. Each test runs the script in a clone of a throwaway origin that holds a copy of this repository's code and
a baseline; `gh` is a stand-in that records what it was asked. Nothing reaches a network.
Run: python3 -B -m unittest tests.test_live_harvest -v
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "steps"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import test_deps  # noqa: E402
test_deps.ensure()  # a snapshot of made-up commits unless the runner or CI exported LOOP_DEPS
import check_commitment  # noqa: E402
import finding  # noqa: E402
import live_harvest  # noqa: E402

COPY = ["scripts", "steps", "status", "baseline", "population", "versions.lock", "nodes", ".github"]
NAME = "2026-11-01-live-1"
GOOSE = "2026-11-01-live"
GOOSE_RAN = {"status": "ran", "name": GOOSE, "reason": None, "exit": 0, "step_06": "PASS"}
STEPS = {"04-admit": "PASS", "05-deal": "PASS", "06-settle": "PASS", "07-ask": "PASS", "08-verify": "NOT_CHECKED"}
GH = r'''#!/usr/bin/env bash
echo "$*" >> "$STUB_LOG"
case "$1 $2" in
  "release view") [ -n "${STUB_RELEASE_EXISTS:-}" ] ;;
  "release create") [ -z "${STUB_RELEASE_FAIL:-}" ] ;;
  "pr create") a="$*"; b=${a#*--body-file }; cp "${b%% *}" "$STUB_LOG.body"; echo "https://github.com/evidence-network/loop/pull/9999" ;;
  *) ;;
esac
'''


def git(*args, cwd):
    p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd,
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {p.stderr}")
    return p.stdout.strip()


def write_run(out, results, plant=None):
    for step, result in results.items():
        d = out / step
        d.mkdir(parents=True)
        (d / "proof.txt").write_text(f"proof of {step} {NAME}\n" + (plant or "" if step == "05-deal" else ""))
        nc = [{"what": "x", "why": "x", "issue": "evidence-network/loop#193"}] if result == "NOT_CHECKED" else []
        finding.write(d, result=result, population="live", asserts=f"stub {step}", pinned=[], proof=["proof.txt"],
                      detail="stub", not_checked=nc, started="2026-11-01T00:00:00Z")
    (out / "run.json").write_text("{}\n")
    # The run's dependency snapshot travels with its findings (scripts/live_daily.sh): the baseline records its commits.
    shutil.copyfile(os.environ["LOOP_DEPS"], out / finding.DEPS_FILE)


@unittest.skipUnless(shutil.which("openssl"), "SKIPPED LOUDLY: the commitment check needs the openssl command")
class CapLineTest(unittest.TestCase):
    """lab-2's `checkpoints` answer in the harvest pull request (loop#689)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cap-line-"))
        self.node = self.tmp / "12-join" / live_harvest.CAP_NODE
        (self.node / "attempts" / "20261101T000000Z").mkdir(parents=True)
        fix = ROOT / "tests" / "fixtures" / "commitment1" / "two-books"
        self.doc = json.loads((fix / "commitment.json").read_text())
        self.policy = json.loads((fix / self.doc["lcap"]["policy_uri"]).read_text())
        self.key = ROOT / "tests" / "fixtures" / "step12" / "population" / "keys" / "alice" / "node-key.pem"
        self.commit(["checkpoints", "history_card/2"])
        self.entry = {"node_id": self.signed["node_id"], "key_id": self.signed["key_id"],
                      "disclosure": {"stranger_safe": ["checkpoints", "history_card/2"]}}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def commit(self, stranger_safe):
        """A commitment and policy listing `stranger_safe`, signed with the test key that signed the fixture."""
        policy = json.loads(json.dumps(self.policy))
        policy["policy"]["stranger_safe"] = stranger_safe
        raw = json.dumps(check_commitment.sign(policy, self.key)).encode()
        doc = json.loads(json.dumps(self.doc))
        doc["lcap"]["policy_digest"] = hashlib.sha256(raw).hexdigest()
        self.signed = check_commitment.sign(doc, self.key)
        (self.node / "commitment.json").write_text(json.dumps(self.signed))
        (self.node / "disclosure-policy.json").write_bytes(raw)

    def answer(self, size, subject="checkpoints", state="verified", padding=0):
        a = self.node / "attempts" / "20261101T000000Z"
        body = {"artifact": "a" * (size - len('{"artifact":""}'))}
        (a / "checkpoints.request.json").write_text(json.dumps({"subject": {subject: None}}))
        (a / "checkpoints.verification").write_text(f"{state} checkpoints=1 listed_key=match\n")
        (a / "checkpoints.response.json").write_text(json.dumps({"answer": body, "held": "x" * padding}))

    def line(self):
        return live_harvest.cap_line(self.tmp, self.entry)

    def test_the_size_is_the_answers_alone_and_flags_from_1030000(self):
        self.answer(1_029_999, padding=50_000)
        self.assertEqual(self.line(), "- stevenmih-2 `checkpoints` answer (loop#689): 1029999 of 1048576 bytes.\n")
        self.answer(1_030_000)
        self.assertIn("1030000 of 1048576 bytes; **at or above 1030000** (#698", self.line())
        self.assertIn("#698", self.line())

    def test_a_policy_that_dropped_it_says_to_merge(self):
        self.entry["disclosure"]["stranger_safe"] = ["checkpoint_range", "checkpoints", "history_card/2"]
        self.commit(["checkpoint_range", "history_card/2"])
        self.answer(500, state="refusal")
        self.assertIn("size not measured; **its signed policy no longer lists `checkpoints`: merge #698**", self.line())

    def test_a_drop_during_the_run_and_a_wider_change(self):
        # the answer was taken before the policy was read
        self.commit(["history_card/2"])
        self.entry["disclosure"]["stranger_safe"] = ["checkpoints", "history_card/2"]
        self.answer(1_030_000)
        self.assertIn("**at or above 1030000**; **its signed policy no longer lists `checkpoints`: merge #698**", self.line())
        self.commit(["checkpoint_range"])
        self.assertIn("differs from nodes/ in more than that", self.line())
        self.assertNotIn("merge #698", self.line())

    def test_an_unproven_policy_or_another_question_is_not_measured(self):
        self.commit(["checkpoint_range", "history_card/2"])
        self.answer(500, subject="checkpoint_range")
        for change in ({"key_id": "0" * 64}, {"node_id": "0" * 64}):
            entry = dict(self.entry, **change)
            self.assertIn("size not measured; signed policy not measured.", live_harvest.cap_line(self.tmp, entry))
        (self.node / "disclosure-policy.json").write_text(json.dumps(self.policy))  # not the bytes the commitment signs
        self.assertIn("signed policy not measured.", self.line())
        shutil.rmtree(self.node)
        self.assertIn("size not measured; signed policy not measured.", self.line())

    def test_an_entry_without_checkpoints_says_nothing(self):
        self.entry["disclosure"]["stranger_safe"] = ["checkpoint_range", "history_card/2"]
        self.assertEqual(self.line(), "")


class HarvestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="live-harvest-test-"))
        src = self.tmp / "src"
        src.mkdir()
        for n in COPY:
            (shutil.copytree if (ROOT / n).is_dir() else shutil.copy2)(ROOT / n, src / n)
        (src / "baseline" / "live.json").unlink()
        prior = src / "findings" / "2026-10-01-live-1"
        write_run(prior, STEPS)
        subprocess.run([sys.executable, "-B", str(src / "scripts" / "ecosystem_gate.py"), "update", "--ecosystem", "mesh",
                        "--findings", str(prior)], check=True, cwd=src, capture_output=True)
        git("init", "-q", "-b", "main", cwd=src)
        git("add", ".", cwd=src)
        git("commit", "-q", "-m", "base", cwd=src)
        git("clone", "-q", "--no-local", "--bare", str(src), str(self.tmp / "origin.git"), cwd=self.tmp)
        self.clone = self.tmp / "clone"
        git("clone", "-q", "--no-local", str(self.tmp / "origin.git"), str(self.clone), cwd=self.tmp)
        bin_ = self.tmp / "bin"
        bin_.mkdir()
        (bin_ / "gh").write_text(GH)
        (bin_ / "gh").chmod(0o755)
        self.log = self.tmp / "gh.log"
        self.env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@example.com", PATH=f"{bin_}:{os.environ['PATH']}", STUB_LOG=str(self.log))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_run(self, results=STEPS, paid=True, plant=None, extra_member=None, goose=None, goose_in_tgz=None, goose_plant=None, goose_dir=GOOSE):
        """goose: the record's goose entry (status ran = the Goose pass); goose_in_tgz: put findings/goose/<GOOSE> in the tgz."""
        goose_in_tgz = (goose is not None and goose.get("status") == "ran") if goose_in_tgz is None else goose_in_tgz
        run_dir = self.tmp / "run"
        run_dir.mkdir(exist_ok=True)
        shutil.rmtree(self.tmp / "pack", ignore_errors=True)
        full = self.tmp / "pack" / "findings" / NAME
        write_run(full, results, plant)
        tgz = run_dir / f"{NAME}.tgz"
        with tarfile.open(tgz, "w:gz") as t:
            t.add(full, arcname=f"findings/{NAME}")
            if goose_in_tgz:
                gfull = self.tmp / "pack" / "findings" / "goose" / goose_dir
                write_run(gfull, {"01-seal": "PASS", "06-settle": "PASS", "07-ask": "PASS"}, None)
                if goose_plant:
                    (gfull / "06-settle" / "proof.txt").write_text(goose_plant)
                    finding.write(gfull / "06-settle", result="PASS", population="live", asserts="stub", pinned=[],
                                  proof=["proof.txt"], detail="stub", started="2026-11-01T00:00:00Z")
                t.add(gfull, arcname=f"findings/goose/{goose_dir}")
            if extra_member:
                p = self.tmp / "extra.txt"
                p.write_text("x\n")
                t.add(p, arcname=extra_member)
        (run_dir / f"{NAME}.tgz.sha256").write_text(hashlib.sha256(tgz.read_bytes()).hexdigest() + f"  {NAME}.tgz\n")
        (run_dir / f"{NAME}.json").write_text(json.dumps({"name": NAME, "exchange": {"paid": paid, "askers": {"lab-3": "HTTP/1.1 200 OK"}},
                                                           "circulate": {"action": "refused"}, "steps": results,
                                                           **({"goose": goose} if goose else {})}))
        return run_dir

    def harvest(self, *extra, **env):
        return subprocess.run([sys.executable, "-B", str(self.clone / "scripts" / "live_harvest.py"), "--from-dir",
                               str(self.tmp / "run"), *extra], cwd=self.clone, env={**self.env, **env},
                              capture_output=True, text=True, timeout=300)

    def gh_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def branches(self):
        return git("branch", "--list", "live-harvest/*", cwd=self.tmp / "origin.git")

    def show(self, path):
        return git("show", f"live-harvest/{NAME}:{path}", cwd=self.tmp / "origin.git")

    def test_clean_run_opens_a_data_only_pull_request(self):
        self.make_run()
        entry = json.loads((ROOT / "nodes" / f"{live_harvest.CAP_NODE_ID}.json").read_text())
        listed = "checkpoints" in entry["disclosure"]["stranger_safe"]  # until #698 merges
        r = self.harvest()
        self.assertEqual(r.returncode, 0, r.stderr)
        files = git("ls-tree", "-r", "--name-only", f"live-harvest/{NAME}", "findings/" + NAME, cwd=self.tmp / "origin.git")
        self.assertEqual(sorted(files.splitlines()), sorted(
            [f"findings/{NAME}/{s}/finding.json" for s in STEPS] + [f"findings/{NAME}/run.json", f"findings/{NAME}/deps.json",
                                                                    f"findings/{NAME}/proof-archive.json"]))
        run_json = json.loads(self.show(f"findings/{NAME}/run.json"))
        self.assertEqual(run_json["exchange"]["askers"], {"lab-3": "HTTP/1.1 200 OK"})
        self.assertEqual(run_json["circulate"], {"action": "refused"})
        archive = json.loads(self.show(f"findings/{NAME}/proof-archive.json"))
        tgz = self.tmp / "run" / f"{NAME}.tgz"
        self.assertEqual(archive["sha256"], hashlib.sha256(tgz.read_bytes()).hexdigest())
        self.assertTrue(archive["url"].endswith(f"/releases/download/live-{NAME}/{NAME}.tgz"))
        self.assertEqual(json.loads(self.show("baseline/live.json"))["ecosystems"]["mesh"]["findings"], f"findings/{NAME}")
        calls = self.gh_calls()
        self.assertTrue(any(c.startswith("release create live-" + NAME) for c in calls), calls)
        self.assertTrue(any(c.startswith("pr create") for c in calls), calls)
        self.assertFalse(any(c.startswith("pr merge") for c in calls))
        body = Path(str(self.log) + ".body").read_text()
        self.assertEqual("stevenmih-2 `checkpoints` answer (loop#689): size not measured" in body, listed, body)
        # The commit is signed off, and the digest-only directory passes the checks, the allowlist and the gate's verify.
        self.assertIn("Signed-off-by:", git("log", "-1", "--format=%B", f"live-harvest/{NAME}", cwd=self.tmp / "origin.git"))
        git("fetch", "-q", "origin", f"live-harvest/{NAME}", cwd=self.clone)
        git("checkout", "-q", "FETCH_HEAD", cwd=self.clone)
        self.assertEqual(subprocess.run([sys.executable, "-B", "steps/finding.py", "check", f"findings/{NAME}"],
                                        cwd=self.clone).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, "-B", "scripts/ecosystem_gate.py", "verify"], cwd=self.clone,
                                        capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, "-B", ".github/harvest_allowlist.py", "origin/main", "HEAD"],
                                        cwd=self.clone).returncode, 0)
        self.assertEqual(git("worktree", "list", cwd=self.clone).count("\n"), 0)  # the temporary worktree is gone

    def test_the_goose_pass_is_committed_beside_the_mesh_run(self):
        self.make_run(goose=GOOSE_RAN)
        r = self.harvest()
        self.assertEqual(r.returncode, 0, r.stderr)
        files = git("ls-tree", "-r", "--name-only", f"live-harvest/{NAME}", f"findings/goose/{GOOSE}", cwd=self.tmp / "origin.git")
        self.assertEqual(sorted(files.splitlines()), sorted(
            [f"findings/goose/{GOOSE}/{s}/finding.json" for s in ("01-seal", "06-settle", "07-ask")]
            + [f"findings/goose/{GOOSE}/run.json", f"findings/goose/{GOOSE}/deps.json",
                f"findings/goose/{GOOSE}/proof-archive.json"]))
        # Its proof bytes are their own asset of the same release (finding.py wants the asset named for the directory),
        # and it moves no baseline entry.
        pin = json.loads(self.show(f"findings/goose/{GOOSE}/proof-archive.json"))
        self.assertEqual(pin["asset"], f"{GOOSE}.tgz")
        self.assertTrue(pin["url"].endswith(f"/releases/download/live-{NAME}/{GOOSE}.tgz"))
        create = [c for c in self.gh_calls() if c.startswith("release create")][0]
        self.assertIn(f"{GOOSE}.tgz", create)
        self.assertEqual(list(json.loads(self.show("baseline/live.json"))["ecosystems"]), ["mesh"])
        self.assertIn(f"findings/goose/{GOOSE}", self.log.with_suffix(".log.body").read_text())
        ok = subprocess.run([sys.executable, "-B", ".github/harvest_allowlist.py", "origin/main", f"origin/live-harvest/{NAME}"],
                            cwd=self.clone, capture_output=True, text=True) if git("fetch", "-q", "origin", cwd=self.clone) is not None else None
        self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_a_goose_pass_that_did_not_run_adds_nothing(self):
        self.make_run(goose={"status": "failed", "name": None, "reason": "goose.sh tools exited 1", "exit": None, "step_06": None})
        r = self.harvest()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git("ls-tree", "-r", "--name-only", f"live-harvest/{NAME}", "findings/goose", cwd=self.tmp / "origin.git"), "")

    def test_planted_preimage_in_the_goose_findings_publishes_nothing(self):
        self.make_run(goose=GOOSE_RAN, goose_plant="preimage: " + "ab" * 32 + "\n")
        r = self.harvest()
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.branches(), "")

    def test_a_goose_directory_the_record_does_not_name_costs_only_the_goose_part(self):
        self.make_run(goose={"status": "failed", "name": None, "reason": "x", "exit": None, "step_06": None}, goose_in_tgz=True)
        self.assert_mesh_only("does not say the Goose pass ran")

    def test_a_malformed_goose_name_costs_only_the_goose_part(self):
        # Sherlock2: the tgz carries findings/goose/<x> and the record's goose.name is not this run's <date>-live.
        for dirname, recorded in ((GOOSE, "2026-10-31-live"), ("2026-11-01-live-pay", "2026-11-01-live-pay")):
            self.make_run(goose={**GOOSE_RAN, "name": recorded}, goose_dir=dirname)
            self.assert_mesh_only("not this run's <date>-live")
            git("branch", "-D", f"live-harvest/{NAME}", cwd=self.tmp / "origin.git")
            git("branch", "-D", f"live-harvest/{NAME}", cwd=self.clone)
            self.log.unlink()

    def test_a_skipped_goose_directory_is_still_scanned(self):
        self.make_run(goose={**GOOSE_RAN, "name": "2026-10-31-live"}, goose_plant="preimage: " + "ab" * 32 + "\n")
        r = self.harvest()
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertEqual(self.gh_calls(), [])

    def test_a_record_that_names_a_missing_goose_directory_costs_only_the_goose_part(self):
        self.make_run(goose=GOOSE_RAN, goose_in_tgz=False)
        self.assert_mesh_only("holds none")

    def assert_mesh_only(self, why):
        """The harvest still opened the Mesh pull request and moved the baseline; the Goose part was left out and says why."""
        r = self.harvest()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(why, r.stderr)
        self.assertEqual(git("diff", "--name-only", "main", f"live-harvest/{NAME}", "--", "findings/goose", cwd=self.tmp / "origin.git"), "")
        self.assertEqual(json.loads(self.show("baseline/live.json"))["ecosystems"]["mesh"]["findings"], f"findings/{NAME}")
        self.assertIn(f"live-{NAME}", " ".join(c for c in self.gh_calls() if c.startswith("release create")))
        self.assertIn("NOT harvested", self.log.with_suffix(".log.body").read_text())

    def test_a_file_where_the_goose_directory_belongs_is_refused_not_skipped(self):
        # The tgz is published whole, so a file there (holding what the scans would catch) must not skip the Goose scans.
        self.make_run(goose=GOOSE_RAN, goose_in_tgz=False)
        tgz = self.tmp / "run" / f"{NAME}.tgz"
        leak = self.tmp / "leak.txt"
        leak.write_text("preimage: " + "ab" * 32 + "\n")
        with tarfile.open(tgz, "w:gz") as t:
            t.add(self.tmp / "pack" / "findings" / NAME, arcname=f"findings/{NAME}")
            t.add(leak, arcname=f"findings/goose/{GOOSE}")
        (self.tmp / "run" / f"{NAME}.tgz.sha256").write_text(hashlib.sha256(tgz.read_bytes()).hexdigest() + f"  {NAME}.tgz\n")
        r = self.harvest()
        self.assertEqual(r.returncode, 6, r.stderr)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.branches(), "")

    def test_a_goose_name_already_on_main_costs_only_the_goose_part(self):
        # A manual `goose.sh run` (unpaid) landed findings/goose/<date>-live first.
        src = self.tmp / "src"
        (src / "findings" / "goose" / GOOSE).mkdir(parents=True)
        (src / "findings" / "goose" / GOOSE / "run.json").write_text("{}\n")
        git("add", ".", cwd=src)
        git("commit", "-q", "-m", "manual goose run", cwd=src)
        git("push", "-q", str(self.tmp / "origin.git"), "main", cwd=src)
        git("pull", "-q", "origin", "main", cwd=self.clone)
        self.make_run(goose=GOOSE_RAN)
        self.assert_mesh_only("already on origin/main")

    def test_goose_findings_that_fail_the_check_cost_only_the_goose_part(self):
        self.make_run(goose=GOOSE_RAN)
        # corrupt the Goose finding inside the tgz: rebuild it with a malformed 06-settle/finding.json
        pack = self.tmp / "pack" / "findings" / "goose" / GOOSE / "06-settle" / "finding.json"
        pack.write_text("{")
        tgz = self.tmp / "run" / f"{NAME}.tgz"
        with tarfile.open(tgz, "w:gz") as t:
            t.add(self.tmp / "pack" / "findings" / NAME, arcname=f"findings/{NAME}")
            t.add(self.tmp / "pack" / "findings" / "goose" / GOOSE, arcname=f"findings/goose/{GOOSE}")
        (self.tmp / "run" / f"{NAME}.tgz.sha256").write_text(hashlib.sha256(tgz.read_bytes()).hexdigest() + f"  {NAME}.tgz\n")
        self.assert_mesh_only("refused")

    def test_planted_preimage_publishes_nothing(self):
        self.make_run(plant="preimage: " + "ab" * 32 + "\n")
        r = self.harvest()
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.branches(), "")

    def test_member_outside_the_findings_directory_is_refused(self):
        self.make_run(extra_member="nodes/planted.txt")
        r = self.harvest()
        self.assertEqual(r.returncode, 6, r.stderr)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.branches(), "")

    def test_digest_mismatch_is_refused(self):
        run_dir = self.make_run()
        (run_dir / f"{NAME}.tgz.sha256").write_text("0" * 64 + "\n")
        self.assertEqual(self.harvest().returncode, 5)
        self.assertEqual(self.gh_calls(), [])

    def test_regression_commits_findings_but_not_the_baseline(self):
        self.make_run(results={**STEPS, "05-deal": "FAIL"})
        r = self.harvest()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(json.loads(self.show("baseline/live.json"))["ecosystems"]["mesh"]["findings"], "findings/2026-10-01-live-1")
        self.assertIn("proof-archive.json", self.show(f"findings/{NAME}").splitlines())
        self.assertTrue(any(c.startswith("pr create") for c in self.gh_calls()))
        r = self.harvest("--auto-merge")  # the branch exists now, and nothing is armed
        self.assertEqual(r.returncode, 4)
        self.assertFalse(any(c.startswith("pr merge") for c in self.gh_calls()))

    def test_regression_never_arms_auto_merge(self):
        self.make_run(results={**STEPS, "05-deal": "FAIL"})
        r = self.harvest("--auto-merge")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertFalse(any(c.startswith("pr merge") for c in self.gh_calls()))

    def test_refused_payment_leaves_the_baseline(self):
        self.make_run(results={**STEPS, "06-settle": "NOT_CHECKED"}, paid=False)
        r = self.harvest()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("payment was refused", Path(str(self.log) + ".body").read_text())
        self.assertNotIn("REGRESSION", Path(str(self.log) + ".body").read_text())
        self.assertEqual(json.loads(self.show("baseline/live.json"))["ecosystems"]["mesh"]["findings"], "findings/2026-10-01-live-1")

    def test_member_the_scans_skip_is_refused(self):
        for member in (f"findings/{NAME}/tests/x.log", f"findings/{NAME}/05-deal/__pycache__/x", f"findings/{NAME}/stray.txt", f"findings/{NAME}/."):
            self.make_run(extra_member=member)
            self.assertEqual(self.harvest().returncode, 6, member)
        self.assertEqual(self.gh_calls(), [])

    def test_newest_run_is_by_number_not_by_string(self):
        run_dir = self.make_run()
        for n in (9, 10):
            for ext in (".tgz", ".tgz.sha256", ".json"):
                shutil.copy2(run_dir / f"{NAME}{ext}", run_dir / f"2026-11-01-live-{n}{ext}")
        # live-10's archive holds findings/2026-11-01-live-1, not -10: refused, which names the one it picked.
        r = self.harvest()
        self.assertEqual(r.returncode, 6, r.stderr)
        self.assertIn("2026-11-01-live-10", r.stderr)

    def test_malformed_record_is_a_refusal(self):
        run_dir = self.make_run()
        for bad in ('{"exchange": 3}', '{"exchange": {}, "steps": 3}', "[]", "{"):
            (run_dir / f"{NAME}.json").write_text(bad)
            r = self.harvest()
            self.assertEqual(r.returncode, 6, (bad, r.stderr))
            self.assertIn("live_harvest:", r.stderr)
        self.assertEqual(self.gh_calls(), [])

    def test_a_failed_publish_leaves_no_local_branch_and_a_rerun_works(self):
        self.make_run()
        self.assertEqual(self.harvest(STUB_RELEASE_FAIL="1").returncode, 4)
        self.assertEqual(git("branch", "--list", "live-harvest/*", cwd=self.clone), "")
        self.assertEqual(self.harvest().returncode, 0)

    def test_auto_merge_only_with_the_flag(self):
        self.make_run()
        r = self.harvest("--auto-merge")
        self.assertEqual(r.returncode, 0, r.stderr)
        merges = [c for c in self.gh_calls() if c.startswith("pr merge")]
        self.assertEqual(len(merges), 1)
        self.assertIn("--auto", merges[0])
        self.assertNotIn("--admin", merges[0])

    def test_existing_release_or_branch_is_not_overwritten(self):
        self.make_run()
        self.assertEqual(self.harvest(STUB_RELEASE_EXISTS="1").returncode, 4)
        self.assertEqual(self.branches(), "")
        self.assertEqual(self.harvest().returncode, 0)
        self.assertEqual(self.harvest().returncode, 4)


def load_allowlist():
    spec = importlib.util.spec_from_file_location("harvest_allowlist", ROOT / ".github" / "harvest_allowlist.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class AllowlistTest(unittest.TestCase):
    def refused(self, *entries):
        return load_allowlist().refused(b"".join(f"{s}\0{p}\0".encode() for s, p in entries))

    def test_data_only_passes(self):
        self.assertEqual(self.refused(("A", "findings/2026-11-01-live-2/05-deal/finding.json"),
                                      ("A", "findings/2026-11-01-live-2/proof-archive.json"),
                                      ("M", "baseline/live.json")), [])

    def test_goose_live_directory_passes_and_other_goose_paths_do_not(self):
        self.assertEqual(self.refused(("A", "findings/goose/2026-11-01-live/06-settle/finding.json")), [])
        for entry in (("A", "findings/goose/2026-11-01-rehearsal/x"), ("A", "findings/goose/2026-11-01-live-pay/x"),
                      ("M", "findings/goose/2026-11-02-live/run.json"), ("A", "findings/goose/2026-11-01-live"),
                      ("A", "findings/goose/x/2026-11-01-live/y")):
            self.assertEqual(len(self.refused(entry)), 1, entry)

    def test_planted_extra_file_is_refused(self):
        for entry in (("A", "scripts/evil.py"), ("A", "findings/2026-11-01-demo/x"), ("A", "findings/2026-11-01-live-2"),
                      ("A", "findings/2026-11-01-live-0/x"), ("M", "findings/2026-10-31-live-17/run.json"),
                      ("D", "findings/2026-10-31-live-17/run.json"), ("A", "baseline/live.json"),
                      ("M", ".github/workflows/loop.yml"), ("A", "findings/2026-11-01-live-2/x\n")):
            self.assertEqual(len(self.refused(entry)), 1, entry)

    def test_script_on_a_real_diff(self):
        tmp = Path(tempfile.mkdtemp(prefix="allowlist-"))
        try:
            git("init", "-q", "-b", "main", cwd=tmp)
            (tmp / "baseline").mkdir()
            (tmp / "baseline" / "live.json").write_text("{}\n")
            git("add", ".", cwd=tmp)
            git("commit", "-q", "-m", "base", cwd=tmp)
            git("checkout", "-q", "-b", "h", cwd=tmp)
            (tmp / "findings" / "2026-11-01-live-1").mkdir(parents=True)
            (tmp / "findings" / "2026-11-01-live-1" / "run.json").write_text("{}\n")
            (tmp / "baseline" / "live.json").write_text("{\"a\": 1}\n")
            git("add", ".", cwd=tmp)
            git("commit", "-q", "-m", "data", cwd=tmp)
            script = str(ROOT / ".github" / "harvest_allowlist.py")
            self.assertEqual(subprocess.run([sys.executable, script, "main", "h"], cwd=tmp).returncode, 0)
            (tmp / "README.md").write_text("x\n")
            git("add", ".", cwd=tmp)
            git("commit", "-q", "-m", "extra", cwd=tmp)
            p = subprocess.run([sys.executable, script, "main", "h"], cwd=tmp, capture_output=True, text=True)
            self.assertEqual(p.returncode, 1)
            self.assertIn("README.md", p.stderr)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class DigestOnlyTest(unittest.TestCase):
    def make(self, tmp, archive):
        d = tmp / NAME
        write_run(d, {"05-deal": "PASS"})
        (d / "05-deal" / "proof.txt").unlink()
        if archive is not None:
            (d / "proof-archive.json").write_text(json.dumps(archive))
        return d

    def test_missing_proof_needs_a_valid_archive(self):
        tmp = Path(tempfile.mkdtemp(prefix="digest-only-"))
        try:
            ok = {"asset": f"{NAME}.tgz", "sha256": "a" * 64, "url": f"https://example.org/x/{NAME}.tgz"}
            self.assertEqual(finding.check(self.make(tmp, ok)), [])
            shutil.rmtree(tmp / NAME)
            self.assertTrue(finding.check(self.make(tmp, None)))
            for bad in ({**ok, "sha256": "A" * 64}, {**ok, "url": "http://example.org/" + NAME + ".tgz"},
                        {**ok, "asset": "other.tgz"}, {"asset": ok["asset"]}):
                shutil.rmtree(tmp / NAME)
                self.assertTrue(finding.check(self.make(tmp, bad)), bad)
            # A proof file that is present must still match its digest.
            shutil.rmtree(tmp / NAME)
            d = self.make(tmp, ok)
            (d / "05-deal" / "proof.txt").write_text("tampered\n")
            self.assertTrue(any("sha256" in e for e in finding.check(d)))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
