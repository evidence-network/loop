#!/usr/bin/env python3
"""Check that the committed rehearsal runs record the pins versions.lock names (loop#523).

Usage: check_rehearsal_pins.py [--root DIR]   (default: the repository root)

Each `population/rehearsal/*/run/*/finding.json` has a `pinned` object, {name: {repository, ref}}. A name that
versions.lock also pins must carry the lock's repository and ref: a lock bump that leaves the fixture on the old
ref makes step 10 refuse the 08 finding ("pinned capsulectl is not the versions.lock entry") and turns the loop job
red on main, which pull requests do not run (loop#504, loop#519, loop#520). A row that FLOATS in the lock (main, lab/asg-*: resolved at each run's start) has no fixed ref to compare: its fixture must still name the lock's repository, at a commit or a release (not a branch name). Names the lock does not pin are ignored.
Prints each file and pin to refresh. Reads JSON and the lock only; standard library only.
Exit 0 = in step, 1 = stale pins or an unreadable file.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "steps"))
import check_versions_lock as cvl  # noqa: E402
import finding  # noqa: E402


def read_lock(path):
    pins = {}
    for raw in Path(path).read_text().splitlines():
        parts = raw.split()
        if len(parts) == 3 and not raw.lstrip().startswith("#"):
            pins[parts[0]] = (parts[1], parts[2])
    return pins


def check(root):
    """The problems under root, one line each; empty when every rehearsal pin matches the lock."""
    root = Path(root)
    lock = read_lock(root / "versions.lock")
    errs = []
    for f in sorted((root / "population" / "rehearsal").glob("*/run/*/finding.json")):
        rel = f.relative_to(root)
        try:
            pinned = json.loads(f.read_text()).get("pinned") or {}
        except (OSError, ValueError, AttributeError) as e:
            errs.append(f"{rel}: unreadable: {e}")
            continue
        if not isinstance(pinned, dict):
            errs.append(f"{rel}: pinned is not an object")
            continue
        for name, rec in sorted(pinned.items()):
            if name not in lock:
                continue
            want = lock[name]
            got = (rec.get("repository"), rec.get("ref")) if isinstance(rec, dict) else (None, None)
            if isinstance(got[0], str) and finding.RENAMED.get(got[0]) == want[0]:  # step 10 takes it too (loop#749)
                got = (want[0], got[1])
            if cvl.is_floating(want[1]):
                if got[0] != want[0] or not isinstance(got[1], str) or cvl.is_floating(got[1]) or cvl.check_ref(got[1]):
                    errs.append(f"{rel}: pinned {name} is {got[0]} {got[1]}, versions.lock floats {want[0]} {want[1]}: "
                                "a fixture names that repository at a commit or a release")
            elif got != want:
                errs.append(f"{rel}: pinned {name} is {got[0]} {got[1]}, versions.lock has {want[0]} {want[1]}")
    return errs


def main(argv):
    root = Path(__file__).resolve().parent.parent
    if argv[:1] == ["--root"] and len(argv) == 2:
        root = Path(argv[1])
    elif argv:
        print("usage: check_rehearsal_pins.py [--root DIR]", file=sys.stderr)
        return 2
    errs = check(root)
    for e in errs:
        print(e, file=sys.stderr)
    if errs:
        print("check_rehearsal_pins: refresh the files above from versions.lock (the 07 and 08 findings, 08's "
              "verified.json and proof digest follow from their pins; see loop#504)", file=sys.stderr)
        return 1
    print("check_rehearsal_pins: every rehearsal pin matches versions.lock")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
