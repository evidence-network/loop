#!/usr/bin/env bash
# Install the offline ledger check steps 04, 05, 07, 08 and 09 share (loop#276, loop#288): steps/ledger-check.d built against
# checkpointed-local-log's main checkout at the commit the run resolved (versions.lock's checkpointed-local-log row floats on main;
# the log the capsules plugin signed its ledger checkpoints with is whichever version the plugin at the run's commit builds with).
#
#   steps/ledger-check.setup.sh
#
# Needs cargo and the crates.io index. Installs to
# ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/ledger-check/bin/loop-ledger-check, where steps/ledger_proof.py looks.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
CRATE="$ROOT/steps/ledger-check.d"
TOOLS="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/ledger-check"

# shellcheck source=steps/deps.sh
. "$ROOT/steps/deps.sh"
command -v cargo >/dev/null || { echo "ledger-check.setup: cargo is not installed" >&2; exit 1; }
# shellcheck source=steps/cargo-build-cached.sh
. "$ROOT/steps/cargo-build-cached.sh"
RUST_CRATES="checkpointed-local-log:checkpointed-local-log:rust/checkpointed-local-log" RUST_REQUIRE="checkpointed-local-log" \
  build_rust_driver "$CRATE" "$TOOLS" loop-ledger-check
echo "ledger-check.setup: installed $TOOLS/bin/loop-ledger-check (crates built: $(tr -d '\n ' < "$TOOLS/bin/loop-ledger-check.deps.json"))"
