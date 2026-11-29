#!/usr/bin/env bash
# Install what step 12 (Join) needs, exactly at its versions.lock pins:
# capsulectl (the core) and capsulectl-book (the book plugin), both built from
# source at the evidencebook tag they pin, with the release's own flags, so a
# host needs no release asset for its platform: capsulectl-book from ./cmd/capsulectl-book,
# and the core from the capsule-cli version that module's go.mod and go.sum
# lock. The binaries go to $LOOP_TOOLS/bin (default
# ~/.cache/evidence-network-loop/bin), where join.sh and steps/02-book and
# 12-join look for them, with capsulectl.built-from naming the tag and commit.
# The step also runs aac-go's cross_language binding on each binding record, which
# steps/01-seal.setup.sh installs; the step stops, and says so, when it is missing.
# Needs git and go (the version capsulectl/go.mod names, or a newer one); openssl 3
# and python3 come from the host.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
bin="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/bin"
mkdir -p "$bin"
# capsulectl refuses a plugin that others can write (the file or its directory). Under a
# umask of 002 (the Ubuntu default) go build and mkdir leave both group-writable, so the
# binaries and their directory are made go-w here, on every run, the early exit included.
tighten() { chmod go-w "$bin" "$(dirname "$bin")"; for f in "$bin/capsulectl" "$bin/capsulectl-book"; do [ -e "$f" ] && chmod 755 "$f"; done; return 0; }
tighten
# The capsule-cli whose `verify --history` checks the stapled history_card/1 (its own pin, built by its own script).
"$root/steps/capsule-cli.setup.sh"

# shellcheck source=steps/deps.sh
ROOT="$root"; . "$root/steps/deps.sh"
read -r core_repo core_tag < <(dep capsulectl)
read -r book_repo book_tag < <(dep capsulectl-book)
read -r cli_repo cli_sha < <(dep capsule-cli)
[ -n "${core_tag:-}" ] && [ -n "${book_tag:-}" ] || { echo "12-join.setup: capsulectl or capsulectl-book is not pinned" >&2; exit 1; }
# Both come from one evidencebook commit: the plugin embeds the core it is built against.
[ "$core_repo $core_tag" = "$book_repo $book_tag" ] || {
  echo "12-join.setup: capsulectl ($core_repo $core_tag) and capsulectl-book ($book_repo $book_tag) must resolve to the same commit" >&2; exit 1; }
# Built already at this commit and capsule-cli commit (steps/02-book.setup.sh runs this script too): nothing to do.
if [ -x "$bin/capsulectl" ] && [ -x "$bin/capsulectl-book" ] && \
   [ "$(cut -d' ' -f1,2,4,5 "$bin/capsulectl.built-from" 2>/dev/null)" = "$book_repo $book_tag capsule-cli $cli_sha" ]; then
  echo "12-join.setup: capsulectl and capsulectl-book from $book_repo $book_tag already in $bin" >&2
  exit 0
fi
command -v go >/dev/null || { echo "12-join.setup: go is not installed" >&2; exit 1; }

src="$(mktemp -d)"
trap 'rm -rf "$src"' EXIT
fetch_dep "$book_repo" "$book_tag" "$src/repo" || exit 1
commit="$(git -C "$src/repo" rev-parse HEAD)"
# capsule-cli at the run's commit governs the build: the module graph of evidencebook main names a capsule-cli release,
# and this run's capsule-cli commit replaces it (a run-local go.mod copy; the checkout's own is untouched).
fetch_dep "$cli_repo" "$cli_sha" "$src/cli" || exit 1
CORE=github.com/action-state-group/capsule-cli
cd "$src/repo/capsulectl"
cp go.mod "$src/go.mod"; cp go.sum "$src/go.sum"
go mod edit -modfile="$src/go.mod" -replace "$CORE=$src/cli"
# Build with the run-local modfile; -mod=mod lets go.sum grow for the replaced module's own dependencies.
build() { CGO_ENABLED=0 GOFLAGS=-mod=mod go build -modfile="$src/go.mod" -trimpath -buildvcs=false "$@"; }

# As the tag's own release build (capsulectl/scripts/release-build.sh): CGO off, -trimpath, no VCS stamp, and the core's and the
# plugin's versions injected. A main build has no release: both versions read v0.0.0-main.<12 hex of the commit>.
book_version="$(dep_version "$book_tag")"
core_version="$(dep_version "$cli_sha")"
core_commit="$(git -C "$src/cli" rev-parse HEAD)"
core_ld="-s -w -buildid= -X $CORE/cli.CLIVersion=$core_version -X $CORE/cli.CLICommit=$core_commit"
build -ldflags "$core_ld -X $CORE/cli.PluginVersion=$book_version -X $CORE/cli.PluginCommit=$commit" \
  -o "$bin/capsulectl-book" ./cmd/capsulectl-book
build -ldflags "$core_ld" -o "$bin/capsulectl" "$CORE/cmd/capsulectl"
echo "$book_repo $book_tag $commit capsule-cli $cli_sha" >"$bin/capsulectl.built-from"
tighten

"$bin/capsulectl" --version >&2
"$bin/capsulectl-book" --version >&2
echo "12-join.setup: capsulectl ($CORE $cli_sha) and capsulectl-book, built from $book_repo $book_tag in $bin" >&2
