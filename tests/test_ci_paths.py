"""scripts/ci-paths.py: which way the path rule of the `reports` and `site` checks decides (evidence-network/loop#529).

Three kinds of check: the decision for sample change sets on this repository's own files (needs the run, does not, touches
the job's own workflow file), the events that never skip, and the workflows' wiring (a mistyped gate would skip every
step of a required check and still report green).
"""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("ci_paths", ROOT / "scripts" / "ci-paths.py")
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)
import test_impact as ti  # noqa: E402

GATE = "steps.paths.outputs.run == 'true'"


REPO = ci.Repo(set(ti.git("ls-files").split()))
DEPS = {}  # the dependency reading is the slow part: once per job


def decide(job, *paths):
    deps = DEPS.setdefault(job, ci.closure(job, REPO))
    return ci.decide(job, list(paths), REPO, deps)[0]


def run_cli(job, *args, event="pull_request"):
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_OUTPUT", "GITHUB_EVENT_NAME", "GITHUB_ACTIONS")}
    r = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "ci-paths.py"), job, "--event", event, *args],
                       capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


class DecisionTest(unittest.TestCase):
    def test_reports_needs_the_run_for_what_it_reads(self):
        for p in ("scripts/check_reports.py", "tests/test_reporter.py", "steps/05-deal", "findings/2026-11-29-live-2/x.json",
                  "reports/daily/2026-11-29.json", "scripts/some_new_script.py", "README.md", "tests/fixtures/step05/x.json"):
            self.assertTrue(decide("reports", p), p)

    def test_reports_skips_documents_no_step_reads(self):
        self.assertFalse(decide("reports", "docs/design/next-step-definitions.md"))
        self.assertFalse(decide("reports", "docs/design/next-step-definitions.md", "CONTRIBUTING.md", ".gitignore"))

    def test_reports_workflow_and_selection_scripts_always_run(self):
        for p in (".github/workflows/reports.yml", "scripts/ci-paths.py", "scripts/test_impact.py",
                  "scripts/unittest_parallel.py", "versions.lock"):
            self.assertTrue(decide("reports", p), p)

    def test_one_read_path_among_documents_needs_the_run(self):
        self.assertTrue(decide("reports", "docs/design/next-step-definitions.md", "scripts/check_reports.py"))
        self.assertTrue(decide("site", "docs/design/next-step-definitions.md", "site/build.py"))

    def test_site_needs_the_run_for_what_it_reads(self):
        for p in ("site/build.py", "site/template.html", "stats/data/daily/x.json", "findings/2026-11-29-live-2/x.json",
                  "nodes/x/node.json", "steps/05-deal", "loop.sh", "tests/test_site.py", "tests/fixtures/stats/expected/index.html",
                  "scripts/resolve_deps.py", "scripts/some_new_script.py", "versions.lock"):
            self.assertTrue(decide("site", p), p)

    def test_site_skips_what_only_other_checks_read(self):
        self.assertFalse(decide("site", "docs/design/next-step-definitions.md"))
        self.assertFalse(decide("site", "tests/test_step05_deal.py"))
        self.assertFalse(decide("site", ".github/workflows/reports.yml", "tests/test_step05_deal.py"))

    def test_site_workflow_always_runs(self):
        self.assertTrue(decide("site", ".github/workflows/stats.yml"))

    def test_a_data_file_read_through_a_computed_path_is_never_skipped(self):
        # test_impact's reading misses `os.path.join("tests", "fixtures", "x")`; the SKIP patterns make that harmless,
        # because a file is skipped only when it is also named by a pattern, and fixtures and data are not.
        for job in ("reports", "site"):
            self.assertTrue(decide(job, "findings/never/named/anywhere.json"), job)
        self.assertTrue(decide("reports", "tests/fixtures/never/named/anywhere.json"))
        self.assertTrue(decide("site", "tests/fixtures/never/named/anywhere.json"))
        self.assertTrue(decide("site", "tests/local_http.py"))

    def test_the_skip_patterns_name_no_dependency_of_the_job(self):
        """A pattern-matched file that the dependency reading places is an input (it needs the run), not a skip."""
        repo = REPO
        for job in ci.JOBS:
            deps = DEPS.setdefault(job, ci.closure(job, repo))
            for f in repo.files:
                if ti.covers(deps, f) and any(ci.fnmatch.fnmatch(f, pat) for pat in ci.SKIP[job]):
                    self.assertTrue(decide(job, f), f"{job}: {f}")


class ClosureTest(unittest.TestCase):
    def test_the_gate_and_its_test_name_no_input(self):
        self.assertEqual(REPO.refs("scripts/ci-paths.py"), set())
        self.assertEqual(REPO.refs("tests/test_ci_paths.py"), set())

    def test_site_modules_are_the_workflows_unittest_steps(self):
        text = (ROOT / ".github/workflows/stats.yml").read_text()
        steps = re.findall(r"(?m)^\s+run: python3 -B -m unittest discover .* -p (test_\w+)\.py", text)
        self.assertGreaterEqual(len(steps), 7)
        self.assertEqual(sorted(Path(m).stem for m in ci.modules_of("site", REPO)), sorted(steps))

    def test_an_unrelated_workflow_is_outside_the_site_closure(self):
        self.assertFalse(ti.covers(DEPS.setdefault("site", ci.closure("site", REPO)), ".github/workflows/reports.yml"))
        self.assertFalse(ti.covers(DEPS.setdefault("reports", ci.closure("reports", REPO)), "docs/design/next-step-definitions.md"))

    def test_a_base_already_in_the_checkout_is_not_fetched_shallowly(self):
        head = ti.git("rev-parse", "HEAD").strip()
        self.assertEqual(ci.changed_paths(head)[0], [])


