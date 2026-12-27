#!/usr/bin/env bash
# Install every tool the Goose rehearsal needs, once: `./loop.sh --ecosystem goose` runs this itself the first time the tools
# are missing (evidence-network/loop#470), and a person can run it alone. It installs, under ${LOOP_TOOLS:-~/.cache/evidence-network-loop}:
#   goose        the Goose node and capsule-engine (steps/goose.setup.sh)           steps 01-07 and 12 run them
#   01-seal      the aac-go verifier (steps/01-seal.setup.sh)                       steps 01, 04, 06
#   12-join      capsulectl (steps/12-join.setup.sh)                                steps 02, 04, 07, 12
#   capsule-cli  the capsule-cli that verifies a stapled history card               steps 03, 12
#   02-book      the step 02 driver (steps/02-book.setup.sh)                        step 02
# `--check` installs nothing: exit 0 when every one of those tools is there and, when LOOP_DEPS names this run's dependency
# snapshot, was installed at that snapshot (the steps refuse tools built at older commits, and a dependency's main moves daily);
# exit 1 when one is missing or older. A finished install records its snapshot in $LOOP_TOOLS/goose-tools.snapshot.
# Needs git, curl, a C compiler, openssl 3, python3 (3.10 or later, with its venv module), flock and network; it checks them first and
# names the one install command for this system. Go (1.27.5 or later), Rust (1.88 or later, cargo and rustc) and, when step 12's
# build is not already in place, Node.js (20 or later, with npm; steps/12-join.setup.sh) it installs itself when the host has none that new (scripts/goose_toolchain.sh, steps/toolchain.lock), under $LOOP_TOOLS/toolchain only. The setups read one dependency snapshot (LOOP_DEPS); one that
# loop.sh already made is used as it is, else this resolves it once (scripts/resolve_deps.py) into a temporary file.
# LOOP_INSTALL_CAUSE_LOG, when set, holds the failing setup's output when this exits 1 from a setup.
# Exit 0: all five installed. Exit 1: one failed; the last line names it and its log.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export LOOP_TOOLS=${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}

# The digest of a dependency snapshot: what the tools were installed at.
snapshot() { python3 -B -c 'import hashlib, json, sys; print(hashlib.sha256(json.dumps(json.load(open(sys.argv[1]))["dependencies"], sort_keys=True).encode()).hexdigest())' "$1"; }

if [ "${1:-}" = --check ]; then
  T=$LOOP_TOOLS
  if [ -n "${LOOP_DEPS:-}" ]; then
    [ "$(cat "$T/goose-tools.snapshot" 2> /dev/null)" = "$(snapshot "$LOOP_DEPS" 2> /dev/null)" ] || exit 1
  fi
  for f in goose/venv/bin/python goose/bin/capsulectl-deal goose/bin/capsule-engine 01-seal/bin/cross_language bin/capsulectl \
           bin/capsulectl-book capsule-cli/bin/capsulectl 02-book/bin/loop-step02-book; do
    [ -x "$T/$f" ] || exit 1
  done
  python3 -B "$ROOT/scripts/get_older_reader.py" --check || exit 1  # reads answers under the older interop versions
  exit 0
fi

# System packages a person installs themselves (they need root, so this script only names them). Go and Rust are not
# here: scripts/goose_toolchain.sh installs those under $LOOP_TOOLS when the host has none new enough.
# shellcheck source=scripts/goose_toolchain.sh
. "$ROOT/scripts/goose_toolchain.sh"
missing=()
for c in git curl openssl flock; do command -v "$c" > /dev/null || missing+=("$c"); done
if [ "$(uname -s)" = Darwin ]; then
  xcode-select -p > /dev/null 2>&1 || missing+=(cc)  # the C compiler rustc links with
else
  command -v cc > /dev/null || command -v gcc > /dev/null || missing+=(cc)
