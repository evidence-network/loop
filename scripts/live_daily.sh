#!/usr/bin/env bash
# One unattended live run of the loop on the lab host (evidence-network/loop#308): the run a scheduled task starts
# once a day (loop#314). It runs the multi-pass live-17 ran by hand, inside the lab payment guard:
#
#   scripts/live_daily.sh [--dry-run]
#
# Run it on the lab host as the lab operator, from a dedicated clone of this repository whose HEAD is origin/main
# (it fetches and refuses otherwise: steps 05 and 12 read nodes/ and revocations from main). In order:
#
#   1. take $LAB_DIR/run/LIVE_RUN (asg-lab-rebuild skips a host that has one); refuse when it exists, or when a
#      lab.sh or loop.sh process runs; the lock is removed on every exit, a kill included (not SIGKILL)
#   2. scripts/resolve_deps.py resolves every floating versions.lock row once (LOOP_DEPS); lab/lab.sh tools installs every step's tools at those commits for this head into LIVE_TOOLS, then lab/lab.sh check,
#      lab/lab.sh put-src (the second host gets this commit's lab/ and scripts/) and lab/lab.sh running: a setup that fails, pin drift, a node down or on another build, or the lab's test witness down stops the run. tools comes
#      first because check fails on the last tools record: a day whose tools failed is retried the next day.
#      When check finds drift (a floating row moved on: loop#543) and LAB_STAGE_DIR is set, the lab is rolled onto the resolved build
#      first: lab/lab.sh stage (once, here), put-staged (the same staged dir to the second host), then lab/lab.sh roll with
#      scripts/live_env_repoint.py as its env step, then check again. A lab that already matches is not rolled. A stage, put or roll
#      that fails stops the run naming the step; roll's own rollback leaves the lab on its previous build, so the run never goes on a mixed one
#   3. the window: this run's start, at its whole minute (the plugin stamps records to the minute), goes into
#      population/live/population.json as window.from for steps 06-08 and into LOOP_SEALED_SINCE for 05; the file
#      is restored on exit
#   4. one lab/lab.sh exchange, never retried (lab-2 pays lab-1 1,000 msat; lab-3 asks too and pays 1,000 msat,
#      which lab-1 pays back (step 8b); with no funds it gets 402, loop#384). The call has LIVE_EXCHANGE_TIMEOUT. When
#      LOOP_LIVE_MARKER is set (ops/live-ci/entry.sh), every other UTC date the call can pay on has its started-<date>
#      mark taken beside it first; a mark another run holds stops the run with nothing paid (loop#692). If lab-2's request does not succeed, step 06 is written here NOT_CHECKED, stating
#      the HTTP status seen (loop#321)
#      Each asker's status goes into the run record (exchange.askers), lab-3's included.
#      With LAB_TWINS=1, then one lab/lab.sh twins: the pair step 09 judges today (loop#767). A day without one is
#      09 NOT_CHECKED; the second in a row exits 1.
#   5. wait LIVE_CHECKPOINT_WAIT seconds (default 360) for each node's checkpoint over the exchange
#   6. steps 04, 05, bundles, 06, 09, stage 1 (01 02 03 12 07, then 08, which reproduces the earlier ones), 10, 11,
#      into findings/<UTC date>-live-<N>, N the next unused for that date in findings/, the held runs, the unpacked
#      ones (see 9) and the packed ones (a plain <date>-live counts as 1)
#   7. check_no_preimages.py, check_personal_data.py and a search for the lab's invite token over the findings (any
#      hit moves the findings out of the clone to $LIVE_HELD_DIR and nothing is packed), then steps/finding.py check
#   8. ecosystem_gate.py update on a copy of baseline/live.json, then check against baseline/live.json
#   8b. scripts/lab_circulate.py: when lab-3's request was answered 200 (its 1,000 msat charge settled), lab-1 pays lab-3 the
#      same amount back once through the guarded lab-to-lab payment (loop#384); otherwise nothing is paid. No balance or
#      ledger decides. The outcome goes into the record (circulate), and a refusal changes nothing else
#   8c. lab/goose.sh pay (loop#363): the Goose ecosystem's live run, last, after the Mesh pass has finished and its window
#      is restored: two Goose nodes, step 06 one real payment lab-1 to lab-2 of 1,000 msat inside the same lab guard
#      (goose_lightning.py refuses first when the day's log or lab-1's wallet leaves no room). The findings are
#      findings/goose/<UTC date>-live, put through the same privacy checks and steps/finding.py check as the Mesh run's.
#      It cannot change the Mesh result: a Goose pass that fails, is refused, is held or finds that its name is taken
#      leaves the Mesh findings, the exit code and the pack as they were; its outcome goes into the run record (goose)
#   9. $LIVE_OUT_DIR/<name>.tgz (the findings directory, and the Goose one when 8c produced it), its .sha256, and <name>.json, the run's record
#      (head, start, window, exchange outcome, each step's result, the gate's rc). Commits and pushes nothing. The findings
#      directory does not stay in the clone (the tgz holds it): a run that stopped before packing leaves it in
#      $LIVE_OUT_DIR/unpacked/<name>, which keeps its N taken, so the next run starts from a clean tree.
#
# --dry-run prints the plan, the name it would take and the checks it would make, and changes nothing (no lock,
# no fetch, no exchange).
#
# Exit: 0 the run finished and its findings are packed; 1 the same, but the gate found a regression against
# baseline/live.json; 2 usage or setup; 3 another run holds the lab (LIVE_RUN, lab.sh or loop.sh); 4 the clone is
# not a clean origin/main (3 also: the exchange's UTC date already has a start mark, loop#692); 5 the floating dependencies did not resolve, or lab.sh tools, check, the lab roll or running failed; 6 finding.py check refused the findings;
# 7 a privacy check hit, findings held; 8 the run finished and is packed, but its one payment was refused, so 06 is
# NOT_CHECKED and the baseline must not move (no other step regressed; one that did makes it 1). Every refusal
# prints one line "live_daily: <reason>".
#
# Environment:
#   LOOP_LIVE_ENV         a file to source first for the lab's environment (LAB_DIR, MESH_LLM_BIN, CAPSULES_BIN,
#                         LAB_PAYMENTS, LAB_TWINS...), such as the lab operator's labenv file; optional
#   LAB_DIR               the lab directory (lab/lab.sh); required, here or from LOOP_LIVE_ENV
#   LIVE_TOOLS            the steps' LOOP_TOOLS: where lab.sh tools installs and the steps run them from (default
#                         ~/.cache/evidence-network-loop-live, the daily run's own, so no other clone's tools change)
#   LIVE_STEP_TIMEOUT     seconds each lab.sh call (but exchange and the roll's) and step 10 or 11 may take (default 3600; loop.sh still limits each
#                         stage 1 step to LOOP_STEP_TIMEOUT); one that runs over is killed and its step is a FAIL
#   LAB_STAGE_DIR         where lab.sh stage builds (30 GiB free; the second host's loop-lab-remote environment holds the same path); with it, drift is
#                         rolled away; without it, drift stops the run as before
#   LIVE_ROLL             0: never roll, drift stops the run (default 1)
#   LIVE_STAGE_TIMEOUT    seconds lab.sh stage may take (default 10800: a mesh-llm whose pinned Skippy commit is no release builds its runtime from source, loop#659); LIVE_PUT_TIMEOUT put-staged (default 1200), LIVE_ROLL_TIMEOUT the roll (default 2400), then LIVE_ROLL_GRACE (default 1800)
#                         for the roll's own rollback after its TERM; LIVE_HARD_LIMIT (default 17400, under entry.sh's 5 h kill) is what each
#                         of these must still fit in when it starts, or the run stops before touching the lab
#   LIVE_TWINS_TIMEOUT    seconds lab.sh twins may take, with LAB_TWINS=1 (default 900, at most 3600)
#   LIVE_EXCHANGE_TIMEOUT seconds lab.sh exchange may take (default 600, at most 3600)
#   LOOP_LIVE_MARKER      the start day's mark, set by ops/live-ci/entry.sh; none on a run started by hand
#   LIVE_CHECKPOINT_WAIT  seconds to wait after the exchange (default 360: a node cuts a checkpoint 300 s after activity)
#   LIVE_OUT_DIR          where the tgz and the run record go, and unpacked/ (mode 700) for findings of a run that
#                         stopped before packing (default $LAB_DIR/out/live)
#   LIVE_HELD_DIR         where findings that fail a privacy check go (default $LAB_DIR/held, mode 700)
#   LIVE_LAB_SH           the lab.sh to run (default lab/lab.sh here; tests use a stand-in)
#   LIVE_CIRCULATE        the executable step 8b runs (default scripts/lab_circulate.py; tests use a stand-in)
#   LIVE_STEPS_DIR        where steps 10 and 11 are (default steps/ here; tests use stand-ins)
#   LIVE_GOOSE_SH         the goose.sh step 8c runs (default lab/goose.sh here; tests use a stand-in)
#   LIVE_REPORT_TIMEOUT   seconds step 11 may take (default 7200), and at most what is left of LIVE_HARD_LIMIT less 900 s
#   LIVE_GOOSE_TIMEOUT    seconds step 8c's goose.sh pay may take (default 1800); it also gets at most the time left before
#                         LIVE_DEADLINE (default 16800 s after the start, under entry.sh's 5 h kill) minus a margin, and is
#                         skipped when that is under 600 s, so a slow Goose pass cannot cost the Mesh pack
set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1

