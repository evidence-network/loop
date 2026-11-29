#!/usr/bin/env python3
"""Helpers of `lab/lab.sh roll` (loop#535): what the shell script would otherwise parse with sed.

  paths  --launcher F --config F      print the node's current mesh-llm binary, native runtimes dir (or "-") and capsules
                                      plugin binary, one per line, read from its saved launcher and config.toml
  apply  --launcher F --config F --mesh B --runtime D --capsules B
                                      point the saved launcher and config at the staged build, nothing else changed (roles,
                                      model, share, Nostr and twin settings stay as `start` wrote them)
  policy                              stdin: a pay-lightning `control` answer; print {"mode", "daily_budget_msat"} as JSON
  same   A B                          exit 0 when two policy files agree on mode and daily budget
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

# bash's printf %q writes a path as a run of plain characters and backslash escapes.
TOKEN = r"((?:\\.|[^\s\\])+)"
BIN_RE = re.compile(TOKEN + r" serve ")
RUNTIME_RE = re.compile(r"(MESH_LLM_NATIVE_RUNTIME_BUNDLE_DIR=)" + TOKEN)
COMMAND_RE = re.compile(r'^command = "([^"\n]*)"', re.M)  # no `$`: tests/test_trailing_newline.py bans `$`-anchored match and search
SAFE = re.compile(r"/[A-Za-z0-9._/-]+")  # used with fullmatch


def unescape(s):
    return re.sub(r"\\(.)", r"\1", s)


def exec_line(text):
    """The one `exec env ...` line of a launcher."""
    lines = [l for l in text.split("\n") if l.startswith("exec env ")]
    if len(lines) != 1:
        raise SystemExit(f"roll.py: the launcher has {len(lines)} exec lines, expected one")
    return lines[0]


def paths(launcher, config):
    line = exec_line(Path(launcher).read_text())
    m = BIN_RE.search(line)
    if not m:
        raise SystemExit("roll.py: no mesh-llm binary before `serve` in the launcher")
    rt = RUNTIME_RE.search(line)
    c = COMMAND_RE.search(Path(config).read_text())
    if not c:
        raise SystemExit("roll.py: no plugin command in config.toml")
    return unescape(m.group(1)), unescape(rt.group(2)) if rt else "-", c.group(1)


def write_atomic(path, text):
    mode = os.stat(path).st_mode & 0o777
    tmp = path + ".roll.tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def apply(launcher, config, mesh, runtime, capsules):
    for p in (mesh, runtime, capsules):
        if not SAFE.fullmatch(p):
            raise SystemExit(f"roll.py: {p!r} is not an absolute path of [A-Za-z0-9._/-]")
    text = Path(launcher).read_text()
    line = exec_line(text)
    new = BIN_RE.sub(lambda m: mesh + " serve ", line, count=1)
    if RUNTIME_RE.search(new):
        new = RUNTIME_RE.sub(lambda m: m.group(1) + runtime, new, count=1)
    else:
        new = new.replace(" env -u CAPSULES_PEER_KEYS ", f" env -u CAPSULES_PEER_KEYS MESH_LLM_NATIVE_RUNTIME_BUNDLE_DIR={runtime} ", 1)
    ctext = Path(config).read_text()
    if not COMMAND_RE.search(ctext):
        raise SystemExit("roll.py: no plugin command in config.toml")
    write_atomic(launcher, text.replace(line, new, 1))
    write_atomic(config, COMMAND_RE.sub(lambda m: f'command = "{capsules}"', ctext, count=1))


def find_policy(v):
    """The first object with a `mode` key, at any depth; a string field that holds JSON is looked into too."""
    if isinstance(v, dict):
        if "mode" in v:
            return v
        children = list(v.values())
    elif isinstance(v, list):
        children = v
    elif isinstance(v, str):
        try:
            return find_policy(json.loads(v))
        except ValueError:
            return None
    else:
        return None
    for c in children:
        r = find_policy(c)
        if r is not None:
            return r
    return None


def policy(text):
    try:
        p = find_policy(json.loads(text))
    except ValueError:
        p = None
    if p is None or not isinstance(p.get("mode"), str):
        raise SystemExit("roll.py: the answer holds no policy with a mode")
    b = p.get("daily_budget_msat")
    if b is not None and (not isinstance(b, int) or isinstance(b, bool)):
        raise SystemExit("roll.py: daily_budget_msat is not an integer")
    return {"mode": p["mode"], "daily_budget_msat": b}


def main(argv):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("paths", "apply"):
        s = sub.add_parser(name)
        s.add_argument("--launcher", required=True)
        s.add_argument("--config", required=True)
        if name == "apply":
            s.add_argument("--mesh", required=True)
            s.add_argument("--runtime", required=True)
            s.add_argument("--capsules", required=True)
    sub.add_parser("policy")
    s = sub.add_parser("same")
    s.add_argument("a")
    s.add_argument("b")
    a = ap.parse_args(argv)
    if a.cmd == "paths":
        print("\n".join(paths(a.launcher, a.config)))
    elif a.cmd == "apply":
        apply(a.launcher, a.config, a.mesh, a.runtime, a.capsules)
    elif a.cmd == "policy":
        print(json.dumps(policy(sys.stdin.read()), sort_keys=True))
    else:
        sys.exit(0 if json.loads(Path(a.a).read_text()) == json.loads(Path(a.b).read_text()) else 1)


if __name__ == "__main__":
    main(sys.argv[1:])
