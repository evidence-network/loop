#!/usr/bin/env bash
# Install step 05 Deal and push's driver: steps/05-deal.d built against the
# commits the run resolved (the capsule-evidence-store crate from its main checkout, and the
# checkpointed-local-log crate that crate embeds). For the live
# population, the AAC Go verifier (aac-go) that steps/01-seal.setup.sh installs.
#
#   steps/05-deal.setup.sh
#
# Needs cargo, git and the crates.io index (the build fetches the pinned
# crates; Cargo.lock carries their checksums). Installs to
# ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/05-deal/bin/loop-step05-deal,
# where steps/05-deal looks for it.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
CRATE="$ROOT/steps/05-deal.d"
TOOLS="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/05-deal"
# shellcheck source=steps/deps.sh
. "$ROOT/steps/deps.sh"

command -v cargo >/dev/null || { echo "05-deal.setup: cargo is not installed" >&2; exit 1; }
# shellcheck source=steps/cargo-build-cached.sh
. "$ROOT/steps/cargo-build-cached.sh"
RUST_CRATES="capsule-evidence-store:capsule-evidence-store:rust/capsule-emit-store checkpointed-local-log:checkpointed-local-log:rust/checkpointed-local-log aac-rust:agent-action-capsule:rust/agent-action-capsule evidence-request:evidence-request:rust/evidence-request" RUST_REQUIRE="capsule-evidence-store checkpointed-local-log" \
  build_rust_driver "$CRATE" "$TOOLS" loop-step05-deal
echo "05-deal.setup: installed $TOOLS/bin/loop-step05-deal (crates built: $(tr -d '\n ' < "$TOOLS/bin/loop-step05-deal.deps.json"))"

# On the live population the step recomputes each held half's capsule_id with
# the AAC Go verifier at the commit the run resolved, which step 01's setup installs.
"$ROOT/steps/01-seal.setup.sh"
