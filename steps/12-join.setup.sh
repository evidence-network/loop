#!/usr/bin/env bash
# Install what step 12 (Join) needs, exactly at its versions.lock pins:
# capsulectl (the core) and capsulectl-book (the book plugin), both built from
# source at the evidencebook tag they pin, with the release's own flags, so a
# host needs no release asset for its platform: capsulectl-book from ./cmd/capsulectl-book of the module at report/go (capsulectl/ in an older commit),
# and the core from the capsule-cli version that module's go.mod and go.sum
# lock. The binaries go to $LOOP_TOOLS/bin (default
# ~/.cache/evidence-network-loop/bin), where join.sh and steps/02-book and
# 12-join look for them, with capsulectl.built-from naming the tag and commit.
# Both are built with the viewer in the same evidencebook commit (report/viewer/, loop#562, loop#678): its Go module replaces the one
# report/go's go.mod requires in the run-local go.mod (the setup stops if nothing requires it), and its page runtime is staged from that
# commit's ts/ with the viewer's own scripts/pageruntime.sh --stage (its committed copy can lag ts/), which needs node and npm.
# capsulectl.viewer-built, written last, records the evidencebook and capsule-cli commits, the viewer (the evidencebook commit), the staged
# runtime's sha256, the commit and tag that runtime was built at, and each binary's sha256;
# steps/11-report runs only binaries that match it.
# The step also runs aac-go's cross_language binding on each binding record, which
# steps/01-seal.setup.sh installs; the step stops, and says so, when it is missing.
# Needs git and go (the version that module's go.mod names, or a newer one); openssl 3
# and python3 come from the host.
# `--preflight` (scripts/goose_tools.sh runs it before building anything) does only the cache test and, when a rebuild is needed, the
# node and npm check, so a machine without them is told so up front instead of after the other tools are built.
set -euo pipefail
preflight=no; [ "${1:-}" = --preflight ] && preflight=yes
root="$(cd "$(dirname "$0")/.." && pwd)"
bin="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/bin"
mkdir -p "$bin"
# capsulectl refuses a plugin that others can write (the file or its directory). Under a
# umask of 002 (the Ubuntu default) go build and mkdir leave both group-writable, so the
# binaries and their directory are made go-w here, on every run, the early exit included.
tighten() { chmod go-w "$bin" "$(dirname "$bin")"; for f in "$bin/capsulectl" "$bin/capsulectl-book"; do [ -e "$f" ] && chmod 755 "$f"; done; return 0; }
tighten
# The capsule-cli whose `verify --history` checks the stapled history_card/1 (its own pin, built by its own script).
[ "$preflight" = yes ] || "$root/steps/capsule-cli.setup.sh"
# The released pair that checks answers under the older interop versions (steps/older_reader.py).
[ "$preflight" = yes ] || "$root/steps/older-reader.setup.sh"

# shellcheck source=steps/deps.sh
ROOT="$root"; . "$root/steps/deps.sh"
read -r core_repo core_tag < <(dep capsulectl)
read -r book_repo book_tag < <(dep capsulectl-book)
read -r cli_repo cli_sha < <(dep capsule-cli)
[ -n "${core_tag:-}" ] && [ -n "${book_tag:-}" ] || { echo "12-join.setup: capsulectl or capsulectl-book is not pinned" >&2; exit 1; }
# Both come from one evidencebook commit: the plugin embeds the core it is built against.
[ "$core_repo $core_tag" = "$book_repo $book_tag" ] || {
  echo "12-join.setup: capsulectl ($core_repo $core_tag) and capsulectl-book ($book_repo $book_tag) must resolve to the same commit" >&2; exit 1; }
# One setup at a time builds into this bin: a second one replacing a binary between the first's build and its stamp would leave a stamp
# that vouches for a mixed set.
command -v flock >/dev/null || { echo "12-join.setup: flock is not installed (macOS: brew install flock)" >&2; exit 1; }
# The lock is named from the resolved directory (scripts/get_release_tools.py installs under the same lock, setup_lock_path).
lock="$(CDPATH= cd -P -- "$bin" && printf '%s.setup.lock' "$PWD")"  # printf, not pwd: a name ending in a newline survives
exec 8>"$lock"
flock 8
# The viewer's release tags are a build input of its runtime (ts/v<version> on the commit marks the page "released") and can arrive after a
# merge, so the cache key holds the remote's tag list as well as the commit.
# (Listing them asks the remote even when everything is cached; a remote that cannot be reached stops the setup, as the run's own
# dependency resolution would have.)
viewer_repo="$book_repo"; viewer_sha="$book_tag"  # the viewer is evidencebook's report/viewer/
viewer_url="${LOOP_DEPS_BASE:-https://github.com}/$viewer_repo"
viewer_tags="$(git ls-remote --tags "$viewer_url" 'refs/tags/ts/v*' | LC_ALL=C sort | shasum -a 256 | cut -d' ' -f1)" \
  || { echo "12-join.setup: cannot list $viewer_repo's tags" >&2; exit 1; }