ROOT=$(cd "$(dirname "$0")/.." && pwd)
DRY=0
case "${1:-}" in
  --dry-run) DRY=1; shift ;;
  -h | --help) sed -n '5p' "$0" | sed 's/^#   //' >&2; exit 2 ;;
esac
[ "$#" -eq 0 ] || { echo "usage: scripts/live_daily.sh [--dry-run]" >&2; exit 2; }

refuse() { # CODE REASON
  echo "live_daily: $2" >&2
  exit "$1"
}
log() { echo "live_daily: $*" >&2; }

if [ -n "${LOOP_LIVE_ENV:-}" ]; then
  [ -r "$LOOP_LIVE_ENV" ] || refuse 2 "LOOP_LIVE_ENV $LOOP_LIVE_ENV is not readable"
  # shellcheck disable=SC1090
  . "$LOOP_LIVE_ENV" > /dev/null || refuse 2 "sourcing LOOP_LIVE_ENV failed"
fi
cd "$ROOT" || exit 2 # an env file may cd elsewhere
[ -n "${LAB_DIR:-}" ] || refuse 2 "set LAB_DIR (or LOOP_LIVE_ENV)"
LAB_DIR=${LAB_DIR%/}
export LAB_DIR
LAB_SH=${LIVE_LAB_SH:-$ROOT/lab/lab.sh}
STEPS=${LIVE_STEPS_DIR:-$ROOT/steps}
CIRCULATE=${LIVE_CIRCULATE:-$ROOT/scripts/lab_circulate.py}
GOOSE_SH=${LIVE_GOOSE_SH:-$ROOT/lab/goose.sh}
WAIT=${LIVE_CHECKPOINT_WAIT:-360}
STEP_TIMEOUT=${LIVE_STEP_TIMEOUT:-3600}
# Step 11 alone: a stopgap while a publish costs time in the size of the node's book (loop#695, capsule-evidence#1105).
REPORT_TIMEOUT=${LIVE_REPORT_TIMEOUT:-7200}
GOOSE_TIMEOUT=${LIVE_GOOSE_TIMEOUT:-1800}
STAGE_TIMEOUT=${LIVE_STAGE_TIMEOUT:-10800}
PUT_TIMEOUT=${LIVE_PUT_TIMEOUT:-1200}
ROLL_TIMEOUT=${LIVE_ROLL_TIMEOUT:-2400}
ROLL_GRACE=${LIVE_ROLL_GRACE:-1800}
HARD_S=${LIVE_HARD_LIMIT:-17400}
EXCHANGE_TIMEOUT=${LIVE_EXCHANGE_TIMEOUT:-600}
TWINS_TIMEOUT=${LIVE_TWINS_TIMEOUT:-900}
ROLL_ON=${LIVE_ROLL:-1}
DEADLINE_S=${LIVE_DEADLINE:-16800}
START_S=$(date +%s)
export LOOP_TOOLS=${LIVE_TOOLS:-$HOME/.cache/evidence-network-loop-live}
OUT_DIR=${LIVE_OUT_DIR:-$LAB_DIR/out/live}
HELD_DIR=${LIVE_HELD_DIR:-$LAB_DIR/held}
LOCK=$LAB_DIR/run/LIVE_RUN
POP=population/live/population.json
[[ $WAIT =~ ^[0-9]+$ ]] || refuse 2 "LIVE_CHECKPOINT_WAIT must be a whole number of seconds"
[[ $GOOSE_TIMEOUT =~ ^[1-9][0-9]*$ && $DEADLINE_S =~ ^[1-9][0-9]*$ ]] || refuse 2 "LIVE_GOOSE_TIMEOUT and LIVE_DEADLINE must be positive whole numbers of seconds"
[[ $STAGE_TIMEOUT =~ ^[1-9][0-9]*$ && $ROLL_TIMEOUT =~ ^[1-9][0-9]*$ && $PUT_TIMEOUT =~ ^[1-9][0-9]*$ && $ROLL_GRACE =~ ^[1-9][0-9]*$ && $HARD_S =~ ^[1-9][0-9]*$ ]] || refuse 2 "LIVE_STAGE_TIMEOUT, LIVE_PUT_TIMEOUT, LIVE_ROLL_TIMEOUT, LIVE_ROLL_GRACE and LIVE_HARD_LIMIT must be positive whole numbers of seconds"
[[ $STEP_TIMEOUT =~ ^[1-9][0-9]*$ ]] || refuse 2 "LIVE_STEP_TIMEOUT must be a positive whole number of seconds"
[[ $REPORT_TIMEOUT =~ ^[1-9][0-9]*$ ]] || refuse 2 "LIVE_REPORT_TIMEOUT must be a positive whole number of seconds"
[[ $TWINS_TIMEOUT =~ ^[1-9][0-9]{0,3}$ ]] && [ "$TWINS_TIMEOUT" -le 3600 ] || refuse 2 "LIVE_TWINS_TIMEOUT must be a whole number of seconds from 1 to 3600"
[[ $EXCHANGE_TIMEOUT =~ ^[1-9][0-9]{0,3}$ ]] && [ "$EXCHANGE_TIMEOUT" -le 3600 ] || refuse 2 "LIVE_EXCHANGE_TIMEOUT must be a whole number of seconds from 1 to 3600"
command -v timeout > /dev/null || refuse 2 "needs timeout (GNU coreutils) on PATH"

