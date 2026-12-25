#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Give the two Goose lab nodes a new store when their log is in the older format (evidence-interop/3).

A log keeps the leaf format it started with, and a node whose log is in the older one cannot answer under
evidence-interop/3. lab/goose.sh calls this at the start of `run` and `pay`. Per node home it retires the capsulectl
profile, moves `deal` to `deal-before-interop-3`, and starts a new store with the same two keys, so the node id and the
published commitment stay. The old store is kept and still opens under the retired profile's name; nothing is deleted.

Modes: `report` says what it would do and changes nothing; `renew` does it. lab/goose-renew.mode, a file of this
repository, chooses. `renew` does nothing while the installed tools still start logs in the older format, and nothing on a
store already in the new one. It refuses, before it touches either node, unless both have both key files; and it starts no
new store unless the moved one holds the same files at the same sizes.

Exit: 0 nothing to do, or a report; 10 the stores are new and the nodes must join again (goose.sh init, then `finish`);
3 refused. --out gets {"mode", "status", "lines"}; it names files by node and short name only, since the run record is public.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

NAMES = ("goose-1", "goose-2")
KEPT = "deal-before-interop-3"
SEEDS = ("signing.seed", "checkpoint.seed")
RECORD = "renewed.json"  # in the Goose lab directory; count_since reads it


class Refused(Exception):
    pass


def new_format(store):
    """Whether every log in the store says its leaf format; a log in the older format says none."""
    # A plain read-only open of a WAL database leaves -wal and -shm files behind; immutable leaves nothing, and is right
    # while no write waits in the WAL (a node checkpoints it when it closes).
    wal = store / "deal.db-wal"
    how = "mode=ro" if wal.is_file() and wal.stat().st_size else "immutable=1"
    try:
        db = sqlite3.connect(f"file:{store / 'deal.db'}?{how}", uri=True)
        try:
            states = [json.loads(s) for (s,) in db.execute("SELECT state FROM cll_meta")]
        finally:
            db.close()
    except (sqlite3.Error, ValueError) as e:
        raise Refused(f"cannot read the store's log format ({type(e).__name__})") from None
    marked = [bool(s.get("leaf")) for s in states]
    if not marked or any(marked) != all(marked):
        raise Refused("the store holds no log, or logs in both formats")
    return marked[0]


def count_since(lab, since):
    """`since`, or when the nodes last got new stores if that is later: those hold no earlier deal."""
    f = Path(lab) / RECORD
    return max(since, json.loads(f.read_text())["since"]) if f.is_file() else since


def files(store):
    return {str(p.relative_to(store)): p.stat().st_size for p in sorted(store.rglob("*")) if p.is_file()}


def run(home, *args):
    env = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")}
    r = subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=120)
    if r.returncode != 0:
        print(r.stderr.strip(), file=sys.stderr)  # the lab host's own log; the public reason names the command only
        verb = " ".join(str(a) for a in args[1:] if a in ("profile", "retire", "init", "standard-history", "declare"))
        raise Refused(f"`{Path(args[0]).name} {verb}` exited {r.returncode}")


def tools_start_new_logs(deal_tool):
    with tempfile.TemporaryDirectory() as t:
        home = Path(t)
        run(home, deal_tool, "--profile", "probe", "init", "--dir", home / "deal", "--no-witness")
        return new_format(home / "deal")


def profiles(home):
    return home / ".config" / "capsule" / "profiles"


def state(home, name):
    """"new", "old" (nothing done yet), or "moved" (an earlier call stopped after the move)."""
    deal, kept = home / "deal", home / KEPT
    where = kept if kept.is_dir() and not deal.exists() else deal
    missing = [s for s in SEEDS if not (where / s).is_file() or (where / s).stat().st_size == 0]
    if missing:
        raise Refused(f"{name}: no {' or '.join(missing)} in {where.name}")
    try:
        fresh = new_format(where)
    except Refused as e:
        raise Refused(f"{name}: {e}") from None
    if where == kept:
        return "moved"
    if fresh and kept.is_dir() and not (deal / "standard-history.json").is_file():
        raise Refused(f"{name}: the new store was started but its History card was not declared")
    if fresh:
        return "new"
    if kept.exists():
        raise Refused(f"{name}: {KEPT} exists beside a store in the older format")
    if not (profiles(home) / f"{name}.yaml").is_file():
        raise Refused(f"{name}: no profile {name}")
    return "old"


def plan(home, name):
    n = files(home / "deal")
    return [f"{name}: retire the profile {name}",
            f"{name}: move deal ({len(n)} files, {sum(n.values())} bytes) to {KEPT}; nothing is deleted",
            f"{name}: start a new store in deal with the same signing and checkpoint keys, then join again"]


