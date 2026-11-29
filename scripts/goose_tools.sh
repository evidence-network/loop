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
# Needs git, go, cargo (the step 02 driver), openssl 3, python3 (3.10 or later), flock and network. The setups read one dependency snapshot (LOOP_DEPS); one that
# loop.sh already made is used as it is, else this resolves it once (scripts/resolve_deps.py) into a temporary file.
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
  exit 0
fi

missing=()
for c in git go cargo openssl python3 flock; do command -v "$c" > /dev/null || missing+=("$c"); done
if [ ${#missing[@]} -gt 0 ]; then
  brew=("${missing[@]}")  # the Homebrew formulae: cargo comes with rust, and openssl 3 is openssl@3
  brew=("${brew[@]/cargo/rust}"); brew=("${brew[@]/openssl/openssl@3}")
  echo "goose_tools: needs ${missing[*]} on PATH (macOS: brew install ${brew[*]}); then run this again" >&2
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
    || { cat "$work/resolve.log" >&2; echo "goose_tools: cannot resolve the dependencies the setups build from (network?)" >&2; exit 1; }
  export LOOP_DEPS="$work/deps.json"
fi

n=0
for s in goose 01-seal 12-join capsule-cli 02-book; do
  n=$((n + 1))
  echo "goose_tools: installing $s ($n of 5)" >&2
  if ! bash "$ROOT/steps/$s.setup.sh" < /dev/null > "$work/$s.log" 2>&1; then
    tail -n 20 "$work/$s.log" >&2
    echo "goose_tools: the $s setup failed (steps/$s.setup.sh, output above); fix that, then run this again" >&2
    exit 1
  fi
done
snapshot "$LOOP_DEPS" > "$LOOP_TOOLS/goose-tools.snapshot" || exit 1
echo "goose_tools: the Goose tools are installed in $LOOP_TOOLS" >&2
