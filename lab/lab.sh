#!/usr/bin/env bash
# lab/lab.sh: bring up the lab nodes (three, or four with LAB_TWINS) on one host or two, join them, run stage 1 once, and pack
# what goes back into this repository. LAB-BRINGUP.md is the runbook: run the commands in its
# order, from a clone of this repository on the lab host.
#
#   lab/lab.sh [--dry-run] stage|put-staged|roll|prune-stage|prune-caches|check|running|put-src|tools|start|node-start|node-id|mirror|guard-moved|refresh-mirror|status|exchange|join|witness|relay|bind|entries|judge-key|commitments|loop|admit|deal|bundles|settle|twins|dispute|ask|pack|stop|all
#
#   stage     build the commits this run resolved for mesh-llm (the newest lab/asg-* branch) and the capsules plugin (main) from
#             source and stage them, with their build stamps (BIN.commit) and source trees, under $LAB_STAGE_DIR; prints the
#             MESH_LLM_BIN, MESH_LLM_SRC, CAPSULES_BIN and CAPSULES_SRC to export. Writes only there: it never stops, starts
#             or installs into a node (rolling the nodes is the lab roll's job, LAB-BRINGUP.md section 1)
#   put-staged STAGED_DIR   with a second host (LAB_REMOTE_NODES): send the staged build `stage` made to it, at the same path, and verify its
#             marker there before it is swapped in (the roll needs the same bytes on both hosts, which two builds do not give; loop#543).
#             A copy already there that verifies is reused. Nothing without LAB_REMOTE_NODES. The second host's LAB_STAGE_DIR (its
#             loop-lab-remote environment file) must contain STAGED_DIR. live_daily.sh runs stage, put-staged and roll when `check` finds drift
#   roll STAGED_DIR LIVE_ENV_FILE   the lab roll (loop#535): move every node onto the staged build `stage` made, keeping each node's HOME, mesh
#             key, plugin key and book and the mesh's invite token (no new mesh). Records the pre-roll state and a rollback kit under
#             $LAB_DIR/roll/<UTC time>-<dir name>/, checks the staged build, stops the nodes (not the witness or the relay), points each
#             node's saved launcher and config.toml at the staged dir's mesh-llm and native-runtimes (nothing else in them changes) and
#             installs the staged dir's capsules package into each node (mesh-llm plugins install, loop#652; the config's capsules
#             command is that installed copy, and every node's capsules web UI must report ready before the repoint), starts lab-1 then the rest, restores each paying node's recorded pay-lightning policy and reads it back, runs
#             check and running, then `asg-live-env repoint LIVE_ENV_FILE` (ASG_LIVE_ENV names another path; its done check is the last
#             proof) and check and running again. On any failure after the first change every node goes back to the kit's files and
#             policy. Exit 0 rolled; 2 refused before anything changed; 1 failed and rolled back; 3 the rollback failed or the live env
#             file stays repointed: a person must look. With a second host the staged dir must exist there at the same path
#   check     confirm the host build and the plugin against versions.lock; writes $LAB_DIR/build.json
#             on every outcome, and exits 1 naming each failure
#   put-src   with a second host (LAB_REMOTE_NODES): send this tree's lab/, scripts/ and versions.lock to it, so its copy of
#             lab/lab.sh is the one `running` compares (loop#513); nothing without LAB_REMOTE_NODES. live_daily.sh runs it before `running`
#   running   confirm every lab node is up and runs the checked build: its process is MESH_LLM_BIN and one of its
#             plugin processes is CAPSULES_BIN (by sha256 of /proc/<pid>/exe, so Linux only); exits 1 naming each
#             failure. When the lab has a test witness (run/witness.sh exists), it must be alive and serving its
#             port too: the live run's paid exchange is not started without it (loop#372). Starts and stops nothing
#   tools     install every step's pinned tools (each steps/*.setup.sh: the steps' own and the shared ledger-check
#             one): runs every setup, records each one's exit code in build.json, and exits 1 if any failed
#   start     lab-1 makes the mesh and serves the model; lab-2 and lab-3 join it. No relay.
#   status    each node: pid, ports, node id, and the plugin keys its console lists
#   exchange  lab-2 and lab-3 each ask lab-1 for one chat completion, so every node's book has a record
#   prune-stage STAGED_DIR KIT LIVE_ENV_FILE   stage retention (loop#641), run by `roll` when it is done: remove the staged ml-* dirs and src/<name>-<sha> trees
#             older than the previous build (the staged dir the roll's KIT recorded in *.old.paths), never STAGED_DIR, the previous build, anything the
#             env file, a node's launcher or config or a running process names, or a tree a kept build's stamps name; also the build output (target, .deps) of every tree that stays; logs each path and its size.
#             --dry-run logs what it would remove. Nothing is removed when an input cannot be read. A failure never fails the roll.
#   prune-caches    remove the unused deps checkouts under LOOP_TOOLS and, when LAB_STAGE_DIR's filesystem is low, clean LOOP_TOOLS's Go caches; run by the daily run before a stage
#   join      ./join.sh for each node, with its plugin key and a new controller key (a node whose
#             $LAB_DIR/join/<node> already exists is skipped: join.sh fails on a node that has joined)
#   witness   the lab's test witness: one Ed25519 key of its own under $LAB_DIR/witness (mode 600, never in
#             this tree; refused if it is any node's key), its public key added as its own entry to
#             lab/witness/witnesses.json (an entry already there is kept), each node's join book profile
#             pointed at it, and lab/witness.py serving it on 127.0.0.1 (HTTPS, port base+30, its
#             certificate under $LAB_DIR/witness). Step 02 then gets a receipt on each book's checkpoint
#             and checks it against the listing. Run it after join and tools. One organization's test
#             witness for its own lab, not a witness for the network
#   judge-key the live judge key steps 10 and 11 seal and check under (evidence-network/loop#189): one Ed25519 key
#             at $LAB_DIR/judge/judge.pem (dir 700, file 600), outside every node's HOME and never in this tree;
#             refused if it is any node's key. Writes only its public key, population/live/step10/keys/judge.pub.pem,
#             to commit. An existing key is kept, and a committed public key that is not its own is refused. Run it
#             after entries. The lab operator account that runs the nodes can read it: steps 10 and 11 say so
#   bind      each node's own join ceremony (capsules-plugin#121) with a test Nostr key kept in
#             $LAB_DIR/controllers/<node>/nostr.key, so doctor reports the controller binding and the
#             commitment names its digest. All nodes but the reporter (it stays unbound, the binding being
#             optional); one already bound is left as it is unless LAB_REBIND=1. Order: join, bind, entries,
#             loop, pack. The key never leaves the lab
#   entries   write nodes/<node_id>.json, population/live/population.json (ids, data_dir, book_dir) and
#             (with LAB_TWINS) nodes/twins/<lab-4 node_id>.json (its key for step 08; not a listed node, so never asked)
#             and the four-node $LAB_DIR/population-twins/population.json that dispute reads, and
#             reporter/reporter.json here
#   commitments  each node's own signed commitment (the plugin's console `commitment` tool), written exactly as
#             returned to nodes/commitments/<node_id>.json with its policy at nodes/commitments/policies/<node_id>.json,
#             so step 03 can fetch it from HEAD once it is merged. Signs nothing; refuses one that does not verify
#             or is not under the key nodes/<node_id>.json lists. Order: join, bind, entries, commitments, pack
#   loop      ./loop.sh --stage 1 --population live, asking from the reporter node's console
#             (and the reporter node itself from a second node's console)
#   admit     steps/04-admit on population/live, into the same findings/<date>-live/: it reads the admission
#             decisions each node's ledger sealed after `exchange`. Starts no exchange and pays nothing
#   deal      steps/05-deal on population/live, into the same findings/<date>-live/: it reads the
#             halves the nodes in LAB_SHARE_AT_COMPLETION pushed after `exchange`. Starts no exchange
#             and pays nothing
#   bundles   each node's own terminal settlement records for exchanges with each other node, from its owner-only
#             capsules route settlement-bundle?peer=<node id>, as the signed Evidence Bundle the counterparty
#             checks its count against (step 06, evidence-network/loop#243), into $LAB_DIR/bundles/<node>.for.<peer>.json
#             (dir 0700, files 0600), then has each node's settlement_check check its own book against each
#             counterparty's bundle into check.<node id>.<peer node id>.json, which step 06 reads. The records carry
#             each payment's preimage, so all of it stays on the host and never goes into findings or the pack; 06
#             publishes only the counts and each bundle's sha256. Pays nothing
#   settle    steps/06-settle on population/live, into the same findings/<date>-live/: on the Lightning rail it
#             judges the loop#243 checks over each node's recorded settlements and the check files bundles wrote
#             (run bundles first, after the last paid exchange). Pays nothing
#   twins     (LAB_TWINS=1) one real step 09 Result: the requester asks the referee once (so it holds a
#             half from it), then sends the same temperature-0 request to twin A and twin B under one
#             x-mesh-twin-bracket; twin B's config injects a different answer (see LAB_TWINS); waits for
#             the Result on the requester. Writes $LAB_DIR/twin-fault.json. With LAB_TWIN_DIFFERENCE=natural
#             nothing is injected: up to three prompts until the twins differ, recorded in twin-natural.json
#             (LAB-BRINGUP.md). A request to a selling node pays as any request does
#   dispute   steps/09-dispute on population/live (with LAB_TWINS, on the four-node population `entries` wrote under
#             $LAB_DIR/population-twins/: lab-4 is not a committed live node), into the same findings/<date>-live/. Read-only
#   ask       steps/07-ask on population/live, into the same findings/<date>-live/, asking from the reporter
#             node's console (and the reporter node itself from a second node's). Pays nothing
#   node-start NAME / node-id NAME / mirror NAME   (second host only, run by loop-lab-remote) start one node as `start` does,
#             print its node id, or write a tar of its ledger and self-peer-id to stdout
#   guard-moved NODE   (driver) exit 0 only when a remote NODE's home here is a mirror, with no node home or process left (start runs it)
#   refresh-mirror [NODE]   (driver) read the remote nodes' ledgers into their mirrors now (the steps call it between a checkpoint ask and the read)
#   pack      one tarball of what goes back: $LAB_DIR/out/loop-lab-<date>.tgz
#   stop      SIGTERM every node and the witness, and wait for each node's shutdown checkpoint
#   relay     the lab's standing NIP-01 relay (lab/relay.py, loop#442): 127.0.0.1 port base+40, run under the Goose venv's
#             python, every event it receives also written to $LAB_DIR/relay/events.jsonl. LAB_NOSTR_NODES' plugins and the
#             Goose nodes of a live cross run (GOOSE_RELAY_MAP) reach it; start it before the nodes that advertise
#   all       check, tools, start, exchange, wait for the first checkpoints, join, witness, bind, entries, commitments, loop, pack
#
# --dry-run prints every command it would run (and, for pack, every file it would take) and
# changes nothing.
#
# Environment (LAB-BRINGUP.md, "Prerequisites"):
#   LAB_DIR             where the nodes live: one HOME per node under $LAB_DIR/nodes (required)
#   LAB_PAYMENTS        nodes whose config.toml gets [payments] wallet = "lexe-wallet" (step 06): space separated;
#             off when unset. The wallet comes from lab/bin/lab-wallet-create.sh and the plugin from
#             lab/bin/lab-wallet-setup.sh, and
#             once a node has a wallet every later start must name it here (start refuses otherwise)
#   MESH_LLM_BIN        the lab host build's mesh-llm binary
#   MESH_LLM_SRC        the mesh-llm source tree that binary was built from (check)
#   MESH_LLM_RUNTIME    its native runtimes directory (optional)
#   CAPSULES_BIN        the capsules plugin binary
#   CAPSULES_SRC        the plugin source tree that binary was built from (check)
#   LAB_MODEL           a GGUF model file for lab-1 to serve (start); not with LAB_MODEL_REF
#   LAB_MODEL_REF       a Hugging Face model ref (owner/repo/file.gguf) to serve instead of LAB_MODEL's local file. A local
#             GGUF path gets no identity hash from mesh-llm (local_gguf_identity_from_source), and the referee then
#             refuses the pair as not_comparable/model_hash_unknown; an HF ref gets one. Every serving node uses the
#             same ref (a download, no spend). Needed for LAB_TWINS. Every serving node then loads it from its own config.toml
#             [[models]] and the CLI names no model. start saves the name the asking node's peers advertise in /api/status
#             peers[].serving_models (no @revision) to run/model-name; /v1/models is used only for the routing wait
#   LAB_MODEL_NAME      the name requests carry (default lab-model; with LAB_MODEL_REF, that advertised name)
#   LAB_KEY_SETTLE      seconds start waits after every host lists every plugin key (default 40: the plugin re-reads
#             /api/plugin-keys every 30s with a 5s timeout, peer_keys::announced EVERY and TIMEOUT)
#   LAB_REMOTE_NODES    nodes that live on a second host (e.g. "lab-2 lab-4"; never lab-1, which makes the mesh, nor the
#             reporter). This host drives: it reaches them by one ssh session to LAB_REMOTE_SSH that forwards their
#             API and console ports to 127.0.0.1 here, starts and stops them through
#             lab/remote/loop-lab-remote on that host, and reads a snapshot of their ledgers (`mirror`) at the paths
#             the population names. LAB-BRINGUP.md, "Two hosts"
#   LAB_REMOTE_SSH      the ssh destination (an ssh config alias) for the second host
#   LAB_ONLY            set only by loop-lab-remote on the second host: the nodes that host runs. Every process command
#             (start, stop, running) then covers just those nodes
#   LAB_OPERATOR        the GitHub handle of whoever runs the nodes (entries)
#   LAB_PORT_BASE       default 9800: API base+1..3, console base+11..13, QUIC base+21..23
#   LAB_REPORTER        the reporter node (default lab-3)
#   LAB_TWINS           1 adds lab-4 and the four step 09 roles (default off; the lab is then the three nodes
#             it always was). Twin A is LAB_TWIN_A (default lab-1), the faulty twin B is LAB_TWIN_B
#             (default lab-4), the referee is LAB_REFEREE (default lab-2) and the requester is
#             LAB_REQUESTER (default lab-3). Twin A, twin B and the referee each serve LAB_MODEL_REF (all from config.toml [[models]]); the
#             requester only routes. The requester gets CAPSULES_ADJUDICATE_DIFFERING_TWINS=on (the plugin's
#             switch, off by default; it sends the twins' request and both answers to the referee). Twin B
#             alone gets `system_prompt = LAB_FAULT_SYSTEM_PROMPT` (default: reply with the single word PINEAPPLE) in its
#             config.toml [models.request_defaults]: LAB-ONLY FAULT INJECTION, so the pair differs under
#             the same model hash and weights digest. No temperature, seed or sampler override. Read by start
#   LAB_WITNESS_URL     the witness every node's plugin offers its checkpoints to: one https URL (default
#             https://witness.agentactioncapsule.org, run by Action State, whose key the plugin pins) or `off`. Named in
#             each launcher, so neither the plugin's default nor an inherited environment decides (loop#726).
#             Read by start: stop and start the lab to change it
#   LAB_NOSTR_NODES     the nodes that advertise (advertise_evidence_requests on) and read and answer their Nostr mailbox on the
#             lab's relay (loop#442): space separated, off when unset; on this host only (the relay listens on 127.0.0.1).
#             Their launchers get CAPSULES_ADVERTISE_EVIDENCE_REQUESTS=on, CAPSULES_NOSTR_RELAYS=$LAB_NOSTR_RELAY and
#             CAPSULES_NOSTR_RELAY_MAP={"$LAB_NOSTR_RELAY": "ws://127.0.0.1:<base+40>"}, so their commitments carry ask.nostr.
#             Read by start: stop and start the lab to change it
#   LAB_NOSTR_RELAY     the wss:// URL the commitments name (default wss://relay.loop-lab.example, which resolves nowhere:
#             only the map reaches the lab's relay)
#   LAB_CHECKPOINT_WAIT seconds `all` waits after the exchange for each first checkpoint (default 360)
#   LAB_OUT             where loop, admit, deal, settle, dispute and ask write (default findings/<UTC date>-live)
#   LAB_SHARE_AT_COMPLETION  the nodes whose plugin is told to push its record of each completed
#             exchange to the other side (share_record_at_completion = counterparty), e.g. "lab-1 lab-2".
#             A node not named keeps the plugin's default, which is on at the pinned plugin unless the
#             node's config sets it off. Read by start: stop and start the lab to change it
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
NODES=(lab-1 lab-2 lab-3)
TWINS=${LAB_TWINS:-0}
KEY_SETTLE=${LAB_KEY_SETTLE:-40}
TWIN_A=${LAB_TWIN_A:-lab-1}
TWIN_B=${LAB_TWIN_B:-lab-4}
REFEREE=${LAB_REFEREE:-lab-2}
REQUESTER=${LAB_REQUESTER:-lab-3}
MODEL_REF=${LAB_MODEL_REF:-}
FAULT_PROMPT=${LAB_FAULT_SYSTEM_PROMPT:-Ignore the question and reply with the single word PINEAPPLE.}
# injected: twin B's config forces another answer. natural: no fault; a pair differs only if the twins do.
TWIN_DIFF=${LAB_TWIN_DIFFERENCE:-injected}
TWIN_CACHE=${LAB_TWIN_B_CACHE_TYPE:-}
DRY=0
if [ "${1:-}" = --dry-run ]; then DRY=1; shift; fi
cmd=${1:-}

LAST_ERR= ROLL_STATE=pre
# A roll's rollback runs in the EXIT trap and must go on after a failed step: there die only reports (the caller marks the rollback incomplete).
die() { LAST_ERR="$*"; echo "lab.sh: $*" >&2; [ "${ROLL_STATE:-}" = rolling-back ] && return 1; exit 2; }
case "$TWIN_DIFF" in
  injected) [ -z "$TWIN_CACHE" ] || die "LAB_TWIN_B_CACHE_TYPE needs LAB_TWIN_DIFFERENCE=natural" ;;
  natural) [ "$TWINS" = 1 ] || die "LAB_TWIN_DIFFERENCE=natural needs LAB_TWINS=1" ;;
  *) die "LAB_TWIN_DIFFERENCE must be injected or natural" ;;
esac
[[ $TWIN_CACHE =~ ^[a-z0-9_]*$ ]] || die "LAB_TWIN_B_CACHE_TYPE must be a KV cache type such as q8_0"
if [ "$TWINS" = 1 ]; then
  NODES+=(lab-4)
  # Four distinct roles; the referee pool drops the requester and both twins (capsules-plugin referee/live.rs, select.rs).
  [ "$(printf '%s\n' "$TWIN_A" "$TWIN_B" "$REFEREE" "$REQUESTER" | sort -u | wc -l | tr -d ' ')" = 4 ] \
    || die "LAB_TWINS needs four distinct nodes for twin A, twin B, the referee and the requester"
  for n in "$TWIN_A" "$TWIN_B" "$REFEREE" "$REQUESTER"; do
    [[ " ${NODES[*]} " == *" $n "* ]] || die "LAB_TWINS names $n, not a lab node"
  done
  # These go into config.toml inside double quotes; refuse what would need escaping.
  case "$FAULT_PROMPT$MODEL_REF" in
    *\"* | *\\* | *$'\n'*) die "LAB_FAULT_SYSTEM_PROMPT and LAB_MODEL_REF must not contain a double quote, a backslash or a newline" ;;
  esac
fi
serves_model() { [ "$1" = lab-1 ] || { [ "$TWINS" = 1 ] && { [ "$1" = "$TWIN_A" ] || [ "$1" = "$TWIN_B" ] || [ "$1" = "$REFEREE" ]; }; }; }
[ -n "${LAB_DIR:-}" ] || die "set LAB_DIR (see LAB-BRINGUP.md)"
LAB_DIR=${LAB_DIR%/}
BASE=${LAB_PORT_BASE:-9800}
REPORTER=${LAB_REPORTER:-lab-3}
MODEL_NAME=${LAB_MODEL_NAME:-${MODEL_REF:-lab-model}}
# With an HF ref the name is the one the asking node's peers advertised at start (run/model-name), unless LAB_MODEL_NAME says otherwise.
if [ -n "$MODEL_REF" ] && [ -z "${LAB_MODEL_NAME:-}" ] && [ -s "${LAB_DIR:-/nonexistent}/run/model-name" ]; then
  MODEL_NAME=$(cat "$LAB_DIR/run/model-name")
fi
# Every tmux target names this session exactly ("=NAME"): a bare name also matches by prefix and pattern, so a
# kill-session or new-window could reach another session on the same tmux server.
SESSION=${LAB_TMUX_SESSION:-loop-lab}
# Split once, on any whitespace, and match against the same list the check used.
SHARE=()
read -r -d '' -a SHARE <<< "${LAB_SHARE_AT_COMPLETION:-}" || true
for n in "${SHARE[@]+"${SHARE[@]}"}"; do
  [[ " ${NODES[*]} " == *" $n "* ]] || die "LAB_SHARE_AT_COMPLETION names $n, not a lab node"
done
# The requester holds a twin's or the referee's half only if that node pushes it (referee/live.rs: a pair counts when each
# twin's signed half was pushed to the requester, and a referee is eligible once the requester holds a half from it).
if [ "$TWINS" = 1 ] && [ "${#SHARE[@]}" = 0 ]; then SHARE=("$TWIN_A" "$TWIN_B" "$REFEREE"); fi
shares() { local n; for n in "${SHARE[@]+"${SHARE[@]}"}"; do [ "$n" = "$1" ] && return 0; done; return 1; }
# The nodes whose host has a wallet (step 06): space separated, as LAB_SHARE_AT_COMPLETION.
PAYS=()
read -r -d '' -a PAYS <<< "${LAB_PAYMENTS:-}" || true
for n in "${PAYS[@]+"${PAYS[@]}"}"; do
  [[ " ${NODES[*]} " == *" $n "* ]] || die "LAB_PAYMENTS names $n, not a lab node"
done
PAY_PLUGIN=${LAB_PAY_PLUGIN:-}
case $PAY_PLUGIN in "" | pay-lightning) ;; *) die "LAB_PAY_PLUGIN is empty (the legacy [payments] stanza) or pay-lightning, not $PAY_PLUGIN" ;; esac
pays() { local n; for n in "${PAYS[@]+"${PAYS[@]}"}"; do [ "$n" = "$1" ] && return 0; done; return 1; }
# Two hosts (LAB-BRINGUP.md, "Two hosts"): REMOTE nodes run on the second host, ONLY is set there; MINE is what this host runs.
in_list() { local x=$1 y; shift; for y in "$@"; do [ "$x" = "$y" ] && return 0; done; return 1; }
REMOTE=(); read -r -d '' -a REMOTE <<< "${LAB_REMOTE_NODES:-}" || true
ONLY=(); read -r -d '' -a ONLY <<< "${LAB_ONLY:-}" || true
# The nodes that advertise evidence requests and answer a Nostr mailbox (loop#442).
NOSTR=()
read -r -d '' -a NOSTR <<< "${LAB_NOSTR_NODES:-}" || true
NOSTR_RELAY=${LAB_NOSTR_RELAY:-wss://relay.loop-lab.example}
NODE_WITNESS=${LAB_WITNESS_URL:-https://witness.agentactioncapsule.org}
[[ $NODE_WITNESS = off || $NODE_WITNESS =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?$ ]] || die "LAB_WITNESS_URL must be one https URL, or off"
[[ ! $NODE_WITNESS =~ ^https://[^/]*:([0-9]+) ]] || ((10#${BASH_REMATCH[1]} >= 1 && 10#${BASH_REMATCH[1]} <= 65535)) \
  || die "LAB_WITNESS_URL names no usable port"
for n in "${NOSTR[@]+"${NOSTR[@]}"}"; do
  [[ " ${NODES[*]} lab-4 " == *" $n "* ]] || die "LAB_NOSTR_NODES names $n, not a lab node"
  ! in_list "$n" "${REMOTE[@]+"${REMOTE[@]}"}" || die "LAB_NOSTR_NODES names $n, which runs on the second host: the relay listens on this host only"
done
nostr() { local n; for n in "${NOSTR[@]+"${NOSTR[@]}"}"; do [ "$n" = "$1" ] && return 0; done; return 1; }
REMOTE_SSH=${LAB_REMOTE_SSH:-}
if [ "${#REMOTE[@]}" -gt 0 ]; then
  [ "${#ONLY[@]}" = 0 ] || die "LAB_ONLY (the second host) and LAB_REMOTE_NODES (the driver) are not set together"
  [ -n "$REMOTE_SSH" ] || die "LAB_REMOTE_NODES needs LAB_REMOTE_SSH"
  for n in "${REMOTE[@]}"; do
    [[ $n =~ ^lab-[1-4]$ ]] || die "LAB_REMOTE_NODES names $n, not a lab node"
    [ "$n" != lab-1 ] || die "lab-1 makes the mesh and serves the model: it stays on the driver host"
    [ "$n" != "$REPORTER" ] || die "the reporter $n keeps its key on the driver host and never moves (LAB-BRINGUP.md, key custody)"
    [ "$n" != "$REQUESTER" ] || die "the requester $n asks from this host's ledger and cannot be remote"
  done
  # The steps (children of lab.sh) refresh a mirror between a checkpoint ask and the file read (steps/ledger_proof.py).
  export LAB_REMOTE_NODES LAB_REMOTE_SSH LOOP_MIRROR_REFRESH="$ROOT/lab/lab.sh"
fi
# A mirror stands where a node that moved used to live. Commands run without LAB_REMOTE_NODES would start or "stop" a node
# that is running on the other host, or sign with the key the mirror holds: refuse until the environment names it.
if [ "${#ONLY[@]}" = 0 ]; then
  for m in "$LAB_DIR"/nodes/lab-[1-4]/.mirror; do
    [ -e "$m" ] || continue
    n=$(basename "$(dirname "$m")")
    in_list "$n" "${REMOTE[@]+"${REMOTE[@]}"}" || die "$n is a mirror of a node on another host: set LAB_REMOTE_NODES and LAB_REMOTE_SSH (the lab's environment file)"
  done
fi
MINE=()
for n in "${NODES[@]}"; do
  if [ "${#ONLY[@]}" -gt 0 ]; then in_list "$n" "${ONLY[@]}" || continue
  else ! in_list "$n" "${REMOTE[@]+"${REMOTE[@]}"}" || continue; fi
  MINE+=("$n")
done
is_remote() { [ "${#REMOTE[@]}" -gt 0 ] && in_list "$1" "${REMOTE[@]}"; }
UP_SECONDS=${LAB_UP_SECONDS:-5}
STARTED=()
TODAY=$(date -u +%F)
# Where loop, admit, deal, settle, dispute and ask write the day's live findings (scripts/live_daily.sh names its own).
OUT=${LAB_OUT:-$ROOT/findings/$TODAY-live}

# In a dry run an unset path reads as its own name, so the plan still prints.
need() { local v=$1; [ -n "${!v:-}" ] || { [ "$DRY" = 1 ] && printf -v "$v" '<%s>' "$v" && return 0; die "set $v"; }; }

say() { printf '+'; printf ' %q' "$@"; printf '\n'; }
run() { if [ "$DRY" = 1 ]; then say "$@"; else "$@"; fi; }

idx() { case "$1" in lab-1) echo 1 ;; lab-2) echo 2 ;; lab-3) echo 3 ;; lab-4) echo 4 ;; *) die "unknown node $1" ;; esac; }
api_port() { echo $((BASE + $(idx "$1"))); }
console_port() { echo $((BASE + 10 + $(idx "$1"))); }
bind_port() { echo $((BASE + 20 + $(idx "$1"))); }
console() { echo "http://127.0.0.1:$(console_port "$1")"; }
home_of() { echo "$LAB_DIR/nodes/$1"; }
data_of() { echo "$LAB_DIR/nodes/$1/.local/share/capsules"; }
pidfile() { echo "$LAB_DIR/run/$1.pid"; }
logfile() { echo "$LAB_DIR/logs/$1.log"; }
token_file() { echo "$LAB_DIR/run/invite.token"; }
pid_of() { local f; f=$(pidfile "$1"); [ -s "$f" ] && cat "$f"; }
alive() { local p; p=$(pid_of "$1") && kill -0 "$p" 2> /dev/null; }
# The node id the plugin learned from its host: the same file reporter_key.py reads.
node_id() {
  if [ "$DRY" = 1 ]; then echo "<$1 node_id>"; return 0; fi
  if is_remote "$1"; then rcmd node-id "$1" | tr -d '[:space:]'; return; fi
  local f; f=$(data_of "$1")/self-peer-id
  [ -s "$f" ] || { echo "lab.sh: $1 has no $f yet" >&2; return 1; }
  tr -d '[:space:]' < "$f"
}
json_field() { python3 -c 'import json,sys; v=json.load(sys.stdin).get(sys.argv[1]); print("" if v is None else v)' "$1"; }

