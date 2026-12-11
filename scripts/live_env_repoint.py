#!/usr/bin/env python3
"""Point the lab env file at the build a lab roll just deployed (evidence-network/loop#543).

    scripts/live_env_repoint.py repoint ENV_FILE

`lab.sh roll` ends with `$ASG_LIVE_ENV repoint <env file>`, the step that makes the daily run's own environment name the new
build. asg-agent-team-ethan's asg-live-env does that from a laptop over gcloud and refuses while a live run holds the lab,
so inside live_daily.sh (which holds LIVE_RUN and runs on the lab host) the roll is told to use this script instead
(ASG_LIVE_ENV). It writes the build variables roll names in LAB_REPOINT_KEYS (by default MESH_LLM_BIN, MESH_LLM_RUNTIME,
MESH_LLM_SRC, CAPSULES_BIN and CAPSULES_SRC; a staged dir with pay-lightning adds PAY_LIGHTNING_BIN, PAY_LIGHTNING_ARCHIVE,
PAY_LIGHTNING_SHA256 and PAY_LIGHTNING_SRC, loop#565), as roll exported them (the staged dir's), into one marked block at
the end of ENV_FILE. The block is the only thing it edits: every other line stays as it is, and the block, being last, wins.

Before the new file takes ENV_FILE's place it is proved: every path it names is readable and of the right kind; a fresh bash
reads each moved variable as the roll set it; no other variable still points into the build being replaced (one derived
earlier in the file from a moved one would), and none reads differently than before. A file that fails the proof is dropped
and ENV_FILE is not touched (exit 1). On success the old file is kept as ENV_FILE.pre-<UTC time>, with the same mode, and its
name is printed. Nothing is started or paid.
"""
import hashlib
import os
import re
import shlex
import signal
import subprocess
import sys
import time

KEYS = ("MESH_LLM_BIN", "MESH_LLM_RUNTIME", "MESH_LLM_SRC", "CAPSULES_BIN", "CAPSULES_SRC")
PAY_KEYS = ("PAY_LIGHTNING_BIN", "PAY_LIGHTNING_ARCHIVE", "PAY_LIGHTNING_SHA256", "PAY_LIGHTNING_SRC")
DIR_KEYS = ("MESH_LLM_RUNTIME", "MESH_LLM_SRC", "CAPSULES_SRC", "PAY_LIGHTNING_SRC")
BEGIN = "# >>> lab roll: the deployed build (the next roll replaces this block) >>>"
END = "# <<< lab roll <<<"


def keys(env=os.environ):
    """The variables this roll moves: the list roll passes (LAB_REPOINT_KEYS), never an inherited value the roll did not set."""
    named = tuple(env.get("LAB_REPOINT_KEYS", "").split()) or KEYS
    unknown = [k for k in named if k not in KEYS + PAY_KEYS]
    if unknown or not set(KEYS) <= set(named):
        raise ValueError("LAB_REPOINT_KEYS must name " + ", ".join(KEYS) + " and only those or " + ", ".join(PAY_KEYS)
                         + (": not " + ", ".join(unknown) if unknown else ""))
    return named


def rewrite(text, want):
    """`text` with the roll's block last, holding what the earlier block held and `want` over it. No other line changes."""
    kept, block, inside = [], {}, False
    for line in text.split("\n"):
        if line == BEGIN and not inside:
            inside = True
        elif line == END and inside:
            inside = False
        elif inside:
            words = shlex.split(line)
            if len(words) != 2 or words[0] != "export" or "=" not in words[1]:
                raise ValueError("the roll's block holds a line the roll did not write")
            name, value = words[1].split("=", 1)
            block[name] = value
        else:
            kept.append(line)
    if inside:
        raise ValueError("the roll's block has no end line")
    block.update(want)
    body = "".join(f"export {k}={shlex.quote(v)}\n" for k, v in block.items())
    return "\n".join(kept).rstrip("\n") + "\n" + BEGIN + "\n" + body + END + "\n"


def unusable(want):
    """The moved names whose path this user cannot read as its kind, or whose digest is not the archive's."""
    bad = []
    for k, v in want.items():
        if k == "PAY_LIGHTNING_SHA256":
            continue
        if k in DIR_KEYS:
            ok = os.path.isdir(v) and os.access(v, os.R_OK | os.X_OK)
        else:
            ok = os.path.isfile(v) and os.access(v, os.R_OK)
        if not ok:
            bad.append(k)
    archive = want.get("PAY_LIGHTNING_ARCHIVE")
    if "PAY_LIGHTNING_SHA256" in want and archive and "PAY_LIGHTNING_ARCHIVE" not in bad:
        with open(archive, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() != want["PAY_LIGHTNING_SHA256"]:
                bad.append("PAY_LIGHTNING_SHA256")
    return bad


def default_signals():
    """The proof's bash must die on TERM whatever this process does with it."""
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.SIG_DFL)


