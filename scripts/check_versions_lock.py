#!/usr/bin/env python3
"""Check versions.lock: every row is a full commit SHA, a released version, or `main` on an ASG repository.

Usage: check_versions_lock.py [--fixed] [FILE]   (default: versions.lock; --fixed also refuses a floating row: release.lock)

One pin per line, `<name> <repository> <ref>`; blank lines and lines starting
with `#` are ignored. Refuses a ref that is not a full 40-hex commit SHA or a
release tag ending in a full version (`0.1.5`, `v0.1.0-rc23`,
`crates/evidencebook-v0.0.7`): a branch name or a short SHA moves or is
ambiguous, so a report run under it could not be rebuilt. The one exception is
`main`, or a branch prefix and `*` (`lab/asg-*`, the newest `lab/asg-YYYY-MM-DD`), on a repository of
an ASG-owned owner: a floating row, resolved to that branch's head commit at the start of each run
(scripts/resolve_deps.py), whose resolved SHA each run records. Also refuses a
malformed line or a repeated name. Standard library only.
Exit 0 = clean, 1 = refused.
"""
import re
import sys
from pathlib import Path

NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA = re.compile(r"^[0-9a-f]{40}$")
SHORT_SHA = re.compile(r"^[0-9a-fA-F]{4,39}$")
# A tag whose last part is a full MAJOR.MINOR.PATCH, with an optional
# pre-release; anything before it is the tag's prefix (`crates/evidencebook-`).
RELEASE = re.compile(r"^(?:[A-Za-z0-9_.-]+/)*(?:[A-Za-z0-9_.]+-)*v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?$")


FLOATING = "main"
# A floating row is `main`, or a branch-name prefix and `*` (`lab/asg-*`: the newest branch named <prefix><YYYY-MM-DD>).
# Only repositories of these owners float: ours (action-state-group), the Mesh-LLM organization's, and the fork the
# lab build branches live on (ethanyzhang).
FLOATING_OWNERS = ("action-state-group/", "Mesh-LLM/", "ethanyzhang/")
BRANCH_GLOB = re.compile(r"^[A-Za-z0-9._/-]*[A-Za-z0-9._-]-\*$")


def is_floating(ref):
    return ref == FLOATING or bool(BRANCH_GLOB.fullmatch(ref))


def check_ref(ref, repo=None):
    """None when ref is a pin; otherwise why not. A floating ref is a pin only on a repository of FLOATING_OWNERS."""
    if is_floating(ref):
        if repo is not None and repo.startswith(FLOATING_OWNERS):
            return None
        return f"{ref} floats, and only a repository of {', '.join(o + '*' for o in FLOATING_OWNERS)} may: pin a full commit SHA or a release"
    if SHA.fullmatch(ref):
        return None
    if SHORT_SHA.fullmatch(ref) and not ref.isdigit():
        return f"{ref} is a short or uppercase SHA: give the full 40-hex commit SHA"
    if RELEASE.fullmatch(ref):
        return None
    return f"{ref} is not a full commit SHA or a released version (a branch name moves)"


def check(text, fixed=False):
    errs, names = [], set()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 3:
            errs.append(f"line {n}: want `<name> <repository> <ref>`, got {line!r}")
            continue
        name, repo, ref = parts
        if not NAME.fullmatch(name):
            errs.append(f"line {n}: name {name!r} is not lowercase letters, digits and dashes")
        elif name in names:
            errs.append(f"line {n}: {name} is pinned twice")
        names.add(name)
        if not REPO.fullmatch(repo):
            errs.append(f"line {n}: {name}: repository {repo!r} is not <owner>/<repo>")
        why = check_ref(ref, repo)
        if fixed and is_floating(ref):
            why = f"{ref} floats, and this file holds fixed rows only (a release tag or a full commit)"
        if why:
            errs.append(f"line {n}: {name}: {why}")
    if not names and not errs:
        errs.append("no pins")
    return errs, len(names)


def main(argv):
    args = [a for a in argv[1:] if a != "--fixed"]
    fixed = len(args) != len(argv) - 1
    path = Path(args[0] if args else "versions.lock")
    try:
        errs, count = check(path.read_text(encoding="utf-8"), fixed)
    except OSError as e:
        print(e, file=sys.stderr)
        return 1
    for e in errs:
        print(f"{path}: {e}", file=sys.stderr)
    if errs:
        return 1
    print(f"{path}: {count} pin{'' if count == 1 else 's'} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
