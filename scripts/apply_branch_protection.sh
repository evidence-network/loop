#!/usr/bin/env bash
# Protect main on GitHub with two repository rulesets. Run once by a repository admin, at the
# public flip (see the checklist in the pull request that added this file). NOT run by CI.
#
#   scripts/apply_branch_protection.sh --dry-run   # print the rulesets, call nothing
#   scripts/apply_branch_protection.sh             # check prerequisites, then create/update
#   scripts/apply_branch_protection.sh verify      # print what GitHub now enforces on main
#   scripts/apply_branch_protection.sh --check     # compare these rulesets with the live ones (GET only), write nothing
#   scripts/apply_branch_protection.sh --check --from FILE   # same, against a JSON array of ruleset documents
#
# The rulesets below equal the live ones on main (ids 26003994 and 26003995), so a run is a no-op;
# --check fails, listing each difference, when they drift apart (evidence-network/loop#533).
#
# 1. "main: history" - no deletion, no force-push. Nobody bypasses it, deploy keys included.
# 2. "main: pull request and checks" - changes by pull request (no approving review is required)
#    and the required checks below (from GitHub Actions only). Deploy keys bypass it:
#    loop-data's stats publisher pushes the scrubbed set, stats/data/, straight to main with its
#    deploy key (the reporter's raw reports go to private loop-data instead, 2026-10-27). GitHub
#    cannot limit a key to a path, so .github/workflows/direct-push.yml fails any push to main
#    that is not a merged pull request and touches anything outside stats/data/. The bypass
#    covers EVERY deploy key with write access, so the repository must have exactly one: the
#    stats publisher's.
#
# Rulesets on a private repository need a paid plan; on a free organization, run this right
# after the repository is made public.
set -euo pipefail

REPO="${REPO:-evidence-network/loop}"
ORG="${REPO%%/*}"
# PLACEHOLDER team, as in .github/CODEOWNERS: it must exist before this runs.
TEAM="${TEAM:-loop-maintainers}"
# Job names of the checks a pull request must pass (keep in step with .github/workflows/). `versions`, `step01-pins`
# and `gate` also run on pull requests but are not required: whether they become so is a settings
# decision for the repository owner, not this script's.
REQUIRED_CHECKS=(nodes reports personal-data leak-lint dco site)
# Each ruleset's name is looked up by upsert and compared by --check: one variable, used everywhere.
HISTORY_NAME="main: history"
REVIEW_NAME="main: pull request and checks"
GITHUB_ACTIONS_APP_ID=15368

history_ruleset() {
  cat <<JSON
{
  "name": "$HISTORY_NAME",
  "target": "branch",
  "enforcement": "active",
  "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
  "bypass_actors": [],
  "rules": [
    {"type": "deletion"},
    {"type": "non_fast_forward"}
  ]
}
JSON
}

review_ruleset() {
  local checks="" c
  for c in "${REQUIRED_CHECKS[@]}"; do
    checks+="${checks:+,}"$'\n'"          {\"context\": \"$c\", \"integration_id\": $GITHUB_ACTIONS_APP_ID}"
  done
  cat <<JSON
{
  "name": "$REVIEW_NAME",
  "target": "branch",
  "enforcement": "active",
  "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
  "bypass_actors": [
    {"actor_id": null, "actor_type": "DeployKey", "bypass_mode": "always"}
  ],
  "rules": [
    {"type": "pull_request", "parameters": {
      "required_approving_review_count": 0,
      "require_code_owner_review": false,
      "dismiss_stale_reviews_on_push": false,
      "required_reviewers": [],
      "dismissal_restriction": {"enabled": false, "allowed_actors": []},
      "require_last_push_approval": false,
      "required_review_thread_resolution": false,
      "require_extra_approval_for_unattributed_changes": true,
      "allowed_merge_methods": ["merge", "squash"]
    }},
    {"type": "required_status_checks", "parameters": {
      "strict_required_status_checks_policy": false,
      "do_not_enforce_on_create": false,
      "required_status_checks": [$checks
      ]
    }}
  ]
}
JSON
}

verify() {
  echo "# Rules GitHub enforces on main:"
  gh api "repos/$REPO/rules/branches/main" --jq '.[] | {type, ruleset_id, parameters}'
  echo "# Rulesets, with their bypass actors:"
  gh api "repos/$REPO/rulesets" --jq '.[].id' | while read -r id; do
    gh api "repos/$REPO/rulesets/$id" --jq '{id, name, enforcement, conditions, bypass_actors, rules}'
  done
  echo "# Write deploy keys (must be exactly one, the stats publisher's):"
  gh api "repos/$REPO/keys" --jq '[.[] | select(.read_only == false) | {id, title, created_at}]'
}

