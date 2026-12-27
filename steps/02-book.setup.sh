#!/usr/bin/env bash
# Install step 02 Book's driver: steps/02-book.d built against the ASG crates' main checkouts at the commits the run
# resolved (scripts/resolve_deps.py; versions.lock's capsule-evidence-store, checkpointed-local-log, evidence-request and aac-rust rows
# float on main): the capsule-evidence-store crate (the checkout, not the crates.io release) and checkpointed-local-log are the driver's
# direct dependencies, and the crates they use (evidence-request, AAC's agent-action-capsule, whose witness receipt verifier it
# calls) resolve to their checkouts when capsule-evidence's own requirements admit them, else to the release it names; the
# build record (bin/loop-step02-book.deps.json) says which. For the live population, capsulectl and capsulectl-book
# (steps/12-join.setup.sh).
#
#   steps/02-book.setup.sh
#
# Needs cargo, git and the crates.io index (third-party crates come from Cargo.lock's seed). Installs to
# ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/02-book/bin/loop-step02-book,
# where steps/02-book looks for it.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
CRATE="$ROOT/steps/02-book.d"
TOOLS="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/02-book"

# shellcheck source=steps/deps.sh
. "$ROOT/steps/deps.sh"

command -v cargo >/dev/null || { echo "02-book.setup: cargo is not installed" >&2; exit 1; }
# shellcheck source=steps/cargo-build-cached.sh
. "$ROOT/steps/cargo-build-cached.sh"
RUST_CRATES="capsule-evidence-store:capsule-evidence-store:rust/capsule-emit-store checkpointed-local-log:checkpointed-local-log:rust/checkpointed-local-log aac-rust:agent-action-capsule:rust/agent-action-capsule evidence-request:evidence-request:rust/evidence-request" RUST_REQUIRE="capsule-evidence-store checkpointed-local-log" \
  build_rust_driver "$CRATE" "$TOOLS" loop-step02-book
echo "02-book.setup: installed $TOOLS/bin/loop-step02-book (crates built: $(tr -d '\n ' < "$TOOLS/bin/loop-step02-book.deps.json"))"

# On the live population the step drives each node's book with capsulectl and
# capsulectl-book, at the commit step 12's setup installs.
"$ROOT/steps/12-join.setup.sh"
