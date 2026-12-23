"""ops/live-ci/ci.sh and entry.sh: how each exit code of the host side becomes a workflow state (loop#368).

ci.sh runs against stub `gcloud` and `gh` programs on PATH; entry.sh runs against a temporary lab with its own conf.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pgrep_scope  # noqa: E402

# The script under test refuses while any lab.sh or loop.sh runs on the host; count only the ones these tests start.
pgrep_scope.scope()
CI = ROOT / "ops" / "live-ci" / "ci.sh"
ENTRY = ROOT / "ops" / "live-ci" / "entry.sh"


class CiSh(unittest.TestCase):
    def run_ci(self, call, gcloud_exit, gcloud_out, gh_fail=(), token="tok"):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            bin_ = d / "bin"
            bin_.mkdir()
            (bin_ / "gcloud").write_text(f"#!/bin/sh\ncat <<'X'\n{gcloud_out}\nX\nexit {gcloud_exit}\n")
            (bin_ / "gh").write_text("#!/bin/sh\necho \"$@\" >> \"$GH_LOG\"\nfor w in %s; do [ \"$3\" = \"$w.yml\" ] && exit 1; done\nexit 0\n" % " ".join(gh_fail))
            (bin_ / "timeout").write_text("#!/bin/sh\nshift\nexec \"$@\"\n")
            for f in bin_.iterdir():
                f.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "GITHUB_ENV": str(d / "env"), "GH_LOG": str(d / "gh.log"),
                   "LIVE_VM": "vm", "LIVE_PROJECT": "p", "LIVE_ZONE": "z", "LIVE_LAB_USER": "u", "GITHUB_RUN_ID": "1",
                   "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "o/r", "GH_TOKEN": token}
            p = subprocess.run(["bash", "-c", f"source {CI} && {call}"], env=env, capture_output=True, text=True, cwd=d)
            envf = d / "env"
            state = [l for l in envf.read_text().splitlines() if l.startswith("LIVE_STATE=")][-1] if envf.exists() else ""
            ghlog = (d / "gh.log").read_text() if (d / "gh.log").exists() else ""
            return p.returncode, state, ghlog

    def test_harvest_without_the_app_token_fails_and_pushes_nothing(self):
        code, state, ghlog = self.run_ci("harvest", 0, "name=2026-11-06-live-9 x", token="")
        self.assertEqual((code, state), (1, "LIVE_STATE=harvest-failed"))
        self.assertEqual(ghlog, "")

    def test_start_states(self):
        self.assertEqual(self.run_ci("start_run", 0, "started day=2026-11-05 pid=1")[:2], (0, "LIVE_STATE=waiting"))
        self.assertEqual(self.run_ci("start_run", 10, "skipped: LIVE_RUN")[:2], (0, "LIVE_STATE=skipped"))
        self.assertEqual(self.run_ci("start_run", 11, "refused: a run already started")[:2], (0, "LIVE_STATE=skipped"))
        self.assertEqual(self.run_ci("start_run", 12, "refused: exchange")[:2], (1, "LIVE_STATE=failed"))

    def test_a_skipped_run_cancels_itself_and_never_ends_green(self):
        """A cancellation that works stops the step; here nothing stops it, so both a refused and an ineffective cancel fail."""
        code, _, log = self.run_ci("CANCEL_WAIT=0 cancel_skipped", 0, "")
        self.assertEqual((code, log.strip()), (1, "run cancel 1 -R o/r"))
        code, _, log = self.run_ci("gh() { return 1; }; sleep() { echo slept >> \"$GH_LOG\"; }; cancel_skipped", 0, "")
        self.assertEqual((code, log), (1, ""))

    def test_the_workflow_neither_reports_nor_closes_a_skipped_run(self):
        steps = (ROOT / ".github" / "workflows" / "live-daily.yml").read_text().split("\n      - ")
        cond = {s.split("\n")[0]: line.split("if: ", 1)[1] for s in steps for line in s.split("\n") if line.startswith("        if: ")}
        self.assertEqual(cond["name: Cancel a run that started nothing"], "env.LIVE_STATE == 'skipped'")
        self.assertTrue(cond["name: Make the failure visible"].endswith("&& env.LIVE_STATE != 'skipped'"))
        self.assertEqual(cond["name: Close the failure issue on a green run"], "success() && env.LIVE_STATE == 'done'")
        self.assertIn("cancel_skipped", steps[-1])

    def test_wait_routes_the_hosts_exit_code(self):
        for rc, want in (("0", "done"), ("1", "done"), ("8", "done"), ("3", "skipped"), ("5", "failed"), ("7", "failed"), ("2", "failed")):
            with self.subTest(rc=rc):
                code, state, _ = self.run_ci("wait_run 1", 0, f"live_daily: x\nrc={rc}")
                self.assertEqual(state, f"LIVE_STATE={want}")
                self.assertEqual(code, 1 if want == "failed" else 0)
        self.assertEqual(self.run_ci("wait_run 1", 21, "the run ended without a result")[1], "LIVE_STATE=failed")
        self.assertEqual(self.run_ci("wait_run 1", 22, "timed out at 5 h")[1], "LIVE_STATE=timeout")

    def test_unreachable_reason_prints_keywords_only(self):
        hostile = "ERROR: code 4033\n::add-mask::X\nPERMISSION_DENIED secret-project-name iap.tunnelSecretProject.internal"
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "LIVE_VM": "vm", "LIVE_PROJECT": "p", "LIVE_ZONE": "z", "LIVE_LAB_USER": "u"}
            p = subprocess.run(["bash", "-c", f'source {CI} >/dev/null && unreachable_reason "$1"', "x", hostile],
                               env=env, capture_output=True, text=True, cwd=d)
        self.assertEqual(p.stdout.split(), ["4033", "PERMISSION_DENIED"])  # nothing but the fixed words, whatever text surrounds them

    def test_stage_failure_is_a_failure(self):
        code, state, _ = self.run_ci("harvest", 23, "nothing packed (rc=5)")
        self.assertEqual((code, state), (1, "LIVE_STATE=failed"))
        code, state, _ = self.run_ci("harvest", 255, "ssh: connection refused")
        self.assertEqual((code, state), (1, "LIVE_STATE=failed"))

    def test_a_failed_dispatch_fails_the_run(self):
        code, state, log = self.run_ci("dispatch_checks live-harvest/x", 0, "", gh_fail=("dco",))
        self.assertEqual((code, state), (1, ""))
        for wf in ("nodes", "reports", "personal-data", "leak-lint", "dco", "stats", "harvest-allowlist", "ecosystem-gate", "versions"):
            self.assertIn(f"workflow run {wf}.yml --ref live-harvest/x", log)
        self.assertEqual(self.run_ci("dispatch_checks live-harvest/x", 0, "")[0], 0)

    def test_harvest_uses_the_app_token_for_git_and_pr_and_the_job_token_for_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            bin_ = d / "bin"
            bin_.mkdir()
            log = d / "calls.log"
            (bin_ / "gcloud").write_text("#!/bin/sh\necho 'name=2026-11-06-live-9 x'\nexit 0\n")
            (bin_ / "timeout").write_text("#!/bin/sh\nshift\nexec \"$@\"\n")
            (bin_ / "git").write_text("#!/bin/sh\nexit 0\n")
            (bin_ / "python3").write_text('#!/bin/sh\necho "harvest GH_TOKEN=$GH_TOKEN HEADER=$GIT_CONFIG_VALUE_0 KEY=$GIT_CONFIG_KEY_0" >> "$CALLS"\nexit 0\n')
            (bin_ / "gh").write_text('#!/bin/sh\necho "gh GH_TOKEN=$GH_TOKEN $*" >> "$CALLS"\nexit 0\n')
            for f in bin_.iterdir():
                f.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "GITHUB_ENV": str(d / "env"), "CALLS": str(log),
                   "LIVE_VM": "vm", "LIVE_PROJECT": "p", "LIVE_ZONE": "z", "LIVE_LAB_USER": "u",
                   "GH_TOKEN": "app-token", "WORKFLOW_TOKEN": "job-token"}
            p = subprocess.run(["bash", "-c", f"source {CI} && harvest"], env=env, capture_output=True, text=True, cwd=d)
            self.assertEqual(p.returncode, 0, p.stderr)
            calls = log.read_text()
            import base64
            header = "AUTHORIZATION: basic " + base64.b64encode(b"x-access-token:app-token").decode()
            self.assertIn(f"harvest GH_TOKEN=app-token HEADER={header} KEY=http.https://github.com/.extraheader", calls)
            self.assertEqual(calls.count("gh GH_TOKEN=job-token workflow run"), 9)
            self.assertNotIn("gh GH_TOKEN=app-token workflow", calls)
            self.assertIn(f"::add-mask::{header.split()[-1]}", p.stdout)
            self.assertNotIn("app-token", (d / "env").read_text() if (d / "env").exists() else "")

    def harvest_with(self, body, harvest_exit, retry=False, view_exit=0, dispatch_exit=0):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            bin_ = d / "bin"
            bin_.mkdir()
            (bin_ / "gcloud").write_text("#!/bin/sh\necho 'name=2026-11-06-live-9 x'\nexit 0\n")
            (bin_ / "timeout").write_text("#!/bin/sh\nshift\nexec \"$@\"\n")
            (bin_ / "git").write_text("#!/bin/sh\nexit 0\n")
            said = "echo 'live_harvest: origin already has live-harvest/2026-11-06-live-9'\n" if retry else ""
            (bin_ / "python3").write_text(f"#!/bin/sh\n{said}exit {4 if retry else harvest_exit}\n")
            (d / "body").write_text(body)
            (bin_ / "gh").write_text(f'#!/bin/sh\n[ "$1 $2" = "pr view" ] && {{ cat "{d}/body"; exit {view_exit}; }}\nexit {dispatch_exit}\n')
            for f in bin_.iterdir():
                f.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "GITHUB_ENV": str(d / "env"), "LIVE_VM": "vm",
                   "LIVE_PROJECT": "p", "LIVE_ZONE": "z", "LIVE_LAB_USER": "u", "GH_TOKEN": "t", "RUNNER_TEMP": str(d)}
            p = subprocess.run(["bash", "-c", f"source {CI} && harvest"], env=env, capture_output=True, text=True, cwd=d)
            envf, notes = d / "env", d / "live-fail-notes"
            state = [l for l in envf.read_text().splitlines() if l.startswith("LIVE_STATE=")][-1:] if envf.exists() else []
            return p.returncode, state, notes.read_text() if notes.exists() else ""

    def test_a_gate_regression_turns_the_run_red_and_a_refusal_alone_does_not(self):
        regressed = ("x\r\n\r\n- Steps: s\r\n- Gate: REGRESSION: mesh step 05: PASS -> NOT_CHECKED\r\n"
                     "mesh step 11: PASS -> FAIL\r\n- Proof bytes: p\r\n")
        mixed = "- Gate: REGRESSION: mesh step 06: PASS -> NOT_CHECKED\nmesh step 12: PASS -> FAIL\n- Proof bytes: p\n"
        for retry in (False, True):
            for body in (regressed, mixed):
                with self.subTest(retry=retry, body=body):
                    code, state, notes = self.harvest_with(body, 1, retry=retry)
                    self.assertEqual((code, state), (1, ["LIVE_STATE=regression"]))
                    self.assertIn("mesh step 1", notes)
                    self.assertNotIn("Proof bytes", notes)
            refused = "- Gate: the run's payment was refused (06 NOT_CHECKED), so the baseline did not move; no other step regressed\n"
            code, state, _ = self.harvest_with(refused, 1, retry=retry)
            self.assertEqual((code, state), (0, []))
        self.assertEqual(self.harvest_with("- Gate: the baseline moved to this run\n", 0)[:2], (0, []))

    def test_a_regression_wins_over_a_failed_check_dispatch(self):
        for retry in (False, True):
            code, state, notes = self.harvest_with("- Gate: REGRESSION: mesh step 05: PASS -> FAIL\n", 1, retry=retry, dispatch_exit=1)
            self.assertEqual((code, state), (1, ["LIVE_STATE=regression"]))
            self.assertIn("could not dispatch", notes)
            self.assertIn("mesh step 05", notes)

    def test_an_unreadable_or_unknown_gate_verdict_fails_the_run(self):
        for body, view_exit in (("no verdict here\n", 0), ("boom\n", 1), ("- Gate: UNKNOWN\n", 0),
                                ("- Gate: the baseline moved to this run\n- Steps: s\n- Gate: REGRESSION: x\n", 0)):
            code, state, _ = self.harvest_with(body, 1, view_exit=view_exit)
            self.assertEqual((code, state), (1, ["LIVE_STATE=harvest-failed"]))

    def test_the_failure_issue_names_a_regression(self):
        code, _, log = self.run_ci("report_failure regression", 0, "")
        self.assertEqual(code, 0)
        self.assertIn("completed with a gate regression", log)

    def test_every_dispatched_workflow_is_dispatchable(self):
        for line in CI.read_text().splitlines():
            if "for wf in" in line:
                for wf in line.split("for wf in")[1].split(";")[0].split():
                    text = (ROOT / ".github" / "workflows" / f"{wf}.yml").read_text()
                    self.assertIn("workflow_dispatch", text, wf)


class EntrySh(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.home, self.lab = d / "home", d / "home" / "loop-lab"
        (self.lab / "run").mkdir(parents=True)
        clone = self.home / "loop-live"
        (clone / "scripts").mkdir(parents=True)
        self.script = clone / "scripts" / "live_daily.sh"
        self.script.write_text('#!/bin/bash\n"$LAB_SH" exchange\nexit "${FAKE_RC:-0}"\n'.replace('"$LAB_SH" exchange', 'bounded "$LAB_SH" exchange'))
        self.script.chmod(0o755)
        for c in (["init", "-q", "-b", "main"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"],
                  ["remote", "add", "origin", str(clone)], ["fetch", "-q", "origin"]):
            subprocess.run(["git", "-C", str(clone), *c], check=True, capture_output=True)
        (d / "conf").write_text(f"LIVE_HOME={self.home}\nLIVE_ENV={d}/env.sh\nLAB_DIR={self.lab}\nLIVE_CI_USER=ci\n")
        (d / "env.sh").write_text("")
        self.entry = d / "entry.sh"
        self.entry.write_text(ENTRY.read_text().replace("/etc/loop-live-ci/conf", str(d / "conf")))
        self.entry.chmod(0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, sub):
        p = subprocess.run([str(self.entry), sub], capture_output=True, text=True)
        return p.returncode, p.stdout

    def test_skip_when_the_lab_is_held(self):
        (self.lab / "run" / "LIVE_RUN").write_text("")
        code, out = self.call("start")
        self.assertEqual(code, 10)
        self.assertIn("skipped:", out)

    def test_the_demo_home_not_the_lab_home_holds_the_rebuild_log_skip_rule(self):
        # The lab user (LIVE_HOME) and the demo account (DEMO_HOME) differ: a fresh pm-*.log skips only where the demo runs.
        demo = self.home.parent / "demo"
        demo.mkdir()
        conf = self.entry.parent / "conf"
        conf.write_text(conf.read_text() + f"DEMO_HOME={demo}\n")
        (self.home / "pm-rebuild.log").write_text("x")  # in the lab user's home: no longer a reason to skip
        self.assertNotEqual(self.call("start")[0], 10)
        (demo / "pm-rebuild.log").write_text("x")
        code, out = self.call("start")
        self.assertEqual(code, 10)
        self.assertIn("pm-*.log", out)

    def test_an_unreadable_demo_home_is_said_not_silent_and_a_demo_build_skips(self):
        demo = self.home.parent / "demo2"
        demo.mkdir()
        conf = self.entry.parent / "conf"
        conf.write_text(conf.read_text() + f"DEMO_HOME={demo}\n")
        demo.chmod(0)
        code, out = self.call("start")
        self.assertIn("pm-*.log skip rule is not checked", out)
        self.assertNotIn(str(demo), out)
        demo.chmod(0o755)  # before anything can fail: the temp dir is removed after the test
        # a build owned by another account counts as a rebuild: a pgrep stand-in that finds one for `-u <user>`
        stub = self.entry.parent / "bin"
        stub.mkdir()
        (stub / "pgrep").write_text('#!/bin/sh\ncase "$*" in *"-u "*) echo 4242; exit 0 ;; esac\nexit 1\n')
        (stub / "pgrep").chmod(0o755)
        self.entry.write_text(self.entry.read_text().replace('demo_user=$(stat -c %U "$DEMO_HOME" 2> /dev/null)', 'demo_user=other'))
        code, out = subprocess.run([str(self.entry), "start"], capture_output=True, text=True,
                                   env={**os.environ, "PATH": f"{stub}:{os.environ['PATH']}"}).returncode, ""
        self.assertEqual(code, 10)

    def test_a_day_the_script_marked_for_its_exchange_refuses_a_start(self):
        # loop#692: live_daily.sh writes started-<date> itself when the paid exchange falls on a later day than the start
        state = self.home / ".loop-live-ci"
        state.mkdir(exist_ok=True)
        (state / f"started-{time.strftime('%Y-%m-%d', time.gmtime())}").write_text("")
        code, out = self.call("start")
        self.assertEqual(code, 11, out)

    def test_exchange_call_sites_are_a_tripwire(self):
        self.script.write_text('#!/bin/bash\nbounded "$LAB_SH" exchange\nbounded "$LAB_SH" exchange\n')
        subprocess.run(["git", "-C", str(self.home / "loop-live"), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "y"], check=True, capture_output=True)
        self.assertEqual(self.call("start")[0], 12)

    @unittest.skipUnless(shutil.which("setsid"), "entry.sh starts the run with setsid (Linux)")
    def test_one_start_a_day_then_status_and_stage_without_a_pack(self):
        code, out = self.call("start")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.call("start")[0], 11)  # no retry
        for _ in range(50):
            code, out = self.call("status")
            if code != 20:
                break
            subprocess.run(["sleep", "0.2"])
        self.assertEqual(code, 0, out)
        self.assertIn("rc=", out)
        self.assertEqual(self.call("stage")[0], 23)  # the stub packed nothing

    @unittest.skipUnless(shutil.which("setsid"), "entry.sh starts the run with setsid (Linux)")
    def test_the_script_is_handed_the_days_mark_and_a_day_given_back_can_start_again(self):
        def run(body):
            self.script.write_text(f'#!/bin/bash\n{body}\nbounded "$LAB_SH" exchange\n')
            subprocess.run(["git", "-C", str(self.home / "loop-live"), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam",
                            body], check=True, capture_output=True)
            code, out = self.call("start")
            for _ in range(50):
                if self.call("status")[0] != 20:
                    break
                subprocess.run(["sleep", "0.2"])
            return code
        self.assertEqual(run('rm "$LOOP_LIVE_MARKER"'), 0)  # as a failed stage does
        self.assertEqual(run("true"), 0)
        self.assertEqual(run("false"), 11)

    def test_status_names_a_lab_refusal_by_a_fixed_reason_and_prints_no_log_text(self):
        state = self.home / ".loop-live-ci"
        state.mkdir(exist_ok=True)
        (state / "log").write_text(f"live_daily: run x\nlab.sh: NOT the pinned build:\nmesh-llm source {self.home}/src/secret does not contain the pin\n"
                                   "live_daily: lab.sh check failed: pin drift against versions.lock (see /x/build.json)\n")
        (state / "rc").write_text("5\n")
        code, out = self.call("status")
        self.assertEqual(code, 0)
        self.assertIn("reason: lab.sh check found pin drift", out)
        self.assertIn("rc=5", out)
        self.assertNotIn("secret", out)
        self.assertNotIn(str(self.home), out)
        for line, reason in (("lab.sh tools exited 1: a step's pinned tool did not install in /x", "pinned tool did not install"),
                             ("lab.sh running failed: a node is down (see its stderr)", "lab.sh running failed"),
                             ("lab.sh check exited 2", "lab.sh check itself failed"),
                             ("LOOP_LIVE_ENV /x/env is not readable", "env file could not be read"),
                             ("lab roll: lab.sh stage exited 1 (see /x/logs/live-stage.log); nothing was touched", "lab.sh stage failed before touching the lab"),
                             ("lab roll: lab.sh stage printed no staged build (see /x/out)", "printed no staged build"),
                             ("lab roll: lab.sh put-staged exited 1 (see /x/log)", "put-staged failed"),
                             ("lab roll not started: 100s are left of the run's limit", "lab roll not started"),
                             ("lab roll failed and rolled back: every node is on its previous build (see /x/log)", "rolled back"),
                             ("lab roll refused before it changed anything: (see /x/log)", "refused before it changed anything"),
                             ("lab roll failed and its rollback did not finish: /x/lock stays", "rollback did not finish"),
                             ("lab roll timed out (exit 124): /x/lock stays", "lab roll timed out"),
                             ("lab roll exited 9: the lab's state is unknown", "unexpected code"),
                             ("lab roll done (the roll's own check passed), but lab.sh check then exited 1 (see /x/build.json)", "check or env file afterwards failed"),
                             ("lab roll done, but sourcing LOOP_LIVE_ENV afterwards failed", "check or env file afterwards failed"),
                             ("lab.sh put-src exited 1: this commit's lab/ did not reach /x", "put-src failed"),
                             ("lab.sh running exited 3", "lab.sh running itself failed"),
                             ("resolve_deps failed: fatal: repository '/x/secret' not found", "could not resolve the floating dependencies"),
                             ("LOOP_DEPS /x/deps.json is not readable", "dependency snapshot (LOOP_DEPS) is not readable"),
                             ("set LAB_DIR (or LOOP_LIVE_ENV)", "LAB_DIR is not set")):
            (state / "log").write_text(f"live_daily: {line}\n")
            out = self.call("status")[1]
            self.assertIn(reason, out)
            self.assertNotIn("/x", out)
        (state / "log").write_text("live_daily: something unknown with /private/path\n")
        code, out = self.call("status")
        self.assertNotIn("reason:", out)
        self.assertNotIn("/private/path", out)

    def test_only_the_three_subcommands(self):
        self.assertEqual(self.call("bogus")[0], 2)
        self.assertEqual(subprocess.run([str(self.entry), "start", "x"], capture_output=True).returncode, 1)


class LimitsFit(unittest.TestCase):
    """loop#659: the stage a source runtime build needs must fit the run's own limit, which must fit the host's kill; the workflow's waits must
    outlast the host's kill (the host enforces it only when `status` is called) and its job limit must hold the waits plus overhead."""

    def test_the_default_stage_roll_and_run_limits_nest(self):
        import re
        live = (ROOT / "scripts" / "live_daily.sh").read_text()
        d = {k: int(re.search(rf"^{k}=\$\{{LIVE_\w+:-(\d+)\}}", live, re.M).group(1))
             for k in ("STAGE_TIMEOUT", "PUT_TIMEOUT", "ROLL_TIMEOUT", "ROLL_GRACE", "HARD_S", "DEADLINE_S")}
        self.assertGreaterEqual(d["HARD_S"], d["STAGE_TIMEOUT"] + d["PUT_TIMEOUT"] + d["ROLL_TIMEOUT"] + d["ROLL_GRACE"])
        self.assertLess(d["DEADLINE_S"], d["HARD_S"])
        entry = (ROOT / "ops" / "live-ci" / "entry.sh").read_text()
        m = re.search(r"^MAX_SECONDS=\$\(\((\d+) \* 3600( \+ (\d+))?\)\)", entry, re.M)
        host = int(m.group(1)) * 3600 + int(m.group(3) or 0)
        self.assertGreater(host, d["HARD_S"])
        wf_text = (ROOT / ".github" / "workflows" / "live-daily.yml").read_text()
        waits = [int(x) for x in re.findall(r"wait_run (\d+)", wf_text)]
        self.assertGreater(sum(waits) * 60, host + 600)  # a status call after the host's kill, with ten minutes to spare
        wf = int(re.search(r"timeout-minutes: (\d+)", wf_text).group(1))
        self.assertGreaterEqual(wf, sum(waits) + 20)  # checkout, authentications, start, final status and harvest
        self.assertLess(wf, 360)  # the runner's own limit


if __name__ == "__main__":
    unittest.main()
