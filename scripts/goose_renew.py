#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Give the two Goose lab nodes new stores when their logs are in the older format (evidence-interop/3).

A log keeps the leaf format it started with, and a node whose log is in the older one cannot answer under
evidence-interop/3. lab/goose.sh calls this at the start of `run` and `pay`. Both nodes are renewed together, or neither:

1. Build a whole new home for each node beside homes/ (staged-<name>-<stamp>): a new store with the same two keys, the
   History card declared, the same mailbox files. Check both. Until here no home has changed.
2. Write renewing.json, the plan, in one atomic step.
3. Per node, rename homes/<name> to homes/<name>-before-interop-3, check it holds the files the plan lists at the same
   sizes, and rename the staged home into its place.
4. The nodes join again (goose.sh init), and `finish` turns the plan into renewed.json.

A call that finds renewing.json goes on from wherever the last one stopped, so an interruption at any point is safe. The
node ids and the published commitments stay, since the keys do. Nothing is deleted: the older home is kept whole, and its
profile then names its new place, so its store still opens (HOME=<that home> capsulectl-deal --profile <name>).

`report` says what `renew` would do and changes nothing; lab/goose-renew.mode, a file of this repository, chooses. `renew`
does nothing while the installed tools still start logs in the older format, or on stores already in the new one.

Exit: 0 nothing to do, or a report; 10 the homes are new and the nodes must join again; 3 refused. --out gets {"mode",
"status", "lines"}. That goes into the public run record, so it names nodes and short file names, never a path.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

NAMES = ("goose-1", "goose-2")
KEPT = "-before-interop-3"
SEEDS = ("signing.seed", "checkpoint.seed")
PLAN, DONE = "renewing.json", "renewed.json"  # in the Goose lab directory
STAMP = "%Y-%m-%dT%H:%M:%SZ"


class Refused(Exception):
    pass


def write_atomic(path, text):
    """Replace path's content in one step, keeping its mode when it exists."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    if path.exists():
        shutil.copymode(path, tmp)
    os.replace(tmp, path)


def new_format(store):
    """Whether the store's logs say their leaf format; a log in the older format has no such member. Read from a private
    copy: opening the database itself, even read-only, can leave SQLite's -wal and -shm files beside it."""
    try:
        with tempfile.TemporaryDirectory() as t:
            for f in ("deal.db", "deal.db-wal"):
                if (store / f).is_file():
                    shutil.copyfile(store / f, Path(t) / f)
            db = sqlite3.connect(Path(t) / "deal.db")
            try:
                states = [json.loads(s) for (s,) in db.execute("SELECT state FROM cll_meta")]
            finally:
                db.close()
    except (sqlite3.Error, ValueError, OSError) as e:
        raise Refused(f"cannot read the store's log format ({type(e).__name__})") from None
    marked = {isinstance(s, dict) and "leaf" in s for s in states}
    if len(marked) != 1 or not all(isinstance(s, dict) for s in states):
        raise Refused("the store holds no log, or logs in both formats")
    return marked.pop()


def files(home):
    return {str(p.relative_to(home)): p.stat().st_size for p in sorted(home.rglob("*")) if p.is_file()}


def run(home, *args):
    env = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")}
    r = subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=120)
    if r.returncode != 0:
        print(r.stderr.strip(), file=sys.stderr)  # the lab host's own log; the public reason names the command only
        verb = " ".join(a for a in args[1:] if a in ("init", "standard-history", "declare"))
        raise Refused(f"`{Path(args[0]).name} {verb}` exited {r.returncode}")


def tools_start_new_logs(deal_tool):
    with tempfile.TemporaryDirectory() as t:
        run(Path(t), deal_tool, "--profile", "probe", "init", "--dir", Path(t) / "deal", "--no-witness")
        return new_format(Path(t) / "deal")


def profile(home, name):
    return home / ".config" / "capsule" / "profiles" / f"{name}.yaml"


def move_paths(home, name, old):
    """Make the profile in `home` name its files there, where it named them under `old`."""
    p = profile(home, name)
    text = p.read_text()
    if f"{old}/" in text:
        write_atomic(p, text.replace(f"{old}/", f"{home}/"))


def key_ids(home, name):
    """The two public key ids the profile trusts, signing then checkpoint."""
    return re.findall(r"^\s*- ([0-9a-f]{64})$", profile(home, name).read_text(), re.M)


def is_new(lab, name):
    """Whether the node's home holds a store in the new format; Refused when the home is not whole."""
    home = lab / "homes" / name
    missing = [s for s in SEEDS if not (home / "deal" / s).is_file() or (home / "deal" / s).stat().st_size == 0]
    if missing:
        raise Refused(f"{name}: no {' or '.join(missing)}")
    if not profile(home, name).is_file() or len(key_ids(home, name)) != 2:
        raise Refused(f"{name}: no profile {name} with its two key ids")
    try:
        return new_format(home / "deal")
    except Refused as e:
        raise Refused(f"{name}: {e}") from None


def stage(lab, name, deal_tool):
    """A whole new home for the node, checked, beside homes/; its directory name."""
    home = lab / "homes" / name
    staged = Path(tempfile.mkdtemp(prefix=f"staged-{name}-", dir=lab))  # mode 700
    run(staged, deal_tool, "--profile", name, "init", "--dir", staged / "deal", "--no-witness",
        "--signing-key-file", home / "deal" / SEEDS[0], "--checkpoint-key-file", home / "deal" / SEEDS[1])
    run(staged, deal_tool, "--profile", name, "standard-history", "declare", "--holder-kind", "person")
    for f in home.glob("mailbox.*"):
        shutil.copy2(f, staged / f.name)
    if key_ids(staged, name) != key_ids(home, name):
        raise Refused(f"{name}: the new store's key ids are not the old one's")
    if not new_format(staged / "deal") or not (staged / "deal" / "standard-history.json").is_file():
        raise Refused(f"{name}: the new store is not complete")
    return staged.name


