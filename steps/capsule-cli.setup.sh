#!/usr/bin/env bash
# Install the capsule-cli commit the run resolved (versions.lock's `capsule-cli` row floats on main) as `capsule-cli`, whose `capsulectl verify --history` checks the
# history_card/1 a commitment staples (steps 03 and 12, scripts/staple_verify.py; loop#401):
#
#   steps/capsule-cli.setup.sh
#
# Built from that commit with the release's own flags (scripts/release-build.sh: CGO off, -trimpath, no VCS stamp,
# the version v0.0.0-main.<12 hex> and commit injected), for this host. Needs git and go (the version the tag's go.mod names, or newer).
# Installs to ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/capsule-cli/bin/capsulectl, a different file from the
# capsulectl steps/12-join.setup.sh builds from the evidencebook pin, with capsule-cli.built-from naming the tag
# and commit. A binary already built at this commit is kept.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
dest="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/capsule-cli/bin"
# shellcheck source=steps/deps.sh
ROOT="$root"; . "$root/steps/deps.sh"
read -r repo tag < <(dep capsule-cli) || exit 1
[ -n "${tag:-}" ] || { echo "capsule-cli.setup: capsule-cli is not pinned in versions.lock" >&2; exit 1; }
# A build whose --version does not name the commit it was built from (one made before the -X flags below named the right package) is rebuilt.
if [ -x "$dest/capsulectl" ] && [ "$(cut -d' ' -f1,2 "$dest/capsule-cli.built-from" 2>/dev/null)" = "$repo $tag" ] && \
   "$dest/capsulectl" --version 2>&1 | grep -qF "(commit $(cut -d' ' -f3 "$dest/capsule-cli.built-from"))"; then
  echo "capsule-cli.setup: $repo $tag already in $dest" >&2
  exit 0
fi
command -v git >/dev/null || { echo "capsule-cli.setup: git is not installed" >&2; exit 1; }
command -v go >/dev/null || { echo "capsule-cli.setup: go is not installed" >&2; exit 1; }
src="$(mktemp -d)"
trap 'rm -rf "$src"' EXIT
fetch_dep "$repo" "$tag" "$src/repo" || exit 1
commit="$(git -C "$src/repo" rev-parse HEAD)"
version="$(dep_version "$tag")"
# The version and commit capsulectl reports live in the capsule-evidence core capsule-cli consumes since capsule-cli#869 (not in capsule-cli/cli, which a
# -X flag would silently miss, leaving "0.1.0-dev (commit unknown)").
pkg="github.com/action-state-group/capsule-evidence/capsulectl/cli"
mkdir -p "$dest"
(cd "$src/repo" && CGO_ENABLED=0 go build -trimpath -buildvcs=false \
  -ldflags "-s -w -buildid= -X $pkg.CLIVersion=$version -X $pkg.CLICommit=$commit" -o "$dest/capsulectl" ./cmd/capsulectl)
chmod 755 "$dest/capsulectl"
echo "$repo $tag $commit" >"$dest/capsule-cli.built-from"
"$dest/capsulectl" --version >&2
echo "capsule-cli.setup: $repo $tag ($commit) in $dest" >&2
