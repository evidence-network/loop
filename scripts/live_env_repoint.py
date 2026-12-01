#!/usr/bin/env python3
"""Point the lab env file at the build a lab roll just deployed (evidence-network/loop#543).

    scripts/live_env_repoint.py repoint ENV_FILE

`lab.sh roll` ends with `$ASG_LIVE_ENV repoint <env file>`, the step that makes the daily run's own environment name the new
build. asg-agent-team-ethan's asg-live-env does that from a laptop over gcloud and refuses while a live run holds the lab,
so inside live_daily.sh (which holds LIVE_RUN and runs on the lab host) the roll is told to use this script instead
(ASG_LIVE_ENV). It rewrites MESH_LLM_BIN, MESH_LLM_RUNTIME, MESH_LLM_SRC, CAPSULES_BIN and CAPSULES_SRC in ENV_FILE to the
values roll exported (the staged dir's), keeping every other line and the file's mode, after saving the old file as
ENV_FILE.pre-<UTC time>. It then sources the new file in a fresh bash and compares the five values it reads; on any
failure it puts the old file back and exits 1. On success it prints the backup's name. Nothing is started or paid.
"""
import os
import re
import shlex
import subprocess
import sys
import time

KEYS = ("MESH_LLM_BIN", "MESH_LLM_RUNTIME", "MESH_LLM_SRC", "CAPSULES_BIN", "CAPSULES_SRC")


def rewrite(text, want):
    lines, seen = text.split("\n"), set()
    for i, line in enumerate(lines):
        m = re.match(r"^(export\s+)?([A-Z_]+)=", line)
        if m and m.group(2) in want:
            lines[i] = (m.group(1) or "") + m.group(2) + "=" + shlex.quote(want[m.group(2)])
            seen.add(m.group(2))
    text = "\n".join(lines)
    for k in want:
        if k not in seen:
            text = text.rstrip("\n") + "\nexport " + k + "=" + shlex.quote(want[k]) + "\n"
    return text


def sourced(path):
    """The five values a fresh bash reads from the file."""
    script = ". " + shlex.quote(path) + " > /dev/null 2>&1; " + "; ".join(f'printf "%s\\n" "${{{k}-}}"' for k in KEYS)
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k not in KEYS})  # the roll's own exports must not mask the file
    return dict(zip(KEYS, r.stdout.split("\n")))


def repoint(path, env=os.environ):
    want = {k: env.get(k, "") for k in KEYS}
    missing = [k for k, v in want.items() if not v]
    if missing:
        sys.stderr.write("live_env_repoint: the roll did not export " + ", ".join(missing) + "\n")
        return 1
    old = open(path).read()
    mode = os.stat(path).st_mode & 0o777
    backup = path + ".pre-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    with open(backup, "w") as f:
        f.write(old)
    os.chmod(backup, mode)
    tmp = path + ".repoint.tmp"
    with open(tmp, "w") as f:
        f.write(rewrite(old, want))
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    got = sourced(path)
    bad = [k for k in KEYS if got.get(k) != want[k]]
    if bad:
        os.replace(backup, path)  # the old file, as it was
        sys.stderr.write("live_env_repoint: sourcing the new file reads another " + ", ".join(bad) + "; the old file is back\n")
        return 1
    print(f"live_env_repoint: {path} now names the staged build (previous file: {backup})")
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
