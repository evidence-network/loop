#!/usr/bin/env python3
"""Build a Rust step driver against the ASG crates' main checkouts instead of their crates.io releases.

Usage:
  rust_main_deps.py prepare --driver DIR --work DIR --crate NAME=PATH [--crate NAME=PATH ...]
  rust_main_deps.py check   --work DIR --crate NAME=PATH [--crate ...] [--require NAME ...] [--out FILE]

`prepare` makes WORK a run-local copy of the driver (steps/02-book.d, 05-deal.d, ledger-check.d) whose manifest names each
direct ASG dependency (capsule-evidence-store, checkpointed-local-log) by path to its checkout, and lists every crate as a
[patch.crates-io] entry so the crates that depend on one resolve to the checkout when their declared requirement admits
its version. The driver's committed Cargo.lock seeds WORK/Cargo.lock: third-party crates stay where they were and only
the ASG crates re-resolve.

A crate's own manifest decides what it builds with: evidencebook main asked for agent-action-capsule ^0.13 while that
repository's main is 0.15 (and does not compile against it), so the patch is not used and Cargo takes the 0.13 release,
the one evidencebook main itself built with. A version that fits is not enough: a repository's main can still carry its
last release's number and already build on a newer log crate. When a crate has such a checkout and another copy of a
crate the checkout builds on among its normal dependencies, the two would hand each other different types, so `prepare` takes that checkout out of
the patch and the crate keeps the release. `check` says which it was for every listed crate: it fails, naming the
crate, when the driver's own dependency on a --require crate is not its checkout (another crate's requirement may keep a
release of the same crate beside it); every copy is reported as `checkout` or `registry <version>` into --out (the build record the step's setup keeps beside the binary), so an older
release is on record and never a silent fallback.
Standard library only (cargo on PATH). Exit 0 = ok, 1 = refused.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

LINE = re.compile(r"^(?P<key>[A-Za-z0-9_-]+)\s*=\s*(?P<val>.+?)\s*\Z")
PACKAGE = re.compile(r'package\s*=\s*"([^"]+)"')


def rewrite(text, paths, seen):
    """`text` (a Cargo.toml) with each dependency line naming a crate of `paths` pointing at that path."""
    out, section = [], ""
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            section = s
        m = LINE.match(line)
        if m and section.endswith("dependencies]") and not s.startswith("#"):
            val = m["val"]
            pk = PACKAGE.search(val)
            crate = pk[1] if pk else m["key"]
            if crate in paths:
                if val.startswith("{"):
                    rest = re.sub(r'\bversion\s*=\s*"[^"]*"\s*,?\s*', "", val[1:])
                    rest = re.sub(r'\b(?:path|git|rev)\s*=\s*"[^"]*"\s*,?\s*', "", rest).strip()
                    rest = ("," + rest) if rest and not rest.startswith("}") else rest
                    body = f'{{ path = "{paths[crate]}"{rest if rest.startswith(",") else " " + rest if rest else " }"}'
                    line = f"{m['key']} = {body}"
                elif val.startswith('"'):
                    line = f'{m["key"]} = {{ path = "{paths[crate]}" }}'
                else:
                    raise SystemExit(f"rust_main_deps: cannot rewrite the dependency line: {line!r}")
                seen.add(crate)
        out.append(line)
    return "\n".join(out) + "\n"


def parse_crates(items):
    crates = {}
    for it in items:
        name, _, path = it.partition("=")
        if not name or not path or not Path(path).is_dir():
            raise SystemExit(f"rust_main_deps: --crate NAME=PATH wants a directory: {it!r}")
        crates[name] = str(Path(path).resolve())
    return crates


def prepare(driver, work, crates):
    driver, work = Path(driver), Path(work)
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(driver, work, ignore=shutil.ignore_patterns("target"))
    seen = set()
    manifest = work / "Cargo.toml"
    text = rewrite(manifest.read_text(), {k: v for k, v in crates.items() if k in manifest_deps(driver)}, seen)
    text += "\n# Run-local: the ASG crates at the commits this run resolved (steps/rust_main_deps.py).\n[patch.crates-io]\n"
    direct = [c for c in manifest_deps(driver) if c in crates]
    missing = [c for c in direct if c not in seen]
    if missing:
        raise SystemExit(f"rust_main_deps: {', '.join(missing)} is a dependency of {driver.name} the rewrite did not reach")
    patched = dict(crates)
    while True:
        manifest.write_text(text + "".join(f'{n} = {{ path = "{p}" }}\n' for n, p in sorted(patched.items())))
        split = {n: found for n, found in split_checkouts(metadata(work), patched).items() if n not in direct}
        if not split:
            return
        # A checkout that is itself taken out may be the only one that disagrees with the crates below it: judge those again
        # without it. Normal dependencies have no cycle, so one of these checkouts always has a user that stays.
        leaving = {co for co, _ in split.values()}
        first = {n: why for n, (_, users) in split.items() if (why := next((w for u, w in users.items() if u not in leaving), None))}
        for name, why in sorted(first.items()):
            print(f"rust_main_deps: {name} keeps its release: {why}", file=sys.stderr)
            del patched[name]
        # Resolve again from the driver's own lock, not from the one the dropped checkouts left.
        (work / "Cargo.lock").unlink(missing_ok=True)
        if (driver / "Cargo.lock").exists():
            shutil.copy(driver / "Cargo.lock", work / "Cargo.lock")


def metadata(work):
    p = subprocess.run(["cargo", "metadata", "--format-version", "1", "--manifest-path", str(Path(work) / "Cargo.toml")],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"rust_main_deps: cargo metadata failed: {p.stderr.strip()[-400:]}")
    return json.loads(p.stdout)


def is_checkout(pkg, path):
    return not pkg.get("source") and Path(pkg["manifest_path"]).resolve().parent == Path(path).resolve()


def split_checkouts(meta, crates):
    """{crate: (its package id, {user's package id: why})} for each checkout of `crates` that a crate uses beside another copy of a crate
    the checkout builds on. By id, since a user may be a release of the same crate.

    Normal dependencies only: a build or dev dependency shares no types with the code that is linked."""
    pkgs = {p["id"]: p for p in meta["packages"]}
    uses = {n["id"]: {d["pkg"] for d in n["deps"] if pkgs[d["pkg"]]["name"] in crates and any(k["kind"] is None for k in d["dep_kinds"])}
            for n in meta["resolve"]["nodes"]}
    split = {}
    for user, deps in uses.items():
        for co in deps:
            name = pkgs[co]["name"]
            if not is_checkout(pkgs[co], crates[name]):
                continue
            for mine in deps:
                for its in uses.get(co, ()):
                    if mine != its and pkgs[mine]["name"] == pkgs[its]["name"]:
                        split.setdefault(name, (co, {}))[1][user] = (
                            f"{pkgs[user]['name']} builds on {pkgs[mine]['name']} {pkgs[mine]['version']}, "
                            f"the checkout of {name} on {pkgs[its]['version']}")
    return split


def manifest_deps(driver):
    """The crates `driver` names, by package name: a renamed dependency counts as the crate it renames."""
    lines = (Path(driver) / "Cargo.toml").read_text().splitlines()
    return {pk[1] if (pk := PACKAGE.search(m["val"])) else m["key"] for line in lines if (m := LINE.match(line))}


def check(work, crates, require, out):
    meta = metadata(work)
    built, errs, by_id = {}, [], {}
    for pkg in meta["packages"]:
        name = pkg["name"]
        if name in crates:
            entry = {"version": pkg["version"], "source": "checkout" if is_checkout(pkg, crates[name]) else "registry"}
            built.setdefault(name, []).append(entry)
            by_id[pkg["id"]] = (name, entry)
    # The driver's own edges, by package id: the edge's name is the library's (or a rename), not the package's.
    root = next(n for n in meta["resolve"]["nodes"] if n["id"] == meta["resolve"]["root"])
    direct = [by_id[d["pkg"]] for d in root["deps"] if d["pkg"] in by_id]
    for name in crates:
        if name not in built:
            errs.append(f"{name} is not in the build's dependency graph")
    for name in require:
        mine = [entry for n, entry in direct if n == name]
        if not mine:
            errs.append(f"{name} is not a direct dependency of the driver")
        elif any(e["source"] != "checkout" for e in mine):
            errs.append(f"{name} did not resolve to its main checkout {crates[name]}: {mine}")
    if out:
        Path(out).write_text(json.dumps(built, indent=2, sort_keys=True) + "\n")
    for name, bs in sorted(built.items()):
        print(f"rust_main_deps: {name} " + ", ".join(f"{b['source']} {b['version']}" for b in bs), file=sys.stderr)
    for e in errs:
        print(f"rust_main_deps: {e}", file=sys.stderr)
    return 1 if errs else 0


def main(argv):
    ap = argparse.ArgumentParser(prog="rust_main_deps.py")
    ap.add_argument("cmd", choices=["prepare", "check"])
    ap.add_argument("--driver")
    ap.add_argument("--work", required=True)
    ap.add_argument("--crate", action="append", default=[])
    ap.add_argument("--require", action="append", default=[])
    ap.add_argument("--out")
    a = ap.parse_args(argv[1:])
    crates = parse_crates(a.crate)
    if a.cmd == "prepare":
        prepare(a.driver, a.work, crates)
        return 0
    return check(a.work, crates, a.require, a.out)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
