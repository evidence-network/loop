#!/usr/bin/env python3
"""The ecosystem gate: no step goes from PASS to red on a pin bump (loop#149).

Usage:
  ecosystem_gate.py update --ecosystem NAME --findings DIR [--baseline FILE]
  ecosystem_gate.py verify [--baseline FILE]
  ecosystem_gate.py check  --old FILE --new FILE

baseline/live.json holds, for each ecosystem, the last accepted live result of each step, the
findings directory it was taken from, and the pins it ran under. It moves only
through `update`, which refuses a findings directory steps/finding.py refuses (that includes a
finding whose pinned entries differ from versions.lock), a rehearsal finding, a repeated step
number, a run.json of another ecosystem (none means mesh), and a regression against the baseline already committed. `verify` re-reads the committed
findings with steps/finding.py (records, proof and pins against the current versions.lock), refuses
a hand-edited baseline or a non-canonical findings path, and requires the baseline's pins
to hold under the current versions.lock: every pin it records is still there at the same ref (a pin
added since changes no recorded result, so it is not a bump; a changed or removed one is).
`check` compares the base branch's baseline with the pull request's: a pin set that moved
must come with a findings directory that moved too, and a step that was
PASS and is now FAIL, malformed or missing fails, and so does PASS -> NOT_CHECKED while the old
baseline's `not_checked_is_regression` is true. Steven ruled that PASS -> NOT_CHECKED counts as going
red (buzz://message?channel=054513b2-0a66-4c1e-885e-2af75c56233c&id=d07765e74e23b2b946a35d96316ce12951118fa1825d1d111d824d737dee0da2); the switch stays, default true, and the old file's setting decides, so a pull request
cannot turn it off for itself (`check` refuses the flip itself, too). A step with no live finding (step 08 today) has no baseline entry and
gates nothing. Progress passes.
Standard library only. Exit 0 = clean, 1 = refused, 2 = usage.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402

BASELINE = ROOT / "baseline" / "live.json"
LOCK = ROOT / "versions.lock"


# A pin only one ecosystem's column runs: moving it moves no other ecosystem's baseline (the Goose node is not run
# for mesh, so a goose-g1 bump must not turn the mesh gate red; evidence-network/loop#349). capsule-engine is built
# only for the Goose node (steps/goose.setup.sh, the admission its deals cite).
PIN_OWNER = {"goose-g1": "goose", "capsule-engine": "goose"}


def lock_pins(lock=LOCK, eco=None):
    """versions.lock's fixed rows as {name: "repository ref"}: the pin set a baseline records and holds the lock to. A
    floating row (main, lab/asg-*) is no pin: it moves by design, every run, and the commits a baseline run resolved are
    kept as its `dependencies` instead. With `eco`, the pins another ecosystem alone owns are left out."""
    return {n: f"{repo} {ref}" for n, (repo, ref) in finding._read_lock(lock).items()
            if not finding.check_versions_lock.is_floating(ref) and (eco is None or PIN_OWNER.get(n, eco) == eco)}


def run_dependencies(findings_dir):
    """[{name, repository, sha}] of the dependency snapshot (deps.json) kept in a findings directory: the commits the run that
    wrote it resolved and built from; None when the directory has none (a run from before floating dependencies)."""
    path = Path(findings_dir) / finding.DEPS_FILE
    if not path.is_file():
        return None
    return [{"name": n, "repository": repo, "sha": sha} for n, (repo, _ref, sha) in finding.resolve_deps.load(path).items()]


def own_pins(pins, eco):
    """The recorded pins that count for `eco`: those no other ecosystem alone owns (an older baseline recorded all)."""
    return {n: pin for n, pin in pins.items() if PIN_OWNER.get(n, eco) == eco}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, doc):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_findings(findings_dir):
    """{NN: (result, sha256 of finding.json)} for every step directory, or the errors."""
    steps, errs = {}, []
    for d in sorted(p for p in Path(findings_dir).iterdir() if p.is_dir()):
        m = finding.STEP_DIR.fullmatch(d.name)
        f = d / "finding.json"
        if not m or not f.is_file():
            errs.append(f"{d.name}: not a step directory with a finding.json")
            continue
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
            result = r["result"]
            population = r["population"]
        except (ValueError, KeyError, TypeError):
            errs.append(f"{d.name}: finding.json is not a finding")
            continue
        if population != "live":
            errs.append(f"{d.name}: population is {population}; the baseline holds live results")
        if m.group(1) in steps:
            errs.append(f"{d.name}: step {m.group(1)} has more than one directory")
        steps[m.group(1)] = (result, finding.sha256(f))
    return steps, errs


def compare(old, new, not_checked_is_regression):
    """The regressions from the old ecosystem entry's steps to the new one's."""
    errs = []
    for nn, o in sorted(old.items()):
        if o["result"] != "PASS":
            continue
        n = new.get(nn, {}).get("result", "missing")
        if n == "PASS":
            continue
        if n == "NOT_CHECKED" and not not_checked_is_regression:
            continue
        errs.append(f"step {nn}: PASS -> {n}")
    return errs


def cmd_check(old_path, new_path):
    old, new = load(old_path), load(new_path)
    flag = old.get("not_checked_is_regression", True)
    errs = []
    if flag and not new.get("not_checked_is_regression", True):
        errs.append("not_checked_is_regression may not be turned off in a pull request that is checked against it")
    for eco, entry in sorted(old["ecosystems"].items()):
        if eco not in new["ecosystems"]:
            errs.append(f"{eco}: ecosystem dropped from the baseline")
            continue
        n = new["ecosystems"][eco]
        if own_pins(n["pins"], eco) != own_pins(entry["pins"], eco) and n["findings"] == entry["findings"]:
            errs.append(f"{eco}: the pin set changed but the baseline still comes from {entry['findings']}")
        errs += [f"{eco} {e}" for e in compare(entry["steps"], new["ecosystems"][eco]["steps"], flag)]
    return errs


def moved_pins(recorded, now):
    """The recorded pins that are not in `now` at the same ref; a pin added to `now` is not one."""
    return sorted(n for n, pin in recorded.items() if now.get(n) != pin)


def cmd_verify(baseline):
    doc = load(baseline)
    errs = []
    if doc.get("not_checked_is_regression") is not True:
        errs.append("not_checked_is_regression must be true (Steven's ruling: PASS -> NOT_CHECKED is red); "
                    "an accepted regression has no override")
    for eco, entry in sorted(doc["ecosystems"].items()):
        canonical = str((ROOT / entry["findings"]).resolve().relative_to(ROOT.resolve()))
        if entry["findings"] != canonical:
            errs.append(f"{eco}: findings is {entry['findings']!r}, write it as {canonical!r}")
        steps, ferrs = read_findings(ROOT / entry["findings"])
        errs += [f"{eco} {e}" for e in ferrs + finding.check(ROOT / entry["findings"])]
        have = {nn: {"result": r, "finding_sha256": s} for nn, (r, s) in steps.items()}
        if have != entry["steps"]:
            errs.append(f"{eco}: steps differ from the findings in {entry['findings']}")
        recorded = run_dependencies(ROOT / entry["findings"])
        if "dependencies" in entry and entry["dependencies"] != recorded:
            errs.append(f"{eco}: dependencies differ from the {finding.DEPS_FILE} in {entry['findings']}")
        # A row that floats now was a pin when an older baseline was taken: it moves by design and is no moved pin.
        now_floating = {n for n, (_r, ref) in finding._read_lock(LOCK).items()
                        if finding.check_versions_lock.is_floating(ref)}
        moved = [n for n in moved_pins(own_pins(entry["pins"], eco), lock_pins(eco=eco)) if n not in now_floating]
        if moved:
            errs.append(f"{eco}: versions.lock moved {', '.join(moved)}, so the baseline must be taken from a "
                        "live run under the new pins (update --findings DIR)")
    return errs


def run_ecosystem(findings_dir):
    """The ecosystem loop.sh recorded in the run's run.json; a run.json without one is a mesh run."""
    try:
        return json.loads((Path(findings_dir) / "run.json").read_text(encoding="utf-8")).get("ecosystem", "mesh")
    except (OSError, ValueError, AttributeError):
        return None


