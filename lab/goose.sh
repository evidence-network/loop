#!/usr/bin/env bash
# lab/goose.sh: the Goose lab driver (evidence-network/loop#349, under loop#315). It runs two of evidencebook's Goose nodes
# (python/examples/goose at the goose-g1 pin in versions.lock, each a capsulectl-deal profile, x-deal-v1) on the loop lab
# host, beside lab-1..4 and independent of them, so the loop's steps can judge a Goose ecosystem live. Run it on the lab
# host as the lab operator, from a clone of this repository, in this order:
#
#   lab/goose.sh [--dry-run] tools|init|entries|commitments|session|renew|run|pay
#
#   tools        install the Goose node (steps/goose.setup.sh: the checkout, capsulectl-deal and capsule-engine) into
#                $LOOP_TOOLS/goose, and step 01's pinned aac-go verifier (steps/01-seal.setup.sh) into $LOOP_TOOLS/01-seal,
#                which run and pay refuse to start without (steps 01 and 06 check signatures with it)
#   init         start each node once on its own persistent home, $LAB_DIR/goose/homes/<name> (mode 700), so it has
#                its capsulectl-deal profile and keys (no public witness: GOOSE_NO_WITNESS=1); write its public key under
#                $LAB_DIR/goose/keys/<name>/ and the two ids to $LAB_DIR/goose/ids.json. Keys already there are kept: a
#                node's signing key is its identity, the key nodes/<node_id>.json lists. A home of the old Python node
#                (producer.key and checkpoint.key, no profile) gets a profile made from those two keys, so both key ids
#                stay, and joins again: its ids.json entry is rewritten with the new join record, and its old shelf.db
#                stays beside it as an archive (evidencebook#624). Private keys stay in the homes, never printed or copied
#   entries      write nodes/<node_id>.json for each node, as the operator LAB_OPERATOR (the operator statement is
#                theirs: they open or approve the pull request), with ask_route nostr; an entry already there is kept
#   commitments  each node's own signed commitment and policy (loop_advertise), written exactly as returned to
#                nodes/commitments/<node_id>.json and policies/, then checked with scripts/check_commitment.py.
#                The harness signs nothing. Order: init, entries, commitments, then open the pull request
#   session      one run of the nodes: goose-2 seals a model call (step 01) and the two ask each other through the
#                mailbox their published commitments name (step 07), each answering by polling its own mailbox; the
#                commitments must answer within PT2M or longer (the node asks through no window under 90 seconds).
#                Writes $LAB_DIR/goose/work/<UTC stamp>/population/population.json. Pays nothing
#   renew        when a node's log is in the older format, give the node a new store with the same keys and keep the old one
#                home beside it (scripts/goose_renew.py says how, when it refuses, and how it goes on after an interruption).
#                lab/goose-renew.mode holds `report` (say
#                what it would do, change nothing) or `renew`; --dry-run always only reports. run and pay do this first:
#                a refused renew stops them before the session, a report never does. What it said goes to
#                $LAB_DIR/run/goose-renew.json, which live_daily.sh puts in the run record
#   run          renew, session, then ./loop.sh --stage 1 --ecosystem goose --population live into
#                findings/goose/<UTC date>-live (LAB_OUT overrides), the steps without a Goose input NOT_CHECKED.
#                Needs the nodes listed in nodes/ at this clone's HEAD (step 03 reads them there)
#   pay          run, plus step 06: one x-deal-v1 deal between the nodes (priced 50 USD cents: x-deal-v1 takes a 3-letter
#                currency, and the node's pinned admission pack gives a BTC deal no GO), paid by one real Lightning payment
#                from lab-1's wallet to lab-2's (lab wallets standing in as the Goose nodes' controllers; the nodes hold no
#                wallet), 1,000 msat, whose payment hash both nodes' payment legs carry, inside the lab payment guard (at most
#                3,000 msat per payment and 9,000 msat per direction per UTC day, LAB-BRINGUP.md). scripts/goose_lightning.py
#                refuses before anything is sent unless the day's log ($LAB_DIR/goose/lightning/payments.jsonl) and the
#                payer wallet's own count leave room and neither wallet has a payment pending. Findings go to
#                findings/goose/<UTC date>-live-pay. Apart from a renewal of the stores (above, which stays), it restarts no
#                node and changes no config, so there is nothing to restore but the LIVE_RUN lock, removed on every exit
#
# The relay is the lab's, in the session process: the commitments name wss://relay.loop-lab.example, which only a node
# on this host reaches, and a node answers only while a run polls it, so the commitments' PT2M answer window holds
# during a run only. The finding says so; no authenticating public relay is approved yet.
#
# live_daily.sh runs `pay` itself as its last pass (loop#363) with GOOSE_IN_LIVE_DAILY=1, which makes run use the LIVE_RUN
# lock live_daily.sh holds instead of taking its own, and skip the process check that would see live_daily.sh.
#
# run refuses to start when $LAB_DIR/run/LIVE_RUN exists or a lab.sh, loop.sh or live_daily.sh process runs, and holds
# LIVE_RUN while it runs (asg-lab-rebuild skips a host that has one). It touches no lab node, wallet or port of
# lab-1..4, and never Brattain or Shockley.
#
# Environment:
#   LAB_DIR        the lab directory (required); the Goose nodes live under $LAB_DIR/goose
#   LOOP_TOOLS     where the tools are (default ~/.cache/evidence-network-loop-live, the daily run's own)
#   LAB_OPERATOR   the GitHub handle of whoever runs the nodes (entries)
#   LAB_OUT        where run writes the findings (default findings/goose/<UTC date>-live)
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DRY=0
if [ "${1:-}" = "--dry-run" ]; then DRY=1; shift; fi
CMD=${1:-}
[ "$#" -eq 1 ] || { sed -n '7p' "$0" | sed 's/^#   //' >&2; exit 2; }

