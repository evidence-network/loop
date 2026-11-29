#!/usr/bin/env python3
"""Does a pull request change what a slow required check reads? (evidence-network/loop#529)

    python3 -B scripts/ci-paths.py JOB [--base SHA] [--paths PATH...] [--event NAME] [--explain]
    python3 -B scripts/ci-paths.py JOB --inputs        what the job reads, one path per line

JOB is `reports` (.github/workflows/reports.yml) or `site` (.github/workflows/stats.yml). The job always runs and
always reports under its own name, so the repository ruleset's required checks need no change; only its heavy steps
are guarded by `if: steps.paths.outputs.run == 'true'`. This script prints `run=true` or `run=false` (and appends it
to $GITHUB_OUTPUT).

Every event but a pull request runs the job in full: a push to main, the nightly schedule and the harvest dispatch.
A pull request skips the heavy steps only when EVERY changed path is both
  - one the job is shown not to read: outside its dependency reading (below), and
  - one of the job's SKIP patterns (documents and files no step names), which is written out in
    .github/workflows/README.md.
Anything else needs the run: a path outside both lists, the job's own workflow file, this script, the selection and
runner scripts, versions.lock, and a diff that cannot be read.

The dependency reading is scripts/test_impact.py's: what each test module the job runs names, and what those files
name in turn, plus the paths the job's own workflow steps name, plus the data the steps read through arguments or
loop.sh (EXTRA below). Documents the tests read (README.md, say) are therefore inputs even though they match a SKIP
pattern.
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_impact as ti  # noqa: E402

ROOT = ti.ROOT

# job -> (workflow file, the pattern of the test modules it runs: None means every tests/test*.py, else the -p names
# are read from the workflow)
JOBS = {
    "reports": ".github/workflows/reports.yml",
    "site": ".github/workflows/stats.yml",
}

# A change here changes what every job does, whatever else is read.
ALWAYS = tuple(dict.fromkeys(("scripts/ci-paths.py", *ti.ALWAYS_ALL)))

# Inputs a job reads that its steps do not write as a path string the reading can see: a directory named by a bare
# argument (`--findings findings`), a path built in code (f"reports/{set}"), a tool the steps run without naming a
# file. A directory covers everything under it.
EXTRA = {
    "reports": ("reports", "scripts/check_reports.py", "scripts/unittest_parallel.py"),
    "site": (
        "loop.sh", "steps", "site", "status", "stats", "findings", "nodes", "population", "bindings", "lab", "baseline",
        "reporter", "versions.lock", ".github/leak_lint.py", ".github/scripts",
        "scripts/test_deps.py", "scripts/resolve_deps.py", "scripts/hydrate_findings.py", "scripts/check_personal_data.py",
    ),
}

# Paths no step of the job reads, as fnmatch patterns on the repository-relative path (`*` crosses `/`). A path
# matching one still needs the run when the dependency reading places it (a test reads README.md, say).
SKIP_COMMON = ("docs/*", "*.md", "LICENSE", ".gitignore", ".asg-local-check", ".github/CODEOWNERS")
SKIP = {
    "reports": SKIP_COMMON,
    # The site job runs only the test modules its workflow names; every other module, and the workflows of other
    # jobs, never reach it. Test helpers and fixtures are not listed: a module may open them by a path the reading
    # cannot see.
    "site": SKIP_COMMON + ("tests/test_*.py", ".github/workflows/*.yml"),
}


class Repo(ti.Repo):
    """test_impact's reading, except that the gate and its test name no input: their path strings are patterns and samples,
    and following them would make every document, workflow and data root they mention an input of both jobs."""

    NO_REFS = ("scripts/ci-paths.py", "tests/test_ci_paths.py")

    def _read_refs(self, rel):
        return set() if rel in self.NO_REFS else super()._read_refs(rel)


def modules_of(job, repo):
    """The test modules the job's workflow runs."""
    mods = ti.modules(repo)
    if job == "reports":
        return mods  # `discover -s tests`: every module
    text = (ROOT / JOBS[job]).read_text()
    names = set(re.findall(r"-p\s+(test_\w+)\.py", text))
    return [m for m in mods if Path(m).stem in names]


def closure(job, repo):
    """Every tracked file or directory the job reads, found by reading (see the module docstring)."""
    wf = JOBS[job]
    deps = set(repo.deps(wf)) | {wf}
    for m in modules_of(job, repo):
        deps |= repo.deps(m)
    for e in EXTRA[job]:
        r = repo.resolve(e) or e
        deps.add(r)
        if r in repo.files and ti.is_code(r):
            deps |= repo.deps(r)
    return deps


def decide(job, paths, repo, deps=None):
    """(needs_run, reason): which way the rule decides for these changed paths."""
    deps = closure(job, repo) if deps is None else deps
    own = {JOBS[job], *ALWAYS}
    for p in paths:
        if p in own:
            return True, f"{p}: changes the job's own definition"
        if ti.covers(deps, p):
            return True, f"{p}: read by the job"
        if not any(fnmatch.fnmatch(p, pat) for pat in SKIP[job]):
            return True, f"{p}: not shown to be unread"
    return False, f"{len(paths)} changed path(s), none read by the job"


def changed_paths(base):
    """Paths changed between the base commit and HEAD (the pull request's merge commit), or None when unreadable."""
    try:
        # A checkout with full history already holds the base; fetching it shallowly would cut that history short.
        if subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"{base}^{{commit}}"], capture_output=True).returncode:
            subprocess.run(["git", "-C", str(ROOT), "fetch", "-q", "--no-tags", "--depth=1", "origin", base],
                           check=True, capture_output=True, text=True)
        out = subprocess.run(["git", "-C", str(ROOT), "diff", "--name-only", "--no-renames", base, "HEAD"],
                             check=True, capture_output=True, text=True).stdout
        return [p for p in out.split("\n") if p], base
    except subprocess.CalledProcessError as e:
        print(f"ci-paths: could not diff against {base}: {e.stderr.strip()}", file=sys.stderr)
        return None, base


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("job", choices=sorted(JOBS))
    ap.add_argument("--base", help="the pull request's base commit SHA")
    ap.add_argument("--paths", nargs="*", help="changed paths given directly (a dry run); implies a pull request")
    ap.add_argument("--event", default=os.environ.get("GITHUB_EVENT_NAME", ""), help="the workflow event")
    ap.add_argument("--inputs", action="store_true", help="print what the job reads and exit")
    ap.add_argument("--explain", action="store_true", help="say on stderr why")
    a = ap.parse_args(argv)

    files = set(ti.git("ls-files").split())
    if a.inputs:
        repo = Repo(files)
        print("\n".join(sorted(closure(a.job, repo))))
        return 0

    pr = a.event == "pull_request" or a.paths is not None
    if not pr:
        run, why = True, f"event {a.event or 'unknown'} runs the job in full"
    else:
        if a.paths is not None:
            paths, base = a.paths, None
        else:
            paths, base = changed_paths(a.base) if a.base else (None, None)
        if paths is None:
            run, why = True, "the changed paths could not be read"
        else:
            if base:
                files |= set(ti.git("ls-tree", "-r", "--name-only", base).split())
            repo = Repo(files)
            run, why = decide(a.job, paths, repo) if paths else (False, "no changed paths")
    out = f"run={'true' if run else 'false'}"
    print(out)
    if a.explain or os.environ.get("GITHUB_ACTIONS"):
        print(f"ci-paths: {a.job}: {out}: {why}", file=sys.stderr)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(out + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
