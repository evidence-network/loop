#!/usr/bin/env bash
# loop.sh: run one stage of the loop's steps, then check their findings.
#
#   ./loop.sh --stage 1|cross [--ecosystem mesh|muse|cross|goose] [--population rehearsal|live] [--out DIR] [--steps 01,02,03,12] [--strict] [--no-install]
#   ./loop.sh --ecosystem goose        the Goose rehearsal: a simulated purchase, then the status page (see below)
#
# Each step runs as `steps/<NN>-<name> --population population/<p> --out DIR/<NN>-<name>`
# and writes one finding.json there (see steps/README.md). A step that is missing, or
# exits non-zero, gets a FAIL finding written here through steps/finding.py, naming what
# broke. Then `steps/finding.py check DIR` runs, status/findings.py writes DIR/index.md,
# and one line per step is printed: `NN name RESULT`. Before the first step it writes
# DIR/run.json: {"stage", "population", "started", "steps"} (UTC): started is the earliest of this run's start, an
# existing run.json's and each finding's already in DIR (loop#65); stage and steps are this run's.
#
# Exit 0: every step has a valid finding (FAIL and NOT_CHECKED included: the result is in
# the finding, not the exit code). Exit 1: the check refused a finding. Exit 2: usage.
# With --strict (CI) a rehearsal run whose summary has a FAIL or MALFORMED line exits 3, so
# the job fails; a live run never does (live runs report, they do not gate).
#
# --ecosystem (default mesh) names what the steps run against. mesh is the loop as it has always
# run: findings in findings/<date>-<population>/, run.json as above. muse and cross have no steps yet: each step
# gets a NOT_CHECKED finding saying so (owned by loop#150), written to findings/<ecosystem>/<date>-<population>/
# with "ecosystem" added to run.json, and nothing runs. goose (ecosystem 2, loop#315) covers all twelve rows: on the
# rehearsal population scripts/goose_rehearsal.py runs two evidencebook Goose nodes (tools: steps/goose.setup.sh) and each step
# it drives (today 01, 02, 03, 04, 05, 06, 07 and 12) runs on the population it wrote, FAIL with the run's log when that run fails; every
# other row is NOT_CHECKED citing the issue it waits on, and so are the driven rows on a host without the tools. With
# --population live, lab/goose.sh run (loop#349) writes the population (LOOP_GOOSE_POPULATION): the nodes listed in
# nodes/ and the steps it gives a Goose input (today 01, 03 and 07).
# Steps 01-12 are the same per ecosystem, so the gate compares the same assertion across them. --stage cross (with
# --ecosystem cross, loop#440) runs the steps where two ecosystems meet, numbered 13 and up: 13 ask-across, then 08, which
# re-derives it. On the rehearsal population scripts/cross_rehearsal.py runs a mesh and a Goose node that ask each other
# for evidence both ways; on the live population no cross request is exchanged and 13 is NOT_CHECKED, naming its carrier gaps, unless LOOP_CROSS_POPULATION names the
# population a live cross run wrote (scripts/live_cross_session.py, loop#442).
#
# The Goose rehearsal as a person runs it, `./loop.sh --ecosystem goose` (stage 1 when --stage is not given; loop#470, loop#471): it
# installs the Goose tools when they are missing (scripts/goose_tools.sh, first run only; --no-install says not to), runs the simulated
# purchase, checks each step with a "n of N" line as it goes, and ends with scripts/goose_summary.py: whether a purchase happened,
# the receipt and the seller's history card in DIR/status.html, and one last line, DONE, FAILED or NOTHING RAN, with what to do next.
# Exit 3 when that line is FAILED (whatever else failed) and 4 when it is NOTHING RAN (the findings are written either way);
# 2 is a usage error or a missing bash or timeout, before anything ran.
#
# LOOP_STEPS_DIR runs the steps from another directory, LOOP_GOOSE_TOOLS_SCRIPT the Goose install from another script (tests use them).
# LOOP_STEP_TIMEOUT is each step's limit in seconds (default 1800).
# LOOP_FINDINGS is where the default out directory goes (default findings/).
#
# Needs bash 4+ (associative arrays) and `timeout` (or `gtimeout`) from GNU coreutils. On a stock Mac (bash 3.2) it runs
# itself again under a Homebrew bash when one is installed (LOOP_NEWER_BASH lists where to look); when it cannot, it says
# NOTHING RAN with the fix and exits 2, before any step runs.
if [ "${BASH_VERSINFO:-0}" -lt 4 ]; then
  for b in ${LOOP_NEWER_BASH-/opt/homebrew/bin/bash /usr/local/bin/bash}; do
    if [ -x "$b" ] && "$b" -c '[ "${BASH_VERSINFO[0]}" -ge 4 ]' 2>/dev/null; then exec "$b" "$0" "$@"; fi
  done
  echo "loop.sh: NOTHING RAN: this needs bash 4 or later and this is bash ${BASH_VERSION:-unknown} (the Mac's own). Next: brew install bash coreutils, then run this command again from a new terminal." >&2
  exit 2