fi
# python3 3.10 or later, with the venv module working (Debian splits it into python3-venv, and `import venv` alone passes without it).
venvdir=$(mktemp -d)
{ command -v python3 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' && python3 -m venv "$venvdir/v"; } > /dev/null 2>&1 || missing+=(python3)
rm -rf "$venvdir"
if [ ${#missing[@]} -gt 0 ]; then
  # shellcheck disable=SC1090
  osid=$(. "${LOOP_OS_RELEASE:-/etc/os-release}" 2> /dev/null; echo "${ID:-} ${ID_LIKE:-}")
  case $(uname -s)/$osid in
    Darwin/*)
      brew=()  # the Homebrew formulae: openssl 3 is openssl@3, and the C compiler comes with the Command Line Tools
      for m in "${missing[@]}"; do case $m in cc) ;; openssl) brew+=(openssl@3) ;; *) brew+=("$m") ;; esac; done
      fix=""
      [[ " ${missing[*]} " == *" cc "* ]] && fix="xcode-select --install"
      if [ ${#brew[@]} -gt 0 ]; then fix="${fix:+$fix, then }brew install ${brew[*]}"; fi ;;
    */*debian* | */*ubuntu*)
      apt=("ca-certificates")
      for m in "${missing[@]}"; do
        case $m in cc) apt+=(build-essential) ;; flock) apt+=(util-linux) ;; python3) apt+=(python3 python3-venv) ;; *) apt+=("$m") ;; esac
      done
      fix="apt-get update && apt-get install -y ${apt[*]} (as root; otherwise put sudo in front of each of the two commands"
      [[ " ${missing[*]} " == *" python3 "* ]] && fix="$fix; python3 must be 3.10 or later, so on an older release install a newer python3 first"
      fix="$fix)" ;;
    *) fix="install ${missing[*]} with your system's package manager (the C compiler is cc or gcc; python3 needs 3.10 or later with its venv module)" ;;
  esac
  echo "goose_tools: this machine lacks ${missing[*]}. Install with: $fix; then run this again" >&2
  exit 1
fi

if ! openssl version 2> /dev/null | grep -Eq '^OpenSSL ([3-9]|[1-9][0-9])\.'; then
  echo "goose_tools: needs OpenSSL 3 as openssl on PATH (found: $(openssl version 2> /dev/null)); macOS: brew install openssl@3 and put its bin first on PATH, then run this again" >&2
  exit 1
fi

work=$(mktemp -d) || exit 1
trap 'rm -rf "$work"' EXIT
if [ -z "${LOOP_DEPS:-}" ]; then
  python3 -B "$ROOT/scripts/resolve_deps.py" --out "$work/deps.json" > /dev/null 2> "$work/resolve.log" \
    || { cat "$work/resolve.log" >&2; echo "goose_tools: cannot resolve the dependencies the setups build from: check your network and run this again; if it fails the same way, report it at https://github.com/evidence-network/loop/issues" >&2; exit 1; }
  export LOOP_DEPS="$work/deps.json"
fi

# The size up front, so a person can decide before waiting (loop#647): measured on a clean ubuntu:24.04 container, 2026-12-27.
echo "A first install downloads about 850 MB, uses about 4.5 GB of disk and takes about 4 minutes on a 6-core machine: that is the install alone, and a slower machine or network takes longer." >&2
# Node and npm are seen to here, before anything builds, only when step 12's build is not already in place (steps/12-join.setup.sh
# --preflight decides, with its own cache test, and installs the pinned Node.js when the host has none new enough; when it cannot,
# it prints the plain-words steps and stops the install, loop#571, loop#741).
bash "$ROOT/steps/12-join.setup.sh" --preflight < /dev/null || exit 1

# A new enough Go and Rust, installed under $LOOP_TOOLS when the host has none (this process only). GOTOOLCHAIN=local keeps go
# from fetching a toolchain of its own, which would bypass the pinned and checksum-verified one.
export GOTOOLCHAIN=local
goose_toolchain_ensure || exit 1

# One plain line per tool while it builds (loop#547); each setup's own output goes to its log under $LOOP_TOOLS/install-logs,
# which outlives this run, and its end is shown only when it fails.
logs=$LOOP_TOOLS/install-logs
# A set-up's output goes to a log; a line the person must see while it runs (steps/deps.sh go_asg) goes to fd 3.
exec 3>&2
export LOOP_NOTICE_FD=3
mkdir -p "$logs" || exit 1
n=0
for s in goose 01-seal 12-join capsule-cli 02-book; do
  n=$((n + 1))
  case $s in
    goose) what="the Goose node" ;; 01-seal) what="the record checker" ;; 12-join) what="the join tool" ;;
    capsule-cli) what="the history card checker" ;; 02-book) what="the book checker" ;;
  esac
  echo "Building the demo's tools, $n of 5: $what..." >&2
  # The setup writes to a file of this run's own; the shared $logs/$s.log (which another install may truncate) is only a copy for later
  # reading, and the caller's copy (LOOP_INSTALL_CAUSE_LOG, which loop.sh points its closing line at) comes from this run's file.
  bash "$ROOT/steps/$s.setup.sh" < /dev/null > "$work/$s.log" 2>&1
  rc=$?
  cp "$work/$s.log" "$logs/$s.log" || exit 1
  if [ "$rc" -ne 0 ]; then
    [ -z "${LOOP_INSTALL_CAUSE_LOG:-}" ] || cp "$work/$s.log" "$LOOP_INSTALL_CAUSE_LOG" 2> /dev/null || true
    tail -n 20 "$work/$s.log" >&2
    echo "Install failed while building $what; the full log is $logs/$s.log. Fix what it names, then run the command again. If it names nothing you can fix, it is a problem in the demo: report it at https://github.com/evidence-network/loop/issues and attach that log (remove any keys or passwords from it first)." >&2
    exit 1
  fi
done
snapshot "$LOOP_DEPS" > "$LOOP_TOOLS/goose-tools.snapshot" || exit 1
echo "goose_tools: the Goose tools are installed in $LOOP_TOOLS" >&2
