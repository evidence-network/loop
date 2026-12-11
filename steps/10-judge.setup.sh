#!/usr/bin/env bash
# Install what step 10 (Judge) needs, at the commits the run resolved (versions.lock's floating rows): capsulectl and
# capsulectl-book from the evidencebook commit (the scratch book the Results are sealed
# in, and the bundle verifier; steps/12-join.setup.sh builds both), and the inference-deals pack
# from the evidencebook-skills commit the run resolved (its contract and compiled.json, the terms, tiers
# and window the step applies, its whole scripts/ tree, which holds the pack's own evaluator and what that
# imports, and a venv with what its requirements.txt names). The pack goes to
# $LOOP_TOOLS/packs/inference-deals-<sha> (default ~/.cache/evidence-network-loop); the host's Python is
# not changed. It ends by loading the evaluator and fails, naming what is missing, when that does not work:
# `lab.sh tools` then stops a live run before anything is paid (loop#605).
#
#   steps/10-judge.setup.sh
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
"$root/steps/12-join.setup.sh"

# shellcheck source=steps/deps.sh
ROOT="$root"; . "$root/steps/deps.sh"
read -r repo ref < <(dep inference-deals) || exit 1
[ -n "${ref:-}" ] || { echo "10-judge.setup: inference-deals is not pinned" >&2; exit 1; }
[[ "$ref" =~ ^[0-9a-f]{40}$ ]] || { echo "10-judge.setup: inference-deals must resolve to a full commit SHA (got $ref)" >&2; exit 1; }
dest="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/packs/inference-deals-$ref"
compiled=packs/inference-deals/compiled/compiled.json
# The contract file is the one compiled.json's contract_ref (name@version) names.
contract_of() { python3 -c 'import json,sys; n,_,v=json.load(open(sys.argv[1]))["contract_ref"].partition("@"); print(f"contracts/{n}/{v}.json")' "$1"; }
evaluator="scripts/evaluators/inference_deals.py"
# The directory's layout. The mark is written last, after the evaluator loaded, so a directory without it (an older
# layout of the same commit, or a cut-off install) is built again.
ready="$dest/.ready-2"
prove() { "$root/steps/10-judge" --check-evaluator; }
if [ -f "$ready" ] && [ -f "$dest/$compiled" ] && [ -f "$dest/$(contract_of "$dest/$compiled")" ] && [ -x "$dest/venv/bin/python" ]; then
  prove
  echo "10-judge.setup: inference-deals $repo $ref already in $dest" >&2; exit 0
fi

src="$(mktemp -d)"
trap 'rm -rf "$src"' EXIT
git -C "$src" init -q
git -C "$src" -c advice.detachedHead=false fetch -q --depth 1 "${LOOP_DEPS_BASE:-https://github.com}/$repo" "$ref"
git -C "$src" -c advice.detachedHead=false checkout -q FETCH_HEAD
[ "$(git -C "$src" rev-parse HEAD)" = "$ref" ] || { echo "10-judge.setup: fetched $(git -C "$src" rev-parse HEAD), not $ref" >&2; exit 1; }
rm -rf "$dest.tmp"; mkdir -p "$dest.tmp"
for f in "$compiled" "$(contract_of "$src/$compiled")"; do mkdir -p "$dest.tmp/$(dirname "$f")"; cp "$src/$f" "$dest.tmp/$f"; done
# The whole tree, never a list of files: what the evaluator imports changes with evidencebook-skills main.
[ -n "$(git -C "$src" ls-tree --name-only HEAD "$evaluator")" ] || { echo "10-judge.setup: $repo $ref has no $evaluator" >&2; exit 1; }
git -C "$src" archive HEAD scripts requirements.txt | tar -x -C "$dest.tmp"
# Each file's git blob id in the fetched commit: steps/10-judge runs the pack only while every file's bytes are its blob.
git -C "$src" ls-tree -r HEAD scripts | awk -F'\t' '{ split($1, m, " "); if (m[1] ~ /^100/) print m[3] " " $2 }' > "$dest.tmp/.blobs"
rm -rf "$dest"; mv "$dest.tmp" "$dest"
# A venv of the pack's own (the lab host has no system pip, and its Python is not the pack's to change). A direct-URL
# requirement is left out: the pack's only one is its tests', and a daily run must not depend on fetching it. If the
# evaluator ever needs one, the load below fails naming the module.
python3 -m venv "$dest/venv" || { echo "10-judge.setup: cannot make the venv $dest/venv (python3 -m venv)" >&2; exit 1; }
sed -E 's/(^|[[:space:]])#.*$//' "$dest/requirements.txt" | grep -Ev '@|://' > "$dest/requirements.install.txt" || true
# Into this venv and nowhere else: no pip setting of the host (PIP_TARGET, a pip.conf) may send the install somewhere else.
env -u PIP_TARGET -u PIP_PREFIX -u PIP_ROOT -u PIP_USER -u PIP_PYTHON PIP_CONFIG_FILE=/dev/null \
  "$dest/venv/bin/python" -I -m pip install -q --disable-pip-version-check --require-virtualenv -r "$dest/requirements.install.txt" >&2 \
  || { echo "10-judge.setup: cannot install the pack's requirements ($repo $ref requirements.txt)" >&2; exit 1; }
prove
touch "$ready"
echo "10-judge.setup: inference-deals from $repo $ref in $dest" >&2