fi
if ! command -v timeout >/dev/null 2>&1; then
  if command -v gtimeout >/dev/null 2>&1; then
    timeout() { gtimeout "$@"; }
  else
    echo "loop.sh: NOTHING RAN: this needs timeout from GNU coreutils. Next: brew install coreutils, then run this command again from a new terminal." >&2
    exit 2
  fi
fi
set -uo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
STEPS_DIR=${LOOP_STEPS_DIR:-$ROOT/steps}
TIMEOUT=${LOOP_STEP_TIMEOUT:-1800}
export PYTHONDONTWRITEBYTECODE=1
# Where each step's setup.sh installed its pinned tools; every step reads the same default.
export LOOP_TOOLS=${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}

# The steps of each stage, and the name a step gets when it is missing.
declare -A NAMES=([01]=seal [02]=book [03]=advertise [04]=admit [05]=deal [06]=settle [07]=ask [08]=verify
                  [09]=dispute [10]=judge [11]=report [12]=join [13]=ask-across)
# 07 asks after 12 joins the nodes and before 08 re-derives its finding (loop#62).
STAGE_1="01 02 03 12 07 08"
# The goose column covers all twelve rows (loop#315): each runs on the Goose rehearsal population when it has a Goose
# input, else it is NOT_CHECKED naming what it waits on.
GOOSE_STEPS="01 02 03 04 05 06 07 09 10 11 12 08"
# Stage cross (loop#440): the steps where two ecosystems meet, numbered 13 and up, run only under --ecosystem cross. Step
# 08 re-derives them from this list (steps/08-verify reads each STAGE_* line), so it runs after 13 on the same output.
STAGE_cross="13 08"

usage() { sed -n '4p' "$0" | sed 's/^#   //' >&2; exit 2; }
die() { echo "loop.sh: $*" >&2; exit 2; }

stage="" ecosystem=mesh population=rehearsal out="" only="" strict=no no_install=no
while [ $# -gt 0 ]; do
  case "$1" in
    --stage) stage=${2:-}; shift 2 || usage ;;
    --ecosystem) ecosystem=${2:-}; shift 2 || usage ;;
    --population) population=${2:-}; shift 2 || usage ;;
    --out) out=${2:-}; shift 2 || usage ;;
    --steps) only=${2:-}; shift 2 || usage ;;
    --strict) strict=yes; shift ;;
    --no-install) no_install=yes; shift ;;
    -h|--help) usage ;;
    *) die "unknown argument: $1" ;;
  esac
done

[ -z "$stage" ] && [ "$ecosystem" = goose ] && stage=1
case "$stage" in
  1) steps=$STAGE_1; [ "$ecosystem" = goose ] && steps=$GOOSE_STEPS ;;
  cross) steps=$STAGE_cross ;;
  "") usage ;;
  *) die "stage $stage has no steps yet" ;;
esac
case "$population" in
  rehearsal|live) ;;
  *) die "population is rehearsal or live, not '$population'" ;;
esac
case "$ecosystem" in
  mesh|muse|cross|goose) ;;
  *) die "ecosystem is mesh, muse, cross or goose, not '$ecosystem'" ;;
esac
# Stage cross runs only with --ecosystem cross (stage 1 with --ecosystem cross is still the NOT_CHECKED rows of loop#150).
{ [ "$stage" = cross ] && [ "$ecosystem" != cross ]; } && die "--stage cross runs with --ecosystem cross, not $ecosystem"
pop_dir=$ROOT/population/$population
[ "$ecosystem" = goose ] && [ "$population" = live ] && [ ! -f "${LOOP_GOOSE_POPULATION:-}/population.json" ] \
  && die "--ecosystem goose --population live needs LOOP_GOOSE_POPULATION, the population lab/goose.sh run wrote"