class EventTest(unittest.TestCase):
    def test_every_event_but_a_pull_request_runs_in_full(self):
        for event in ("push", "schedule", "workflow_dispatch", "merge_group", ""):
            for job in ci.JOBS:
                self.assertEqual(run_cli(job, event=event), "run=true", (job, event))

    def test_a_pull_request_dry_run_decides_by_paths(self):
        self.assertEqual(run_cli("reports", "--paths", "docs/design/next-step-definitions.md"), "run=false")
        self.assertEqual(run_cli("site", "--paths", "site/build.py"), "run=true")
        self.assertEqual(run_cli("site", "--paths", ".github/workflows/stats.yml"), "run=true")

    def test_a_pull_request_with_no_base_runs_in_full(self):
        self.assertEqual(run_cli("reports", "--base", ""), "run=true")

    def test_the_output_file_gets_the_decision(self):
        with tempfile.NamedTemporaryFile("r+") as out:
            env = {**os.environ, "GITHUB_OUTPUT": out.name}
            subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "ci-paths.py"), "site", "--event", "push"],
                           env=env, check=True, capture_output=True, stdin=subprocess.DEVNULL)
            self.assertEqual(out.read(), "run=true\n")


class ShallowDiffTest(unittest.TestCase):
    """The checkout in CI is a depth-1 merge commit; the base is fetched by its SHA alone."""

    def git(self, cwd, *a):
        return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, text=True).stdout.strip()

    def test_the_diff_of_a_shallow_checkout_against_the_fetched_base(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            up, clone = d / "up", d / "clone"
            up.mkdir()
            self.git(up, "init", "-q", "-b", "main")
            self.git(up, "config", "user.email", "t@example.invalid")
            self.git(up, "config", "user.name", "t")
            self.git(up, "config", "uploadpack.allowAnySHA1InWant", "true")
            (up / "a.txt").write_text("a")
            self.git(up, "add", "a.txt")
            self.git(up, "commit", "-q", "-m", "base")
            base = self.git(up, "rev-parse", "HEAD")
            (up / "docs").mkdir()
            (up / "docs" / "b.md").write_text("b")
            self.git(up, "add", "docs/b.md")
            self.git(up, "commit", "-q", "-m", "change")
            subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{up}", str(clone)], check=True, capture_output=True)
            old = ci.ROOT
            ci.ROOT = clone
            try:
                paths, _ = ci.changed_paths(base)
            finally:
                ci.ROOT = old
            self.assertEqual(paths, ["docs/b.md"])

    def test_an_unreadable_base_runs_in_full(self):
        paths, _ = ci.changed_paths("0" * 40)
        self.assertIsNone(paths)


class WiringTest(unittest.TestCase):
    """Every heavy step of both jobs is gated on the paths step, and the paths step comes first after checkout."""

    def steps(self, wf):
        text = (ROOT / ".github" / "workflows" / wf).read_text()
        job = text.split("    steps:\n", 1)[1].split("\n  # Deploys", 1)[0]
        blocks, cur = [], []
        for line in job.split("\n"):
            if line.startswith("      - ") and any(c.startswith("      - ") for c in cur):
                blocks.append("\n".join(cur))
                cur = []
            cur.append(line)
        blocks.append("\n".join(cur))
        return blocks

    def check(self, wf, job):
        blocks = self.steps(wf)
        self.assertIn("actions/checkout", blocks[0])
        gate = blocks[1]
        self.assertIn("id: paths", gate)
        self.assertIn(f"scripts/ci-paths.py {job} --base", gate)
        self.assertNotIn("if:", gate.replace("# ", ""), "the paths step itself always runs")
        for b in blocks[2:]:
            if "Report a failed run on main" in b:
                continue  # already limited to a failure on a push or nightly run, which are never skipped
            self.assertIn(GATE, b, b)
        return blocks

    def test_reports(self):
        blocks = self.check("reports.yml", "reports")
        failed = [b for b in blocks if "Report a failed run on main" in b]
        self.assertEqual(len(failed), 1)
        self.assertIn("failure()", failed[0])
        self.assertIn("refs/heads/main", failed[0])

    def test_site(self):
        self.check("stats.yml", "site")

    def test_the_job_names_the_ruleset_requires_are_kept(self):
        self.assertRegex((ROOT / ".github/workflows/reports.yml").read_text(), r"(?m)^  reports:$")
        self.assertRegex((ROOT / ".github/workflows/stats.yml").read_text(), r"(?m)^  site:$")


if __name__ == "__main__":
    unittest.main()