# The page runtime is built with node and npm (the viewer's ts/package.json engines: node >=20). One line, so the closing line
# of a failed install quotes all of it; apt's nodejs is 18 on Ubuntu 24.04 and carries no npm, so it is not offered.
node_problem() {
  local ver="" major="" found npmv="" arch how
  command -v node >/dev/null 2>&1 && ver="$(node -p 'process.versions.node' 2>/dev/null)" || ver=""
  major="${ver%%.*}"
  command -v npm >/dev/null 2>&1 && npmv="$(npm --version 2>/dev/null)" || npmv=""
  if [ -n "$ver" ] && [ "${major:-0}" -ge 20 ] 2>/dev/null && [ -n "$npmv" ]; then return 0; fi
  if [ -z "$ver" ]; then found="node is not installed"
  elif ! [ "${major:-0}" -ge 20 ] 2>/dev/null; then found="the node on this terminal's PATH ($(command -v node)) is version $ver"
  else found="npm is missing or does not run"; fi
  if [ "$(uname -s)" = Darwin ]; then
    how="download the macOS installer (.pkg, which includes npm) of the newest Node.js LTS from https://nodejs.org/en/download and run it (or, if you use Homebrew, run: brew install node), then open a new terminal window"
  else
    case "$(uname -m)" in
      aarch64 | arm64) arch=arm64 label=ARM64 ;; x86_64 | amd64) arch=x64 label=x64 ;; *) arch="" ;;
    esac
    if [ -n "$arch" ]; then
      how="download the Linux $label binaries (.tar.xz, which include npm) of the newest Node.js LTS from https://nodejs.org/en/download, unpack the file you downloaded with: tar -xJf FILENAME (FILENAME is the name of the file you downloaded), then run: export PATH=\"FULLPATH/bin:\$PATH\" (this lasts only in this terminal; to keep it, add that line, with FULLPATH, the full path of the unpacked folder, filled in, to your ~/.bashrc or ~/.zshrc)"
    else
      how="install Node.js 20 or later with npm built for this computer's processor ($(uname -m)) from https://nodejs.org/en/download or your system's package manager, and put its bin folder first on PATH"
    fi
  fi
  echo "12-join.setup: the demo needs Node.js 20 or later with npm to build its report page, and $found. To fix it, $how. Then check that node --version shows v20 or later and npm --version prints a number, and run the same command again from that terminal." >&2
  return 1
}
sha256_of() { shasum -a 256 "$1" | cut -d' ' -f1; }
stamp="$bin/capsulectl.viewer-built"
stamp_get() { sed -n "s/^$1 //p" "$stamp" 2>/dev/null | head -n 1; }
# Built already at this commit, capsule-cli commit and viewer commit and tags (steps/02-book.setup.sh runs this script too): nothing to do.
# The stamp's binary digests must still match the files, so an interrupted or replaced build is rebuilt, never reused; so is one whose
# --version does not name the commit it was built from (a build made before the -X flags named the right package reports none).
if [ -x "$bin/capsulectl" ] && [ -x "$bin/capsulectl-book" ] && \
   [ "$(cut -d' ' -f1,2,4,5 "$bin/capsulectl.built-from" 2>/dev/null)" = "$book_repo $book_tag capsule-cli $cli_sha" ] && \
   [ "$(stamp_get viewer)" = "$viewer_repo $viewer_sha" ] && [ "$(stamp_get tags)" = "$viewer_tags" ] && \
   [ "$(stamp_get book)" = "$book_repo $book_tag" ] && [ "$(stamp_get cli)" = "$cli_repo $cli_sha" ] && \
   [ "$(stamp_get capsulectl)" = "$(sha256_of "$bin/capsulectl")" ] && \
   [ "$(stamp_get capsulectl-book)" = "$(sha256_of "$bin/capsulectl-book")" ] && \
   "$bin/capsulectl-book" --version 2>&1 | grep -qF "(commit $(cut -d' ' -f3 "$bin/capsulectl.built-from"))"; then
  echo "12-join.setup: capsulectl and capsulectl-book from $book_repo $book_tag with $viewer_repo $viewer_sha already in $bin" >&2
  exit 0
fi
# Every run of this setup (the demo, the live run, CI, check.sh) installs the pinned Node.js itself, under $LOOP_TOOLS, when the
# machine has none new enough (loop#741); only when
# that fails does node_problem say how to install one by hand.
# shellcheck source=scripts/goose_toolchain.sh
. "$root/scripts/goose_toolchain.sh"
goose_node_ensure || node_problem || exit 1
[ "$preflight" = no ] || exit 0
command -v go >/dev/null || { echo "12-join.setup: go is not installed" >&2; exit 1; }
rm -f "$stamp" "$bin/capsulectl.built-from"  # a build that stops partway leaves no stamp that vouches for it