STARTED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
SINCE=${STARTED_AT:0:16}:00Z
DAY=${STARTED_AT:0:10}

# The next unused <DAY>-live-<N>: one past the highest the day has taken in findings/, among held runs, runs left in
# $OUT_DIR/unpacked and packed runs (their tgz or record), a plain <DAY>-live counting as 1.
next_name() {
  local d n max=0
  for d in "$ROOT/findings/$DAY"-live* "$HELD_DIR/$DAY"-live* "$OUT_DIR/unpacked/$DAY"-live* "$OUT_DIR/$DAY"-live*.json "$OUT_DIR/$DAY"-live*.tgz; do
    [ -e "$d" ] || continue
    d=${d##*/}
    d=${d%.json}
    d=${d%.tgz}
    if [ "$d" = "$DAY-live" ]; then n=1
    elif [[ $d =~ ^$DAY-live-([0-9]+)$ ]]; then n=$((10#${BASH_REMATCH[1]}))
    else continue
    fi
    [ "$n" -gt "$max" ] && max=$n
  done
  echo "$DAY-live-$((max + 1))"
}

# Another run on the lab: a process running a lab.sh or loop.sh script, from any clone, as the program or as a shell's
# script argument (`lab/lab.sh ...`, `bash lab/lab.sh ...`); not a process that only names one (an editor, a grep).
# This script starts its own only after this check.
other_run() {
  local p args w found=1
  for p in $(pgrep -f -- '(lab|loop)\.sh'); do
    [ "$p" = "$$" ] && continue
    args=$(ps -o args= -p "$p") || continue
    read -r -a w <<< "$args"
    if [[ ${w[0]##*/} =~ ^(bash|sh|dash|zsh)$ ]]; then
      w=("${w[@]:1}")
      # The shell's own options come before the script: -x, -eu, -o pipefail, +o posix.
      while [[ ${w[0]:-} == [-+]* ]]; do
        [[ ${w[0]} == [-+][oO] ]] && w=("${w[@]:1}")
        w=("${w[@]:1}")
      done
    fi
    case "${w[0]:-}" in lab.sh | */lab.sh | loop.sh | */loop.sh) echo "$p $args"; found=0 ;; esac
  done
  return $found
}
sha256() { if command -v sha256sum > /dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }

NAME=$(next_name)
OUT=$ROOT/findings/$NAME
GNAME=$DAY-live # the Goose run's findings/goose/ name (8c)
GOUT=$ROOT/findings/goose/$GNAME

if [ "$DRY" = 1 ]; then
  echo "live_daily --dry-run at $(git -C "$ROOT" rev-parse --short HEAD 2> /dev/null || echo '<no git>'); nothing is changed"
  [ -e "$LOCK" ] && echo "  NOTE: $LOCK exists: a real run would refuse (exit 3)"
  other_run > /dev/null && echo "  NOTE: a lab.sh or loop.sh process runs: a real run would refuse (exit 3)"
  cat << EOF
  1. take $LOCK; git fetch origin main; HEAD must be origin/main with no tracked change
  2. $LAB_SH tools into LOOP_TOOLS=$LOOP_TOOLS; $LAB_SH check; on drift${LAB_STAGE_DIR:+ (LAB_STAGE_DIR=$LAB_STAGE_DIR)}: $LAB_SH stage, $LAB_SH put-staged <staged dir>, $LAB_SH roll <staged dir> ${LOOP_LIVE_ENV:-<LOOP_LIVE_ENV>}
     (env step scripts/live_env_repoint.py), then $LAB_SH check again; $LAB_SH put-src; $LAB_SH running
  3. window.from = $SINCE in $POP (restored on exit); LOOP_SEALED_SINCE=$SINCE
  4. $LAB_SH exchange, once: lab-2 pays lab-1 1,000 msat (lab-3 asks too); a refusal leaves 06 NOT_CHECKED, no retry
  5. wait ${WAIT}s for the checkpoints
  6. LAB_OUT=findings/$NAME: lab.sh admit, deal, bundles, settle, dispute, loop; $STEPS/10-judge, $STEPS/11-report
  7. check_no_preimages.py, check_personal_data.py, invite token search (a hit: held in $HELD_DIR); steps/finding.py check
  8. ecosystem_gate.py update on a copy of baseline/live.json, check against baseline/live.json
  8b. scripts/lab_circulate.py: when lab-3's request got 200, lab-1 pays lab-3 1,000 msat back, once (a second real payment)
  8c. $GOOSE_SH pay as the last pass: findings/goose/$GNAME, lab-1 pays lab-2 1,000 msat once (a third real payment); its privacy
      checks and finding.py check; it never changes the Mesh result
  9. $OUT_DIR/$NAME.tgz, $NAME.tgz.sha256, $NAME.json
EOF
  exit 0
fi

# --- 1. the lock, other runs, the clone -------------------------------------------------------------------------
mkdir -p "$LAB_DIR/run" || refuse 2 "cannot make $LAB_DIR/run"
if ! (set -o noclobber; printf '{"pid": %d, "started": "%s"}\n' "$$" "$STARTED_AT" > "$LOCK") 2> /dev/null; then
  refuse 3 "$LOCK exists ($(head -c 200 "$LOCK" 2> /dev/null)): another live run holds the lab, or one was killed; remove it only after checking"
fi
CHILD=""
ROLLING=0
KEEP_LOCK=0 # set when a roll leaves the lab in a state only a person should judge: the lock then stays, so no run starts on it
POP_TOUCHED=0
OWN_OUT=0
OWN_GOUT=0
# Each process is stopped as it is listed, so a stopped parent cannot start another before the TERM; then all get it.
tree() { local c; kill -STOP "$1" 2> /dev/null; echo "$1"; for c in $(pgrep -P "$1"); do tree "$c"; done; }
kill_tree() {
  local all
  all=$(tree "$1")
  # shellcheck disable=SC2086
  kill -TERM $all 2> /dev/null; kill -CONT $all 2> /dev/null
}
# The run leaves no findings in the clone, so the next run starts from a clean tree: a packed run's copy is in its tgz;
# one that stopped before packing goes to $OUT_DIR/unpacked/$NAME (mode 700, since it may not have been scanned yet;
# its N stays taken, see next_name).
leave_clone() {
  if [ "$OWN_GOUT" = 1 ] && [ -d "$GOUT" ]; then
    if [ -f "$OUT_DIR/$NAME.tgz" ]; then rm -rf "$GOUT"
    else mkdir -p "$OUT_DIR/unpacked" && chmod 700 "$OUT_DIR/unpacked" && [ ! -e "$OUT_DIR/unpacked/goose-$GNAME" ] \
      && mv "$GOUT" "$OUT_DIR/unpacked/goose-$GNAME" && log "the Goose findings stay unpacked in $OUT_DIR/unpacked/goose-$GNAME"
    fi || log "could not move $GOUT out of the clone: remove it by hand before the next run"
  fi
  [ "$OWN_OUT" = 1 ] && [ -d "$OUT" ] || return 0
  if [ -f "$OUT_DIR/$NAME.tgz" ]; then rm -rf "$OUT"
  else mkdir -p "$OUT_DIR/unpacked" && chmod 700 "$OUT_DIR/unpacked" && [ ! -e "$OUT_DIR/unpacked/$NAME" ] \
    && mv "$OUT" "$OUT_DIR/unpacked/$NAME" && log "the findings stay unpacked in $OUT_DIR/unpacked/$NAME"
  fi || log "could not move $OUT out of the clone: remove it by hand before the next run"
}
cleanup() {
  if [ -n "$CHILD" ]; then
    kill_tree "$CHILD"
    # A roll cut off by a signal rolls itself back in its EXIT trap: the lock stays until that has finished.
    if [ "$ROLLING" = 1 ]; then
      # Cut off mid-roll: its own rollback runs, but nothing here proves it finished, so the lock stays for a person to clear after looking.
      KEEP_LOCK=1
      local w=0
      while other_run > /dev/null && [ "$w" -lt "$ROLL_GRACE" ]; do sleep 1; w=$((w + 1)); done
      if other_run > /dev/null; then
        log "the lab roll was still running after ${ROLL_GRACE}s: the lab's state is unknown, $LOCK stays, a person must look (kit under $LAB_DIR/roll/)"
      else
        log "the run was stopped during the lab roll; its rollback has ended, $LOCK stays until a person has checked the lab (kit under $LAB_DIR/roll/)"
      fi
    fi
  fi
  leave_clone
  [ "$POP_TOUCHED" = 1 ] && git -C "$ROOT" checkout -q -- "$POP"
  [ "$KEEP_LOCK" = 1 ] || rm -f "$LOCK"
}
trap cleanup EXIT
trap 'log "stopped by a signal"; exit 143' INT TERM HUP
# A long command runs in the background and is waited on, so a signal stops the run at once and its tree is killed.
waited() { "$@" & CHILD=$!; wait "$CHILD"; local rc=$?; CHILD=""; return $rc; }
# The same, killed after STEP_TIMEOUT seconds (exit 124).
bounded() { waited timeout -k 30 "$STEP_TIMEOUT" "$@"; }
# bounded_for SECONDS KILL_GRACE COMMAND...: the same with its own limits (the roll's grace lets its own rollback finish after the TERM).
bounded_for() { waited timeout -k "$2" "$1" "${@:3}"; }
# The lab roll (loop#543): reached only when check found drift. Each phase stops the run (exit 5), naming itself.
roll_lab() {
  local out="$LAB_DIR/logs/live-stage.out" left staged
  [ "$ROLL_ON" != 0 ] || refuse 5 "lab.sh check failed: pin drift against versions.lock (see $LAB_DIR/build.json); LIVE_ROLL=0, so the lab is not rolled"
  [ -n "${LAB_STAGE_DIR:-}" ] || refuse 5 "lab.sh check failed: pin drift against versions.lock (see $LAB_DIR/build.json), and LAB_STAGE_DIR is not set, so the lab cannot be rolled"
  [ -n "${LOOP_LIVE_ENV:-}" ] || refuse 5 "lab.sh check failed: pin drift against versions.lock, and LOOP_LIVE_ENV is not set, so the roll has no env file to repoint"
  log "lab.sh check found drift: staging the resolved build and rolling the lab onto it"
  # Before the time left is counted: what pruning takes is not left for the stage, the roll or its rollback.
  bounded_for 900 30 "$LAB_SH" prune-caches > "$LAB_DIR/logs/live-prune-caches.log" 2>&1 \
    || log "lab.sh prune-caches failed (see $LAB_DIR/logs/live-prune-caches.log): the stage goes on"
  left=$((HARD_S - ($(date +%s) - START_S)))
  [ "$left" -ge $((STAGE_TIMEOUT + PUT_TIMEOUT + ROLL_TIMEOUT + ROLL_GRACE)) ] \
    || refuse 5 "lab roll not started: ${left}s are left of the run's limit, a stage, put-staged and roll need ${STAGE_TIMEOUT}s+${PUT_TIMEOUT}s+${ROLL_TIMEOUT}s plus ${ROLL_GRACE}s for a rollback; the lab is on its previous build"
  bounded_for "$STAGE_TIMEOUT" 30 "$LAB_SH" stage > "$out" 2> "$LAB_DIR/logs/live-stage.log"
  rc=$?
  # A stage that failed (its disk floor among the reasons) touched nothing and paid nothing: the day's one start (the mark
  # ops/live-ci/entry.sh wrote and names here) is given back, so the run can be started again (loop#673).
  [ "$rc" = 0 ] || [ -z "${LOOP_LIVE_MARKER:-}" ] || rm -f "$LOOP_LIVE_MARKER"
  [ "$rc" = 0 ] || refuse 5 "lab roll: lab.sh stage exited $rc (see $LAB_DIR/logs/live-stage.log); nothing was touched, the lab is on its previous build"
  staged=$(sed -n 's/^export MESH_LLM_BIN=\(.*\)\/mesh-llm$/\1/p' "$out" | head -n 1)
  [ -n "$staged" ] || refuse 5 "lab roll: lab.sh stage printed no staged build (see $out); nothing was touched, the lab is on its previous build"
  bounded_for "$PUT_TIMEOUT" 30 "$LAB_SH" put-staged "$staged" > "$LAB_DIR/logs/live-put-staged.log" 2>&1
  rc=$?
  [ "$rc" = 0 ] || refuse 5 "lab roll: lab.sh put-staged exited $rc (see $LAB_DIR/logs/live-put-staged.log); nothing was touched, the lab is on its previous build"
  ROLLING=1
  KEEP_LOCK=1 # until the roll's exit code is read: a signal between its return and that point must not free the lab
  ASG_LIVE_ENV="$ROOT/scripts/live_env_repoint.py" bounded_for "$ROLL_TIMEOUT" "$ROLL_GRACE" "$LAB_SH" roll "$staged" "$LOOP_LIVE_ENV" > "$LAB_DIR/logs/live-roll.log" 2>&1
  rc=$?
  ROLLING=0
  case "$rc" in
    0 | 1 | 2) KEEP_LOCK=0 ;;
  esac
  case "$rc" in
    0) log "lab rolled onto $staged (see $LAB_DIR/logs/live-roll.log)" ;;
    1) refuse 5 "lab roll failed and rolled back: every node is on its previous build (see $LAB_DIR/logs/live-roll.log)" ;;
    2) refuse 5 "lab roll refused before it changed anything: the lab is on its previous build (see $LAB_DIR/logs/live-roll.log)" ;;
    3) KEEP_LOCK=1; refuse 5 "lab roll failed and its rollback did not finish: $LOCK stays, a person must look (see $LAB_DIR/logs/live-roll.log and the kit under $LAB_DIR/roll/)" ;;
    124 | 137) KEEP_LOCK=1; refuse 5 "lab roll timed out (exit $rc): the lab's state is unknown, $LOCK stays, a person must look (see $LAB_DIR/logs/live-roll.log and the kit under $LAB_DIR/roll/)" ;;
    *) KEEP_LOCK=1; refuse 5 "lab roll exited $rc: the lab's state is unknown, $LOCK stays, a person must look (see $LAB_DIR/logs/live-roll.log)" ;;
  esac
  # roll repointed the env file at the staged build and proved it (check and running, twice): this run reads the new one. A failure from
  # here on is no mixed build (the roll is done), but the lab now runs the staged build, so it is named as such.
  # shellcheck disable=SC1090
  . "$LOOP_LIVE_ENV" > /dev/null || refuse 5 "lab roll done, but sourcing LOOP_LIVE_ENV afterwards failed: the lab runs the staged build $staged, a person must look"
  cd "$ROOT" || exit 2
}

