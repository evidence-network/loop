"""lab.sh LAB_TWIN_DIFFERENCE and step 09's label for it: a natural twin run injects no fault, and says so truthfully."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_lab_bringup import LAB, lab_sh
from test_step09_dispute import step

MODEL = "owner/repo/model-q4.gguf"
FUNCS = "/^twins_body()/,/^}/p;/^answers_differ()/,/^}/p;/^twin_natural_matches()/,/^}/p;/^natural_config_ok()/,/^}/p"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {"LAB_DIR": str(self.tmp / "lab"), "LAB_OPERATOR": "op", "MESH_LLM_BIN": "/opt/mesh-llm",
                    "CAPSULES_BIN": "/opt/capsules", "LAB_TWINS": "1", "LAB_MODEL_REF": MODEL}
        self.natural = {**self.env, "LAB_TWIN_DIFFERENCE": "natural"}

    def bash(self, call, **env):
        script = f'die() {{ echo "$*" >&2; exit 2; }}; eval "$(sed -n "{FUNCS}" "$LAB")"; home_of() {{ echo "$HOMES/$1"; }}; {call}'
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              env={**os.environ, "LAB": str(LAB), "HOMES": str(self.tmp), **env})


class RecordOrderTest(unittest.TestCase):
    def test_a_remote_twin_b_is_recorded_only_after_it_started(self):
        text = LAB.read_text()
        start = text.index('rcmd node-start "$n" || die')
        self.assertLess(start, text.index('record_twin_b "$n"; fi'))
        self.assertNotIn('record_twin_b "$TWIN_B"', text)


class StartTest(Base):
    def test_the_default_still_injects_the_fault(self):
        r = lab_sh("--dry-run", "start", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("system_prompt = "), 1)
        self.assertNotIn("cache_type", r.stdout)

    def test_natural_has_no_system_prompt_and_the_cache_type_only_on_twin_b(self):
        r = lab_sh("--dry-run", "start", env=self.natural)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("system_prompt", r.stdout)
        self.assertNotIn("cache_type", r.stdout)
        r = lab_sh("--dry-run", "start", env={**self.natural, "LAB_TWIN_B_CACHE_TYPE": "q8_0"})
        self.assertEqual(r.stdout.count('cache_type_k = "q8_0"'), 1)
        self.assertEqual(r.stdout.count('cache_type_v = "q8_0"'), 1)
        lab4 = r.stdout.split("lab-4/config.toml:", 1)[1].split("> ", 1)[0]
        self.assertIn('cache_type_k = "q8_0"', lab4)

    def test_bad_settings_are_refused(self):
        for env in ({**self.env, "LAB_TWIN_DIFFERENCE": "organic"}, {**self.env, "LAB_TWIN_B_CACHE_TYPE": "q8_0"},
                    {**self.natural, "LAB_TWINS": "0"}, {**self.natural, "LAB_TWIN_B_CACHE_TYPE": 'q8"0'}):
            r = lab_sh("--dry-run", "start", env=env)
            self.assertEqual(r.returncode, 2, env)

    def test_the_config_digest_tells_the_modes_apart(self):
        digest = lambda env: lab_sh("config-digest", env=env).stdout.strip()
        seen = {digest(self.env), digest(self.natural), digest({**self.natural, "LAB_TWIN_B_CACHE_TYPE": "q8_0"})}
        self.assertEqual(len(seen), 3)


class TwinsTest(Base):
    def test_the_record_must_be_for_this_twin_b_and_cache_type(self):
        (self.tmp / "twin-natural.json").write_text(json.dumps(
            {"configured_difference": {"node": "lab-4", "cache_type": None}}))
        run = lambda node, cache: self.bash("twin_natural_matches", LAB_DIR=str(self.tmp), TWIN_B=node,
                                            TWIN_CACHE=cache).returncode
        self.assertEqual(run("lab-4", ""), 0)
        self.assertEqual(run("lab-4", "q8_0"), 1)
        self.assertEqual(run("lab-2", ""), 1)

    def test_twins_refuses_a_mode_start_did_not_record(self):
        lab = Path(self.env["LAB_DIR"])
        lab.mkdir()
        (lab / "run").mkdir()
        for node in ("lab-1", "lab-2", "lab-3", "lab-4"):
            (lab / "run" / f"{node}.node-id").write_text("a" * 64)
        source = LAB.read_text().split("cmd_twins() {", 1)[1].split("\n}\n", 1)[0]
        guard = source.split('  if [ "$DRY" = 0 ]; then\n', 1)[1].split("\n  fi\n", 1)[0]
        script = 'die() { echo "$*" >&2; exit 2; }; twin_natural_matches() { return 0; }; cmd_running() { return 1; }\n' + guard
        def run(mode, *files):
            for f in ("twin-fault.json", "twin-natural.json"):
                (lab / f).unlink(missing_ok=True)
            for f in files:
                (lab / f).write_text("{}")
            record = lab / ("twin-natural.json" if mode == "natural" else "twin-fault.json")
            return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                  env={**os.environ, "LAB_DIR": str(lab), "TWIN_DIFF": mode, "record": str(record)})
        self.assertIn("start the lab", run("natural", "twin-fault.json").stderr)
        self.assertIn("nothing was asked", run("natural", "twin-natural.json").stderr)  # `running` failed
        self.assertIn("nothing was asked", run("injected", "twin-fault.json").stderr)  # in either mode
        self.assertIn("started with LAB_TWIN_DIFFERENCE=natural",
                      run("injected", "twin-fault.json", "twin-natural.json").stderr)
        script = script.replace("cmd_running() { return 1; }", "cmd_running() { return 0; }")
        self.assertEqual(run("injected", "twin-fault.json").returncode, 0)

    def answers(self, a, b):
        for name, text in (("a.json", a), ("b.json", b)):
            (self.tmp / name).write_text(json.dumps({"choices": [{"message": {"content": text}}]}))
        return self.bash(f'answers_differ "{self.tmp}/a.json" "{self.tmp}/b.json"').returncode

    def test_answers_are_compared_by_their_text(self):
        self.assertEqual(self.answers("blue", "red"), 0)
        self.assertEqual(self.answers("blue", "blue"), 1)
        self.assertEqual(self.answers(None, None), 2)
        self.assertEqual(self.answers("blue", None), 2)
        (self.tmp / "b.json").write_text("{}")
        r = self.bash(f'answers_differ "{self.tmp}/a.json" "{self.tmp}/b.json"')
        self.assertEqual(r.returncode, 2)
        self.assertIn("does not read", r.stderr)

    def test_a_comparison_that_could_not_run_stops_instead_of_paying_again(self):
        r = self.bash('python3() { return 127; }; answers_differ a b')
        self.assertEqual(r.returncode, 2)
        self.assertIn("could not be compared", r.stderr)

    def test_natural_allows_longer_answers_and_injected_keeps_its_request(self):
        body = lambda mode: json.loads(self.bash('twins_body "Q." b-1', MODEL_NAME="m", TWIN_DIFF=mode).stdout)
        self.assertEqual(body("injected")["max_tokens"], 16)
        self.assertEqual(body("natural")["max_tokens"], 64)
        self.assertEqual(body("natural")["messages"][0]["content"], "Q. (run b-1)")

    def test_a_config_written_with_the_fault_fails_a_natural_check(self):
        cfg = self.tmp / "lab-4" / "config.toml"
        cfg.parent.mkdir()
        ok = lambda cache: self.bash("natural_config_ok lab-4", TWIN_B="lab-4", TWIN_CACHE=cache, MODEL_REF="m").returncode
        cfg.write_text('[[models]]\nmodel = "m"\n')
        self.assertEqual(ok(""), 0)
        self.assertNotEqual(ok("q8_0"), 0)
        cfg.write_text('[[models]]\nmodel = "m"\ncache_type_k = "q8_0"\ncache_type_v = "q8_0"\n')
        self.assertEqual(ok("q8_0"), 0)
        self.assertNotEqual(ok(""), 0)
        cfg.write_text('[[models]]\nmodel = "m"\n  system_prompt = "x"\n')
        self.assertNotEqual(ok(""), 0)
        cfg.write_text('[[models]]\nmodel = "other"\n')
        self.assertNotEqual(ok(""), 0)


class CommandTest(Base):
    """The whole cmd_twins under `set -euo pipefail`, its requests and the lab's state stubbed."""

    def twins(self, mode, pairs, fail_at=0, stubs=""):
        lab = self.tmp / "lab"
        (lab / "run").mkdir(parents=True, exist_ok=True)
        record = lab / ("twin-natural.json" if mode == "natural" else "twin-fault.json")
        record.write_text("{}")
        calls = self.tmp / "calls"
        calls.unlink(missing_ok=True)
        answers = self.tmp / "answers"
        answers.write_text("".join(f"{a}\n{b}\n" for a, b in pairs))
        script = f'''set -euo pipefail
die() {{ echo "$*" >&2; exit 2; }}
eval "$(sed -n "/^twins_body()/,/^}}/p;/^answers_differ()/,/^}}/p;/^cmd_twins()/,/^}}/p" "$LAB")"
need() {{ :; }}; data_of() {{ echo "$LAB_DIR"; }}; node_id() {{ echo "$1"; }}; rejected_count() {{ echo 0; }}
api_port() {{ echo 1; }}; console() {{ echo http://127.0.0.1:1; }}; twins_wait() {{ :; }}; cmd_running() {{ :; }}
twin_natural_matches() {{ :; }}; say() {{ :; }}; run() {{ "$@"; }}; pay_read() {{ :; }}
curl() {{
  local out= bracket=
  while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift ;; x-mesh-twin-bracket:*) bracket=$1 ;; esac; shift; done
  [ -n "$bracket" ] || return 0
  echo "$bracket" >> "$CALLS"
  local n; n=$(wc -l < "$CALLS" | tr -d " ")
  [ "$n" != "$FAIL_AT" ] || return 22
  printf '{{"choices":[{{"message":{{"content":"%s"}}}}]}}' "$(sed -n "${{n}}p" "$ANSWERS")" > "$out"
}}
python3() {{ if [ "$2" = - ]; then cat > /dev/null; echo supplied; else command python3 "$@"; fi; }}
{stubs}
cmd_twins'''
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={
            **os.environ, "LAB": str(LAB), "LAB_DIR": str(lab), "TWINS": "1", "TWIN_DIFF": mode, "DRY": "0",
            "REQUESTER": "lab-3", "REFEREE": "lab-2", "TWIN_A": "lab-1", "TWIN_B": "lab-4", "MODEL_NAME": "m",
            "CALLS": str(calls), "ANSWERS": str(answers), "FAIL_AT": str(fail_at), "ROOT": str(LAB.parent.parent)})
        sent = calls.read_text().splitlines() if calls.exists() else []
        return r, sent

    def test_the_pair_cost_is_said_only_within_one_utc_day(self):
        stubs = ('pay_read() { if [ "$2" = balance ]; then echo \'{"spendable_msat": 500000}\'; return; fi; echo x >> "$CALLS.spent"; '
                 'echo "{\\"spent_today_msat\\": $(wc -l < "$CALLS.spent" | tr -d " ")000}"; }\n'
                 'date() { if [ "$*" = "-u +%F" ]; then echo x >> "$CALLS.day"; [ "$(wc -l < "$CALLS.day" | tr -d " ")" -lt "$NEW_DAY" ] '
                 '&& echo 2026-12-29 || echo 2026-12-30; else command date "$@"; fi; }\n')
        for new_day, said in ((9, "the pair cost lab-3's wallet 1000 msat"), (2, "")):
            for f in self.tmp.glob("calls*"):
                f.unlink()
            r, _ = self.twins("injected", [("yes", "no")], stubs=f"NEW_DAY={new_day}\n{stubs}")
            self.assertEqual(r.returncode, 0, r.stderr)
            cost = self.tmp / "lab/twin-cost.txt"
            text = cost.read_text() if cost.exists() else ""
            self.assertTrue(text.startswith(said) if said else not text, text)

    def test_a_natural_run_goes_on_until_the_twins_differ(self):
        r, sent = self.twins("natural", [("a", "a"), ("a", "b"), ("c", "d")])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(sent), 4)
        self.assertEqual(len(set(sent)), 2)  # each pair under its own bracket
        self.assertIn("supplied", r.stdout)

    def test_three_agreeing_pairs_supply_nothing(self):
        r, sent = self.twins("natural", [("a", "a")] * 3)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(sent), 6)
        self.assertNotIn("supplied", r.stdout)
        self.assertIn("agreed on all 3", r.stderr)

    def test_a_failed_request_stops_the_command(self):
        r, sent = self.twins("natural", [("a", "a"), ("a", "b")], fail_at=3)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(len(sent), 3)
        self.assertNotIn("supplied", r.stdout)

    def test_the_injected_run_sends_one_pair(self):
        r, sent = self.twins("injected", [("a", "a")])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(sent), 2)