src="$(mktemp -d)"
trap 'rm -rf "$src"' EXIT
fetch_dep "$book_repo" "$book_tag" "$src/repo" || exit 1
commit="$(git -C "$src/repo" rev-parse HEAD)"
# capsule-cli at the run's commit governs the build: the module graph of evidencebook main names a capsule-cli release,
# and this run's capsule-cli commit replaces it (a run-local go.mod copy; the checkout's own is untouched).
fetch_dep "$cli_repo" "$cli_sha" "$src/cli" || exit 1
# The viewer's release tags, which the depth-1 fetch above does not bring (without them the staging script builds a different runtime),
# and its runtime staged from this commit's ts/. The viewer's Go module is built as it stands; the runtime file it embeds is the staged one.
git -C "$src/repo" fetch -q --depth 1 "$viewer_url" "$viewer_sha" '+refs/tags/ts/v*:refs/tags/ts/v*' || { echo "12-join.setup: cannot fetch $viewer_repo's tags at $viewer_sha" >&2; exit 1; }
src_viewer="$src/repo/report/viewer"
(cd "$src_viewer" && scripts/pageruntime.sh --stage >&2) || { echo "12-join.setup: cannot stage the viewer page runtime at $viewer_sha" >&2; exit 1; }
runtime_sha="$(sha256_of "$src_viewer/go/pageruntime/evidence-graph.iife.js")"
runtime_commit="$(sed -n 's/^const Commit = "\([0-9a-f]*\)"$/\1/p' "$src_viewer/go/pageruntime/pageruntime.go")"
runtime_tag="$(git -C "$src/repo" tag --points-at "$runtime_commit" 'ts/v*' 2>/dev/null | LC_ALL=C sort | paste -sd, -)"
CORE=github.com/action-state-group/capsule-cli
# capsulectl and capsulectl-book report their version and commit from the capsule-evidence core (capsule-cli#869), not from $CORE/cli.
CORE_CLI=github.com/action-state-group/capsule-evidence/capsulectl/cli
VIEWER=github.com/action-state-group/actionstate/report/viewer/go
# The plugin's module: report/go on evidencebook main (moved from capsulectl/ by evidencebook#2131), capsulectl/ at an older commit.
# module-dir:begin
module_dir() { local d; for d in "$2" capsulectl; do [ -d "$1/$d/cmd/$3" ] && { echo "$d"; return 0; }; done; return 1; }
# module-dir:end
mod_dir="$(module_dir "$src/repo" report/go capsulectl-book)" || {
  echo "12-join.setup: $book_repo $commit has neither report/go/cmd/capsulectl-book nor capsulectl/cmd/capsulectl-book" >&2; exit 1; }
cd "$src/repo/$mod_dir"
cp go.mod "$src/go.mod"; cp go.sum "$src/go.sum"
# A replacement nothing requires is silently ignored (loop#678): the page would be built by the pinned release, not the staged runtime.
go mod edit -json "$src/go.mod" | python3 -c 'import json,sys; sys.exit(sys.argv[1] not in [r["Path"] for r in json.load(sys.stdin).get("Require") or []])' "$VIEWER" || {
  echo "12-join.setup: $book_repo $commit $mod_dir/go.mod does not require $VIEWER" >&2; exit 1; }
go mod edit -modfile="$src/go.mod" -replace "$CORE=$src/cli" -replace "$VIEWER=$src_viewer/go"
# Build with the run-local modfile; -mod=mod lets go.sum grow for the replaced module's own dependencies.
build() { CGO_ENABLED=0 GOFLAGS=-mod=mod go build -modfile="$src/go.mod" -trimpath -buildvcs=false "$@"; }

# As the tag's own release build (capsulectl/scripts/release-build.sh): CGO off, -trimpath, no VCS stamp, and the core's and the
# plugin's versions injected. A main build has no release: both versions read v0.0.0-main.<12 hex of the commit>.
book_version="$(dep_version "$book_tag")"
core_version="$(dep_version "$cli_sha")"
core_commit="$(git -C "$src/cli" rev-parse HEAD)"
core_ld="-s -w -buildid= -X $CORE_CLI.CLIVersion=$core_version -X $CORE_CLI.CLICommit=$core_commit"
build -ldflags "$core_ld -X $CORE_CLI.PluginVersion=$book_version -X $CORE_CLI.PluginCommit=$commit" \
  -o "$bin/capsulectl-book" ./cmd/capsulectl-book
build -ldflags "$core_ld" -o "$bin/capsulectl" "$CORE/cmd/capsulectl"
echo "$book_repo $book_tag $commit capsule-cli $cli_sha" >"$bin/capsulectl.built-from"
tighten
# The stamp is written last, after both binaries are in place.
cat >"$stamp" <<STAMP
viewer $viewer_repo $viewer_sha
book $book_repo $book_tag
cli $cli_repo $cli_sha
tags $viewer_tags
runtime_sha256 $runtime_sha
runtime_commit $runtime_commit
runtime_tag ${runtime_tag:-none}
capsulectl $(sha256_of "$bin/capsulectl")
capsulectl-book $(sha256_of "$bin/capsulectl-book")
STAMP

"$bin/capsulectl" --version >&2
"$bin/capsulectl-book" --version >&2
echo "12-join.setup: capsulectl ($CORE $cli_sha) and capsulectl-book, built from $book_repo $book_tag ($commit, $mod_dir) with $viewer_repo $viewer_sha (runtime $runtime_sha) in $bin" >&2