others=$(other_run) && refuse 3 "another lab run is in progress: ${others//$'\n'/; }"
git -C "$ROOT" fetch -q origin main || refuse 4 "git fetch origin main failed"
HEAD=$(git -C "$ROOT" rev-parse HEAD)
MAIN=$(git -C "$ROOT" rev-parse FETCH_HEAD)
[ "$HEAD" = "$MAIN" ] || refuse 4 "HEAD $HEAD is not origin/main $MAIN: update the clone first"
[ -z "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ] || refuse 4 "the clone has tracked changes"
[ ! -e "$OUT" ] || refuse 4 "$OUT exists"
OWN_OUT=1
log "run $NAME at $HEAD, window from $SINCE"

# --- 2. the lab -----------------------------------------------------------------------------------------------------
mkdir -p "$LAB_DIR/logs" || refuse 2 "cannot make $LAB_DIR/logs"
# The run's dependency snapshot: every floating versions.lock row (the ASG repositories' main, the newest lab/asg-* build, the
# plugins' main) resolved ONCE, here, before anything is built. Every setup, check and step below reads this file through
# LOOP_DEPS and never resolves again, so the whole run uses one set of commits; the findings keep a copy (deps.json) and the
# run record names it. A repository that cannot be resolved refuses the run, naming it; nothing falls back to an old pin.
# A caller that staged and rolled the lab at a snapshot of its own (lab/lab.sh stage) exports LOOP_DEPS to that file, so the run is judged at the
# commits the lab was built from even when a branch moved since; the scheduled run sets none and resolves here.
if [ -n "${LOOP_DEPS:-}" ]; then
  [ -r "$LOOP_DEPS" ] || refuse 5 "LOOP_DEPS $LOOP_DEPS is not readable"
  cp "$LOOP_DEPS" "$LAB_DIR/deps-$NAME.json" || refuse 2 "cannot keep LOOP_DEPS in $LAB_DIR"
  LOOP_DEPS="$LAB_DIR/deps-$NAME.json"
  log "dependencies taken from the caller's snapshot, kept as $LOOP_DEPS"
else
  LOOP_DEPS="$LAB_DIR/deps-$NAME.json"
  python3 -B "$ROOT/scripts/resolve_deps.py" --out "$LOOP_DEPS" > /dev/null 2> "$LAB_DIR/logs/live-resolve.log" \
    || refuse 5 "resolve_deps failed: $(tail -n 1 "$LAB_DIR/logs/live-resolve.log")" # the fixed prefix is what entry.sh's status names (loop#671); the last line alone may be git's stderr
  log "dependencies resolved into $LOOP_DEPS"
fi
export LOOP_DEPS
# The run's Go caches are its own, under its tools, so `lab.sh prune-caches` can clean them without touching anyone else's. Given to go
# by their physical path, which the pruner resolves the same way: go takes only absolute paths and joins them as text.
tools_dir=$(mkdir -p "$LOOP_TOOLS" && CDPATH= cd -P -- "$LOOP_TOOLS" > /dev/null && pwd -P) || refuse 2 "cannot resolve the tools directory $LOOP_TOOLS"
export GOMODCACHE=$tools_dir/go/mod GOCACHE=$tools_dir/go/build
bounded "$LAB_SH" tools > "$LAB_DIR/logs/live-tools.log" 2>&1
rc=$?
[ "$rc" = 0 ] || refuse 5 "lab.sh tools exited $rc: a step's pinned tool did not install in $LOOP_TOOLS (see $LAB_DIR/logs/live-tools.log)"
bounded "$LAB_SH" check > /dev/null
rc=$?
[ "$rc" = 0 ] || [ "$rc" = 1 ] || refuse 5 "lab.sh check exited $rc"
if [ "$rc" = 1 ]; then
  roll_lab
  # The guard after the roll: the lab must now match versions.lock.
  bounded "$LAB_SH" check > /dev/null
  rc=$?
  [ "$rc" = 0 ] || refuse 5 "lab roll done (the roll's own check and running passed), but lab.sh check then exited $rc: the lab runs the staged build, a person must look (see $LAB_DIR/build.json)"
fi
[ "$rc" = 0 ] || refuse 5 "lab.sh check failed: pin drift against versions.lock (see $LAB_DIR/build.json)"
# The second host's copy of lab/ and scripts/ is made from this commit first: `running` compares its lab/lab.sh with ours, and a
# merge that changed it left the next run dead with exit 5 (loop#473, loop#513). Nothing when the lab has no second host.
bounded "$LAB_SH" put-src
rc=$?
[ "$rc" = 0 ] || refuse 5 "lab.sh put-src exited $rc: this commit's lab/ and scripts/ did not reach the second host"
bounded "$LAB_SH" running
rc=$?
[ "$rc" = 0 ] || [ "$rc" = 1 ] || refuse 5 "lab.sh running exited $rc"
[ "$rc" = 0 ] || refuse 5 "lab.sh running failed: a node or the test witness is down, or a node runs another build (see its stderr)"

# --- 3. the window --------------------------------------------------------------------------------------------------
POP_TOUCHED=1
python3 -B - "$POP" "$SINCE" << 'PY' || refuse 2 "cannot set the window in population/live/population.json"
import json, sys
path, since = sys.argv[1:]
pop = json.load(open(path))
pop["window"] = {"from": since}
open(path, "w").write(json.dumps(pop, indent=2) + "\n")
PY
export LOOP_SEALED_SINCE=$SINCE LAB_OUT=$OUT
mkdir -p "$OUT"
cp "$LOOP_DEPS" "$OUT/deps.json" || refuse 2 "cannot keep the dependency snapshot in $OUT"

# --- 4. the one paid exchange ---------------------------------------------------------------------------------------
rm -f "$LAB_DIR/exchange/lab-2.headers.txt" "$LAB_DIR/exchange/lab-3.headers.txt"
# entry.sh marked the day the run started. The exchange may pay on a later UTC date (a stage and roll can pass midnight):
# each date the call can reach is marked before anything is paid, so no second run pays that day (loop#692). The reach is
# the limit, its 30 s kill grace and 60 s of slack for the time between reading the clock and the call starting.
utc_day() { date -u -d "@$1" +%F 2> /dev/null || date -u -r "$1" +%F; }
take_day() { # UTC DATE
  local mark=${LOOP_LIVE_MARKER%/*}/started-$1
  [ "$mark" != "$LOOP_LIVE_MARKER" ] || return 0
  (set -o noclobber; : > "$mark") 2> /dev/null && { log "took the start mark of $1 for the paid exchange"; return 0; }
  [ -e "$mark" ] && refuse 3 "a run already holds $1 (UTC), the day of the paid exchange: nothing is paid"
  refuse 2 "cannot take the start mark of $1: nothing is paid"
}
if [ -n "${LOOP_LIVE_MARKER:-}" ]; then
  now_s=$(date -u +%s)
  first=$(utc_day "$now_s") && last=$(utc_day $((now_s + EXCHANGE_TIMEOUT + 90 + (${LAB_TWINS:-0} == 1 ? TWINS_TIMEOUT + 30 : 0)))) || refuse 2 "cannot tell the exchange's UTC date: nothing is paid"
  take_day "$first"
  [ "$last" = "$first" ] || take_day "$last"
fi
bounded_for "$EXCHANGE_TIMEOUT" 30 "$LAB_SH" exchange
exchange_rc=$?
# A host that stalled past the window above may have paid on a date not marked yet: LIVE_RUN is still held, so no other
# run has started, and marking the date the call ended on closes it.
if [ -n "${LOOP_LIVE_MARKER:-}" ]; then
  : >> "${LOOP_LIVE_MARKER%/*}/started-$(utc_day "$(date -u +%s)")" || log "cannot mark the date the exchange ended on"
fi
status_line() { [ -s "$1" ] && tr -d '\r' < "$1" | awk 'toupper($1) ~ /^HTTP\// { s = $0 } END { print s }'; }
paid_status=$(status_line "$LAB_DIR/exchange/lab-2.headers.txt")
case "$paid_status" in
  "HTTP/"*" 200"*) refused="" ;;
  "") refused="no HTTP answer was recorded for lab-2's paid request to lab-1 (lab.sh exchange exited $exchange_rc)" ;;
  *) refused="lab-2's paid request to lab-1 got '$paid_status' (lab.sh exchange exited $exchange_rc)" ;;
esac
[ -z "$refused" ] && [ "$exchange_rc" -ne 0 ] && log "lab.sh exchange exited $exchange_rc after lab-2's paid exchange; the steps judge what was recorded"
[ -n "$refused" ] && log "$refused; step 06 is NOT_CHECKED, no retry"
# lab-3 asks too and pays 1,000 msat, which lab-1 pays back when it settles (step 8b); with no funds it gets 402. Recorded, never judged.
lab3_status=$(status_line "$LAB_DIR/exchange/lab-3.headers.txt")
log "lab-3's request to lab-1 got '${lab3_status:-no HTTP answer}'"

# --- 4b. today's twin pair (loop#767) -------------------------------------------------------------------------------
# Before the checkpoint wait, so the pair needs no wait of its own. Step 09 judges this pair and no saved one.
twins_day=""
if [ "${LAB_TWINS:-}" = 1 ]; then
  twins_why=""
  if [ -n "$refused" ]; then
    twins_why="the paid exchange was refused, so the pair was not asked"
  else
    bounded_for "$TWINS_TIMEOUT" 30 "$LAB_SH" twins
    twins_rc=$?
    [ "$twins_rc" = 0 ] || twins_why="lab.sh twins exited $twins_rc"
  fi
  [ -z "$twins_why" ] || log "no twin pair today: $twins_why"
  # A host that stalled may have paid on a later UTC date than the ones marked, as after the exchange.
  if [ -n "${LOOP_LIVE_MARKER:-}" ]; then
    : >> "${LOOP_LIVE_MARKER%/*}/started-$(utc_day "$(date -u +%s)")" || log "cannot mark the date the twins ended on"
  fi
  twins_day=$LAB_DIR/twin-day.json
  reason=null
  [ -z "$twins_why" ] || reason="\"$twins_why\""
  # What the pair cost, as lab.sh twins said it (loop#767); empty on a day without a pair.
  cost=""
  [ -n "$twins_why" ] || cost=$(cat "$LAB_DIR/twin-cost.txt" 2>/dev/null)
  [ -z "$cost" ] || log "$cost"
  cost=$(python3 -c 'import json, sys; print(json.dumps(sys.argv[1]))' "$cost")
  printf '{"since": "%s", "reason": %s, "cost": %s}\n' "$STARTED_AT" "$reason" "$cost" > "$twins_day" || refuse 2 "cannot write $twins_day"
fi

# --- 5. the checkpoints ---------------------------------------------------------------------------------------------
log "waiting ${WAIT}s for the checkpoints"
waited sleep "$WAIT"

# --- 6. the steps ---------------------------------------------------------------------------------------------------
# A step that writes no finding gets a FAIL naming why, as loop.sh does for stage 1.
ensure_finding() { # STEP_DIR_NAME RC
  [ -s "$OUT/$1/finding.json" ] && return 0
  mkdir -p "$OUT/$1"
  python3 -B - "$ROOT" "$OUT/$1" "$STARTED_AT" "steps/$1 exited $2 and wrote no finding" << 'PY'
import sys
root, step_dir, started, detail = sys.argv[1:]
sys.path.insert(0, root + "/steps")
import finding
finding.write(step_dir, result="FAIL", population="live", asserts="the step runs to the end and writes its finding",
              pinned=[], proof=[], detail=detail, started=started)
PY
}
settle_refused() {
  mkdir -p "$OUT/06-settle"
  python3 -B - "$ROOT" "$OUT/06-settle" "$STARTED_AT" "$SINCE" "$refused" << 'PY'
import importlib.machinery, importlib.util, sys
root, step_dir, started, since, refused = sys.argv[1:]
sys.path.insert(0, root + "/steps")
import finding
spec = importlib.util.spec_from_loader("settle", importlib.machinery.SourceFileLoader("settle", root + "/steps/06-settle"))
settle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(settle)
finding.write(step_dir, result="NOT_CHECKED", population="live", asserts=settle.LIGHTNING_ASSERTS, pinned=[], proof=[],
              detail=f"{refused}; step 06 was not judged on this run's window (from {since}), and a payment may still "
                     "have settled. The run makes one paid exchange and never retries it; this is not a result of "
                     "the step's code.",
              not_checked=[{"what": f"a settlement of this run's paid exchange (window from {since})",
                            "why": f"{refused}; step 06 was not judged on this window, and a payment may still have settled",
                            "issue": "evidence-network/loop#321"}],
              started=started)
PY
}
bounded "$LAB_SH" admit; ensure_finding 04-admit $?
bounded "$LAB_SH" deal; ensure_finding 05-deal $?
if [ -z "$refused" ]; then
  bounded "$LAB_SH" bundles || log "lab.sh bundles exited $?; step 06 judges the checks it finds"
  bounded "$LAB_SH" settle; ensure_finding 06-settle $?
else
  settle_refused || refuse 6 "cannot write step 06's NOT_CHECKED finding"
fi
bounded env LOOP_TWINS_DAY="$twins_day" "$LAB_SH" dispute; ensure_finding 09-dispute $?
bounded "$LAB_SH" loop || log "lab.sh loop exited $?"
bounded env LAB_DIR="$LAB_DIR" "$STEPS/10-judge" --population "$ROOT/population/live" --out "$OUT/10-judge"; ensure_finding 10-judge $?
# Never past the run's own limit: 900 s of it stay for the checks and the pack.
report_s=$((HARD_S - ($(date +%s) - START_S) - 930)) # 30 s of it is the kill grace below
[ "$report_s" -lt "$REPORT_TIMEOUT" ] || report_s=$REPORT_TIMEOUT
[ "$report_s" -ge 1 ] || report_s=1
bounded_for "$report_s" 30 env LAB_DIR="$LAB_DIR" "$STEPS/11-report" --population "$ROOT/population/live" --out "$OUT/11-report"; ensure_finding 11-report $?

# --- 7. the checks --------------------------------------------------------------------------------------------------
# The privacy checks come first, so findings that failed nothing else are never left unscanned.
python3 -B "$ROOT/status/findings.py" "$OUT" > /dev/null || log "status/findings.py could not write index.md"
hold() {
  mkdir -p "$HELD_DIR" && chmod 700 "$HELD_DIR" && [ ! -e "$HELD_DIR/$NAME" ] && mv "$OUT" "$HELD_DIR/$NAME" \
    || refuse 7 "$1, and moving $OUT to $HELD_DIR failed: remove it by hand"
  refuse 7 "$1: the findings are held in $HELD_DIR/$NAME, nothing is packed"
}
python3 -B "$ROOT/scripts/check_no_preimages.py" "$OUT" > /dev/null || hold "check_no_preimages.py found a preimage"
python3 -B "$ROOT/scripts/check_personal_data.py" "$OUT" > /dev/null || hold "check_personal_data.py found personal data"
# The invite token is in node logs and must not be in the findings; grep names files only, never the token.
if [ -s "$LAB_DIR/run/invite.token" ] && grep -rlqF -f "$LAB_DIR/run/invite.token" "$OUT"; then
  hold "the lab's invite token is in the findings"
fi
python3 -B "$ROOT/steps/finding.py" check "$OUT" || refuse 6 "steps/finding.py check refused $OUT"

# --- 8. the gate ----------------------------------------------------------------------------------------------------
gate=$(mktemp) || exit 2
cp "$ROOT/baseline/live.json" "$gate"
gate_rc=0
# update refuses a step that regressed against the baseline, naming it; check then holds the pins to it.
gate_out=$(python3 -B "$ROOT/scripts/ecosystem_gate.py" update --ecosystem mesh --findings "$OUT" --baseline "$gate" 2>&1) \
  || gate_rc=$?
if [ "$gate_rc" = 0 ]; then
  gate_out=$(python3 -B "$ROOT/scripts/ecosystem_gate.py" check --old "$ROOT/baseline/live.json" --new "$gate" 2>&1) || gate_rc=$?
fi
[ -n "$gate_out" ] && echo "$gate_out" >&2
rm -f "$gate"
# With no paid exchange, 06 PASS -> NOT_CHECKED is that, not a regression of the step. Anything else the gate says
# (another step, a pin, a baseline it cannot read) still counts.
excused=(-e '')
[ -z "$refused" ] || excused+=(-e 'mesh step 06: PASS -> NOT_CHECKED')
# One day without a fresh pair is said by step 09 and is no regression; the second in a row turns the run red. The
# mark holds the UTC date missed, so a rerun of that day counts no second one and a mark days old starts over.
missed=$LAB_DIR/twins-missed
missed_twice=""
if [ -n "$twins_day" ]; then
  if grep -q 'no fresh pair was judged today' "$OUT/09-dispute/finding.json" 2> /dev/null; then
    today=${STARTED_AT%%T*}
    before=$(cat "$missed" 2> /dev/null)
    yesterday=$(python3 -c 'import datetime, sys; print(datetime.date.fromisoformat(sys.argv[1]) - datetime.timedelta(1))' "$today")
    if [ "${before% twice}" = "$yesterday" ] || [ "$before" = "$today twice" ]; then
      missed_twice=1
      log "no fresh pair was judged today, nor yesterday: the run is red"
      echo "$today twice" > "$missed"
    else
      excused+=(-e 'mesh step 09: PASS -> NOT_CHECKED')
      echo "$today" > "$missed"
    fi
  else
    rm -f "$missed"
  fi
fi
gate_other=$(grep -v -x "${excused[@]}" <<< "$gate_out")

# --- 8b. lab-3's next charge ----------------------------------------------------------------------------------------
# After every step has read the books: a payment now falls before the next run's window. Its outcome is recorded and
# never changes the run's exit code (loop#384).
circ_out=$(mktemp) || circ_out=/dev/null # no temporary file: the report below falls back to unknown, the run goes on
bounded env LAB_DIR="$LAB_DIR" LIVE_LAB3_STATUS="$lab3_status" "$CIRCULATE" < /dev/null > "$circ_out" 2> /dev/null
circ_rc=$?
circulate=$(python3 -B - "$circ_out" "$circ_rc" << 'PY'
import json, sys
path, rc = sys.argv[1:]
try:
    report = json.loads(open(path).read().strip().splitlines()[-1])
    assert isinstance(report, dict) and isinstance(report.get("action"), str)
except Exception:
    # No usable report: a payment may or may not have gone out, so this is not "none".
    report = {"action": "unknown", "reason": f"lab_circulate.py gave no report (exit {rc})"}
print(json.dumps(report, sort_keys=True))
PY
)
[ "$circ_out" = /dev/null ] || rm -f "$circ_out"
log "lab-3 top-up: $circulate"

# --- 8c. the Goose pass -----------------------------------------------------------------------------------------------
# Last, so a Goose failure can change nothing the Mesh run produced. The Mesh window goes first: the Goose run reads the
# live population file as committed, not with this run's window.
goose_status=ran
goose_reason=""
goose_rc=""
goose_step06=""
goose_renew=""
goose_skip() { goose_status=$1; goose_reason=$2; log "goose: $1: $2"; }
if [ "$POP_TOUCHED" = 1 ]; then git -C "$ROOT" checkout -q -- "$POP" && POP_TOUCHED=0; fi
unset LOOP_SEALED_SINCE
if [ "$POP_TOUCHED" = 1 ]; then
  goose_skip skipped "the Mesh window could not be restored"
elif [ -e "$GOUT" ] || [ -e "$HELD_DIR/goose-$GNAME" ] || [ -e "$OUT_DIR/unpacked/goose-$GNAME" ] \
     || grep -qsF "\"name\": \"$GNAME\"" "$OUT_DIR/$DAY"-live*.json; then
  # (a packed run of this day that carried it, and has not reached main yet, counts as taking it)
  goose_skip skipped "findings/goose/$GNAME is already taken"
else
  # lab.sh tools (step 2) already installed every step's setup, goose.setup.sh included, into the same LOOP_TOOLS.
  left=$((DEADLINE_S - ($(date +%s) - START_S) - 300))
  gt=$GOOSE_TIMEOUT
  [ "$left" -lt "$gt" ] && gt=$left
  if [ "$left" -lt 600 ]; then
    goose_skip skipped "only ${left}s are left before the run's deadline; the Mesh pack comes first"
  else
    OWN_GOUT=1
    mkdir -p "$(dirname "$GOUT")"
    # Reasons name files by their short names only: the record is published (the lab's paths are not).
    rm -f "$LAB_DIR/run/goose-renew.json"
    waited timeout -k 30 "$gt" env LAB_DIR="$LAB_DIR" LAB_OUT="$GOUT" GOOSE_IN_LIVE_DAILY=1 "$GOOSE_SH" pay > "$LAB_DIR/logs/live-goose.log" 2>&1
    goose_rc=$?
    # What goose.sh said about the nodes' stores (lab/goose-renew.mode); written by this pass only.
    [ -f "$LAB_DIR/run/goose-renew.json" ] && goose_renew=$LAB_DIR/run/goose-renew.json
    # The Goose findings were made under the same snapshot (LOOP_DEPS, exported above) and keep a copy, as the Mesh run's do.
    [ -d "$GOUT" ] && cp "$LOOP_DEPS" "$GOUT/deps.json"
    if ! compgen -G "$GOUT/*/finding.json" > /dev/null; then
      goose_skip failed "goose.sh pay exited $goose_rc and wrote no findings (logs/live-goose.log on the lab host)"
    fi
  fi
  if [ "$goose_status" = ran ]; then
    # What the pack may hold, by the harvest's own member rule: nothing else reaches the release (a symlink, a stray file).
    if ! python3 -B - "$ROOT" "$GOUT" "$GNAME" << 'PY'
import os, sys
sys.path.insert(0, sys.argv[1] + "/scripts")
import live_harvest
root, prefix = sys.argv[2], f"findings/goose/{sys.argv[3]}"
for d, dirs, files in os.walk(root, followlinks=False):
    for n in dirs + files:
        p = os.path.join(d, n)
        rel = prefix + "/" + os.path.relpath(p, root)
        # a file with more than one link would be packed by tar as a hard-link member, which the harvest refuses
        if (os.path.islink(p) or not live_harvest.allowed_member(rel, prefix) or not (os.path.isdir(p) or os.path.isfile(p))
                or (os.path.isfile(p) and os.stat(p).st_nlink > 1)):
            sys.exit(f"not allowed in the pack: {rel}")
PY
    then
      mkdir -p "$OUT_DIR/unpacked" && chmod 700 "$OUT_DIR/unpacked" && [ ! -e "$OUT_DIR/unpacked/goose-$GNAME" ] \
        && mv "$GOUT" "$OUT_DIR/unpacked/goose-$GNAME" || rm -rf "$GOUT"
      goose_skip refused "the Goose findings hold a member the harvest would refuse; kept as unpacked/goose-$GNAME on the lab host, not packed"
    elif ! python3 -B "$ROOT/scripts/check_no_preimages.py" "$GOUT" > /dev/null \
       || ! python3 -B "$ROOT/scripts/check_personal_data.py" "$GOUT" > /dev/null \
       || { [ -s "$LAB_DIR/run/invite.token" ] && grep -rlqF -f "$LAB_DIR/run/invite.token" "$GOUT"; }; then
      mkdir -p "$HELD_DIR" && chmod 700 "$HELD_DIR" && [ ! -e "$HELD_DIR/goose-$GNAME" ] && mv "$GOUT" "$HELD_DIR/goose-$GNAME" \
        || rm -rf "$GOUT" # never left in the clone, where the pack would take it
      goose_skip held "a privacy check hit the Goose findings; held as goose-$GNAME on the lab host, not packed"
    elif ! python3 -B "$ROOT/steps/finding.py" check "$GOUT" > /dev/null 2>&1; then
      mkdir -p "$OUT_DIR/unpacked" && chmod 700 "$OUT_DIR/unpacked" && [ ! -e "$OUT_DIR/unpacked/goose-$GNAME" ] \
        && mv "$GOUT" "$OUT_DIR/unpacked/goose-$GNAME" || rm -rf "$GOUT"
      goose_skip refused "steps/finding.py check refused the Goose findings; kept as unpacked/goose-$GNAME on the lab host, not packed"
    else
      goose_step06=$(python3 -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["result"])' "$GOUT/06-settle/finding.json" 2> /dev/null || echo missing)
      log "goose: $GNAME packed with 06-settle $goose_step06 (goose.sh pay exited $goose_rc)"
      # A guard refusal leaves 06 NOT_CHECKED with no payment; the session logged why (names and amounts only).
      if [ "$goose_step06" != PASS ]; then
        goose_reason=$(grep -a -h -m1 '^goose_live: payment refused: ' "$LAB_DIR/logs/live-goose.log" 2> /dev/null | cut -c1-300 | tr -d '\r')
        goose_reason=${goose_reason#goose_live: }
      fi
    fi
  fi
fi

# --- 9. the pack ----------------------------------------------------------------------------------------------------
mkdir -p "$OUT_DIR" || refuse 2 "cannot make $OUT_DIR"
pack=("findings/$NAME")
[ "$goose_status" = ran ] && pack+=("findings/goose/$GNAME")
tar czf "$OUT_DIR/$NAME.tgz.tmp" -C "$ROOT" "${pack[@]}" && mv "$OUT_DIR/$NAME.tgz.tmp" "$OUT_DIR/$NAME.tgz" \
  || refuse 2 "cannot write $OUT_DIR/$NAME.tgz"
(cd "$OUT_DIR" && sha256 "$NAME.tgz" > "$NAME.tgz.sha256") || refuse 2 "cannot hash $NAME.tgz"
python3 -B - "$OUT" "$OUT_DIR/$NAME.json" "$NAME" "$HEAD" "$STARTED_AT" "$SINCE" "$refused" "$paid_status" "$gate_rc" "$lab3_status" "$circulate" "$goose_status" "$goose_reason" "$goose_rc" "$goose_step06" "$GNAME" "$goose_renew" << 'PY' || refuse 2 "cannot write $OUT_DIR/$NAME.json"
import json, sys
from pathlib import Path
out, path, name, head, started, since, refused, status, gate_rc, lab3_status, circulate, g_status, g_reason, g_rc, g_06, g_name, g_renew = sys.argv[1:]
steps = {}
for f in sorted(Path(out).glob("*/finding.json")):
    steps[f.parent.name] = json.loads(f.read_text())["result"]
deps_file = Path(out) / "deps.json"
deps = json.loads(deps_file.read_text())["dependencies"] if deps_file.is_file() else None
run = {"name": name, "head": head, "started": started, "window_from": since,
       "dependencies": deps,
       "exchange": {"paid": not refused, "status": status or None, "refused": refused or None,
                    "askers": {"lab-2": status or None, "lab-3": lab3_status or None}},
       "circulate": json.loads(circulate),
       "goose": {"status": g_status, "name": g_name if g_status == "ran" else None, "reason": g_reason or None,
                 "exit": int(g_rc) if g_rc else None, "step_06": g_06 or None},
       "steps": steps, "gate_check_rc": int(gate_rc)}
if g_renew:  # nothing in it may cost the Mesh run its record
    try:
        with open(g_renew, "rb") as f:
            text = f.read(65537)
        if len(text) > 65536:
            raise ValueError("too long")
        renew = json.loads(text)
        renew = {"mode": str(renew["mode"]), "status": str(renew["status"]), "lines": [str(l) for l in renew["lines"]]}
    except Exception:
        renew = {"mode": "unknown", "status": "unreadable", "lines": []}
    run["goose"]["renew"] = renew
    if g_status == "failed" and renew["status"] == "refused" and renew["lines"]:
        run["goose"]["reason"] = "the nodes' stores were not renewed: " + renew["lines"][-1]
Path(path).write_text(json.dumps(run, indent=2, sort_keys=True) + "\n")
for step, result in steps.items():
    print(step, result)
PY
log "done: $OUT_DIR/$NAME.tgz ($(cut -c1-12 "$OUT_DIR/$NAME.tgz.sha256")), gate check rc $gate_rc"
if [ "$gate_rc" != 0 ] && { [ -n "$gate_other" ] || [ -z "$gate_out" ]; }; then exit 1; fi
[ -z "$missed_twice" ] || exit 1
[ -n "$refused" ] && exit 8
exit 0
