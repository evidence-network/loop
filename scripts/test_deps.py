#!/usr/bin/env python3
"""A dependency snapshot for the test suites: versions.lock's floating rows at made-up commits, nothing resolved.

Usage: test_deps.py [--lock versions.lock] --out FILE      writes FILE, prints its path

A run resolves its floating rows once (scripts/resolve_deps.py) and exports LOOP_DEPS; the tests must not reach the network
or depend on what a repository's main is today, so the runners (scripts/unittest_parallel.py, scripts/check.sh) export this
instead: each floating row is the sha1 of its name (stable, a valid 40-hex commit that names nothing). To run one test module by
hand: `export LOOP_DEPS=$(python3 scripts/test_deps.py --out "$(mktemp -d)/deps.json")`.
Standard library only.
"""
import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_versions_lock as cvl  # noqa: E402
import resolve_deps  # noqa: E402


def fake_sha(repository, ref):
    """A made-up commit for a floating (repository, ref): one per pair, as the resolver gives one commit per pair."""
    return hashlib.sha1(f"{repository} {ref}".encode()).hexdigest()


def snapshot(lock):
    deps = []
    for n, repo, ref in resolve_deps.read_rows(lock):
        floating = cvl.is_floating(ref)
        deps.append({"name": n, "repository": repo, "ref": ref, "sha": fake_sha(repo, ref) if floating else ref,
                     "branch": ("main" if ref == cvl.FLOATING else ref[:-1] + "2000-01-01") if floating else None})
    return {"schema": 1, "dependencies": deps}


def main(argv):
    ap = argparse.ArgumentParser(prog="test_deps.py")
    ap.add_argument("--lock", default=str(ROOT / "versions.lock"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv[1:])
    resolve_deps.write_atomic(a.out, snapshot(a.lock))
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))


def ensure():
    """For a test module that needs a snapshot and may run outside the runners: make one and export LOOP_DEPS unless it is set."""
    import atexit
    import os
    import shutil
    import tempfile
    if os.environ.get("LOOP_DEPS"):
        return os.environ["LOOP_DEPS"]
    d = tempfile.mkdtemp(prefix="loop-test-deps.")
    atexit.register(shutil.rmtree, d, True)
    path = str(Path(d) / "deps.json")
    resolve_deps.write_atomic(path, snapshot(ROOT / "versions.lock"))
    os.environ["LOOP_DEPS"] = path
    return path
