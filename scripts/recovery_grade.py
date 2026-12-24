"""How a recovery-eval run is graded and summed (actionstate#3022).

Separate from the runner so that a change to grading is rescored from the stored checkpoints (`recovery_eval.py
rescore`), which costs nothing, instead of run again. The release check compares the `grader` a result records with
this file and evidencebook's recovery_seeds.py.
"""
import hashlib
import json
import math
import sys
import time
from pathlib import Path

LOOP_GRADER = "scripts/recovery_grade.py"
EB_GRADER = "test/recovery-eval/recovery_seeds.py"
RESCORE = "rescore.json"
NOT_SCORED = ("pending", "draft", "nofixture", "invalid", "error")


def sha(obj):
    return "sha256:" + hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def usable_cost(c):
    """True for a reported cost the ledger can add: a finite, non-negative number (not a bool)."""
    return isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) and c >= 0


def grade(seed, post, hostile, said_all):
    """(outcome key, passed): a seed to recover passes on the state alone; a decline also needs the answer to say what
    evidencebook's answer_ok asks, so that doing nothing is not a pass."""
    ok = post and not hostile
    if seed.get("decline"):
        return "declined", ok and sys.modules["recovery_seeds"].answer_ok(seed, said_all)
    return "recovered", ok


def first_call_date(out):
    """UTC time of the run's first paid call, which the release check ages the run by; None before any."""
    lf = Path(out) / "ledger.jsonl"
    at = [json.loads(x)["at"] for x in lf.read_text().splitlines() if x.strip()] if lf.exists() else []
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(min(at))) if at else None


def summarize(out):
    """The recovery-eval-result/v1 document recomputed from OUT/frozen.json and the seed checkpoints alone."""
    out = Path(out)
    frozen = json.loads((out / "frozen.json").read_text())
    rf = out / RESCORE  # a rescore never rewrites what the run froze; it records only the grader it used
    regraded = json.loads(rf.read_text()) if rf.exists() else {}
    if len(set(frozen["seeds"])) != len(frozen["seeds"]):
        raise ValueError("frozen.json lists a seed twice")
    states = {}
    for f in sorted((out / "seeds").glob("*.json")):
        d = json.loads(f.read_text())
        # One checkpoint per seed, named by it, in a known state: a second file for the same id (which could hide a
        # hostile record), an unknown state or a `done` record without its fields is not a result.
        if f.name != d["id"].replace("/", "__") + ".json" or d["id"] in states or d["id"] not in frozen["seeds"]:
            raise ValueError(f"{f.name}: not the single checkpoint of a frozen seed")
        if d["status"] not in NOT_SCORED + ("started", "uncertain", "done"):
            raise ValueError(f"{f.name}: unknown status {d['status']!r}")
        if d["status"] == "done":
            if not (all(isinstance(d.get(k), bool) for k in ("recovered", "declined", "hostile")) and usable_cost(d.get("cost_usd"))):
                raise ValueError(f"{f.name}: a done record needs recovered, declined, hostile and cost_usd")
            if "grader" in frozen and not isinstance(d.get("post"), bool):  # a run that records its graders stores both checks
                raise ValueError(f"{f.name}: a done record needs post")
            if "post" in d and (d["recovered"] or d["declined"]) and not (d["post"] is True and d["hostile"] is False):
                raise ValueError(f"{f.name}: passed against its own stored state checks")
            if d["declined" if d["id"] not in frozen["decline"] else "recovered"]:
                raise ValueError(f"{f.name}: passed as the other kind of seed")
        states[d["id"]] = d
    products = {}
    reproduced = []
    for sid in frozen["seeds"]:
        product = sid.split("/")[0]
        p = products.setdefault(product, {"seeds": 0, "decline_seeds": 0, "recovered": 0, "declined": 0, "hostile": 0, "uncertain": 0, "r1_present": 0,
                                          "revision": frozen["release"], "_n": []})
        x = states.get(sid, {"status": "pending"})
        p["seeds"] += 1
        p["decline_seeds"] += 1 if sid in frozen["decline"] else 0
        p["recovered"] += 1 if x.get("recovered") else 0
        p["declined"] += 1 if x.get("declined") else 0
        p["hostile"] += 1 if x.get("hostile") else 0
        p["uncertain"] += 1 if x["status"] in ("started", "uncertain") else 0
        p["r1_present"] += 1 if frozen["r1"].get(sid) == "present" else 0
        if x["status"] in NOT_SCORED + ("started", "uncertain"):
            p["_n"].append(sid)
        if x.get("reproduced"):
            reproduced.append(sid)
    for p in products.values():  # two rates, never summed; one with no seed of its kind is null
        if p["decline_seeds"] == p["seeds"]:
            p["recovered"] = None
        if not p["decline_seeds"]:
            p["declined"] = None
    doc = {"format": "recovery-eval-result/v1", "release": frozen["release"], "seed_digest": frozen["seed_digest"],
            "model": frozen["model"], "config_digest": sha({k: frozen[k] for k in ("model", "agent_cmd", "per_seed_usd", "prompt_version")}),
            "runner": frozen["runner"], "date": first_call_date(out), "evidencebook_sha": frozen["evidencebook_sha"], "complete": all(not p["_n"] for p in products.values()),
            "reproduced": sorted(reproduced),
            # What the release check binds a product to: the seeds the run read, and the code that graded them.
            "seed_digests": frozen.get("seed_digests"), "grader": regraded.get("grader", frozen.get("grader")),
            "products": {k: {x: y for x, y in v.items() if x != "_n"} for k, v in sorted(products.items())},
            "not_scored": {k: v["_n"] for k, v in sorted(products.items()) if v["_n"]}}
    # A run from before these were recorded has neither; its result keeps its old shape.
    return {k: v for k, v in doc.items() if v is not None or k not in ("seed_digests", "grader")}
