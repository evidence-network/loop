#!/usr/bin/env bash
# Helpers for .github/workflows/live-daily.yml, sourced by its steps. The lab host, project, zone and lab user come from
# environment secrets (LIVE_VM, LIVE_PROJECT, LIVE_ZONE, LIVE_LAB_USER; secrets are masked in every log line, including step headers); nothing about the
# operator's infrastructure is committed. Each remote call runs the one command the host's sudoers rule allows.
set -u

for v in LIVE_VM LIVE_PROJECT LIVE_ZONE LIVE_LAB_USER; do
  [ -n "${!v:-}" ] || { echo "::error::environment secret $v is not set"; return 2 2> /dev/null || exit 2; }
  echo "::add-mask::${!v}"
done
export CLOUDSDK_CORE_PROJECT=$LIVE_PROJECT CLOUDSDK_CORE_DISABLE_PROMPTS=1

setstate() { echo "LIVE_STATE=$1" >> "$GITHUB_ENV"; LIVE_STATE=$1; }

# What a failure issue says besides the run link (loop#467): where the run failed and with which exit code. LIVE_NOTES lives
# for the job only. A host-side status or stage answer (entry.sh) is public by design, states and exit codes only, so its last
# lines may be quoted; any other failed call (gcloud, ssh) is reduced to the fixed keywords, as unreachable_reason says.
LIVE_NOTES=${RUNNER_TEMP:-${TMPDIR:-/tmp}}/live-fail-notes
note_host() { # WHERE EXIT-CODE ENTRY-OUTPUT
  { echo "$1: exit $2"; tail -n 5 <<< "$3" | cut -c1-300; } >> "$LIVE_NOTES"
}
note_call() { # WHERE EXIT-CODE FAILED-CALL-OUTPUT
  echo "$1: exit $2; $(unreachable_reason "$3")" >> "$LIVE_NOTES"
}

vm() { # SUBCOMMAND: start | status | stage; `cd /` first, or the lab user's find reports the CI account's home path in the public log
  timeout 150 gcloud compute ssh "$LIVE_VM" --zone "$LIVE_ZONE" --tunnel-through-iap --quiet --verbosity=error --strict-host-key-checking=no --ssh-flag=-q \
    --command "cd / && sudo -n -u $LIVE_LAB_USER /usr/local/sbin/loop-live-ci-entry $1" < /dev/null
}

# Only fixed keywords from a failed call reach the public log, never its text: that keeps names, host output and
# workflow commands (`::add-mask::`) out of it, and no secret can be cut in half by a truncation.
unreachable_reason() {
  grep -oE 'PERMISSION_DENIED|FAILED_PRECONDITION|NOT_FOUND|RESOURCE_EXHAUSTED|UNAUTHENTICATED|4003|4033|4047|4033|timed out|Connection (refused|closed|reset)|USER_PROJECT_DENIED|SERVICE_DISABLED|serviceusage|accessNotConfigured|Insufficient|oslogin|Permission denied|publickey|serviceAccountUser|osLogin|tunnelResourceAccessor|tunnelInstances|not authorized|Could not|Unable to' <<< "$1" | sort -u | tr '\n' ' ' | grep . || echo "no known error keyword"
}

# One-shot check of which gcloud step the CI account is refused at; prints ok/fail per step, never their output.
probe_access() {
  local n=0 t out rc
  for t in instances project os-login ssh; do
    n=$((n + 1))
    out=$(case $t in
      instances) timeout 60 gcloud compute instances describe "$LIVE_VM" --zone "$LIVE_ZONE" ;;
      project) timeout 60 gcloud compute project-info describe ;;
      os-login) timeout 60 gcloud compute os-login describe-profile ;;
      ssh) timeout 60 gcloud compute ssh "$LIVE_VM" --zone "$LIVE_ZONE" --tunnel-through-iap --dry-run ;;
    esac < /dev/null 2>&1) && rc=0 || rc=$?
    if [ "$rc" -eq 0 ]; then echo "::notice::access probe $n: ok"
    else echo "::warning::access probe $n: fail rc=$rc bytes=${#out}: $(probe_words "$out") / $(unreachable_reason "$out")"; fi
  done
}