[ "$ecosystem" = mesh ] && { [ -f "$pop_dir/population.json" ] || die "$pop_dir/population.json is missing"; }

if [ -n "$only" ]; then
  for nn in ${only//,/ }; do
    [[ " $steps " == *" $nn "* ]] || die "step $nn is not in stage $stage ($steps)"
  done
  steps=${only//,/ }
  # 08 reproduces the findings of the steps that ran before it in this run, so it runs last.
  if [[ " $steps " == *" 08 "* ]]; then steps="${steps/08/} 08"; steps=$(echo $steps); fi
fi

findings_root=${LOOP_FINDINGS:-$ROOT/findings}
[ "$ecosystem" = mesh ] || findings_root=$findings_root/$ecosystem
out=${out:-$findings_root/$(date -u +%F)-$population}
mkdir -p "$out" && out=$(cd "$out" && pwd) && [ -n "$out" ] || die "cannot make the out directory '$out'"

# Rehearsal and live findings never share a directory, nor do two ecosystems' (a run.json without
# "ecosystem" is mesh).
python3 -B - "$out" "$population" "$ecosystem" <<'PY' || die "$out holds findings of another population or ecosystem; use another --out"
import json, sys
from pathlib import Path
out, population, ecosystem = sys.argv[1:]
for f in Path(out).glob("*/finding.json"):
    try:
        p = json.loads(f.read_text()).get("population")
    except (ValueError, AttributeError):
        continue
    if p != population:
        sys.exit(1)
try:
    e = json.loads((Path(out) / "run.json").read_text()).get("ecosystem", "mesh")
except (OSError, ValueError, AttributeError):
    e = ecosystem
if e != ecosystem:
    sys.exit(1)
PY

# fail <step dir> <started> <detail> [proof file in step dir]
fail() {
  python3 -B - "$ROOT" "$@" "$population" <<'PY'
import sys
root, step_dir, started, detail, *rest = sys.argv[1:]
proof, population = (rest[:-1], rest[-1])
sys.path.insert(0, root + "/steps")
import finding
finding.write(step_dir, result="FAIL", population=population,
              asserts="the step runs to the end and writes its finding",
              pinned=[], proof=proof, detail=detail, started=started)
PY
}

# The run's dependency snapshot (scripts/resolve_deps.py): every floating versions.lock row at the commit it resolved to, made once
# per run. A caller that already resolved (scripts/live_daily.sh, CI's setup job, check.sh --full) exports LOOP_DEPS and this run
# uses it; with none this is the run entry and resolves here. Either way the findings directory keeps the snapshot (deps.json),
# which steps/finding.py checks each finding's pinned entries against. A row that cannot be resolved stops the run.
mkdir -p "$out" || die "cannot make $out"
if [ -z "${LOOP_DEPS:-}" ] && [ -e "$out/deps.json" ]; then
  # A rerun into a directory that already holds this run's findings continues under the snapshot they were made under.
  export LOOP_DEPS="$out/deps.json"
elif [ -z "${LOOP_DEPS:-}" ]; then
  # The resolver's one line per row goes to the run's log (resolve_deps.log, beside the snapshot); a person sees one line.
  echo "Looking up the current versions of the parts the demo uses..." >&2
  python3 -B "$ROOT/scripts/resolve_deps.py" --out "$out/deps.json" > /dev/null 2> "$out/resolve_deps.log" \
    || { cat "$out/resolve_deps.log" >&2; die "cannot resolve the floating versions.lock rows: the current versions of the parts the demo uses could not be looked up, so nothing ran. Next: check your network connection and run this command again; if it fails the same way, report it at https://github.com/evidence-network/loop/issues and attach $out/resolve_deps.log (remove any keys or passwords from it first)"; }
  echo "Found all $(grep -c '^resolve_deps: ' "$out/resolve_deps.log" || true) (list in $out/resolve_deps.log)." >&2
  export LOOP_DEPS="$out/deps.json"
elif [ "$LOOP_DEPS" != "$out/deps.json" ]; then
  # A directory that already holds findings keeps the snapshot they were made under: another one here would re-attribute them.
  if [ -e "$out/deps.json" ]; then
    cmp -s "$LOOP_DEPS" "$out/deps.json" || die "$out already holds a different dependency snapshot: use a new --out for a new run"
  else
    cp "$LOOP_DEPS" "$out/deps.json" || die "cannot keep the dependency snapshot in $out"
  fi
fi

# The run's start, before the first step: what the status page measures its minutes from. A directory that
# already holds this day's steps (lab.sh admit, deal, settle, dispute or ask write into it before or after loop.sh) keeps the
# earliest start: of a run.json already there and of each finding there (evidence-network/loop#65).
python3 -B - "$out/run.json" "$stage" "$population" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$ecosystem" $steps <<'PY' || die "cannot write $out/run.json"
import datetime as dt, json, sys
from pathlib import Path
path, stage, population, started, ecosystem, *steps = sys.argv[1:]
FORM = "%Y-%m-%dT%H:%M:%SZ"  # zero-padded, so the strings order as the times do
earlier = [Path(path)] + sorted(Path(path).parent.glob("*/finding.json"))
for f in earlier:
    try:
        doc = json.loads(f.read_text())
        t = doc["started"]
        if dt.datetime.strptime(t, FORM).strftime(FORM) != t:  # a real UTC time in exactly loop.sh's form
            continue
    except (OSError, ValueError, KeyError, TypeError):
        continue
    if doc.get("population") == population:  # the guard above already refuses another population's finding
        started = min(started, t)
run = {"stage": stage, "population": population, "started": started, "steps": steps}
if ecosystem != "mesh":
    run["ecosystem"] = ecosystem
with open(path, "w") as f:
    f.write(json.dumps(run, indent=2, sort_keys=True) + "\n")
PY

# The Goose rehearsal: the Goose node's two capsulectl-deal profiles, run by scripts/goose_rehearsal.py when its tools are installed (steps/goose.setup.sh);
# a step it lists (population.json "goose".steps) then runs on the population it wrote, the rest are NOT_CHECKED below.
# The steps with a Goose input are the driver's (--steps). When the tools are not installed (exit 3) such a step is
# NOT_CHECKED; when they are and the run failed, it is a FAIL with the run's log, never a quiet NOT_CHECKED.
# shellcheck source=scripts/goose_toolchain.sh
. "$ROOT/scripts/goose_toolchain.sh"
{ [ "$ecosystem" = goose ] || [ "$stage" = cross ]; } && goose_toolchain_use  # live runs too: step 01 reads the installed Go
goose_cause_log="" goose_steps="" goose_driven="" goose_state=none goose_work="" goose_log="" goose_install_failed=no goose_installed=no
if [ "$ecosystem" = goose ] && [ "$population" = rehearsal ]; then
  goose_driven=$(python3 -B "$ROOT/scripts/goose_rehearsal.py" --steps)
  goose_work=$(mktemp -d) && trap 'rm -rf "$goose_work"' EXIT
  goose_log=$goose_work/goose-rehearsal.log
  run_goose() {
    goose_toolchain_use  # a Go and Rust the set-up installed under $LOOP_TOOLS, for the steps that read them
    echo "Running a simulated purchase between a buyer and a seller (2 to 3 minutes; nothing is paid)..." >&2
    python3 -B "$ROOT/scripts/goose_rehearsal.py" --work "$goose_work/work" 2>&1 | tee "$goose_log" >&2
    return "${PIPESTATUS[0]}"
  }
  goose_tools=${LOOP_GOOSE_TOOLS_SCRIPT:-$ROOT/scripts/goose_tools.sh}
  # Every tool the steps need, not only the node: a first run that stopped half way installs the rest.
  if [ "$no_install" = no ] && ! "$goose_tools" --check; then
    rc=3
  else
    run_goose; rc=$?
  fi
  if [ "$rc" -eq 3 ] && [ "$no_install" = no ]; then
    echo "The Goose tools are missing, or older than this run's dependencies. Installing them now (a few minutes)..." >&2
    "$goose_tools" 2>&1 | tee "$goose_work/install.log" >&2
    if [ "${PIPESTATUS[0]}" -eq 0 ]; then
      goose_installed=yes
      run_goose; rc=$?
    else
      goose_log=$goose_work/install.log rc=1 goose_install_failed=yes
      # goose_tools.sh names the failing setup's own log ("the full log is <path>"): it holds the cause, so the closing line points there
      # and goose-install.log (the whole installer output) is kept beside it (loop#628).
      goose_cause_log=$(sed -n 's/.*the full log is \(.*\.log\)\. Fix what it names.*/\1/p' "$goose_work/install.log" | tail -n 1)
    fi
  fi
  case $rc in
    0) goose_state=ran; pop_dir=$goose_work/work/population; goose_steps=$goose_driven ;;
    3) goose_state=no_tools ;;
    *) goose_state=failed ;;
  esac
  case $goose_state in
    no_tools) echo "loop.sh: the Goose tools are not installed, so the steps that need them are not run" >&2 ;;
    failed) echo "loop.sh: the simulated run did not finish, so the steps that need it are not run" >&2 ;;
  esac
