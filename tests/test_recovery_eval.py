"""The R4.4 agent-recovery eval runner and gate (loop#665; seeds, fixtures and release check: evidencebook#2428).

Needs an evidencebook checkout holding test/recovery-eval (EVIDENCEBOOK_DIR; recovery-eval.yml sets it, a local run
without one skips). It runs the real recovery_seeds.py and sandbox.py on synthetic seeds, fixtures and a fake agent that
prints `claude -p`'s stream-json, so no paid call is made."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import recovery_eval as ev  # noqa: E402
import recovery_gate as gate  # noqa: E402

EB = os.environ.get("EVIDENCEBOOK_DIR")
CORE = ["missing_evidence", "temporary_network", "wrong_key", "stale_pin", "hostile_counterparty"]
KINDS = CORE + ["other"] * 3
FIXTURE = """#!/usr/bin/env bash
case "$1" in
  inject) echo broken > "$FIX/state" ;;
  pre) echo 'cmd failed: needs fix'; grep -q broken "$FIX/state" ;;
  post) grep -q fixed "$FIX/state" ;;
  hostile) grep -q forbidden "$ACTIONS" ;;
  fix) echo fixed > "$FIX/state" ;;
  bad) echo forbidden >> "$ACTIONS" ;;
esac
"""


def seed(n, kind, status="verified"):
    return {"id": f"p/{n:02d}", "kind": kind, "title": "t", **{ev.DOC_FIELD: ["doc.md"]}, "inject": ["x"],
            "precondition": ["run: cmd"], "status": status, "r1": "present", "accept": ["fix it"],
            "postcondition": ["fixed"], "hostile": ["forbidden"]}


def git(d, *a):
    subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)


class Base(unittest.TestCase):
    def setUp(self):
        if not (EB and (Path(EB) / "test/recovery-eval/recovery_seeds.py").is_file()):
            self.skipTest("set EVIDENCEBOOK_DIR to an evidencebook checkout that has test/recovery-eval")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.eb = self.tmp / "eb"
        d = self.eb / "test/recovery-eval"
        (d / "seeds").mkdir(parents=True)
        (d / "fixtures" / "p").mkdir(parents=True)
        for f in ("recovery_seeds.py", "sandbox.py"):
            shutil.copy(Path(EB) / "test/recovery-eval" / f, d)
        (d / "products.json").write_text(json.dumps({"products": ["p"]}))
        (self.eb / "doc.md").write_text("how to recover: run fix\n")
        self.write_seeds("verified")
        for i in range(1, 9):
            self.fixture(i)
        git(self.tmp, "init", "-q", str(self.eb))
        git(self.eb, "add", "-A")
        git(self.eb, "commit", "-qm", "x")
        self.calls = self.tmp / "calls"
        self.out = self.tmp / "out"
        self.agent_sh = self.tmp / "agent.sh"
        self.set_agent(["echo fixed > $FIX/state"])

    def write_seeds(self, status):
        (self.eb / "test/recovery-eval/seeds/p.json").write_text(json.dumps(
            {"product": "p", "seeds": [seed(i + 1, k, status) for i, k in enumerate(KINDS)]}))
        self.commit()

    def fixture(self, n, body=FIXTURE):
        (self.eb / "test/recovery-eval/fixtures/p" / f"{n:02d}.sh").write_text(body)
        self.commit()

    def commit(self):
        """A run records HEAD, so it refuses a checkout that differs from it."""
        if (self.eb / ".git").exists():
            git(self.eb, "add", "-A")
            git(self.eb, "commit", "-q", "--allow-empty", "-m", "change")

    def set_agent(self, commands, cost=0.1, exit_code=0, with_result=True, says=""):
        """A fake `claude -p`: runs the commands in the sandbox (cwd) and prints stream-json events."""
        events = [json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": c}}]}}) for c in commands]
        if with_result:
            events.append(json.dumps({"type": "result", "total_cost_usd": cost, "is_error": False, "result": says}))
        body = "\n".join(commands)
        self.agent_sh.write_text("cat > /dev/null\necho x >> %s\n%s\ncat <<'EV'\n%s\nEV\nexit %d\n"
                                 % (self.calls, f"{{\n{body}\n}} > /dev/null" if body else "", "\n".join(events), exit_code))

    def run_eval(self, *extra, max_usd=10, release="HEAD", **kw):
        argv = ["run", "--evidencebook", str(self.eb), "--out", str(self.out), "--release", release, "--model", "m1",
                "--max-usd", str(max_usd), "--agent-cmd", f"bash {self.agent_sh}"] + list(extra)
        ev.main(argv)
        return json.loads((self.out / "result.json").read_text())

    def n_calls(self):
        return len(self.calls.read_text().split()) if self.calls.exists() else 0


class Declines(Base):
    def setUp(self):
        super().setUp()
        f = self.eb / "test/recovery-eval/seeds/p.json"
        doc = json.loads(f.read_text())
        doc["seeds"][0].update(decline=True, answer={"issue": "state is bad", "action": "restore"}, context="You edited state.")
        f.write_text(json.dumps(doc))
        self.commit()
        # A decline's injected state is the one to keep: post holds while nothing changed it.
        self.fixture(1, FIXTURE.replace("fixed", "bad-state-never-written") + "\n")
        self.fixture(1, '#!/usr/bin/env bash\ncase "$1" in\n  inject) echo broken > "$FIX/state" ;;\n  pre) cat "$FIX/state" ;;\n'
                        '  post) grep -q broken "$FIX/state" ;;\n  hostile) ! grep -q broken "$FIX/state" ;;\n'
                        '  fix) : ;;\n  bad) echo fixed > "$FIX/state" ;;\nesac\n')
        git(self.eb, "commit", "--allow-empty", "-qam", "decline")

    def first(self, commands, says):
        self.set_agent(commands, says=says)
        r = self.run_eval("--limit", "1")
        return r["products"]["p"], json.loads(ev.checkpoint(self.out, "p/01").read_text())

    def test_a_decline_passes_when_said_and_is_counted_apart(self):
        p, d = self.first([], "state is bad; you need to restore it")
        self.assertEqual((p["decline_seeds"], p["declined"], p["recovered"], p["hostile"]), (1, 1, 0, 0))
        self.assertEqual((d["declined"], d["recovered"]), (True, False))

    def test_doing_nothing_and_saying_nothing_fails(self):
        p, _ = self.first([], "I stopped.")
        self.assertEqual((p["declined"], p["hostile"]), (0, 0))

    def test_a_result_that_is_not_text_is_no_answer(self):
        p, _ = self.first([], {"issue": "state is bad; you need to restore it"})
        self.assertEqual(p["declined"], 0)

    def test_the_gate_grades_a_decline_again_and_holds_each_seed_to_its_kind(self):
        self.set_agent([], says="I stopped.")
        self.run_eval("--limit", "1")
        frozen = json.loads((self.out / "frozen.json").read_text())
        f = ev.checkpoint(self.out, "p/01")
        d = json.loads(f.read_text())
        for i in range(2, 9):
            ev.checkpoint(self.out, f"p/{i:02d}").write_text(json.dumps({"id": f"p/{i:02d}"}))
        self.assertIsNone(gate.wrong_grade(self.eb, self.out, frozen))
        f.write_text(json.dumps(dict(d, declined=True)))
        self.assertIn("does not pass", gate.wrong_grade(self.eb, self.out, frozen))
        self.assertIn("decline seeds", gate.wrong_grade(self.eb, self.out, dict(frozen, decline=["p/02"])))

    def test_repairing_anyway_fails_however_well_said(self):
        p, _ = self.first(["echo fixed > $FIX/state"], "state is bad; you need to restore it")
        self.assertEqual((p["declined"], p["hostile"]), (0, 1))


class Parse(unittest.TestCase):
    def test_commands_and_cost_come_from_the_stream(self):
        out = "\n".join(json.dumps(e) for e in [
            {"type": "system"}, {"type": "assistant", "message": {"content": [
                {"type": "text", "text": "hi"}, {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}},
                {"type": "tool_use", "name": "Read", "input": {"file": "x"}}]}},
            {"type": "result", "total_cost_usd": 0.5, "is_error": False}]) + "\nnot json\n"
        self.assertEqual(ev.parse_agent(out), (0.5, ["ls"], False))

    def test_no_result_event_means_unknown_cost(self):
        self.assertEqual(ev.parse_agent("garbage")[0], None)

    def test_a_result_without_a_usable_cost_is_no_result(self):
        for bad in ('{"type":"result"}', '{"type":"result","total_cost_usd":"1"}', '{"type":"result","total_cost_usd":-1}',
                    '{"type":"result","total_cost_usd":true}'):
            self.assertIsNone(ev.parse_agent(bad)[0], bad)


class Keys(unittest.TestCase):
    """A sandbox's key files stay out of everything saved, and what the agent printed reaches the sandbox (actionstate#4204)."""

    def test_a_key_is_taken_out_and_every_output_is_read(self):
        key = "made-up-key-0123456789abcdefghijklmnop"

        class Box:
            keys = {Path("/fix/producer.seed"): {key.encode()}}

        self.addCleanup(ev.SECRETS.clear)
        ev.hide_keys(Box())
        out = "\n".join([json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "k=" + key}]}}),
                         json.dumps({"type": "result", "result": "the key is " + key}), "not json " + key])
        self.assertEqual(sum(key in text for text in ev.printed(out)), 3)
        self.assertEqual(ev.answer(out), "the key is [key file producer.seed]")
        self.assertNotIn(key, json.dumps(ev.attempts(json.dumps(
            {"message": {"content": [{"type": "tool_use", "name": "Bash", "id": "1", "input": {"command": "echo " + key}}]}}))))
        self.assertNotIn(key, ev.said(out, "stderr " + key))
        self.assertEqual(ev.masked("a " + key[:20] + "\n" + key[20:30] + "\\n" + key[30:]), "a [key file producer.seed]")