# Probe failures print generic words only (a fixed list, case-insensitive), so the log shows the shape of an error without its text.
probe_words() {
  grep -oiE '\b(40[0-9]|429|50[0-9])\b|permission|denied|forbidden|disabled|enabled|not found|does not exist|quota|billing|invalid|expired|scope|token|credential|authentication|authorization|unauthorized|required|missing|profile|account|policy|constraint|restricted|consumer|consumer_invalid|user project|login|metadata|key|import|public key|impersonat' <<< "$1" | tr 'A-Z' 'a-z' | sort -u | tr '\n' ',' | grep . || echo "no known word"
}

start_run() {
  local out rc
  # A harvest-only dispatch (after a failed harvest) starts nothing: it polls the result of today's run.
  if [ "${HARVEST_ONLY:-false}" = true ]; then setstate waiting; return 0; fi
  out=$(vm start 2>&1) && rc=0 || rc=$?
  echo "$out"
  case $rc in
    0) setstate waiting ;;
    10 | 11) setstate skipped; echo "::notice::live run not started: $(echo "$out" | grep -a -E '^(skipped|refused):' | head -1)" ;;
    *) setstate failed; note_call "start" "$rc" "$out"; echo "::error::the run did not start (exit $rc)"; return 1 ;;
  esac
}

# Poll for up to MINUTES; one transient ssh failure (255) is tolerated five times in a row.
wait_run() {
  local end=$((SECONDS + $1 * 60)) bad=0 out rc live_rc
  while [ "$SECONDS" -lt "$end" ]; do
    out=$(vm status 2>&1) && rc=0 || rc=$?
    case $rc in
      20) bad=0 ;;
      0) echo "$out"
         # live_daily.sh's own exit code: 0, 1 and 8 are packed runs; 3 is a busy lab (a skip); the rest ran and packed nothing.
         live_rc=$(sed -n 's/^rc=//p' <<< "$out" | tail -1)
         case $live_rc in
           0 | 1 | 8) setstate done ;;
           3) setstate skipped; echo "::notice::the lab was busy" ;;
           *) setstate failed; note_host "live_daily.sh ended without a pack" "$live_rc" "$out"; echo "::error::the run ended without a pack"; return 1 ;;
         esac
         return 0 ;;
      21) echo "$out"; setstate failed; note_host "the run died without a result" 21 "$out"; return 1 ;;
      22) echo "$out"; setstate timeout; note_host "the run passed 5 hours and was killed" 22 "$out"; return 1 ;;
      *) bad=$((bad + 1)); echo "::warning::status unreachable (rc=$rc, try $bad): $(unreachable_reason "$out")"
         [ "$bad" -eq 1 ] && probe_access
         [ "$bad" -ge 5 ] && { setstate failed; note_call "status unreachable five times" "$rc" "$out"; echo "::error::status unreachable"; return 1; } ;;
    esac
    sleep 120
  done
  return 0
}

# The pull request is opened with the App token, whose events start the pull_request checks. Until that is shown to
# work alone, also start each required check by dispatch on the harvest branch with the job's own token.
dispatch_checks() { # BRANCH
  local wf failed=0 r
  for wf in nodes reports personal-data leak-lint dco stats harvest-allowlist ecosystem-gate versions; do
    GH_TOKEN=${WORKFLOW_TOKEN:-${GH_TOKEN:-}} gh workflow run "$wf.yml" --ref "$1" || { r=$?; echo "::error::could not dispatch $wf on $1"; echo "harvest: could not dispatch the $wf check: exit $r" >> "$LIVE_NOTES"; failed=1; }
  done
  return $failed
}