def swap(lab, name, step):
    home, kept, staged = lab / "homes" / name, lab / "homes" / f"{name}{KEPT}", lab / step["staged"]
    if staged.is_dir():
        if home.is_dir():
            if kept.exists():
                raise Refused(f"{name}: both {name} and {kept.name} exist")
            home.rename(kept)
        if files(kept) != step["files"]:
            raise Refused(f"{name}: {kept.name} does not hold the files that were moved; the new store was not put in place")
        staged.rename(home)
    # After the check above, since this changes a file it lists; both do nothing when done already.
    move_paths(kept, name, home)
    move_paths(home, name, staged)
    return f"{name}: new store with the same keys in place; the older home is kept whole as {kept.name}"


def read_plan(lab):
    plan = json.loads((lab / PLAN).read_text())
    if set(plan) != set(NAMES) or not all(
            re.fullmatch(rf"staged-{n}-\w+", s["staged"]) and isinstance(s["files"], dict) for n, s in plan.items()):
        raise Refused(f"{PLAN} is not a plan for both nodes")
    return plan


def swap_both(lab, plan):
    lines = [swap(lab, name, plan[name]) for name in NAMES]
    if not all([is_new(lab, name) for name in NAMES]):
        raise Refused("a node's store is still in the older format after the renewal")
    return lines


def read_since(path):
    since = json.loads(path.read_text())["since"]
    datetime.datetime.strptime(since, STAMP)
    return since


def count_since(lab, since):
    """`since`, or when the nodes last got new stores if that is later: those hold no earlier deal."""
    f = Path(lab) / DONE
    return max(since, read_since(f)) if f.is_file() else since


def renew(lab, mode, deal_tool):
    """(status, lines). Status: nothing, waiting, would, renewed or refused."""
    lines = []
    try:
        if not os.access(deal_tool, os.X_OK):
            raise Refused(f"no {Path(deal_tool).name} among the installed tools")
        if (lab / PLAN).is_file():  # an earlier call stopped after it wrote the plan
            if mode == "report":
                return "would", ["go on with the renewal that stopped, then join again"]
            return "renewed", swap_both(lab, read_plan(lab))
        count_since(lab, "")  # a damaged renewed.json refuses here, never after a payment
        new = {name: is_new(lab, name) for name in NAMES}
        if all(new.values()):
            return "nothing", ["both stores are already in the new format; nothing to do"]
        if any(new.values()):
            # One settlement count serves both nodes (step 06), so their stores must start together.
            raise Refused("one node's store is in the new format and the other's is not")
        for name in NAMES:
            if (lab / "homes" / f"{name}{KEPT}").exists():
                raise Refused(f"{name}: {name}{KEPT} exists beside a store in the older format")
            held = files(lab / "homes" / name)
            lines += [f"{name}: build a new home whose store has the same signing and checkpoint keys",
                      f"{name}: move the present home ({len(held)} files, {sum(held.values())} bytes) to {name}{KEPT}; nothing is deleted",
                      f"{name}: put the new home in its place, then join again"]
        if not tools_start_new_logs(deal_tool):
            return "waiting", ["the installed tools still start logs in the older format, so nothing is done yet; later:"] + lines
        if mode == "report":
            return "would", lines
        lines = []  # that was the plan; a refusal from here names only its reason
        staged = {name: stage(lab, name, deal_tool) for name in NAMES}
        plan = {name: {"staged": staged[name], "files": files(lab / "homes" / name)} for name in NAMES}
        write_atomic(lab / PLAN, json.dumps(plan, indent=2, sort_keys=True) + "\n")
        return "renewed", swap_both(lab, plan)
    except (Refused, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as e:
        # Only a Refused message is written for the public record; another error may name the lab host's paths.
        why = str(e) if isinstance(e, Refused) else type(e).__name__
        print(f"goose_renew: {type(e).__name__}: {e}", file=sys.stderr)
        return "refused", lines + [why]


def finish(lab):
    """The nodes joined again: their settlement count starts now, and the plan is done."""
    write_atomic(lab / DONE, json.dumps({"since": datetime.datetime.now(datetime.timezone.utc).strftime(STAMP)}) + "\n")
    (lab / PLAN).rename(lab / f"{PLAN}.done")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("report", "renew", "finish"))
    ap.add_argument("--lab", type=Path, required=True, help="the Goose lab directory ($LAB_DIR/goose)")
    ap.add_argument("--tools", type=Path, required=True, help="where the loop's tools are installed (LOOP_TOOLS)")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "finish":
        finish(a.lab)
        return 0
    status, lines = renew(a.lab, a.cmd, a.tools / "goose" / "bin" / "capsulectl-deal")
    if a.out:
        write_atomic(a.out, json.dumps({"mode": a.cmd, "status": status, "lines": lines}, indent=2) + "\n")
    print(f"goose stores: {a.cmd}: {status}", *lines, sep="\n  ")
    return {"renewed": 10, "refused": 3}.get(status, 0)


if __name__ == "__main__":
    sys.exit(main())