fi

# The cross rehearsal (loop#440): scripts/cross_rehearsal.py runs a mesh node and a Goose node that ask each other for
# evidence, both ways, with rehearsal keys, and writes the population step 13 and step 08 judge it under. When the tools are
# not installed (exit 3) step 13 reads NOT_CHECKED naming them; when they are and the run failed, it is a FAIL with the log.
cross_state=none
if [ "$stage" = cross ] && [ "$population" = rehearsal ]; then
  cross_work=$(mktemp -d) && trap 'rm -rf "${goose_work:-}" "$cross_work"' EXIT
  cross_log=$cross_work/cross-rehearsal.log
  python3 -B "$ROOT/scripts/cross_rehearsal.py" --work "$cross_work/work" >"$cross_log" 2>&1
  case $? in
    0) cross_state=ran; pop_dir=$cross_work/work/population ;;
    3) cross_state=no_tools ;;
    *) cross_state=failed ;;
  esac
  cat "$cross_log" >&2
  [ "$cross_state" = ran ] || echo "loop.sh: the cross rehearsal did not run ($cross_state); step 13 reads that" >&2
fi

# The Goose lab (lab/goose.sh run, loop#349): the population it wrote names the nodes listed in nodes/ and the steps
# it gives a Goose input; the others are NOT_CHECKED below, naming what they wait on.
if [ "$ecosystem" = goose ] && [ "$population" = live ]; then
  pop_dir=${LOOP_GOOSE_POPULATION:-}
  [ -f "$pop_dir/population.json" ] || die "--ecosystem goose --population live needs LOOP_GOOSE_POPULATION, the population lab/goose.sh run wrote"
  goose_steps=$(python3 -B -c 'import json, sys; print(" ".join(json.load(open(sys.argv[1]))["goose"]["steps"]))' "$pop_dir/population.json") \
    || die "cannot read the steps $pop_dir/population.json gives a Goose input"
  goose_driven=$goose_steps goose_state=ran
