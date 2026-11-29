#!/usr/bin/env python3
"""Resolve the floating rows of versions.lock to commits: the run's dependency snapshot (deps.json).

Usage: resolve_deps.py [--lock versions.lock] --out FILE

Every top-level run entry (scripts/live_daily.sh, scripts/run_daily.sh, loop.sh, CI's setup jobs, and
lab/lab.sh tools when no snapshot is set) calls this once before any setup and passes the printed path
down as LOOP_DEPS. Nested setups and steps read that file and never resolve again, so one run builds from
one set of commits even when a repository's main moves while the run is going.

A floating row (ref `main`, or a prefix and `*` such as `lab/asg-*` for the newest lab/asg-<YYYY-MM-DD> branch) is
resolved with `git ls-remote <base>/<repository> <branch>`, once per unique repository and ref (several rows name
one branch and must get one commit). The whole result is checked, then written atomically; a repository that cannot be reached or
has no main fails the run naming it, and nothing is written. Fixed rows are copied unchanged, so deps.json
is the complete record of what the run ran. Standard library only. Exit 0 = written, 1 = refused.

deps.json: {"schema": 1, "dependencies": [{"name", "repository", "ref", "sha", "branch"}]}, in versions.lock order.
`ref` is the row's ref as the lock gives it; for a floating row `sha` is the commit the run built from and `branch`
the branch it was read from (null on a fixed row, whose `sha` is its ref: a full SHA or a release tag).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_versions_lock as cvl  # noqa: E402

SHA = re.compile(r"^[0-9a-f]{40}$")
# Where repositories are fetched from; a test points it at local bare repositories.
BASE_ENV = "LOOP_DEPS_BASE"
DEFAULT_BASE = "https://github.com"


class ResolveError(Exception):
    pass


def read_rows(lock):
    rows = []
    for line in Path(lock).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, repo, ref = line.split()
            rows.append((name, repo, ref))
    return rows


DATED = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def ls_remote_branch(repo, ref, base):
    """(branch, commit) a floating `ref` of `repo` names: `main`, or the newest <prefix><YYYY-MM-DD> branch for
    `<prefix>*`. ResolveError naming the repository when it cannot be reached or has no such branch."""
    url = f"{base.rstrip('/')}/{repo}"
    pattern = "refs/heads/main" if ref == cvl.FLOATING else f"refs/heads/{ref}"
    try:
        p = subprocess.run(["git", "ls-remote", url, pattern], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=90,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ResolveError(f"{repo}: cannot reach {url}: {e}")
    if p.returncode != 0:
        raise ResolveError(f"{repo}: git ls-remote {url} failed: {p.stderr.strip()[:200]}")
    heads = {}
    for line in p.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if name.startswith("refs/heads/") and SHA.fullmatch(sha):
            heads[name[len("refs/heads/"):]] = sha
    if ref == cvl.FLOATING:
        if "main" in heads:
            return "main", heads["main"]
        raise ResolveError(f"{repo}: {url} has no refs/heads/main")
    prefix = ref[:-1]
    dated = sorted(b for b in heads if b.startswith(prefix) and DATED.fullmatch(b[len(prefix):]))
    if not dated:
        raise ResolveError(f"{repo}: {url} has no branch {prefix}<YYYY-MM-DD>")
    return dated[-1], heads[dated[-1]]


def resolve(lock, base=None, lookup=ls_remote_branch):
    """The snapshot document for `lock`; ResolveError when a floating row cannot be resolved. Resolved once per
    unique (repository, ref): rows that name the same branch of one repository get one commit."""
    base = base or os.environ.get(BASE_ENV) or DEFAULT_BASE
    rows = read_rows(lock)
    heads = {}
    for name, repo, ref in rows:
        if cvl.is_floating(ref):
            if not repo.startswith(cvl.FLOATING_OWNERS):
                raise ResolveError(f"{name}: {repo} may not float")
            if (repo, ref) not in heads:
                heads[(repo, ref)] = lookup(repo, ref, base)
    deps = []
    for n, r, ref in rows:
        branch, sha = heads[(r, ref)] if cvl.is_floating(ref) else (None, ref)
        deps.append({"name": n, "repository": r, "ref": ref, "sha": sha, "branch": branch})
    return {"schema": 1, "dependencies": deps}


def write_atomic(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".deps-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load(path):
    """The snapshot at `path`, validated: {name: (repository, ref, sha)}; ValueError says what is wrong."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("schema") != 1 or not isinstance(doc.get("dependencies"), list):
        raise ValueError(f"{path}: not a schema 1 dependency snapshot")
    out = {}
    for d in doc["dependencies"]:
        if not isinstance(d, dict) or sorted(d) != ["branch", "name", "ref", "repository", "sha"]:
            raise ValueError(f"{path}: each dependency is exactly name, repository, ref, sha, branch: {d!r}")
        n = d["name"]
        if n in out:
            raise ValueError(f"{path}: {n} is listed twice")
        if cvl.is_floating(d["ref"]):
            if not SHA.fullmatch(str(d["sha"])):
                raise ValueError(f"{path}: {n}: a floating row's sha is a full 40-hex commit, got {d['sha']!r}")
        elif d["sha"] != d["ref"]:
            raise ValueError(f"{path}: {n}: a fixed row's sha is its ref {d['ref']!r}, got {d['sha']!r}")
        out[n] = (d["repository"], d["ref"], d["sha"])
    return out


def main(argv):
    ap = argparse.ArgumentParser(prog="resolve_deps.py")
    ap.add_argument("--lock", default=str(ROOT / "versions.lock"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv[1:])
    try:
        errs, _ = cvl.check(Path(a.lock).read_text(encoding="utf-8"))
        if errs:
            raise ResolveError("; ".join(errs))
        doc = resolve(a.lock)
        write_atomic(a.out, doc)
    except (ResolveError, OSError) as e:
        print(f"resolve_deps: cannot resolve the floating dependencies: {e}", file=sys.stderr)
        return 1
    floating = [d for d in doc["dependencies"] if cvl.is_floating(d["ref"])]
    print(a.out)
    for d in floating:
        print(f"resolve_deps: {d['name']} {d['repository']} {d['branch']} = {d['sha']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
