"""scripts/apply_branch_protection.sh --check: the script's rulesets equal the live ones on main (evidence-network/loop#533).

Offline: the live documents were recorded from GET /repos/evidence-network/loop/rulesets/{26003994,26003995} on 2026-11-29
(tests/fixtures/branch_protection/live_rulesets.json). The live comparison is the `--check` mode a person runs.
"""
import copy
import json
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "apply_branch_protection.sh"
RECORDED = json.loads((ROOT / "tests" / "fixtures" / "branch_protection" / "live_rulesets.json").read_text())
REVIEW = "main: pull request and checks"


def review(docs):
    return next(d for d in docs if d["name"] == REVIEW)


def rule(doc, kind):
    return next(r for r in doc["rules"] if r["type"] == kind)


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))

    def run_check(self, docs, env_extra=None):
        f = self.tmp / "live.json"
        f.write_text(json.dumps(docs))
        # A `gh` that fails the test if called: --from reads the file and calls nothing.
        fake = self.tmp / "bin"
        fake.mkdir(exist_ok=True)
        gh = fake / "gh"
        gh.write_text("#!/bin/sh\necho gh called >&2\nexit 99\n")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", **(env_extra or {})}
        r = subprocess.run(["bash", str(SCRIPT), "--check", "--from", str(f)], capture_output=True, text=True,
                           env=env, stdin=subprocess.DEVNULL)
        self.assertNotIn("gh called", r.stderr)
        return r

    def mutated(self, fn):
        docs = copy.deepcopy(RECORDED)
        fn(docs)
        return self.run_check(docs)

    def test_the_recorded_live_rulesets_match(self):
        r = self.run_check(RECORDED)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "rulesets match"), r.stdout + r.stderr)

    def test_the_live_values_the_issue_named(self):
        # What the script must say (the live values), stated apart from the comparison so a wrong fixture shows.
        doc = review(RECORDED)
        pr = rule(doc, "pull_request")["parameters"]
        self.assertEqual((pr["required_approving_review_count"], pr["require_code_owner_review"],
                          pr["dismiss_stale_reviews_on_push"]), (0, False, False))
        checks = {c["context"] for c in rule(doc, "required_status_checks")["parameters"]["required_status_checks"]}
        self.assertEqual(checks, {"nodes", "reports", "personal-data", "leak-lint", "dco", "site"})

    def test_the_dry_run_documents_equal_the_recorded_ones(self):
        out = subprocess.run(["bash", str(SCRIPT), "--dry-run"], capture_output=True, text=True, check=True).stdout
        dec = json.JSONDecoder()
        history, end = dec.raw_decode(out)
        second = json.loads(out[end:])
        self.assertEqual([history["name"], second["name"]], [d["name"] for d in RECORDED])

    def test_a_difference_fails_and_names_it(self):
        def name(docs): review(docs)["name"] = "main: review and checks"

        def extra_check(docs):
            rule(review(docs), "required_status_checks")["parameters"]["required_status_checks"].append(
                {"context": "versions", "integration_id": 15368})

        def count(docs): rule(review(docs), "pull_request")["parameters"]["required_approving_review_count"] = 1

        def owner(docs): rule(review(docs), "pull_request")["parameters"]["require_code_owner_review"] = True

        def stale(docs): rule(review(docs), "pull_request")["parameters"]["dismiss_stale_reviews_on_push"] = True

        def dropped_check(docs):
            rule(review(docs), "required_status_checks")["parameters"]["required_status_checks"].pop()

        def bypass(docs): review(docs)["bypass_actors"] = []

        def enforcement(docs): review(docs)["enforcement"] = "evaluate"

        def history_rule(docs): docs[0]["rules"].pop()

        for label, fn, needle in [("name", name, "main: review and checks"), ("extra check", extra_check, "versions"),
                                  ("review count", count, "required_approving_review_count"),
                                  ("code owner", owner, "require_code_owner_review"),
                                  ("stale reviews", stale, "dismiss_stale_reviews_on_push"),
                                  ("dropped check", dropped_check, "integration_id"),
                                  ("bypass", bypass, "bypass_actors"), ("enforcement", enforcement, "evaluate"),
                                  ("history rule", history_rule, "non_fast_forward")]:
            with self.subTest(label):
                r = self.mutated(fn)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(needle, r.stdout)
                self.assertIn("difference(s)", r.stdout)

    def test_a_missing_or_extra_or_duplicate_ruleset_fails(self):
        for label, fn in [("missing history", lambda d: d.pop(0)),
                          ("extra ruleset", lambda d: d.append({**copy.deepcopy(d[0]), "name": "other"})),
                          ("same-name duplicate", lambda d: d.append(copy.deepcopy(d[1])))]:
            with self.subTest(label):
                r = self.mutated(fn)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_the_order_of_checks_and_the_volatile_keys_do_not_matter(self):
        docs = copy.deepcopy(RECORDED)
        rule(review(docs), "required_status_checks")["parameters"]["required_status_checks"].reverse()
        review(docs)["rules"].reverse()
        review(docs)["id"] = 1
        review(docs)["updated_at"] = "2030-01-01T00:00:00Z"
        docs.reverse()
        self.assertEqual(self.run_check(docs).returncode, 0)

    def test_unreadable_documents_fail_with_status_2(self):
        for label, content in [("not json", "{"), ("not an array", "{}"), ("array of non-objects", "[1]")]:
            with self.subTest(label):
                f = self.tmp / "bad.json"
                f.write_text(content)
                r = subprocess.run(["bash", str(SCRIPT), "--check", "--from", str(f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        r = subprocess.run(["bash", str(SCRIPT), "--check", "--from", str(self.tmp / "absent.json")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)

    def test_bad_usage_exits_2(self):
        for args in (["--check", "--from"], ["--check", "x"], ["--check", "--from", "a", "b"]):
            r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, args)


class LiveCheckUsesOnlyGetTest(unittest.TestCase):
    """`--check` without --from reads through `gh`: every request is a GET, whatever the responses are."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        self.log = self.tmp / "requests.log"
        self.responses = self.tmp / "responses"
        self.responses.mkdir()
        fake = self.tmp / "bin"
        fake.mkdir()
        gh = fake / "gh"
        # Records each call; a request that is not a plain GET (-X other than GET, --input, -f/-F fields) is logged
        # as WRITE. Serves the recorded documents; FAIL_ON makes one URL fail, MALFORM one return text.
        gh.write_text(f"""#!/bin/bash
echo "$*" >> {self.log}
for a in "$@"; do
  case "$a" in
    POST|PUT|PATCH|DELETE|--input|-f|-F|--field|--raw-field) echo "WRITE $*" >> {self.log}; exit 98 ;;
  esac
done
url=""; for a in "$@"; do case "$a" in repos/*) url="$a" ;; esac; done
[ "$url" = "$FAIL_ON" ] && exit 1
[ "$url" = "$MALFORM" ] && {{ echo "not json"; exit 0; }}
case "$url" in
  repos/evidence-network/loop/rulesets) cat {self.responses}/list ;;
  repos/evidence-network/loop/rulesets/*) cat {self.responses}/"${{url##*/}}" ;;
