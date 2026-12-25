"""Which capsulectl checks an answer, by the interop version it was made under.

The books on main speak evidence-interop/3 only once evidencebook#3289 is merged. A lab node whose log predates it goes on
answering under /0 or /1, and so do the findings this repository keeps. Those answers are checked by one released pair, capsulectl
and capsulectl-book of the `older-reader` row in versions.lock, installed into $LOOP_TOOLS/reader by steps/older-reader.setup.sh.
Every finding with an answer it checked says so (sentence()). The row and this file go when no lab node and no kept finding a
test reads answers under /0 or /1.
"""
import os
from pathlib import Path

import finding

PROFILES = ("evidence-interop/0", "evidence-interop/1")
ROW = "older-reader"
used = set()  # the versions the fixed reader was chosen for since the last sentence()


def directory():
    return Path(os.environ.get("LOOP_TOOLS") or Path.home() / ".cache/evidence-network-loop") / "reader"


def choose(capsulectl, profile):
    """(capsulectl, its plugin directory) that checks an answer to a request under `profile`; None, a request that names
    none, is evidence-interop/0. Any version but the two older ones is the run's own tools' to judge."""
    profile = PROFILES[0] if profile is None else profile
    if profile not in PROFILES:
        return Path(capsulectl), os.environ.get("CAPSULECTL_PLUGIN_ROOTS", str(Path(capsulectl).parent))
    tool = directory() / "capsulectl"
    for f in (tool, directory() / "capsulectl-book"):
        if not f.is_file():
            raise SystemExit(f"no {f}, which checks answers under {profile}: run steps/older-reader.setup.sh")
    used.add(profile)
    return tool, str(directory())


def sentence():
    """What the finding says of the fixed reader, empty when it checked nothing; the count starts again, so that a process
    writing two findings (step 08) does not carry one's into the other."""
    if not used:
        return ""
    versions = " and ".join(sorted(used))
    used.clear()
    repo, ref = finding.need(ROW)
    return f" Answers under {versions} were checked by the fixed older reader ({repo} {ref}), not by the run's own capsulectl."