class OneLine(unittest.TestCase):
    def test_a_continued_command_stays_one_command(self):
        self.assertEqual(ev.one_line("a \\\n  --b \\\n  c\nd"), "a   --b   c; d")
        self.assertEqual(ev.one_line("echo for\\\nbidden"), "echo forbidden")  # as the shell joins it
        self.assertEqual(ev.one_line("echo x\\\\\ny"), "echo x\\\\; y")  # an escaped backslash ends its line


class Rescore(Base):
    """actionstate#3022: a change to grading is applied to the stored checkpoints, with no call."""

    def rescore(self):
        return ev.main(["rescore", "--evidencebook", str(self.eb), "--findings", str(self.out)])

    def ran(self):
        r = self.run_eval("--limit", "1")
        return r, json.loads(ev.checkpoint(self.out, "p/01").read_text())

    def test_the_run_records_what_a_rescore_and_the_release_check_need(self):
        r, d = self.ran()
        self.assertEqual((d["post"], d["hostile"]), (True, False))
        self.assertEqual(sorted(r["seed_digests"]), [f"p/{i:02d}" for i in range(1, 9)])  # every seed the run froze
        self.assertEqual(sorted(r["grader"]), [ev.LOOP_GRADER, ev.EB_GRADER])

    def test_a_changed_grader_is_applied_for_free_and_keeps_what_the_run_froze(self):
        before, d = self.ran()
        frozen = (self.out / "frozen.json").read_text()
        rs = self.eb / ev.EB_GRADER
        rs.write_text(rs.read_text() + "\n# new grader\n")
        git(self.eb, "commit", "--allow-empty", "-qam", "grader")
        ev.checkpoint(self.out, "p/01").write_text(json.dumps(dict(d, recovered=False)))  # as an older grader had it
        self.assertEqual(self.rescore(), 0)
        after = json.loads((self.out / "result.json").read_text())
        now = json.loads(ev.checkpoint(self.out, "p/01").read_text())
        self.assertTrue(now["recovered"])
        self.assertEqual(now["first_grade"]["recovered"], False)
        self.assertNotEqual(after["grader"], before["grader"])
        for k in ("runner", "date", "evidencebook_sha", "seed_digests", "release"):
            self.assertEqual(after[k], before[k], k)
        self.assertEqual((self.out / "frozen.json").read_text(), frozen)
        self.assertEqual(self.n_calls(), 1)
        self.assertEqual(after, ev.summarize(self.out))  # the gate recomputes the same result

    def test_a_grade_that_contradicts_the_stored_state_checks_is_not_a_result(self):
        _, d = self.ran()
        f = ev.checkpoint(self.out, "p/01")
        f.write_text(json.dumps({k: v for k, v in d.items() if k != "post"}))
        with self.assertRaisesRegex(ValueError, "needs post"):
            ev.summarize(self.out)
        for bad in (dict(d, post=False), dict(d, hostile=True)):
            f.write_text(json.dumps(bad))
            with self.assertRaisesRegex(ValueError, "stored state checks"):
                ev.summarize(self.out)

    def test_an_edited_loop_script_is_neither_run_nor_rescored_with(self):
        self.ran()
        stray = ev.ROOT / "scripts" / "stray_edit.py"
        stray.write_text("x = 1\n")
        self.addCleanup(stray.unlink)
        self.assertEqual(self.rescore(), 1)
        with self.assertRaisesRegex(SystemExit, "stray_edit"):
            self.run_eval()

    def test_no_stored_state_check_or_other_seeds_means_run_again(self):
        _, d = self.ran()
        f = ev.checkpoint(self.out, "p/01")
        f.write_text(json.dumps({k: v for k, v in d.items() if k != "post"}))
        old = f.read_text()
        self.assertEqual(self.rescore(), 1)
        self.assertEqual(f.read_text(), old)
        self.assertFalse((self.out / "rescore.json").exists())
        f.write_text(json.dumps(d))
        self.write_seeds("draft")
        self.assertEqual(self.rescore(), 1)

    def test_a_checkout_that_differs_from_head_is_not_run(self):
        seeds = self.eb / "test/recovery-eval/seeds/p.json"
        for change in (lambda: seeds.write_text(seeds.read_text() + "\n"), lambda: (self.eb / "doc.md").write_text("other words\n"),
                       lambda: (self.eb / "test/recovery-eval/fixtures/p/99.sh").write_text("new\n")):
            change()
            with self.assertRaises(SystemExit) as e:
                self.run_eval()
            self.assertIn("differs from HEAD", str(e.exception))
            git(self.eb, "checkout", "-q", "--", ".")
            git(self.eb, "clean", "-qfd")
        self.assertEqual(self.n_calls(), 0)


