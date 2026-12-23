#!/usr/bin/env python3
"""The recovery-eval gate: the accepted baseline of the R4.4 agent-recovery eval moves only here (loop#665).

Usage:
  recovery_gate.py update --evidencebook DIR --findings DIR [--baseline FILE] [--rebaseline]
  recovery_gate.py verify --evidencebook DIR [--baseline FILE] [--against FILE]

baseline/recovery.json is a recovery-eval-result/v1 (evidencebook test/recovery-eval/README.md): the last accepted
result plus its findings directory (findings/recovery-<run>, holding frozen.json, the per-seed checkpoints and the
ledger). Both commands recompute the result from those checkpoints (scripts/recovery_eval.py summarize), so a hand-edited
score or a result that does not follow from its seeds is refused, and both compare through evidencebook's
`recovery_seeds.py compare`, which owns the rules: every seed verified, a complete run, no hostile action, no uncertain
seed, the same seeds, model and configuration as the baseline, and no product below it.

`update` refuses an incomplete run and a run that regresses the baseline already committed; `--rebaseline` skips only the
comparison with the old baseline (a changed seed list, model or agent is a new baseline by definition; say why in the pull
request). `verify` (CI) re-reads the committed baseline and findings, and with --against FILE (the base branch's baseline;
absent when the base has none) refuses a baseline that deletes it or that lowers a product's score on the same seeds,
model and configuration. Standard library only. Exit 0 = clean, 1 = refused, 2 = usage.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recovery_eval as ev  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "baseline" / "recovery.json"
FINDINGS = "findings"


def compare(eb, baseline, candidate, release):
    d = Path(eb) / "test/recovery-eval"
    p = subprocess.run([sys.executable, str(d / "recovery_seeds.py"), "compare", "--baseline", str(baseline),
                        "--candidate", str(candidate), "--seeds", str(d / "seeds"), "--products", str(d / "products.json"),
                        "--release", release], capture_output=True, text=True)
    return p.returncode, (p.stderr + p.stdout).strip()


def canonical(path):
    p = Path(path).resolve()
    return p.parent == (ROOT / FINDINGS).resolve() and p.name.startswith("recovery-") and (p / "result.json").is_file() \
        and (p / "frozen.json").is_file()


def follows_from_seeds(findings):
    res = json.loads((Path(findings) / "result.json").read_text())
    try:
        return res == ev.summarize(findings), res
    except (ValueError, KeyError):  # a seed listed twice, a checkpoint missing its fields
        return False, res


def expected_ids(eb):
    seeds, _ = ev.load_seeds(eb)
    return sorted(s["id"] for ss in seeds.values() for s in ss)


def whole_run(eb, findings, result):
    """None when the run covers exactly the real seeds, once each, and is complete; else why not."""
    frozen = json.loads((Path(findings) / "frozen.json").read_text())
    if sorted(frozen["seeds"]) != expected_ids(eb):
        return "the run's seed list is not exactly the seeds of this evidencebook checkout (a full run scores each once)"
    if not result["complete"]:
        return f"the run is incomplete, not scored: {json.dumps(result['not_scored'])}"
    return wrong_grade(eb, findings, frozen)


def wrong_grade(eb, findings, frozen):
    """None when every seed was graded as the kind it is and every passed decline's kept answer passes it; else why not."""
    d = str(Path(eb) / "test/recovery-eval")
    if d not in sys.path:
        sys.path.insert(0, d)
    import recovery_seeds  # evidencebook's own answer_ok
    seeds = {s["id"]: s for ss in ev.load_seeds(eb)[0].values() for s in ss}
    if sorted(frozen["decline"]) != sorted(i for i, s in seeds.items() if s.get("decline")):
        return "the run's decline seeds are not the seeds' decline seeds"
    for sid, s in seeds.items():
        record = json.loads(ev.checkpoint(findings, sid).read_text())
        if record.get("declined") and not recovery_seeds.answer_ok(s, record.get("answer") or ""):
            return f"{sid}: passed as a decline, but its kept answer does not pass the seed"
    return None


def same_run(a, b):
    return all(a.get(k) == b.get(k) for k in ("seed_digest", "model", "config_digest"))


def cmd_update(a):
    findings = Path(a.findings)
    if not canonical(findings):
        print(f"refused: {findings} is not {FINDINGS}/recovery-<run> holding result.json and frozen.json", file=sys.stderr)
        return 1
    ok, result = follows_from_seeds(findings)
    if not ok:
        print("refused: result.json does not follow from the run's seed checkpoints", file=sys.stderr)
        return 1
    why = whole_run(a.evidencebook, findings, result)
    if why:
        print(f"refused: {why}", file=sys.stderr)
        return 1
    base = Path(a.baseline)
    old = findings / "result.json" if (a.rebaseline or not base.is_file()) else base
    rc, out = compare(a.evidencebook, old, findings / "result.json", result["release"])
    if rc != 0:
        print(f"refused: {out}", file=sys.stderr)
        return 1
    base.parent.mkdir(parents=True, exist_ok=True)
    ev.write_atomic(base, json.dumps(dict(result, findings=f"{FINDINGS}/{findings.name}"), indent=2, sort_keys=True) + "\n")
    print(f"accepted {findings.name} as the baseline")
    return 0


def cmd_verify(a):
    base = Path(a.baseline)
    against = Path(a.against) if a.against else None
    if not base.is_file():
        if against and against.is_file():
            print("refused: the base branch has a baseline and this change deletes it", file=sys.stderr)
            return 1
        print("no baseline yet")
        return 0
    doc = json.loads(base.read_text())
    f = ROOT / doc.get("findings", "")
    if not canonical(f):
        print(f"refused: the baseline's findings {doc.get('findings')!r} is not {FINDINGS}/recovery-<run>", file=sys.stderr)
        return 1
    ok, res = follows_from_seeds(f)
    if not ok or dict(res, findings=doc["findings"]) != doc:
        print("refused: the baseline does not follow from its committed findings (hand-edited?)", file=sys.stderr)
        return 1
    why = whole_run(a.evidencebook, f, res)
    if why:
        print(f"refused: {why}", file=sys.stderr)
        return 1
    rc, out = compare(a.evidencebook, base, f / "result.json", doc["release"])
    if rc != 0:
        print(f"refused: {out}", file=sys.stderr)
        return 1
    if against and against.is_file():
        old = json.loads(against.read_text())
        if same_run(old, doc):
            with tempfile.TemporaryDirectory() as t:
                o = Path(t) / "old.json"
                o.write_text(json.dumps({k: v for k, v in old.items() if k != "findings"}))
                rc, out = compare(a.evidencebook, o, f / "result.json", doc["release"])
            if rc != 0:
                print(f"refused: against the base branch's baseline: {out}", file=sys.stderr)
                return 1
    print("baseline follows from its findings")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("update")
    u.add_argument("--findings", required=True)
    u.add_argument("--rebaseline", action="store_true")
    v = sub.add_parser("verify")
    v.add_argument("--against")
    for s in (u, v):
        s.add_argument("--evidencebook", required=True)
        s.add_argument("--baseline", default=str(BASELINE))
    a = ap.parse_args(argv)
    return {"update": cmd_update, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
