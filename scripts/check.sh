#!/usr/bin/env bash
# The local check before a push (CONTRIBUTING.md), in two tiers:
#
#   scripts/check.sh          what a pull request runs: nodes, reports, personal-data, dco, versions, gate,
#                             commitments and site (the commands of their workflows), and leak-lint when
#                             LEAK_LINT_TERMS is set
#   scripts/check.sh --full   also loop.yml's loop job (every step's pinned tools, the step tests with
#                             LOOP_REQUIRE_TOOLS=1, stage 1, the cross stage, steps 10 and 11)
#
# Of the loop job's step tests, the default tier runs the modules the change can affect, with the tools built for the site.
# The exception: the default tier skips the rest of the loop job, a heavy suite (about 17 min on a Mac, timed job by job, loop#489),
# which CI runs after each merge that changes anything outside loop.yml's push paths-ignore list and nightly, a failure
# there opening a ci-red issue (CONTRIBUTING.md); --full runs it locally when wanted.
#
# Exits non-zero on the first failure (--full lets stage 1 and the cross stage, which run beside the step tests, both
# finish and print their logs before it fails on either). Runs from any directory; writes nothing into the checkout (the rehearsal
# runs, the site and the summaries go to a temporary directory). The step tools install under LOOP_TOOLS; unset, under
# loop-tools in this checkout's own git directory, so a check never rebuilds the tools another checkout is using
# (loop#500; loop.sh's default is the shared ~/.cache/evidence-network-loop). The jobs that install nothing in CI run
# without them.
#
# Needs python3, git, go, cargo, openssl 3, bash 4+, GNU timeout (loop.sh), flock (macOS: brew install flock; without
# it scripts/loop_data.sh takes no lock and tests.test_workshop_refresh fails), network (the pins, the newest live
# run's release archive) and Google Chrome (the site's headless render). Cannot run locally: the leak scans without
# the LEAK_LINT_TERMS secret (CI's leak-lint check and the site's built-site scan; both are skipped and say so).
set -euo pipefail

full=0
case "${1:-}" in
  "") ;;
  --full) full=1 ;;
  *) echo "usage: scripts/check.sh [--full]" >&2; exit 2 ;;
esac

