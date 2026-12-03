#!/usr/bin/env python3
"""Point the lab env file at the build a lab roll just deployed (evidence-network/loop#543).

    scripts/live_env_repoint.py repoint ENV_FILE

`lab.sh roll` ends with `$ASG_LIVE_ENV repoint <env file>`, the step that makes the daily run's own environment name the new
build. asg-agent-team-ethan's asg-live-env does that from a laptop over gcloud and refuses while a live run holds the lab,
so inside live_daily.sh (which holds LIVE_RUN and runs on the lab host) the roll is told to use this script instead
(ASG_LIVE_ENV). It rewrites the build variables roll names in LAB_REPOINT_KEYS (by default MESH_LLM_BIN, MESH_LLM_RUNTIME,
MESH_LLM_SRC, CAPSULES_BIN and CAPSULES_SRC; a staged dir with pay-lightning adds PAY_LIGHTNING_BIN, PAY_LIGHTNING_ARCHIVE,
PAY_LIGHTNING_SHA256 and PAY_LIGHTNING_SRC, loop#565) in ENV_FILE to the values roll exported (the staged dir's), keeping every other line and the file's
mode, after saving the old file as ENV_FILE.pre-<UTC time>. It then sources the new file in a fresh bash and compares the values
it reads; on any failure it puts the old file back and exits 1. On success it prints the backup's name. Nothing is started or paid.
"""
import os
import re
import shlex
import signal
import subprocess
import sys
import time

KEYS = ("MESH_LLM_BIN", "MESH_LLM_RUNTIME", "MESH_LLM_SRC", "CAPSULES_BIN", "CAPSULES_SRC")
PAY_KEYS = ("PAY_LIGHTNING_BIN", "PAY_LIGHTNING_ARCHIVE", "PAY_LIGHTNING_SHA256", "PAY_LIGHTNING_SRC")


def keys(env=os.environ):
    """The variables this roll moves: the list roll passes (LAB_REPOINT_KEYS), never an inherited value the roll did not set."""
    named = tuple(env.get("LAB_REPOINT_KEYS", "").split()) or KEYS
    unknown = [k for k in named if k not in KEYS + PAY_KEYS]
    if unknown or not set(KEYS) <= set(named):
        raise ValueError("LAB_REPOINT_KEYS must name " + ", ".join(KEYS) + " and only those or " + ", ".join(PAY_KEYS)
                         + (": not " + ", ".join(unknown) if unknown else ""))
    return named


def rewrite(text, want):
    lines, seen = text.split("\n"), set()
    for i, line in enumerate(lines):
        m = re.match(r"^(export\s+)?([A-Z_][A-Z0-9_]*)=", line)
        if m and m.group(2) in want:
            lines[i] = (m.group(1) or "") + m.group(2) + "=" + shlex.quote(want[m.group(2)])
            seen.add(m.group(2))
    text = "\n".join(lines)
    for k in want:
        if k not in seen:
            text = text.rstrip("\n") + "\nexport " + k + "=" + shlex.quote(want[k]) + "\n"
    return text


def default_signals():
    """The proof's bash must die on TERM even though this process ignores it while the new file is unproved."""
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.SIG_DFL)


def sourced(path, names=KEYS):
    """The values of `names` a fresh bash reads from the file."""
    # As live_daily.sh sources it (no -u there, but an unset name must read as a difference, and a failing source is a failure).
    script = "set -u; . " + shlex.quote(path) + " > /dev/null 2>&1 || exit 1; " + "; ".join(f'printf "%s\\n" "${{{k}-}}"' for k in names)
    r = subprocess.run(["bash", "-c", script], capture_output=True, timeout=60, preexec_fn=default_signals, env={k: v for k, v in os.environ.items() if k not in KEYS + PAY_KEYS})  # the roll's own exports must not mask the file
    out = r.stdout.decode("utf-8", "replace").split("\n")
    return dict(zip(names, out)) if r.returncode == 0 else {}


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
    old = open(path).read()
    mode = os.stat(path).st_mode & 0o777
    backup = path + ".pre-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    write_private(backup, old, mode)
    tmp = path + ".repoint.tmp"
    write_private(tmp, rewrite(old, want), mode)
    # From the replace to the proof, a signal must not leave a new file nobody proved: it is held until the file is proved or put back.
    held = {sig: signal.signal(sig, signal.SIG_IGN) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        os.replace(tmp, path)
        try:
            got = sourced(path, names)
        except Exception:  # a hung or broken proof is a failed proof, whatever it raised
            got = {}
        bad = [k for k in names if got.get(k) != want[k]]
        if bad:
            os.replace(backup, path)  # the old file, as it was
            sys.stderr.write("live_env_repoint: sourcing the new file reads another " + ", ".join(bad) + "; the old file is back\n")
            return 1
        # The line `lab.sh roll` keeps (repoint.out) for a person when a later proof fails, as asg-live-env prints its own;
        # printed before the signals come back, so a TERM cannot land between the new file and the line that names it.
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