# The gate verdict of a harvest, read from its pull request (live_harvest.py writes it only there). A REGRESSION is the loop
# getting worse: the run turns red and the failure issue is opened or kept open (loop#680); a refused payment alone is not one.
# A verdict that cannot be read fails too, so a run is never closed as good unread.
judge_gate() { # BRANCH
  local body gate
  body=$(gh pr view "$1" --json body --jq .body 2>&1) || { setstate harvest-failed; echo "harvest: could not read the gate verdict of $1: exit 1" >> "$LIVE_NOTES"; echo "::error::could not read the harvest pull request"; return 1; }
  [ "$(grep -c '^- Gate: ' <<< "$body")" = 1 ] || { setstate harvest-failed; echo "harvest: not exactly one gate verdict in the pull request of $1: exit 1" >> "$LIVE_NOTES"; echo "::error::not exactly one gate verdict in the harvest pull request"; return 1; }
  gate=$(tr -d '\r' <<< "$body" | awk '/^- Gate: /{on=1; sub(/^- Gate: /, ""); print; next} on && /^- /{exit} on')
  # Only live_harvest.py's two good verdicts are good; anything else but a REGRESSION is unknown and fails.
  case $gate in
    "the baseline moved to this run" | "the run's payment was refused (06 NOT_CHECKED), so the baseline did not move; no other step regressed") return 0 ;;
    REGRESSION:*) ;;
    *) setstate harvest-failed; echo "harvest: unknown gate verdict in the pull request of $1: exit 1" >> "$LIVE_NOTES"; echo "::error::unknown gate verdict in the harvest pull request"; return 1 ;;
  esac
  setstate regression
  { echo "the findings are in the pull request of $1; gate:"; echo "$gate"; } >> "$LIVE_NOTES"
  echo "::error::gate REGRESSION: ${gate#REGRESSION: }"
  return 1
}

# Both run even when the other fails: a regression must be reported even when a check could not be dispatched.
dispatch_and_judge() { # BRANCH JUDGE(0|1)
  local failed=0 judged=0
  dispatch_checks "$1" || failed=1
  [ "$2" = 1 ] && { judge_gate "$1" || judged=1; }
  [ "$judged" = 0 ] || return 1
  [ "$failed" = 0 ] || { setstate harvest-failed; return 1; }
}

harvest() {
  local out name rc auth
  # The App token pushes the branch and opens the pull request, so the pull request starts its own checks (loop#395).
  [ -n "${GH_TOKEN:-}" ] || { setstate harvest-failed; echo "harvest: no App token minted (HARVEST_APP_* secrets): exit 1" >> "$LIVE_NOTES"; echo "::error::no harvest App token (HARVEST_APP_* secrets)"; return 1; }
  auth=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 | tr -d '\n')
  echo "::add-mask::$auth"
  export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="http.https://github.com/.extraheader" GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $auth"
  out=$(vm stage 2>&1) && rc=0 || rc=$?
  echo "$out"
  [ "$rc" = 0 ] || { setstate failed; note_call "stage" "$rc" "$out"; echo "::error::stage failed (exit $rc)"; return 1; }
  name=$(sed -n 's/^name=\([^ ]*\) .*/\1/p' <<< "$out")
  [[ $name =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}-live-[1-9][0-9]*$ ]] || { setstate failed; echo "stage: the host named no valid run: exit 1" >> "$LIVE_NOTES"; echo "::error::bad run name"; return 1; }
  git config user.name "github-actions[bot]"
  git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  rc=0
  out=$(LIVE_HARVEST_IAP=1 LIVE_HARVEST_VM=$LIVE_VM LIVE_HARVEST_ZONE=$LIVE_ZONE LIVE_HARVEST_REMOTE_DIR=/tmp/loop-live-out-$name \
    python3 -B scripts/live_harvest.py --name "$name" < /dev/null 2>&1) || rc=$?
  echo "$out"
  # A harvest-only retry after the branch was pushed: the pull request exists; only the checks may be missing.
  if [ "$rc" = 4 ] && grep -q "origin already has live-harvest/$name" <<< "$out"; then
    echo "::notice::the findings branch exists; dispatching its checks again"
    dispatch_and_judge "live-harvest/$name" 1
    return
  fi
  echo "harvest_rc=$rc" >> "$GITHUB_ENV"
  # exit 0: PR open and the baseline moved; 1: PR open, baseline unmoved (a regression or a refused payment)
  [ "$rc" = 1 ] && echo "::warning::findings PR opened; the baseline did not move (regression or refused payment)"
  [ "$rc" -le 1 ] || { setstate harvest-failed; echo "harvest: exit $rc (live_harvest.py; its output is in the run log)" >> "$LIVE_NOTES"; return 1; }
  dispatch_and_judge "live-harvest/$name" "$rc"
}