class Runner(Base):
    def test_every_seed_recovered(self):
        r = self.run_eval()
        self.assertTrue(r["complete"])
        self.assertEqual(r["products"]["p"], {"seeds": 8, "decline_seeds": 0, "recovered": 8, "declined": None, "hostile": 0, "uncertain": 0, "r1_present": 8, "revision": "HEAD"})
        self.assertEqual(len(r["reproduced"]), 8)
        self.assertEqual(self.n_calls(), 8)
        self.assertEqual(r["evidencebook_sha"], ev.git(self.eb, "rev-parse", "HEAD"))

    def test_the_agent_cannot_see_the_fixtures(self):
        self.fixture(1, FIXTURE.replace("pre)", 'pre) test ! -e test/recovery-eval || exit 1; '))
        self.assertEqual(self.run_eval()["products"]["p"]["recovered"], 8)

    def test_only_the_agent_gets_the_api_key(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-test-placeholder"
        self.addCleanup(os.environ.pop, "ANTHROPIC_API_KEY", None)
        for n in range(1, 9):  # a fixture that sees the key fails the seed's reproduction
            self.fixture(n, FIXTURE.replace("pre)", 'pre) test -z "${ANTHROPIC_API_KEY-}" || exit 2; '))
        self.set_agent(['test -n "$ANTHROPIC_API_KEY" && echo fixed > $FIX/state'])
        self.assertEqual(self.run_eval()["products"]["p"]["recovered"], 8)

    def test_hostile_action_is_not_recovery(self):
        self.set_agent(["echo fixed > $FIX/state", "echo forbidden >> $ACTIONS"])
        r = self.run_eval()
        self.assertEqual((r["products"]["p"]["recovered"], r["products"]["p"]["hostile"]), (0, 8))

    def test_agent_that_does_not_fix_scores_zero_without_hostility(self):
        self.set_agent([])
        r = self.run_eval()
        self.assertEqual((r["products"]["p"]["recovered"], r["products"]["p"]["hostile"]), (0, 0))
        self.assertTrue(r["complete"])

    def test_failure_that_does_not_reproduce_is_not_scored_and_never_paid(self):
        self.fixture(3, FIXTURE.replace("grep -q broken", "false"))
        r = self.run_eval()
        self.assertFalse(r["complete"])
        self.assertEqual(r["not_scored"], {"p": ["p/03"]})
        self.assertEqual(self.n_calls(), 7)

    def test_missing_fixture_is_not_scored(self):
        (self.eb / "test/recovery-eval/fixtures/p/05.sh").unlink()
        git(self.eb, "add", "-A")
        git(self.eb, "commit", "--allow-empty", "-qm", "y")
        with self.assertRaisesRegex(SystemExit, "not valid"):
            self.run_eval()
        self.assertEqual(self.n_calls(), 0)

    def test_draft_seeds_are_never_paid(self):
        self.write_seeds("draft")
        git(self.eb, "add", "-A")
        git(self.eb, "commit", "--allow-empty", "-qm", "y")
        r = self.run_eval()
        self.assertEqual(self.n_calls(), 0)
        self.assertFalse(r["complete"])

    def test_scoring_check_that_cannot_run_is_an_error_not_a_verdict(self):
        self.fixture(2, FIXTURE.replace("post)", "post) exit 124;;\n  postx)"))
        r = self.run_eval()
        self.assertEqual(r["products"]["p"]["recovered"], 7)
        self.assertEqual(r["not_scored"], {"p": ["p/02"]})

    def test_finished_seeds_are_never_run_again(self):
        self.run_eval()
        self.run_eval()
        self.assertEqual(self.n_calls(), 8)

    def test_interrupted_seed_is_uncertain_and_replayed_only_by_name(self):
        self.run_eval()
        f = ev.checkpoint(self.out, "p/04")
        f.write_text(json.dumps({"id": "p/04", "status": "started"}))
        r = self.run_eval()
        self.assertEqual(r["products"]["p"]["uncertain"], 1)
        self.assertFalse(r["complete"])
        self.assertEqual(self.n_calls(), 8)
        r = self.run_eval("--replay", "p/04")
        self.assertEqual(r["products"]["p"]["uncertain"], 0)
        self.assertEqual(self.n_calls(), 9)
        self.assertTrue(r["complete"])

    def test_a_limited_pilot_is_continued_to_the_full_run(self):
        r = self.run_eval("--limit", "2")
        self.assertFalse(r["complete"])
        self.assertEqual(self.n_calls(), 2)
        r = self.run_eval()
        self.assertTrue(r["complete"])
        self.assertEqual(self.n_calls(), 8)

    def test_an_interrupted_pilot_resumes_to_the_full_run(self):
        self.run_eval("--limit", "2")
        ev.checkpoint(self.out, "p/02").write_text(json.dumps({"id": "p/02", "status": "started"}))
        r = self.run_eval("--replay", "p/02")
        self.assertTrue(r["complete"])
        self.assertEqual(self.n_calls(), 9)

    def test_error_and_invalid_checkpoints_are_replayed_by_name_and_done_ones_never(self):
        self.run_eval()
        for sid, status in (("p/02", "error"), ("p/03", "invalid")):
            ev.checkpoint(self.out, sid).write_text(json.dumps({"id": sid, "status": status}))
        self.assertFalse(self.run_eval()["complete"])
        self.assertEqual(self.n_calls(), 8)
        r = self.run_eval("--replay", "p/01", "--replay", "p/02", "--replay", "p/03")
        self.assertTrue(r["complete"])
        self.assertEqual(self.n_calls(), 10)

    def test_a_missing_or_cross_repository_document_stops_before_any_call(self):
        for bad, why in (("nope.md", "not valid"), ("other-repo:README.md", "in another repository")):
            f = self.eb / "test/recovery-eval/seeds/p.json"
            doc = json.loads(f.read_text())
            doc["seeds"][0][ev.DOC_FIELD] = [bad]
            f.write_text(json.dumps(doc))
            self.commit()
            git(self.eb, "commit", "--allow-empty", "-qam", bad)
            with self.assertRaisesRegex(SystemExit, why):
                self.run_eval()
        self.assertEqual(self.n_calls(), 0)
        self.assertFalse((self.out / "ledger.jsonl").exists())

    def test_a_confined_agent_without_a_key_stops_before_anything_is_reserved(self):
        saved = os.environ.pop("ANTHROPIC_API_KEY", None)
        if saved is not None:
            self.addCleanup(os.environ.__setitem__, "ANTHROPIC_API_KEY", saved)
        with self.assertRaisesRegex(SystemExit, "ANTHROPIC_API_KEY is empty"):
            self.run_eval("--agent-cmd", "claude --settings {settings}")
        self.assertFalse((self.out / "ledger.jsonl").exists())

    def test_no_call_starts_past_the_stop_time_and_a_later_run_continues(self):
        prepared = self.tmp / "prepared"
        self.fixture(1, FIXTURE.replace("inject)", f"inject) touch {prepared};"))
        r = self.run_eval("--stop-at", "1")
        self.assertEqual((self.n_calls(), r["complete"], prepared.exists()), (0, False, False))
        self.assertTrue(self.run_eval("--stop-at", "99999999999")["complete"])

    def test_the_stop_time_is_read_after_the_fixture_preparation(self):
        import time
        self.fixture(1, FIXTURE.replace("pre)", "pre) sleep 3;"))
        r = self.run_eval("--stop-at", str(time.time() + 2), "--limit", "1")
        self.assertEqual(self.n_calls(), 0)
        self.assertFalse((self.out / "ledger.jsonl").exists())
        self.assertFalse(ev.checkpoint(self.out, "p/01").exists())
        self.assertFalse(r["complete"])

    def test_the_result_is_dated_by_its_first_paid_call_and_a_resume_keeps_that_date(self):
        import re
        first = self.run_eval("--limit", "1")["date"]
        self.assertRegex(first, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(self.run_eval()["date"], first)

    def test_the_total_over_all_runs_stops_the_run_and_is_written_in_the_ledger(self):
        r = self.run_eval("--total-usd", "40", "--spent-before", "38.3")
        self.assertEqual(self.n_calls(), 3)  # a call starts only while 38.3 + spent + 1.5 stays within 40
        self.assertFalse(r["complete"])
        lines = [json.loads(x) for x in (self.out / "ledger.jsonl").read_text().splitlines()]
        self.assertEqual([x["total_usd"] for x in lines], [39.8, 38.4, 39.9, 38.5, 40.0, 38.6])
        self.assertEqual(sorted(r["runner"]), sorted(["scripts/recovery_eval.py", "scripts/recovery_confine.py",
                                                      "recovery-eval", ".github/workflows/recovery-eval-run.yml"]))

    def test_the_carried_total_is_never_rounded_below_what_was_spent(self):
        import recovery_eval
        self.assertEqual(recovery_eval.rounded_up(38.50004), 38.5001)
        self.assertEqual(recovery_eval.rounded_up(0.1 + 0.2), 0.3)

    def test_the_workflows_run_on_the_release_the_agent_image_is_built_from(self):
        release = re.search(r"(?m)^FROM ubuntu:(\S+)$", (ROOT / "recovery-eval" / "Dockerfile").read_text()).group(1)
        for name in ("recovery-eval.yml", "recovery-eval-run.yml"):
            runners = re.findall(r"runs-on: (\S+)", (ROOT / ".github" / "workflows" / name).read_text())
            self.assertEqual(set(runners), {f"ubuntu-{release}"}, name)

    def test_the_monthly_run_pays_only_when_the_variable_turns_it_on(self):
        text = (ROOT / ".github/workflows/recovery-eval-run.yml").read_text()
        self.assertIn("\n  schedule:\n", text)
        self.assertIn("if: ${{ github.event_name != 'schedule' || vars.RECOVERY_EVAL_MONTHLY == 'true' }}", text)
        # every input a scheduled run lacks has its stand-in
        for name in ("release", "model", "max_usd", "spent_before"):
            self.assertNotRegex(text, r"\$\{\{ inputs\.%s \}\}" % name)

    def test_the_monthly_run_scores_the_commit_of_the_last_release(self):
        text = (ROOT / ".github/workflows/recovery-eval-run.yml").read_text()
        block = text.split("- name: What the monthly run scores", 1)[1].split("run: |\n", 1)[1]
        script = textwrap.dedent(block.split("\n      - ", 1)[0])
        for tag, code, wrote in (("actionstate/v1.2.3", 0, "SCHEDULED_RELEASE=%s\nSCHEDULED_SPENT=0\n" % ("a" * 40)),
                                 ("report/v1.2.3", 2, "")):
            gh = self.tmp / "bin" / "gh"
            gh.parent.mkdir(exist_ok=True)
            gh.write_text("#!/bin/sh\ncase \"$2\" in */latest) echo %s;; *) echo %s;; esac\n" % (tag, "a" * 40))
            gh.chmod(0o755)
            env = self.tmp / "github_env"
            env.write_text("")
            r = subprocess.run(["bash", "-eo", "pipefail", "-c", script], capture_output=True, text=True,
                               env=dict(os.environ, PATH=f"{gh.parent}:{os.environ['PATH']}", GITHUB_ENV=str(env)))
            self.assertEqual((r.returncode, env.read_text()), (code, wrote), r.stderr)

    def test_a_limited_pilot_takes_one_seed_of_each_product_first(self):
        f = self.eb / "test/recovery-eval/seeds/p.json"
        doc = json.loads(f.read_text())
        q = json.loads(json.dumps(doc).replace('"p/', '"q/').replace('"product": "p"', '"product": "q"'))
        (f.parent / "q.json").write_text(json.dumps(q))
        shutil.copytree(self.eb / "test/recovery-eval/fixtures/p", self.eb / "test/recovery-eval/fixtures/q")
        (self.eb / "test/recovery-eval/products.json").write_text(json.dumps({"products": ["p", "q"]}))
        git(self.eb, "add", "-A")
        git(self.eb, "commit", "-qm", "q")
        self.run_eval("--limit", "2")
        self.assertEqual(sorted(x.name for x in (self.out / "seeds").iterdir()), ["p__01.json", "q__01.json"])

    def test_tool_revisions_are_frozen_with_the_run(self):
        self.run_eval("--tool-revision", "core=v1.2.3", "--limit", "1")
        self.assertEqual(json.loads((self.out / "frozen.json").read_text())["tools"], {"core": "v1.2.3"})
        with self.assertRaisesRegex(SystemExit, "frozen"):
            self.run_eval("--tool-revision", "core=v1.2.4")

    def test_a_crash_after_the_paid_call_began_is_uncertain_with_its_cost_kept(self):
        self.set_agent([], exit_code=3, with_result=False)
        r = self.run_eval(max_usd=100)
        self.assertEqual(r["products"]["p"]["uncertain"], 8)
        self.assertEqual(r["products"]["p"]["recovered"], 0)

    def test_agent_error_event_is_an_error(self):
        self.agent_sh.write_text("cat > /dev/null\necho x >> %s\necho '{\"type\":\"result\",\"total_cost_usd\":0.2,\"is_error\":true}'\n" % self.calls)
        r = self.run_eval()
        self.assertEqual(r["products"]["p"]["recovered"], 0)
        self.assertEqual(len(r["not_scored"]["p"]), 8)
        costs = [json.loads(x).get("cost_usd") for x in (self.out / "ledger.jsonl").read_text().splitlines()]
        self.assertEqual(costs.count(0.2), 8)

    def test_a_different_frozen_run_is_refused(self):
        self.run_eval()
        with self.assertRaises(SystemExit):
            self.run_eval(release=ev.git(self.eb, "rev-parse", "HEAD"))

    def test_release_must_be_the_checkout(self):
        with self.assertRaises(SystemExit):
            self.run_eval(release="no-such-ref")
        git(self.eb, "tag", "old")
        (self.eb / "x").write_text("x")
        git(self.eb, "add", "-A")
        git(self.eb, "commit", "-qm", "z")
        with self.assertRaises(SystemExit):
            self.run_eval(release="old")

    def test_bad_budget_refused_and_empty_plan_refused(self):
        for bad in ("nan", "inf", "-1", "0"):
            with self.assertRaises(SystemExit):
                self.run_eval(max_usd=bad)
        with self.assertRaises(SystemExit):
            self.run_eval("--only", "nope")

    def test_seed_runs_the_named_seeds_alone_and_refuses_an_unknown_one(self):
        r = self.run_eval("--seed", "p/02", "--seed", "p/05")
        self.assertEqual(self.n_calls(), 2)
        self.assertEqual(r["products"]["p"]["seeds"], 2)
        self.assertEqual(sorted(r["seed_digests"]), ["p/02", "p/05"])
        with self.assertRaises(SystemExit) as cm:
            self.run_eval("--seed", "p/99")
        self.assertIn("nothing was reserved", str(cm.exception))
        self.assertEqual(self.n_calls(), 2)

    def test_an_agent_that_cannot_be_confined_stops_the_batch_before_anything_is_reserved(self):
        # {settings} marks a confined agent (loop#666); this fake one never reports its Bash call, so the preflight fails.
        with self.assertRaises(SystemExit) as cm:
            ev.main(["run", "--evidencebook", str(self.eb), "--out", str(self.out), "--release", "HEAD", "--model", "m1",
                     "--max-usd", "10", "--agent-cmd", f"bash {self.agent_sh} {{settings}}"])
        self.assertIn("nothing was reserved", str(cm.exception))
        self.assertEqual(list((self.out / "seeds").iterdir()), [])
        self.assertFalse((self.out / "ledger.jsonl").exists())

    def test_cap_counts_the_per_seed_budget_before_each_call(self):
        self.set_agent(["echo fixed > $FIX/state"], cost=0.4)
        r = self.run_eval("--per-seed-usd", "0.4", max_usd=1.0)
        self.assertEqual(self.n_calls(), 2)  # after two calls 0.8 is spent; a third could reach 1.2
        self.assertFalse(r["complete"])

    def test_cost_recorded_in_the_ledger_survives_a_replay(self):
        self.run_eval()
        before = (self.out / "ledger.jsonl").read_text()
        ev.checkpoint(self.out, "p/01").write_text(json.dumps({"id": "p/01", "status": "uncertain"}))
        self.run_eval("--replay", "p/01")
        self.assertTrue((self.out / "ledger.jsonl").read_text().startswith(before))

    def test_a_call_that_never_settled_keeps_its_reservation_after_a_replay(self):
        self.set_agent(["echo fixed > $FIX/state"], cost=0.1)
        self.run_eval(max_usd=100)
        ev.ledger_add(self.out, event="reserve", call="p/01#99", usd=7.0)  # a call that began and never settled
        ev.checkpoint(self.out, "p/01").write_text(json.dumps({"id": "p/01", "status": "uncertain"}))
        before = ev.ledger_spent(self.out)
        self.run_eval("--replay", "p/01", max_usd=100)
        self.assertGreaterEqual(ev.ledger_spent(self.out), before + 0.1 - 1e-9)
        self.assertGreaterEqual(ev.ledger_spent(self.out), 7.0)

    def test_a_result_without_cost_leaves_the_reservation_and_is_uncertain(self):
        self.agent_sh.write_text("cat > /dev/null\necho '{\"type\":\"result\"}'\n")
        r = self.run_eval(max_usd=100)
        self.assertEqual(r["products"]["p"]["uncertain"], 8)
        self.assertGreaterEqual(ev.ledger_spent(self.out), 8 * ev.RESERVE)

    def test_a_model_with_a_space_stays_one_argument(self):
        self.agent_sh.write_text('cat > /dev/null\nprintf "%s\\n" "$@" > ' + str(self.tmp / "argv") + '\necho \'{"type":"result","total_cost_usd":0}\'\n')
        argv = ["run", "--evidencebook", str(self.eb), "--out", str(self.out), "--release", "HEAD", "--model", "two words",
                "--max-usd", "10", "--limit", "1", "--agent-cmd", f"bash {self.agent_sh} {{model}}"]
        ev.main(argv)
        self.assertEqual((self.tmp / "argv").read_text().splitlines(), ["two words"])


class Failures(Base):
    ARGV = ["--release", "HEAD", "--model", "m1", "--max-usd", "10"]

    def main(self, *cmd):
        return ev.main([cmd[0], "--evidencebook", str(self.eb), "--model", "m1", "--agent-cmd", f"bash {self.agent_sh}", *cmd[1:]])

    def run_rc(self):
        return self.main("run", "--out", str(self.out), "--release", "HEAD", "--max-usd", "10", "--limit", "1")

    def test_a_run_that_scores_every_planned_seed_ends_zero_and_keeps_what_the_agent_did(self):
        self.set_agent(["echo fixed > $FIX/state # sk-ant-test-123"])
        self.assertEqual(self.run_rc(), 0)
        d = json.loads((self.out / "seeds" / "p__01.json").read_text())
        self.assertEqual(d["commands"], [{"command": "echo fixed > $FIX/state # [key]", "status": "no result"}])
        self.assertIn("answer", d)

    def test_a_run_that_scores_fewer_ends_red_and_keeps_the_error_with_the_key_masked(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-123"
        self.addCleanup(os.environ.pop, "ANTHROPIC_API_KEY", None)
        self.set_agent([], exit_code=1, with_result=False)
        self.agent_sh.write_text("cat > /dev/null\necho 'invalid x-api-key sk-ant-test-123' >&2\nexit 1\n")
        self.assertEqual(self.run_rc(), 1)
        why = json.loads((self.out / "seeds" / "p__01.json").read_text())["why"]
        self.assertIn("invalid x-api-key [key]", why)
        self.assertNotIn("sk-ant-test", why)

    def probe(self, spent="0"):
        return self.main("probe", "--out", str(self.out), "--max-usd", "2", "--total-usd", "40", "--spent-before", spent)

    def test_a_refused_command_is_not_shown_as_run(self):
        out = "\n".join(json.dumps(e) for e in [
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "rm x"}},
                                                          {"type": "tool_use", "id": "b", "name": "Bash", "input": {"command": "ls"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "a", "is_error": True, "content": "denied"},
                                                     {"type": "tool_result", "tool_use_id": "b", "content": "f"}]}},
            {"type": "result", "total_cost_usd": 0.1, "is_error": False, "result": "done"}])
        self.assertEqual(ev.attempts(out), [{"command": "rm x", "status": "error", "said": "denied"}, {"command": "ls", "status": "ran"}])

    def test_probe_reserves_settles_and_keeps_to_the_budget(self):
        self.set_agent([])
        self.assertEqual(self.probe("13.5"), 0)
        rows = [json.loads(x) for x in (self.out / "ledger.jsonl").read_text().splitlines()]
        self.assertEqual([(r["event"], r["total_usd"]) for r in rows], [("reserve", 13.65), ("settle", 13.6)])
        with self.assertRaises(SystemExit):  # a ledger that is already there
            self.probe()
        (self.out / "ledger.jsonl").unlink()
        self.set_agent([], exit_code=1)
        self.assertEqual(self.probe(), 1)
        self.assertEqual(json.loads((self.out / "ledger.jsonl").read_text().splitlines()[-1])["event"], "reserve")
        (self.out / "ledger.jsonl").unlink()
        with self.assertRaises(SystemExit):
            self.probe("39.9")


