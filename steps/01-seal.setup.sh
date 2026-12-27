#!/usr/bin/env bash
# Install step 01's tools at the commits the run resolved (versions.lock's capsule-emit and aac-go rows float on main), under $LOOP_TOOLS/01-seal
# (default ~/.cache/evidence-network-loop/01-seal, as loop.sh exports it):
#   venv/            capsule-emit from its repository at the run's commit (the sealer, Python), its dependencies
#                    held to steps/01-seal.constraints.txt
#   built-from       one line per tool: <name> <repository> <commit> (what the step compares with the run's snapshot)
#   bin/cross_language   the AAC Go module's Class 1 verifier (the second language)
# Needs python3 (>= 3.9), go and network. Nothing else installs for step 01.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/01-seal"
# shellcheck source=steps/deps.sh
. "$ROOT/steps/deps.sh"
read -r EMIT_REPO EMIT_SHA < <(dep capsule-emit) || exit 1
read -r GO_REPO GO_SHA < <(dep aac-go) || exit 1

python3 -m venv "$DEST/venv"
# capsule-emit's Python package is under python/ in its repository; installed from a checkout at the commit, not PyPI.
fetch_dep "$EMIT_REPO" "$EMIT_SHA" "$DEST/src/capsule-emit" || exit 1
SUBDIR=""; [ -f "$DEST/src/capsule-emit/pyproject.toml" ] || SUBDIR=python
"$DEST/venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade --force-reinstall \
  -c "$ROOT/steps/01-seal.constraints.txt" "$DEST/src/capsule-emit${SUBDIR:+/$SUBDIR}"
GOBIN="$DEST/bin" GOFLAGS=-mod=mod go_asg go install \
  "github.com/$GO_REPO/go/cmd/cross_language@$GO_SHA"
"$DEST/venv/bin/python" -m pip freeze --disable-pip-version-check > "$DEST/built-from.freeze"
printf 'capsule-emit %s %s\naac-go %s %s\n' "$EMIT_REPO" "$EMIT_SHA" "$GO_REPO" "$GO_SHA" > "$DEST/built-from"
echo "01-seal: capsule-emit $EMIT_SHA and aac-go $GO_SHA in $DEST"