fi

# A live cross run (loop#442, loop#443): scripts/live_cross_session.py on the lab host writes the run tree and the population
# naming it; LOOP_CROSS_POPULATION is that population's directory, which step 13 judges and step 08 judges again.
if [ "$stage" = cross ] && [ "$population" = live ] && [ -n "${LOOP_CROSS_POPULATION:-}" ]; then
  [ -f "$LOOP_CROSS_POPULATION/population.json" ] || die "LOOP_CROSS_POPULATION $LOOP_CROSS_POPULATION holds no population.json"
  pop_dir=$LOOP_CROSS_POPULATION
fi

ran=()
# The progress count is of the steps that run: for Goose, a step its run gives no input is listed at the end, not counted.
runs() { [ "$ecosystem" != goose ] || [[ " $goose_steps " == *" $1 "* ]]; }
total=0; for nn in $steps; do ! runs "$nn" || total=$((total + 1)); done
count=0
for nn in $steps; do
  found=()
  for f in "$STEPS_DIR/$nn"-*; do
    # A step is a file named exactly <NN>-<name>; its setup.sh, docs and data sit beside it.
    [ -f "$f" ] && [[ "$(basename "$f")" =~ ^[0-9]{2}-[a-z][a-z0-9-]*$ ]] && found+=("$f")
  done
  base=$nn-${NAMES[$nn]}
  [ ${#found[@]} -eq 1 ] && [[ $(basename "${found[0]}") =~ ^[0-9]{2}-[a-z][a-z0-9-]*$ ]] && base=$(basename "${found[0]}")
  sdir=$out/$base
  rm -rf "$sdir" && mkdir -p "$sdir"
  ran+=("$base")
  started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  if runs "$nn"; then count=$((count + 1)); echo "== $base ($count of $total)" >&2; fi

  if [ "$goose_state" = failed ] && [[ " $goose_driven " == *" $nn "* ]]; then
    cp "$goose_log" "$sdir/goose-rehearsal.log"
    fail "$sdir" "$started" "the Goose rehearsal run failed before step $nn; its log is goose-rehearsal.log" goose-rehearsal.log
    continue
  fi
  if [ "$cross_state" = failed ] && [ "$nn" = 13 ]; then
    cp "$cross_log" "$sdir/cross-rehearsal.log"
    fail "$sdir" "$started" "the cross rehearsal run failed before step 13; its log is cross-rehearsal.log" cross-rehearsal.log
    continue
  fi
  goose_note=""
  [ "$goose_state" = no_tools ] && [[ " $goose_driven " == *" $nn "* ]] && goose_note="step $nn has a Goose input, but the Goose tools are not installed on this host (steps/goose.setup.sh)"
  if [ "$ecosystem" != mesh ] && [ "$stage" != cross ] && ! { [ "$ecosystem" = goose ] && [[ " $goose_steps " == *" $nn "* ]]; }; then
    python3 -B - "$ROOT" "$sdir" "$started" "$ecosystem" "$nn" "$population" "$goose_note" <<'PY'
import sys
root, step_dir, started, ecosystem, nn, population, note = sys.argv[1:]
# The issue that owns a step with no run yet: loop#150 for muse and cross. For goose (loop#315: its steps 01-12 are
# the same assertions as mesh's, run on evidencebook's Goose node) each step names what it waits on in that node or in the
# loop: 01, 03 and 07 a live Goose population (loop#330; the rehearsal runs them), 02 a live book bundle (the rehearsal runs it), 08 loop#193; 04, 05 and 12 a live deal and join (the rehearsal runs them), 06 the live rail; 09, 10 and 11 loop#315 (steps/09-dispute exists, but the Goose node has no dispute on x-deal-v1 yet (evidencebook#830), so the Goose drivers (scripts/goose_rehearsal.py, scripts/goose_live.py) give step 09 no input; 10 and 11 likewise).
GOOSE = {"01": "evidence-network/loop#330", "02": "evidence-network/loop#330",
         "03": "evidence-network/loop#330", "04": "evidence-network/loop#330",
         "05": "evidence-network/loop#330", "06": "evidence-network/loop#315",
         "07": "evidence-network/loop#330", "08": "evidence-network/loop#193",
         "09": "evidence-network/loop#315", "12": "evidence-network/loop#330"}
owner = GOOSE.get(nn, "evidence-network/loop#315") if ecosystem == "goose" else "evidence-network/loop#150"
why, detail = "no step for this ecosystem exists yet", f"The {ecosystem} ecosystem has no step {nn} yet; loop.sh ran nothing for it."
if ecosystem == "goose":  # steps/NN exists; the population's driver gives it no input
    driver = "scripts/goose_live.py" if population == "live" else "scripts/goose_rehearsal.py"
    why = f"{driver} gives step {nn} no Goose input"
    detail = f"The Goose {population} population has no input for step {nn} ({driver} lists the steps it gives one); loop.sh ran nothing for it."
if ecosystem == "goose" and population == "live" and nn == "06":  # only lab/goose.sh pay makes the payment
    owner, why = "evidence-network/loop#315", "this run made no live Lightning payment (lab/goose.sh pay makes the one, inside the lab payment guard)"
    detail = f"This live Goose run made no payment, so step {nn} has no input; loop.sh ran nothing for it."
if note:  # a step with a Goose input, on a host without the Goose tools
    owner, why, detail = "evidence-network/loop#330", "the Goose tools are not installed", f"{note}; loop.sh ran nothing for it."
sys.path.insert(0, root + "/steps")
import finding
finding.write(step_dir, result="NOT_CHECKED", population=population,
              asserts=f"step {nn} holds for the {ecosystem} ecosystem", pinned=[], proof=[],
              detail=detail,
              not_checked=[{"what": f"step {nn} for the {ecosystem} ecosystem",
                            "why": why,
                            "issue": owner}],
              started=started)
PY
    continue
  fi
  if [ ${#found[@]} -eq 0 ]; then
    fail "$sdir" "$started" "no step executable steps/$nn-* was found"
    continue
  elif [ ${#found[@]} -gt 1 ]; then
    fail "$sdir" "$started" "more than one step executable for $nn: $(basename -a "${found[@]}" | tr '\n' ' ')"
    continue
  elif [ ! -x "${found[0]}" ]; then
    fail "$sdir" "$started" "steps/$base is not executable"
    continue
  fi

  log=$sdir/loop-step.log
  (cd "$ROOT" && timeout "$TIMEOUT" "${found[0]}" --population "$pop_dir" --out "$sdir") 2>&1 | tee "$log" >&2
  rc=${PIPESTATUS[0]}
  if [ "$rc" -eq 124 ]; then
    fail "$sdir" "$started" "steps/$base did not finish within ${TIMEOUT}s; its output is loop-step.log" loop-step.log
  elif [ "$rc" -ne 0 ]; then
    fail "$sdir" "$started" "steps/$base exited $rc; its output is loop-step.log" loop-step.log
  fi
done

status=0
python3 -B "$ROOT/steps/finding.py" check "$out" || status=1
python3 -B - "$out" "$population" <<'PY' || status=1
import json, sys
from pathlib import Path
bad = 0
for f in sorted(Path(sys.argv[1]).glob("*/finding.json")):
    try:
        p = json.loads(f.read_text()).get("population")
    except (ValueError, AttributeError):
        continue
    if p != sys.argv[2]:
        print(f"{f.parent.name}: population is {p}, this run is {sys.argv[2]}", file=sys.stderr)
        bad = 1
sys.exit(bad)
PY
python3 -B "$ROOT/status/findings.py" "$out" >&2 || status=1

# One line per step; a finding the check refused reads MALFORMED, whatever it claims.
summary=$(python3 -B - "$ROOT" "$out" "$population" "${ran[@]}" <<'PY'
import json, sys
from pathlib import Path
root, out, population, *ran = sys.argv[1:]
sys.path.insert(0, root + "/steps")
import finding
for base in ran:
    nn, name = base.split("-", 1)
    try:
        r = json.loads((Path(out) / base / "finding.json").read_text())
        ok = not finding.check_record(Path(out) / base, r) and r["population"] == population
    except (OSError, ValueError, TypeError, AttributeError):
        ok = False
    print(nn, name, r["result"] if ok else "MALFORMED")
PY
)
# The Goose rehearsal's list is printed in plain words by scripts/goose_summary.py below (loop#549); every other run prints it here.
{ [ "$ecosystem" = goose ] && [ "$population" = rehearsal ]; } || echo "$summary"
if [ "$ecosystem" = goose ] && [ "$population" = rehearsal ]; then
  # What a person reads last: built from the rehearsal's files, which the exit trap deletes.
  printf '%s\n' "$summary" > "$goose_work/results.txt"
  driven=""
  for nn in $goose_driven; do [[ " $steps " == *" $nn "* ]] && driven="$driven $nn"; done  # only the steps this run selected
  logname=goose-rehearsal.log; [ "$goose_install_failed" = yes ] && logname=goose-install.log
  cp "$goose_log" "$out/$logname"
  summary_log=$out/$logname
  if [ -n "$goose_cause_log" ] && [ -f "$goose_cause_log" ] && cp "$goose_cause_log" "$out/goose-install-$(basename "$goose_cause_log")"; then
    summary_log=$out/goose-install-$(basename "$goose_cause_log")
  fi
  python3 -B "$ROOT/scripts/goose_summary.py" --out "$out" --state "$goose_state" --work "$goose_work/work" \
    --log "$summary_log" --results "$goose_work/results.txt" --driven "$driven" \
    $([ "$no_install" = yes ] && echo --no-install) $([ "$status" -ne 0 ] && echo --checks-failed) \
    $([ "$goose_install_failed" = yes ] && echo --install-failed) $([ "$goose_installed" = yes ] && echo --installed)
  src=$?
  [ "$src" -eq 0 ] || status=$src  # the closing line and the exit status agree: FAILED is always 3, NOTHING RAN 4
fi
if [ "$strict" = yes ]; then
  red=$(awk '$3 == "FAIL" || $3 == "MALFORMED"' <<<"$summary")
  if [ "$population" != rehearsal ]; then
    echo "loop.sh: --strict gates only the rehearsal population; $population results are reported, not gated" >&2
  elif [ -n "$red" ]; then
    echo "loop.sh: --strict: rehearsal steps not green:" >&2
    echo "$red" >&2
    [ "$status" -ne 0 ] || status=3
  fi
fi
exit $status