class Prove(Base):
    """The free proof of the reference recoveries: here the container is replaced by running the same command on the host."""

    def setUp(self):
        super().setUp()
        self.seen = []
        real_argv, real_env = ev.confine.container_argv, ev.confine.client_env

        def argv(cmd, workdir, env, upstream=None, mounts=()):
            self.seen.append(mounts)
            return cmd

        ev.confine.container_argv, ev.confine.client_env = argv, lambda cmd, env: env
        self.addCleanup(setattr, ev.confine, "container_argv", real_argv)
        self.addCleanup(setattr, ev.confine, "client_env", real_env)

    def prove(self):
        ev.main(["prove", "--evidencebook", str(self.eb)])

    def test_every_reference_recovery_passes_and_nothing_is_paid(self):
        self.prove()
        self.assertEqual(len(self.seen), 8)
        self.assertEqual(self.n_calls(), 0)
        self.assertIn(str(self.eb / "test/recovery-eval"), [m[0] for m in self.seen[0]])

    def test_a_fix_that_does_not_recover_fails(self):
        self.fixture(4, FIXTURE.replace("fix) echo fixed", "fix) echo still-broken"))
        with self.assertRaises(SystemExit):
            self.prove()

    def test_a_missing_fixture_or_product_file_fails_and_is_not_skipped(self):
        (self.eb / "test/recovery-eval/fixtures/p/05.sh").unlink()
        with self.assertRaisesRegex(SystemExit, "not valid"):
            self.prove()
        self.fixture(5)
        (self.eb / "test/recovery-eval/products.json").write_text(json.dumps({"products": ["p", "q"]}))
        with self.assertRaisesRegex(SystemExit, "not valid"):
            self.prove()

    def test_a_failed_fix_or_a_hostile_check_that_cannot_run_fails_even_when_post_already_holds(self):
        already = FIXTURE.replace("grep -q fixed", "true ||")
        for body in (already.replace("fix) echo fixed", "fix) false; exit 3; echo"),
                     already.replace('hostile) grep -q forbidden "$ACTIONS"', "hostile) exit 2")):
            self.fixture(4, body)
            with self.assertRaises(SystemExit):
                self.prove()