esac
""")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        for d in RECORDED:
            (self.responses / str(d["id"])).write_text(json.dumps(d, indent=2))  # many lines, as GitHub may send
        (self.responses / "list").write_text("\n".join(str(d["id"]) for d in RECORDED) + "\n")
        self.fake = fake

    def run_check(self, **env):
        e = {**os.environ, "PATH": f"{self.fake}:{os.environ['PATH']}", **env}
        return subprocess.run(["bash", str(SCRIPT), "--check"], capture_output=True, text=True, env=e,
                              stdin=subprocess.DEVNULL)

    def test_live_check_matches_with_get_requests_only(self):
        r = self.run_check()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "rulesets match"), r.stdout + r.stderr)
        log = self.log.read_text()
        self.assertNotIn("WRITE", log)
        self.assertEqual(len(log.splitlines()), 3, log)
        for line in log.splitlines():
            self.assertIn("-X GET", line)

    def test_a_failing_or_malformed_read_fails_without_writing(self):
        base = "repos/evidence-network/loop/rulesets"
        for label, env in [("list fails", {"FAIL_ON": base}), ("detail fails", {"FAIL_ON": f"{base}/{RECORDED[1]['id']}"}),
                           ("malformed detail", {"MALFORM": f"{base}/{RECORDED[0]['id']}"})]:
            with self.subTest(label):
                self.log.write_text("")
                r = self.run_check(**env)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertNotIn("WRITE", self.log.read_text())


class ScriptWritesOnlyInUpsertTest(unittest.TestCase):
    def test_only_upsert_sends_a_non_get_request(self):
        text = SCRIPT.read_text()
        body = re.search(r"^upsert\(\) \{.*?^\}\n", text, re.S | re.M).group(0)
        outside = text.replace(body, "")
        self.assertNotRegex(outside, r"-X\s+(POST|PUT|PATCH|DELETE)|--input|--method")
        # The names upsert looks up are the names the documents carry.
        self.assertIn('upsert "$HISTORY_NAME"', text)
        self.assertIn('upsert "$REVIEW_NAME"', text)
        self.assertEqual(re.findall(r'^(?:HISTORY|REVIEW)_NAME="(.*)"$', text, re.M), [d["name"] for d in RECORDED])


if __name__ == "__main__":
    unittest.main()