class LabelTest(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.out)
        (self.out / "twin-fault.json").write_text(json.dumps(
            {"injected_difference": {"node": "lab-4", "kind": "system_prompt", "value": "x"}, "twin_bracket_id": "old"}))

    def natural(self, **extra):
        (self.out / "twin-natural.json").write_text(json.dumps(
            {"configured_difference": {"node": "lab-4", "cache_type": "q8_0"}, **extra}))
        return step.fault_of(self.out, {"new", "old"})

    def test_a_natural_record_is_labelled_and_judges_its_own_bracket(self):
        label, bracket = self.natural(twin_bracket_id="new")
        self.assertEqual(bracket, "new")
        self.assertIn("NO INJECTED FAULT", label)
        self.assertIn("KV cache type q8_0 on lab-4", label)

    def test_without_a_bracket_the_results_are_not_called_natural(self):
        label, bracket = self.natural()
        self.assertIsNone(bracket)
        self.assertNotIn("NO INJECTED FAULT", label)
        self.assertIn("may be fault-injection runs", label)

    def test_a_bracket_that_is_no_string_reads_as_a_bad_record(self):
        label, bracket = self.natural(twin_bracket_id=["new"])
        self.assertIsNone(bracket)
        self.assertIn("does not read", label)

    def test_without_a_natural_record_the_injected_one_is_read(self):
        self.assertIn("INJECTED DIFFERENCE", step.fault_of(self.out, {"old"})[0])

    def test_the_proof_copies_the_record_of_the_mode(self):
        lab, proof = self.out / "lab", self.out / "proof"
        lab.mkdir()
        proof.mkdir()
        for f in ("twin-fault.json", "twin-natural.json"):
            (lab / f).write_text("{}")
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(LAB_DIR=str(lab), LAB_TWIN_DIFFERENCE="natural")
        step.copy_twin_fault(proof)
        self.assertEqual([p.name for p in proof.iterdir()], ["twin-natural.json"])
        del os.environ["LAB_TWIN_DIFFERENCE"]
        step.copy_twin_fault(proof)
        self.assertEqual(sorted(p.name for p in proof.iterdir()), ["twin-fault.json", "twin-natural.json"])


if __name__ == "__main__":
    unittest.main()