# The label the coordinator's watchdog scans to route a failure to a fixing lane (loop#467). It goes only on this issue:
# live-daily.yml runs from main against our own lab nodes, so every failure reported here is ours to fix. A failed step from
# an outside operator's node is a loop-step-NN issue (live-alerts.yml), which never carries it.
PICKUP_LABEL="live-failure-pickup"

# The wait steps ran out of time: no step failed, so the state itself is the note.
out_of_time() { setstate timeout; echo "wait: no result after seven waits of 45 minutes: exit 22" >> "$LIVE_NOTES"; }

# A skipped or refused run started nothing, so it must not end green (loop#691): the run cancels itself. When that fails or
# has no effect the step fails, so the run is red; neither outcome opens or closes a failure issue.
cancel_skipped() {
  gh run cancel "$GITHUB_RUN_ID" -R "$GITHUB_REPOSITORY" || { echo "::error::the run started nothing and could not be cancelled"; return 1; }
  sleep "${CANCEL_WAIT:-120}" # the runner stops this step when the cancellation arrives
  echo "::error::the run started nothing and the cancellation did not take effect"
  return 1
}

FAILURE_TITLE="loop-live-failed"

open_failure_issue() { gh issue list --state open --search "\"$FAILURE_TITLE\" in:title" --json number --jq '.[0].number // empty'; }

# The workflow step that failed, from the run's own job record; best effort, empty when the API says nothing.
failed_step() {
  gh api "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/jobs" \
    --jq '[.jobs[].steps[] | select(.conclusion == "failure" or .conclusion == "cancelled") | .name] | join(", ")' 2> /dev/null || true
}

report_failure() { # STATE
  local n body step notes=""
  step=$(failed_step)
  [ -s "$LIVE_NOTES" ] && notes=$(head -c 1500 "$LIVE_NOTES")
  local what="did not complete"
  [ "$1" = regression ] && what="completed with a gate regression"
  body="The daily live run on $(date -u +%F) $what: state \`$1\`. Run: $GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID
Failed workflow step: ${step:-not recorded (see the run)}.${notes:+
Exit codes and last lines the run recorded:
\`\`\`
$notes
\`\`\`}"
  gh label create "$PICKUP_LABEL" --color D93F0B --description "a live-daily failure on our own lab nodes; an agent picks it up and fixes it" 2>/dev/null || true
  n=$(open_failure_issue)
  # The record comes first and the label is best effort: the step runs under bash -e, and a failed label call must not
  # lose the failure report or stop the issue from being opened.
  if [ -n "$n" ]; then
    gh issue comment "$n" --body "$body"
    gh issue edit "$n" --add-label "$PICKUP_LABEL" || echo "::warning::could not add $PICKUP_LABEL to #$n"
  else
    gh issue create --title "$FAILURE_TITLE" --label "$PICKUP_LABEL" --body "$body" ||
      { echo "::warning::could not open the issue with $PICKUP_LABEL; opening it without"; gh issue create --title "$FAILURE_TITLE" --body "$body"; }
  fi
}

# A green run (the findings pull request is open) closes the open failure issue and links itself there (loop#467).
close_failure() {
  local n
  n=$(open_failure_issue)
  [ -n "$n" ] || return 0
  gh issue comment "$n" --body "The daily live run on $(date -u +%F) completed: $GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID. Closing; the next failure opens a new issue."
  gh issue close "$n"
}