ROOT=$(cd "$(dirname "$0")/.." && pwd)
[ "$full" = 0 ] || export LOOP_TESTS=all
cd "$ROOT"
tmp=$(mktemp -d)
# The site's rehearsal run and --full's stage 1 and cross stage runs go in the background (below), each in a process group
# of its own, so a signal to the check's group (asg-gate's SIGTERM, Ctrl-C) reaches this shell and leaves their process
# trees whole. A check that stops early stops them and everything they started (loop.sh runs each step under GNU
# timeout, which puts the step in yet another group, so the whole tree is signalled; each process is stopped before its
# children are listed, so nothing new starts), waits for them, then removes $tmp. Best effort: the check's own exit
# status stands.
# (check-cleanup: begin)
loop_tmp=""
# start_run FUNCTION LOG: runs FUNCTION in the background in a process group of its own; run_pid is its pid.
start_run() { set -m; "$1" < /dev/null > "$2" 2>&1 & run_pid=$!; set +m; }
tree() { local c; kill -STOP "$1" 2> /dev/null || true; echo "$1"; for c in $(pgrep -P "$1"); do tree "$c"; done; }
# Every job of this shell that still runs is one of those runs.
stop_runs() {
  local run pids
  for run in $(jobs -rp); do
    # asked again for each: one that finished meanwhile is skipped, its pid may be another process's by now
    jobs -rp | grep -qx "$run" || continue
    pids=$(tree "$run")
    # shellcheck disable=SC2086 # one pid per word
    kill -TERM $pids 2> /dev/null || true
    # shellcheck disable=SC2086
    kill -CONT $pids 2> /dev/null || true
    wait "$run" 2> /dev/null || true
  done
}
# The cleanup ignores further signals, so a second Ctrl-C does not leave it half done.
trap 'trap "" HUP INT TERM; stop_runs; rm -rf "$tmp" ${loop_tmp:+"$loop_tmp"}' EXIT
# Without these, bash waiting for a run ignores a Ctrl-C (the run is in another group and does not die of it).
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
# (check-cleanup: end)
step() { printf '\n== %s (at %ss)\n' "$*" "$SECONDS"; }
# A command that must fail (`! cmd` would not stop a set -e script).
refused() { if "$@"; then echo "check: expected a refusal from: $*" >&2; exit 1; fi; }
day=$(date -u +%F)
git fetch -q origin main || { echo "check: could not fetch origin main (offline?); dco and the ecosystem gate compare against it" >&2; exit 1; }
base=$(git rev-parse origin/main)
# The unit test modules this change can affect (scripts/test_impact.py: what each module names and imports, against the
# changes since ASG_CHECK_BASE, or since the merge base with origin/main without one, and the working tree's). Chosen
# first, so an ASG_CHECK_BASE that is not on this branch stops the check before it runs anything. Only this choice reads
# it: every gate below keeps its own base.
selected=$(python3 -B scripts/test_impact.py --explain)
# Each CI job starts on a fresh runner: the jobs below that install nothing see no step tools, so their tool-backed
# tests skip as in CI rather than run against whatever an earlier run left in LOOP_TOOLS. commitments sees only the
# capsule-cli its setup builds. The site job and --full use LOOP_TOOLS itself.
# (check-tools: begin)
# A branch that moves a pin rebuilds tools at its pin, so each checkout has its own; `git worktree remove` deletes them.
tools=${LOOP_TOOLS:-$(git rev-parse --absolute-git-dir)/loop-tools}
export LOOP_TOOLS=$tools
# (check-tools: end)
mkdir -p "$tools/capsule-cli" "$tmp/no-tools" "$tmp/commitments-tools"
ln -s "$tools/capsule-cli" "$tmp/commitments-tools/capsule-cli"
# Two dependency snapshots (scripts/resolve_deps.py): the unit tests run on made-up commits (scripts/test_deps.py: no network, no dependence on
# what a repository's main is today), and every job that builds a tool (commitments, the site job's setups, --full) resolves the real one once,
# before its first setup, and tests against the tools it built.
test_deps="$tmp/test-deps.json"
python3 -B scripts/test_deps.py --out "$test_deps" > /dev/null
export LOOP_DEPS="$test_deps"
real_deps=""
resolve_real() {
  [ -n "$real_deps" ] || { real_deps="$tmp/real-deps.json"; python3 -B scripts/resolve_deps.py --out "$real_deps" > /dev/null || exit 1; }
}
bare() { LOOP_TOOLS="$tmp/no-tools" "$@"; }

step "nodes (nodes.yml)"
python3 scripts/check_nodes.py tests/nodes/good
refused python3 scripts/check_nodes.py tests/nodes/bad-key
refused python3 scripts/check_nodes.py tests/nodes/dup
refused python3 scripts/check_nodes.py tests/nodes/no-consent
refused python3 scripts/check_nodes.py tests/nodes/email-contact
refused python3 scripts/check_nodes.py tests/nodes/phone-contact
python3 scripts/check_nodes.py nodes

step "personal-data (personal-data.yml)"
python3 scripts/check_personal_data.py nodes reports
python3 -B scripts/check_no_preimages.py
bare python3 -B -m unittest tests.test_no_preimages -v

step "dco (dco.yml), commits since the merge base with origin/main"
python3 .github/dco.py "$(git merge-base origin/main HEAD)" "$(git rev-parse HEAD)"

step "versions (versions.yml)"
bare python3 -B -m unittest tests.test_versions_lock -v
python3 -B scripts/check_versions_lock.py versions.lock
bare python3 -B -m unittest tests.test_check_rehearsal_pins -v
python3 -B scripts/check_rehearsal_pins.py

