# Step 12 Join, live: the plugin's own join and doctor --probe

On the live population (probe backend `reporter`), step 12 asks each node
checkpoints and history_card/1 through the daily reporter's ask. For each node
whose own console the run holds (`--node-console NAME=URL`, or
`LOOP_NODE_CONSOLES`; the self node's is `--console`), it also calls the
pinned capsules plugin's own tools on that console. That console must first
answer as the node named (its `commitment` tool names the node's id): `join`
is a write, so it is never sent to another node.

## The calls, in order

1. `doctor {"probe": true}` (kept as `doctor-probe.json`). The plugin asks
   its own responder checkpoints, then history_card/1, as a stranger, in
   process.
2. `join {}` (kept as `join.json`), a re-join with no binding argument, so it
   stores no binding. Its commitment pair is kept as `commitment.json` and
   `disclosure-policy.json`.
3. `doctor {}` (kept as `doctor-after.json`), to read the binding again.

## What is judged

| Part | Holds | Fails | NOT_CHECKED |
|---|---|---|---|
| doctor's `probe_checkpoints`, `probe_history_card` | `match` | `mismatch` | the plugin's `NOT_CHECKED` (no checkpoint yet), or no such finding |
| doctor's `policy_in_commitment` | `present` | `missing` for a served commitment that does not verify or advertises another policy | the plugin's `NOT_CHECKED` (no commitment is served yet), or no such finding |
| join's commitment | verifies with step 03's checker, policy bytes included, under the listed `key_id`, for the listed `node_id` | any of those does not hold | join returns none |
| the nodes/ entry against that commitment (loop#161) | the entry's `stranger_safe` is the signed policy's, and the commitment advertises each question it covers (`checkpoints`; `full_history` with derivation `history_card/1`); or the entry lists only `checkpoints` more, with `checkpoint_range` in both (a node past the 1 MiB cap whose entry has not moved yet, loop#689; may go once no listed node needs it, after #698 merges) | a difference: the listing misstates what the node signs | no verified commitment this run: the answers are matched against the entry alone |
| the reporter's answers | verify under the listed key; a refusal only of a subject the **signed** policy does not list as stranger-safe (under the listed key, where the entry still lists it) | an answer under another key, one that does not verify, or a refusal of a subject the signed policy lists for a withholding or unnamed reason (`policy_declined`, `not_authorized`, `retention_expired` and request-blaming reasons are NOT_CHECKED; a refusal under another key fails; steps/refusal.py) | no verifiable answer |
| join's `joined` | `true` | | `false`: each `pending` line is the reason |
| the binding | bound before the re-join and the same binding after; or unbound before and after, when join's commitment holds and names no binding and the fetched commitment was read to name none (the binding is optional: Steven's ruling u137, loop#201) | bound before the re-join, then unbound or bound by another binding after; or unbound with join's commitment naming a binding (reported once when the fetched commitment names the same) | unbound before and after with no signed commitment read to name none, or the state can't be read before join (join is then **not called**) or after it |

A node with no console given is NOT_CHECKED for all of these.

## The published commitment

A re-join does not rebuild the commitment: the pinned plugin keeps the one it
built and rebuilds it only when the node id, the policy digest, the latest
checkpoint or the held binding changes (`commitment_bridge.rs`, `own` and
`cached`). A new checkpoint rebuilds it, though, so the file published under
`nodes/commitments/<node_id>.json` can fall behind the node. When that file
exists, step 12 compares it with join's commitment. If they differ, the
detail says `<node>: commitment changed`, so a findings run republishes it.
A change is never a FAIL, and the line stays in the detail on a FAIL too.
With no published file, the detail says nothing is compared.

## What stays open

- The controller binding's revocation: the statements published for it at
  `nodes/revocations/<binding_digest>.json` go to the verifier, and one that
  applies is a failure. Under CB-1 option A (Controller Binding v0 §5.1,
  action-state-group/agent-action-capsule#495), the run declares that list
  complete (`[]` when no file is published for the binding), as main held it
  at the check time for a live run (its fixtures' checkout for a rehearsal),
  as of the time it checks the binding, and the verifier reports revocation PASS when no
  statement in that snapshot applies. That PASS is the loop run's statement,
  scoped to the snapshot: a statement published later can still withdraw the
  binding. If the verifier rejects the declaration, revocation is NOT_CHECKED
  (evidence-network/loop#193); the detail names the snapshot either way. The node key's role in its
  binding is checked from the verifier's report (claim and `delegator`,
  action-state-group/agent-action-capsule#468): in a `delegated_by` binding
  the node key must be the delegate, and a node key that is the `delegator`
  is a failure; `same_controller_asserted` and
  `same_organization_credentialed` give a key no role. The
  record itself is checked in a second language: `cross_language binding`
  (aac-go go/v0.21.0) runs on the record the node holds
  (`controller-binding.json` in its `data_dir`, or `binding.json` for a
  node `join.sh` joined), which must have the digest doctor reports, name
  the node key and apply now (form, both signatures and window). That is
  "the binding applies", not a trust verdict. For a Mesh node, a binding that
  does not apply is a failure; a record that cannot be read, another binding
  than doctor's, or a method or key type the verifier lacks is NOT_CHECKED.
  For a node `join.sh` joined, a record that does not hold in any of those
  ways is a failure, and the record checked is kept in the finding's proof.

## Live (probe backend `reporter`): proof step 08 reproduces from

The live step collects first, then judges only what it kept (loop#188). Per node it keeps the reporter's attempt
(the requests, replies, peer-key.json and verification lines), its plugin calls (`wire.json`: what each JSON call
answered and how each tool call ended, with the reply bytes beside it as `doctor-probe.json`, `join.json` and
`doctor-after.json`), join's commitment pair and the `controller-binding.json` it checked; and for the run,
`nodes.json` (the self node, whether a second console and which own consoles were given, the binding time, and the
main commit `nodes/revocations/` was read from). `judge_live(pop, out, started)` decides from those files alone:
each verification line is computed again from its reply and must be the one kept, join's commitment is verified
again under the listed key, and a kept binding is checked again by `cross_language`. So step 08 runs it on the cited
copy and gets the same verdict. Step 08 holds the kept revocations commit to its own clone's origin/main (loop#281),
and judges again with the lists there when `nodes/revocations/` differs, so the run's unsigned binding time never
picks the list. Doctor's findings and the fetch replies stay console reads no key signs, which 08
names (evidence-network/loop#193).

## Rehearsal (probe backend `doctor`): proof step 08 reproduces from

Each node's finding cites, by digest: `<node>.join.log` and `<node>.join.exit`
(join.sh's exit code, kept even when it is non-zero), the commitment, policy,
doctor and probe files, and the stranger's book the kept answers are verified
again in (`<node>/probe/stranger/**`; its seeds are throwaway test keys).
`decide(work, population, started, pop_dir)` judges from those files alone,
with the same code a run uses and the population's nodes (a node whose exit
code is not kept is a FAIL), so 08 calls it to reproduce 12. A change to a file
the judge reads (exit code, commitment, policy, doctor, probe answers, the
stranger's book) gives FAIL; a change to any cited file is also caught by
08's digest check. `decide` writes into `work`: pass a scratch copy.

## The stapled history_card/1

The commitment's stapled `history_card/1` is run through `capsulectl verify --history`
`scripts/staple_verify.py`, versions.lock's `staple-reader` or, for a card under `evidence-interop/0` or `/1`, the older reader; installed by `steps/capsule-cli.setup.sh`) on every backend
that holds the commitment's bytes (doctor, reporter, Goose), under the node key and each card entry's `checkpoint_key`.
A failing property fails the node; a card that cannot be checked (no binary installed, an entry without a
`checkpoint_key`) is a not_checked entry. An `evidence-commitment/0` commitment, which the pinned plugin signs today, is
not verified: capsule-cli takes no keys for it, so it adds no entry here (step 03 names it). The report is kept as
`staple-verify.json` beside the commitment.