def key_lines(profile):
    """The profile's public key ids, in order (its trusted_keys lists)."""
    return [l.strip() for l in profile.read_text().splitlines() if l.strip().startswith("- ")]


def renew_node(home, name, ctl, deal_tool):
    deal, kept, live = home / "deal", home / KEPT, profiles(home) / f"{name}.yaml"
    manifest = home / f"{KEPT}.files.json"
    if state(home, name) == "old":
        if live.is_file():
            run(home, ctl, "profile", "retire", name)
        manifest.write_text(json.dumps(files(deal), indent=2, sort_keys=True) + "\n")
        deal.rename(kept)
    if not manifest.is_file() or json.loads(manifest.read_text()) != files(kept):
        raise Refused(f"{name}: {KEPT} does not hold the files that were moved; no new store was started")
    # The retired profile must open the store where it now is.
    retired = [p for p in profiles(home).glob(f"{name}-retired-*.yaml") if f"{deal}/" in p.read_text() or f"{kept}/" in p.read_text()]
    if len(retired) != 1:
        raise Refused(f"{name}: {len(retired)} retired profiles name the moved store, not one")
    retired[0].write_text(retired[0].read_text().replace(f"{deal}/", f"{kept}/"))
    run(home, deal_tool, "--profile", name, "init", "--dir", deal, "--no-witness",
        "--signing-key-file", kept / SEEDS[0], "--checkpoint-key-file", kept / SEEDS[1])
    run(home, deal_tool, "--profile", name, "standard-history", "declare", "--holder-kind", "person")
    if key_lines(live) != key_lines(retired[0]):
        raise Refused(f"{name}: the new store's key ids are not the old one's")
    if not new_format(deal):
        raise Refused(f"{name}: the new store's log is not in the new format")
    return f"{name}: new store started with the same keys; the old one is kept as {KEPT}"


def renew(lab, mode, ctl, deal_tool):
    """(status, lines). Status: nothing, waiting, would, renewed or refused."""
    homes = {n: lab / "homes" / n for n in NAMES}
    lines = []
    if not any(h.exists() for h in homes.values()):
        return "nothing", ["the nodes have no homes yet"]
    try:
        for tool in (ctl, deal_tool):
            if not os.access(tool, os.X_OK):
                raise Refused(f"no {Path(tool).name} among the installed tools")
        states = {n: state(h, n) for n, h in homes.items()}  # both, before either is touched
        todo = [n for n in NAMES if states[n] != "new"]
        if not todo:
            if (lab / RECORD).is_file() or not any((h / KEPT).is_dir() for h in homes.values()):
                return "nothing", ["both stores are already in the new format; nothing to do"]
            if mode == "report":
                return "would", ["both stores are new; the nodes would join again"]
            return "renewed", ["both stores are new; the nodes join again"]  # an earlier call stopped before `finish`
        for n in todo:
            lines += plan(homes[n], n) if states[n] == "old" else [f"{n}: moved already; start the new store"]
        if not tools_start_new_logs(deal_tool):
            return "waiting", ["the installed tools still start logs in the older format, so nothing is done yet; later:"] + lines
        if mode == "report":
            return "would", lines
        lines = []  # what was done, from here
        for n in todo:
            lines.append(renew_node(homes[n], n, ctl, deal_tool))
        return "renewed", lines
    except (Refused, OSError, ValueError, subprocess.TimeoutExpired) as e:
        # An OSError or a timeout may name the lab host's paths; the public line does not.
        why = str(e) if isinstance(e, Refused) else type(e).__name__
        print(f"goose_renew: {e}", file=sys.stderr)
        return "refused", lines + [why]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("report", "renew", "finish"))
    ap.add_argument("--lab", type=Path, required=True, help="the Goose lab directory ($LAB_DIR/goose)")
    ap.add_argument("--tools", type=Path, required=True, help="where the loop's tools are installed (LOOP_TOOLS)")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "finish":  # both nodes joined again: the wallets' settlement count starts here too
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        (a.lab / RECORD).write_text(json.dumps({"since": now}) + "\n")
        return 0
    status, lines = renew(a.lab, a.cmd, a.tools / "bin" / "capsulectl", a.tools / "goose" / "bin" / "capsulectl-deal")
    if a.out:
        a.out.write_text(json.dumps({"mode": a.cmd, "status": status, "lines": lines}, indent=2) + "\n")
    print(f"goose stores: {a.cmd}: {status}", *lines, sep="\n  ")
    return {"renewed": 10, "refused": 3}.get(status, 0)


if __name__ == "__main__":
    sys.exit(main())