die() { echo "goose.sh: $*" >&2; exit 2; }
[ -n "${LAB_DIR:-}" ] || die "set LAB_DIR"
LAB_DIR=${LAB_DIR%/}
G=$LAB_DIR/goose
TOOLS=${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop-live}
export LOOP_TOOLS=$TOOLS
GOOSE_PY=$TOOLS/goose/venv/bin/python
export LOOP_GOOSE_SRC=$TOOLS/goose/src
export PYTHONDONTWRITEBYTECODE=1

# run COMMAND...: print the command under --dry-run, else run it.
run() {
  if [ "$DRY" = 1 ]; then echo "+ $*"; else "$@" < /dev/null; fi
}
need_tools() { [ "$DRY" = 1 ] || [ -x "$GOOSE_PY" ] || die "no Goose tools in $TOOLS/goose; run lab/goose.sh tools"; }
need_verifier() { [ "$DRY" = 1 ] || [ -x "$TOOLS/01-seal/bin/cross_language" ] || die "no aac-go verifier in $TOOLS/01-seal (step 01 would be NOT_CHECKED); run lab/goose.sh tools"; }
need_ids() { [ "$DRY" = 1 ] || [ -f "$G/ids.json" ] || die "no $G/ids.json; run lab/goose.sh init"; }

cmd_tools() { run "$ROOT/steps/goose.setup.sh"; run "$ROOT/steps/01-seal.setup.sh"; }

cmd_init() {
  need_tools
  if [ "$DRY" = 1 ]; then echo "+ goose_live.py init --homes $G/homes --keys $G/keys --ids $G/ids.json > $G/ids.json"; return; fi
  mkdir -p "$G" && chmod 700 "$G"
  mkdir -p "$G/homes" && chmod 700 "$G/homes"
  "$GOOSE_PY" -B "$ROOT/scripts/goose_live.py" init --homes "$G/homes" --keys "$G/keys" --ids "$G/ids.json" \
    < /dev/null > "$G/ids.json.new" || { rm -f "$G/ids.json.new"; die "init failed"; }
  mv "$G/ids.json.new" "$G/ids.json"
  python3 -B -c 'import json,sys; [print(n, d["node_id"]) for n, d in sorted(json.load(open(sys.argv[1])).items())]' "$G/ids.json"
}

