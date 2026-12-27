"""Which capsulectl checks an answer, by the interop version of the request it answers.

The books on main speak evidence-interop/3 only once evidencebook#3289 is merged. A lab node whose log predates it goes on
answering under /0 or /1, and so do the findings this repository keeps. Those answers are checked by one released pair, capsulectl
and capsulectl-book of the `older-reader` row in versions.lock, installed into $LOOP_TOOLS/reader by steps/older-reader.setup.sh
and used only while each file has the sha256 steps/older-reader.sha256 lists. Every finding with an answer it read says so
(sentence()). The row and this file go when no lab node and no kept finding a test reads answers under /0 or /1.
"""
import functools
import hashlib
import os
import sys
from pathlib import Path
from typing import NamedTuple

import finding

sys.path.insert(1, str(Path(__file__).resolve().parent.parent / "scripts"))
import get_release_tools as grt  # noqa: E402

PROFILES = ("evidence-interop/0", "evidence-interop/1")
ROW = "older-reader"
DIGESTS = Path(__file__).resolve().parent / "older-reader.sha256"
# The older versions whose answers the fixed reader checked: `used` since the last finding, which sentence() empties, and `seen`
# since step 08 began to judge a step again, which it reads whether or not that judge wrote a finding.
used, seen = set(), set()
# The nodes whose answers those were, for the run's line to name (loop#765); None where the caller cannot tell which.
used_nodes, seen_nodes = set(), set()


class Missing(SystemExit):
    """A reader is not installed. Uncaught it stops a step with its message, as any missing tool does."""


class Reader(NamedTuple):
    core: Path     # capsulectl
    plugins: str   # its plugin directory
    profile: str   # the older version it is the fixed reader of, else ""

    def checks(self, node=None):
        """Say that this reader now checks an answer of `node`; called where the answer is handed to it, not where it is
        chosen."""
        if self.profile:
            used.add(self.profile)
            seen.add(self.profile)
            used_nodes.add(node)
            seen_nodes.add(node)


def directory():
    return Path(os.environ.get("LOOP_TOOLS") or Path.home() / ".cache/evidence-network-loop") / "reader"


def wanted(suffix, digests=None):
    """{tool: (asset name, sha256)} for this platform; ValueError names what the list lacks."""
    digests = Path(digests or DIGESTS)
    listed = grt.sums(digests.read_text(encoding="utf-8"))
    out = {}
    for tool in grt.TOOLS:
        names = [n for n in listed if n.startswith(f"{tool}-v") and n.endswith(f"-{suffix}")]
        if len(names) != 1:
            raise ValueError(f"{digests.name} lists {len(names)} {tool} binaries for {suffix}, not one")
        out[tool] = (names[0], listed[names[0]])
    return out


@functools.lru_cache(maxsize=None)
def _sha256(path, *file_state):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def runs(path):
    return Path(path).is_file() and os.access(path, os.X_OK)


def has_digest(path, digest):
    """Whether the file is there with these bytes; it is read again only when it changed."""
    try:
        s = os.stat(path)
        return _sha256(str(path), s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) == digest
    except OSError:
        return False


def choose(capsulectl, profile):
    """The Reader of an answer to a request under `profile`; None, a request that names none, is evidence-interop/0. Any version
    but the two older ones is the run's own tools' to judge. Missing when that reader is not installed."""
    profile = PROFILES[0] if profile is None else profile
    if profile not in PROFILES:
        r = Reader(Path(capsulectl), os.environ.get("CAPSULECTL_PLUGIN_ROOTS", str(Path(capsulectl).parent)), "")
        for f in (r.core, Path(r.plugins) / "capsulectl-book"):
            if not runs(f):
                raise Missing(f"no executable {f}: run steps/12-join.setup.sh")
        return r
    suffix = grt.platform_suffix()
    if suffix is None:
        raise Missing(f"no released capsulectl for this platform, which would check answers under {profile}")
    for tool, (_, digest) in wanted(suffix).items():
        if not runs(directory() / tool) or not has_digest(directory() / tool, digest):
            raise Missing(f"{directory() / tool}, which checks answers under {profile}, is not there, executable, with its listed sha256: "
                          "run steps/older-reader.setup.sh")
    return Reader(directory() / "capsulectl", str(directory()), profile)


def sentence(versions=None, nodes=None):
    """What a finding says of the fixed reader, for the versions it checked answers under; empty when it checked none. With no
    `versions`, those since the last finding (and their nodes), and the next one starts again."""
    if versions is None:
        versions, nodes = set(used), set(used_nodes)
        used.clear()
        used_nodes.clear()
    versions = sorted(versions)
    if not versions:
        return ""
    repo, ref = finding.need(ROW)
    # Named only when every answer's node is known: a partial list would read as the whole one.
    who = "" if not nodes or None in nodes else f", from {' and '.join(sorted(nodes))}"
    return f" Reader of the answers under {' and '.join(versions)}{who}: the fixed older one ({repo} {ref}), not the run's own capsulectl."