step "gate (ecosystem-gate.yml), against origin/main"
bare python3 -B -m unittest tests.test_ecosystem_gate -v
python3 -B scripts/ecosystem_gate.py verify
if git cat-file -e "$base:baseline/live.json" 2>/dev/null; then
  git show "$base:baseline/live.json" > "$tmp/old.json"
  python3 -B scripts/ecosystem_gate.py check --old "$tmp/old.json" --new baseline/live.json
fi

case "$(git rev-parse --abbrev-ref HEAD)" in
  live-harvest/*)
    step "harvest-allowlist (harvest-allowlist.yml)"
    git show "$(git merge-base origin/main HEAD):.github/harvest_allowlist.py" > "$tmp/harvest_allowlist.py"
    python3 -B "$tmp/harvest_allowlist.py" "$(git merge-base origin/main HEAD)" "$(git rev-parse HEAD)"
    ;;
esac

step "leak-lint (leak-lint.yml)"
if [ -n "${LEAK_LINT_TERMS:-}" ]; then
  LEAK_LINT_REVEAL=true python3 .github/leak_lint.py .
else
  echo "skipped: LEAK_LINT_TERMS is not set (a repository secret; CI runs it on every pull request)"
fi

step "commitments (commitments.yml)"
resolve_real
export LOOP_DEPS="$real_deps"
LOOP_TOOLS="$tmp/commitments-tools" steps/03-advertise.setup.sh
# commitments.yml's four modules, one process per module, in parallel (scripts/unittest_parallel.py).
LOOP_TOOLS="$tmp/commitments-tools" python3 -B scripts/unittest_parallel.py modules tests.test_step03_advertise tests.test_nostr_carrier tests.test_commitment1 tests.test_staple_verify
LOOP_TOOLS="$tmp/commitments-tools" python3 -B steps/03-advertise --population tests/fixtures/step03/population/rehearsal --out "$tmp/commitments/03-advertise"
python3 -B steps/finding.py check "$tmp/commitments"
grep -q '"result": "PASS"' "$tmp/commitments/03-advertise/finding.json"
python3 -B scripts/check_commitment.py nodes/commitments
python3 -B scripts/check_binding.py bindings
python3 -B scripts/check_revocations.py nodes/revocations
export LOOP_DEPS="$test_deps"

# The site job's step setups and its stage 1 rehearsal run depend on nothing the unit tests do, so they start now and
# run beside them; the site step below waits for them and prints their output. As in stats.yml, a failing setup or a
# loop.sh that exits non-zero is a warning, not a failure: the site is built from whatever the run wrote.
cp -R findings "$tmp/findings"
resolve_real
site_job() {
  export LOOP_DEPS="$real_deps"
  for s in steps/*.setup.sh; do
    [ -e "$s" ] || continue
    bash "$s" || echo "warning: $s exited $?"
  done
  ./loop.sh --stage 1 --population rehearsal --out "$tmp/findings/$day-rehearsal" || echo "warning: loop.sh exited $?"
}
start_run site_job "$tmp/site-run.log"
site_run=$run_pid

step "reports (reports.yml)"
# The modules chosen above, in parallel (scripts/unittest_parallel.py). reports.yml runs every module on a pull
# request that scripts/ci-paths.py selects it for, after a merge and nightly; --full and LOOP_TESTS=all run every module here.
# Each run's time last time (outside the temporary LOOP_TOOLS the bare runs get): the longest start first, and a long
# test class runs one process per test.
# Shared by every checkout: only timings, and a new worktree orders its runs by them.
export LOOP_TEST_TIMES="$HOME/.cache/evidence-network-loop/test-times.json"
case "$selected" in
  ALL) bare python3 scripts/unittest_parallel.py discover -s tests ;;
  "") echo "no unit test module depends on what this change touches" ;;
  *) bare python3 scripts/unittest_parallel.py discover -s tests --only "$(echo $selected | tr ' ' ,)" ;;
esac
python3 scripts/check_reports.py reports/daily

# stats.yml's site job. Its rehearsal run, the hydrated live run and the built site go to $tmp: the findings are
# a copy of the committed ones with the fresh run beside them, as the job's checkout holds them.
step "site (stats.yml)"
# The job's unit tests (test_site, test_status_page, test_stats_redesign, test_stats_contrast, test_rehearsal,
# test_watch, test_growth) already ran in the reports step above, in the same bare environment.
python3 -B site/build.py tests/fixtures/stats/daily --findings tests/fixtures/stats/findings --lock versions.lock --out "$tmp/fixture-site"
diff -u tests/fixtures/stats/expected/index.html "$tmp/fixture-site/stats/index.html"
echo "-- the setups and the stage 1 rehearsal run, started before the reports step (at ${SECONDS}s):"
wait "$site_run" || { echo "check: the site's setup and rehearsal run could not complete" >&2; cat "$tmp/site-run.log" >&2; exit 1; }
cat "$tmp/site-run.log"
python3 -B scripts/hydrate_findings.py "$tmp/findings"
site="$tmp/_site"
python3 -B site/build.py stats/data/daily --findings "$tmp/findings" --lock versions.lock --out "$site" --rehearsal stats/data/rehearsal
python3 -B site/watch.py --daily stats/data/daily --rehearsal stats/data/rehearsal --ondemand stats/data/ondemand --findings "$tmp/findings" --nodes nodes --population population --commitments lab/runs --bindings bindings --lock versions.lock --out "$site"
python3 -B site/growth.py --out "$site"
python3 scripts/check_personal_data.py "$site/growth/data.json" "$site/growth/index.html"
python3 scripts/check_personal_data.py "$site/watch/data.json" "$site/watch/index.html"
chrome=$(command -v google-chrome || command -v chromium || echo "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
[ -x "$chrome" ] || { echo "site: Google Chrome is needed for the headless render (set PATH to google-chrome)" >&2; exit 1; }
shots="$tmp/watch-screenshots"
mkdir -p "$shots"
for view in live rehearsal; do
  for scheme in light dark; do
    dark=""; [ "$scheme" = dark ] && dark="--force-dark-mode"
    scripts/chrome_screenshot.sh "$shots/watch-$view-$scheme.png" "$chrome" --headless=new --no-sandbox --disable-gpu \
      --hide-scrollbars --window-size=1300,1400 $dark --virtual-time-budget=5000 "file://$site/watch/index.html#$view"
  done
done
if [ -n "${LEAK_LINT_TERMS:-}" ]; then
  cp -R "$site" "$tmp/site-scan"
  git -C "$tmp/site-scan" init -q
  git -C "$tmp/site-scan" add -A
  LEAK_LINT_REVEAL=true python3 -B .github/leak_lint.py "$tmp/site-scan"
else
  echo "skipped: the built site's leak scan (LEAK_LINT_TERMS is not set)"
fi

# The module list is read from loop.yml's own step, so the two cannot drift.
modules=$(awk '/^ *run: python3 -B scripts\/unittest_parallel\.py modules tests\.test_step01_seal / { sub(/^ *run: python3 -B scripts\/unittest_parallel\.py modules /, ""); print; exit }' \
  .github/workflows/loop.yml)
[ -n "$modules" ] || { echo "check: could not read the step-test modules from loop.yml" >&2; exit 1; }

if [ "$full" = 0 ]; then
  # Of those modules, the ones this change can affect run here too, with the tools the site job's setups just built: the
  # reports step runs without tools, where they skip, and loop.yml is no pull-request check (loop#760).
  # A change to what installs or pins the tools, or to loop.yml's list, runs the whole list: no test names those files
  # for the tools it needs.
  git diff --quiet "$(git merge-base origin/main HEAD)" -- .github/workflows/loop.yml versions.lock steps/toolchain.lock \
    'steps/*.setup.sh' steps/deps.sh 'scripts/*_tools.sh' || selected=ALL
  # (check-tool-tests: begin)
  tool_tests=""
  for m in $modules; do
    case " $(echo $selected) " in *" ALL "* | *" ${m#tests.} "*) tool_tests="$tool_tests $m" ;; esac
  done
  # (check-tool-tests: end)
  if [ -n "$tool_tests" ]; then
    step "loop (loop.yml): the step tests this change can affect, with the pinned tools"
    # shellcheck disable=SC2086 # one word per module
    LOOP_DEPS="$real_deps" LOOP_REQUIRE_TOOLS=1 python3 -B scripts/unittest_parallel.py modules $tool_tests
  fi
  printf '\ncheck: pass in %ss (scripts/check.sh --full also runs the nightly loop job)\n' "$SECONDS"
  exit 0
fi

# loop.yml's loop job, as the nightly run does it: a setup that fails fails the check, and a missing tool fails a
# step test instead of skipping it.
step "loop (loop.yml): the floating dependencies, resolved once, and each step's tools built at them"
resolve_real
export LOOP_DEPS="$real_deps"
for s in steps/*.setup.sh; do
  [ -e "$s" ] || continue
  echo "-- $s"
  bash "$s"
done

# Stage 1 and the cross stage mostly wait on answer windows (07-ask, 13-ask-across: about 130 s each), so they run beside
# the step tests; the tests get two fewer workers than the machine has cores so the runs' deadlines hold.
step "loop (loop.yml): stage 1 and the cross stage (step 13) on the rehearsal population, started beside the step tests"
run="$tmp/loop/$day-rehearsal"
cross="$tmp/loop/cross/$day-rehearsal"
# Their temporary files go in a directory of the check's own, so a run stopped midway leaves none behind. It is short
# on purpose: a unix socket path made under it has little room (macOS: 104 bytes).
loop_tmp=$(mktemp -d /tmp/loop-check.XXXXXX)
stage1_job() {
  export TMPDIR="$loop_tmp"
  ./loop.sh --stage 1 --population rehearsal --strict --out "$run" | tee "$tmp/loop-summary.txt"
}
cross_job() {
  export TMPDIR="$loop_tmp"
  ./loop.sh --stage cross --ecosystem cross --population rehearsal --strict --out "$cross" | tee "$tmp/loop-summary-cross.txt"
  python3 -B scripts/check_cross_run.py "$cross"
}
start_run stage1_job "$tmp/stage1.log"
stage1_run=$run_pid
start_run cross_job "$tmp/cross.log"
cross_run=$run_pid

step "loop (loop.yml): step tests with the pinned tools"
cpus=$(python3 -c 'import os; print(os.cpu_count() or 1)')
# shellcheck disable=SC2086 # one word per module
LOOP_TEST_JOBS=${LOOP_TEST_JOBS:-$((cpus > 2 ? cpus - 2 : 1))} \
  LOOP_REQUIRE_TOOLS=1 python3 -B scripts/unittest_parallel.py modules $modules

step "loop (loop.yml): stage 1 and the cross stage (step 13), started before the step tests"
# (loop-wait: begin)
failed=""
wait "$stage1_run" || failed="stage 1"
cat "$tmp/stage1.log"
wait "$cross_run" || failed="$failed cross"
cat "$tmp/cross.log"
[ -z "$failed" ] || { echo "check: the loop run failed:$failed" >&2; exit 1; }
# (loop-wait: end)

step "loop (loop.yml): steps 10 and 11 on the rehearsal population"
steps/10-judge --population population/rehearsal --out "$run/10-judge"
steps/11-report --population population/rehearsal --out "$run/11-report"
python3 -B steps/finding.py check "$run"
python3 -B status/findings.py "$run"
# The job's own result check, read from loop.yml so there is one copy; it appends to loop-summary.txt in $tmp.
awk '/python3 -B - "\$run" <<.PY./ { on = 1; next } on && /^ *PY$/ { exit } on { sub(/^          /, ""); print }' \
  .github/workflows/loop.yml > "$tmp/judge_check.py"
[ -s "$tmp/judge_check.py" ] || { echo "check: could not read the steps 10 and 11 check from loop.yml" >&2; exit 1; }
(cd "$tmp" && python3 -B - "$run" < judge_check.py)

step "loop (loop.yml): the quickstart still matches a real Goose run"
python3 -B scripts/quickstart.py --run

printf '\ncheck --full: pass in %ss\n' "$SECONDS"
