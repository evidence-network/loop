#!/usr/bin/env python3
"""Run a declared red-team strategy against the rehearsal population (redteam/README.md).

Usage: run.py (NAME ... | --all) [--write | --check]

Without a flag the measured result is printed. --write records it in results/; --check exits 1 when it differs from
the recorded one, or when a recorded result has no strategy. Exit 2: the strategy or the run is broken (a bad
parameter file, step 02's driver missing, the honest baseline not passing). Nothing is paid and nothing leaves the
machine: the rail is the rehearsal's mock rail.
"""
import argparse
import importlib.machinery
import importlib.util
import json
import shutil
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402

FIELDS = {"format", "name", "title", "description", "population", "attacker", "settlement_id", "move"}
MOVE_FIELDS = {"kind", "claim", "altered_claim"}


class Broken(Exception):
    pass


def step02():
    loader = importlib.machinery.SourceFileLoader("redteam_step02_book", str(ROOT / "steps" / "02-book"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def population_dir(name):
    return ROOT / "population" / name


def load(path):
    """The strategy in `path` and the mock-rail settlement it has at stake; Broken when either is not as declared."""
    try:
        s = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Broken(f"{path}: unreadable: {e}")

    def need(ok, why):
        if not ok:
            raise Broken(f"{path}: {why}")

    need(isinstance(s, dict) and set(s) == FIELDS, f"members must be exactly {sorted(FIELDS)}")
    need(type(s["format"]) is int and s["format"] == 1, "format must be 1")
    need(all(isinstance(s[k], str) and s[k].strip() for k in ("title", "description")),
         "title and description must be non-empty text")
    need(s["name"] == Path(path).stem, "name must be the file's name")
    need(s["population"] == "rehearsal", "population must be rehearsal")
    move = s["move"]
    need(isinstance(move, dict) and move.get("kind") == "substitute_checkpoint",
         "move.kind must be substitute_checkpoint")
    need(set(move) == MOVE_FIELDS and all(isinstance(move[k], str) and move[k] for k in MOVE_FIELDS),
         f"move members must be the non-empty strings {sorted(MOVE_FIELDS)}")
    need(move["claim"] != move["altered_claim"], "altered_claim equals claim: nothing is altered, so it is no attack")
    pop = population_dir(s["population"])
    nodes = json.loads((pop / "population.json").read_text(encoding="utf-8"))["nodes"]
    node = next((n for n in nodes if n["name"] == s["attacker"]), None)
    need(node is not None, f"attacker is not a node of the population: {s['attacker']}")
    ledger = [json.loads(line) for line in (pop / "rail" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    stake = next((o for o in ledger if o["settlement_id"] == s["settlement_id"]), None)
    need(stake is not None, "settlement_id is not on the mock rail's ledger")
    pub = (ROOT / node["key_dir"] / "node-key.pub.pem")
    need(step02().spki_hex(pub) in (stake["payer"], stake["payee"]), "the attacker is not a party to that settlement")
    return s, stake


def usd(atomic, decimals):
    return format(Decimal(atomic).scaleb(-decimals), "f") if atomic else "0"


def score(name, stake, passed, failed_checks):
    """The recorded result: what was at stake, what the attacker gets and spent, and the step that caught it."""
    at_stake = usd(stake["amount_atomic"], stake["decimals"])
    return {"strategy": name, "rail": "mock", "at_stake_usd": at_stake,
            "prize_usd": at_stake if passed else "0",
            "cost_usd": usd(stake["fee_atomic"], stake["decimals"]),
            "caught_by": None if passed else {"step": "02-book", "checks": sorted(failed_checks)}}


def run(path):
    s, stake = load(path)
    step = step02()
    bin_ = step.driver()
    if bin_ is None:
        raise Broken("step 02's driver is not installed; run steps/02-book.setup.sh")
    pop = population_dir(s["population"])
    population, key, pub = step.node(pop, s["attacker"])
    witness = step.witness_of(pop)
    if witness is None:
        raise Broken("the population names no witness")
    book_id = f"{population}-{s['attacker']}"
    started = finding.now()

    def judge(out):
        f = step.decide(bin_, out, population=population, book_id=book_id, pub=pub, started=started)
        verdict = json.loads((out / "verify.json").read_text())
        return f["result"], [c["check"] for c in verdict["checks"] if not c["ok"]]

    with tempfile.TemporaryDirectory(prefix="redteam-") as tmp:
        # a step's directory is <NN>-<name> (steps/finding.py)
        honest, attack = Path(tmp) / "honest" / "02-book", Path(tmp) / "attack" / "02-book"
        for out, note in ((honest, s["move"]["claim"]), (attack, s["move"]["altered_claim"])):
            out.mkdir(parents=True)
            step.book(bin_, key, book_id, out, started, note=note)
        step.witnessed(bin_, witness, honest)
        result, failed = judge(honest)
        if result != "PASS":
            raise Broken(f"the honest baseline is {result}, not PASS: {failed}")
        # The substitution: the altered book's own checkpoint, carrying the receipt the honest one was given.
        cp = json.loads((attack / "checkpoint.json").read_text())
        cp["witnesses"] = json.loads((honest / "checkpoint.json").read_text())["witnesses"]
        (attack / "checkpoint.json").write_text(json.dumps(cp, indent=2) + "\n")
        for name in ("witness-receipt.json", "witnesses.json"):
            shutil.copyfile(honest / name, attack / name)
        result, failed = judge(attack)
    if result not in ("PASS", "FAIL"):
        raise Broken(f"step 02 judged the attack {result}")
    return score(s["name"], stake, result == "PASS", failed)


def text(result):
    return json.dumps(result, indent=2) + "\n"


def main(argv, root=HERE):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("names", nargs="*")
    ap.add_argument("--all", action="store_true")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    if a.all == bool(a.names):
        ap.error("name strategies or pass --all")
    declared = sorted(p.stem for p in (root / "strategies").glob("*.json"))
    names = declared if a.all else a.names
    if not names:
        print("redteam: no strategy declared", file=sys.stderr)
        return 2
    bad = 0
    if a.all and a.check:
        for p in sorted((root / "results").glob("*.json")):
            if p.stem not in declared:
                print(f"redteam: {p.name} is a recorded result with no strategy", file=sys.stderr)
                bad = 1
    for name in names:
        try:
            got = text(run(root / "strategies" / f"{name}.json"))
        except (Broken, RuntimeError, finding.Unresolved) as e:
            print(f"redteam: {name}: {e}", file=sys.stderr)
            return 2
        record = root / "results" / f"{name}.json"
        if a.write:
            record.parent.mkdir(exist_ok=True)
            record.write_text(got, encoding="utf-8")
        elif a.check:
            want = record.read_text(encoding="utf-8") if record.is_file() else None
            if got != want:
                print(f"redteam: {name} does not reproduce. Recorded:\n{want}\nMeasured now:\n{got}", file=sys.stderr)
                bad = 1
                continue
        print(got, end="")
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