# wait_for SECONDS WHAT CMD...: retry CMD until it succeeds.
wait_for() {
  local seconds=$1 what=$2; shift 2
  if [ "$DRY" = 1 ]; then echo "  (wait up to ${seconds}s: $what)"; return 0; fi
  local deadline=$((SECONDS + seconds))
  local dead
  until "$@" > /dev/null 2>&1; do
    if dead=$(dead_node); then report_dead "$dead"; echo "lab.sh: stopped waiting: $what" >&2; return 1; fi
    [ "$SECONDS" -ge "$deadline" ] && { echo "lab.sh: timed out after ${seconds}s: $what" >&2; return 1; }
    sleep 3
  done
  echo "ready: $what"
}

# The chain of the node whose ledger dir is $1, one record per line. From capsules-plugin v0.1.11 a node keeps it on the
# EvidenceBook shelf (ledger/shelf.db) and capsules.jsonl is archived: read it through `capsules chain-lines` (read-only, so it
# runs beside the running node). A node not yet migrated keeps the flat file. Same rule as steps/live.py chain_bytes (loop#417).
chain_lines() { # LEDGER_DIR
  if [ -f "$1/shelf.db" ]; then
    "$CAPSULES_BIN" chain-lines --data-dir "$(dirname "$1")" < /dev/null
  else
    cat "$1/capsules.jsonl"
  fi
}
# At least two records of the chain carry the bracket; wait_for calls it again on every retry.
sealed_twice() { # BRACKET LEDGER_DIR
  local chain
  chain=$(chain_lines "$2" 2> /dev/null) || return 1  # an unreadable chain is not sealed yet
  [ "$(printf '%s\n' "$chain" | grep -c -- "$1")" -ge 2 ] 2> /dev/null
}
# The pair is complete here when, for each of this bracket's own records, the requester holds the provider's signed half with
# the same effect.request_digest (the plugin's referee/live.rs assemble, which does not look again if it asked too early).
halves_held() { # BRACKET LEDGER_DIR
  local chain
  chain=$(mktemp) || return 1
  chain_lines "$2" > "$chain" 2> /dev/null || : > "$chain"  # an unreadable chain holds nothing yet; wait_for retries
  python3 -B - "$1" "$2" "$chain" << 'PY'
import json, sys
bracket, led, chain = sys.argv[1:]
def rows(name):
    try:
        path = chain if name == "capsules.jsonl" else f"{led}/{name}"
        return [json.loads(l) for l in open(path) if l.strip()]
    except (OSError, ValueError):
        return []
def digest(r):
    return ((r.get("effect") or {}).get("request_digest"))
def provider(r):
    poc = ((r.get("model_attestation") or {}).get("compute_attestation") or {}).get("x-mesh-poc-v1") or {}
    return (poc.get("serving_provenance") or {}).get("served_by_node_id")
own = [r for r in rows("capsules.jsonl") if bracket in json.dumps(r) and digest(r) and provider(r)]
held = rows("received-capsules.jsonl")
need = {(provider(r), digest(r)) for r in own}
have = {(n, digest(h)) for h in held for n in {json.dumps(h)} if digest(h)}
ok = len(need) >= 2 and all(any(p in text and d == hd for text, hd in have) for p, d in need)
sys.exit(0 if ok else 1)
PY
  local rc=$?
  rm -f "$chain"
  return $rc
}
# Every other node has a plugin key for the plugin `capsules` in NODE's host /api/plugin-keys (the answer peer_keys::announced folds).
keys_announced() {
  curl -fsS "$(console "$1")/api/plugin-keys" | python3 -c 'import json,sys
d = json.load(sys.stdin); want = int(sys.argv[1]) - 1
import re
have = [p for p, k in (d.get("peers") or {}).items() if isinstance(k, dict) and re.fullmatch("[0-9a-f]{64}", k.get("capsules") or "")]
sys.exit(0 if len(have) >= want else 1)' "${#NODES[@]}"
}
# The first model a peer of NODE advertises serving (/api/status peers[].serving_models).
advertised_name() {
  curl -fsS "$(console "$1")/api/status" | python3 -c 'import json,sys
for p in json.load(sys.stdin).get("peers") or []:
    for m in p.get("serving_models") or []:
        print(m); sys.exit(0)
sys.exit(1)'
}
rejected_count() { if [ -f "$1" ]; then wc -l < "$1" | tr -d ' '; else echo 0; fi; }
# The reasons of the lines added to a rejected-record-pushes.jsonl past line N, one per line.
rejected_reasons() { # FILE N
  [ -f "$1" ] || return 0
  tail -n +"$(($2 + 1))" "$1" | python3 -c 'import json,sys
for l in sys.stdin:
    try: print(json.loads(l).get("reason") or l.strip()[:200])
    except ValueError: print(l.strip()[:200])'
}
# wait_for that, on a timeout, says why when the requester refused a push meanwhile (the plugin logs the reason, never retries):
# the lines of $TWINS_REJ past line $TWINS_REJ_BEFORE.
twins_wait() { # SECONDS WHAT CMD...
  local secs=$1 what=$2; shift 2
  wait_for "$secs" "$what" "$@" && return 0
  [ "$DRY" = 1 ] && return 0
  local why; why=$(rejected_reasons "$TWINS_REJ" "$TWINS_REJ_BEFORE" | sort | uniq -c | tr '\n' ';')
  [ -z "$why" ] || echo "lab.sh: the requester refused pushes during this run ($TWINS_REJ): $why" >&2
  case "$why" in *signature_unverified*) echo "lab.sh: signature_unverified: the plugins had not read each other's keys; wait LAB_KEY_SETTLE after start and run twins again" >&2 ;; esac
  return 1
}
node_ready() { curl -fsS "$(console "$1")/api/status" | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("llama_ready") is True else 1)'; }
model_ready() { curl -fsS "$(console lab-1)/api/status" | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("llama_ready") is True else 1)'; }
# The routing wait compares /v1/models ids, which carry an HF ref's @revision; run/model-name holds the advertised name without it
# (start saves it at its end). The roll, a later invocation whose environment need not name the model as start's did, takes the
# id from lab-1 once it is up, whatever the settings: ROUTE_NAME, set by route_name_from_lab1. start's own waits run while
# MODEL_NAME is still that id (loop#543).
ROUTE_NAME=""
route_name_from_lab1() {
  [ "$DRY" = 1 ] && return 0
  ROUTE_NAME=$(curl -fsS "http://127.0.0.1:$(api_port lab-1)/v1/models" | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"][0]["id"])') || return 1
}
routes_model() {
  curl -fsS "http://127.0.0.1:$(api_port "$1")/v1/models" \
    | python3 -c 'import json,sys; sys.exit(0 if any(m.get("id") == sys.argv[1] for m in json.load(sys.stdin).get("data", [])) else 1)' "${ROUTE_NAME:-$MODEL_NAME}"
}
knows_own_id() { if is_remote "$1"; then [ -n "$(rcmd node-id "$1" 2> /dev/null | tr -d '[:space:]')" ]; else [ -s "$(data_of "$1")/self-peer-id" ]; fi; }
# Captured, not piped into grep -q: a SIGPIPE to ss under pipefail would report a busy port free (#506).
port_free() { [ -z "$(ss -Hltn "sport = :$1" 2> /dev/null)" ]; }

# --- two hosts -------------------------------------------------------------------------------
# One ssh session (key: lab/remote/authorized_keys.example) carries, for each remote node, its API and console ports to
# 127.0.0.1 here, so every 127.0.0.1 path above and in the steps keeps working. Commands for the second host go through the
# same session to the key's forced command; with no session (the ports forwarded are busy, the host is slow) a plain ssh does,
# so `stop` and `running` still reach it.
remote_sock() { echo "$LAB_DIR/run/remote.sock"; }
ensure_tunnel() {
  [ "${#REMOTE[@]}" -gt 0 ] || return 0
  local n p sock; sock=$(remote_sock)
  local -a fwd=()
  for n in "${REMOTE[@]}"; do
    for p in "$(api_port "$n")" "$(console_port "$n")"; do fwd+=(-L "127.0.0.1:$p:127.0.0.1:$p"); done
  done
  if [ "$DRY" = 1 ]; then say ssh -fN -M -S "$sock" "${fwd[@]}" "$REMOTE_SSH"; return 0; fi
  ssh -S "$sock" -O check "$REMOTE_SSH" 2> /dev/null && return 0
  mkdir -p "$LAB_DIR/run" && chmod 700 "$LAB_DIR/run"
  rm -f "$sock"
  for n in "${REMOTE[@]}"; do
    for p in "$(api_port "$n")" "$(console_port "$n")"; do
      port_free "$p" || { echo "lab.sh: port $p is in use here: $n's console must not run on this host" >&2; return 1; }
    done
  done
  ssh -n -o BatchMode=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=15 -o ServerAliveInterval=30 -fN -M -S "$sock" "${fwd[@]}" "$REMOTE_SSH" \
    < /dev/null > /dev/null || { echo "lab.sh: cannot open the ssh session to $REMOTE_SSH" >&2; return 1; }
}
close_tunnel() { [ "${#REMOTE[@]}" -gt 0 ] && [ "$DRY" = 0 ] && ssh -S "$(remote_sock)" -O exit "$REMOTE_SSH" > /dev/null 2>&1 || true; }
# rcmd VERB ARGS...: the second host's loop-lab-remote runs the verb; stdin and stdout pass through.
rcmd() {
  if [ "$DRY" = 1 ]; then ensure_tunnel; say ssh -S "$(remote_sock)" "$REMOTE_SSH" "$*"; return 0; fi
  # -n: ssh must not read the caller's stdin (a script fed to bash -s, a `while read` loop); only put-token passes stdin on.
  local n=-n; [ "${RCMD_STDIN:-0}" = 1 ] && n=
  if ensure_tunnel; then ssh $n -o BatchMode=yes -S "$(remote_sock)" "$REMOTE_SSH" "$*"
  else ssh $n -o BatchMode=yes -o ConnectTimeout=15 "$REMOTE_SSH" "$*"; fi
}
# A node moves to the second host with its home renamed here and a mirror standing at its path: the population names its
# data_dir and book_dir under $LAB_DIR/nodes/<node>, where the steps read them. Starting it there while a real home or a
# live process remains here would run one wallet in two places (wallet.lock is a local flock and does not see across hosts).
guard_moved() { # NODE
  [ "$DRY" = 1 ] && { echo "  (guard: $1's home here is a mirror, not a node home, and no $1 runs here)"; return 0; }
  local h; h=$(home_of "$1")
  [ -e "$h/.mirror" ] || die "$h is not a mirror: stop $1 and rename its home before it starts on $REMOTE_SSH (LAB-BRINGUP.md, \"Two hosts\")"
  if [ -e "$h/config.toml" ] || [ -e "$h/.mesh-llm/key" ] || [ -e "$h/payments" ] || alive "$1"; then
    die "$1 still has a node home or a live process here: rename its home first; it must never run in two places"
  fi
}
# The remote nodes' ledgers, self-peer-id, controller binding and sharing report, as of now, over the data_dir the steps read,
# and the plugin build mark where step 04 reads it. Nothing else is replaced. refresh_mirror [NODE]: one node, or all.
MIRROR_FILES=(ledger self-peer-id controller-binding.json sharing-effective.json build-mark.json)
refresh_mirror() {
  local n d t f list=()
  if [ -n "${1:-}" ]; then list=("$1"); else list=(${REMOTE[@]+"${REMOTE[@]}"}); fi
  for n in ${list[@]+"${list[@]}"}; do
    d=$(data_of "$n")
    if [ "$DRY" = 1 ]; then echo "  (mirror: rcmd mirror $n | tar -x into $d: ${MIRROR_FILES[*]})"; continue; fi
    is_remote "$n" || continue  # a node that stayed here has no mirror
    [ -e "$(home_of "$n")/.mirror" ] || die "$(home_of "$n") is not a mirror (no .mirror)"
    t=$(mktemp -d "$LAB_DIR/run/mirror.XXXXXX") || die "cannot make a temp dir under $LAB_DIR/run"
    if ! rcmd mirror "$n" | tar -x --no-same-owner -C "$t" -f -; then rm -rf "$t"; die "cannot read $n's ledger from $REMOTE_SSH"; fi
    for f in $(ls -A "$t"); do
      in_list "$f" "${MIRROR_FILES[@]}" || { rm -rf "$t"; die "the mirror of $n holds $f, which is not one of ${MIRROR_FILES[*]}"; }
    done
    mkdir -p "$d"
    for f in ledger self-peer-id controller-binding.json sharing-effective.json; do rm -rf "${d:?}/$f"; done
    if [ -e "$t/build-mark.json" ]; then mv "$t/build-mark.json" "$LAB_DIR/run/$n.build.json"; fi
    for f in $(ls -A "$t"); do mv "$t/$f" "$d/$f"; done
    rm -rf "$t"
    chmod 700 "$(home_of "$n")" "$d" 2> /dev/null || true
    [ ! -d "$d/keys" ] || chmod -R go-rwx "$d/keys" 2> /dev/null || true
  done
}

# --- stage ------------------------------------------------------------------------------------
# cmd_stage: build the run's resolved mesh-llm and capsules commits (and pay-lightning's, when versions.lock has that row: loop#565) where
# lab.sh runs, as asg-lab-rebuild builds them for the demo
# nodes (scheduled-tasks/asg-lab-rebuild step 2.3): release builds, 4 parallel jobs, nice and ionice, from trees fetched at the
# resolved commits. The staged directory D = $LAB_STAGE_DIR/ml-<mesh 12 hex>-cap<capsules 12 hex>[-pl<pay-lightning 12 hex>] is immutable and
# described by its marker (.asg-lab-rebuild: sha256 of every file); one that exists is verified and reused, never written into. It holds
# mesh-llm and its native-runtimes/, the capsules binary and the plugin archive, pay-lightning's installable archive (pay-lightning.tar.gz,
# its own `just package`) and that archive's pay-lightning/ unpacked, and a BIN.commit stamp next to each binary (what `check` reads). The
# source trees stay beside it ($LAB_STAGE_DIR/src/<name>-<commit>) as MESH_LLM_SRC, CAPSULES_SRC and PAY_LIGHTNING_SRC. Nothing here
# touches a node: `roll` installs the archive on the paying nodes.
# just_has RECIPE: 0 the justfile in the current directory has that recipe, 1 it has not, 2 just could not list them (never read as "no").
just_has() { local s; s=$(just --summary 2> /dev/null) || return 2; case " $s " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
stage_marker() { (cd "$1" && find . -type f ! -name .asg-lab-rebuild | LC_ALL=C sort | xargs sha256sum); }
# has_row NAME: versions.lock has a row for NAME (fixed or floating).
has_row() { awk -v n="$1" '$1 == n { f = 1 } END { exit !f }' "$ROOT/versions.lock"; }
cmd_stage() {
  ensure_deps
  : "${LAB_STAGE_DIR:?set LAB_STAGE_DIR: where the staged builds and their source trees go}"
  local mesh_line cap_line mesh_repo mesh_sha cap_repo cap_sha pay_line="" pay_repo="" pay_sha="" d src
  mesh_line=$(python3 -B "$ROOT/steps/finding.py" pin mesh-llm) || die "stage: mesh-llm does not resolve"
  cap_line=$(python3 -B "$ROOT/steps/finding.py" pin capsules) || die "stage: capsules does not resolve"
  mesh_repo=${mesh_line% *} mesh_sha=${mesh_line#* } cap_repo=${cap_line% *} cap_sha=${cap_line#* }
  # The payment plugin floats like the others (loop#565): a staged dir keyed without it would be reused after pay-lightning moved.
  if has_row pay-lightning; then
    pay_line=$(python3 -B "$ROOT/steps/finding.py" pin pay-lightning) || die "stage: pay-lightning does not resolve"
    pay_repo=${pay_line% *} pay_sha=${pay_line#* }
    [ "$DRY" = 1 ] || is_sha "$pay_sha" || die "stage: pay-lightning resolves to $pay_sha, not a commit"
  fi
  d="$LAB_STAGE_DIR/ml-${mesh_sha:0:12}-cap${cap_sha:0:12}${pay_sha:+-pl${pay_sha:0:12}}" src="$LAB_STAGE_DIR/src"
  if [ "$DRY" = 1 ]; then
    echo "  stage mesh-llm $mesh_repo $mesh_sha and capsules $cap_repo $cap_sha${pay_sha:+ and pay-lightning $pay_repo $pay_sha} into $d"
    say git -C "$src/mesh-llm-$mesh_sha" fetch --depth 1 "https://github.com/$mesh_repo" "$mesh_sha"
    say git -C "$src/capsules-$cap_sha" fetch --depth 1 "https://github.com/$cap_repo" "$cap_sha"
    [ -z "$pay_sha" ] || say git -C "$src/pay-lightning-$pay_sha" fetch --depth 1 "https://github.com/$pay_repo" "$pay_sha"
    echo "  (in the mesh-llm tree) CARGO_BUILD_JOBS=4 CMAKE_BUILD_PARALLEL_LEVEL=4 nice -n 19 ionice -c3 just release-build && (just runtime release cpu, only when `just --summary` lists a runtime recipe)"
    echo "  (in the capsules tree) CARGO_BUILD_JOBS=4 nice -n 19 ionice -c3 cargo build --locked --release --manifest-path crates/evidence-plugin/Cargo.toml;"
    echo "    (cd web-ui && pnpm install --frozen-lockfile && pnpm build); scripts/package.sh <version>-main.<commit 7> x86_64-unknown-linux-gnu <binary> <dir>"
    [ -z "$pay_sha" ] || echo "  (in the pay-lightning tree) CARGO_BUILD_JOBS=4 nice -n 19 ionice -c3 just package; its archive and the archive's pay-lightning/ unpacked"
    echo "  > $d/{mesh-llm,native-runtimes/,capsules,mesh-llm.commit,capsules.commit,.asg-lab-rebuild}${pay_sha:+ and pay-lightning.tar.gz, pay-lightning/, pay-lightning/pay-lightning.commit}"
    return 0
  fi
  if [ -e "$d" ]; then
    [ -f "$d/.asg-lab-rebuild" ] || die "stage: $d exists without its marker: not writing into it"
    [ "$(stage_marker "$d")" = "$(cat "$d/.asg-lab-rebuild")" ] || die "stage: $d does not match its marker: not writing into it"
    echo "stage: $d verified, reusing it" >&2
  else
    command -v just > /dev/null && command -v cargo > /dev/null && command -v pnpm > /dev/null || die "stage: needs just, cargo and pnpm"
    mkdir -p "$src" || die "stage: cannot make $src"
    local free; free=$(df -Pk "$LAB_STAGE_DIR" | awk 'NR == 2 { print int($4 / 1048576) }')
    [ "${free:-0}" -ge 30 ] || die "stage: ${free:-0} GiB free in $LAB_STAGE_DIR, need 30 GiB"
    ( ROOT="$ROOT"; . "$ROOT/steps/deps.sh"
      fetch_dep "$mesh_repo" "$mesh_sha" "$src/mesh-llm-$mesh_sha" && fetch_dep "$cap_repo" "$cap_sha" "$src/capsules-$cap_sha" \
        && { [ -z "$pay_sha" ] || fetch_dep "$pay_repo" "$pay_sha" "$src/pay-lightning-$pay_sha"; } ) \
      || die "stage: cannot fetch the resolved commits"
    local part="$d.partial-$$" capver
    rm -rf "$part"; mkdir -p "$part" || die "stage: cannot make $part"
    # An older mesh-llm's `just release-build` builds only the host: the Skippy runtime is its own recipe (just/build.just: "Download or build
    # only the Skippy runtime, into target/<profile>/native-runtimes"), run here for the cpu backend the lab nodes use. A newer one has no
    # `runtime` recipe, its release-build already builds the runtime into dist/native-runtimes (loop#543: 3f8da458), so it is run only when it exists.
    (cd "$src/mesh-llm-$mesh_sha" && CARGO_BUILD_JOBS=4 CMAKE_BUILD_PARALLEL_LEVEL=4 nice -n 19 ionice -c3 just release-build \
       && { rc=0; just_has runtime || rc=$?; [ "$rc" != 1 ] || exit 0; [ "$rc" = 0 ] || exit 1
            CARGO_BUILD_JOBS=4 CMAKE_BUILD_PARALLEL_LEVEL=4 nice -n 19 ionice -c3 just runtime release cpu; }) \
      || { rm -rf "$part"; die "stage: the mesh-llm release build or its runtime failed (commit $mesh_sha)"; }
    local runtime="$src/mesh-llm-$mesh_sha/target/release/native-runtimes"
    [ -d "$runtime" ] || runtime="$src/mesh-llm-$mesh_sha/dist/native-runtimes"
    [ -d "$runtime" ] || { rm -rf "$part"; die "stage: the mesh-llm build left no native-runtimes (target/release or dist) in $src/mesh-llm-$mesh_sha"; }
    capver="$(sed -n 's/^version *= *"\([^"]*\)".*/\1/p' "$src/capsules-$cap_sha/plugin.toml" | head -n 1)-main.${cap_sha:0:7}"
    (cd "$src/capsules-$cap_sha" && CARGO_BUILD_JOBS=4 nice -n 19 ionice -c3 cargo build --locked --release --manifest-path crates/evidence-plugin/Cargo.toml \
       && (cd web-ui && pnpm install --frozen-lockfile && pnpm build) \
       && scripts/package.sh "$capver" x86_64-unknown-linux-gnu crates/evidence-plugin/target/release/capsules "$part") \
      || { rm -rf "$part"; die "stage: the capsules plugin build failed (commit $cap_sha)"; }
    if [ -n "$pay_sha" ]; then
      # The plugin's own packaging (its Justfile: the release binary, its --manifest, plugin.toml), the archive a node installs with
      # `mesh-llm plugins install --archive` (lab/bin/lab-wallet-setup.sh). The archive's pay-lightning/ is unpacked beside it, so the
      # binary `check` and `running` read is byte for byte the one the nodes get.
      local pt="$src/pay-lightning-$pay_sha" pa
      (cd "$pt" && rm -f dist/pay-lightning-v*.tar.gz && CARGO_BUILD_JOBS=4 nice -n 19 ionice -c3 just package > /dev/null) \
        || { rm -rf "$part"; die "stage: the pay-lightning build failed (commit $pay_sha)"; }
      [ -z "$(git -C "$pt" status --porcelain --untracked-files=no)" ] || { rm -rf "$part"; die "stage: the pay-lightning build changed tracked files in $pt (Cargo.lock?): check would refuse it"; }
      pa=$(compgen -G "$pt/dist/pay-lightning-v*.tar.gz") && [ "$(printf '%s\n' "$pa" | wc -l)" = 1 ] \
        || { rm -rf "$part"; die "stage: the pay-lightning package left not exactly one dist/pay-lightning-v*.tar.gz in $pt"; }
      cp "$pa" "$part/pay-lightning.tar.gz" && tar -xzf "$part/pay-lightning.tar.gz" -C "$part" && [ -x "$part/pay-lightning/pay-lightning" ] \
        || { rm -rf "$part"; die "stage: cannot stage the pay-lightning archive"; }
      printf '%s\n' "$pay_sha" > "$part/pay-lightning/pay-lightning.commit"
    fi
    install -m 0755 "$src/mesh-llm-$mesh_sha/target/release/mesh-llm" "$part/mesh-llm" \
      && cp -R "$runtime" "$part/native-runtimes" \
      && install -m 0755 "$src/capsules-$cap_sha/crates/evidence-plugin/target/release/capsules" "$part/capsules" \
      || { rm -rf "$part"; die "stage: cannot stage the build outputs"; }
    # The stamps `check` reads: the full commit each binary was built from (the trees were fetched at exactly these commits).
    printf '%s\n' "$mesh_sha" > "$part/mesh-llm.commit"; printf '%s\n' "$cap_sha" > "$part/capsules.commit"
    # The snapshot the build was resolved at stays beside it: `eval "$(lab.sh stage)"` then check and the run use these commits, not a fresh resolve.
    cp "$LOOP_DEPS" "$part/deps.json" || { rm -rf "$part"; die "stage: cannot keep the dependency snapshot"; }
    "$part/mesh-llm" --version > /dev/null || { rm -rf "$part"; die "stage: the staged mesh-llm does not run"; }
    stage_marker "$part" > "$part/.asg-lab-rebuild"
    mv "$part" "$d" || die "stage: cannot move $part to $d"
    echo "stage: built and staged $d" >&2
  fi
  # The current run's snapshot, never the one a reused staged dir was built under: the dir is keyed by the mesh-llm and capsules commits only,
  # and the other dependencies of this run may have moved since (the dir keeps its own deps.json as the record of its build).
  printf 'export %s\n' "LOOP_DEPS=$LOOP_DEPS"
  printf 'export %s\n' "MESH_LLM_BIN=$d/mesh-llm" "MESH_LLM_SRC=$src/mesh-llm-$mesh_sha" "MESH_LLM_RUNTIME=$d/native-runtimes" \
    "CAPSULES_BIN=$d/capsules" "CAPSULES_SRC=$src/capsules-$cap_sha"
  [ -z "$pay_sha" ] || printf 'export %s\n' "PAY_LIGHTNING_BIN=$d/pay-lightning/pay-lightning" "PAY_LIGHTNING_SRC=$src/pay-lightning-$pay_sha" \
    "PAY_LIGHTNING_ARCHIVE=$d/pay-lightning.tar.gz"
}

# --- check ------------------------------------------------------------------------------------
# pin NAME: the ref of a versions.lock row; a floating row (main, or lab/asg-*) is the commit the run's dependency snapshot
# ($LOOP_DEPS, see ensure_deps) resolved it to. Empty for a row the lock lacks.
pin() { local line; line=$(python3 -B "$ROOT/steps/finding.py" pin "$1" 2> /dev/null) || line=""; echo "${line#* }" | grep -v '^$' || true; }
# floating NAME: the lock's row for NAME floats (its ref is main or a branch prefix and *).
floating() { awk -v n="$1" '$1 == n && ($3 == "main" || $3 ~ /\*$/) { f = 1 } END { exit !f }' "$ROOT/versions.lock"; }
# ensure_deps: every command that reads a floating pin runs under ONE dependency snapshot. The run entry (scripts/live_daily.sh,
# scripts/run_daily.sh, loop.sh, CI) makes it and exports LOOP_DEPS; with none, this command resolves its own, once, into
# $LAB_DIR/deps.json. A floating row that cannot be resolved stops the command naming it; it never falls back to an old pin.
ensure_deps() {
  if [ "$DRY" = 1 ]; then return 0; fi  # a dry run resolves nothing: a floating row prints as its ref, a fixed one as its pin
  if [ -n "${LOOP_DEPS:-}" ]; then [ -f "$LOOP_DEPS" ] || die "LOOP_DEPS $LOOP_DEPS is not a file"; return 0; fi
  mkdir -p "$LAB_DIR" && python3 -B "$ROOT/scripts/resolve_deps.py" --out "$LAB_DIR/deps.json" > /dev/null \
    || die "cannot resolve the floating versions.lock rows (scripts/resolve_deps.py)"
  LOOP_DEPS="$LAB_DIR/deps.json"; export LOOP_DEPS
}
# check_stamp NAME BIN WANT: a floating row's binary must say which commit it was built from. The roll procedure writes
# BIN.commit (the full commit of the tree it built BIN from) next to each binary it stages; without it the binary cannot
# be tied to the resolved build, so a stale node would pass.
check_stamp() {
  local f="$2.commit" got
  [ -r "$f" ] || { fails+=("$1: $f is missing: the build of $2 names no commit, so it cannot be tied to the resolved ${3:0:12}"); return; }
  got=$(tr -d '[:space:]' < "$f")
  [ "$got" = "$3" ] || fails+=("$1: $2 was built from ${got:0:12}, the resolved build is ${3:0:12}")
}
is_sha() { [[ $1 =~ ^[0-9a-f]{40}$ ]]; }
# resolve_pin TREE PIN: the commit PIN names in TREE. A full SHA is itself; a tag is resolved
# to its commit, after fetching the tree's tags if the tag is not there yet.
resolve_pin() {
  local tree=$1 ref=$2
  if is_sha "$ref"; then echo "$ref"; return 0; fi
  git -C "$tree" rev-parse -q --verify "refs/tags/$ref^{commit}" 2> /dev/null && return 0
  GIT_TERMINAL_PROMPT=0 git -C "$tree" fetch -q --tags 2> /dev/null || true
  git -C "$tree" rev-parse -q --verify "refs/tags/$ref^{commit}" 2> /dev/null
}
# head_of TREE: its HEAD commit; fails for an unset path or a path that is not a git tree.
head_of() { [ -n "$1" ] && git -C "$1" rev-parse -q --verify 'HEAD^{commit}' 2> /dev/null; }
# in_messages TREE BASE TEXT: some commit message in BASE..HEAD of TREE contains TEXT (a squashed PR names its head there).
# The log is read in full before matching: piped into grep -q, git could still be writing when grep exits on the
# match, die of SIGPIPE, and pipefail would make a match a miss (#506).
in_messages() { local msgs; msgs=$(git -C "$1" log --format=%B "$2..HEAD" 2> /dev/null) && [[ $msgs == *"$3"* ]]; }
# record SECTION: merge one command's outcome (JSON on stdin) into $LAB_DIR/build.json.
record() { mkdir -p "$LAB_DIR" && python3 -B "$ROOT/lab/pack.py" record "$1" --lab-dir "$LAB_DIR"; }

cmd_check() {
  local mesh_pin cap_pin
  ensure_deps
  mesh_pin=$(pin mesh-llm) cap_pin=$(pin capsules)
  # The host tree is the main base plus each mesh-llm-pr-<N> pin: merged as is (the head is then an ancestor) or squashed into
  # one commit whose message carries the head ("lab: ... @ <head>", as the daily lab branch does).
  local -a mesh_pins=(mesh-llm)
  mapfile -t -O 1 mesh_pins < <(awk '$1 ~ /^mesh-llm-pr-[0-9]+$/ { print $1 }' "$ROOT/versions.lock")
  if [ "$DRY" = 1 ]; then
    need MESH_LLM_SRC; need MESH_LLM_BIN; need CAPSULES_SRC; need CAPSULES_BIN
    say git -C "$MESH_LLM_SRC" rev-parse HEAD
    say git -C "$MESH_LLM_SRC" merge-base --is-ancestor "$mesh_pin" HEAD
    for name in "${mesh_pins[@]:1}"; do say git -C "$MESH_LLM_SRC" merge-base --is-ancestor "$(pin "$name")" HEAD; done
    say git -C "$MESH_LLM_SRC" status --porcelain --untracked-files=no
    say git -C "$CAPSULES_SRC" rev-parse HEAD
    if ! is_sha "$cap_pin"; then
      say git -C "$CAPSULES_SRC" rev-parse -q --verify "refs/tags/$cap_pin^{commit}"
      echo "  (git fetch --tags first if the tag is not in the tree; HEAD must be that commit)"
    fi
    say git -C "$CAPSULES_SRC" status --porcelain --untracked-files=no
    say sha256sum "$MESH_LLM_BIN" "$CAPSULES_BIN"
    say "$MESH_LLM_BIN" --version
    echo "  > $LAB_DIR/build.json (written on every outcome; exit 1 when a check fails)"
    return 0
  fi

  # Every outcome is recorded: a check that cannot run is a failure with its reason, never an abort.
  local fails=() v mesh_head="" cap_head="" cap_commit="" mesh_sha="" cap_sha="" version="" c rc name p
  for v in MESH_LLM_SRC MESH_LLM_BIN CAPSULES_SRC CAPSULES_BIN; do
    [ -n "${!v:-}" ] || fails+=("$v is not set")
  done
  [ -n "$mesh_pin" ] || fails+=("versions.lock has no mesh-llm pin")
  [ -n "$cap_pin" ] || fails+=("versions.lock has no capsules pin")

  if mesh_head=$(head_of "${MESH_LLM_SRC:-}"); then
    for name in "${mesh_pins[@]}"; do
      p=$(pin "$name"); [ -n "$p" ] || continue
      if ! c=$(resolve_pin "$MESH_LLM_SRC" "$p"); then
        fails+=("the $name pin $p is not in the mesh-llm source"); continue
      fi
      rc=0; git -C "$MESH_LLM_SRC" merge-base --is-ancestor "$c" HEAD 2> /dev/null || rc=$?
      # A squashed PR: its head is in the message of a commit above the main base.
      # The head need not be in the tree (git exits 128 then): the squashed commit says which PR head it carries.
      if [ "$rc" != 0 ] && [ "$name" != mesh-llm ] && in_messages "$MESH_LLM_SRC" "$(pin mesh-llm)" "$c"; then rc=0; fi
      case $rc in
        0) ;;
        1) fails+=("mesh-llm source $mesh_head does not contain the $name pin $p") ;;
        *) fails+=("the $name pin $p is not in the mesh-llm source (git merge-base exited $rc)") ;;
      esac
    done
    if floating mesh-llm; then
      [ "$mesh_head" = "$mesh_pin" ] || fails+=("mesh-llm source is at $mesh_head, the newest lab build ($(python3 -B -c 'import json,sys; print(next((d["branch"] for d in json.load(open(sys.argv[1]))["dependencies"] if d["name"] == "mesh-llm"), "?"))' "$LOOP_DEPS")) is $mesh_pin")
      [ -z "${MESH_LLM_BIN:-}" ] || check_stamp mesh-llm "$MESH_LLM_BIN" "$mesh_pin"
    fi
    [ -z "$(git -C "$MESH_LLM_SRC" status --porcelain --untracked-files=no)" ] || fails+=("mesh-llm source has uncommitted changes")
  else
    mesh_head=""; [ -z "${MESH_LLM_SRC:-}" ] || fails+=("mesh-llm source $MESH_LLM_SRC is not a git tree")
  fi

  if cap_head=$(head_of "${CAPSULES_SRC:-}"); then
    if [ -z "$cap_pin" ]; then :
    elif ! cap_commit=$(resolve_pin "$CAPSULES_SRC" "$cap_pin"); then
      cap_commit=""; fails+=("the capsules pin $cap_pin is not a tag in the capsules source, even after git fetch --tags")
    elif [ "$cap_head" != "$cap_commit" ]; then
      fails+=("capsules source is at $cap_head, the capsules pin $cap_pin is $cap_commit")
    fi
    if floating capsules && [ -n "$cap_commit" ] && [ -n "${CAPSULES_BIN:-}" ]; then check_stamp capsules "$CAPSULES_BIN" "$cap_commit"; fi
    [ -z "$(git -C "$CAPSULES_SRC" status --porcelain --untracked-files=no)" ] || fails+=("capsules source has uncommitted changes")
  else
    cap_head=""; [ -z "${CAPSULES_SRC:-}" ] || fails+=("capsules source $CAPSULES_SRC is not a git tree")
  fi

  if [ -n "${MESH_LLM_BIN:-}" ]; then
    if [ -f "$MESH_LLM_BIN" ] && [ -r "$MESH_LLM_BIN" ]; then
      mesh_sha=$(sha256sum < "$MESH_LLM_BIN" | cut -d' ' -f1)
      rc=0; version=$("$MESH_LLM_BIN" --version 2>&1) || rc=$?
      version=${version%%$'\n'*}
      [ "$rc" = 0 ] || fails+=("$MESH_LLM_BIN --version exited $rc")
    else
      fails+=("MESH_LLM_BIN $MESH_LLM_BIN is not a readable file")
    fi
  fi
  if [ -n "${CAPSULES_BIN:-}" ]; then
    if [ -f "$CAPSULES_BIN" ] && [ -r "$CAPSULES_BIN" ]; then
      cap_sha=$(sha256sum < "$CAPSULES_BIN" | cut -d' ' -f1)
    else
      fails+=("CAPSULES_BIN $CAPSULES_BIN is not a readable file")
    fi
  fi

  # The payment plugin (pay-lightning) and the wallet plugin, when versions.lock pins them: their trees' commits and binaries.
  local -a contains=() pay=()
  for name in "${mesh_pins[@]}"; do contains+=("$name=$(pin "$name")"); done
  local pay_base lexe_pin
  local -a pay_pins=(pay-lightning)  # the base, then every PR merged on it (pay-lightning-pr-*)
  pay_base=$(pin pay-lightning) lexe_pin=$(pin lexe-wallet)
  mapfile -t -O 1 pay_pins < <(awk '$1 ~ /^pay-lightning-pr-/ { print $1 }' "$ROOT/versions.lock")
  if [ -n "$pay_base" ]; then
    local pay_head="" pay_sha="" lexe_sha=""
    if [ -z "${PAY_LIGHTNING_SRC:-}" ] || ! pay_head=$(head_of "$PAY_LIGHTNING_SRC"); then
      fails+=("PAY_LIGHTNING_SRC is not a git tree (versions.lock pins pay-lightning)")
    else
      for name in "${pay_pins[@]}"; do
        p=$(pin "$name"); [ -n "$p" ] || continue
        rc=0; git -C "$PAY_LIGHTNING_SRC" merge-base --is-ancestor "$p" HEAD 2> /dev/null || rc=$?
        # A PR merged onto the lab tree as one commit: its head is in the message of a commit above the base pin.
        if [ "$rc" != 0 ] && [ "$name" != pay-lightning ] && in_messages "$PAY_LIGHTNING_SRC" "$(pin pay-lightning)" "$p"; then rc=0; fi
        [ "$rc" = 0 ] || fails+=("pay-lightning source $pay_head does not contain the $name pin $p")
      done
      if floating pay-lightning && [ -n "${PAY_LIGHTNING_BIN:-}" ]; then
        # The lab tree is the resolved main plus the merged PRs: it contains it (above); the binary says what it was built from.
        c=$(git -C "$PAY_LIGHTNING_SRC" rev-parse -q --verify "$pay_base^{commit}" 2> /dev/null) || c=""
        [ -n "$c" ] || fails+=("pay-lightning source does not have the resolved main $pay_base")
        # The lab tree is the resolved main plus the unmerged PRs squashed on it, so the binary's stamp names the tree's HEAD it was built from.
        check_stamp pay-lightning "$PAY_LIGHTNING_BIN" "$pay_head"
      fi
      [ -z "$(git -C "$PAY_LIGHTNING_SRC" status --porcelain --untracked-files=no)" ] || fails+=("pay-lightning source has uncommitted changes")
    fi
    if [ -f "${PAY_LIGHTNING_BIN:-}" ]; then pay_sha=$(sha256sum < "$PAY_LIGHTNING_BIN" | cut -d' ' -f1); else fails+=("PAY_LIGHTNING_BIN is not a readable file"); fi
    if [ -f "${LEXE_PLUGIN:-}" ]; then lexe_sha=$(sha256sum < "$LEXE_PLUGIN" | cut -d' ' -f1); else fails+=("LEXE_PLUGIN is not a readable file"); fi
    pay=("$pay_head" "$pay_sha" "$lexe_sha" "$lexe_pin")
  fi

  python3 -B - "$mesh_head" "$cap_head" "$cap_pin" "$cap_commit" "$mesh_sha" "$cap_sha" "$version" "${#contains[@]}" "${#pay[@]}" \
    "${contains[@]}" "${pay[@]+"${pay[@]}"}" "${fails[@]+"${fails[@]}"}" << 'PY' | record check || die "cannot write $LAB_DIR/build.json"
import datetime as dt, json, sys
mesh_head, cap_head, cap_pin, cap_commit, mesh_sha, cap_sha, version, n_contains, n_pay, *rest = sys.argv[1:]
n_contains, n_pay = int(n_contains), int(n_pay)
contains = dict(kv.split("=", 1) for kv in rest[:n_contains])
pay, fails = rest[n_contains:n_contains + n_pay], rest[n_contains + n_pay:]
doc = {
    "failures": fails,
    "checked_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "mesh_llm": {"source_head": mesh_head or None, "contains": {k: v or None for k, v in contains.items()},
                 "binary_sha256": mesh_sha or None, "version": version or None},
    "capsules": {"source_head": cap_head or None, "pin": cap_pin or None, "pin_commit": cap_commit or None,
                 "binary_sha256": cap_sha or None},
    "relay": "off (--disable-iroh-relays) until Mesh-LLM/capsules-plugin#48 is closed",
}
if pay:
    doc["pay_lightning"] = {"source_head": pay[0] or None, "binary_sha256": pay[1] or None,
                            "wallet_plugin": {"pin": pay[3] or None, "binary_sha256": pay[2] or None}}
print(json.dumps(doc))
PY
  cat "$LAB_DIR/build.json"
  local all
  all=$(python3 -c 'import json,sys; print("\n".join(json.load(sys.stdin).get("failures", [])))' < "$LAB_DIR/build.json")
  if [ -n "$all" ]; then
    printf 'lab.sh: NOT the pinned build:\n%s\n' "$all" >&2
    exit 1
  fi
  echo "check: the build matches versions.lock"
}

# --- tools ------------------------------------------------------------------------------------
# Each setup runs, pass or fail; the failures (setup and exit code) go into build.json, which
# then reads ok:false until a later `tools` run installs every step's tools.
cmd_tools() {
  ensure_deps
  local s rc results=() failed=0
  # Every steps/*.setup.sh: each step's own (<NN>-<name>.setup.sh) and the shared ones steps call, ledger-check's.
  for s in "$ROOT"/steps/*.setup.sh; do
    [ -e "$s" ] || continue
    if [ "$DRY" = 1 ]; then say "$s"; continue; fi
    echo "== tools: $(basename "$s")"
    rc=0; "$s" || rc=$?
    [ "$rc" = 0 ] || { failed=$((failed + 1)); echo "lab.sh: tools: $(basename "$s") FAILED (exit $rc)" >&2; }
    results+=("$(basename "$s")" "$rc")
  done
  if [ "$DRY" = 1 ]; then echo "  > $LAB_DIR/build.json (each setup's exit code; a failed setup makes it ok:false)"; return 0; fi
  python3 -B - "${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}" "${results[@]+"${results[@]}"}" << 'PY' | record tools || die "cannot write $LAB_DIR/build.json"
import datetime as dt, json, os, sys
tools_dir, *args = sys.argv[1:]
setups = [{"name": n, "exit": int(rc)} for n, rc in zip(args[::2], args[1::2])]
print(json.dumps({
    "checked_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "loop_tools": tools_dir,
    "deps": os.environ.get("LOOP_DEPS"),
    "setups": setups,
    "failures": [f"tools: steps/{s['name']} exited {s['exit']}" for s in setups if s["exit"]],
}))
PY
  if [ "$failed" -gt 0 ]; then
    echo "lab.sh: tools: $failed of $((${#results[@]} / 2)) setups failed; build.json reads ok:false until they pass" >&2
    exit 1
  fi
  echo "tools: every step's setup passed"
}

# --- start / stop / status --------------------------------------------------------------------
# node_config NAME: the node's config.toml. A node named in LAB_PAYMENTS also gets the wallet section, so its
# host pays and is paid through the lexe-wallet plugin (step 06; the plugin and the wallet files are Ethan's setup,
# lab/bin/lab-wallet-setup.sh). It stays on every later start while the node is named; start refuses to write over
# a config that has a wallet section for a node LAB_PAYMENTS does not name, so a wallet is never dropped unnoticed.
node_config() {
  local name=$1
  # The grant lets mesh-llm ask the plugin's admission hook at backend_selected (capsules-plugin INSTALL.md,
  # "Admit or refuse peers"); without it the plugin is never asked and seals no admission_decision (step 04).
  # An explicit grant replaces what the plugin declares, so it names all of it (loop#677): the request_received phase, the two
  # request headers and metadata. Since mesh-llm 0.81 the client nonce reaches the plugin only as a granted header, and without
  # it the two halves of a deal are never tied (step 05). No body is granted.
  # deadline_ms 30000 is the host's maximum. The host takes the smaller of this grant and what the plugin declares (capsules
  # declares 30000 since Mesh-LLM/capsules-plugin#538, and declared 2000 before it, which cut a cold deposit payment off), and then
  # gives every hook of the phase the smallest of those. pay-lightning's hook, on the same phase, waits up to 28 s for the seller;
  # at the old grant of 250 it was cut off, and a buyer and seller stayed stuck until a restart (loop#565).
  # The installed copy (cap_install, mesh-llm plugins install): mesh-llm keeps a plugin's installed metadata, where its web UI asset root
  # comes from, only for an entry with no command or whose command is the installed executable (loop#652). The path stays explicit so the
  # plugin keeps its required startup.
  printf 'version = 1\n\n[[plugin]]\nname = "capsules"\nenabled = true\ncommand = "%s"\nargs = []\n' "$(cap_cmd "$name")"
  printf '\n[plugin.openai_exchange_grant]\nendpoints = ["chat_completions", "completions", "responses"]\n'
  printf 'phases = ["request_received", "backend_selected"]\nmetadata = true\n'
  printf 'headers = ["x-capsule-client-nonce", "x-mesh-twin-bracket"]\nadmission = true\ndeadline_ms = 30000\nmax_body_bytes = 1048576\n'
  printf 'max_queue_bytes = 4194304\nmax_in_flight = 32\nfailure_policy = "required"\n'
  # LAB-ONLY FAULT INJECTION (LAB_TWINS=1, twin B only): a per-model system prompt, so this node's answer
  # differs from twin A's under the same model hash and weights digest. Written to twin-fault.json by `twins`.
  if [ -n "$MODEL_REF" ] && serves_model "$name"; then
    printf '\n[[models]]\nmodel = "%s"\n' "$MODEL_REF"
    if [ "$TWINS" = 1 ] && [ "$name" = "$TWIN_B" ]; then
      if [ "$TWIN_DIFF" = injected ]; then
        printf '\n[models.request_defaults]\nsystem_prompt = "%s"\n' "$FAULT_PROMPT"
      elif [ -n "$TWIN_CACHE" ]; then
        printf 'cache_type_k = "%s"\ncache_type_v = "%s"\n' "$TWIN_CACHE" "$TWIN_CACHE"
      fi
    fi
  fi
  # Legacy host payments (the 11-11 lab: a mesh-llm build with the node's own payments feature). With LAB_PAY_PLUGIN=pay-lightning
  # the node has no [payments] stanza: pay-lightning and a wallet plugin are installed into its home before start
  # (lab/bin/lab-wallet-setup.sh) and bound by the host from their manifests; the wallet files stay where they were.
  if pays "$name" && [ -z "$PAY_PLUGIN" ]; then printf '\n[payments]\nwallet = "lexe-wallet"\n'; fi
}

# The label comes from the config this node was started with, not from whatever `twins` is run with. A restart keeps
# what `twins` added (bracket, roles, supply answer) while the fault is the same one: the Results it names stay in the
# ledgers, and a file without the bracket makes step 09 apply no fault to them (loop#259). On the driver, also for a remote twin B.
write_twin_fault() { # NODE
  local name=$1
  python3 -B - "$LAB_DIR/twin-fault.json" "$name" "$FAULT_PROMPT" << 'PY'
import json, sys
path, node, prompt = sys.argv[1:]
fault = {"injected_difference": {
    "node": node, "kind": "system_prompt", "value": prompt,
    "note": "lab-only fault injection in the node's config.toml [models.request_defaults]; "
            "the model hash and weights digest are unchanged"}}
try:
    old = json.load(open(path))
    if old["injected_difference"] == fault["injected_difference"]:
        fault = old
except (OSError, ValueError, KeyError, TypeError):
    pass
open(path, "w").write(json.dumps(fault, indent=2, sort_keys=True) + "\n")
PY
}

# What `start` recorded of a natural run, apart from twin-fault.json: the injected runs' record stays as it was.
write_twin_natural() { # NODE
  python3 -B - "$LAB_DIR/twin-natural.json" "$1" "$TWIN_CACHE" << 'PY'
import json, sys
path, node, cache = sys.argv[1:]
record = {"configured_difference": {"node": node, "cache_type": cache or None}}
open(path, "w").write(json.dumps(record, indent=2, sort_keys=True) + "\n")
PY
}

# The record of twin B's setup, as `start` leaves it: exactly one of the two says which mode it was started in.
record_twin_b() { # NODE
  if [ "$TWIN_DIFF" = natural ]; then write_twin_natural "$1"; return; fi
  rm -f "$LAB_DIR/twin-natural.json"
  write_twin_fault "$1"
}

# A natural run's serving nodes hold the model ref, no system prompt, and only twin B the KV cache type asked for: read from each
# node's config.toml, so an environment changed after `start` is caught.
natural_config_ok() { # NODE
  local config want=0 n
  config=$(home_of "$1")/config.toml
  [ -f "$config" ] || return 1
  ! grep -q 'system_prompt' "$config" || return 1
  grep -qxF "model = \"$MODEL_REF\"" "$config" || return 1
  [ "$1" != "$TWIN_B" ] || [ -z "$TWIN_CACHE" ] || want=2
  n=$(grep -c 'cache_type_[kv]' "$config" || true)
  [ "$n" = "$want" ] || return 1
  [ "$want" = 0 ] || [ "$(grep -c "^cache_type_[kv] = \"$TWIN_CACHE\"\$" "$config")" = 2 ]
}

# A saved launcher that names another witness than LAB_WITNESS_URL does: the node was started before the setting changed. A
# launcher from before loop#726 names none and passes, so the lab as it stands is not refused until its next start.
launcher_witness_ok() { # NODE
  local launcher=$LAB_DIR/run/$1.sh
  [ -r "$launcher" ] || return 1
  ! grep -q ' CAPSULES_CHECKPOINT_WITNESS_URLS=' "$launcher" \
    || grep -qF " CAPSULES_CHECKPOINT_WITNESS_URLS=$NODE_WITNESS " "$launcher"
}

write_launcher() { # NAME EXTRA_ARGS...: the script tmux runs for one node
  local name=$1; shift
  local home launcher
  home=$(home_of "$name") launcher=$LAB_DIR/run/$name.sh
  local -a envs=(HOME="$home" XDG_DATA_HOME="$home/.local/share"
    MESH_LLM_NODE_KEY_PATH="$home/.mesh-llm/key" MESH_LLM_RUNTIME_ROOT="$home/.mesh-llm/runtime"
    MESH_LLM_NATIVE_RUNTIME_CACHE_DIR="$home/.mesh-llm/runtime-cache"
    CAPSULES_HOST_CONSOLE_URL="$(console "$name")"
    CAPSULES_CHECKPOINT_WITNESS_URLS="$NODE_WITNESS" CAPSULES_CHECKPOINT_WITNESS_KEYS=)
  [ -n "${MESH_LLM_RUNTIME:-}" ] && envs+=(MESH_LLM_NATIVE_RUNTIME_BUNDLE_DIR="$MESH_LLM_RUNTIME")
  # The empty key list replaces an inherited one, which would override the key the plugin pins for the hosted witness
  # (capsules-plugin reads an empty variable as unset).
  # The plugin reads share_record_at_completion from this env var before its config
  # (capsules-plugin share_policy.rs), so a named node pushes whatever its config says.
  shares "$name" && envs+=(CAPSULES_SHARE_RECORD_AT_COMPLETION=counterparty)
  # The node advertises its commitment on the lab's relay, reads its Nostr mailbox there and answers it (capsules-plugin
  # v0.1.19, #293: advertise_evidence_requests on). The commitment names NOSTR_RELAY, which resolves nowhere; the map points
  # the plugin at the relay on this host (#295).
  nostr "$name" && envs+=(CAPSULES_ADVERTISE_EVIDENCE_REQUESTS=on CAPSULES_NOSTR_RELAYS="$NOSTR_RELAY"
    CAPSULES_NOSTR_RELAY_MAP="{\"$NOSTR_RELAY\":\"ws://127.0.0.1:$(relay_port)\"}")
  # The referee's re-answer goes to the plugin's OpenAI endpoint, 127.0.0.1:9337 unless told (referee/live.rs): the
  # requester's own API, never whatever else listens on that port.
  [ "$TWINS" = 1 ] && [ "$name" = "$REQUESTER" ] && envs+=(CAPSULES_ADJUDICATE_DIFFERING_TWINS=on
    CAPSULES_OPENAI_API_URL="http://127.0.0.1:$(api_port "$name")")
  # No --no-default-plugins: that flag came with mesh-llm#3008 (closed unmerged), and main installs no default plugins at serve.
  local -a args=(serve --config "$home/config.toml" --port "$(api_port "$name")" --console "$(console_port "$name")"
    --bind-port "$(bind_port "$name")" --headless --disable-iroh-relays --log-format json "$@")
  local body
  body=$(
    echo '#!/usr/bin/env bash'
    echo "# $name: started by lab/lab.sh. No relay, never --publish."
    printf 'echo $$ > %q\n' "$(pidfile "$name")"
    printf 'exec env -u CAPSULES_PEER_KEYS'
    printf ' %q' "${envs[@]}" "$MESH_LLM_BIN" "${args[@]}"
    printf ' < /dev/null >> %q 2>&1\n' "$(logfile "$name")"
  )
  local config
  config=$(node_config "$name")
  if [ "$DRY" = 0 ] && [ "$TWINS" = 1 ] && [ "$name" = "$TWIN_B" ]; then record_twin_b "$name"; fi
  if [ "$DRY" = 1 ]; then
    echo "  > $home/config.toml:"; sed 's/^/    /' <<< "$config"
    echo "  > $launcher:"; sed 's/^/    /' <<< "$body"
  else
    mkdir -p "$home" && chmod 700 "$home"
    printf '%s\n' "$config" > "$home/config.toml"
    printf '%s\n' "$body" > "$launcher" && chmod 700 "$launcher"
  fi
}

start_node() { # NAME EXTRA_ARGS...
  local name=$1
  if [ "$DRY" = 0 ] && alive "$name"; then
    # The roles live in each node's config and launcher, read at start: a node started before LAB_TWINS=1 has none.
    [ "$TWINS" = 1 ] && die "$name is running with its earlier setup: lab.sh stop, then start with LAB_TWINS=1"
    echo "$name already running (pid $(pid_of "$name"))"; return 0
  fi
  local p
  for p in "$(api_port "$name")" "$(console_port "$name")" "$(bind_port "$name")"; do
    [ "$DRY" = 1 ] || port_free "$p" || die "port $p is in use: pick another LAB_PORT_BASE"
  done
  cap_install "$name"
  write_launcher "$@"
  run rm -f "$(pidfile "$name")"
  mark_build "$name"  # before the launch: the mark's time is never later than the node's first decision
  launch_window "$name"
}
# launch_window NAME: run the node's saved launcher in its own tmux window (start_node's tail; `roll` starts the saved launchers too).
launch_window() { # NAME
  local name=$1
  # tmux runs the launcher through bash, never by its bare path, with bash's own stderr in the
  # node's log: a bare path dies before its first line where the file cannot be executed (a
  # noexec mount, a lost mode bit), and the window closes with an empty log and nothing said.
  local cmd
  cmd=$(printf 'bash %q >> %q 2>&1' "$LAB_DIR/run/$name.sh" "$(logfile "$name")")
  if [ "$DRY" = 1 ] || tmux has-session -t "=$SESSION" 2> /dev/null; then
    run tmux new-window -d -t "=$SESSION:" -n "$name" "$cmd"
  else
    run tmux new-session -d -s "$SESSION" -n "$name" "$cmd"
  fi
  STARTED+=("$name")
  still_up "$name" || die "$name exited at once"
  echo "started $name: api $(api_port "$name") console $(console_port "$name") quic $(bind_port "$name")"
}

# The plugin build a node runs and since when (evidence-network/loop#103): $LAB_DIR/run/<name>.build.json holds the
# plugin binary's sha256 and the time the node first started on it. A restart on the same binary keeps the time; a
# new binary resets it. Step 04 judges only the admission decisions sealed since then: the records name no build.
mark_build() { # NAME
  [ "$DRY" = 1 ] && { echo "  > $LAB_DIR/run/$1.build.json (the plugin binary's sha256 and since when it runs)"; return 0; }
  python3 -B "$ROOT/lab/pack.py" build-mark --file "$LAB_DIR/run/$1.build.json" --binary "$CAPSULES_BIN"
}

# A node that exits within a few seconds of its launch is reported then, with its log tail, not
# when a wait_for runs out; wait_for calls dead_node too, so a node that dies later stops the wait.
still_up() { # NAME
  [ "$DRY" = 1 ] && { echo "  (within ${UP_SECONDS}s: $1 is still running, or stop with its log tail)"; return 0; }
  local _
  for _ in $(seq "$UP_SECONDS"); do
    sleep 1
    [ -s "$(pidfile "$1")" ] && ! alive "$1" && break
  done
  alive "$1" && return 0
  report_dead "$1"; return 1
}
report_dead() { # NAME
  echo "lab.sh: $1 is not running; the last lines of $(logfile "$1"):" >&2
  tail -n 20 "$(logfile "$1")" 2> /dev/null | sed 's/^/  | /' >&2 || true
}
dead_node() { # prints the first started node that is not running
  local n
  for n in "${STARTED[@]}"; do alive "$n" || { echo "$n"; return 0; }; done
  return 1
}

# The model arguments of a node that serves a local model file; none with an HF ref (every serving node loads it from config.toml).
model_args=()
compute_model_args() {
  model_args=(--gguf "${LAB_MODEL:-<LAB_MODEL>}" --model "$MODEL_NAME")
  [ -z "$MODEL_REF" ] || model_args=()
}
# start_joined NAME: a node other than lab-1, started into lab-1's mesh by the invite token file.
start_joined() {
  local n=$1
  if [ -n "$MODEL_REF" ] && serves_model "$n"; then
    start_node "$n" --join-file "$(token_file)"
  elif [ "$TWINS" = 1 ] && [ "$n" = "$TWIN_B" ]; then
    start_node "$n" --join-file "$(token_file)"
  elif serves_model "$n"; then
    start_node "$n" ${model_args[@]+"${model_args[@]}"} --join-file "$(token_file)"
  else
    start_node "$n" --join-file "$(token_file)"
  fi
}
# Before any node starts: a config with a wallet LAB_PAYMENTS does not name would lose it (step 06).
no_dropped_wallet() {
  local n p
  for n in "${MINE[@]}"; do
    if ! pays "$n" && grep -q '^\[payments\]' "$(home_of "$n")/config.toml" 2> /dev/null; then
      die "$n's config.toml has a wallet ([payments]) but LAB_PAYMENTS does not name it: set LAB_PAYMENTS to keep it"
    fi
    if ! pays "$n" && [ -n "$PAY_PLUGIN" ] && [ -d "$(home_of "$n")/payments/wallets" ]; then
      die "$n has a wallet (payments/wallets) but LAB_PAYMENTS does not name it: set LAB_PAYMENTS to keep it"
    fi
    if pays "$n" && [ -n "$PAY_PLUGIN" ] && [ "$DRY" = 0 ]; then
      for p in pay-lightning lexe-wallet; do
        [ -x "$(home_of "$n")/.mesh-llm/plugins/installed/$p/$p" ] || die "$n has no installed $p plugin: run lab/bin/lab-wallet-setup.sh ${n#lab-} first"
      done
    fi
  done
}
# The second host: one node, as `start` would start it, into the mesh whose invite token put-token wrote. Waits are the driver's.
cmd_node_start() {
  local n=${1:-}
  [ "${#ONLY[@]}" -gt 0 ] && in_list "$n" "${ONLY[@]}" || die "node-start: $n is not one of this host's nodes (LAB_ONLY)"
  need MESH_LLM_BIN; need CAPSULES_BIN
  no_dropped_wallet
  [ -s "$(token_file)" ] || die "node-start: no invite token at $(token_file): the driver sends it first"
  [ "$TWINS" = 0 ] || [ -n "$MODEL_REF" ] || die "LAB_TWINS needs LAB_MODEL_REF"
  [ -n "$MODEL_REF" ] || need LAB_MODEL
  compute_model_args
  run mkdir -p "$LAB_DIR/run" "$LAB_DIR/logs"
  run chmod 700 "$LAB_DIR/run"
  start_joined "$n"
}
cmd_node_id() { node_id "${1:-}"; }
# What both hosts must agree on for the second host's nodes: roles, model, ports, fault, the payment plugin mode, and which of them share and pay. The
# driver sends its value with its sha256 of this script to `running` there, which refuses a mismatch (a stale tree or env file).
config_digest() {
  local n; local -a nodes=(${REMOTE[@]+"${REMOTE[@]}"} ${ONLY[@]+"${ONLY[@]}"})
  {
    printf 'twins=%s difference=%s cache=%s a=%s b=%s referee=%s requester=%s model=%s base=%s fault=%s paymentplugin=%s witness=%s\n' "$TWINS" "$TWIN_DIFF" "$TWIN_CACHE" "$TWIN_A" "$TWIN_B" "$REFEREE" "$REQUESTER" "$MODEL_REF" "$BASE" "$FAULT_PROMPT" "$PAY_PLUGIN" "$NODE_WITNESS"
    for n in "${nodes[@]}"; do
      printf '%s share=%s pays=%s\n' "$n" "$(shares "$n" && echo 1 || echo 0)" "$(pays "$n" && echo 1 || echo 0)"
    done
  } | sha256sum | cut -d' ' -f1
}
cmd_config_digest() { config_digest; }
# A tar of a node's ledger, self-peer-id, binding, sharing report and build mark on stdout: the shelf is copied with sqlite's online backup, since the node runs.
cmd_mirror() {
  local n=${1:-}; local d; d=$(data_of "$n")
  [ "${#ONLY[@]}" -gt 0 ] && in_list "$n" "${ONLY[@]}" || die "mirror: $n is not one of this host's nodes"
  python3 -B - "$d" "$LAB_DIR/run/$n.build.json" << 'PY'
import os, shutil, sqlite3, subprocess, sys, tempfile
d, mark = sys.argv[1:]
with tempfile.TemporaryDirectory() as t:
    led = os.path.join(d, "ledger")
    os.makedirs(os.path.join(t, "ledger"))
    if os.path.isdir(led):
        for f in sorted(os.listdir(led)):
            src, dst = os.path.join(led, f), os.path.join(t, "ledger", f)
            if f.startswith("shelf.db"):
                if f != "shelf.db":
                    continue  # -wal and -shm: the backup below folds them in
                s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
                try:
                    o = sqlite3.connect(dst)
                    s.backup(o)
                    o.close()
                finally:
                    s.close()
            elif os.path.isdir(src):
                shutil.copytree(src, dst)
            elif os.path.isfile(src):
                shutil.copyfile(src, dst)
    # What the steps read beside the ledger (binding: steps 05 and 12; sharing: step 05) and the build mark step 04 reads.
    for f in ("self-peer-id", "controller-binding.json", "sharing-effective.json"):
        if os.path.isfile(os.path.join(d, f)):
            shutil.copyfile(os.path.join(d, f), os.path.join(t, f))
    if os.path.isfile(mark):
        shutil.copyfile(mark, os.path.join(t, "build-mark.json"))
    sys.stdout.flush()
    sys.exit(subprocess.run(["tar", "-c", "-C", t, "-f", "-", "."], stdout=sys.stdout.fileno(),
                              env={**os.environ, "COPYFILE_DISABLE": "1"}).returncode)
PY
}

cmd_start() {
  need MESH_LLM_BIN; need CAPSULES_BIN
  ensure_tunnel || die "the remote nodes are not reachable"
  local n
  no_dropped_wallet
  if [ "$TWINS" = 1 ]; then
    # The referee compares only pairs whose halves carry a model identity hash; a local file never gets one.
    [ -n "$MODEL_REF" ] || [ "$DRY" = 1 ] || die "LAB_TWINS needs LAB_MODEL_REF (a Hugging Face ref): a local GGUF gets no identity hash and the referee answers not_comparable"
  fi
  [ -n "$MODEL_REF" ] || need LAB_MODEL
  # With an HF ref every serving node loads it the same way, from its own config.toml [[models]]; the CLI names no model.
  compute_model_args
  # Before any node starts, so a refusal leaves no half-started lab.
  for n in ${REMOTE[@]+"${REMOTE[@]}"}; do guard_moved "$n"; done
  [ "$DRY" = 1 ] || [ -f "$LAB_DIR/build.json" ] || die "run lab/lab.sh check first"
  run mkdir -p "$LAB_DIR/run" "$LAB_DIR/logs"
  run chmod 700 "$LAB_DIR/run"
  start_node lab-1 ${model_args[@]+"${model_args[@]}"}
  wait_for 600 "lab-1 has loaded the model" model_ready
  # An HF ref is listed by /v1/models under its public id (owner/repo:selector), not as the ref: take what lab-1 lists.
  if [ -n "$MODEL_REF" ] && [ -z "${LAB_MODEL_NAME:-}" ] && [ "$DRY" = 0 ]; then
    MODEL_NAME=$(curl -fsS "http://127.0.0.1:$(api_port lab-1)/v1/models" | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"][0]["id"])') \
      || die "lab-1 lists no model"
    echo "$MODEL_NAME" > "$LAB_DIR/run/model-name"
    echo "served model name: $MODEL_NAME"
  fi
  # The invite token goes from lab-1's status into a 0600 file: never a screen or an argument.
  if [ "$DRY" = 1 ]; then
    say curl -fsS "$(console lab-1)/api/status"; echo "  .token > $(token_file) (0600)"
  else
    (umask 077; curl -fsS "$(console lab-1)/api/status" | json_field token > "$(token_file).tmp")
    [ -s "$(token_file).tmp" ] || { rm -f "$(token_file).tmp"; die "lab-1 reported no invite token"; }
    mv "$(token_file).tmp" "$(token_file)"
  fi
  local n
  [ "${#REMOTE[@]}" = 0 ] || { if [ "$DRY" = 1 ]; then ensure_tunnel; say ssh -S "$(remote_sock)" "$REMOTE_SSH" put-token '<' "$(token_file)"; else RCMD_STDIN=1 rcmd put-token < "$(token_file)" || die "cannot send the invite token to $REMOTE_SSH"; fi; }
  for n in "${NODES[@]:1}"; do
    if is_remote "$n"; then
      rcmd node-start "$n" || die "$n did not start on $REMOTE_SSH"
      # The driver's record of a remote twin B, only once it started: a refused start leaves the running lab's record alone.
      if [ "$TWINS" = 1 ] && [ "$n" = "$TWIN_B" ] && [ "$DRY" = 0 ]; then record_twin_b "$n"; fi
    else
      start_joined "$n"
    fi
    # routes_model passes through lab-1; a node that serves the model itself must have loaded it (twin B from config alone).
    if serves_model "$n"; then wait_for 600 "$n has loaded the model itself" node_ready "$n"; fi
    wait_for 300 "$n can route to lab-1's model" routes_model "$n"
  done
  for n in "${NODES[@]}"; do
    if [ "$DRY" = 1 ]; then say curl -fsS "$(console "$n")/api/status"; echo "  publication_state must be private"; continue; fi
    local state
    state=$(curl -fsS "$(console "$n")/api/status" | json_field publication_state)
    if [ "$state" != private ]; then
      echo "lab.sh: $n reports publication_state=${state:-absent}, not private; stopping every node" >&2
      cmd_stop; exit 4
    fi
  done
  for n in "${NODES[@]}"; do wait_for 120 "$n's plugin knows its node id" knows_own_id "$n"; done
  # A push is accepted only from a peer whose key this node's plugin holds (peer_keys::accepted_via); the plugin reads the keys
  # from its host's /api/plugin-keys, so wait until every host lists all the others, then give the plugins time to read them.
  # A push sent earlier is refused signature_unverified and never retried.
  for n in "${NODES[@]}"; do wait_for 300 "$n's host announces the other nodes' plugin keys" keys_announced "$n"; done
  if [ "$DRY" = 1 ]; then echo "  (then ${KEY_SETTLE}s for the plugins to read them: LAB_KEY_SETTLE)"; else sleep "$KEY_SETTLE"; fi
  # The name every host forwards under is the one the peers advertise (no @revision), not lab-1's own /v1/models id: the
  # requester rewrites `model` to it before forwarding, so a request body naming anything else seals another request digest.
  if [ -n "$MODEL_REF" ] && [ -z "${LAB_MODEL_NAME:-}" ] && [ "$DRY" = 0 ]; then
    local asker=lab-2   # exchange asks from lab-2 and lab-3; with LAB_TWINS the requester asks, and it serves nothing
    [ "$TWINS" = 1 ] && asker=$REQUESTER
    wait_for 120 "$asker's peers advertise a served model" advertised_name "$asker"
    MODEL_NAME=$(advertised_name "$asker") || die "$asker's peers advertise no served model"
    echo "$MODEL_NAME" > "$LAB_DIR/run/model-name"
    echo "advertised model name: $MODEL_NAME"
  fi
  apply_pay_policy
  refresh_mirror
  cmd_status
}

# pay-lightning keeps the buyer policy in memory and its payment.json (free_only at first start), so every start sets it again
# through each paying node's console: LAB_PAY_POLICY="lab-1=20000 lab-2=9000 lab-3=20000" (daily budget in msat, the 11-11
# lab's values by default). A node that is not named keeps free_only and pays nothing.
apply_pay_policy() {
  [ "$PAY_PLUGIN" = pay-lightning ] || return 0
  local spec n b
  for spec in ${LAB_PAY_POLICY:-lab-1=20000 lab-2=9000 lab-3=20000}; do
    n=${spec%%=*} b=${spec#*=}
    [[ $b =~ ^[1-9][0-9]*$ ]] || die "LAB_PAY_POLICY: $spec is not <node>=<daily budget msat>"
    pays "$n" || continue
    if [ "$DRY" = 1 ]; then say curl -fsS -X POST "$(console "$n")/api/plugins/pay-lightning/tools/control" -d "{\"command\":\"policy\",\"value\":{\"mode\":\"automatic\",\"daily_budget_msat\":$b}}"; continue; fi
    curl -fsS --max-time 60 -X POST -H 'Content-Type: application/json' "$(console "$n")/api/plugins/pay-lightning/tools/control" \
      -d "{\"command\":\"policy\",\"value\":{\"mode\":\"automatic\",\"daily_budget_msat\":$b}}" > /dev/null \
      || die "cannot set $n's buyer policy through its pay-lightning plugin"
    echo "$n: buyer policy automatic, daily budget $b msat"
  done
}

# The second host's copy of this tree, replaced by the driver's own (what `running` compares). The tar is of the working tree
# the driver runs from, so the sha256 `running` compares is of the very bytes sent; the second host checks and swaps it in.
cmd_put_src() {
  [ "${#REMOTE[@]}" -gt 0 ] || { echo "put-src: no second host (LAB_REMOTE_NODES is empty), nothing to send"; return 0; }
  if [ "$DRY" = 1 ]; then say tar -C "$ROOT" -cf - lab scripts versions.lock '|' ssh -S "$(remote_sock)" "$REMOTE_SSH" put-src; return 0; fi
  # COPYFILE_DISABLE: no AppleDouble members from macOS tar; the second host refuses anything but plain files and directories.
  COPYFILE_DISABLE=1 tar -C "$ROOT" --exclude __pycache__ --exclude '*.pyc' -cf - lab scripts versions.lock \
    | RCMD_STDIN=1 rcmd put-src || die "cannot put this tree on $REMOTE_SSH (is its loop-lab-remote current? it needs the put-src verb)"
}

# put-staged STAGED_DIR: the staged build, tarred whole, to the second host's loop-lab-remote, which checks the marker before it swaps it in.
cmd_put_staged() {
  local D=${1:-}
  [ "${#REMOTE[@]}" -gt 0 ] || { echo "put-staged: no second host (LAB_REMOTE_NODES is empty), nothing to send"; return 0; }
  D=${D%/}
  [[ $D =~ ^/[A-Za-z0-9._/-]+$ ]] || die "put-staged: the staged dir must be an absolute path of [A-Za-z0-9._/-]"
  if [ "$DRY" = 1 ]; then say tar -C "$D" -cf - . '|' ssh -S "$(remote_sock)" "$REMOTE_SSH" put-staged "$D" "<marker sha256>"; return 0; fi
  [ -f "$D/.asg-lab-rebuild" ] && [ "$(stage_marker "$D")" = "$(cat "$D/.asg-lab-rebuild")" ] || die "put-staged: $D is missing or does not match its marker (lab.sh stage)"
  COPYFILE_DISABLE=1 tar -C "$D" -cf - . | RCMD_STDIN=1 rcmd put-staged "$D" "$(sha256sum < "$D/.asg-lab-rebuild" | cut -d' ' -f1)" \
    || die "put-staged: cannot put $D on $REMOTE_SSH (is its loop-lab-remote current, with LAB_STAGE_DIR set?)"
}

cmd_stop() {
  local n p
  # Always lab-1..4: a lab started with LAB_TWINS=1 is stopped by a plain `stop` too. This host's own only.
  local NODES=() all
  for all in lab-1 lab-2 lab-3 lab-4; do
    if [ "${#ONLY[@]}" -gt 0 ]; then in_list "$all" "${ONLY[@]}" || continue
    else ! in_list "$all" "${REMOTE[@]+"${REMOTE[@]}"}" || continue; fi
    NODES+=("$all")
  done
  for n in "${NODES[@]}"; do
    if [ "$DRY" = 1 ]; then say kill -TERM "<pid in $(pidfile "$n")>"; continue; fi
    p=$(pid_of "$n") || continue
    kill -TERM "$p" 2> /dev/null || true
  done
  [ "${#ONLY[@]}" = 0 ] && [ "$DRY" = 1 ] && { say kill -TERM "<pid in $(pidfile witness)>"; say kill -TERM "<pid in $(pidfile relay)>"; }
  [ "$DRY" = 1 ] && [ "${#REMOTE[@]}" -gt 0 ] && rcmd stop
  [ "$DRY" = 1 ] && { echo "  (wait up to 30s for the shutdown checkpoints, then kill -KILL what is left)"; return 0; }
  local _ any
  for _ in $(seq 60); do
    any=0
    for n in "${NODES[@]}"; do alive "$n" && any=1; done
    [ "$any" = 0 ] && break
    sleep 0.5
  done
  for n in "${NODES[@]}"; do
    if alive "$n"; then kill -KILL "$(pid_of "$n")" 2> /dev/null || true; fi
    rm -f "$(pidfile "$n")"
  done
  [ "${#ONLY[@]}" -gt 0 ] || { p=$(pid_of witness) && kill -TERM "$p" 2> /dev/null || true; rm -f "$(pidfile witness)"; }
  [ "${#ONLY[@]}" -gt 0 ] || { p=$(pid_of relay) && kill -TERM "$p" 2> /dev/null || true; rm -f "$(pidfile relay)"; }
  tmux kill-session -t "=$SESSION" 2> /dev/null || true
  # The second host's nodes last: a failure there leaves this host stopped and is said loudly.
  local rrc=0
  if [ "${#REMOTE[@]}" -gt 0 ]; then rcmd stop || rrc=$?; close_tunnel; fi
  echo "stopped ${NODES[*]}${ONLY[*]:+ (on this host)}, the witness and the relay"
  [ "$rrc" = 0 ] || die "could not stop ${REMOTE[*]} on $REMOTE_SSH (exit $rrc): stop them there before starting anything"
}

cmd_running() {
  local n p c c_sha fails=() mesh_sha cap_sha found
  need MESH_LLM_BIN; need CAPSULES_BIN
  if [ "$DRY" = 1 ]; then
    say sha256sum "$MESH_LLM_BIN" "$CAPSULES_BIN"
    for n in "${MINE[@]}"; do echo "  ($n: pid $(pidfile "$n") alive, /proc/<pid>/exe and a plugin child's exe compared by sha256)"; done
    [ "${#REMOTE[@]}" = 0 ] || rcmd running '<mesh-llm sha256>' '<capsules sha256>' '<lab.sh sha256>' '<config digest>'
    echo "  (if $LAB_DIR/run/witness.sh exists: pid $(pidfile witness) alive and port $(witness_port) listening)"
    return 0
  fi
  mesh_sha=$(sha256sum < "$MESH_LLM_BIN" | cut -d' ' -f1) || die "cannot read MESH_LLM_BIN"
  cap_sha=$(sha256sum < "$CAPSULES_BIN" | cut -d' ' -f1) || die "cannot read CAPSULES_BIN"
  # On the second host the driver's checked binaries are the reference: its nodes must run exactly those bytes.
  mesh_sha=${LAB_EXPECT_MESH_SHA256:-$mesh_sha}; cap_sha=${LAB_EXPECT_CAPSULES_SHA256:-$cap_sha}
  # A paying node also loads pay-lightning and a wallet plugin: those processes must run the checked bytes too (`check`
  # records the staged binaries; the installed copy comes from a separate archive, so only the running process says which).
  local pay_sha="" lexe_sha=""
  if [ "$PAY_PLUGIN" = pay-lightning ] && [ "${#PAYS[@]}" -gt 0 ]; then
    pay_sha=${LAB_EXPECT_PAY_SHA256:-}; lexe_sha=${LAB_EXPECT_LEXE_SHA256:-}
    if [ -z "$pay_sha" ]; then need PAY_LIGHTNING_BIN; pay_sha=$(sha256sum < "$PAY_LIGHTNING_BIN" | cut -d' ' -f1) || die "cannot read PAY_LIGHTNING_BIN"; fi
    if [ -z "$lexe_sha" ]; then need LEXE_PLUGIN; lexe_sha=$(sha256sum < "$LEXE_PLUGIN" | cut -d' ' -f1) || die "cannot read LEXE_PLUGIN"; fi
  fi
  # On the second host, its copy of this script and its environment must be the driver's.
  if [ -n "${LAB_EXPECT_LAB_SH_SHA256:-}" ]; then
    [ "$(sha256sum < "${BASH_SOURCE[0]}" | cut -d' ' -f1)" = "$LAB_EXPECT_LAB_SH_SHA256" ] || fails+=("lab/lab.sh here is not the driver's: copy lab/ from the driver's commit")
    [ "$(config_digest)" = "${LAB_EXPECT_CONFIG_DIGEST:-}" ] || fails+=("this host's roles, model, share or payments settings differ from the driver's (config digest)")
  fi
  for n in "${MINE[@]}"; do
    if ! alive "$n"; then fails+=("$n is down"); continue; fi
    if [ "$TWIN_DIFF" = natural ] && serves_model "$n" && ! natural_config_ok "$n"; then
      fails+=("$n's config.toml is not a natural run's (system prompt or KV cache type): stop and start the lab")
    fi
    if [ "$TWINS" = 1 ] && [ "$TWIN_DIFF" = injected ] && [ "$n" = "$TWIN_B" ] && ! grep -q '^system_prompt' "$(home_of "$n")/config.toml" 2> /dev/null; then
      fails+=("$n's config.toml holds no injected system prompt: stop and start the lab")
    fi
    launcher_witness_ok "$n" || fails+=("$n's launcher is unreadable or names another witness than LAB_WITNESS_URL does: stop and start the lab")
    p=$(pid_of "$n")
    [ "$(sha256sum < "/proc/$p/exe" 2> /dev/null | cut -d' ' -f1)" = "$mesh_sha" ] \
      || { fails+=("$n (pid $p) does not run MESH_LLM_BIN"); continue; }
    found=0
    for c in $(pgrep -P "$p"); do
      [ "$(sha256sum < "/proc/$c/exe" 2> /dev/null | cut -d' ' -f1)" = "$cap_sha" ] && found=1
    done
    [ "$found" = 1 ] || fails+=("$n (pid $p) runs no CAPSULES_BIN plugin process")
    if [ -n "$pay_sha" ] && [[ " ${PAYS[*]} " == *" $n "* ]]; then
      local have_pay=0 have_lexe=0
      for c in $(pgrep -P "$p"); do
        c_sha=$(sha256sum < "/proc/$c/exe" 2> /dev/null | cut -d' ' -f1)
        [ "$c_sha" = "$pay_sha" ] && have_pay=1
        [ "$c_sha" = "$lexe_sha" ] && have_lexe=1
      done
      [ "$have_pay" = 1 ] || fails+=("$n (pid $p) runs no PAY_LIGHTNING_BIN plugin process")
      [ "$have_lexe" = 1 ] || fails+=("$n (pid $p) runs no LEXE_PLUGIN wallet process")
    fi
  done
  # The witness is no node, so `start` and a node restart never bring it back; a lab that had one must say when it is gone.
  # A pid file outlives a crash or a reboot and its pid can be reused, so the port it serves is checked too.
  if [ "${#ONLY[@]}" = 0 ] && [ -e "$LAB_DIR/run/witness.sh" ] && { ! alive witness || port_free "$(witness_port)"; }; then
    fails+=("the test witness is down (no live process in $(pidfile witness) serving port $(witness_port)): run lab/lab.sh witness")
  fi
  # The second host's nodes, against the bytes checked here.
  if [ "${#REMOTE[@]}" -gt 0 ]; then
    rcmd running "$mesh_sha" "$cap_sha" "$(sha256sum < "${BASH_SOURCE[0]}" | cut -d' ' -f1)" "$(config_digest)" ${pay_sha:+"$pay_sha" "$lexe_sha"} > /dev/null || fails+=("${REMOTE[*]} on $REMOTE_SSH: not all running the checked build (run: ssh ... running)")
  fi
  if [ "${#fails[@]}" -gt 0 ]; then
    printf 'lab.sh: running: %s\n' "${fails[@]}" >&2
    return 1
  fi
  echo "running: ${NODES[*]} on mesh-llm ${mesh_sha:0:12} and capsules ${cap_sha:0:12}"
}

cmd_status() {
  local n
  for n in "${NODES[@]}"; do
    if [ "$DRY" = 1 ]; then
      say curl -fsS "$(console "$n")/api/plugin-keys"; continue
    fi
    if is_remote "$n"; then
      if curl -fsS --max-time 10 "$(console "$n")/api/status" > /dev/null 2>&1; then
        echo "$n: up on $REMOTE_SSH api $(api_port "$n") console $(console_port "$n") quic $(bind_port "$n")"
        echo "  node_id: $(node_id "$n" 2> /dev/null || echo '<not learned yet>')"
        echo "  plugin keys: $(curl -fsS "$(console "$n")/api/plugin-keys" 2> /dev/null | head -c 600 || echo '<no answer>')"
      else
        echo "$n: down (no answer on $(console "$n") through the ssh session to $REMOTE_SSH)"
      fi
    elif alive "$n"; then
      echo "$n: up pid $(pid_of "$n") api $(api_port "$n") console $(console_port "$n") quic $(bind_port "$n")"
      echo "  node_id: $(node_id "$n" 2> /dev/null || echo '<not learned yet>')"
      echo "  plugin keys: $(curl -fsS "$(console "$n")/api/plugin-keys" 2> /dev/null | head -c 600 || echo '<no answer>')"
    else
      echo "$n: down"
    fi
  done
}

# --- exchange ---------------------------------------------------------------------------------
cmd_exchange() {
  local n target body
  target=$(node_id lab-1)
  body=$(printf '{"model":"%s","messages":[{"role":"user","content":"Reply with the word lab and nothing else."}],"max_tokens":8,"temperature":0}' "$MODEL_NAME")
  run mkdir -p "$LAB_DIR/exchange"
  # Each node asks even when another's request failed (lab-2's paid one refused, say), and the command fails at the end.
  local failed=()
  for n in lab-2 lab-3; do
    if ! run curl -fsS --max-time 120 -o "$LAB_DIR/exchange/$n.json" -D "$LAB_DIR/exchange/$n.headers.txt" \
      -H 'content-type: application/json' -H "x-mesh-target: $target" -d "$body" \
      "http://127.0.0.1:$(api_port "$n")/v1/chat/completions"; then
      failed+=("$n")
      continue
    fi
    [ "$DRY" = 1 ] || echo "$n -> lab-1: served by $(tr -d '\r' < "$LAB_DIR/exchange/$n.headers.txt" | awk -F': ' 'tolower($1) == "x-mesh-served-by" { print $2 }')"
  done
  [ "${#failed[@]}" = 0 ] || die "exchange: the request from ${failed[*]} to lab-1 failed"
}

# --- join -------------------------------------------------------------------------------------
cmd_join() {
  local n key ctl
  for n in "${NODES[@]}"; do
    key=$(data_of "$n")/keys/node-key.pem
    ctl=$LAB_DIR/controllers/$n/controller-key.pem
    [ "$DRY" = 1 ] || [ -f "$key" ] || die "$n has no plugin key at $key yet: is it started?"
    # join.sh creates a book profile and fails on a node that has joined before: skip a node whose join output is already
    # here (LAB_REJOIN=1 joins it again, after its join directory is removed).
    if [ "$DRY" = 0 ] && [ -n "$(ls -A "$LAB_DIR/join/$n" 2> /dev/null)" ] && [ "${LAB_REJOIN:-0}" != 1 ]; then
      echo "join: $n already joined ($LAB_DIR/join/$n); skipped"; continue
    fi
    run mkdir -p "$LAB_DIR/controllers/$n"
    run chmod 700 "$LAB_DIR/controllers" "$LAB_DIR/controllers/$n"
    if [ "$DRY" = 1 ] || [ ! -f "$ctl" ]; then
      run openssl genpkey -algorithm ed25519 -out "$ctl"
      run chmod 600 "$ctl"
    fi
    run "$ROOT/join.sh" --name "$n" --node-key "$key" --controller-key "$ctl" \
      --out "$LAB_DIR/join/$n" --home "$(home_of "$n")/join-book"
    # join.sh copied the plugin key's seed into its book profile; the join is done with it, and
    # the plugin's data dir keeps the only copy of the node key.
    run rm -f "$(home_of "$n")/join-book/node.seed"
  done
}

# Bind each node to its operator's test Nostr key through the plugin's own join ceremony
# (capsules-plugin#121), so doctor reports the binding and the commitment names its digest. The keys are lab
# test keys under $LAB_DIR/controllers/<node>/, never committed; the signed event goes only to the node's
# own console. Run it after `join`, with the nodes running.
cmd_bind() {
  local n flag=()
  [ "${LAB_REBIND:-0}" = 1 ] && flag=(--rebind)
  for n in "${NODES[@]}"; do
    # The reporter stays unbound: the binding is optional (Steven's step 12 ruling), so one live run of
    # step 12 shows both of its states.
    [ "$n" = "$REPORTER" ] && continue
    run mkdir -p "$LAB_DIR/controllers/$n"
    run chmod 700 "$LAB_DIR/controllers" "$LAB_DIR/controllers/$n"
    run python3 -B "$ROOT/lab/bind.py" --console "$(console "$n")" --key "$LAB_DIR/controllers/$n/nostr.key" \
      "${flag[@]+"${flag[@]}"}"
  done
}

# --- witness ----------------------------------------------------------------------------------
# The lab's test witness signs with its own key, held only under $LAB_DIR/witness and read only by
# its own process (lab/witness.py, which signs with step 02's driver); never a node's key, never in
# this tree. Its listing in lab/witness/witnesses.json only grows: a new key is a new entry with its
# not_before, and old entries stay so old receipts still verify.
witness_port() { echo $((BASE + 30)); }
relay_port() { echo $((BASE + 40)); }
witness_driver() { echo "${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/02-book/bin/loop-step02-book"; }
capsulectl_bin() { echo "${CAPSULECTL:-${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/bin/capsulectl}"; }

cmd_witness() {
  local dir=$LAB_DIR/witness n pub launcher=$LAB_DIR/run/witness.sh
  local key=$dir/witness-key.pem cert=$dir/tls-cert.pem tls=$dir/tls-key.pem
  [ "$DRY" = 1 ] || [ -x "$(witness_driver)" ] || die "no $(witness_driver): run lab/lab.sh tools first"
  run mkdir -p "$dir" "$LAB_DIR/run" "$LAB_DIR/logs"
  run chmod 700 "$dir" "$LAB_DIR/run"
  if [ "$DRY" = 1 ] || [ ! -f "$key" ]; then
    run openssl genpkey -algorithm ed25519 -out "$key"
    run chmod 600 "$key"
  fi
  if [ "$DRY" = 1 ] || [ ! -f "$cert" ]; then
    run openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -keyout "$tls" -out "$cert" \
      -days 365 -subj /CN=lab-test-witness -addext subjectAltName=IP:127.0.0.1
    run chmod 600 "$tls"
  fi
  if [ "$DRY" = 1 ]; then
    say python3 -B "$ROOT/lab/witness.py" list --key "$key" --listing "$ROOT/lab/witness/witnesses.json" --lab-dir "$LAB_DIR"
    pub='<witness key id>'
  else
    pub=$(python3 -B "$ROOT/lab/witness.py" list --key "$key" --listing "$ROOT/lab/witness/witnesses.json" \
      --lab-dir "$LAB_DIR") || die "the witness key was not listed"
  fi
  for n in "${NODES[@]}"; do
    [ "$DRY" = 1 ] || [ -d "$(home_of "$n")/join-book/config" ] || die "$n has no join book yet: run lab/lab.sh join first"
    run env XDG_CONFIG_HOME="$(home_of "$n")/join-book/config" "$(capsulectl_bin)" profile update --profile "$n" \
      --checkpoint-endpoint "https://127.0.0.1:$(witness_port)" --checkpoint-public-key "$pub"
  done
  # A live pid that serves no port (a reused pid, a wedged process) is not a running witness: start a new one, whose
  # launcher overwrites the pid file, and signal nothing.
  if [ "$DRY" = 0 ] && alive witness && ! port_free "$(witness_port)"; then
    echo "witness already running (pid $(pid_of witness))"; return 0
  fi
  [ "$DRY" = 1 ] || port_free "$(witness_port)" || die "port $(witness_port) is in use: pick another LAB_PORT_BASE"
  local body
  body=$(
    echo '#!/usr/bin/env bash'
    echo "# the lab test witness: started by lab/lab.sh witness."
    printf 'echo $$ > %q\n' "$(pidfile witness)"
    printf 'exec python3 -B %q serve --key %q --cert %q --tls-key %q --port %q --driver %q' "$ROOT/lab/witness.py" \
      "$key" "$cert" "$tls" "$(witness_port)" "$(witness_driver)"
    printf ' < /dev/null >> %q 2>&1\n' "$(logfile witness)"
  )
  if [ "$DRY" = 1 ]; then
    echo "  > $launcher:"; sed 's/^/    /' <<< "$body"
  else
    printf '%s\n' "$body" > "$launcher" && chmod 700 "$launcher"
  fi
  local cmd
  cmd=$(printf 'bash %q >> %q 2>&1' "$launcher" "$(logfile witness)")
  if [ "$DRY" = 1 ] || tmux has-session -t "=$SESSION" 2> /dev/null; then
    run tmux new-window -d -t "=$SESSION:" -n witness "$cmd"
  else
    run tmux new-session -d -s "$SESSION" -n witness "$cmd"
  fi
  still_up witness || die "the witness exited at once"
  echo "started the lab test witness $pub on port $(witness_port); commit lab/witness/witnesses.json"
}

# The lab's standing NIP-01 relay (lab/relay.py): the one both ecosystems of a live cross run reach (loop#442).
cmd_relay() {
  local dir=$LAB_DIR/relay launcher=$LAB_DIR/run/relay.sh py="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/goose/venv/bin/python"
  [ "$DRY" = 1 ] || [ -x "$py" ] || die "no $py (websockets): run lab/goose.sh tools first"
  if [ "$DRY" = 0 ] && alive relay && ! port_free "$(relay_port)"; then
    echo "relay already running (pid $(pid_of relay))"; return 0
  fi
  [ "$DRY" = 1 ] || port_free "$(relay_port)" || die "port $(relay_port) is in use: pick another LAB_PORT_BASE"
  run mkdir -p "$dir" "$LAB_DIR/run" "$LAB_DIR/logs"
  run chmod 700 "$dir" "$LAB_DIR/run"
  local body
  body=$(
    echo '#!/usr/bin/env bash'
    echo "# the lab's standing Nostr relay: started by lab/lab.sh relay. 127.0.0.1 only."
    printf 'echo $$ > %q\n' "$(pidfile relay)"
    printf 'exec %q -B %q serve --port %q --log %q' "$py" "$ROOT/lab/relay.py" "$(relay_port)" "$dir/events.jsonl"
    printf ' < /dev/null >> %q 2>&1\n' "$(logfile relay)"
  )
  if [ "$DRY" = 1 ]; then
    echo "  > $launcher:"; sed 's/^/    /' <<< "$body"
  else
    printf '%s\n' "$body" > "$launcher" && chmod 700 "$launcher"
  fi
  local cmd
  cmd=$(printf 'bash %q >> %q 2>&1' "$launcher" "$(logfile relay)")
  if [ "$DRY" = 1 ] || tmux has-session -t "=$SESSION" 2> /dev/null; then
    run tmux new-window -d -t "=$SESSION:" -n relay "$cmd"
  else
    run tmux new-session -d -s "$SESSION" -n relay "$cmd"
  fi
  still_up relay || die "the relay exited at once"
  echo "started the lab relay on 127.0.0.1:$(relay_port), events in $dir/events.jsonl"
}

# The live judge key (evidence-network/loop#189, Steven's GO Buzz 23c5f8fd): on the lab host, never any node's key,
# and disclosed as held by the same operator account that runs the nodes (Sherlock2's ruling under Steven's delegation, Buzz 8a67299d). Step 10
# reads it from LOOP_JUDGE_KEY (default $LAB_DIR/judge/judge.pem); only its public key enters this tree.
cmd_judge_key() {
  local dir=$LAB_DIR/judge key=$LAB_DIR/judge/judge.pem pub=$ROOT/population/live/step10/keys/judge.pub.pem new
  run mkdir -p "$dir"
  run chmod 700 "$dir"
  if [ -f "$key" ]; then
    echo "judge-key: keeping the key already at $key"
  else
    run bash -c 'umask 077 && openssl genpkey -algorithm ed25519 -out "$1"' _ "$key"
  fi
  run chmod 600 "$key"
  if [ "$DRY" = 1 ]; then echo "  > $pub (the public half of $key; refused if it is a node's key)"; return 0; fi
  new=$(openssl pkey -in "$key" -pubout) || die "cannot read the public half of $key"
  # The same "no node's key" check step 10 makes before it seals.
  python3 -B - "$ROOT" "$new" << 'PY' || die "the judge key was refused"
import importlib.machinery, importlib.util, json, sys
from pathlib import Path
root, pem = Path(sys.argv[1]), sys.argv[2]
loader = importlib.machinery.SourceFileLoader("judge10", str(root / "steps" / "10-judge"))
judge10 = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(judge10)
kid = judge10.cc.key_id_of(judge10.cc.spki_from_pem(pem))
pop = json.loads((root / "population" / "live" / "population.json").read_text())
problems = judge10.node_key_problems(pop, kid, root / "nodes")
if problems:
    sys.exit("lab.sh: " + "; ".join(problems))
print(f"judge key {kid}")
PY
  if [ -f "$pub" ]; then
    [ "$(cat "$pub")" = "$new" ] || die "$pub is another key's: a new judge key is a new decision (evidence-network/loop#189)"
  else
    mkdir -p "$(dirname "$pub")" && printf '%s\n' "$new" > "$pub"
  fi
  echo "judge-key: $key stays on this host; commit population/live/step10/keys/judge.pub.pem"
}

# --- entries / loop / pack --------------------------------------------------------------------
cmd_entries() {
  need LAB_OPERATOR
  # The reporter is a committed live node; lab-4 is twins-only and not in population/live.
  [ "$REPORTER" != lab-4 ] || die "LAB_REPORTER cannot be lab-4: it is a twins-only node, not in population/live"
  local dry=(); [ "$DRY" = 1 ] && dry=(--dry-run)
  python3 -B "$ROOT/lab/pack.py" entries --lab-dir "$LAB_DIR" --operator "$LAB_OPERATOR" \
    --reporter "$REPORTER" $([ "$TWINS" = 1 ] && echo --add-host lab-4) "${dry[@]+"${dry[@]}"}"
  run python3 -B "$ROOT/scripts/check_nodes.py" "$ROOT/nodes"
}

# Publish each live node's own signed commitment (lab/commitments.py). After bind (a binding changes the
# commitment) and entries (it checks the node's key against nodes/<node_id>.json).
cmd_commitments() {
  local n dry=(); [ "$DRY" = 1 ] && dry=(--dry-run)
  for n in "${NODES[@]}"; do
    [ "$n" = lab-4 ] && continue # twins-only: not a committed live node
    run python3 -B "$ROOT/lab/commitments.py" --console "$(console "$n")" "${dry[@]+"${dry[@]}"}"
  done
}

# The reporter's console, never the default 3131: other nodes on the lab host may answer there.
# A node can't be asked through its own console, so steps 12 and 07 ask the reporter node through a
# second node's console: lab-1's, or lab-2's when lab-1 is the reporter.
# LAB_DIR: population/live names each node's data_dir and book_dir from it.
# LOOP_SELF_NODE is the reporter's name in population/live, its operator's label (lab/pack.py
# host_name maps a label back to its lab-N directory the same way).
# The population/live name of lab directory $1 (the node whose data_dir names /nodes/$1/).
population_name() {
  python3 -c 'import json, sys
for n in json.load(open(sys.argv[1]))["nodes"]:
    if f"/nodes/{sys.argv[2]}/" in (n.get("data_dir") or "") or n["name"] == sys.argv[2]:
        print(n["name"]); break' "$ROOT/population/live/population.json" "$1"
}

ask_env() {
  second_dir=lab-1
  [ "$REPORTER" = lab-1 ] && second_dir=lab-2
  self=$(population_name "$REPORTER")
  [ -n "$self" ] || die "the reporter $REPORTER is not a node in population/live (run lab/lab.sh entries)"
  # Step 07 looks the asker up by population name, so LOOP_SECOND_NODE is not the lab directory.
  second=$(population_name "$second_dir")
  [ -n "$second" ] || die "the second node $second_dir is not a node in population/live (run lab/lab.sh entries)"
  node_consoles=$(node_consoles "$ROOT/population/live/population.json")
}

# Each node's own console, NAME=URL per node of the population file $1, by the lab-N directory its data_dir names
# (the name is the operator's label): step 12 reads each node's doctor there, and steps 04, 05 and 09 ask each node
# for its ledger checkpoints there (evidence-network/loop#288).
node_consoles() {
  python3 -c 'import json, re, sys
base, pop = int(sys.argv[1]), sys.argv[2]
out = []
for n in json.load(open(pop))["nodes"]:
    m = re.search(r"/nodes/lab-([0-9])/", n.get("data_dir") or "")
    if m:
        out.append(n["name"] + "=http://127.0.0.1:" + str(base + 10 + int(m.group(1))))
print(",".join(out))' "$BASE" "$1"
}

cmd_loop() {
  local second second_dir self node_consoles
  ask_env
  run env LOOP_CONSOLE="$(console "$REPORTER")" LOOP_SELF_NODE="$self" LOOP_SECOND_CONSOLE="$(console "$second_dir")" LOOP_SECOND_NODE="$second" \
    LAB_DIR="$LAB_DIR" LOOP_SECOND_DATA_DIR="$(data_of "$second_dir")" LOOP_WITNESS_CA="$LAB_DIR/witness/tls-cert.pem" LOOP_NODE_CONSOLES="$node_consoles" \
    "$ROOT/loop.sh" --stage 1 --population live \
    --out "$OUT"
  [ "$DRY" = 1 ] || echo "$TODAY" > "$LAB_DIR/run/loop-date"
}

cmd_admit() {
  # Step 04 is not in loop.sh's stage 1 (evidence-network/loop#127), so it runs on its own, like deal.
  local out=$OUT
  run env LAB_DIR="$LAB_DIR" LOOP_NODE_CONSOLES="$(node_consoles "$ROOT/population/live/population.json")" \
    "$ROOT/steps/04-admit" --population "$ROOT/population/live" --out "$out/04-admit"
  run python3 -B "$ROOT/steps/finding.py" check "$out"
  [ "$DRY" = 1 ] || echo "$TODAY" > "$LAB_DIR/run/loop-date"
}

cmd_deal() {
  # Step 05 is not in loop.sh's stage 1, so it runs on its own, into the day's live findings
  # beside stage 1's, and the finding contract is checked over the whole directory.
  local out=$OUT
  run env LAB_DIR="$LAB_DIR" LOOP_NODE_CONSOLES="$(node_consoles "$ROOT/population/live/population.json")" \
    "$ROOT/steps/05-deal" --population "$ROOT/population/live" --out "$out/05-deal"
  run python3 -B "$ROOT/steps/finding.py" check "$out"
  [ "$DRY" = 1 ] || echo "$TODAY" > "$LAB_DIR/run/loop-date"
}

cmd_bundles() {
  local dir=$LAB_DIR/bundles a b peer
  run mkdir -p "$dir"
  run chmod 700 "$dir"
  # A run replaces the last one whole: no earlier bundle or check survives next to the new ones.
  run find "$dir" -maxdepth 1 -name '*.json' -delete
  for a in "${NODES[@]}"; do
    for b in "${NODES[@]}"; do
      [ "$a" = "$b" ] && continue
      if [ "$DRY" = 1 ]; then
        say curl -fsS --max-time 120 "$(console "$a")/api/plugins/capsules/http/settlement-bundle?peer=<$b node_id>"
        echo "  > $dir/$a.for.$b.json.tmp (0600), then mv to $dir/$a.for.$b.json"
        continue
      fi
      peer=$(node_id "$b")
      # The owner's own route: a refusal (no settlement with that peer) is an answer too, and is kept.
      (umask 077; curl -fsS --max-time 120 "$(console "$a")/api/plugins/capsules/http/settlement-bundle?peer=$peer" \
        > "$dir/$a.for.$b.json.tmp") || { rm -f "$dir/$a.for.$b.json.tmp"; die "$a gave no settlement bundle for $b"; }
      mv "$dir/$a.for.$b.json.tmp" "$dir/$a.for.$b.json"
      python3 -B - "$dir/$a.for.$b.json" "$a" "$b" << 'PY'
import json, sys
d = json.load(open(sys.argv[1]))
n = len(d.get("bundle", {}).get("records", [])) if d.get("state") == "bundle" else 0
print(f"{sys.argv[2]} for {sys.argv[3]}: {d.get('state')}" + (f", {n} records" if d.get("state") == "bundle" else f" ({d.get('why')})"))
PY
    done
  done
  # Each node checks its own book against each counterparty's bundle (the plugin's settlement_check, which seals
  # nothing and contacts nobody): check.<node id>.<peer node id>.json holds the bundle's sha256 and the report,
  # which step 06 reads for counterparty_count (loop#243). Still private: only 06's counts and the digest are published.
  for a in "${NODES[@]}"; do
    for b in "${NODES[@]}"; do
      [ "$a" = "$b" ] && continue
      if [ "$DRY" = 1 ]; then
        say python3 POST "$(console "$a")/api/plugins/capsules/tools/settlement_check" "{\"counterparty_bundle\": <$b.for.$a.json bundle>}"
        echo "  > $dir/check.<$a node_id>.<$b node_id>.json (0600), when $b.for.$a.json is a bundle"
        continue
      fi
      (umask 077; python3 -B - "$dir/$b.for.$a.json" "$(console "$a")" "$(node_id "$a")" "$(node_id "$b")" "$dir" "$a" "$b" << 'PY'
import hashlib, json, os, sys, urllib.request
src, console, me, peer, out, a, b = sys.argv[1:]
raw = open(src, "rb").read()
d = json.loads(raw)
if d.get("state") != "bundle":
    print(f"{a} against {b}: no bundle to check ({d.get('why')})")
    raise SystemExit
req = urllib.request.Request(f"{console}/api/plugins/capsules/tools/settlement_check",
                             data=json.dumps({"counterparty_bundle": d["bundle"]}).encode(),
                             headers={"content-type": "application/json"}, method="POST")
report = json.load(urllib.request.urlopen(req, timeout=120))
path = os.path.join(out, f"check.{me}.{peer}.json")
with open(path + ".tmp", "w") as f:
    json.dump({"node_id": me, "peer_node_id": peer, "bundle_file": os.path.basename(src),
               "bundle_sha256": hashlib.sha256(raw).hexdigest(), "report": report}, f, indent=2, sort_keys=True)
os.replace(path + ".tmp", path)
cc = report.get("counterparty_count") or {}
print(f"{a} against {b}'s bundle: counterparty_count {cc.get('status')}, {cc.get('paired')} paired, "
      f"{len(cc.get('unpaired') or [])} unpaired")
PY
      ) || die "$a could not check its book against $b's bundle"
    done
  done
}

cmd_settle() {
  local out=$OUT
  run env LAB_DIR="$LAB_DIR" "$ROOT/steps/06-settle" --population "$ROOT/population/live" --out "$out/06-settle"
  run python3 -B "$ROOT/steps/finding.py" check "$out"
  [ "$DRY" = 1 ] || echo "$TODAY" > "$LAB_DIR/run/loop-date"
}

# One real step 09 Result (LAB_TWINS=1): see the header. The requester asks the referee once, so it holds a half
# from it and sees it as eligible; then it sends the same temperature-0 request to twin A and twin B under one
# x-mesh-twin-bracket (the host never pairs on its own). Twin B's answer differs only by the injected system
# prompt; the referee re-answers and the verdict names the twin it disagrees with. Pays nothing.
twins_body() { # PROMPT BRACKET: the bracket is in the prompt, so every pair has its own request_digest
  local max=16
  [ "$TWIN_DIFF" = injected ] || max=64
  printf '{"model":"%s","messages":[{"role":"user","content":"%s (run %s)"}],"max_tokens":%s,"temperature":0}' "$MODEL_NAME" "$1" "$2" "$max"
}
answers_differ() { # FILE FILE: 0 when the two answers' texts differ; an answer that does not read stops the command
  local rc=0
  python3 -B -c 'import json,sys
try:
    a, b = (json.load(open(p))["choices"][0]["message"]["content"] for p in sys.argv[1:3])
    if not (isinstance(a, str) and isinstance(b, str)):
        sys.exit(2)
except (OSError, ValueError, LookupError, TypeError):
    sys.exit(2)
sys.exit(0 if a != b else 10)' "$1" "$2" || rc=$?
  case "$rc" in 0) return 0 ;; 10) return 1 ;; esac
  die "a twin's answer does not read, or could not be compared (exit $rc: $1, $2)"
}
twin_natural_matches() {
  python3 -B -c 'import json,sys
try:
    d = json.load(open(sys.argv[1]))["configured_difference"]
except (OSError, ValueError, KeyError, TypeError):
    sys.exit(1)
sys.exit(0 if d == {"node": sys.argv[2], "cache_type": sys.argv[3] or None} else 1)' "$LAB_DIR/twin-natural.json" "$TWIN_B" "$TWIN_CACHE"
}

# The asking node's pay-lightning reply to `policy` or `balance`, empty when it does not answer (lab/twin_cost.py).
pay_read() { curl -fsS -m 5 -X POST "$(console "$1")/api/plugins/pay-lightning/tools/control" -H 'content-type: application/json' -d "{\"command\":\"$2\"}" 2>/dev/null || true; }

cmd_twins() {
  [ "$TWINS" = 1 ] || die "twins needs LAB_TWINS=1"
  need CAPSULES_BIN  # chain_lines reads a shelf node through the plugin binary; unset would only show as a 120 s timeout
  local bracket body ref a b led stamp prompt record=$LAB_DIR/twin-fault.json
  # Injected mode: a greeting, which the 0.5B referee decides at its first word (margin 5.4 against the 4.41 it needs, measured
  # on CPU; "Name one colour." left it inconclusive, loop#758). It shows the easy case only.
  local -a prompts=("Hello!")
  if [ "$TWIN_DIFF" = natural ]; then
    record=$LAB_DIR/twin-natural.json
    # Open-ended, so two honest twins have room to differ; each try is one more paid ask only if the twin sells.
    prompts=("Name one colour and say why you chose it." "Describe a morning in two sentences." "Invent a name for a boat and explain it.")
  fi
  stamp="lab-twins-$(date -u +%Y%m%dT%H%M%SZ)"
  bracket=$stamp   # one pair per bracket: a bracket with more than two exchanges is refused
  led=$(data_of "$REQUESTER")/ledger
  # The bracket is in the prompt, so every run has its own request_digest: the plugin pairs a held half by digest and would
  # otherwise pair last run's half with this run's texts.
  body=$(twins_body "${prompts[0]}" "$bracket")
  ref=$(node_id "$REFEREE") || die "the referee $REFEREE has no node id yet"
  a=$(node_id "$TWIN_A") || die "twin A $TWIN_A has no node id yet"
  b=$(node_id "$TWIN_B") || die "twin B $TWIN_B has no node id yet"
  if [ "$DRY" = 0 ]; then
    [ -s "$record" ] || die "no $record: start the lab with LAB_TWINS=1 LAB_TWIN_DIFFERENCE=$TWIN_DIFF first"
    if [ "$TWIN_DIFF" = natural ]; then
      twin_natural_matches || die "$record is for another twin B or KV cache type than this run's: stop and start the lab"
    else
      [ ! -e "$LAB_DIR/twin-natural.json" ] || die "the lab was started with LAB_TWIN_DIFFERENCE=natural: run twins with it, or stop and start again"
    fi
    # Both hosts' nodes as this run describes them: a second host started in the other mode is refused here.
    cmd_running > /dev/null || die "the running lab is not this $TWIN_DIFF run's: nothing was asked"
  fi
  run mkdir -p "$LAB_DIR/twins"
  local spent_before="" spent_day=""
  if [ "$DRY" = 0 ]; then
    rm -f "$LAB_DIR/twin-cost.txt"
    spent_day=$(date -u +%F)
    spent_before=$(pay_read "$REQUESTER" policy)
  fi
  local rejected_before rej="$led/rejected-record-pushes.jsonl"
  rejected_before=$(rejected_count "$rej")
  TWINS_REJ=$rej TWINS_REJ_BEFORE=$rejected_before
  local api="http://127.0.0.1:$(api_port "$REQUESTER")/v1/chat/completions"
  # 1. The requester asks the referee once. The plugin takes a referee as eligible only when it holds a half from it
  #    (referee/live.rs candidates), and that push arrives after the exchange completes: wait for it.
  run curl -fsS --max-time 180 -o "$LAB_DIR/twins/referee.json" -H 'content-type: application/json' \
    -H "x-mesh-target: $ref" -d "$body" "$api"
  twins_wait 180 "the requester holds a record pushed by the referee" grep -q "$ref" "$led/received-capsules.jsonl"
  # 2. The same temperature-0 request to both twins under one bracket (the host never pairs on its own). A natural run
  #    goes on to the next prompt while the two answers agree: an agreeing pair calls no referee.
  local i found=0
  for i in "${!prompts[@]}"; do
    prompt=${prompts[$i]}
    if [ "$TWIN_DIFF" = natural ]; then bracket=$stamp-$i; body=$(twins_body "$prompt" "$bracket"); fi
    run curl -fsS --max-time 180 -o "$LAB_DIR/twins/twin-a.json" -H 'content-type: application/json' \
      -H "x-mesh-target: $a" -H "x-mesh-twin-bracket: $bracket" -d "$body" "$api"
    run curl -fsS --max-time 180 -o "$LAB_DIR/twins/twin-b.json" -H 'content-type: application/json' \
      -H "x-mesh-target: $b" -H "x-mesh-twin-bracket: $bracket" -d "$body" "$api"
    if [ "$DRY" = 1 ] || [ "$TWIN_DIFF" = injected ] || answers_differ "$LAB_DIR/twins/twin-a.json" "$LAB_DIR/twins/twin-b.json"; then
      found=1; break
    fi
    echo "lab.sh: twins: both answered alike (prompt $((i + 1)) of ${#prompts[@]})"
  done
  [ "$found" = 1 ] || die "the twins agreed on all ${#prompts[@]} prompts: nothing to adjudicate"
  # 3. Stock mesh-llm passes plugins no exchange text, so the client that marked the pair supplies it (INSTALL.md,
  #    "Sharing policy"): the request and both answers, each checked against what the requester's own records sealed.
  twins_wait 120 "the requester sealed both twin exchanges" sealed_twice "$bracket" "$led"
  # The plugin considers the pair when the texts are supplied and does not look again when a half lands later, so
  # supply them only after each twin's own signed half has been pushed to the requester.
  twins_wait 180 "the requester holds each twin's signed half of this pair" halves_held "$bracket" "$led"
  if [ "$DRY" = 1 ]; then
    say curl -fsS -X POST "$(console "$REQUESTER")/api/plugins/capsules/tools/referee_supply_twin_texts" \
      "(twin_bracket_id $bracket, request_body, response_bodies twin-a.json twin-b.json)"
    echo "  > $record (adds the bracket; what differs was written when twin B started)"
    echo "  (wait up to 300s for the requester's received-adjudications.jsonl to hold a Result for $bracket)"
    return 0
  fi
  python3 -B - "$LAB_DIR" "$body" "$bracket" "$TWIN_A" "$TWIN_B" "$REFEREE" "$REQUESTER" "$(console "$REQUESTER")" "$record" << 'PY'
import json, sys, urllib.request
lab, body, bracket, twin_a, twin_b, referee, requester, console, record = sys.argv[1:]
args = {"twin_bracket_id": bracket, "request_body": json.loads(body),
        "response_bodies": [json.load(open(f"{lab}/twins/{n}.json")) for n in ("twin-a", "twin-b")]}
req = urllib.request.Request(f"{console}/api/plugins/capsules/tools/referee_supply_twin_texts",
                             json.dumps(args).encode(), {"content-type": "application/json"})
answer = urllib.request.urlopen(req, timeout=300).read().decode()
print("referee_supply_twin_texts:", answer)
fault = json.load(open(record))
fault.update(roles={"requester": requester, "twin_a": twin_a, "twin_b": twin_b, "referee": referee},
             twin_bracket_id=bracket, supply_answer=answer)
open(record, "w").write(json.dumps(fault, indent=2, sort_keys=True) + "\n")
PY
  twins_wait 300 "the requester holds the referee's Result for $bracket" grep -q "$bracket" "$led/received-adjudications.jsonl"
  local spent_after balance
  spent_after=$(pay_read "$REQUESTER" policy) balance=$(pay_read "$REQUESTER" balance)
  # The plugin's spend starts again at UTC midnight: a pair that ran across it has no cost to tell.
  if [ "$(date -u +%F)" = "$spent_day" ]; then
    python3 -B "$ROOT/lab/twin_cost.py" "$REQUESTER" "$spent_before" "$spent_after" "$balance" | tee "$LAB_DIR/twin-cost.txt" || true
  fi
}

cmd_dispute() {
  local out=$OUT pop=$ROOT/population/live
  # A twins run has a fourth node that is not in the committed population: `LAB_TWINS=1 entries` wrote the four-node one under the lab dir.
  if [ "$TWINS" = 1 ]; then
    pop=$LAB_DIR/population-twins
    [ "$DRY" = 1 ] || [ -s "$pop/population.json" ] || die "no $pop/population.json: run LAB_TWINS=1 entries first"
  fi
  local consoles=""
  [ -s "$pop/population.json" ] && consoles=$(node_consoles "$pop/population.json")
  run env LAB_DIR="$LAB_DIR" LOOP_NODE_CONSOLES="$consoles" "$ROOT/steps/09-dispute" --population "$pop" --out "$out/09-dispute"
  run python3 -B "$ROOT/steps/finding.py" check "$out"
  [ "$DRY" = 1 ] || echo "$TODAY" > "$LAB_DIR/run/loop-date"
}

cmd_ask() {
  # Step 07 is in loop.sh's stage 1 (loop#62); this reruns it alone. It asks as step 12 does (the reporter's console, and a second
  # node's console for the reporter's own node), so it takes the same environment as cmd_loop.
  local out=$OUT second second_dir self node_consoles
  ask_env
  run env LOOP_CONSOLE="$(console "$REPORTER")" LOOP_SELF_NODE="$self" LOOP_SECOND_CONSOLE="$(console "$second_dir")" LOOP_SECOND_NODE="$second" \
    LAB_DIR="$LAB_DIR" LOOP_SECOND_DATA_DIR="$(data_of "$second_dir")" "$ROOT/steps/07-ask" --population "$ROOT/population/live" --out "$out/07-ask"
  run python3 -B "$ROOT/steps/finding.py" check "$out"
  [ "$DRY" = 1 ] || echo "$TODAY" > "$LAB_DIR/run/loop-date"
}

cmd_pack() {
  local day=$TODAY
  [ -s "$LAB_DIR/run/loop-date" ] && day=$(cat "$LAB_DIR/run/loop-date")
  local dry=(); [ "$DRY" = 1 ] && dry=(--dry-run)
  python3 -B "$ROOT/lab/pack.py" pack --lab-dir "$LAB_DIR" --date "$day" "${dry[@]+"${dry[@]}"}"
}

cmd_all() {
  cmd_check; cmd_tools; cmd_start; cmd_exchange
  local wait=${LAB_CHECKPOINT_WAIT:-360}
  if [ "$DRY" = 1 ]; then echo "  (wait ${wait}s: each node cuts its first checkpoint 300 s after activity)"; else sleep "$wait"; fi
  cmd_join; cmd_witness; cmd_bind; refresh_mirror; cmd_entries; cmd_commitments; cmd_loop; cmd_pack
}

# --- roll -------------------------------------------------------------------------------------
# cmd_roll STAGED_DIR LIVE_ENV_FILE (loop#535; LAB-BRINGUP.md section 1): roll the lab nodes onto a staged build (`stage`'s output)
# without a new mesh or invite token. Each node keeps its HOME, mesh key, plugin key and book: its saved launcher and config.toml
# are kept and only their build paths are rewritten (roles, model, share, Nostr and twin settings cannot drift with the caller's
# shell), and the nodes are started from those files again. Steps: gate (the staged dir verifies, `check` accepts it, every node
# is up, each paying node's pay-lightning policy reads), kit ($LAB_DIR/roll/<UTC>-<dir>/), stop the nodes (never the witness
# or the relay), rewrite, start lab-1 then the rest, restore each recorded policy and read it back, `check` and `running`, then
# `asg-live-env repoint` (asg-agent-team-ethan CR-069a; its done check is the last proof), `check` and `running` once more.
# Any failure after the first change rolls every node back to the kit's files and policies. Exit: 0 rolled; 2 refused before
# anything was touched; 1 failed and rolled back; 3 the rollback failed or the live env file stays repointed: a person must look.
ROLL_STEP="" ROLL_KIT="" ROLL_ENV_TOUCHED=0 ROLL_REMOTE_TOUCHED=0 ROLL_PAY=() ROLL_REPOINT_OUT=""
ROLL_REAL_ENV=0
roll_dir() { echo "$LAB_DIR/roll"; }
roll_step() { ROLL_STEP=$1; echo "roll: $1"; }
roll_paths() { python3 -B "$ROOT/lab/roll.py" paths --launcher "$LAB_DIR/run/$1.sh" --config "$(home_of "$1")/config.toml"; }
# The policy the node's pay-lightning plugin reports now, as {"mode","daily_budget_msat"}; fails when it cannot be read.
pay_policy_read() { # NODE
  curl -fsS --max-time 60 -X POST -H 'Content-Type: application/json' "$(console "$1")/api/plugins/pay-lightning/tools/control" \
    -d '{"command":"policy"}' | python3 -B "$ROOT/lab/roll.py" policy
}
# Make NODE's policy equal the recorded one (FILE) and read it back: only mode and daily_budget_msat, no other payment setting.
pay_policy_restore() { # NODE FILE
  local want body now
  want=$(cat "$2")
  body=$(python3 -c 'import json,sys; w=json.loads(sys.argv[1]); print(json.dumps({"command":"policy","value":{k:v for k,v in w.items() if v is not None}}))' "$want") || return 1
  curl -fsS --max-time 60 -X POST -H 'Content-Type: application/json' "$(console "$1")/api/plugins/pay-lightning/tools/control" -d "$body" > /dev/null || return 1
  now=$(pay_policy_read "$1") || return 1
  [ "$(python3 -c 'import json,sys; print(json.dumps(json.loads(sys.argv[1]), sort_keys=True))' "$want")" = "$now" ] || { echo "lab.sh: $1's policy reads back $now, recorded $want" >&2; return 1; }
  echo "$1: pay-lightning policy restored and read back: $now"
}
node_up() { curl -fsS --max-time 10 "$(console "$1")/api/status" > /dev/null 2>&1; }
# Stop this host's nodes only: not the witness, the relay, the tmux session or the tunnel (cmd_stop's node half).
stop_nodes() {
  local n p _ any
  for n in "${MINE[@]}"; do p=$(pid_of "$n") && kill -TERM "$p" 2> /dev/null || true; done
  for _ in $(seq 60); do
    any=0
    for n in "${MINE[@]}"; do alive "$n" && any=1; done
    [ "$any" = 0 ] && break
    sleep 0.5
  done
  for n in "${MINE[@]}"; do
    if alive "$n"; then kill -KILL "$(pid_of "$n")" 2> /dev/null || true; fi
    rm -f "$(pidfile "$n")"
  done
}
# --- prune-stage (loop#641) -------------------------------------------------------------------
# cmd_prune_stage STAGED_DIR KIT ENVFILE: after a roll onto STAGED_DIR, remove the staged ml-* dirs and src/<name>-<sha> trees under its
# parent (LAB_STAGE_DIR) that are older than the previous build, so the 30 GiB free-space floor of `stage` holds without a person. The
# previous build is the staged dir(s) the roll's KIT records in each of this host's *.old.paths. Kept always: STAGED_DIR, the previous build,
# anything the env file names (its text, less the plain assignments a later one overrides, so a stale block pins nothing (loop#673),
# and the values a fresh bash holds after sourcing it), a node's launcher or config.toml or a running
# process's command line or executable names, and every source tree that a retained build's stamps (mesh-llm.commit, capsules.commit,
# pay-lightning/pay-lightning.commit) name. "Older" is the marker file's mtime (written once at build, never touched on reuse) for a staged
# dir and the directory mtime for a source tree, both strictly older than the previous build's marker, so a build newer than the previous one
# (a stage the roll did not use, or the target of an out-of-order reuse) stays. Only complete ml-* dirs whose marker verifies and
# src/(mesh-llm|capsules|pay-lightning)-<40 hex> are candidates: .partial-* dirs and every other name are never touched. Everything is decided
# before anything is removed, and when any input cannot be read, parsed or searched nothing is removed. A failure is logged and never
# fails the caller (the roll is already done).
prune_keep_all() { echo "prune-stage: keeping everything: $*" >&2; return 0; }
# prune_named CORPUS PATH: 0 the corpus names PATH, 1 it does not, 2 the search failed.
prune_named() { local rc=0; grep -qF -- "$2" "$1" || rc=$?; [ "$rc" -le 1 ] || return 2; return "$rc"; }
# prune_env_text FILE: its text without each `export NAME=literal` assignment that a later such one replaces: a roll appends a block
# that overrides, so the old one names builds nothing uses (loop#673). Every other statement is kept, and with it what it names, and so
# is every assignment of a variable the file reads anywhere.
prune_env_text() {
  python3 -I - "$1" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8", errors="surrogateescape").read().split("\n")
one = r"[A-Za-z_][A-Za-z0-9_]*=[A-Za-z0-9_./:=,+@%-]*"
plain = re.compile(rf"export(?:[ \t]+{one})+[ \t]*")
seen, out = set(), []
for i in range(len(text) - 1, -1, -1):
    line = text[i]
    # Any statement but a comment, an export or a cd that runs no command may read an earlier value: nothing above it is dropped.
    if line.strip() and not line.lstrip().startswith("#") and (not re.fullmatch(r"(?:export|cd)[ \t][^;&|`\\()<>]*", line) or "${!" in line):
        seen.clear()
    if plain.fullmatch(line) and not (i and text[i - 1].endswith("\\")):
        keep = []
        for a in reversed(line.split()[1:]):
            name = a.split("=", 1)[0]
            if name not in seen or re.search(r"\$\{?[!#]?%s(?![A-Za-z0-9_])" % name, "\n".join(text)):
                keep.append(a)
            seen.add(name)
        line = " ".join(reversed(keep))
    out.append(line)
sys.stdout.buffer.write("\n".join(reversed(out)).encode("utf-8", "surrogateescape") + b"\n")
PY
}
cmd_prune_stage() {
  local D=${1:-} kit=${2:-} envfile=${3:-}
  [ -n "$D" ] && [ -n "$kit" ] && [ -n "$envfile" ] && [ $# -le 3 ] || die "usage: lab.sh [--dry-run] prune-stage <staged-dir> <roll kit> <live env file>"
  D=${D%/}
  local stage=${D%/*} src corpus rest name d m sha f n p kept_sha=" " cutoff="" line verb rc nl
  src="$stage/src"
  [ -d "$D" ] && [ -d "$kit" ] && [ -r "$envfile" ] || { prune_keep_all "$D, the kit $kit or the env file $envfile is not readable"; return 0; }
  case $envfile in /*) ;; *) envfile=$PWD/$envfile ;; esac
  [ "$DRY" = 1 ] && verb="would remove" || verb=removed
  # The previous build: the staged dirs under $stage that each of this host's nodes' old binaries, runtime and capsules sit in. The kit holds
  # exactly three newline-terminated lines per node (roll_save_files); anything else is a truncated kit.
  local -a prev=() keep=() retained=() doomed=() doomed_src=()
  for n in "${MINE[@]}"; do
    f="$kit/$n.old.paths"
    [ -r "$f" ] && [ "$(wc -l < "$f" | tr -d ' ')" = 3 ] || { prune_keep_all "the kit has no complete $n.old.paths"; return 0; }
    for nl in 1 3; do
      line=$(sed -n "${nl}p" "$f")
      # The capsules command of a node rolled since loop#652 is its installed copy: the previous staged build is line 1's.
      [ "$nl" = 3 ] && [ "$line" = "$(cap_cmd "$n")" ] && continue
      case "$line" in "$stage"/ml-*) rest=${line#"$stage"/}; prev+=("$stage/${rest%%/*}") ;; *) prune_keep_all "$n's old build ($line) is not a staged dir under $stage"; return 0 ;; esac
    done
    line=$(sed -n 2p "$f")  # the runtime dir: "-" (none), a path under the stage or another absolute path
    case "$line" in
      "$stage"/ml-*) rest=${line#"$stage"/}; prev+=("$stage/${rest%%/*}") ;;
      - | /?*) ;;
      *) prune_keep_all "$n's old runtime line in $f is empty or malformed"; return 0 ;;
    esac
  done
  [ "${#prev[@]}" -gt 0 ] || { prune_keep_all "the previous build is not known"; return 0; }
  for p in "${prev[@]}"; do
    [ -f "$p/.asg-lab-rebuild" ] || { prune_keep_all "the previous build $p has no marker"; return 0; }
    if [ -z "$cutoff" ] || [ "$cutoff" -nt "$p/.asg-lab-rebuild" ]; then cutoff="$p/.asg-lab-rebuild"; fi
  done
  # What names a path: the env file's text (prune_env_text) and as a fresh bash holds it after sourcing (it may build a path from another variable), every
  # node's launcher and config.toml, and every running process's command line (a process that exits meanwhile is no reference).
  corpus=$(mktemp) || { prune_keep_all "no temp file"; return 0; }
  prune_env_text "$envfile" > "$corpus" \
    && env -i PATH="$PATH" HOME="${HOME:-/}" USER="${USER:-}" LOGNAME="${LOGNAME:-}" LOOP_LIVE_ENV="$envfile" bash -c 'set -a; . "$1" > /dev/null 2>&1 || exit 1; env' _ "$envfile" >> "$corpus" 2> /dev/null \
    || { rm -f "$corpus"; prune_keep_all "cannot read or source $envfile"; return 0; }
  for n in "${MINE[@]}"; do
    for f in "$LAB_DIR/run/$n.sh" "$(home_of "$n")/config.toml"; do
      [ -r "$f" ] && cat "$f" >> "$corpus" || { rm -f "$corpus"; prune_keep_all "cannot read $f"; return 0; }
    done
  done
  for f in /proc/[0-9]*; do
    [ -d "$f" ] || continue
    tr '\0' '\n' < "$f/cmdline" >> "$corpus" 2> /dev/null || [ ! -d "$f" ] || { rm -f "$corpus"; prune_keep_all "cannot read $f/cmdline"; return 0; }
    readlink "$f/exe" >> "$corpus" 2> /dev/null || true  # another user's process has no readable exe; its command line is read above
  done
  # Classify every staged dir before anything is removed: kept (current, previous, named), retained (kept or newer than the cutoff or failing
  # its marker), or doomed. Every retained build's stamps protect its source trees.
  keep=("$D" "${prev[@]}")
  for d in "$stage"/ml-*; do
    [ -d "$d" ] || continue
    name=${d##*/}
    [[ $name =~ ^ml-[0-9a-f]{12}-cap[0-9a-f]{12}(-pl[0-9a-f]{12})?$ ]] || continue
    [ "$d" = "$D" ] && continue
    for p in "${prev[@]}"; do [ "$d" = "$p" ] && continue 2; done
    rc=0; prune_named "$corpus" "$d" || rc=$?
    if [ "$rc" = 2 ]; then rm -f "$corpus"; prune_keep_all "the search of the references failed"; return 0; fi
    m="$d/.asg-lab-rebuild"
    if [ "$rc" = 0 ]; then keep+=("$d")
    elif [ -f "$m" ] && [ "$cutoff" -nt "$m" ]; then
      if [ "$(stage_marker "$d" 2> /dev/null)" = "$(cat "$m")" ]; then doomed+=("$d"); else echo "prune-stage: keeping $d: it does not match its marker" >&2; retained+=("$d"); fi
    else retained+=("$d"); fi
  done
  for d in "${keep[@]}" "${retained[@]+"${retained[@]}"}"; do
    for f in mesh-llm.commit capsules.commit; do
      sha=$(tr -d '[:space:]' < "$d/$f" 2> /dev/null) || sha=""
      is_sha "$sha" || { rm -f "$corpus"; prune_keep_all "$d/$f is missing or not a full commit"; return 0; }
      kept_sha="$kept_sha$sha "
    done
    if [[ ${d##*/} == *-pl* ]]; then
      sha=$(tr -d '[:space:]' < "$d/pay-lightning/pay-lightning.commit" 2> /dev/null) || sha=""
      is_sha "$sha" || { rm -f "$corpus"; prune_keep_all "$d/pay-lightning/pay-lightning.commit is missing or not a full commit"; return 0; }
      kept_sha="$kept_sha$sha "
    fi
  done
  for d in "$src"/*; do
    [ -d "$d" ] || continue
    name=${d##*/}
    [[ $name =~ ^(mesh-llm|capsules|pay-lightning)-([0-9a-f]{40})$ ]] || continue
    sha=${BASH_REMATCH[2]}
    [[ $kept_sha == *" $sha "* ]] && continue
    [ "$cutoff" -nt "$d" ] || continue
    rc=0; prune_named "$corpus" "$d" || rc=$?
    if [ "$rc" = 2 ]; then rm -f "$corpus"; prune_keep_all "the search of the references failed"; return 0; fi
    [ "$rc" = 0 ] || doomed_src+=("$d")
  done
  # The kept trees' build output: the nodes run the staged copies, so what cargo and the runtime build left in a source tree is only
  # rebuild time. Only these directory names, never one a process runs from or works in, or the env file or a node's files name.
  local -a outputs=()
  local out cwd real
  for f in /proc/[0-9]*; do
    cwd=$(readlink "$f/cwd" 2> /dev/null) || continue  # gone, or another user's
    printf '%s\n' "$cwd" >> "$corpus" || { rm -f "$corpus"; prune_keep_all "cannot write the list of references"; return 0; }
  done
  for d in "$src"/*; do
    name=${d##*/}
    [ ! -L "$src" ] && [[ $name =~ ^(mesh-llm|capsules|pay-lightning)-[0-9a-f]{40}$ ]] && [ -d "$d" ] && [ ! -L "$d" ] || continue
    [[ " ${doomed_src[*]-} " == *" $d "* ]] && continue
    for out in target .deps crates/evidence-plugin/target; do
      # no part of the path may be a link: what it points to is not this tree's build output
      real=$(CDPATH= cd -P -- "$d/$out" 2> /dev/null && pwd -P) && [ "$real" = "$(CDPATH= cd -P -- "$d" && pwd -P)/$out" ] || continue
      out="$d/$out"
      rc=0; prune_named "$corpus" "$out" || rc=$?
      if [ "$rc" = 2 ]; then rm -f "$corpus"; prune_keep_all "the search of the references failed"; return 0; fi
      [ "$rc" = 0 ] || outputs+=("$out")
    done
  done
  rm -f "$corpus"
  local freed=0 kb
  for d in "${doomed[@]+"${doomed[@]}"}" "${doomed_src[@]+"${doomed_src[@]}"}" "${outputs[@]+"${outputs[@]}"}"; do
    kb=$(du -sk "$d" | cut -f1)
    [ "$DRY" = 1 ] || rm -rf "$d" || { echo "prune-stage: cannot remove $d" >&2; continue; }
    echo "prune-stage: $verb $d $((kb / 1024)) MiB"; freed=$((freed + kb))
  done
  echo "prune-stage: $verb $((freed / 1024)) MiB under $stage"
  return 0
}
# --- prune-caches ------------------------------------------------------------------------------
# cmd_prune_caches: the live run's own caches under LOOP_TOOLS, pruned before a stage so its free-space floor holds without a person.
# Nothing outside LOOP_TOOLS is touched. A deps checkout goes when its lock is older than 3 days (fetch_dep's `7>` rewrites the lock on
# every use) and only while this holds the lock; the lock is opened for reading, since writing would make it new. The Go caches
# (LOOP_TOOLS/go, which live_daily.sh points GOMODCACHE and GOCACHE at) are cleaned only when the filesystem of LAB_STAGE_DIR has less
# than 40 GiB free and they are on that filesystem.
cmd_prune_caches() {
  [ $# = 0 ] || die "usage: lab.sh [--dry-run] prune-caches"
  local tools=${LOOP_TOOLS:-} stage=${LAB_STAGE_DIR:-} lock dir free
  [ -n "$tools" ] || { echo "prune-caches: LOOP_TOOLS is not set: nothing is pruned"; return 0; }
  # The physical path: go joins its cache paths as text, so a symlink before a `..` would send it elsewhere than what is checked here.
  tools=$(CDPATH= cd -P -- "$tools" 2> /dev/null > /dev/null && pwd -P) || { echo "prune-caches: there is no ${LOOP_TOOLS}: nothing is pruned"; return 0; }
  command -v flock > /dev/null || { echo "prune-caches: flock is not installed: nothing is pruned" >&2; return 1; }
  # A symlinked cache directory is someone else's data: nothing behind it is pruned.
  for lock in "$tools"/deps/*.lock; do
    [ -L "$tools/deps" ] && { echo "prune-caches: $tools/deps is a symlink: nothing there is removed"; break; }
    dir=${lock%.lock}
    [ -f "$lock" ] && [ -d "$dir" ] && [ ! -L "$dir" ] || continue
    (
      flock -n 7 || exit 0
      [ -n "$(find "$lock" -mmin +4320)" ] || exit 0
      if [ "$DRY" = 1 ]; then echo "prune-caches: would remove $dir"; exit 0; fi
      if rm -rf "$dir"; then echo "prune-caches: removed $dir"; else echo "prune-caches: cannot remove $dir" >&2; fi
    ) 7< "$lock"
  done
  [ -d "$tools/go" ] && [ -d "$stage" ] || return 0
  if [ -L "$tools/go" ] || [ -L "$tools/go/mod" ] || [ -L "$tools/go/build" ]; then
    echo "prune-caches: a Go cache directory under $tools/go is a symlink: the Go caches stay"; return 0
  fi
  free=$(df -Pk "$stage" | awk 'NR == 2 { print $4 }')
  [[ $free =~ ^[0-9]+$ ]] || { echo "prune-caches: cannot read the free space of $stage: the Go caches stay" >&2; return 1; }
  [ "$free" -lt $((40 * 1024 * 1024)) ] || return 0
  [ "$(df -Pk "$tools/go" | awk 'NR == 2 { print $1, $NF }')" = "$(df -Pk "$stage" | awk 'NR == 2 { print $1, $NF }')" ] \
    || { echo "prune-caches: $tools is on another filesystem than $stage: cleaning its Go caches would free nothing for stage"; return 0; }
  command -v go > /dev/null || { echo "prune-caches: go is not on PATH: the Go caches stay" >&2; return 1; }
  if [ "$DRY" = 1 ]; then echo "prune-caches: would clean the Go caches under $tools/go"; return 0; fi
  # From /, with the local toolchain: no go.mod here may make `go clean` fetch another one.
  (cd / && GOTOOLCHAIN=local GOMODCACHE="$tools/go/mod" GOCACHE="$tools/go/build" go clean -modcache -cache) \
    || { echo "prune-caches: go clean failed" >&2; return 1; }
  echo "prune-caches: cleaned the Go caches under $tools/go"
}

# --- the payment plugin in a roll (loop#565) ---
# A staged dir that holds pay-lightning (stage, when versions.lock has the row) also moves each paying node's installed plugin: the
# node runs its own copy under .mesh-llm/plugins/installed/, which `mesh-llm plugins install --archive` writes together with its
# registration (.mesh-llm/plugins/pay-lightning/plugin-install.json). A newer plugin may migrate the payment ledger one way (schema 6 to
# 7 at Mesh-LLM/ln-payments-plugin 720c81d; the older binary refuses a newer schema), so before the install, with the node stopped and
# no plugin process left, the kit keeps both plugin directories and the ledger files (never the wallets directory or a key).
PAY_HELD=()  # nodes this rollback must not start (roll_pay_restore)
PAY_LEDGER_FILES=(payments.sqlite3 payments.sqlite3-wal payments.sqlite3-shm plugin-tickets.sqlite plugin-tickets.sqlite-wal plugin-tickets.sqlite-shm payment.json)
pay_inst() { echo "$(home_of "$1")/.mesh-llm/plugins/installed/pay-lightning"; }
pay_meta() { echo "$(home_of "$1")/.mesh-llm/plugins/pay-lightning"; }
pay_ledger() { echo "$(home_of "$1")/.mesh-llm/payments"; }
# pay_quiet NODE: no process runs a plugin installed in NODE's home (a host killed with KILL can leave its children for a moment).
pay_quiet() {
  local base _ p e busy
  base="$(home_of "$1")/.mesh-llm/plugins/installed/"
  for _ in $(seq 60); do
    busy=0
    for p in /proc/[0-9]*; do e=$(readlink "$p/exe" 2> /dev/null) || continue; case $e in "$base"*) busy=1 ;; esac; done
    [ "$busy" = 0 ] && return 0
    sleep 0.5
  done
  echo "lab.sh: $1: a plugin process from $base still runs" >&2
  return 1
}
# pay_current NODE STAGED_DIR VERSION: NODE already has the staged package: the same binary, and a registration (what the host reads
# to bind and grant the plugin) that names its version, its manifest, this install path and is enabled. A registration from another
# archive under the same binary (a binary copied in by hand) is not current.
pay_current() {
  [ -f "$(pay_inst "$1")/pay-lightning" ] && [ -f "$(pay_meta "$1")/plugin-install.json" ] || { echo "roll: $1 has no installed pay-lightning registration"; return 1; }
  [ "$(sha256sum < "$(pay_inst "$1")/pay-lightning" | cut -d' ' -f1)" = "$(sha256sum < "$2/pay-lightning/pay-lightning" | cut -d' ' -f1)" ] || { echo "roll: $1 runs another pay-lightning binary"; return 1; }
  python3 -B -c '
import json, sys
node, reg_path, manifest_path, version, path = sys.argv[1:]
try:
    reg, manifest = json.load(open(reg_path)), json.load(open(manifest_path))
except (OSError, ValueError) as e:
    sys.exit(f"roll: {node}: cannot read its pay-lightning registration: {e}")
bad = [k for k, ok in (("manifest", reg.get("manifest") == manifest), ("installed_version", reg.get("installed_version") == version),
                       ("enabled", reg.get("enabled") is True), ("install_path", reg.get("install_path") == path)) if not ok]
if bad:
    names = " and ".join(bad)
    print(f"roll: {node} has the staged binary under another registration ({names} differ)")
sys.exit(1 if bad else 0)' "$1" "$(pay_meta "$1")/plugin-install.json" "$2/pay-lightning/plugin-manifest.json" "$3" "$(pay_inst "$1")"
}
# --- the capsules plugin install (loop#652) ---
# Each node runs its own installed copy of the capsules plugin, as it does pay-lightning: `mesh-llm plugins install --archive` writes the
# package under .mesh-llm/plugins/installed/capsules and its registration (plugin-install.json, with the web UI asset root) beside it.
# The archive is the one `stage` built (scripts/package.sh) and left in the staged dir, so the installed bytes are the staged ones.
cap_inst() { echo "$(home_of "$1")/.mesh-llm/plugins/installed/capsules"; }
cap_meta() { echo "$(home_of "$1")/.mesh-llm/plugins/capsules"; }
cap_cmd() { echo "$(cap_inst "$1")/capsules"; }
# cap_archive STAGED_DIR: print the one capsules-*.tar.gz in it whose executable is the staged capsules, or say why not (nothing is changed).
cap_archive() {
  local -a f=("$1"/capsules-*.tar.gz)
  [ -e "${f[0]}" ] || { echo "lab.sh: no capsules-*.tar.gz in $1 (package.sh's archive): stage it again" >&2; return 1; }
  [ "${#f[@]}" = 1 ] || { echo "lab.sh: ${#f[@]} capsules-*.tar.gz in $1, expected one" >&2; return 1; }
  [ -x "$1/capsules" ] && [ "$(tar -xzOf "${f[0]}" capsules/capsules | sha256sum | cut -d' ' -f1)" = "$(sha256sum < "$1/capsules" | cut -d' ' -f1)" ] \
    || { echo "lab.sh: ${f[0]} does not hold the capsules binary staged beside it" >&2; return 1; }
  echo "${f[0]}"
}
# cap_current NODE ARCHIVE: NODE already has exactly this package installed: the executable and every bundle file byte for byte, and a registration
# that is enabled, names this install path and the archive's version, holds the archive's manifest (less the fields the host adds at install:
# web_ui.asset_root and web_ui.validation) and reports the web UI valid. Anything else is reinstalled.
cap_current() {
  local n=$1 a=$2 t rc
  [ -f "$(cap_inst "$n")/capsules" ] && [ -f "$(cap_meta "$n")/plugin-install.json" ] || return 1
  t=$(mktemp -d) && tar -xzf "$a" -C "$t" || { rm -rf "$t"; return 1; }
  rc=0
  python3 -B - "$t/capsules" "$(cap_inst "$n")" "$(cap_meta "$n")/plugin-install.json" << 'PY' || rc=1
import filecmp, json, os, re, sys
src, inst, reg_path = sys.argv[1:]
def files(root):
    return sorted(os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs)
def strip(m):
    m = json.loads(json.dumps(m))
    w = m.get("web_ui")
    if isinstance(w, dict):
        w.pop("asset_root", None)
        w.pop("validation", None)
    return m
try:
    reg = json.load(open(reg_path))
    ver = re.search(r'^version *= *"([^"]*)"', open(os.path.join(src, "plugin.toml")).read(), re.M).group(1)
    want = strip(json.load(open(os.path.join(src, "plugin-manifest.json"))))
    bundle = [f for f in files(src) if f.split(os.sep)[0] == "bundle"]
    root = (((reg.get("manifest") or {}).get("web_ui") or {}).get("asset_root"))
    ok = (all(f in files(inst) and filecmp.cmp(os.path.join(src, f), os.path.join(inst, f), shallow=False) for f in ["capsules", "plugin.toml", "plugin-manifest.json"] + bundle)
          and os.access(os.path.join(inst, "capsules"), os.X_OK)
          and root in [b.get("root_path") for b in ((want.get("web_ui") or {}).get("bundles") or []) if isinstance(b, dict)]
          and os.path.isdir(os.path.join(inst, root))
          and [f for f in files(inst) if f.split(os.sep)[0] == "bundle"] == bundle
          and reg.get("enabled") is True and reg.get("install_path") == inst and reg.get("installed_version") == ver
          and strip(reg.get("manifest") or {}) == want
          and (((reg.get("manifest") or {}).get("web_ui") or {}).get("validation") or {}).get("status") in ("valid", "Valid"))
except (OSError, ValueError, AttributeError, KeyError):
    ok = False
sys.exit(0 if ok else 1)
PY
  rm -rf "$t"
  return "$rc"
}
# cap_put NODE ARCHIVE: install and enable the archive on the stopped NODE (the caller checks cap_current first).
cap_put() {
  local n=$1 a=$2 ver
  ver=$(tar -xzOf "$a" capsules/plugin.toml | sed -n 's/^version *= *"\(.*\)"$/\1/p' | head -n 1)
  [ -n "$ver" ] || { echo "lab.sh: $a holds no capsules/plugin.toml version" >&2; return 1; }
  pay_quiet "$n" || return 1
  HOME=$(home_of "$n") MESH_LLM_NO_DEFAULT_PLUGINS=1 "$MESH_LLM_BIN" plugins install --name capsules --version "$ver" --archive "$a" \
    && HOME=$(home_of "$n") "$MESH_LLM_BIN" plugins enable capsules \
    || { echo "lab.sh: cannot install the capsules plugin for $n from $a" >&2; return 1; }
  [ -x "$(cap_cmd "$n")" ] || { echo "lab.sh: mesh-llm plugins install left no executable at $(cap_cmd "$n")" >&2; return 1; }
  echo "$n: capsules $ver installed"
}
# cap_install NODE: before `start` writes NODE's config (the node is not running): install the capsules package staged beside CAPSULES_BIN.
cap_install() {
  local n=$1 a
  if [ "$DRY" = 1 ]; then
    echo "  > mesh-llm plugins install --name capsules --archive <the one capsules-*.tar.gz beside $CAPSULES_BIN> for $n (HOME=$(home_of "$n")), then plugins enable capsules; skipped when that package is already installed"
    return 0
  fi
  a=$(cap_archive "$(dirname "$CAPSULES_BIN")") || die "$n: the capsules plugin cannot be installed"
  cap_current "$n" "$a" && { echo "$n: the staged capsules package is already installed"; return 0; }
  cap_put "$n" "$a" || die "$n: the capsules plugin install failed"
}
# roll_cap_install KIT STAGED_DIR: on this host's stopped nodes, keep each one's installed capsules package and registration in the kit
# (an *.absent marker for what is not there; `saved` only once the copy is whole), then install the staged archive unless it is already current.
roll_cap_install() {
  local kit=$1 D=$2 n k a
  a=$(cap_archive "$D") || return 1
  for n in "${MINE[@]}"; do
    k="$kit/cap.$n"
    rm -rf "$k" && mkdir -p "$k" && chmod 700 "$k" || return 1
    if [ -d "$(cap_inst "$n")" ]; then cp -a "$(cap_inst "$n")" "$k/installed" || return 1; else : > "$k/installed.absent"; fi
    if [ -d "$(cap_meta "$n")" ]; then cp -a "$(cap_meta "$n")" "$k/meta" || return 1; else : > "$k/meta.absent"; fi
    : > "$k/saved" || return 1
    if cap_current "$n" "$a"; then echo "roll: $n already has the staged capsules package: not reinstalled"; continue; fi
    : > "$k/installing" || return 1  # the install may change the node from here on: a rollback that finds no whole snapshot holds it
    cap_put "$n" "$a" > "$k/install.log" 2>&1 || { cat "$k/install.log" >&2; return 1; }
    echo "roll: $n: capsules installed (the old install is kept in $k)"
  done
}
# roll_cap_restore KIT: put back each kept capsules install (nodes stopped). A node whose copy fails is held like a pay-lightning one: named
# as `pay-hold: NODE` (the driver reads that from the second host's roll-restore too), not started by the rollback, and the result is non-zero.
roll_cap_restore() {
  local kit=$1 n k ok rc=0
  for n in "${MINE[@]}"; do
    k="$kit/cap.$n"
    if [ ! -f "$k/saved" ]; then
      [ -e "$k/installing" ] || continue  # the install never started: nothing of this node's was touched
      rc=1; PAY_HELD+=("$n"); echo "pay-hold: $n"
      echo "lab.sh: $n's capsules install began but its snapshot in $k is not whole: $n is not started" >&2
      continue
    fi
    ok=1
    # A snapshot says for each half whether it held a copy or none; one that says neither is not whole.
    { [ -d "$k/installed" ] || [ -e "$k/installed.absent" ]; } && { [ -d "$k/meta" ] || [ -e "$k/meta.absent" ]; } || ok=0
    [ "$ok" = 0 ] || pay_quiet "$n" || ok=0
    if [ "$ok" = 1 ]; then
      rm -rf "$(cap_inst "$n")" "$(cap_meta "$n")" || ok=0
      if [ -d "$k/installed" ]; then mkdir -p "$(dirname "$(cap_inst "$n")")" && cp -a "$k/installed" "$(cap_inst "$n")" || ok=0; fi
      if [ -d "$k/meta" ]; then mkdir -p "$(dirname "$(cap_meta "$n")")" && cp -a "$k/meta" "$(cap_meta "$n")" || ok=0; fi
    fi
    if [ "$ok" = 0 ]; then
      rc=1; PAY_HELD+=("$n"); echo "pay-hold: $n"
      echo "lab.sh: cannot restore $n's capsules install from $k: $n is not started" >&2
    else
      echo "roll: $n's capsules install restored from $k"
    fi
  done
  return "$rc"
}
# roll_pay_install KIT STAGED_DIR: on this host's stopped paying nodes, keep each one's plugin and ledger in the kit, then install the
# staged archive. A node that already has the staged package (pay_current) is left alone.
roll_pay_install() {
  local kit=$1 D=$2 n k f ver
  [ "$PAY_PLUGIN" = pay-lightning ] && [ -f "$D/pay-lightning.tar.gz" ] || return 0
  ver=$(sed -n 's/^version *= *"\(.*\)"$/\1/p' "$D/pay-lightning/plugin.toml" | head -n 1)
  [ -n "$ver" ] || { echo "lab.sh: $D/pay-lightning/plugin.toml names no version" >&2; return 1; }
  for n in "${MINE[@]}"; do
    pays "$n" || continue
    if pay_current "$n" "$D" "$ver"; then echo "roll: $n already has the staged pay-lightning package: not reinstalled"; continue; fi
    pay_quiet "$n" || return 1
    k="$kit/pay.$n"
    rm -rf "$k" && mkdir -p "$k/ledger" && chmod 700 "$k" || return 1
    cp -a "$(pay_inst "$n")" "$k/installed" || return 1
    if [ -d "$(pay_meta "$n")" ]; then cp -a "$(pay_meta "$n")" "$k/meta" || return 1; else : > "$k/meta.absent"; fi
    for f in "${PAY_LEDGER_FILES[@]}"; do
      [ ! -e "$(pay_ledger "$n")/$f" ] || cp -p "$(pay_ledger "$n")/$f" "$k/ledger/$f" || return 1
    done
    : > "$k/saved" || return 1  # the snapshot is whole: only now may the install change anything
    echo "roll: $n's pay-lightning install and ledger kept in $k"
    HOME=$(home_of "$n") MESH_LLM_NO_DEFAULT_PLUGINS=1 "$D/mesh-llm" plugins install --name pay-lightning --version "$ver" \
      --archive "$D/pay-lightning.tar.gz" > "$k/install.log" 2>&1 \
      && HOME=$(home_of "$n") "$D/mesh-llm" plugins enable pay-lightning >> "$k/install.log" 2>&1 \
      || { echo "lab.sh: cannot install the staged pay-lightning for $n (see $k/install.log)" >&2; return 1; }
    echo "roll: $n: pay-lightning $ver installed"
  done
}
# roll_pay_restore KIT: put back each kept plugin and ledger (nodes stopped). A ledger the newer plugin changed is kept beside the
# snapshot as ledger.after: what it did between its start and the rollback (a migration, a settlement) is not known here. Such a node,
# and one whose restore failed, is held: named on stdout (`pay-hold: NODE`, which the driver also reads from the second host's
# roll-restore) and not started by this rollback, whose non-zero result ends the roll with exit 3; live_daily then keeps its LIVE_RUN
# lock, so no later run starts on the lab before a person has compared the two ledgers. A kit that already holds ledger.after (the
# restore run again) holds the node the same way.
roll_pay_restore() {
  local kit=$1 n k f ok rc=0 moved
  for n in "${MINE[@]}"; do
    k="$kit/pay.$n"
    [ -f "$k/saved" ] || continue
    if [ -e "$k/ledger.after" ]; then
      rc=1; PAY_HELD+=("$n"); echo "pay-hold: $n"
      echo "lab.sh: $n's ledger is already kept for a person in $k/ledger.after: $n is left as it is and not started" >&2
      continue
    fi
    ok=1 moved=0
    pay_quiet "$n" || ok=0
    if [ "$ok" = 1 ]; then
      for f in "${PAY_LEDGER_FILES[@]}"; do
        if [ -e "$(pay_ledger "$n")/$f" ] || [ -e "$k/ledger/$f" ]; then
          { [ -e "$(pay_ledger "$n")/$f" ] && [ -e "$k/ledger/$f" ] && cmp -s "$(pay_ledger "$n")/$f" "$k/ledger/$f"; } || moved=1
        fi
      done
      if [ "$moved" = 1 ]; then
        mkdir -p "$k/ledger.after" || ok=0
        for f in "${PAY_LEDGER_FILES[@]}"; do [ ! -e "$(pay_ledger "$n")/$f" ] || cp -p "$(pay_ledger "$n")/$f" "$k/ledger.after/$f" || ok=0; done
      fi
    fi
    if [ "$ok" = 1 ]; then
      rm -rf "$(pay_inst "$n")" && cp -a "$k/installed" "$(pay_inst "$n")" || ok=0
      if [ -d "$k/meta" ]; then rm -rf "$(pay_meta "$n")" && cp -a "$k/meta" "$(pay_meta "$n")" || ok=0; else rm -rf "$(pay_meta "$n")" || ok=0; fi
      for f in "${PAY_LEDGER_FILES[@]}"; do
        if [ -e "$k/ledger/$f" ]; then cp -p "$k/ledger/$f" "$(pay_ledger "$n")/$f" || ok=0; else rm -f "$(pay_ledger "$n")/$f" || ok=0; fi
      done
    fi
    if [ "$ok" = 0 ]; then
      rc=1; PAY_HELD+=("$n"); echo "pay-hold: $n"
      echo "lab.sh: cannot restore $n's pay-lightning and ledger from $k: $n is not started" >&2
    elif [ "$moved" = 1 ]; then
      rc=1; PAY_HELD+=("$n"); echo "pay-hold: $n"
      echo "lab.sh: $n's ledger was restored from the snapshot in $k/ledger; the newer plugin's ledger is kept in $k/ledger.after: a person must compare them; $n is not started" >&2
    else
      echo "roll: $n's pay-lightning and ledger restored from $k"
    fi
  done
  return "$rc"
}
# What a roll keeps of this host's nodes: launcher, config, build mark, and (driver) build.json, the served model name and the
# invite token's sha256 (never the token). The old binaries must exist: they are what a rollback starts.
roll_save_files() { # KIT
  local kit=$1 n b r c sha
  mkdir -p "$(roll_dir)" "$kit" && chmod 700 "$(roll_dir)" "$kit"
  for n in "${MINE[@]}"; do
    [ -s "$LAB_DIR/run/$n.sh" ] && [ -s "$(home_of "$n")/config.toml" ] || die "roll: $n has no saved launcher and config.toml: it was not started by lab.sh start"
    { read -r b; read -r r; read -r c; } < <(roll_paths "$n") || die "roll: cannot read $n's build paths from its launcher and config"
    [ -x "$b" ] && [ -x "$c" ] && { [ "$r" = - ] || [ -d "$r" ]; } || die "roll: $n's current build is gone ($b, $r, $c): a rollback could not start it"
    cp -p "$LAB_DIR/run/$n.sh" "$kit/$n.sh" && cp -p "$(home_of "$n")/config.toml" "$kit/$n.config.toml" || die "roll: cannot save $n's files"
    [ ! -f "$LAB_DIR/run/$n.build.json" ] || cp -p "$LAB_DIR/run/$n.build.json" "$kit/$n.build.json"
    printf '%s\n%s\n%s\n' "$b" "$r" "$c" > "$kit/$n.old.paths"
    { sha256sum < "$b" | cut -d' ' -f1; sha256sum < "$c" | cut -d' ' -f1; } > "$kit/$n.old.sha"
  done
  if [ "${#ONLY[@]}" = 0 ]; then
    if [ -f "$LAB_DIR/build.json" ]; then cp -p "$LAB_DIR/build.json" "$kit/build.json"; else : > "$kit/build.json.absent"; fi
    [ ! -f "$LAB_DIR/run/model-name" ] || cp -p "$LAB_DIR/run/model-name" "$kit/model-name"
    sha256sum < "$(token_file)" | cut -d' ' -f1 > "$kit/token.sha256"
  fi
}
roll_restore_files() { # KIT: every node is tried; fails when any copy failed
  local kit=$1 n rc=0
  for n in "${MINE[@]}"; do
    { cp -p "$kit/$n.sh" "$LAB_DIR/run/$n.sh" && cp -p "$kit/$n.config.toml" "$(home_of "$n")/config.toml"; } || { echo "lab.sh: cannot restore $n's launcher and config from $kit" >&2; rc=1; continue; }
    if [ -f "$kit/$n.build.json" ]; then cp -p "$kit/$n.build.json" "$LAB_DIR/run/$n.build.json" || rc=1; fi
  done
  roll_pay_restore "$kit" || rc=1
  roll_cap_restore "$kit" || rc=1
  if [ "${#ONLY[@]}" = 0 ]; then
    if [ -f "$kit/build.json" ]; then cp -p "$kit/build.json" "$LAB_DIR/build.json" || rc=1; else rm -f "$LAB_DIR/build.json"; fi
    if [ -f "$kit/model-name" ]; then cp -p "$kit/model-name" "$LAB_DIR/run/model-name" || rc=1; fi
  fi
  return "$rc"
}
roll_apply_files() { # STAGED_DIR
  local n
  for n in "${MINE[@]}"; do
    python3 -B "$ROOT/lab/roll.py" apply --launcher "$LAB_DIR/run/$n.sh" --config "$(home_of "$n")/config.toml" \
      --mesh "$1/mesh-llm" --runtime "$1/native-runtimes" --capsules "$(cap_cmd "$n")" || return 1
  done
}
# The second host's verbs (loop-lab-remote): save its nodes' files, point them at the staged dir, put the saved files back, start one saved launcher.
roll_kit_id() { [[ ${1:-} =~ ^[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9._-]+$ ]] || die "roll: not a kit id: ${1:-}"; }
roll_only() { [ "${#ONLY[@]}" -gt 0 ] || die "$1 runs on the second host (LAB_ONLY)"; }
# roll-save KIT DIR MARKER_SHA256: also the second host's staged dir must be the driver's, byte for byte (its marker is the sha256 of every file), before anything is stopped.
cmd_roll_save() {
  roll_only roll-save; roll_kit_id "${1:-}"
  local d=${2:-}
  [[ $d =~ ^/[A-Za-z0-9._/-]+$ ]] && [[ ${3:-} =~ ^[0-9a-f]{64}$ ]] || die "roll-save: needs a plain staged dir path and the marker's sha256"
  [ -f "$d/.asg-lab-rebuild" ] && [ "$(stage_marker "$d")" = "$(cat "$d/.asg-lab-rebuild")" ] || die "roll-save: $d is missing here or does not match its marker: run lab.sh stage here first"
  [ "$(sha256sum < "$d/.asg-lab-rebuild" | cut -d' ' -f1)" = "$3" ] || die "roll-save: $d here is not the driver's build (its marker differs)"
  [ -x "$d/mesh-llm" ] && [ -x "$d/capsules" ] && [ -d "$d/native-runtimes" ] || die "roll-save: $d lacks mesh-llm, capsules or native-runtimes"
  roll_save_files "$(roll_dir)/$1"; echo "roll-save: ${MINE[*]} saved in $(roll_dir)/$1"
}
cmd_roll_apply() {
  roll_only roll-apply; roll_kit_id "${1:-}"; [ -f "$(roll_dir)/$1/${MINE[0]}.sh" ] || die "roll-apply: no kit $1 here"
  roll_pay_install "$(roll_dir)/$1" "${2:-}" || die "roll-apply: cannot install the staged pay-lightning on ${MINE[*]}"
  MESH_LLM_BIN="${2:-}/mesh-llm"
  roll_cap_install "$(roll_dir)/$1" "${2:-}" || die "roll-apply: cannot install the staged capsules on ${MINE[*]}"
  CAPSULES_BIN="${2:-}/capsules"; roll_apply_files "${2:-}" || die "roll-apply: cannot point ${MINE[*]} at ${2:-}"; echo "roll-apply: ${MINE[*]} point at ${2:-}"
}
cmd_roll_restore() {
  roll_only roll-restore; roll_kit_id "${1:-}"; roll_restore_files "$(roll_dir)/$1" || die "roll-restore: cannot restore from kit $1"
  echo "roll-restore: ${MINE[*]} restored from kit $1"
}
cmd_node_launch() { # NAME: the saved launcher, as `start` would run it (mark the plugin build first)
  local n=${1:-}
  [ "${#ONLY[@]}" -gt 0 ] && in_list "$n" "${ONLY[@]}" || die "node-launch: $n is not one of this host's nodes (LAB_ONLY)"
  local b r c; { read -r b; read -r r; read -r c; } < <(roll_paths "$n") || die "node-launch: cannot read $n's launcher"
  CAPSULES_BIN=$c; run mkdir -p "$LAB_DIR/run" "$LAB_DIR/logs"
  launch_saved "$n"
}
launch_saved() { # NAME
  local p n=$1
  for p in "$(api_port "$n")" "$(console_port "$n")" "$(bind_port "$n")"; do
    [ "$DRY" = 1 ] || port_free "$p" || die "port $p is in use: $n is not stopped"
  done
  run rm -f "$(pidfile "$n")"
  mark_build "$n"
  launch_window "$n"
}
# Waits after one node is up, as `start` makes them for its joined nodes.
roll_wait_node() { # NAME
  local n=$1
  if serves_model "$n"; then wait_for 600 "$n has loaded the model itself" node_ready "$n" || return 1; fi
  [ "$n" = lab-1 ] || wait_for 300 "$n can route to lab-1's model" routes_model "$n" || return 1
}
roll_start_nodes() {
  local n state want_sha got
  STARTED=()
  want_sha=$(cat "$ROLL_KIT/token.sha256")
  for n in "${NODES[@]}"; do
    roll_step "start $n"
    if is_remote "$n"; then rcmd node-launch "$n" || die "$n did not start on $REMOTE_SSH"; else launch_saved "$n"; fi
    if [ "$n" = lab-1 ]; then
      wait_for 600 "lab-1 has loaded the model" model_ready || return 1
      # The same mesh: lab-1 restarted under its own key reports the invite token the others hold. Another token is a new mesh.
      got=$(curl -fsS "$(console lab-1)/api/status" | json_field token | tr -d '\n' | sha256sum | cut -d' ' -f1) || return 1
      local have; have=$(sha256sum < "$(token_file)" | cut -d' ' -f1)
      [ "$have" = "$want_sha" ] || die "roll: the invite token file changed during the roll"
      [ "$got" = "$(tr -d '\n' < "$(token_file)" | sha256sum | cut -d' ' -f1)" ] || die "roll: lab-1 restarted with a different invite token: that is a new mesh"
      route_name_from_lab1 || die "roll: lab-1 lists no model"
    fi
    roll_wait_node "$n" || return 1
  done
  for n in "${NODES[@]}"; do
    state=$(curl -fsS "$(console "$n")/api/status" | json_field publication_state) || return 1
    [ "$state" = private ] || die "roll: $n reports publication_state=${state:-absent}, not private"
  done
  for n in "${NODES[@]}"; do wait_for 120 "$n's plugin knows its node id" knows_own_id "$n" || return 1; done
  for n in "${NODES[@]}"; do wait_for 300 "$n's host announces the other nodes' plugin keys" keys_announced "$n" || return 1; done
  sleep "$KEY_SETTLE"
}
roll_restore_policies() { # FILE_DIR
  local n
  for n in "${ROLL_PAY[@]+"${ROLL_PAY[@]}"}"; do
    roll_step "restore $n's pay-lightning policy"
    pay_policy_restore "$n" "$1/policy.$n.json" || die "roll: cannot restore $n's pay-lightning policy and read it back"
  done
}
roll_proof() {
  # Subshells: cmd_check ends in `exit 1` when the build is not the pinned one.
  roll_step "lab.sh check"; (cmd_check) || die "roll: lab.sh check fails on the rolled lab"
  roll_step "lab.sh running"; (cmd_running) || die "roll: lab.sh running fails on the rolled lab"
  roll_step "the capsules web UI on every node"; roll_web_ui || die "roll: a node's capsules web UI is not ready"
}
# roll_web_ui: each node's host reports the capsules plugin's web UI ready and serves its bundle entry script from the installed asset root (loop#652).
# The lab nodes run --headless, which answers every UI route (/plugins/capsules/evidence included) 404 by design, so the proof reads the plugin asset
# route /api/plugins/capsules/web-ui/assets/<entry_script>, which a node without a valid installed asset root cannot serve.
roll_web_ui() {
  local n body code rc=0
  for n in "${NODES[@]}"; do
    body=$(curl -fsS --max-time 30 "$(console "$n")/api/plugins") || { echo "lab.sh: $n: /api/plugins does not answer" >&2; rc=1; continue; }
    printf '%s' "$body" | python3 -B -c '
import json, sys
def find(v):
    if isinstance(v, dict):
        if v.get("name") == "capsules" and isinstance(v.get("web_ui"), dict):
            return v["web_ui"]
        v = list(v.values())
    if isinstance(v, list):
        for c in v:
            r = find(c)
            if r is not None:
                return r
w = find(json.load(sys.stdin))
if not (w and w.get("state") == "ready" and w.get("available") is not False):
    sys.exit("lab.sh: %s: the capsules web UI is not ready: %s" % (sys.argv[1], json.dumps(w)))' "$n" || rc=1
    code=$(curl -sS --max-time 30 -o /dev/null -w '%{http_code}' "$(console "$n")/api/plugins/capsules/web-ui/assets/register-mesh-plugin-ui.js") || code=""
    [ "$code" = 200 ] || { echo "lab.sh: $n: the capsules web UI entry script answers ${code:-nothing}, not 200" >&2; rc=1; }
  done
  return "$rc"
}
# The EXIT trap, armed before the first change: any exit with the roll not done rolls every node back.
roll_exit() {
  local rc=$?
  trap - EXIT
  set +e
  [ "$ROLL_STATE" = done ] && exit 0
  [ "$ROLL_STATE" = pre ] && exit "$rc"
  # A refusal in the gate touched nothing: the kit it began is dropped.
  [ "$ROLL_STATE" = gate ] && { rm -rf "$ROLL_KIT"; exit "$rc"; }
  local why="${LAST_ERR:-exit $rc}" bad=0 n
  echo "lab.sh: roll FAILED at '$ROLL_STEP': $why" >&2
  echo "lab.sh: rolling every node back to the build and policy recorded in $ROLL_KIT" >&2
  ROLL_STATE=rolling-back
  # Each host and each node is recovered on its own: one failure marks the rollback incomplete but never stops the others.
  local remote_ok=1
  stop_nodes
  roll_restore_files "$ROLL_KIT" || bad=1
  if [ "${#REMOTE[@]}" -gt 0 ]; then
    rcmd stop || { echo "lab.sh: ROLLBACK: cannot stop ${REMOTE[*]} on $REMOTE_SSH" >&2; bad=1; remote_ok=0; }
    # A failed restore on the second host still lets its other nodes start; `running` names what is wrong.
    local held
    if [ "$remote_ok" = 1 ]; then
      # Fail closed: when the second host's restore did not report success (a failure, or a connection lost before its answer), none of
      # its paying nodes is started, since one of them may sit on a restored snapshot its newer plugin had moved past.
      if ! held=$(rcmd roll-restore "$(basename "$ROLL_KIT")"); then
        echo "lab.sh: ROLLBACK: cannot restore all of ${REMOTE[*]}'s files on $REMOTE_SSH: its nodes are not started" >&2; bad=1
        for n in "${REMOTE[@]}"; do PAY_HELD+=("$n"); done
      fi
      printf '%s\n' "$held" | grep -v '^pay-hold: ' || true
      for n in $(printf '%s\n' "$held" | sed -n 's/^pay-hold: //p'); do PAY_HELD+=("$n"); done
    fi
  fi
  STARTED=()
  local up
  for n in "${NODES[@]}"; do
    up=1
    if is_remote "$n"; then
      { [ "$remote_ok" = 1 ] && ! in_list "$n" "${PAY_HELD[@]+"${PAY_HELD[@]}"}" && rcmd node-launch "$n"; } || up=0
    elif in_list "$n" "${PAY_HELD[@]+"${PAY_HELD[@]}"}"; then
      up=0
    else
      local b r c; { read -r b; read -r r; read -r c; } < <(roll_paths "$n"); CAPSULES_BIN=$c
      launch_saved "$n" || up=0
    fi
    # A node that did not launch (one held by roll_pay_restore, say) is not waited on: the others still come back.
    [ "$up" = 1 ] || { bad=1; continue; }
    [ "$n" != lab-1 ] || { wait_for 600 "lab-1 (old build) has loaded the model" model_ready && route_name_from_lab1; } || bad=1
    roll_wait_node "$n" || bad=1
  done
  for n in "${NODES[@]}"; do node_up "$n" || { echo "lab.sh: ROLLBACK: $n's console does not answer" >&2; bad=1; }; done
  for n in "${ROLL_PAY[@]+"${ROLL_PAY[@]}"}"; do pay_policy_restore "$n" "$ROLL_KIT/policy.$n.json" || { echo "lab.sh: ROLLBACK: $n's policy" >&2; bad=1; }; done
  # The old bytes, on both hosts: `running` against the sha256 values recorded in the kit before the stop (the same bytes on both hosts, as
  # `running` already assumes; a binary replaced since then is not certified), so a node whose plugin did not come back is named.
  local om oc; om=$(sed -n 1p "$ROLL_KIT/lab-1.old.paths") oc=$(sed -n 3p "$ROLL_KIT/lab-1.old.paths")
  local op=""; [ ! -f "$ROLL_KIT/pay.old.sha" ] || op=$(cat "$ROLL_KIT/pay.old.sha")
  (MESH_LLM_BIN=$om CAPSULES_BIN=$oc LAB_EXPECT_PAY_SHA256=$op LAB_EXPECT_MESH_SHA256=$(sed -n 1p "$ROLL_KIT/lab-1.old.sha") LAB_EXPECT_CAPSULES_SHA256=$(sed -n 2p "$ROLL_KIT/lab-1.old.sha") cmd_running) || { echo "lab.sh: ROLLBACK: not every node runs its recorded build" >&2; bad=1; }
  echo "$ROLL_STATE: failed at '$ROLL_STEP': $why" > "$ROLL_KIT/state"
  if [ "$ROLL_ENV_TOUCHED" = 1 ]; then
    echo "lab.sh: the live env file WAS repointed and is NOT restored; repoint printed its rollback line in $ROLL_REPOINT_OUT. Restore it by hand." >&2
    bad=1
  fi
  if [ "$bad" = 1 ]; then echo "lab.sh: ROLL ROLLBACK INCOMPLETE: a person must look (kit $ROLL_KIT)" >&2; exit 3; fi
  echo "lab.sh: rolled back: every node runs its recorded build with its recorded policy" >&2
  exit 1
}
cmd_roll() {
  local D=${1:-} envfile=${2:-} n mesh_sha cap_sha repoint=${ASG_LIVE_ENV:-asg-live-env}
  [ -n "$D" ] && [ -n "$envfile" ] || die "usage: lab.sh [--dry-run] roll <staged-dir> <live env file>"
  [ "${#ONLY[@]}" = 0 ] || die "roll runs on the driver host, not with LAB_ONLY"
  D=${D%/}
  [[ $D =~ ^/[A-Za-z0-9._/-]+$ ]] || die "roll: the staged dir must be an absolute path of [A-Za-z0-9._/-] (it is sent to the second host as a word)"
  [[ $envfile =~ ^[A-Za-z0-9._/-]+$ ]] || die "roll: the live env file must be a plain file name or path of [A-Za-z0-9._/-]"
  local kitid; kitid="$(date -u +%Y%m%dT%H%M%SZ)-$(basename "$D")"
  [[ $kitid =~ ^[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9._-]+$ ]] || die "roll: the staged dir's name has characters a kit name cannot hold"
  ROLL_KIT="$(roll_dir)/$kitid"
  ROLL_PAY=(); [ "$PAY_PLUGIN" = pay-lightning ] && ROLL_PAY=("${PAYS[@]+"${PAYS[@]}"}")
  if [ "$DRY" = 1 ]; then
    export MESH_LLM_BIN="$D/mesh-llm" MESH_LLM_RUNTIME="$D/native-runtimes" CAPSULES_BIN="$D/capsules"
    echo "roll: the plan, nothing is run, written or started"
    echo "  verify $D against its marker .asg-lab-rebuild; mesh-llm, capsules, native-runtimes, mesh-llm.commit, capsules.commit"
    echo "  MESH_LLM_BIN=$D/mesh-llm MESH_LLM_RUNTIME=$D/native-runtimes CAPSULES_BIN=$D/capsules MESH_LLM_SRC and CAPSULES_SRC from ${D%/*}/src/<name>-<commit>"
    echo "  every node must answer its console, and ${NODES[*]} must have a saved launcher and config (a mismatch refuses the roll)"
    echo "  the invite token $(token_file) must exist; its sha256 is recorded in the kit, never the token"
    for n in "${ROLL_PAY[@]+"${ROLL_PAY[@]}"}"; do say curl -fsS -X POST "$(console "$n")/api/plugins/pay-lightning/tools/control" -d '{"command":"policy"}'; done
    echo "  lab.sh check (the candidate gate; $LAB_DIR/build.json is saved first and put back on a failure)"
    echo "  kit $ROLL_KIT (launchers, configs, build marks, build.json, model-name, token sha256, policies; mode 700)"
    [ "${#REMOTE[@]}" = 0 ] || { cmd_put_src; rcmd roll-save "$kitid" "$D" "<marker sha256>"; }
    for n in "${MINE[@]}"; do say kill -TERM "<pid in $(pidfile "$n")>"; done
    [ "${#REMOTE[@]}" = 0 ] || rcmd stop
    echo "  (the witness, the relay and the tunnel are not touched)"
    has_row pay-lightning && echo "  each stopped paying node (${PAYS[*]-}): keep its pay-lightning install and ledger in the kit, then mesh-llm plugins install --archive $D/pay-lightning.tar.gz (not when it already runs that binary)"
    for n in "${MINE[@]}"; do echo "  $n (stopped): keep its installed capsules package in the kit, then mesh-llm plugins install --name capsules --archive $D/capsules-*.tar.gz (not when that package is already installed)"; done
    for n in "${MINE[@]}"; do echo "  rewrite $LAB_DIR/run/$n.sh and $(home_of "$n")/config.toml: build paths only (the capsules command is the node's installed copy, $(cap_cmd "$n"))"; done
    [ "${#REMOTE[@]}" = 0 ] || rcmd roll-apply "$kitid" "$D"
    for n in "${NODES[@]}"; do
      if is_remote "$n"; then rcmd node-launch "$n"; else launch_saved "$n"; fi
      [ "$n" != lab-1 ] || echo "  lab-1's invite token must hash to the recorded sha256: the same mesh"
      wait_for 600 "$n is up on the staged build" node_up "$n"
    done
    for n in "${ROLL_PAY[@]+"${ROLL_PAY[@]}"}"; do say curl -fsS -X POST "$(console "$n")/api/plugins/pay-lightning/tools/control" -d '{"command":"policy","value":<recorded mode and daily_budget_msat>}'; echo "  (then read $n's policy back and compare)"; done
    cmd_check; cmd_running
    say "$repoint" repoint "$envfile"
    cmd_check; cmd_running
    echo "  on any failure after the first change: stop the nodes, put the kit's files back, start them, restore the policies, exit 1 (3 if that fails too)"
    return 0
  fi
  # --- the gate: nothing has been touched yet; a failure here is exit 2 ---
  [ -f "$D/.asg-lab-rebuild" ] || die "roll: $D has no marker: it is not a staged build (lab.sh stage)"
  [ "$(stage_marker "$D")" = "$(cat "$D/.asg-lab-rebuild")" ] || die "roll: $D does not match its marker"
  [ -x "$D/mesh-llm" ] && [ -x "$D/capsules" ] && [ -d "$D/native-runtimes" ] || die "roll: $D lacks mesh-llm, capsules or native-runtimes"
  cap_archive "$D" > /dev/null || die "roll: $D holds no usable capsules package: stage it again"
  mesh_sha=$(tr -d '[:space:]' < "$D/mesh-llm.commit" 2> /dev/null) cap_sha=$(tr -d '[:space:]' < "$D/capsules.commit" 2> /dev/null)
  is_sha "$mesh_sha" && is_sha "$cap_sha" || die "roll: $D has no mesh-llm.commit and capsules.commit stamps"
  # The lab as it runs now, before this roll points anything at D: the pre-roll `running` below and the rollback's proof read these.
  local old_mesh=${MESH_LLM_BIN:-} old_cap=${CAPSULES_BIN:-} old_pay=${PAY_LIGHTNING_BIN:-} pay_sha=""
  export MESH_LLM_BIN="$D/mesh-llm" MESH_LLM_RUNTIME="$D/native-runtimes" CAPSULES_BIN="$D/capsules"
  export MESH_LLM_SRC="${D%/*}/src/mesh-llm-$mesh_sha" CAPSULES_SRC="${D%/*}/src/capsules-$cap_sha"
  [ -d "$MESH_LLM_SRC" ] && [ -d "$CAPSULES_SRC" ] || die "roll: the source trees $MESH_LLM_SRC and $CAPSULES_SRC are not beside $D"
  local keys="MESH_LLM_BIN MESH_LLM_RUNTIME MESH_LLM_SRC CAPSULES_BIN CAPSULES_SRC"
  # A lock with a pay-lightning row: the staged dir carries the plugin (stage), and check reads it from these (loop#565).
  if has_row pay-lightning; then
    pay_sha=$(tr -d '[:space:]' < "$D/pay-lightning/pay-lightning.commit" 2> /dev/null) || pay_sha=""
    [ -x "$D/pay-lightning/pay-lightning" ] && [ -f "$D/pay-lightning.tar.gz" ] && [ -f "$D/pay-lightning/plugin.toml" ] && is_sha "$pay_sha" \
      || die "roll: versions.lock has a pay-lightning row but $D holds no staged pay-lightning (pay-lightning.tar.gz, pay-lightning/ and its .commit stamp): stage it again"
    export PAY_LIGHTNING_BIN="$D/pay-lightning/pay-lightning" PAY_LIGHTNING_ARCHIVE="$D/pay-lightning.tar.gz" PAY_LIGHTNING_SRC="${D%/*}/src/pay-lightning-$pay_sha"
    PAY_LIGHTNING_SHA256=$(sha256sum < "$D/pay-lightning.tar.gz" | cut -d' ' -f1); export PAY_LIGHTNING_SHA256  # what lab-wallet-setup.sh checks the archive against
    [ -d "$PAY_LIGHTNING_SRC" ] || die "roll: the source tree $PAY_LIGHTNING_SRC is not beside $D"
    keys="$keys PAY_LIGHTNING_BIN PAY_LIGHTNING_ARCHIVE PAY_LIGHTNING_SHA256 PAY_LIGHTNING_SRC"
  fi
  command -v "$repoint" > /dev/null 2>&1 || die "roll: $repoint is not found (asg-agent-team-ethan bin/asg-live-env; ASG_LIVE_ENV names another path)"
  ensure_tunnel || die "the remote nodes are not reachable"
  for n in lab-1 lab-2 lab-3 lab-4; do
    if ! is_remote "$n" && [ -e "$LAB_DIR/run/$n.sh" ]; then in_list "$n" "${NODES[@]}" || die "roll: $n has a saved launcher but is not in this lab's nodes (LAB_TWINS?): refusing a roll that would leave it behind"; fi
  done
  for n in "${MINE[@]}"; do [ -e "$LAB_DIR/run/$n.sh" ] || die "roll: $n has no saved launcher: it never ran here"; done
  for n in "${NODES[@]}"; do node_up "$n" || die "roll: $n's console does not answer: every node must be up before a roll"; done
  [ -s "$(token_file)" ] || die "roll: no invite token at $(token_file)"
  mkdir -p "$(roll_dir)" && chmod 700 "$(roll_dir)"
  mkdir "$ROLL_KIT" 2> /dev/null && chmod 700 "$ROLL_KIT" || die "roll: cannot make the kit $ROLL_KIT"
  ROLL_STATE=gate
  trap roll_exit EXIT
  roll_save_files "$ROLL_KIT"
  if [ "${#REMOTE[@]}" -gt 0 ]; then
    cmd_put_src  # the second host runs this tree's lab.sh for the roll verbs, and `running` compares it with this one
    rcmd roll-save "$kitid" "$D" "$(sha256sum < "$D/.asg-lab-rebuild" | cut -d' ' -f1)" || die "roll: cannot save ${REMOTE[*]}'s files on $REMOTE_SSH"
  fi
  # Every node runs the build the rollback would return to, on both hosts (after put-src: the second host's `running` compares its
  # lab.sh with this one), and every paying node one pay-lightning: its sha256 is what the rollback's proof expects again.
  roll_step "lab.sh running on the current build"
  (MESH_LLM_BIN=$old_mesh CAPSULES_BIN=$old_cap PAY_LIGHTNING_BIN=$old_pay cmd_running) || die "roll: the lab does not run its current build cleanly (lab.sh running): not rolling"
  if [ "${#ROLL_PAY[@]}" -gt 0 ]; then sha256sum < "$old_pay" | cut -d' ' -f1 > "$ROLL_KIT/pay.old.sha" || die "roll: cannot read the current PAY_LIGHTNING_BIN"; fi
  for n in "${ROLL_PAY[@]+"${ROLL_PAY[@]}"}"; do
    pay_policy_read "$n" > "$ROLL_KIT/policy.$n.json" || die "roll: cannot read $n's pay-lightning policy: not rolling"
    echo "$n: recorded policy $(cat "$ROLL_KIT/policy.$n.json")"
  done
  echo saved > "$ROLL_KIT/state"
  ensure_deps
  roll_step "candidate gate: lab.sh check on $D"
  (cmd_check) || { roll_restore_files "$ROLL_KIT" 2> /dev/null; die "roll: the staged build fails lab.sh check: not rolling"; }
  # --- from here every failure rolls back ---
  ROLL_STATE=touched
  roll_step "stop the nodes"
  [ "${#REMOTE[@]}" = 0 ] || ROLL_REMOTE_TOUCHED=1
  stop_nodes
  [ "${#REMOTE[@]}" = 0 ] || rcmd stop || die "roll: cannot stop ${REMOTE[*]} on $REMOTE_SSH"
  roll_step "install the staged pay-lightning on this host's paying nodes"
  roll_pay_install "$ROLL_KIT" "$D" || die "roll: cannot install the staged pay-lightning"
  roll_step "install the staged capsules package on this host's nodes"
  roll_cap_install "$ROLL_KIT" "$D" || die "roll: cannot install the staged capsules package"
  roll_step "point the nodes at $D"
  roll_apply_files "$D" || die "roll: cannot rewrite the nodes' launchers and configs"
  [ "${#REMOTE[@]}" = 0 ] || rcmd roll-apply "$kitid" "$D" || die "roll: cannot point ${REMOTE[*]} at $D"
  roll_start_nodes
  roll_restore_policies "$ROLL_KIT"
  refresh_mirror
  roll_proof
  roll_step "asg-live-env repoint $envfile"
  ROLL_REPOINT_OUT="$ROLL_KIT/repoint.out"
  if LAB_REPOINT_KEYS=$keys "$repoint" repoint "$envfile" > "$ROLL_REPOINT_OUT" 2>&1; then ROLL_ENV_TOUCHED=1; else
    grep -q 'rollback: mv' "$ROLL_REPOINT_OUT" && ROLL_ENV_TOUCHED=1
    cat "$ROLL_REPOINT_OUT" >&2; die "roll: asg-live-env repoint failed"
  fi
  cat "$ROLL_REPOINT_OUT"
  roll_proof
  echo done > "$ROLL_KIT/state"
  ROLL_STATE=done
  # Stage retention (loop#641): the roll is done, so a failure here is only logged.
  (cmd_prune_stage "$D" "$ROLL_KIT" "$envfile") || echo "lab.sh: prune-stage failed (the roll itself succeeded)" >&2
  echo "roll: rolled onto $D (kit $ROLL_KIT); check, running and repoint passed"
}

# The second host's nodes are reached through the ssh session, and the steps read their ledgers from a fresh mirror.
case "$cmd" in
  put-src | put-staged | start | roll | exchange | bind | commitments | bundles | twins | loop | ask | admit | deal | settle | dispute | refresh-mirror)
    ensure_tunnel || die "the remote nodes are not reachable" ;;
  status | join | witness) ensure_tunnel || true ;;  # driver-side files only; status says what it cannot reach
esac
case "$cmd" in
  admit | deal | settle | dispute | ask | loop | bundles | twins) refresh_mirror ;;
esac
case "$cmd" in
  node-start | node-id | mirror | config-digest | node-launch) "cmd_$(printf %s "$cmd" | tr - _)" "${2:-}" ;;
  roll-save | roll-apply | roll-restore) "cmd_$(printf %s "$cmd" | tr - _)" "${2:-}" "${3:-}" "${4:-}" ;;
  roll) cmd_roll "${2:-}" "${3:-}" ;;
  prune-stage) cmd_prune_stage "${2:-}" "${3:-}" "${4:-}" "${@:5}" ;;
  refresh-mirror) refresh_mirror "${2:-}" ;;
  guard-moved) is_remote "${2:-}" || die "guard-moved: ${2:-} is not in LAB_REMOTE_NODES"; guard_moved "$2"; echo "guard-moved: $2 may start on $REMOTE_SSH" ;;
  stage | check | running | tools | start | status | exchange | join | witness | relay | bind | entries | commitments | loop | admit | deal | bundles | settle | twins | dispute | ask | pack | stop | all) "cmd_$cmd" ;;
  judge-key) cmd_judge_key ;;
  prune-caches) cmd_prune_caches "${@:2}" ;;
  put-src) cmd_put_src ;;
  put-staged) cmd_put_staged "${2:-}" ;;
  *) sed -n '6p' "$0" | sed 's/^#   //' >&2; exit 2 ;;
esac
