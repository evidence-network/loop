#!/usr/bin/env python3
"""Install the latest released capsulectl and capsulectl-book for join.sh: the published binaries, digest-checked.

Usage: get_release_tools.py [--dest DIR]      (default: ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/bin, where join.sh looks)

For a joiner (JOIN-LAB.md): no Go toolchain, no source build, and nothing to re-pin when a
release is published. It asks GitHub for evidencebook's releases, takes the one with the highest version number among those that
are neither a draft nor a pre-release and whose tag is `capsulectl/vX.Y.Z` (compared as numbers, so a backport published later does
not win), downloads that release's `capsulectl-<tag>-<os>-<arch>` and
`capsulectl-book-<tag>-<os>-<arch>` and its SHA256SUMS, refuses a binary whose sha256 is not in SHA256SUMS, and installs them as
DEST/capsulectl and DEST/capsulectl-book (mode 755, not group-writable: capsulectl refuses a plugin others can write), removing
the `capsulectl.built-from` and `capsulectl.viewer-built` stamps a source build of steps/12-join.setup.sh left there, which would
name a build these binaries are not. It waits for the `<bin>.setup.lock` flock a source build holds, so the two never interleave. Released tools carry no viewer build, so steps/11-report refuses them ("capsulectl.viewer-built
is missing ... run steps/11-report.setup.sh"). It prints
the two exports join.sh reads and the release it took. It stops with a message when the API cannot be reached, no release
qualifies, or the release has no binary for this platform (build from source then: the loop's own steps/12-join.setup.sh with a
LOOP_DEPS from scripts/resolve_deps.py, which needs Go). The loop's own runs do not use this: they float on main (VERSIONS.md).
The release's sigstore bundles are published beside the binaries for anyone who wants a stronger check than the digest list.
Standard library only. Exit 0 = installed, 1 = nothing installed (the reason is printed).
"""
import argparse
import contextlib
import hashlib
import json
import os
import platform
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

API = os.environ.get("LOOP_RELEASES_API", "https://api.github.com/repos/action-state-group/evidencebook/releases?per_page=100")
TAG = re.compile(r"^capsulectl/v\d+\.\d+\.\d+$")
TOOLS = ("capsulectl", "capsulectl-book")


def default_dest():
    """Where join.sh looks for capsulectl unless CAPSULECTL says otherwise: ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/bin."""
    return Path(os.environ.get("LOOP_TOOLS") or Path.home() / ".cache" / "evidence-network-loop") / "bin"


def platform_suffix():
    system = {"darwin": "darwin", "linux": "linux"}.get(sys.platform)
    machine = platform.machine().lower()
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(machine)
    if system is None or arch is None or (system == "darwin" and arch != "arm64"):
        return None
    return f"{system}-{arch}"


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "evidence-network-loop-get-release-tools"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def latest(releases):
    """The qualifying release (no draft, no pre-release, tag capsulectl/vX.Y.Z) with the highest version number, or None. The
    list's own order is not trusted: a backport published after a newer line would be listed first."""
    best = None
    for r in releases:
        if isinstance(r, dict) and not r.get("draft") and not r.get("prerelease") and TAG.fullmatch(str(r.get("tag_name", ""))):
            key = tuple(int(x) for x in r["tag_name"].rsplit("/v", 1)[1].split("."))
            if best is None or key > best[0]:
                best = (key, r)
    return best[1] if best else None


def sums(text):
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[1].lstrip("*")] = parts[0].lower()
    return out


def setup_lock_path(dest):
    """The flock file steps/12-join.setup.sh holds for a source build into the same bin directory: `<bin>.setup.lock` beside it, named
    from the resolved directory on both sides so a symlinked bin shares one lock."""
    return Path(os.path.realpath(dest)).with_name(Path(os.path.realpath(dest)).name + ".setup.lock")


@contextlib.contextmanager
def setup_lock(dest):
    """Wait for, then hold, the lock a source build into DEST holds, so an install cannot replace binaries between a build's start and
    its stamp (which would vouch for the released binaries as viewer-built). flock releases when the process exits, a crash included."""
    import fcntl  # not on Windows, where the platform check above stops the install with its own message first
    path = setup_lock_path(dest)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o644)
    except OSError as e:
        raise ValueError(f"cannot open the lock {path} that a source build into {dest} holds ({e}): nothing installed")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def install(dest, fetch=get, api=API, suffix=None):
    """(release tag, {tool: path}); ValueError says why nothing was installed."""
    suffix = suffix or platform_suffix()
    if suffix is None:
        raise ValueError(f"no released binary for this platform ({sys.platform} {platform.machine()}): build from source "
                         "(steps/12-join.setup.sh with a LOOP_DEPS from scripts/resolve_deps.py; it needs Go)")
    try:
        releases = json.loads(fetch(api))
    except (OSError, ValueError) as e:
        raise ValueError(f"cannot read the release list ({api}): {e}")
    rel = latest(releases)
    if rel is None:
        raise ValueError("no published capsulectl/vX.Y.Z release (neither a draft nor a pre-release) in the release list")
    tag = rel["tag_name"]
    version = tag.split("/", 1)[1]
    assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", []) if isinstance(a, dict)}
    names = {t: f"{t}-{version}-{suffix}" for t in TOOLS}
    missing = [n for n in (*names.values(), "SHA256SUMS") if n not in assets]
    if missing:
        raise ValueError(f"release {tag} has no {', '.join(missing)}: build from source (steps/12-join.setup.sh under a LOOP_DEPS)")
    expected = sums(fetch(assets["SHA256SUMS"]).decode("utf-8", "replace"))
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o755)
    got = {}
    for tool, name in names.items():
        data = fetch(assets[name], timeout=300)
        digest = hashlib.sha256(data).hexdigest()
        if expected.get(name) != digest:
            raise ValueError(f"{name}: sha256 {digest} is not the one in {tag}'s SHA256SUMS ({expected.get(name)}): nothing installed")
        got[tool] = data
    with setup_lock(dest):
        stamps = [dest / "capsulectl.built-from", dest / "capsulectl.viewer-built"]

        def drop_stamps():
            for stamp in stamps:
                stamp.unlink(missing_ok=True)

        staged, paths = {}, {}
        try:
            for tool, data in got.items():
                fd, staged[tool] = tempfile.mkstemp(dir=dest, prefix=f".{tool}.")
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                os.chmod(staged[tool], 0o755)
            drop_stamps()  # before the first replace: a replace that fails partway leaves no stamp vouching for a mixed set
            for tool, tmp in staged.items():
                os.replace(tmp, dest / tool)
                paths[tool] = dest / tool
        finally:
            for tmp in staged.values():
                Path(tmp).unlink(missing_ok=True)
        drop_stamps()  # and after the last: a build that stamped in between does not name these binaries
    return tag, paths


def main(argv):
    ap = argparse.ArgumentParser(prog="get_release_tools.py")
    ap.add_argument("--dest", default=str(default_dest()), help="where join.sh looks by default")
    a = ap.parse_args(argv[1:])
    try:
        tag, paths = install(a.dest)
    except ValueError as e:
        print(f"get_release_tools: {e}", file=sys.stderr)
        return 1
    print(f"get_release_tools: installed evidencebook {tag} into {a.dest}", file=sys.stderr)
    print(f"export CAPSULECTL={paths['capsulectl']}")
    print(f"export CAPSULECTL_PLUGIN_ROOTS={a.dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
