#!/usr/bin/env python3
"""Install the released capsulectl and capsulectl-book that check answers under evidence-interop/0 and /1 (steps/older_reader.py).

Usage: get_older_reader.py [--check] [--dest DIR]      (default: ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/reader)

The release is the `older-reader` row of versions.lock, and each file must have the sha256 steps/older-reader.sha256 lists: the
digests are kept here, so neither a branch nor a changed release can change the reader. Files already installed with those digests
are kept, with no network use. Standard library only. Exit 0 = installed, 1 = not (the reason is printed).
"""
import argparse
import hashlib
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "steps"), str(ROOT / "scripts")]
import finding  # noqa: E402
import get_release_tools as grt  # noqa: E402
import older_reader  # noqa: E402

# The tests of the scripts that call this one install a stand-in pair with their own list; the steps never read this variable.
DIGESTS = Path(os.environ.get("LOOP_OLDER_READER_DIGESTS") or older_reader.DIGESTS)


def fetched(url, fetch, tries=3, wait=5):
    for n in range(tries):
        try:
            return fetch(url, timeout=300)
        except OSError as e:
            if n == tries - 1:
                raise ValueError(f"cannot download {url}: {e}")
            time.sleep(wait * (n + 1))


def install(dest, fetch=grt.get, suffix=None, digests=DIGESTS, wait=5):
    """The tools written, none when every file was already in place; ValueError says why nothing was installed."""
    suffix = suffix or grt.platform_suffix()
    repo, tag = finding.need(older_reader.ROW)
    dest, want, data = Path(dest), older_reader.wanted(suffix, digests), {}
    for tool, (name, digest) in want.items():
        if older_reader.has_digest(dest / tool, digest):
            continue
        body = fetched(f"https://github.com/{repo}/releases/download/{tag}/{name}", fetch, wait=wait)
        got = hashlib.sha256(body).hexdigest()
        if got != digest:
            raise ValueError(f"{name} of {repo} {tag} has sha256 {got}, not the listed {digest}: nothing installed")
        data[tool] = body
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o755)  # capsulectl refuses a plugin others can write
    for tool, body in data.items():
        fd, tmp = tempfile.mkstemp(dir=dest, prefix=f".{tool}.")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(body)
            os.chmod(tmp, 0o755)
            os.replace(tmp, dest / tool)
        finally:
            Path(tmp).unlink(missing_ok=True)
    for tool in want:
        os.chmod(dest / tool, 0o755)
    return sorted(data)


def main(argv):
    ap = argparse.ArgumentParser(prog="get_older_reader.py")
    ap.add_argument("--dest", default=str(older_reader.directory()))
    ap.add_argument("--check", action="store_true", help="install nothing; exit 1 unless both files are there, executable, with their digests")
    a = ap.parse_args(argv[1:])
    if grt.platform_suffix() is None:  # everything else still works here; a step that meets an older answer says why it stops
        print("get_older_reader: no released binary for this platform: answers under the older versions cannot be checked here",
              file=sys.stderr)
        return 0
    if a.check:
        want = older_reader.wanted(grt.platform_suffix(), DIGESTS)
        return 0 if all(older_reader.has_digest(Path(a.dest) / t, d) and os.access(Path(a.dest) / t, os.X_OK)
                        for t, (_, d) in want.items()) else 1
    try:
        new = install(a.dest)
        repo, tag = finding.need(older_reader.ROW)
    except ValueError as e:
        print(f"get_older_reader: {e}", file=sys.stderr)
        return 1
    print(f"get_older_reader: {repo} {tag} {'installed' if new else 'already'} in {a.dest}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