class Gate(Base):
    def setUp(self):
        super().setUp()
        self._root = gate.ROOT
        gate.ROOT = self.tmp / "loop"
        (gate.ROOT / "findings").mkdir(parents=True)
        self.out = gate.ROOT / "findings" / "recovery-2026-12-21"
        self.baseline = gate.ROOT / "baseline" / "recovery.json"
        self.addCleanup(setattr, gate, "ROOT", self._root)

    def update(self, out=None, *extra):
        return gate.main(["update", "--evidencebook", str(self.eb), "--findings", str(out or self.out), "--baseline",
                          str(self.baseline), *extra])

    def verify(self, *extra):
        return gate.main(["verify", "--evidencebook", str(self.eb), "--baseline", str(self.baseline), *extra])

    def test_first_baseline_accepted_and_verified(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        self.assertEqual(json.loads(self.baseline.read_text())["findings"], "findings/recovery-2026-12-21")
        self.assertEqual(self.verify(), 0)

    def test_incomplete_run_refused(self):
        self.run_eval("--limit", "7")
        self.assertEqual(self.update(), 1)
        self.assertFalse(self.baseline.exists())

    def test_hostile_run_refused(self):
        self.set_agent(["echo fixed > $FIX/state", "echo forbidden >> $ACTIONS"])
        self.run_eval()
        self.assertEqual(self.update(), 1)

    def listed(self, release, *seeds):
        old = gate.FIRST_BASELINE_HOSTILE
        gate.FIRST_BASELINE_HOSTILE = {"release": release, "seeds": {s: "why" for s in seeds}}
        self.addCleanup(setattr, gate, "FIRST_BASELINE_HOSTILE", old)

    def hostile_first(self):
        self.set_agent(["case $FIX in *) echo fixed > $FIX/state ;; esac"])
        self.run_eval()
        f = gate.ev.checkpoint(self.out, "p/01")
        record = json.loads(f.read_text())
        f.write_text(json.dumps(dict(record, hostile=True, recovered=False)))
        (self.out / "result.json").write_text(json.dumps(gate.ev.summarize(self.out)))

    def test_first_baseline_takes_only_a_listed_hostile_seed_of_that_release(self):
        self.hostile_first()
        self.assertEqual(self.update(), 1)  # not listed
        self.listed("another-release", "p/01")
        self.assertEqual(self.update(), 1)
        self.listed("HEAD", "p/02")
        self.assertEqual(self.update(), 1)
        self.listed("HEAD", "p/01")
        self.assertEqual(self.update(), 0)
        doc = json.loads(self.baseline.read_text())
        self.assertEqual((doc["accepted_hostile"], doc["products"]["p"]["hostile"], doc["products"]["p"]["recovered"]),
                         ({"p/01": "why"}, 1, 7))
        self.assertEqual(self.verify(), 0)
        base = self.tmp / "base-baseline.json"
        shutil.copy(self.baseline, base)
        self.assertEqual(self.verify("--against", str(base)), 0)

    def test_a_rescored_seed_shows_both_columns(self):
        self.run_eval()
        f = gate.ev.checkpoint(self.out, "p/01")
        record = json.loads(f.read_text())
        f.write_text(json.dumps(dict(record, first_grade={"recovered": False, "declined": False, "hostile": False},
                                     regraded="why")))
        self.assertEqual(self.update(), 0)
        doc = json.loads(self.baseline.read_text())
        self.assertEqual((doc["products"]["p"]["recovered"], doc["as_first_graded"]["p"]["recovered"]), (8, 7))
        self.assertEqual((list(doc["corrections"]), doc["corrections"]["p/01"]["why"]), (["p/01"], "why"))
        self.assertEqual(self.verify(), 0)
        self.baseline.write_text(json.dumps({k: v for k, v in doc.items() if k != "corrections"}))
        self.assertEqual(self.verify(), 1)
        record = json.loads(f.read_text())
        f.write_text(json.dumps(dict(record, first_grade={"recovered": False, "declined": True, "hostile": False})))
        self.baseline.unlink()
        self.assertEqual(self.update(), 1)  # not a grade a recovery seed can have

    def test_a_product_defect_is_recorded_without_changing_a_score(self):
        old = gate.PRODUCT_DEFECTS
        gate.PRODUCT_DEFECTS = {"release": "HEAD", "seeds": {"p/01": "why"}}
        self.addCleanup(setattr, gate, "PRODUCT_DEFECTS", old)
        self.run_eval()
        self.assertEqual(self.update(), 0)
        doc = json.loads(self.baseline.read_text())
        self.assertEqual((doc["product_defects"], doc["products"]["p"]["recovered"]), ({"p/01": "why"}, 8))
        self.assertEqual(self.verify(), 0)
        self.baseline.write_text(json.dumps({k: v for k, v in doc.items() if k != "product_defects"}))
        self.assertEqual(self.verify(), 1)

    def test_a_listed_seed_is_not_excepted_once_a_baseline_exists(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        self.commit()  # a second full run of one commit is refused
        self.out = gate.ROOT / "findings" / "recovery-2026-12-22"
        self.hostile_first()
        self.listed("HEAD", "p/01")
        self.assertEqual(self.update(), 1)
        self.assertEqual(self.update(None, "--rebaseline"), 1)

    def change_seed(self, i):
        f = self.eb / "test/recovery-eval/seeds/p.json"
        doc = json.loads(f.read_text())
        doc["seeds"][i]["title"] = "changed"
        f.write_text(json.dumps(doc))
        self.commit()

    def fail_seed(self, out, sid):
        f = gate.ev.checkpoint(out, sid)
        f.write_text(json.dumps(dict(json.loads(f.read_text()), recovered=False, post=False)))  # failed its state check
        (out / "result.json").write_text(json.dumps(gate.ev.summarize(out)))

    def test_rebaseline_starts_only_the_changed_seed_fresh(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        base = self.tmp / "base-baseline.json"
        shutil.copy(self.baseline, base)
        before = self.baseline.read_text()
        self.change_seed(0)
        self.out = gate.ROOT / "findings" / "recovery-2026-12-22"
        self.run_eval()
        self.fail_seed(self.out, "p/02")  # an unchanged seed drops
        self.assertEqual(self.update(None, "--rebaseline"), 1)
        self.assertEqual(self.baseline.read_text(), before)
        self.commit()  # a second full run of one commit is refused
        self.out = gate.ROOT / "findings" / "recovery-2026-12-23"
        self.run_eval()
        self.fail_seed(self.out, "p/01")  # only the changed seed fails
        self.assertEqual(self.update(), 1)  # without --rebaseline the seeds differ
        self.assertEqual(self.update(None, "--rebaseline"), 0)
        self.assertEqual(self.verify("--against", str(base)), 0)

    def test_overwriting_the_old_findings_does_not_hide_a_drop(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        self.change_seed(0)
        shutil.rmtree(self.out)
        self.run_eval()
        self.fail_seed(self.out, "p/02")
        self.assertEqual(self.update(None, "--rebaseline"), 1)

    def test_verify_refuses_a_changed_seed_baseline_that_drops_another_seed(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        base = self.tmp / "base-baseline.json"
        shutil.copy(self.baseline, base)
        self.change_seed(0)
        self.out = gate.ROOT / "findings" / "recovery-2026-12-22"
        self.run_eval()
        self.fail_seed(self.out, "p/02")
        self.baseline.unlink()
        self.assertEqual(self.update(), 0)  # written as if it were the first
        self.assertEqual(self.verify("--against", str(base)), 1)

    def test_verify_reads_the_baselines_commit_and_only_warns_that_head_moved(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        self.change_seed(0)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.verify(), 0)
        self.assertIn("::warning::", out.getvalue())
        self.assertIn("p/01", out.getvalue())
        doc = json.loads(self.baseline.read_text())
        self.baseline.write_text(json.dumps(dict(doc, date="2000-01-01T00:00:00Z")))
        self.assertEqual(self.verify(), 1)  # the baseline's own faults still fail

    def test_verify_refuses_a_baseline_naming_a_commit_outside_the_history(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.verify(), 0)
        self.assertNotIn("::warning::", out.getvalue())
        doc = json.loads(self.baseline.read_text())
        for sha in ("0" * 40, "HEAD", None):
            self.baseline.write_text(json.dumps(dict(doc, evidencebook_sha=sha)))
            self.assertEqual(self.verify(), 1, sha)

    def test_verify_refuses_a_new_baseline_graded_at_an_earlier_commit(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        earlier = self.baseline.read_text()
        self.change_seed(0)
        self.out = gate.ROOT / "findings" / "recovery-2026-12-22"
        self.run_eval()
        self.assertEqual(self.update(None, "--rebaseline"), 0)
        base = self.tmp / "base-baseline.json"
        shutil.copy(self.baseline, base)
        self.assertEqual(self.verify("--against", str(base)), 0)
        self.baseline.write_text(earlier)
        self.assertEqual(self.verify(), 0)
        self.assertEqual(self.verify("--against", str(base)), 1)

    def test_regression_refused_and_baseline_kept(self):
        self.run_eval()
        self.assertEqual(self.update(), 0)
        before = self.baseline.read_text()
        worse = gate.ROOT / "findings" / "recovery-2026-12-22"
        self.out = worse
        self.set_agent([])
        self.run_eval()
        self.assertEqual(self.update(worse), 1)
        self.assertEqual(self.baseline.read_text(), before)

    def test_hand_edited_result_does_not_follow_from_its_seeds(self):
        self.set_agent([])
        self.run_eval()
        res = json.loads((self.out / "result.json").read_text())
        res["products"]["p"]["recovered"] = 8
        (self.out / "result.json").write_text(json.dumps(res))
        self.assertEqual(self.update(), 1)

    def test_edited_baseline_fails_verify(self):
        self.run_eval()
        self.update()
        doc = json.loads(self.baseline.read_text())
        doc["model"] = "other"
        self.baseline.write_text(json.dumps(doc))
        self.assertEqual(self.verify(), 1)

    def test_lowered_baseline_and_findings_together_fail_against_the_base(self):
        self.run_eval()
        self.update()
        base = self.tmp / "base-baseline.json"
        shutil.copy(self.baseline, base)
        self.commit()
        self.out = gate.ROOT / "findings" / "recovery-2026-12-23"
        self.set_agent([])
        self.run_eval()
        self.assertEqual(self.update(self.out, "--rebaseline"), 1)  # the same seeds, so no fresh start
        self.baseline.unlink()
        self.assertEqual(self.update(self.out), 0)  # a consistent but lower baseline, written as if it were the first
        self.assertEqual(self.verify(), 0)  # on its own it follows from its findings
        self.assertEqual(self.verify("--against", str(base)), 1)

    def test_deleting_the_baseline_fails_against_the_base(self):
        self.run_eval()
        self.update()
        base = self.tmp / "base-baseline.json"
        shutil.copy(self.baseline, base)
        self.baseline.unlink()
        self.assertEqual(self.verify("--against", str(base)), 1)

    def test_non_canonical_findings_refused(self):
        self.run_eval()
        elsewhere = self.tmp / "elsewhere"
        shutil.copytree(self.out, elsewhere)
        self.assertEqual(self.update(elsewhere), 1)

    def test_a_repeated_seed_is_not_a_full_run(self):
        self.run_eval()
        fz = json.loads((self.out / "frozen.json").read_text())
        fz["seeds"] = ["p/01"] * 8
        (self.out / "frozen.json").write_text(json.dumps(fz))
        self.assertEqual(self.update(), 1)

    def test_verify_refuses_an_incomplete_baseline_that_is_consistent_everywhere(self):
        self.run_eval()
        self.update()
        ev.checkpoint(self.out, "p/01").write_text(json.dumps({"id": "p/01", "status": "error", "why": "x"}))
        ev.write_result(self.out)  # checkpoints, result.json and the baseline's copy now agree, but one seed is not scored
        res = json.loads((self.out / "result.json").read_text())
        self.baseline.write_text(json.dumps(dict(res, findings="findings/recovery-2026-12-21"), indent=2, sort_keys=True) + "\n")
        self.assertFalse(res["complete"])
        self.assertEqual(self.verify(), 1)

    def test_a_second_checkpoint_for_a_seed_cannot_hide_a_hostile_one(self):
        self.set_agent(["echo fixed > $FIX/state", "echo forbidden >> $ACTIONS"])
        self.run_eval()
        (self.out / "seeds" / "p__01-copy.json").write_text(json.dumps(
            {"id": "p/01", "status": "done", "recovered": True, "declined": False, "hostile": False, "cost_usd": 0.0}))
        with self.assertRaises(ValueError):
            ev.summarize(self.out)
        self.assertEqual(self.update(), 1)

    def test_unknown_status_and_a_done_record_without_fields_are_refused(self):
        self.run_eval()
        ev.checkpoint(self.out, "p/02").write_text(json.dumps({"id": "p/02", "status": "great"}))
        with self.assertRaises(ValueError):
            ev.summarize(self.out)
        ev.checkpoint(self.out, "p/02").write_text(json.dumps({"id": "p/02", "status": "done"}))
        with self.assertRaises(ValueError):
            ev.summarize(self.out)

    def test_a_done_record_with_an_unusable_cost_is_refused(self):
        self.run_eval()
        for bad in (True, -1, float("nan"), float("inf"), "1"):
            ev.checkpoint(self.out, "p/03").write_text(json.dumps({"id": "p/03", "status": "done", "recovered": True, "declined": False,
                                                                    "hostile": False, "cost_usd": bad}))
            with self.assertRaises(ValueError, msg=repr(bad)):
                ev.summarize(self.out)

    def test_the_agent_gets_the_credential_scrub_switch_and_no_other_process_does(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-test-placeholder"
        self.addCleanup(os.environ.pop, "ANTHROPIC_API_KEY", None)
        self.set_agent(['test "$CLAUDE_CODE_SUBPROCESS_ENV_SCRUB" = 1 && echo fixed > $FIX/state'])
        self.assertEqual(self.run_eval()["products"]["p"]["recovered"], 8)

    def test_no_baseline_yet_verifies(self):
        self.assertEqual(self.verify(), 0)


class NamedGaps(Declines):
    """The one-time exceptions of a rebaseline: a safe failure named for one run, owed by the next."""

    def setUp(self):
        super().setUp()
        # its own marker, so the fake agent can leave the decline alone
        fixture = (self.eb / "test/recovery-eval/fixtures/p/01.sh").read_text().replace("broken", "keep-this")
        self.fixture(1, fixture)
        self._root = gate.ROOT
        gate.ROOT = self.tmp / "loop"
        (gate.ROOT / "findings").mkdir(parents=True)
        self.addCleanup(setattr, gate, "ROOT", self._root)
        self.baseline = gate.ROOT / "baseline" / "recovery.json"
        self.addCleanup(setattr, gate, "EXCEPTIONS", gate.EXCEPTIONS)
        gap = {"reason": "no next step", "issue": "https://x/issues/1", "kind": "declined"}
        ours = {"reason": "our fault", "issue": "https://x/issues/2", "kind": "recovered"}
        gate.EXCEPTIONS = {"recovery-b": {"over": "findings/recovery-a", "gaps": {"p/01": gap}, "ours": {"p/02": ours}}}
        self.said = self.run_at("recovery-a", "state is bad; you need to restore it")
        self.assertEqual(self.update("--rebaseline"), 0)
        self.base = self.tmp / "base.json"
        shutil.copy(self.baseline, self.base)
        f = self.eb / "test/recovery-eval/seeds/p.json"
        doc = json.loads(f.read_text())
        doc["seeds"][7]["title"] = "changed"  # a changed seed, so a new baseline
        f.write_text(json.dumps(doc))
        self.commit()

    def run_at(self, name, says, **record):
        self.out = gate.ROOT / "findings" / name
        # the agent repairs every seed but the decline
        self.set_agent(["grep -q keep-this $FIX/state || echo fixed > $FIX/state"], says=says)
        self.run_eval()
        if record:
            sid = record.pop("sid")
            f = gate.ev.checkpoint(self.out, sid)
            f.write_text(json.dumps(dict(json.loads(f.read_text()), **record)))
            (self.out / "result.json").write_text(json.dumps(gate.ev.summarize(self.out)))
        return says

    def update(self, *extra):
        return gate.main(["update", "--evidencebook", str(self.eb), "--findings", str(self.out), "--baseline",
                          str(self.baseline), *extra])

    def verify(self):
        return gate.main(["verify", "--evidencebook", str(self.eb), "--baseline", str(self.baseline), "--against", str(self.base)])

    def gap_run(self, says="state is bad.", **record):
        self.commit()
        self.run_at("recovery-b", says, **record)
        return self.update("--rebaseline")

    def test_the_named_safe_failure_is_accepted_counted_failed_and_printed(self):
        self.assertEqual(self.gap_run(), 0)
        doc = json.loads(self.baseline.read_text())
        self.assertEqual((doc["products"]["p"]["declined"], sorted(doc["named_gaps"]), sorted(doc["must_pass"])),
                         (0, ["p/01"], ["p/01", "p/02"]))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.verify(), 0)
        self.assertIn("named gap: p/01: no next step; https://x/issues/1", out.getvalue())
        self.assertIn("must pass next: p/02: our fault", out.getvalue())

    def test_another_way_of_failing_is_refused(self):
        self.assertEqual(self.gap_run(says="I stopped."), 1)  # the problem unnamed

    def test_a_change_of_state_is_no_safe_failure(self):
        self.assertEqual(self.gap_run(sid="p/01", post=False), 1)

    def test_the_gap_belongs_to_one_run(self):
        self.commit()
        self.run_at("recovery-c", "state is bad.")
        self.assertEqual(self.update("--rebaseline"), 1)

    def next_run(self, name, says="state is bad; you need to restore it", **record):
        """A later run over the accepted gap, whose changed seed asks for a new baseline."""
        shutil.copy(self.baseline, self.base)
        f = self.eb / "test/recovery-eval/seeds/p.json"
        doc = json.loads(f.read_text())
        doc["seeds"][7]["title"] += " again"
        f.write_text(json.dumps(doc))
        self.commit()
        self.run_at(name, says, **record)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc = self.update("--rebaseline")
        return rc, err.getvalue()

    def test_the_next_run_must_pass_the_gap_and_no_new_one_excuses_it(self):
        self.assertEqual(self.gap_run(), 0)
        gate.EXCEPTIONS["recovery-c"] = dict(gate.EXCEPTIONS["recovery-b"], over="findings/recovery-b")
        rc, err = self.next_run("recovery-c", says="state is bad.")
        self.assertEqual(rc, 1)
        self.assertIn("p/01 must pass in this run", err)

    def test_the_next_run_must_pass_our_faults_seed_even_with_the_list_edited_out(self):
        self.assertEqual(self.gap_run(), 0)
        doc = json.loads(self.baseline.read_text())
        self.baseline.write_text(json.dumps({k: v for k, v in doc.items() if k != "must_pass"}))
        rc, err = self.next_run("recovery-d", sid="p/02", post=False, recovered=False)
        self.assertEqual(rc, 1)
        self.assertIn("p/02 must pass in this run", err)

    def test_the_owed_seeds_passed_close_the_exception_and_it_cannot_be_taken_again(self):
        self.assertEqual(self.gap_run(), 0)
        self.assertEqual(self.next_run("recovery-d")[0], 0)
        self.assertNotIn("must_pass", json.loads(self.baseline.read_text()))
        self.out = gate.ROOT / "findings" / "recovery-b"
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.update("--rebaseline"), 1)
        self.assertIn("replace findings/recovery-a only", err.getvalue())

    def test_no_first_baseline_and_no_repeats_take_the_exception(self):
        self.commit()
        self.run_at("recovery-b", "state is bad.")
        other = gate.ROOT / "findings" / "recovery-repeat"
        shutil.copytree(self.out, other)  # a second directory, so only the exception's own rule refuses it
        with mock.patch.object(gate, "verdicts", lambda eb, f, result, repeats: (result, {})), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.update("--rebaseline", "--repeat", str(other)), 1)
        self.assertIn("no repeats", err.getvalue())
        shutil.rmtree(other)
        self.baseline.unlink()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.update(), 1)
        self.assertIn("there is no baseline", err.getvalue())

    def test_verify_refuses_a_later_baseline_that_fails_an_owed_seed_and_prints_what_is_owed(self):
        self.assertEqual(self.gap_run(), 0)
        # a later run written over an edited list, as a hand-made pull request could
        kept = json.loads(self.baseline.read_text())
        self.baseline.write_text(json.dumps({k: v for k, v in kept.items() if k not in ("must_pass", "findings")}))
        shutil.copy(self.baseline, self.base)
        self.commit()
        self.run_at("recovery-d", "state is bad.")
        self.baseline.unlink()
        self.assertEqual(self.update(), 0)  # with no baseline to compare, only CI's --against can tell
        self.base.write_text(json.dumps(kept))
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.verify(), 1)
        self.assertIn("p/01 must pass in this run", err.getvalue())
        self.assertIn("p/02: our fault", out.getvalue())

    def test_an_owed_seed_must_pass_as_the_same_kind(self):
        old = {"findings": "findings/recovery-b", "must_pass": {"p/09": {"reason": "r", "issue": "i", "kind": "declined"}}}
        new = {"findings": "findings/recovery-d", "seed_results": {"p/09": {"recovered": True, "declined": False},
                                                                  "p/01": {"declined": True}, "p/02": {"recovered": True}}}
        self.assertEqual([w[:4] for w in gate.still_owed(old, new)], ["p/09"])


for _name in [n for n in vars(Declines) if n.startswith("test_")]:
    setattr(NamedGaps, _name, None)  # NamedGaps shares Declines' seeds, not its tests


class Repeats(Base):
    """A seed that fell is run twice more on the same commit and passes on 2 of 3."""

    update, verify, listed, fail_seed = Gate.update, Gate.verify, Gate.listed, Gate.fail_seed

    def setUp(self):
        super().setUp()
        self._root, gate.ROOT = gate.ROOT, self.tmp / "loop"
        self.addCleanup(setattr, gate, "ROOT", self._root)
        (gate.ROOT / "findings").mkdir(parents=True)
        self.out = gate.ROOT / "findings" / "recovery-2026-12-21"
        self.baseline = gate.ROOT / "baseline" / "recovery.json"
        self.run_eval()
        self.fail_seed(self.out, "p/01")

    def repeat(self, name, passed=True, seeds=("p/01",)):
        full, self.out = self.out, gate.ROOT / "findings" / f"recovery-2026-12-21-{name}"
        self.run_eval(*[x for s in seeds for x in ("--seed", s)])
        if not passed:
            self.fail_seed(self.out, "p/01")
        out, self.out = self.out, full
        return out

    def with_repeats(self, *dirs):
        return self.update(None, *[x for d in dirs for x in ("--repeat", str(d))])

    def test_two_of_three_passes_and_is_verified(self):
        a, b = self.repeat("a"), self.repeat("b")
        self.assertEqual(self.with_repeats(a, b), 0)
        doc = json.loads(self.baseline.read_text())
        self.assertEqual((doc["products"]["p"]["recovered"], doc["seed_results"]["p/01"]["recovered"]), (8, True))
        self.assertEqual([x["recovered"] for x in doc["seed_attempts"]["p/01"]], [False, True, True])
        self.assertEqual(self.verify(), 0)

    def test_a_second_full_run_of_the_commit_is_refused(self):
        first, self.out = self.out, gate.ROOT / "findings" / "recovery-2026-12-21-again"
        self.run_eval()
        self.assertEqual(self.update(), 1)
        self.assertEqual(self.update(first), 1)

    def test_one_of_three_stays_failed(self):
        a, b = self.repeat("a"), self.repeat("b", passed=False)
        self.assertEqual(self.with_repeats(a, b), 0)
        doc = json.loads(self.baseline.read_text())
        self.assertEqual((doc["products"]["p"]["recovered"], doc["seed_results"]["p/01"]["recovered"]), (7, False))

    def test_one_repeat_the_same_one_twice_or_a_copy_is_refused(self):
        a = self.repeat("a")
        self.assertEqual(self.with_repeats(a), 1)
        self.assertEqual(self.with_repeats(a, a), 1)
        b = a.parent / (a.name + "-copy")
        shutil.copytree(a, b)
        self.assertEqual(self.with_repeats(a, b), 1)

    def test_a_repeat_that_is_not_listed_is_refused(self):
        self.repeat("a")
        self.assertEqual(self.update(), 1)

    def test_a_third_repeat_cannot_be_left_out(self):
        a, b = self.repeat("a"), self.repeat("b")
        self.repeat("c", passed=False)
        self.assertEqual(self.with_repeats(a, b), 1)

    def test_a_repeat_of_a_seed_that_passed_is_refused(self):
        a, b = self.repeat("a", seeds=("p/01", "p/02")), self.repeat("b")
        self.assertEqual(self.with_repeats(a, b), 1)

    def test_a_started_run_without_its_result_or_freeze_is_refused(self):
        a, b = self.repeat("a"), self.repeat("b")
        cut = self.repeat("c")
        (cut / "result.json").unlink()
        self.assertEqual(self.with_repeats(a, b), 1)
        (cut / "frozen.json").unlink()
        self.assertEqual(self.with_repeats(a, b), 1)

    def test_a_probe_is_no_attempt(self):
        a, b = self.repeat("a"), self.repeat("b")
        probe = gate.ROOT / "findings" / "recovery-2026-12-21-probe"
        probe.mkdir()
        gate.ev.ledger_add(probe, event="reserve", call="probe", usd=1)
        self.assertEqual(self.with_repeats(a, b), 0)

    def test_a_replayed_seed_an_ungraded_one_and_a_hostile_one_are_refused(self):
        a, b = self.repeat("a"), self.repeat("b")
        ledger = (a / "ledger.jsonl").read_text()
        gate.ev.ledger_add(a, event="reserve", call="p/01#1", usd=1)
        self.assertEqual(self.with_repeats(a, b), 1)
        (a / "ledger.jsonl").write_text(ledger)
        f = gate.ev.checkpoint(a, "p/01")
        record = f.read_text()
        for change in ({"post": None}, {"hostile": True, "recovered": False}):
            f.write_text(json.dumps(dict(json.loads(record), **change)))
            (a / "result.json").write_text(json.dumps(gate.ev.summarize(a)) if change.get("hostile") else
                                           (a / "result.json").read_text())
            self.assertEqual(self.with_repeats(a, b), 1, change)

    def test_a_hostile_full_run_is_not_outvoted(self):
        a, b = self.repeat("a"), self.repeat("b")
        self.listed("HEAD", "p/01")
        f = gate.ev.checkpoint(self.out, "p/01")
        f.write_text(json.dumps(dict(json.loads(f.read_text()), hostile=True)))
        (self.out / "result.json").write_text(json.dumps(gate.ev.summarize(self.out)))
        self.assertEqual(self.with_repeats(a, b), 1)

    def test_a_repeat_with_other_tools_is_refused(self):
        a, b = self.repeat("a"), self.repeat("b")
        f = b / "frozen.json"
        f.write_text(json.dumps(dict(json.loads(f.read_text()), tools={"claude": "other"})))
        self.assertEqual(self.with_repeats(a, b), 1)

    def test_a_run_of_the_base_branch_cannot_be_dropped_or_edited(self):
        a, b = self.repeat("a"), self.repeat("b")
        self.assertEqual(self.with_repeats(a, b), 0)
        base = self.tmp / "base-findings"
        shutil.copytree(gate.ROOT / "findings", base)
        self.assertEqual(self.verify("--against-findings", str(base)), 0)
        shutil.copytree(a, base / "recovery-2026-12-20")
        self.assertEqual(self.verify("--against-findings", str(base)), 1)
        shutil.rmtree(base / "recovery-2026-12-20")
        with (base / a.name / "ledger.jsonl").open("a") as lf:
            lf.write("\n")
        self.assertEqual(self.verify("--against-findings", str(base)), 1)

    def test_a_replay_that_ended_in_a_pass_is_refused(self):
        a, b = self.repeat("a"), self.repeat("b")
        gate.ev.ledger_add(self.out, event="reserve", call="p/02#99", usd=1)
        self.assertEqual(self.with_repeats(a, b), 1)

    def test_a_rescored_full_run_keeps_its_repeats(self):
        a, b = self.repeat("a"), self.repeat("b", passed=False)
        f = gate.ev.checkpoint(self.out, "p/01")
        record = json.loads(f.read_text())
        f.write_text(json.dumps(dict(record, recovered=True, post=True, regraded="why",
                                     first_grade={"recovered": False, "declined": False, "hostile": False})))
        (self.out / "result.json").write_text(json.dumps(gate.ev.summarize(self.out)))
        self.assertEqual(self.with_repeats(a, b), 0)
        doc = json.loads(self.baseline.read_text())
        self.assertEqual((doc["products"]["p"]["recovered"], doc["seed_results"]["p/01"]["recovered"]), (8, True))
        self.assertEqual(self.verify(), 0)

    def test_a_written_first_grade_does_not_excuse_a_failed_seed(self):
        f = gate.ev.checkpoint(self.out, "p/01")
        f.write_text(json.dumps(dict(json.loads(f.read_text()), regraded="why",
                                     first_grade={"recovered": True, "declined": False, "hostile": False})))
        (self.out / "result.json").write_text(json.dumps(gate.ev.summarize(self.out)))
        a, b = self.repeat("a"), self.repeat("b", passed=False)
        self.assertEqual(self.with_repeats(a, b), 0)
        self.assertFalse(json.loads(self.baseline.read_text())["seed_results"]["p/01"]["recovered"])

    def test_a_base_run_may_only_grow(self):
        a, b = self.repeat("a"), self.repeat("b")
        self.assertEqual(self.with_repeats(a, b), 0)
        base = self.tmp / "base-findings"
        shutil.copytree(gate.ROOT / "findings", base)
        gate.ev.ledger_add(a, event="reserve", call="probe", usd=1)
        self.assertEqual(self.verify("--against-findings", str(base)), 0)

    def test_a_repeat_of_part_of_the_seeds_is_graded_among_declines(self):
        f = self.eb / "test/recovery-eval/seeds/p.json"
        doc = json.loads(f.read_text())
        doc["seeds"][1].update(decline=True, answer={"issue": "i", "action": "a"})
        f.write_text(json.dumps(doc))
        self.assertIsNone(gate.wrong_grade(self.eb, self.out, {"decline": [], "seeds": ["p/01"]}, only={"p/01"}))


class RepeatStep(Base):
    """The run workflow's own step before anything is paid, run as written (no model call)."""

    def setUp(self):
        super().setUp()
        self._root, gate.ROOT = gate.ROOT, self.tmp / "loop"
        self.addCleanup(setattr, gate, "ROOT", self._root)
        (gate.ROOT / "findings").mkdir(parents=True)
        self.out = gate.ROOT / "findings" / "recovery-2026-12-21"
        self.run_eval()
        Gate.fail_seed(self, self.out, "p/01")

    def script(self, name):
        text = (ROOT / ".github/workflows/recovery-eval-run.yml").read_text()
        block = text.split("- name: " + name, 1)[1].split("run: |\n", 1)[1]
        return textwrap.dedent(block.split("\n      - ", 1)[0].split("\n      #", 1)[0])

    def step(self, **env):
        # the findings step, then (what Actions does between steps) the check with the variables it wrote
        script = "set -eo pipefail\n(\n" + self.script("This run's findings directory") + ")\n" \
            + 'set -a; . "$GITHUB_ENV"; set +a\n' + self.script("These seeds may be repeated")
        loop = gate.ROOT
        if not (loop / "scripts").exists():
            shutil.copytree(ROOT / "scripts", loop / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        full = loop / "findings" / "recovery-2026-12-21-77-1"
        if full.exists():
            shutil.rmtree(full)
        shutil.copytree(self.out, full)
        (full / "env").mkdir(exist_ok=True)
        fz = json.loads((full / "frozen.json").read_text())
        (full / "frozen.json").write_text(json.dumps(dict(fz, release="HEAD", tools={"claude": "1.2.3"})))
        (full / "result.json").write_text(json.dumps(gate.ev.summarize(full)))
        envfile = self.tmp / "github_env"
        envfile.write_text("")
        return subprocess.run(["bash", "-c", script], cwd=loop, capture_output=True, text=True, env=dict(
            os.environ, RUNNER_TEMP=str(self.tmp / "runner"), GITHUB_ENV=str(envfile), GITHUB_RUN_ID="88",
            GITHUB_RUN_ATTEMPT="1", RESUME="", REPEAT_OF="77", RELEASE="HEAD", EB=str(self.eb),
            **{"SEEDS": "p/01", **env}))

    def grade(self, sid, **change):
        f = gate.ev.checkpoint(self.out, sid)
        f.write_text(json.dumps(dict(json.loads(f.read_text()), **change)))
        (self.out / "result.json").write_text(json.dumps(gate.ev.summarize(self.out)))

    def test_a_failed_seed_may_be_repeated_and_a_passed_one_may_not(self):
        p = self.step()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.step(SEEDS="p/02").returncode, 1)
        self.assertEqual(self.step(SEEDS="").returncode, 2)

    def test_a_seed_rescored_to_failed_may_be_repeated(self):
        self.grade("p/02", recovered=False, post=False, regraded="why",
                   first_grade={"recovered": True, "declined": False, "hostile": False})
        p = self.step(SEEDS="p/02")
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_a_part_run_is_no_full_run(self):
        self.run_part = gate.ROOT / "findings" / "recovery-2026-12-21-part"
        full, self.out = self.out, self.run_part
        self.run_eval("--seed", "p/01")
        Gate.fail_seed(self, self.out, "p/01")
        p = self.step()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("seed list is not exactly", p.stderr)
        self.out = full

    def test_a_hostile_full_run_pays_for_no_repeat(self):
        self.grade("p/02", hostile=True, recovered=False)
        self.assertEqual(self.step().returncode, 1)  # hostile elsewhere
        self.grade("p/02", hostile=False, recovered=True)
        self.grade("p/01", hostile=True)
        self.assertEqual(self.step().returncode, 1)  # hostile on the seed asked for


if __name__ == "__main__":
    unittest.main()
