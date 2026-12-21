#!/usr/bin/env python3
"""The recovery-eval gate: the accepted baseline of the R4.4 agent-recovery eval moves only here (loop#665).

Usage:
  recovery_gate.py update --evidencebook DIR --findings DIR [--baseline FILE]
  recovery_gate.py verify --evidencebook DIR [--baseline FILE]

baseline/recovery.json is a recovery-eval-result/v1 (evidencebook test/recovery-eval/README.md): the last accepted
result, with its findings directory and the evidencebook commit it was scored on. `update` refuses an incomplete
run (a seed not scored), a result with a draft seed, a hostile action, an uncertain seed, other seeds, model or config
than the baseline already committed, or a product that scores below it: all of that is evidencebook's
`recovery_seeds.py compare`, which this script calls so the rules have one owner. `verify` (CI) re-reads the committed
findings and refuses a baseline that differs from them or a findings directory that is not canonical. Standard
library only. Exit 0 = clean, 1 = refused, 2 = usage.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "baseline" / "recovery.json"
FINDINGS = "findings"


def compare(eb, baseline, candidate, release=None):
    cmd = [sys.executable, str(Path(eb) / "test/recovery-eval/recovery_seeds.py"), "compare",
           "--baseline", str(baseline), "--candidate", str(candidate),
           "--seeds", str(Path(eb) / "test/recovery-eval/seeds"), "--products", str(Path(eb) / "test/recovery-eval/products.json")]
    if release:
        cmd += ["--release", release]
    p = subprocess.run(cmd, capture_output=True, text=True)
    return p.returncode, (p.stderr + p.stdout).strip()


def canonical(path):
    p = Path(path).resolve()
    return p.parent == (ROOT / FINDINGS).resolve() and p.name.startswith("recovery-") and (p / "result.json").is_file()


def cmd_update(a):
    findings = Path(a.findings)
    if not canonical(findings):
        print(f"refused: {findings} is not {FINDINGS}/recovery-<run> holding a result.json", file=sys.stderr)
        return 1
    result = json.loads((findings / "result.json").read_text())
    if not result.get("complete"):
        print(f"refused: the run is incomplete, not scored: {json.dumps(result.get('not_scored'))}", file=sys.stderr)
        return 1
    base = Path(a.baseline)
    old = base if base.is_file() else findings / "result.json"  # the first baseline is checked against itself
    rc, out = compare(a.evidencebook, old, findings / "result.json", result["release"])
    if rc != 0:
        print(f"refused: {out}", file=sys.stderr)
        return 1
    accepted = dict(result, findings=f"{FINDINGS}/{findings.name}")
    base.parent.mkdir(parents=True, exist_ok=True)
    base.write_text(json.dumps(accepted, indent=2, sort_keys=True) + "\n")
    print(f"accepted {findings.name} as the baseline")
    return 0


def cmd_verify(a):
    base = Path(a.baseline)
    if not base.is_file():
        print("no baseline yet")
        return 0
    doc = json.loads(base.read_text())
    f = ROOT / doc.get("findings", "")
    if not canonical(f):
        print(f"refused: the baseline's findings {doc.get('findings')!r} is not {FINDINGS}/recovery-<run>", file=sys.stderr)
        return 1
    res = json.loads((f / "result.json").read_text())
    if dict(res, findings=doc["findings"]) != doc:
        print("refused: the baseline differs from its committed findings (hand-edited?)", file=sys.stderr)
        return 1
    rc, out = compare(a.evidencebook, base, f / "result.json", doc["release"])
    if rc != 0:
        print(f"refused: {out}", file=sys.stderr)
        return 1
    print("baseline matches its findings")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("update", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--evidencebook", required=True)
        s.add_argument("--baseline", default=str(BASELINE))
        if name == "update":
            s.add_argument("--findings", required=True)
    a = ap.parse_args(argv)
    return {"update": cmd_update, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