cmd_entries() {
  need_ids
  [ "$DRY" = 1 ] && { echo "+ write nodes/<node_id>.json for each node in $G/ids.json"; return; }
  [ -n "${LAB_OPERATOR:-}" ] || die "set LAB_OPERATOR to the GitHub handle of whoever runs the nodes"
  python3 -B - "$ROOT" "$G/ids.json" "$LAB_OPERATOR" "$LOOP_GOOSE_SRC" <<'PY'
import json, sys
from pathlib import Path
root, ids, operator, src = sys.argv[1:]
sys.path.insert(0, root + "/scripts")
sys.path.insert(0, root + "/steps")
import check_nodes
import finding
rev = finding.checkout_ref("goose-g1", src)  # the pinned tag, or the commit
if not rev:
    sys.exit(f"cannot read the Goose checkout revision in {src}")
for name, d in sorted(json.load(open(ids)).items()):
    path = Path(root) / "nodes" / f"{d['node_id']}.json"
    entry = {
        "node_id": d["node_id"], "key_id": d["key_id"], "operator": operator, "consent": check_nodes.CONSENT,
        "mesh": "lab", "ask_route": "nostr",
        "disclosure": {"policy": "counterparties", "stranger_safe": ["checkpoints", "history_card/2"]},
        "host_build": f"goose-g1 {rev} (evidencebook python/examples/goose, run by lab/goose.sh on the loop lab host)",
        "plugin_version": f"loop_server.py of goose-g1 {rev}; the Goose node {name}",
    }
    if path.is_file():
        print(f"kept {path.name} ({name})")
        continue
    path.write_text(json.dumps(entry, indent=2, sort_keys=True) + "\n")
    print(f"wrote {path.name} ({name})")
errs, _ = check_nodes.check_dir(Path(root) / "nodes")
if errs:
    sys.exit("nodes/ does not check:\n  " + "\n  ".join(errs))
PY
}

cmd_commitments() {
  need_tools; need_ids
  if [ "$DRY" = 1 ]; then echo "+ goose_live.py advertise --homes $G/homes --out nodes/commitments"; return; fi
  mkdir -p "$ROOT/nodes/commitments/policies"
  "$GOOSE_PY" -B "$ROOT/scripts/goose_live.py" advertise --homes "$G/homes" --out "$ROOT/nodes/commitments" < /dev/null
  python3 -B "$ROOT/scripts/check_commitment.py" "$ROOT/nodes/commitments"
}

cmd_session() {
  need_tools; need_ids
  work=$G/work/$(date -u +%Y%m%dT%H%M%SZ)
  if [ "$DRY" = 1 ]; then echo "+ goose_live.py session --homes $G/homes --keys $G/keys --ids $G/ids.json --published nodes/commitments --work $work${GOOSE_PAY:+ --pay --lightning-log $G/lightning/payments.jsonl}"; return; fi
  # Step 03 reads nodes/ at HEAD, so the session asks through the commitments HEAD holds, never a newer working tree.
  [ -z "$(git -C "$ROOT" status --porcelain -- nodes)" ] || die "nodes/ has uncommitted changes; commit them first"
  mkdir -p "$work"
  pay=()
  if [ "${GOOSE_PAY:-}" = 1 ]; then
    pay=(--pay --payer-port "${GOOSE_PAYER_PORT:-9811}" --payee-port "${GOOSE_PAYEE_PORT:-9812}"
         --lightning-log "$G/lightning/payments.jsonl")
    mkdir -p "$G/lightning" && chmod 700 "$G/lightning"
  fi
  if ! "$GOOSE_PY" -B "$ROOT/scripts/goose_live.py" session --homes "$G/homes" --keys "$G/keys" --ids "$G/ids.json" \
      --published "$ROOT/nodes/commitments" --work "$work" ${pay[@]+"${pay[@]}"} < /dev/null 2>&1 | tee "$work/session.log" >&2; then
    die "the session failed; its log is $work/session.log"
  fi
  echo "$work/population"
}