prerequisites() {
  local ok=1 n
  gh auth status >/dev/null 2>&1 || { echo "not logged in to gh" >&2; exit 1; }
  if ! gh api "orgs/$ORG/teams/$TEAM" --jq .slug >/dev/null 2>&1; then
    echo "team $ORG/$TEAM does not exist: create it (it is the code owner) or set TEAM=" >&2; ok=0
  elif ! gh api -H "Accept: application/vnd.github.v3.repository+json" \
         "orgs/$ORG/teams/$TEAM/repos/$REPO" --jq '.permissions.push' 2>/dev/null | grep -qx true; then
    echo "team $ORG/$TEAM has no write access to $REPO: a code owner needs it" >&2; ok=0
  fi
  n=$(gh api "repos/$REPO/keys" --jq '[.[] | select(.read_only == false)] | length')
  if [ "$n" -gt 1 ]; then
    echo "$REPO has $n write deploy keys; every one would bypass review. Keep only the stats publisher's." >&2; ok=0
  elif [ "$n" -eq 0 ]; then
    echo "note: no write deploy key yet; the stats publisher's nightly push needs one (read-only keys are fine)" >&2
  fi
  if ! gh api "repos/$REPO/actions/secrets" --jq '.secrets[].name' | grep -qx LEAK_LINT_TERMS; then
    echo "secret LEAK_LINT_TERMS is not set on $REPO: leak-lint would fail every pull request" >&2; ok=0
  fi
  [ "$ok" -eq 1 ] || exit 1
}

# Read-only: print the live ruleset documents as one JSON array, with GET requests only.
live_rulesets() {
  local ids id docs=()
  ids=$(gh api -X GET "repos/$REPO/rulesets" --jq '.[].id') || return 1
  for id in $ids; do
    # Each response is parsed whole (gh prints the body as GitHub sent it, possibly over many lines), then kept on one line.
    docs+=("$(gh api -X GET "repos/$REPO/rulesets/$id" | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)))')") || return 1
  done
  printf '%s\n' "${docs[@]+"${docs[@]}"}" | python3 -c 'import json,sys; print(json.dumps([json.loads(l) for l in sys.stdin if l.strip()]))'
}

# check [FILE]: compare the rulesets this script would apply with the live ones (or the array in FILE).
# Writes nothing. Exit 0 when equal, 1 on any difference, 2 when the live ones cannot be read.
check() {
  local live_file="${1:-}" tmp live rc
  tmp=$(mktemp -d)
  history_ruleset >"$tmp/history.json"; review_ruleset >"$tmp/review.json"
  if [ -n "$live_file" ]; then
    live="$live_file"
  else
    live="$tmp/live.json"
    if ! live_rulesets >"$live"; then
      rm -rf "$tmp"; echo "cannot read the live rulesets of $REPO" >&2; return 2
    fi
  fi
  rc=0
  python3 - "$tmp/history.json" "$tmp/review.json" "$live" <<'PY' || rc=$?
import json, sys, difflib
# Keys GitHub adds to a stored ruleset that the script does not own.
VOLATILE = {"id", "node_id", "source", "source_type", "created_at", "updated_at", "_links", "current_user_can_bypass"}

def norm(doc):
    doc = {k: v for k, v in doc.items() if k not in VOLATILE}
    for rule in doc.get("rules", []):
        checks = (rule.get("parameters") or {}).get("required_status_checks")
        if isinstance(checks, list):
            rule["parameters"]["required_status_checks"] = sorted(checks, key=lambda c: json.dumps(c, sort_keys=True))
    doc["rules"] = sorted(doc.get("rules", []), key=lambda r: r.get("type", ""))
    return doc

def dump(doc):
    return json.dumps(doc, indent=2, sort_keys=True).splitlines()

try:
    wanted = [norm(json.load(open(p))) for p in sys.argv[1:3]]
    live = json.load(open(sys.argv[3]))
    if not isinstance(live, list) or not all(isinstance(d, dict) for d in live):
        raise ValueError("want a JSON array of ruleset documents")
except (OSError, ValueError) as e:
    print(f"cannot read the live rulesets: {e}", file=sys.stderr)
    sys.exit(2)
live = [norm(d) for d in live]
bad = 0
for w in wanted:
    same = [d for d in live if d.get("name") == w["name"]]
    if len(same) != 1:
        print(f'ruleset "{w["name"]}": {len(same)} live documents, want exactly 1')
        bad += 1
    elif same[0] != w:
        print(f'ruleset "{w["name"]}" differs (- script, + live):')
        print("\n".join(difflib.unified_diff(dump(w), dump(same[0]), "script", "live", lineterm="", n=2)))
        bad += 1
names = {w["name"] for w in wanted}
for d in live:
    if d.get("name") not in names:
        print(f'live ruleset "{d.get("name")}" is not in the script')
        bad += 1
print("rulesets match" if not bad else f"{bad} difference(s)")
sys.exit(1 if bad else 0)
PY
  rm -rf "$tmp"
  return "$rc"
}

upsert() {  # upsert NAME JSON
  local id
  id=$(gh api "repos/$REPO/rulesets" --jq ".[] | select(.name == \"$1\") | .id")
  if [ -n "$id" ]; then
    gh api -X PUT "repos/$REPO/rulesets/$id" --input - <<<"$2" --jq '"updated \(.id): \(.name)"'
  else
    gh api -X POST "repos/$REPO/rulesets" --input - <<<"$2" --jq '"created \(.id): \(.name)"'
  fi
}

case "${1:-}" in
  --dry-run) history_ruleset; review_ruleset ;;
  verify) verify ;;
  --check)
    if [ "$#" -eq 3 ] && [ "$2" = "--from" ]; then check "$3"
    elif [ "$#" -eq 1 ]; then check
    else echo "usage: $0 --check [--from FILE]" >&2; exit 2; fi ;;
  "")
    prerequisites
    upsert "$HISTORY_NAME" "$(history_ruleset)"
    upsert "$REVIEW_NAME" "$(review_ruleset)"
    verify ;;
  *) echo "usage: $0 [--dry-run | verify | --check [--from FILE]]" >&2; exit 2 ;;
esac