def cmd_update(eco, findings_dir, baseline):
    errs = finding.check(findings_dir)
    ran = run_ecosystem(findings_dir)
    if ran is not None and ran != eco:
        errs.append(f"{findings_dir}: run.json is a {ran} run, not {eco}")
    steps, ferrs = read_findings(findings_dir)
    errs += ferrs
    if errs:
        return errs
    deps = run_dependencies(findings_dir)
    if deps is None:
        return [f"{findings_dir} has no {finding.DEPS_FILE}: a baseline records the commits its run built from"]
    entry = {
        "findings": str(Path(findings_dir).resolve().relative_to(ROOT.resolve())),
        "pins": lock_pins(eco=eco),
        "dependencies": deps,
        "steps": {nn: {"result": r, "finding_sha256": s} for nn, (r, s) in steps.items()},
    }
    doc = load(baseline) if Path(baseline).is_file() else {"ecosystems": {}, "not_checked_is_regression": True}
    if eco in doc["ecosystems"]:
        errs = compare(doc["ecosystems"][eco]["steps"], entry["steps"], doc["not_checked_is_regression"])
        if errs:
            return [f"{eco} {e}" for e in errs]
    doc["ecosystems"][eco] = entry
    write(baseline, doc)
    return []


def main(argv):
    ap = argparse.ArgumentParser(prog="ecosystem_gate.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("update")
    u.add_argument("--ecosystem", required=True)
    u.add_argument("--findings", required=True)
    v = sub.add_parser("verify")
    c = sub.add_parser("check")
    c.add_argument("--old", required=True)
    c.add_argument("--new", required=True)
    for p in (u, v):
        p.add_argument("--baseline", default=str(BASELINE))
    a = ap.parse_args(argv[1:])
    try:
        if a.cmd == "update":
            errs = cmd_update(a.ecosystem, a.findings, a.baseline)
        elif a.cmd == "verify":
            errs = cmd_verify(a.baseline)
        else:
            errs = cmd_check(a.old, a.new)
    except (OSError, ValueError, KeyError, TypeError) as e:
        errs = [f"cannot read the baseline: {e!r}"]
    for e in errs:
        print(e, file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