take_lock() {
  lock=$LAB_DIR/run/LIVE_RUN
  if [ "${GOOSE_IN_LIVE_DAILY:-}" = 1 ]; then
    # scripts/live_daily.sh (the only caller that sets this) already holds LIVE_RUN and checked for other runs; it runs
    # this as its last pass, so the lock and the process check below would refuse its own run.
    [ -e "$lock" ] || die "GOOSE_IN_LIVE_DAILY is set but $lock is not held"
  else
    mkdir -p "$LAB_DIR/run"
    ( set -o noclobber; echo "goose.sh $$ $(date -u +%FT%TZ)" > "$lock" ) 2> /dev/null || die "$lock exists: another run holds the lab"
    # Ours from here: removed on every exit, and a signal also stops the children (the session, loop.sh).
    trap 'rm -f "$lock"' EXIT
    trap 'pkill -P $$ 2> /dev/null || true; exit 143' INT TERM
    if [ "$CMD" = run ] || [ "$CMD" = pay ] || [ "$CMD" = renew ]; then
      if pgrep -f '(^|[/ ])(lab|loop|live_daily)\.sh( |$)' > /dev/null; then die "a lab.sh, loop.sh or live_daily.sh process runs"; fi
    fi
  fi
}

renew_mode() {
  local m; m=$(cat "${LOOP_GOOSE_RENEW_MODE:-$ROOT/lab/goose-renew.mode}")  # the variable is for the tests
  case "$m" in report|renew) echo "$m" ;; *) die "lab/goose-renew.mode holds neither report nor renew" ;; esac
}

# The caller holds the lab's lock, or only reports.
renew_stores() {
  local mode rc=0
  mode=${1:-$(renew_mode)}
  mkdir -p "$LAB_DIR/run"
  python3 -B "$ROOT/scripts/goose_renew.py" "$mode" --lab "$G" --tools "$TOOLS" --out "$LAB_DIR/run/goose-renew.json" >&2 < /dev/null || rc=$?
  [ "$mode" = renew ] || return 0
  case "$rc" in
    0) ;;
    10) cmd_init >&2; python3 -B "$ROOT/scripts/goose_renew.py" finish --lab "$G" --tools "$TOOLS" ;;
    *) die "the nodes' stores were not renewed (goose_renew.py exited $rc)" ;;
  esac
}

cmd_renew() {
  need_tools; need_ids
  if [ "$DRY" = 1 ]; then
    python3 -B "$ROOT/scripts/goose_renew.py" report --lab "$G" --tools "$TOOLS"
    return
  fi
  renew_stores
}

cmd_run() {
  need_tools; need_verifier; need_ids
  lock=$LAB_DIR/run/LIVE_RUN
  if [ "$DRY" = 1 ]; then
    echo "+ refuse if $lock exists or lab.sh, loop.sh or live_daily.sh runs; take $lock"
    echo "+ goose_renew.py $(renew_mode)"
    cmd_session
    echo "+ LOOP_GOOSE_POPULATION=<population> ./loop.sh --stage 1 --ecosystem goose --population live --out ${LAB_OUT:-findings/goose/<UTC date>-live}" 
    return
  fi
  take_lock
  renew_stores
  pop=$(cmd_session | tail -n 1)
  [ -f "$pop/population.json" ] || die "the session wrote no population"
  LOOP_GOOSE_POPULATION=$pop "$ROOT/loop.sh" --stage 1 --ecosystem goose --population live \
    --out "${LAB_OUT:-$ROOT/findings/goose/$(date -u +%F)-live${GOOSE_PAY:+-pay}}" < /dev/null
}

# Every command that opens the nodes' homes holds the lab's lock: a renewal moves them.
case "$CMD" in
  init|commitments|session|renew) [ "$DRY" = 1 ] || { need_tools; take_lock; } ;;
esac
case "$CMD" in
  tools) cmd_tools ;;
  init) cmd_init ;;
  entries) cmd_entries ;;
  commitments) cmd_commitments ;;
  session) cmd_session ;;
  renew) cmd_renew ;;
  run) cmd_run ;;
  pay) export GOOSE_PAY=1; cmd_run ;;
  *) sed -n '7p' "$0" | sed 's/^#   //' >&2; exit 2 ;;
esac
