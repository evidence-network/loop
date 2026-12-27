"""loop.sh: every step ends with a valid finding, and a broken step is a FAIL, not a silence."""
import datetime as dt
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOOP = ROOT / "loop.sh"
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402
sys.path.insert(0, str(ROOT / "tests"))
import test_join_tools  # noqa: E402
POPULATION = ROOT / "population"
GOOSE_TOOLS = Path(os.environ.get("LOOP_TOOLS", Path.home() / ".cache" / "evidence-network-loop")) / "goose"

# A fake step: writes a finding through steps/finding.py, or misbehaves as told.
STEP = textwrap.dedent("""\
    #!/usr/bin/env python3
    import argparse, json, sys, time
    sys.path.insert(0, {steps!r})
    import finding
    a = argparse.ArgumentParser()
    a.add_argument("--population"); a.add_argument("--out")
    args = a.parse_args()
    started = finding.now()
    how = {how!r}
    if how == "crash":
        print("the step broke here", file=sys.stderr)
        sys.exit(3)
    if how == "hang":
        time.sleep(30)
    if how == "malformed":
        open(args.out + "/finding.json", "w").write(json.dumps({{"result": "PASS"}}))
        sys.exit(0)
    if how == "silent":
        sys.exit(0)
    population = json.load(open(args.population + "/population.json"))["population"]
    if how == "other-population":
        population = "live" if population == "rehearsal" else "rehearsal"
    open(args.out + "/proof.txt", "w").write("proof bytes\\n")
    finding.write(args.out, result="FAIL" if how == "fail" else "PASS", population=population,
                  asserts="a fake fact holds", pinned=["capsulectl"], proof=["proof.txt"], detail="",
                  started=started)
""")


class LoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.steps = self.dir / "steps"
        self.steps.mkdir()
        self.out = self.dir / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def step(self, name, how="pass", executable=True):
        f = self.steps / name
        f.write_text(STEP.format(steps=str(ROOT / "steps"), how=how))
        f.chmod(0o755 if executable else 0o644)

    def all_steps(self, **how):
        for name in ("01-seal", "02-book", "03-advertise", "12-join", "07-ask", "08-verify"):
            if how.get(name) != "missing":
                self.step(name, how.get(name, "pass"))

    def loop(self, *args, env=None, timeout=120):
        e = dict(os.environ, LOOP_STEPS_DIR=str(self.steps), LOOP_FINDINGS=str(self.dir / "findings"))
        e.update(env or {})
        return subprocess.run([str(LOOP), "--stage", "1", *args], capture_output=True, text=True, env=e,
                              timeout=timeout)

    def loop_as_typed(self, *args, env=None, timeout=120):
        """loop.sh with exactly the arguments a person types (loop() adds --stage 1)."""
        e = dict(os.environ, LOOP_STEPS_DIR=str(self.steps), LOOP_FINDINGS=str(self.dir / "findings"))
        e.update(env or {})
        return subprocess.run([str(LOOP), *args], capture_output=True, text=True, env=e, timeout=timeout)

    def finding(self, base, out=None):
        return json.loads(((out or self.out) / base / "finding.json").read_text())

    def test_mesh_is_the_default_ecosystem_and_its_output_is_unchanged(self):
        self.all_steps()
        a, b = self.dir / "a", self.dir / "b"
        self.assertEqual(self.loop("--out", str(a)).returncode, 0)
        self.assertEqual(self.loop("--ecosystem", "mesh", "--out", str(b)).returncode, 0)
        run = json.loads((a / "run.json").read_text())
        self.assertEqual(sorted(run), ["population", "stage", "started", "steps"])
        self.assertEqual(json.loads((b / "run.json").read_text()).keys(), run.keys())
        for base in ("01-seal", "02-book", "03-advertise", "12-join"):
            self.assertEqual(self.finding(base, a)["result"], self.finding(base, b)["result"])
        r = self.loop()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.dir / "findings" / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal" / "run.json").is_file())

    def test_a_step_written_before_loop_sh_keeps_the_runs_start(self):
        # lab.sh deal writes 05-deal into the day's directory before loop.sh runs (evidence-network/loop#65).
        self.all_steps()
        early = "2026-10-29T22:16:32Z"
        (self.out / "05-deal").mkdir(parents=True)
        finding.write(self.out / "05-deal", result="NOT_CHECKED", population="rehearsal", asserts="a deal",
                      pinned=[], proof=[], detail="written by lab.sh deal", started=early,
                      not_checked=[{"what": "x", "why": "y", "issue": "evidence-network/loop#65"}])
        r = self.loop("--out", str(self.out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads((self.out / "run.json").read_text())["started"], early)
        # A second loop.sh run keeps it from run.json alone, once the early finding is gone.
        shutil.rmtree(self.out / "05-deal")
        self.assertEqual(self.loop("--out", str(self.out)).returncode, 0)
        self.assertEqual(json.loads((self.out / "run.json").read_text())["started"], early)

    def test_a_start_that_is_not_a_time_is_skipped(self):
        self.all_steps()
        self.out.mkdir(parents=True)
        for bad in ("0000-00-00T00:00:00Z", "2026-1-5T1:2:3Z"):
            with self.subTest(bad):
                (self.out / "run.json").write_text(json.dumps({"population": "rehearsal", "stage": "1",
                                                                "steps": ["01"], "started": bad}))
                r = self.loop("--out", str(self.out))
                self.assertEqual(r.returncode, 0, r.stderr)
                started = json.loads((self.out / "run.json").read_text())["started"]
                self.assertRegex(started, rf"^{dt.datetime.now(dt.timezone.utc):%Y}-\d\d-\d\dT")

    def test_muse_and_cross_run_nothing_and_say_not_checked_until_their_steps_exist(self):
        for eco in ("muse", "cross"):
            with self.subTest(eco=eco):
                r = self.loop("--ecosystem", eco, "--strict")  # no steps directory content needed: none run
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.splitlines(), ["01 seal NOT_CHECKED", "02 book NOT_CHECKED",
                                                         "03 advertise NOT_CHECKED", "12 join NOT_CHECKED",
                                                         "07 ask NOT_CHECKED", "08 verify NOT_CHECKED"])
                out = self.dir / "findings" / eco / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal"
                run = json.loads((out / "run.json").read_text())
                self.assertEqual((run["ecosystem"], run["population"], run["stage"]), (eco, "rehearsal", "1"))
                f = self.finding("01-seal", out)
                self.assertEqual((f["result"], f["population"]), ("NOT_CHECKED", "rehearsal"))
                self.assertEqual(f["not_checked"][0]["issue"], "evidence-network/loop#150")
                self.assertFalse((out / "01-seal" / "loop-step.log").exists())
                self.assertEqual(subprocess.run(["python3", "-B", str(ROOT / "steps/finding.py"), "check",
                                                 str(out)]).returncode, 0)

    GOOSE_OWNERS = {"01": "evidence-network/loop#330", "02": "evidence-network/loop#330",
                    "03": "evidence-network/loop#330", "04": "evidence-network/loop#330",
                    "05": "evidence-network/loop#330", "06": "evidence-network/loop#315",
                    "07": "evidence-network/loop#330", "08": "evidence-network/loop#193",
                    "09": "evidence-network/loop#315", "10": "evidence-network/loop#315",
                    "11": "evidence-network/loop#315", "12": "evidence-network/loop#330"}
    GOOSE_NAMES = {"01": "seal", "02": "book", "03": "advertise", "04": "admit", "05": "deal", "06": "settle",
                   "07": "ask", "08": "verify", "09": "dispute", "10": "judge", "11": "report", "12": "join"}

    def test_goose_without_its_tools_says_not_checked_for_all_twelve_and_cites_what_each_waits_on(self):
        r = self.loop("--ecosystem", "goose", "--strict", "--no-install", env={"LOOP_TOOLS": str(self.dir / "no-tools")})
        self.assertEqual(r.returncode, 4, r.stderr)  # nothing ran: not a pass, not a silent exit 0
        # The Goose rehearsal's step list is in plain words, in step order (scripts/goose_summary.py, loop#549); the
        # results are the findings.
        steps = [x for x in r.stdout.splitlines() if x[:2].isdigit()]
        self.assertEqual([x.split(":")[0] for x in steps], [f"{n} {self.GOOSE_NAMES[n]}" for n in sorted(self.GOOSE_NAMES)])
        # A step with a Goose input did not run, and says why (loop#572); the others say what stays unchecked.
        self.assertTrue(all(": not checked" in x or x.endswith(": not run, because the Goose tools are not installed, so the "
                                                               "purchase never started") for x in steps), steps)
        self.assertNotIn("NOT_CHECKED", r.stdout)
        out = self.dir / "findings" / "goose" / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal"
        self.assertEqual({self.finding(f"{n}-{d}", out)["result"] for n, d in self.GOOSE_NAMES.items()}, {"NOT_CHECKED"})
        run = json.loads((out / "run.json").read_text())
        self.assertEqual((run["ecosystem"], len(run["steps"])), ("goose", 12))
        owners = {n: self.finding(f"{n}-{d}", out)["not_checked"][0]["issue"] for n, d in self.GOOSE_NAMES.items()}
        # steps 01, 02, 04, 05, 06, 07 and 12 have a Goose input: without the tools they wait on them, not on G1's or the live rail's work
        self.assertEqual(owners, {**self.GOOSE_OWNERS, "06": "evidence-network/loop#330", "07": "evidence-network/loop#330"})
        six = self.finding("06-settle", out)
        self.assertIn("Goose tools are not installed", six["detail"])
        self.assertNotIn("no step", six["not_checked"][0]["why"])
        self.assertEqual(self.loop("--ecosystem", "muse", "--out", str(out)).returncode, 2)

    def test_the_documented_goose_command_without_stage_runs_stage_1_and_a_missing_tool_is_said_plainly(self):
        # README: `loop.sh --ecosystem goose`; it used to print a usage line and run nothing.
        r = self.loop_as_typed("--ecosystem", "goose", "--no-install", env={"LOOP_TOOLS": str(self.dir / "no-tools")})
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertNotIn("usage", (r.stdout + r.stderr).lower())
        lines = r.stdout.splitlines()
        self.assertIn("Purchase: no.", lines)
        self.assertTrue(lines[-1].startswith("NOTHING RAN: the Goose tools are not installed"), lines[-1])
        self.assertIn("Next: run scripts/goose_tools.sh, then this command again.", lines[-1])
        self.assertIn("Running a simulated purchase", r.stderr)  # progress while it works
        self.assertNotRegex(r.stderr, r"\(\d+ of \d+\)")  # no step runs, so none is counted (loop#569)

    def test_a_first_run_installs_the_tools_then_runs_and_a_failed_install_says_what_failed(self):
        calls = self.dir / "installs"
        stub = self.dir / "tools.sh"
        stub.write_text(f"#!/bin/sh\n[ \"$1\" = --check ] && exit 1\necho x >> {calls}\necho 'goose_tools: the goose setup failed (stub)' >&2\nexit 1\n")
        stub.chmod(0o755)
        env = {"LOOP_TOOLS": str(self.dir / "no-tools"), "LOOP_GOOSE_TOOLS_SCRIPT": str(stub)}
        r = self.loop_as_typed("--ecosystem", "goose", env=env)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(calls.read_text().split(), ["x"])  # installed once, no retry loop
        self.assertIn("The Goose tools are missing, or older than this run's dependencies. Installing them now", r.stderr)
        self.assertTrue(r.stdout.splitlines()[-1].startswith(
            "FAILED: the Goose tools could not be installed, so the purchase never started"), r.stdout)
        out = self.dir / "findings" / "goose" / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal"
        self.assertIn("setup failed (stub)", (out / "goose-install.log").read_text())  # named for what it is
        self.assertFalse((out / "goose-rehearsal.log").exists())
        self.assertIn("goose_tools: the goose setup failed (stub)", r.stdout.splitlines()[-1])
        # An install that succeeds without making the tools appear runs the rehearsal once more, then says nothing ran.
        stub.write_text(f"#!/bin/sh\n[ \"$1\" = --check ] && exit 1\necho x >> {calls}\nexit 0\n")
        r = self.loop_as_typed("--ecosystem", "goose", "--out", str(self.dir / "again"), env=env)
        self.assertEqual(r.returncode, 4, r.stderr)
        last = r.stdout.splitlines()[-1]
        self.assertTrue(last.startswith("NOTHING RAN: the install finished but the Goose tools are still missing"), last)
        self.assertIn("scripts/goose_tools.sh --check", last)  # not "run the install", which just succeeded

    def test_a_failed_install_points_next_at_the_setup_log_that_holds_the_cause_and_keeps_the_whole_output(self):
        """loop#628: the closing line names the failing setup's own log; goose-install.log (the whole output) stays beside it."""
        cause = self.dir / "install-logs" / "12-join.log"
        cause.parent.mkdir()
        cause.write_text("npm ERR! the real cause\n12-join.setup: cannot stage the capsule-viewer page runtime at abc\n")
        stub = self.dir / "tools.sh"
        stub.write_text(f"#!/bin/sh\n[ \"$1\" = --check ] && exit 1\ncp {shlex.quote(str(cause))} \"$LOOP_INSTALL_CAUSE_LOG\"\n"
                        f"echo {shlex.quote(f'Install failed while building the join tool; the full log is {cause}. Fix what it names, then run the command again.')} >&2\nexit 1\n")
        stub.chmod(0o755)
        r = self.loop_as_typed("--ecosystem", "goose", env={"LOOP_TOOLS": str(self.dir / "no-tools"), "LOOP_GOOSE_TOOLS_SCRIPT": str(stub)})
        self.assertEqual(r.returncode, 3, r.stderr)
        out = self.dir / "findings" / "goose" / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal"
        kept = out / "goose-install-setup.log"
        self.assertIn("the real cause", kept.read_text())
        self.assertIn("Install failed while building the join tool", (out / "goose-install.log").read_text())
        last = r.stdout.splitlines()[-1]
        self.assertIn(f"Next: read {kept}", last)
        self.assertIn("cannot stage the capsule-viewer page runtime", last)

    def test_a_node_failure_puts_the_install_steps_in_the_closing_line(self):
        stub = self.dir / "tools.sh"
        stub.write_text("#!/bin/sh\n[ \"$1\" = --check ] && exit 1\n"
                        "echo '12-join.setup: the demo needs Node.js 20 or later with npm to build its report page, and node is not installed. "
                        "To fix it, run: brew install node. Then check that node --version shows v20 or later, and run the same command again from that terminal.' >&2\nexit 1\n")
        stub.chmod(0o755)
        r = self.loop_as_typed("--ecosystem", "goose", env={"LOOP_TOOLS": str(self.dir / "no-tools"), "LOOP_GOOSE_TOOLS_SCRIPT": str(stub)})
        last = r.stdout.splitlines()[-1]
        self.assertIn("needs Node.js 20 or later with npm", last)
        self.assertIn("brew install node", last)
        out = self.dir / "findings" / "goose" / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal"
        self.assertIn(f"Next: read {out / 'goose-install.log'}", last)

    @unittest.skipIf(subprocess.run(["/bin/bash", "-c", '[ "${BASH_VERSINFO[0]}" -ge 4 ]']).returncode == 0,
                     "the system bash is 4 or later")
    def test_a_stock_bash_3_says_nothing_ran_with_the_fix_and_exits_2_and_finds_a_newer_bash_when_there_is_one(self):
        env = {**os.environ, "LOOP_NEWER_BASH": ""}
        r = subprocess.run(["/bin/bash", str(LOOP), "--ecosystem", "goose"], capture_output=True, text=True, env=env,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2)
        self.assertIn("NOTHING RAN: this needs bash 4 or later", r.stderr)
        self.assertIn("brew install bash coreutils", r.stderr)
        newer = shutil.which("bash")
        if newer and subprocess.run([newer, "-c", '[ "${BASH_VERSINFO[0]}" -ge 4 ]']).returncode == 0:
            r = subprocess.run(["/bin/bash", str(LOOP), "--ecosystem", "goose", "--no-install"], capture_output=True,
                               text=True, stdin=subprocess.DEVNULL, env={**os.environ, "LOOP_NEWER_BASH": newer,
                                                                          "LOOP_TOOLS": str(self.dir / "no-tools"),
                                                                          "LOOP_FINDINGS": str(self.dir / "f")})
            self.assertEqual(r.returncode, 4, r.stderr)  # ran under the newer bash: the usual NOTHING RAN, not the guard

    def test_a_half_installed_tool_set_is_finished_before_the_purchase(self):
        # --check fails (one tool missing) although the node itself is there: the install runs, not the old "node missing" test.
        tools = self.dir / "tools"
        for f in ("goose/venv/bin/python", "goose/bin/capsulectl-deal"):
            (tools / f).parent.mkdir(parents=True, exist_ok=True)
            (tools / f).write_text("")
        calls = self.dir / "installs"
        stub = self.dir / "tools.sh"
        stub.write_text(f"#!/bin/sh\n[ \"$1\" = --check ] && exit 1\necho x >> {calls}\nexit 1\n")
        stub.chmod(0o755)
        r = self.loop_as_typed("--ecosystem", "goose", env={"LOOP_TOOLS": str(tools), "LOOP_GOOSE_TOOLS_SCRIPT": str(stub)})
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(calls.read_text().split(), ["x"])

    def test_goose_tools_check_reports_a_missing_tool_without_installing(self):
        tools = self.dir / "empty"
        r = subprocess.run([str(ROOT / "scripts" / "goose_tools.sh"), "--check"], env={**os.environ, "LOOP_TOOLS": str(tools)},
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", ""))
        self.assertFalse(tools.exists())

    def test_goose_tools_check_wants_every_tool_executable_and_the_preflight_wants_openssl_3(self):
        tools = self.dir / "t"
        files = ("goose/venv/bin/python goose/bin/capsulectl-deal goose/bin/capsule-engine 01-seal/bin/cross_language "
                 "bin/capsulectl bin/capsulectl-book capsule-cli/bin/capsulectl 02-book/bin/loop-step02-book").split()
        for f in files:
            (tools / f).parent.mkdir(parents=True, exist_ok=True)
            (tools / f).write_text("")
            (tools / f).chmod(0o755)
        self.assertEqual(subprocess.run([str(ROOT / "scripts" / "goose_tools.sh"), "--check"], capture_output=True, stdin=subprocess.DEVNULL,
                                        env={**{k: v for k, v in os.environ.items() if k != "LOOP_DEPS"}, "LOOP_TOOLS": str(tools)}).returncode,
                         0 if test_join_tools.older_reader.grt.platform_suffix() is None else 1, "the fixed reader of older answers is a tool too")
        test_join_tools.stand_in_reader(types.SimpleNamespace(tmp=self.dir, addCleanup=self.addCleanup))
        (self.dir / "tools" / "reader").rename(tools / "reader")
        check = lambda: subprocess.run([str(ROOT / "scripts" / "goose_tools.sh"), "--check"], capture_output=True, text=True,
                                       env={**{k: v for k, v in os.environ.items() if k != "LOOP_DEPS"}, "LOOP_TOOLS": str(tools)},
                                       stdin=subprocess.DEVNULL).returncode
        self.assertEqual(check(), 0)
        (tools / "bin/capsulectl-book").chmod(0o644)  # present but not runnable
        self.assertEqual(check(), 1)
        (tools / "bin/capsulectl-book").unlink()
        self.assertEqual(check(), 1)
        # With a snapshot named, tools installed at another one are stale: the check fails until the install records this one.
        deps = self.dir / "deps.json"
        deps.write_text(json.dumps({"schema": 1, "dependencies": [{"name": "x", "sha": "1"}]}))
        run = lambda: subprocess.run([str(ROOT / "scripts" / "goose_tools.sh"), "--check"], capture_output=True, text=True,
                                     env={**os.environ, "LOOP_TOOLS": str(tools), "LOOP_DEPS": str(deps)},
                                     stdin=subprocess.DEVNULL).returncode
        (tools / "bin/capsulectl-book").write_text("")
        (tools / "bin/capsulectl-book").chmod(0o755)
        self.assertEqual(run(), 1)  # no snapshot recorded
        digest = subprocess.run(["python3", "-c", "import hashlib,json,sys; print(hashlib.sha256(json.dumps(json.load(open(sys.argv[1]))"
                                 "['dependencies'], sort_keys=True).encode()).hexdigest())", str(deps)],
                                capture_output=True, text=True).stdout.strip()
        (tools / "goose-tools.snapshot").write_text(digest + "\n")
        self.assertEqual(run(), 0)
        deps.write_text(json.dumps({"schema": 1, "dependencies": [{"name": "x", "sha": "2"}]}))  # main moved
        self.assertEqual(run(), 1)
        # An old OpenSSL stops the install before it starts, with the fix.
        stubs = self.dir / "stubs"
        stubs.mkdir()
        for c in ("git", "curl", "cc", "flock", "python3"):
            (stubs / c).write_text("#!/bin/sh\nexit 0\n")
            (stubs / c).chmod(0o755)
        (stubs / "openssl").write_text("#!/bin/sh\necho 'LibreSSL 3.3.6'\n")
        (stubs / "openssl").chmod(0o755)
        r = subprocess.run(["/bin/bash", str(ROOT / "scripts" / "goose_tools.sh")], capture_output=True, text=True,
                           env={"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(self.dir), "LOOP_TOOLS": str(tools)},
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1)
        self.assertIn("needs OpenSSL 3", r.stderr)

    def test_a_goose_row_without_an_input_names_the_driver_of_its_population(self):
        r = self.loop("--ecosystem", "goose", "--steps", "09", "--no-install", env={"LOOP_TOOLS": str(self.dir / "no-tools")})
        self.assertEqual(r.returncode, 4, r.stderr)
        out = self.dir / "findings" / "goose" / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal"
        nine = self.finding("09-dispute", out)["not_checked"][0]
        self.assertEqual((nine["issue"], nine["why"]), ("evidence-network/loop#315",
                                                        "scripts/goose_rehearsal.py gives step 09 no Goose input"))
        pop = self.dir / "goose-live"
        pop.mkdir()
        (pop / "population.json").write_text(json.dumps({"goose": {"steps": ["01"]}}))
        r = self.loop("--ecosystem", "goose", "--population", "live", "--steps", "02,06", "--out", str(self.dir / "glive"),
                      env={"LOOP_GOOSE_POPULATION": str(pop)})
        self.assertEqual(r.returncode, 0, r.stderr)
        two = self.finding("02-book", self.dir / "glive")["not_checked"][0]
        self.assertEqual(two["why"], "scripts/goose_live.py gives step 02 no Goose input")
        six = self.finding("06-settle", self.dir / "glive")["not_checked"][0]
        self.assertEqual(six["issue"], "evidence-network/loop#315")

    def test_goose_run_that_fails_with_its_tools_installed_is_a_fail_with_the_log_not_a_not_checked(self):
        tools = self.dir / "tools" / "goose"
        (tools / "venv" / "bin").mkdir(parents=True)
        (tools / "src" / "python" / "examples" / "goose").mkdir(parents=True)
        (tools / "src" / "python" / "examples" / "goose" / "loop_server.py").write_text("")
        (tools / "bin").mkdir()
        for b in ("capsulectl-deal", "capsule-engine"):
            (tools / "bin" / b).write_text("")
        python = tools / "venv" / "bin" / "python"
        python.write_text("#!/bin/sh\necho 'planted: the deal failed' >&2\nexit 1\n")
        python.chmod(0o755)
        r = self.loop("--ecosystem", "goose", "--no-install", env={"LOOP_TOOLS": str(tools.parent)})
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("Purchase: no.", r.stdout)
        self.assertIn("FAILED: the simulated purchase did not complete, so no purchase was made", r.stdout)
        out = self.dir / "findings" / "goose" / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal"
        six = self.finding("06-settle", out)
        self.assertEqual(six["result"], "FAIL")
        self.assertEqual(self.finding("01-seal", out)["result"], "FAIL")
        self.assertIn("planted: the deal failed", (out / "06-settle" / "goose-rehearsal.log").read_text())
        self.assertEqual(self.finding("05-deal", out)["result"], "FAIL")  # 05 has a Goose input now
        self.assertEqual(self.finding("09-dispute", out)["result"], "NOT_CHECKED")  # 09 has none yet

    @unittest.skipUnless(os.environ.get("LOOP_REQUIRE_TOOLS") or (GOOSE_TOOLS / "venv" / "bin" / "python").is_file()
                         and (GOOSE_TOOLS / "bin" / "capsulectl-deal").is_file()
                         and (GOOSE_TOOLS.parent / "01-seal" / "bin" / "cross_language").is_file()
                         and (GOOSE_TOOLS.parent / "bin" / "capsulectl").is_file()
                         and (GOOSE_TOOLS.parent / "capsule-cli" / "bin" / "capsulectl").is_file(),
                         "run steps/goose.setup.sh, steps/01-seal.setup.sh, steps/12-join.setup.sh and "
                         "steps/capsule-cli.setup.sh")
    def test_goose_with_its_tools_passes_steps_01_03_04_05_06_07_12_and_02_when_its_driver_is_there_and_keeps_every_other_row_not_checked(self):
        # --no-install: the tests beside this one use the same tools, which a reinstall here would pull from under them
        r = self.loop("--ecosystem", "goose", "--strict", "--no-install", env={"LOOP_STEPS_DIR": str(ROOT / "steps"),
                                                               "LOOP_TOOLS": str(GOOSE_TOOLS.parent)},
                      timeout=1500)  # the rehearsal waits for the nodes' cadence tick and asks within PT2M
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-1][:5], "DONE:")
        out = self.dir / "findings" / "goose" / f"{dt.datetime.now(dt.timezone.utc):%F}-rehearsal"
        results = {n: self.finding(f"{n}-{d}", out)["result"] for n, d in self.GOOSE_NAMES.items()}
        self.assertIn("Purchase (steps 05 and 06): checked.\nSeller's history card (steps 07 and 12): checked.", r.stdout)
        # 01 passes on the capsule the Goose node sealed (loop_seal), 03 on the commitments the nodes signed
        # (loop_advertise); 06 reads the nodes' payer and payee legs against the mock rail
        self.assertEqual(results.pop("01"), "PASS")
        self.assertEqual(results.pop("03"), "PASS")
        # 02 judges the book bundle the node wrote, with the step 02 driver, capsulectl and openssl; without them it says so
        self.assertIn(results.pop("02"), ("PASS", "NOT_CHECKED"))
        self.assertEqual(results.pop("04"), "PASS")  # on the admissions and the deal opening the buyer sealed
        self.assertEqual(results.pop("12"), "PASS")  # the joined nodes' commitments and a stranger's history_card/2 probe
        self.assertEqual(results.pop("05"), "PASS")  # on each side's x-deal-v1 report, capsulectl-deal verify --bundle
        self.assertEqual(results.pop("06"), "PASS")  # on the payer and payee legs and each node's signed settlement count
        self.assertEqual(results.pop("07"), "PASS")  # on the asks the nodes answered by polling their mailboxes
        self.assertEqual(set(results.values()), {"NOT_CHECKED"})
        self.assertEqual(sorted(self.finding("01-seal", out)["pinned"]), ["aac-go", "goose-g1"])  # the Goose node sealed it
        nodes = json.loads((out / "03-advertise" / "verification.json").read_text())["nodes"]
        self.assertEqual({n["inputs"] for n in nodes}, {"signed by the node"})  # the harness signed neither
        # capsule-cli is pinned too when it is installed where this runs (the signed staples are then verified with it)
        self.assertEqual(sorted(set(self.finding("03-advertise", out)["pinned"]) - {"staple-reader"}), ["goose-g1"])
        six = self.finding("06-settle", out)
        self.assertIn("the exchange read from the Goose nodes' payer and payee legs", six["detail"])
        self.assertIn("ledger_count:buyer", six["detail"])  # inside the assertion (evidencebook#920)
        self.assertIn("checks.json", [x["path"] for x in six["proof"]])  # the run's evidence stays in the finding
        self.assertLessEqual({"buyer-leg.json", "seller-leg.json"}, {x["path"] for x in six["proof"]})
        self.assertEqual(sorted(six["pinned"]), ["capsule-engine", "goose-g1"])

    def test_muse_runs_the_live_population_without_a_population_directory(self):
        r = self.loop("--ecosystem", "muse", "--population", "live")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = self.dir / "findings" / "muse" / f"{dt.datetime.now(dt.timezone.utc):%F}-live"
        self.assertEqual(self.finding("12-join", out)["population"], "live")

    def test_one_out_directory_never_holds_two_ecosystems(self):
        self.all_steps()
        self.assertEqual(self.loop("--out", str(self.out)).returncode, 0)
        r = self.loop("--ecosystem", "muse", "--out", str(self.out))
        self.assertEqual(r.returncode, 2)
        self.assertIn("another population or ecosystem", r.stderr)
        self.assertEqual(self.finding("01-seal")["result"], "PASS")
        self.assertNotIn("ecosystem", json.loads((self.out / "run.json").read_text()))
        muse = self.dir / "muse"
        self.assertEqual(self.loop("--ecosystem", "muse", "--out", str(muse)).returncode, 0)
        self.assertEqual(self.loop("--ecosystem", "cross", "--out", str(muse)).returncode, 2)

    def test_an_unknown_ecosystem_is_a_usage_error(self):
        r = self.loop("--ecosystem", "other")
        self.assertEqual(r.returncode, 2)
        self.assertIn("ecosystem is mesh, muse, cross or goose", r.stderr)

    def test_good_steps_pass_check_clean_and_are_indexed(self):
        self.all_steps()
        r = self.loop("--out", str(self.out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["01 seal PASS", "02 book PASS", "03 advertise PASS", "12 join PASS",
                                                 "07 ask PASS", "08 verify PASS"])
        index = (self.out / "index.md").read_text()
        for base in ("01-seal", "02-book", "03-advertise", "12-join"):
            self.assertIn(f"]({base}/finding.json)", index)
            self.assertIn(f"]({base}/proof.txt)", index)
        self.assertEqual(subprocess.run(["python3", "-B", str(ROOT / "steps/finding.py"), "check",
                                         str(self.out)]).returncode, 0)

    def test_a_missing_step_is_a_fail_finding(self):
        self.all_steps(**{"02-book": "missing"})
        r = self.loop("--out", str(self.out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("02 book FAIL", r.stdout.splitlines())
        f = self.finding("02-book")
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("no step executable", f["detail"])
        self.assertEqual(self.finding("01-seal")["result"], "PASS")

    def test_files_beside_a_step_are_not_steps(self):
        self.all_steps()
        for name in ("01-seal.constraints.txt", "03-advertise.md", "12-join.setup.sh"):
            (self.steps / name).write_text("not a step\n")
        (self.steps / "02-book.d").mkdir()
        r = self.loop("--out", str(self.out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["01 seal PASS", "02 book PASS", "03 advertise PASS", "12 join PASS",
                                                 "07 ask PASS", "08 verify PASS"])

    def test_a_crashing_step_is_a_fail_finding_with_its_output(self):
        self.all_steps(**{"03-advertise": "crash"})
        r = self.loop("--out", str(self.out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("03 advertise FAIL", r.stdout.splitlines())
        f = self.finding("03-advertise")
        self.assertIn("exited 3", f["detail"])
        self.assertEqual([p["path"] for p in f["proof"]], ["loop-step.log"])
        self.assertIn("the step broke here", (self.out / "03-advertise/loop-step.log").read_text())

    def test_a_step_that_is_not_executable_or_hangs_is_a_fail(self):
        self.all_steps(**{"01-seal": "missing", "12-join": "hang"})
        self.step("01-seal", executable=False)
        r = self.loop("--out", str(self.out), env={"LOOP_STEP_TIMEOUT": "2"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("not executable", self.finding("01-seal")["detail"])
        self.assertIn("did not finish", self.finding("12-join")["detail"])

    # --strict: a rehearsal run that is not green fails the job; a live run reports and never gates.

    def test_strict_rehearsal_passes_when_every_step_is_green(self):
        self.all_steps()
        r = self.loop("--out", str(self.out), "--strict")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_strict_rehearsal_exits_3_on_a_fail(self):
        self.all_steps(**{"02-book": "fail"})
        self.assertEqual(self.loop("--out", str(self.out)).returncode, 0)
        r = self.loop("--out", str(self.out), "--strict")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("02 book FAIL", r.stdout.splitlines())
        self.assertIn("rehearsal steps not green", r.stderr)

    def test_strict_rehearsal_exits_3_on_a_broken_step(self):
        self.all_steps(**{"12-join": "crash"})
        r = self.loop("--out", str(self.out), "--strict")
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_strict_rehearsal_keeps_exit_1_for_a_malformed_finding(self):
        self.all_steps(**{"01-seal": "malformed"})
        r = self.loop("--out", str(self.out), "--strict")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("01 seal MALFORMED", r.stdout.splitlines())

    def test_strict_live_never_gates_on_a_fail(self):
        self.all_steps(**{"02-book": "fail", "12-join": "crash"})
        r = self.loop("--population", "live", "--out", str(self.dir / "live"), "--strict")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("02 book FAIL", r.stdout.splitlines())
        self.assertIn("reported, not gated", r.stderr)

    def test_a_malformed_finding_exits_1(self):
        self.all_steps(**{"02-book": "malformed"})
        r = self.loop("--out", str(self.out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("02 book MALFORMED", r.stdout.splitlines())
        self.assertIn("02-book", r.stderr)

    def test_a_step_that_exits_0_without_a_finding_exits_1(self):
        self.all_steps(**{"01-seal": "silent"})
        r = self.loop("--out", str(self.out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("01-seal: no finding.json", r.stderr)

    def test_a_finding_for_the_other_population_exits_1(self):
        self.all_steps(**{"12-join": "other-population"})
        r = self.loop("--out", str(self.out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("population is live, this run is rehearsal", r.stderr)

    def test_rehearsal_and_live_never_share_a_directory(self):
        self.all_steps()
        rehearsal, live = self.loop(), self.loop("--population", "live")
        self.assertEqual((rehearsal.returncode, live.returncode), (0, 0), rehearsal.stderr + live.stderr)
        day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        found = self.dir / "findings"
        self.assertEqual(sorted(p.name for p in found.iterdir()), [f"{day}-live", f"{day}-rehearsal"])
        self.assertEqual(self.finding("01-seal", found / f"{day}-live")["population"], "live")
        self.assertEqual(self.finding("01-seal", found / f"{day}-rehearsal")["population"], "rehearsal")
        # A live run pointed at a rehearsal directory is refused before any step runs.
        r = self.loop("--population", "live", "--out", str(found / f"{day}-rehearsal"))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.finding("01-seal", found / f"{day}-rehearsal")["population"], "rehearsal")

    def test_stage_1_asks_between_join_and_verify(self):
        # Step 07 is in the stage (loop#62), after 12 has joined the nodes and before 08 re-derives it.
        self.assertIn('STAGE_1="01 02 03 12 07 08"', LOOP.read_text())

    def test_steps_selects_within_the_stage_only(self):
        self.all_steps()
        r = self.loop("--out", str(self.out), "--steps", "01,12")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["01 seal PASS", "12 join PASS"])
        # 08 reproduces what ran before it, so it runs last whatever order --steps gives; run.json lists that order.
        r = self.loop("--out", str(self.out), "--steps", "08,01")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([x.split()[0] for x in r.stdout.splitlines()], ["01", "08"])
        self.assertEqual(json.loads((self.out / "run.json").read_text())["steps"], ["01", "08"])
        self.assertEqual(self.loop("--out", str(self.out), "--steps", "04").returncode, 2)
        self.assertEqual(self.loop("--population", "staging").returncode, 2)


class PopulationTest(unittest.TestCase):
    def test_rehearsal_population_has_the_agreed_shape(self):
        p = json.loads((POPULATION / "rehearsal/population.json").read_text())
        self.assertEqual(p, {"population": "rehearsal", "rail": "mock", "nodes": [
            {"name": "alice", "key_dir": "population/rehearsal/keys/alice"},
            {"name": "bob", "key_dir": "population/rehearsal/keys/bob"}],
            "witness": {"name": "rehearsal-witness", "url": "https://witness.rehearsal.invalid",
                        "key_dir": "population/rehearsal/keys/witness",
                        "directory": "population/rehearsal/witnesses.json"}})

    def test_the_witness_directory_lists_the_rehearsal_witness_key(self):
        import base64
        pem = (POPULATION / "rehearsal/keys/witness/witness-key.pub.pem").read_text()
        raw = base64.b64decode("".join(ln for ln in pem.splitlines() if not ln.startswith("-----")))[-32:]
        d = json.loads((POPULATION / "rehearsal/witnesses.json").read_text())
        self.assertEqual(d, {"witnesses": [{"name": "rehearsal-witness", "endpoint": "https://witness.rehearsal.invalid",
                                            "key_ids": [raw.hex()]}]})

    def test_live_population_names_no_secret_or_host(self):
        p = json.loads((POPULATION / "live/population.json").read_text())
        self.assertEqual(p["population"], "live")
        self.assertEqual(len(p["nodes"]), 3)
        for n in p["nodes"]:
            self.assertEqual(sorted(n), ["book_dir", "data_dir", "host", "name", "node_id"])
            self.assertEqual(n["host"], "lab")
            for path in (n["data_dir"], n["book_dir"]):  # null, or named from $LAB_DIR: never a host path
                self.assertTrue(path is None or path.startswith("$LAB_DIR/"), path)
        # The one key here is the live judge's public key (evidence-network/loop#189); its private half stays on the
        # lab host.
        pems = sorted(p.relative_to(POPULATION / "live") for p in (POPULATION / "live").glob("**/*.pem"))
        self.assertEqual(pems, [Path("step10/keys/judge.pub.pem")])
        self.assertTrue((POPULATION / "live/step10/keys/judge.pub.pem").read_text().startswith("-----BEGIN PUBLIC KEY-----\n"))

    def test_rehearsal_keys_load_and_match_their_pub_pems(self):
        for name, stem in (("alice", "node-key"), ("bob", "node-key"), ("witness", "witness-key")):
            key_dir = POPULATION / "rehearsal/keys" / name
            priv, pub = key_dir / f"{stem}.pem", key_dir / f"{stem}.pub.pem"
            try:
                from cryptography.hazmat.primitives import serialization
                from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
            except ImportError:
                if not shutil.which("openssl"):
                    self.skipTest("SKIPPED LOUDLY: neither the cryptography package nor openssl is here; "
                                  "the rehearsal keys were not loaded")
                derived = subprocess.run(["openssl", "pkey", "-in", str(priv), "-pubout"], capture_output=True,
                                         text=True, check=True).stdout
                text = subprocess.run(["openssl", "pkey", "-in", str(priv), "-noout", "-text"],
                                      capture_output=True, text=True, check=True).stdout
                self.assertIn("ED25519", text.upper())
                self.assertEqual(derived, pub.read_text())
                continue
            k = serialization.load_pem_private_key(priv.read_bytes(), password=None)
            p = serialization.load_pem_public_key(pub.read_bytes())
            self.assertIsInstance(k, Ed25519PrivateKey)
            self.assertIsInstance(p, Ed25519PublicKey)
            raw = serialization.Encoding.Raw, serialization.PublicFormat.Raw
            self.assertEqual(k.public_key().public_bytes(*raw), p.public_bytes(*raw))
            p.verify(k.sign(b"rehearsal"), b"rehearsal")

    def test_alice_and_bob_are_different_keys(self):
        a, b = (POPULATION / f"rehearsal/keys/{n}/node-key.pub.pem" for n in ("alice", "bob"))
        self.assertNotEqual(a.read_bytes(), b.read_bytes())


if __name__ == "__main__":
    unittest.main()
