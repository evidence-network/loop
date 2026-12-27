#!/usr/bin/env bash
# Install the Goose node: actionstate's python/examples/goose at the goose-g1 pin in versions.lock, a thin MCP client
# of the capsulectl-deal plugin (x-deal-v1), under ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/goose:
#   src/                     the actionstate checkout at the pin
#   bin/capsulectl-deal      built from that checkout's deal/go module (capsulectl/ in an older commit), ./cmd/capsulectl-deal
#   bin/capsule-engine       built from capsule-engine at its own pin (the admission a deal's agreement cites)
#   venv/                    the interpreter, with cryptography, mcp and websockets (the Nostr mailbox)
# scripts/goose_rehearsal.py and scripts/goose_live.py run it, naming the two binaries to the node processes
# (GOOSE_CAPSULECTL_DEAL, GOOSE_CAPSULE_ENGINE). Needs python3 (>= 3.10), git, go and network.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/goose"
# shellcheck source=steps/deps.sh
. "$ROOT/steps/deps.sh"
read -r REPO REF < <(dep goose-g1) || exit 1
[ -n "${REF:-}" ] || { echo "versions.lock lacks goose-g1" >&2; exit 1; }
read -r CE_REPO CE_REF < <(dep capsule-engine) || exit 1
[ -n "${CE_REF:-}" ] || { echo "versions.lock lacks capsule-engine" >&2; exit 1; }
read -r CLI_REPO CLI_SHA < <(dep capsule-cli) || exit 1
command -v go >/dev/null || { echo "goose.setup: go is not installed" >&2; exit 1; }

# fetch REPO REF DIR: a checkout of exactly REF, kept when already there. REF is a full commit SHA or a release tag; a
# tag is kept as refs/tags/<tag>, so the checkout can say it is at the release (steps/finding.py checkout_ref, which
# the Goose runs record as the revision the steps compare with the pin).
fetch() {
  local spec want
  if [[ "$2" =~ ^[0-9a-f]{40}$ ]]; then
    spec="$2"; want="$2"
  else
    spec="+refs/tags/$2:refs/tags/$2"; want="$(git -C "$3" rev-parse -q --verify "refs/tags/$2^{commit}" 2>/dev/null || true)"
  fi
  if [ -z "$want" ] || [ "$(git -C "$3" rev-parse HEAD 2>/dev/null || true)" != "$want" ]; then
    rm -rf "$3" && mkdir -p "$3"
    git -C "$3" init -q
    git -C "$3" fetch -q --no-tags --depth 1 "https://github.com/$1" "$spec"
    git -C "$3" -c advice.detachedHead=false checkout -q "FETCH_HEAD^{commit}"
  fi
}
fetch "$REPO" "$REF" "$DEST/src"
fetch "$CE_REPO" "$CE_REF" "$DEST/capsule-engine"
fetch "$CLI_REPO" "$CLI_SHA" "$DEST/capsule-cli"
mkdir -p "$DEST/bin"
# As actionstate's own CI builds them for the Goose node (.github/workflows/ci.yml, the goose job), with capsule-cli at the
# run's commit in place of the release actionstate's go.mod names: a run-local go.mod copy, the checkout's own untouched.
CORE=github.com/action-state-group/capsule-cli
# The plugin's module: deal/go on evidencebook main (moved from capsulectl/ by evidencebook#2131), capsulectl/ at an older commit.
# module-dir:begin
module_dir() { local d; for d in "$2" capsulectl; do [ -d "$1/$d/cmd/$3" ] && { echo "$d"; return 0; }; done; return 1; }
# module-dir:end
MOD="$DEST/src/$(module_dir "$DEST/src" deal/go capsulectl-deal)" || { echo "goose.setup: $REPO@$REF has neither deal/go/cmd/capsulectl-deal nor capsulectl/cmd/capsulectl-deal" >&2; exit 1; }
MODFILE="$DEST/capsulectl-deal.go.mod"
cp "$MOD/go.mod" "$MODFILE"; cp "$MOD/go.sum" "${MODFILE%.mod}.sum"
(cd "$MOD" && go mod edit -modfile="$MODFILE" -replace "$CORE=$DEST/capsule-cli")
# The report viewer is built from this checkout too, as steps/12-join.setup.sh does: the version the module names is a
# commit the module proxy times out on, and fetching it from the repository clones all of actionstate (loop#647).
VIEWER=github.com/action-state-group/actionstate/report/viewer/go
if [ -f "$DEST/src/report/viewer/go/go.mod" ]; then
  (cd "$MOD" && go mod edit -modfile="$MODFILE" -replace "$VIEWER=$DEST/src/report/viewer/go")
fi
(cd "$MOD" && GOFLAGS=-mod=mod go_asg go build -modfile="$MODFILE" -o "$DEST/bin/capsulectl-deal" ./cmd/capsulectl-deal)
GOWORK=off go_asg go -C "$DEST/capsule-engine/go" build -o "$DEST/bin/capsule-engine" ./cmd/capsule-engine
echo "$REPO $REF capsule-engine $CE_REPO $CE_REF capsule-cli $CLI_REPO $CLI_SHA" >"$DEST/bin/built-from"
python3 -m venv "$DEST/venv"
"$DEST/venv/bin/python" -m pip install --quiet --disable-pip-version-check cryptography "mcp==2.3.0" "websockets==17.4"
# The node imports evidencebook.failure (evidencebook#2480), which lives in the checkout's python/ package and pulls the store
# (capsule-evidence-store) in through its package import: install that package, or the node dies on import and the MCP client
# reads "Connection closed" (loop#669). An older commit without python/pyproject.toml has no such import.
if [ -f "$DEST/src/python/pyproject.toml" ]; then
  "$DEST/venv/bin/python" -m pip install --quiet --disable-pip-version-check "$DEST/src/python"
fi
echo "goose: $REPO@$REF and $CE_REPO@$CE_REF in $DEST"