def sourced(path, live):
    """Every variable a fresh bash holds after reading the file (`set -a`: a plain assignment counts too); None when it fails."""
    # Only what a login gives, and LOOP_LIVE_ENV as the daily run has it when it reads the file (`live`): a value this process
    # inherited from the old file must not hide that the new one lost it (loop#565).
    clean = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LOGNAME") if k in os.environ}
    clean["LOOP_LIVE_ENV"] = live
    script = "set -a; . " + shlex.quote(os.path.abspath(path)) + " > /dev/null 2>&1 || exit 1; env -0"
    r = subprocess.run(["bash", "-c", script], capture_output=True, timeout=60, preexec_fn=default_signals, env=clean)
    if r.returncode != 0:
        return None
    pairs = (e.split("=", 1) for e in r.stdout.decode("utf-8", "replace").split("\0") if "=" in e)
    return {k: v for k, v in pairs if k not in ("_", "SHLVL", "PWD", "OLDPWD")}


def replaced(before, want):
    """The paths of the build the roll replaces: each moved path's old value, and the old staged dir (it holds stage's marker)."""
    old = {before[k] for k, v in want.items() if k != "PAY_LIGHTNING_SHA256" and before.get(k) and before[k] != v}
    for k in ("MESH_LLM_BIN", "CAPSULES_BIN"):
        d = os.path.dirname(before.get(k, ""))
        if k in want and d != os.path.dirname(want[k]) and os.path.isfile(os.path.join(d, ".asg-lab-rebuild")):
            old.add(d)
    return old


def points_into(value, paths):
    """Whether `value`, or an entry of it (a PATH list, an option's argument), is one of `paths` or lies under one, as paths."""
    gone = [os.path.realpath(p) for p in paths]
    for entry in [value, *value.split(":"), *re.split(r"[:=\s]+", value)]:
        if entry.startswith("/"):
            e = os.path.realpath(entry)
            if any(e == p or e.startswith(p + os.sep) for p in gone):
                return True
    return False


def disproved(old, new, want, live):
    """Why the file at `new` may not replace the one at `old`, or "" when it may."""
    try:
        before, after = sourced(old, live), sourced(new, live)
    except Exception:  # a hung or broken proof is a failed proof, whatever it raised
        return "the env file could not be sourced"
    if before is None or after is None:
        return "the env file could not be sourced"
    wrong = [k for k, v in want.items() if after.get(k) != v]
    if wrong:
        return "sourcing the new file reads another " + ", ".join(wrong)
    gone = replaced(before, want)
    stale = sorted(k for k, v in after.items() if k not in want and points_into(v, gone))
    if stale:
        return "still pointing into the build the roll replaces: " + ", ".join(stale)
    lost = sorted(k for k in set(before) | set(after) if k not in want and before.get(k) != after.get(k))
    return "the new file would also change " + ", ".join(lost) if lost else ""


def write_private(path, text, mode):
    """A new file that is never readable by more than its final mode, not even before its content is written."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), mode)
        f.write(text)


def repoint(path, env=os.environ):
    try:
        names = keys(env)
    except ValueError as e:
        sys.stderr.write(f"live_env_repoint: {e}\n")
        return 2
    want = {k: env.get(k, "") for k in names}
    missing = [k for k, v in want.items() if not v]
    if missing:
        sys.stderr.write("live_env_repoint: the roll did not export " + ", ".join(missing) + "\n")
        return 1
    bad = unusable(want)
    if bad:
        sys.stderr.write("live_env_repoint: not readable as staged: " + ", ".join(bad) + "; the env file is unchanged\n")
        return 1
    old = open(path).read()
    mode = os.stat(path).st_mode & 0o777
    tmp = path + ".repoint.tmp"
    try:
        text = rewrite(old, want)
    except ValueError as e:
        sys.stderr.write(f"live_env_repoint: {e}; the env file is unchanged\n")
        return 1
    write_private(tmp, text, mode)
    # The daily run reads the file with LOOP_LIVE_ENV holding the string it was started with, which is what roll passes here.
    why = disproved(path, tmp, want, env.get("LOOP_LIVE_ENV") or path)
    if why:
        os.unlink(tmp)
        sys.stderr.write(f"live_env_repoint: {why}; the env file is unchanged\n")
        return 1
    backup = path + ".pre-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    write_private(backup, old, mode)
    # A signal must not land between the new file and the line that names the old one: `lab.sh roll` keeps that line (repoint.out)
    # for a person when a later proof fails, as asg-live-env prints its own.
    held = {sig: signal.signal(sig, signal.SIG_IGN) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        os.replace(tmp, path)
        print(f"live_env_repoint: {path} now names the staged build (previous file: {backup})", flush=True)
        print(f"rollback: mv {shlex.quote(backup)} {shlex.quote(path)}", flush=True)
    finally:
        for sig, h in held.items():
            signal.signal(sig, h)
    return 0


def main(argv):
    if len(argv) != 3 or argv[1] != "repoint":
        sys.stderr.write(__doc__)
        return 2
    try:
        return repoint(argv[2])
    except OSError as e:
        sys.stderr.write(f"live_env_repoint: {e}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
