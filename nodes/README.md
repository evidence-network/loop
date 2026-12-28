# nodes/

The commitment list: one file per node, named `<node_id>.json`. A node joins by
pull request and leaves by pull request. The `nodes` check must pass.

## Join

Open a pull request adding `nodes/<node_id>.json`:

```json
{
  "node_id": "<64 lowercase hex: the mesh node id>",
  "key_id": "<64 lowercase hex: the capsules plugin's Ed25519 public key>",
  "operator": "<GitHub handle of the person who runs the node>",
  "consent": "<the operator statement below, word for word>",
  "mesh": "lab",
  "ask_route": "mesh",
  "disclosure": {
    "policy": "counterparties",
    "stranger_safe": ["checkpoints", "history_card/1"]
  },
  "host_build": "<mesh-llm build the node runs>",
  "plugin_version": "<capsules plugin version>"
}
```

- `operator` is the contact for the node: a GitHub handle, written without `@`.
  It is the only contact the list holds. The check refuses anything shaped like
  an email address or a phone number; the list holds no personal data.
- `consent` is the operator statement. By adding it, the operator agrees to it:

  > I add this node to the evidence network to help improve the evidence layer. The network may ask it for its history summary, usually daily, and never for the content of any request, answer or payment. A summary of its answers, or that it did not answer, is published at https://evidence-network.github.io/loop/stats/. The page https://evidence-network.github.io/loop/watch/ shows it day by day, and on a day a finding shows it dealt with another listed node it draws a line between the two, but only when both entries set disclosure.pair_edges to "public". The page's counts include its dealings even when no line is drawn, so with few nodes listed they can show who dealt with whom. To leave, remove this entry: the asks stop on the next run, and past reports stay.

  The value goes in the entry exactly as this JSON string:

  ```
  "I add this node to the evidence network to help improve the evidence layer. The network may ask it for its history summary, usually daily, and never for the content of any request, answer or payment. A summary of its answers, or that it did not answer, is published at https://evidence-network.github.io/loop/stats/. The page https://evidence-network.github.io/loop/watch/ shows it day by day, and on a day a finding shows it dealt with another listed node it draws a line between the two, but only when both entries set disclosure.pair_edges to \"public\". The page's counts include its dealings even when no line is drawn, so with few nodes listed they can show who dealt with whom. To leave, remove this entry: the asks stop on the next run, and past reports stay."
  ```

  **Revision 2: the same statement with the step 13 sentences.** Step 13 (`ask-across`) has a party in another
  ecosystem ask a listed node for evidence about one interaction it took part in. The first statement does not
  cover that (the ruling recorded on [loop#440](https://github.com/evidence-network/loop/issues/440)), so step 13 asks
  only an entry that carries this revision, which adds three sentences right after "...answer or payment.". The check
  accepts either statement, word for word; an entry on the first statement keeps working and is reported by step 13 as
  not opted in, never failed. Consent is per revision: an operator moves an entry to this text by a pull request of
  their own (or one they approve), and nobody does it for them.

  > I add this node to the evidence network to help improve the evidence layer. The network may ask it for its history summary, usually daily, and never for the content of any request, answer or payment. A party in another ecosystem may also ask it, through the network, for evidence about one interaction it took part in. It answers under its own disclosure policy, with signed records or a signed refusal, and never with the content of any request, answer or payment. Whether it answered, refused or did not answer, and whether the answer verified, is published per ecosystem pair at https://evidence-network.github.io/loop/stats/. A summary of its answers, or that it did not answer, is published at https://evidence-network.github.io/loop/stats/. The page https://evidence-network.github.io/loop/watch/ shows it day by day, and on a day a finding shows it dealt with another listed node it draws a line between the two, but only when both entries set disclosure.pair_edges to "public". The page's counts include its dealings even when no line is drawn, so with few nodes listed they can show who dealt with whom. To leave, remove this entry: the asks stop on the next run, and past reports stay.

  ```
  "I add this node to the evidence network to help improve the evidence layer. The network may ask it for its history summary, usually daily, and never for the content of any request, answer or payment. A party in another ecosystem may also ask it, through the network, for evidence about one interaction it took part in. It answers under its own disclosure policy, with signed records or a signed refusal, and never with the content of any request, answer or payment. Whether it answered, refused or did not answer, and whether the answer verified, is published per ecosystem pair at https://evidence-network.github.io/loop/stats/. A summary of its answers, or that it did not answer, is published at https://evidence-network.github.io/loop/stats/. The page https://evidence-network.github.io/loop/watch/ shows it day by day, and on a day a finding shows it dealt with another listed node it draws a line between the two, but only when both entries set disclosure.pair_edges to \"public\". The page's counts include its dealings even when no line is drawn, so with few nodes listed they can show who dealt with whom. To leave, remove this entry: the asks stop on the next run, and past reports stay."
  ```

- `ask_route: mesh` means: ask over the lab mesh, addressed by `node_id`. `ask_route: nostr` means: ask through the
  Nostr mailbox the node's commitment names (`ask.nostr`); a Goose node hosts no server, so it answers the asks it finds
  by polling that mailbox. The daily reporter asks `mesh` entries and the capsules plugin nodes listed `nostr` (they advertise `ask.nostr` for step 13 and still answer over the mesh); it does not ask a Goose node.
- `disclosure.policy: counterparties` means records are answered only to the counterparty of that exchange; `checkpoints` and `history_card/1` are answered to anyone.
- `disclosure.stranger_safe` lists what the node's signed policy answers to anyone: `checkpoints`, `checkpoint_range`, `history_card/1`, `history_card/2`. A mesh node that passes the 1 MiB answer cap stops naming `checkpoints` (capsules-plugin 0.1.23) and `history_card/1` and keeps `checkpoint_range` and `history_card/2`; step 12 holds the entry to the node's signed policy, so the entry moves when the policy does. For the lab nodes Steven operates, he gave a standing consent to that change (drop `checkpoints` and `history_card/1`, list `checkpoint_range`) whenever a node crosses the cap: buzz://message?channel=0aa5b48e-4d4d-420a-a9b6-c14c2b4a3ec0&id=5e9a002df39081307cafb2cf8d31a16929843d6cc86a0a1a0693409e7178cf5d (2026-11-22). On 2026-12-24 he widened it to both directions for the lab nodes he operates: drop the two when a node passes the cap, list them again when it is under it: buzz://message?channel=0d760ea3-529d-4dec-b309-24184967f8e0&id=9568e466227202a0c183d001531bd2ae7582aeeb6e885149fbcb28d9c48f4467. A pull request making such a change cites it.
- `disclosure.pair_edges` (optional): `public` lets the /watch/ page draw this node's pair edges, which say who it dealt with, where the other node's entry opts in too. With it absent, the page draws none for the node and only counts them. The only value is `public`; the consent statement above names these edges (evidence-network/loop#77).

The pull request is opened by the operator named in `operator`, or that
operator approves it, so the statement is theirs.

## Commitment

Beside its entry, a node may publish a signed commitment in
`nodes/commitments/<node_id>.json`: how it can be asked, what it answers, and
a stapled history card for each book it keeps. `join.sh` writes one
(`evidence-commitment/1`: one card per book, in `history_cards`, each naming
its book's log id as `stream`); commitments in the earlier
`evidence-commitment/0` form, with one `history_card`, still verify and read
as one card. The format is in `steps/03-advertise.md`. A card that carries no
witness receipt is unwitnessed; today's lab books are.

Each card names its **community**: `mesh-llm`, `muse` or `goose`. `join.sh`
writes `mesh-llm`, evidencebook's Goose node (`loop_advertise`) writes `goose`,
and a `/0` card reads as `mesh-llm`.

The live lab nodes' commitments are the ones their own plugin signs and serves (`commitment` tool,
capsules-plugin#75). `lab/lab.sh commitments` writes the commitment as returned, byte for byte, with its policy
at `nodes/commitments/policies/<node_id>.json`; the harness never signs for a live node. A commitment carries
no controller key or npub, only `controller_binding.digest` when a binding exists. A /1 commitment may name its
Nostr mailbox route (`ask.nostr`: the mailbox key, in hex, and the relays it reads); the mailbox key is a route,
not an identity, and is never compared with `key_id`.

A lab Goose node's relay is reachable only from the lab host until a public relay is listed.

A card's witnesses are read from the witness receipts inside it, each naming
its witness in a `witness` member (`RECEIPT_WITNESS` in
`scripts/history_cards.py`). That name is **provisional** until a receipt
producer exists; no card carries a receipt yet.

**A cleared history is a new stream.** A node that clears a book starts a new
stream, with a new log id, and staples the new stream's card. It reads like a
stream that has just started: no history yet, and the date of its first
checkpoint. Nothing marks it as cleared. Rewriting or truncating the old log
is not a clear, and still fails the consistency check. Retention commitments
the node made on the old stream still bind until their `until`.

`scripts/check_commitment.py nodes/commitments` checks them (the
`commitments` check), and `scripts/history_cards.py` lists the cards of one.

## Controller bindings

A controller binding says that several subjects (nodes, or a node and a
personal agent) are under one controller. Only a verifier can say a binding
holds. Steps 05 and 12 check a binding record with aac-go's
`cross_language binding` (Controller Binding v0, go/v0.21.0), but that
writes no verdict and no `binding-verifier` is pinned, so this repository
groups no subjects by it. A verifier's verdict would be published as
`bindings/<controller_key_id>.json` (`binding-verdict/0`; see
`bindings/README.md`). Nothing produces one today.

Subjects are shown as one only when their verdict is `verified` by the
binding verifier that `versions.lock` pins, and each subject's commitment
carries the verdict's binding digest as `controller_binding.digest`. A `revoked` or `not_checked` verdict never joins
them. `scripts/check_binding.py bindings` checks the verdicts.

### Revocation statements

Either key of a binding can withdraw it with a revocation statement
(Controller Binding v0 §5). A key holder files them by pull request at
`nodes/revocations/<binding_digest>.json`: a JSON array of statements for the
binding the file name gives, each exactly
`{"revocation_version": "controller-binding-revocation/0", "binding", "key_id", "revoked_at", "sig"}`
and signed by one of the binding's two keys. The loop never signs one; the key
holder does and opens the pull request. For a binding the loop lists, a
revocation counts in the loop only once it is merged here; one published
anywhere else is not read. Step 05 passes the statements to the
pinned verifier with the binding, so a binding revoked at or before the half's
or the citing record's issue time does not apply; step 12 does the same at the
time it checks the binding. This folder is the loop profile's own delivery
point, not a registry. Under CB-1 option A (Controller Binding v0 §5.1,
action-state-group/agent-action-capsule#495), the loop run declares this
folder complete for the binding, as main held it when the run started, as of
the time the step evaluates, and passes that declaration with the list's exact
bytes (`[]` when main holds no file for the binding). A branch cannot drop a
statement from its own head: the run reads main's commit (the clone's
`origin/main`, so fetch it first) and names that commit.
Revocation PASS then means only that no statement in that snapshot applies:
it is the loop run's statement, and a statement published after the snapshot
can still withdraw the binding. If the verifier rejects the declaration (for
example, a time asked about after it, or older than its max age), revocation
is NOT_CHECKED (evidence-network/loop#193), and so it is when the clone holds
no main to read from. The loop is stricter than CB v0 §9.4 about this
folder: a file in it that is out of shape makes the binding not apply, rather
than leaving revocation NOT_CHECKED, because every pull request checks the
folder and a bad file is a defect in the loop's own delivery.
`scripts/check_revocations.py nodes/revocations` checks the files' shape (the
`commitments` check); the verifier checks signatures and times.

## Leave

Open a pull request that removes `nodes/<node_id>.json` and adds
`nodes/left/<node_id>.json`:

```json
{"node_id": "<the node id>", "left": "<YYYY-MM-DD: the day the pull request merges>"}
```

The reporter reads `nodes/` at the start of every run, so once the pull request
merges, the next run does not ask the node. A run already under way finishes
with the list it started with.

To rejoin, add the entry back (with the statement) and remove the leave mark in
the same pull request.

## Past reports

Reports already published stay. Each one is a signed record of what was asked
and what came back on that day, under the keys named in it; removing a node
does not edit or delete them. The leave mark says from when the node is no
longer asked, so a reader of `reports/daily/` can tell a node that left from a
node that stopped answering.

## Twins-only lab nodes

`nodes/twins/<node_id>.json` holds the key of a lab node that only the step 09 twins run adds (`LAB_TWINS=1 lab/lab.sh entries`
writes it). It has the entry shape above and the check validates it, but it is not a listed node: the daily reporter does not
ask it and the pages do not show it. Step 08 holds the key step 09 announced for that node to this file.

## The check

`scripts/check_nodes.py` refuses an entry:

- whose `node_id` or `key_id` is not 64 lowercase hex, or whose file name is not `<node_id>.json`;
- that repeats another entry's `node_id` or `key_id`;
- that has a missing or unknown field;
- whose `consent` is not one of the two operator statements above, word for word;
- whose `operator` is not a GitHub handle, or looks like an email address or a phone number.

It also refuses a leave mark that is not `{"node_id", "left"}` with a real date,
or whose node is still listed.

Run it locally: `python3 scripts/check_nodes.py nodes`
