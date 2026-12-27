# Step 03 Advertise: the commitment

A node's **commitment** is one signed JSON object that says how the node can
be asked for evidence and what it can answer. It says what the node *can*
answer, never what it has done: it carries no counts.

The first carrier is this repository: `nodes/commitments/<node_id>.json`,
with the node's signed disclosure policy beside it at
`nodes/commitments/policies/<node_id>.json`. The entries in `nodes/*.json`
are unchanged; `scripts/check_nodes.py` reads only those, and
`scripts/check_commitment.py` reads only `nodes/commitments/*.json`.

## What the step asserts

`steps/03-advertise --population DIR --out DIR` signs each node's commitment
with the node key, publishes it to the carrier, reads it back with
`git show HEAD:nodes/commitments/<node_id>.json`, and verifies the bytes it
read back. The finding names the carrier.

- **rehearsal**: the carrier is a scratch git repository, kept in the out
  directory as `carrier.bundle` so anyone can clone it and re-run the
  `git show`. Rehearsal nodes are never added to this repository's list. On
  the Goose rehearsal population (`scripts/goose_rehearsal.py`), the harness
  signs nothing: each node's commitment is the `/1` one the node signed itself
  with the evidencebook Goose node's `loop_advertise` (its capsulectl-deal
  profile), published byte for byte, and it must be under the node's own key.
- **live**: the harness never signs for a live node. A live commitment is
  signed by the node itself: the pinned capsules plugin signs and serves it
  (capsules-plugin PR #75, in the pin) and returns it to its operator, who
  adds it under `nodes/commitments/` by pull request. The step reads the carrier's `HEAD`
  (this repository by default, `--carrier` to name another), publishes
  nothing, and requires the commitment to be under the `key_id` that
  `nodes/<node_id>.json` lists. A node with no node id or no commitment there
  is `NOT_CHECKED`.
  When the commitment names a `standard_history/1` staple, the step also
  reads its two parts (`nodes/commitments/standard_history/<node_id>.request.json`
  and `.reply.json`) at the same commit, keeps them in the proof and verifies
  them as the rehearsal path does; step 08 holds them to that commit byte for
  byte.

Only the rehearsal harness holds signing keys, and those are test keys. The
field names and canonicalization below are what this repository checks; a
node-side implementation can adopt them or diverge, and the checker then
changes with it.

PASS means, for every node: all required fields present and well formed, no
count, the signature verifies under the key in `spki`, the policy digest is
the sha256 of the policy bytes, the policy is signed by the same key, and the
staple and checkpoint bytes match their digests (the checkpoint bytes not empty). The result covers what the
step asserts. The stapled `history_card/1` is also run through capsulectl
(`capsulectl verify --history`, `scripts/staple_verify.py`, installed by
`steps/capsule-cli.setup.sh`; versions.lock's `staple-reader`, capsule-evidence main; a card under `evidence-interop/0` or `/1` is read by the
fixed older capsulectl instead) under the node key from the carrier and the
`checkpoint_key` each card entry names. A failing property (digest, envelope or
checkpoint signature, the card's checkpoint anchor, responder) fails the node. When every property
passes, the finding says so in `detail` and lists no staple entry; caller
invariance and request binding stay outside the check (a commitment carries no
request, and no second caller's answer is held). A rehearsal stand-in staple (the harness builds an `evidence-commitment/0`, so it is the same gap as
the next, owned by loop#410 (the harness builds those `/0` commitments; a plugin pin that predates `/1` signs them for real nodes); the Goose population verifies a real card, `history_card/2`, loop#407),
an `evidence-commitment/0` (capsule-cli takes no keys for it, and a plugin before v0.1.16 signs those), a runner without
the binary, or a card entry without a `checkpoint_key` (an allowed shape, never refused; loop#410) leaves
the staple's signature as a `not_checked` entry on a PASS. Two parts are listed
as `not_checked` when nothing verified them here:

- the stapled `history_card/1`'s own signature (its bytes, digest, profile,
  derivation and responder are checked);
- the checkpoint attestation: only its bytes are checked, not empty and matching
  the committed digest. Its signature is not verified here, by design
  ([loop#619](https://github.com/evidence-network/loop/issues/619)): a verifier of
  the commitment reads the carried checkpoint for nothing else (AAC
  evidence-commitment carriers v0 §3 and §6 V3), and the `checkpoint_key` that would
  check it is one the commitment's signer chose to name, so a pass would bind
  nothing. Trust in a checkpoint (witnesses, first-use pins,
  consistency) is the asker's admission pack's, on the stapled cards (§6 V6, §7).

### The carried checkpoint's log

A responder MUST NOT carry a checkpoint of a log that no stapled card covers
(AAC carriers v0 §3, "Which checkpoint"). The step judges each node on it: the
log named by the checkpoint statement (the COSE_Sign1 itself, or the one inside
join.sh's attestation; its signature is not read) must be the `stream` of one of
the stapled cards, or the node fails as `checkpoint.uncovered`
([loop#621](https://github.com/evidence-network/loop/issues/621)). When the
checkpoint names no log, or a stapled card names no stream and none matches, it
is not checked, never failed. It is the responder's duty, not the verifier's: a
verifier of the commitment compares the checkpoint with no card, so
`scripts/check_commitment.py` (the `commitments` CI job, asks) does not refuse
it. A live run whose step 03 started before 2026-12-14 is judged without the rule, so step 08
reproduces it as recorded; the two Goose commitments published 2026-11-25 that broke it were re-signed
and re-published in evidence-network/loop#625, and are recorded in
`findings/goose/checkpoint-uncovered.md`.

Per-node inputs are read from `DIR/advertise/<name>/` (`commitment.json`
with the settings below, `history_card.json`, `checkpoint.json`). A
rehearsal node without them gets stand-ins, and the finding says so.

## The second carrier: Nostr

A node that advertises its commitment on Nostr (the switch is off by default)
publishes it as an addressable announce event: kind `34700`, a placeholder
with no NIP of ours (AAC evidence-commitment carriers v0 §5.3), signed by the
mailbox key its commitment names in `ask.nostr`, with the commitment octets in
base64url as `content`. The step reads the event back and compares its octets
with the git carrier's bytes.

**Rehearsal** reads recorded relay responses, so CI needs no relay:
`advertise/<name>/nostr.json` is `{"read_at": <UTC time>, "relays": {<wss URL>:
[<event>, ...]}}`, what a `REQ {"kinds":[34700], "#d":[<node_id>]}` returned.
`advertise/<name>/signed/{commitment,policy}.json`, when present, is a
commitment signed beforehand and published byte for byte (the harness signs
nothing at run time). The recording is kept in the proof as `<name>.nostr.json`.
The pinned plugin publishes the commitment to relays when its advertise_evidence_requests switch is on
(Mesh-LLM/capsules-plugin#212); the live population leaves it off and reads no relay yet.

A node with no `nostr.json` is reported `not advertised on nostr`, a note in
its verification record and never a failure. For a node with one, the node
passes only when the newest valid commitment on its relays is announced by the
node and is byte for byte the git carrier's, and both pass the checks above.
The verifier trusts only the octets: each event is read for them and the
octets are verified on their own (AAC §6 V0 to V4): the fields, the Ed25519
signature, the node's key, and the `node_id` equal to the event's `d`. The
policy and staples are checked on the git carrier's bytes; another commitment's
policy is not on the git carrier, so its policy digest is not matched to bytes.

Every commitment that verifies is ranked by `issued_at`, whoever posted it
(arrival order and carrier never decide); the author only labels it. An event
by the mailbox key that the event's own commitment names is *announced*; the
same octets by any other key are *relayed*. Failures carry a named reason in
the record's `errors`:

| Reason | When |
|---|---|
| `nostr.no_events` | no relay returned an event for this node |
| `nostr.event_form` | not kind 34700, a malformed tag, field or content, a string no UTF-8 encoding holds, or a `d` tag that is not this node's id |
| `nostr.event_id`, `nostr.event_signature` | the NIP-01 id or the BIP-340 signature does not verify (a forged event) |
| `nostr.digest_mismatch` | the `x` tag is not the sha256 of the octets |
| `nostr.octets_form`, `nostr.octets_invalid` | the octets are not a commitment, or fail the checks above (an edited commitment fails its Ed25519 signature) |
| `nostr.future_dated` | every commitment is dated after the recording's `read_at` plus five minutes |
| `nostr.no_mailbox_route` | the git commitment names no `ask.nostr`, so no event can be the node's |
| `nostr.not_announced` | the current commitment has only relayed events: another key than the one its own commitment names |
| `nostr.relays_conflict` | the newest commitments have the same `issued_at` and different octets; both versions are reported |
| `nostr.bytes_differ` | the current commitment is not the git carrier's bytes (a newer commitment, even under a rotated mailbox key or another policy, makes the git copy stale) |
| `nostr.over_size` (NOT_CHECKED) | an event by the node's own key carries no octets (an `r` tag) and could change the outcome: its digest is one no inline commitment has, or it names the git bytes while a stale inline commitment is current (never when the git bytes are older than the read allows). Fetching them is not done here; an outsider's events never turn this into a FAIL. The same event beside an outsider's copy of the git bytes counts as the node's announcement of them |
| `nostr.recording` | `nostr.json` is not a JSON object (FAIL), or `read_at` is missing or not `YYYY-MM-DDTHH:MM:SSZ` (NOT_CHECKED) |

An event that fails by itself (forged, edited, malformed, a commitment for
another node, future-dated, relayed copy of the current one) is listed under
`events.rejected` or `events.relayed` and does not fail a node that also has a
good announce event: relays are open, so anyone can post such events. An older
commitment beside a newer one is listed under `events.superseded`; the newer is
read back. Relay timestamps are not evidence; the commitment's `issued_at`
decides.

## Fields

Two profiles verify. `evidence-commitment/0` staples one history card;
`evidence-commitment/1` staples one per evidence stream (see below). Exactly
these members; any other is refused.

| Field | Type | Meaning |
|---|---|---|
| `profile` | string | `evidence-commitment/0` (or `/1`, below) |
| `node_id` | 64 hex | the node's id in the list (`nodes/<node_id>.json`) |
| `key_id` | 64 hex | the node's Ed25519 public key, raw, in hex |
| `spki` | base64 | the same key as DER SubjectPublicKeyInfo; the signature is checked with it |
| `issued_at` | `YYYY-MM-DDTHH:MM:SSZ` | when the node signed this commitment |
| `ask.endpoint` | string | where an ask is sent, e.g. `mesh:<node_id>` |
| `ask.bindings` | list of names | the bindings an ask may use at that endpoint, e.g. `capsules-evidence-request/iroh` |
| `answers.subjects` | list of names | the kinds of subject the node answers about, e.g. `record` |
| `answers.derivations` | list of names | the derivations it answers, e.g. `checkpoints`, `history_card/1`, `history_card/2`; must include the derivation stapled |
| `lcap.policy_digest` | 64 hex | sha256 of the published policy file's bytes |
| `lcap.policy_uri` | string | where the signed policy is published; a relative path resolves against the commitment's directory |
| `lcap.predicate_classes` | list of `<kind>:<source>` | the kinds of claim the node can answer, e.g. `performed:counterparty_half` |
| `checkpoint.bytes` | base64 | the checkpoint at which one of the stapled cards is anchored, whole, the signed statement wrapped in an attestation (`join.sh`'s form; the capsules plugin carries the signed checkpoint, a COSE_Sign1, itself). With several cards the responder picks which one's checkpoint it carries. It is never a checkpoint of a log that no stapled card covers (AAC carriers v0 section 3, "Which checkpoint"; [below](#the-carried-checkpoints-log))  |
| `checkpoint.sha256` | 64 hex | sha256 of those bytes |
| `human_gated` | boolean | true when a person must approve each answer |
| `answers_within` | ISO 8601 duration | how long an asker should wait before recording absence, e.g. `PT24H` |
| `history_card.derivation` | string | `history_card/1` or `history_card/2` |
| `history_card.bytes` | base64 | the stapled `history_card/1` or `history_card/2` answer, whole, in the `evidence-interop/0` or `evidence-interop/3` answer format |
| `history_card.sha256` | 64 hex | sha256 of those bytes |
| `controller_binding.digest` | 64 hex | optional: the binding digest (AAC Controller Binding v0 §4) of the record that binds the node key to its operator's key. Only the digest: the record, which names the operator's key, goes only to the counterparties that verify it. A node with no binding leaves the member out |
| `sig.alg` | string | `Ed25519` |
| `sig.canon` | string | `jcs` |
| `sig.value` | base64url | the signature |

The staple must be presented by its subject: the answer's `responder` is the
commitment's `key_id`.

### evidence-commitment/1: one card per book

A history card covers one evidence stream: the checkpoints of one book's log,
the witness receipts on them, and the consistency proofs between them. A node
that keeps more than one book staples one card for each. Profile
`evidence-commitment/1` has every member above except `history_card`, which
is replaced by:

| Field | Type | Meaning |
|---|---|---|
| `history_cards` | list, at least one entry, sorted by `stream` | one stapled card per evidence stream |
| `history_cards[].stream` | string | the log id of the book the card covers: plain names (letters, digits, `.`, `_`, `-`, each starting with a letter or digit) joined by `/`, e.g. `alice-book` or `goose/node`; a windowed book's card names its current window, `<log id>/<label>` (`alice-book/2026-11` for a book capsulectl v0.1.1 creates, split by month: evidencebook#805), and step 12 finds the probe it kept for that book with `scripts/history_cards.py` `stream_book` and `stream_base` |
| `history_cards[].community` | string | the community the stream belongs to: `mesh-llm`, `muse` or `goose` (a closed list); `join.sh` writes `mesh-llm`, and evidencebook's Goose node `goose` |
| `history_cards[].checkpoint_key` | base64url, optional | the SPKI (DER) of that stream's checkpoint signer; with it, a verifier can check the card's signature |
| `history_cards[].derivation` | string | `history_card/1` or `history_card/2` (a sample of the stream's checkpoints that stays small as the log grows) |
| `history_cards[].bytes` | base64 | the card's answer, whole, as `history_card.bytes` in /0 |
| `history_cards[].sha256` | 64 hex | sha256 of those bytes |

Each card is checked as the /0 staple is (bytes against digest, the
`evidence-interop/0` or `evidence-interop/3` answer format, derivation `history_card/1`, presented by
the commitment's own subject), and also: its `stream` is the card's own log
id (the `evidence_stream` its result names), no stream is stapled twice (compared without case, since step 12 writes a file per stream), its
community is on the list, and a `checkpoint_key`, where present, is an Ed25519
SPKI. Each refusal of a card is named, for example
`history_cards.duplicate_stream`, `history_cards.bytes_mismatch`,
`history_cards.stream_mismatch` or `history_cards.unknown_community`. Steps 03 and 12
verify the signature of each card whose entry names a `checkpoint_key`; a
card without one is listed as not checked.

The witnesses a card carries are not a field of the commitment: a reader takes
them from the receipts in the decoded card, and a card with none is
unwitnessed. A reader treats a /0 commitment's `history_card` as a list of one,
whose stream is the card's own log id, in the `mesh-llm` community.
`scripts/history_cards.py` reads both profiles this way: `history_cards(doc)`
returns `[{stream, community, derivation, sha256, witnesses, stream_started,
has_history}]`. `stream_started` is the date of the stream's first checkpoint;
`has_history` is false when the stream's checkpoints cover no record yet.

A node that clears a book's history starts a new stream, under a new log id,
and staples that stream's card. A cleared stream and one never started read
the same (`has_history: false`); nothing marks a clear. Rewriting or
truncating the old log is not a clear: it fails the card's consistency check
as before.

`join.sh` writes /1, one card per book the node serves. Evidencebook's Goose
node (`loop_advertise`) also signs an `evidence-commitment/1`, whose one card is
its profile's `history_card/2` (Steven's u539: a staple always carries
`history_card/2`, a sampled chain of the cadence checkpoints with no deal
counts) for the stream `deal-cadence/<id>`; capsule-cli checks it the same way. The rehearsal harness of this step still signs /0 for its mesh
test nodes; a published /1 commitment verifies here the same way.

The policy file is `{"profile": "disclosure-policy/0", "key_id", "policy":
{...}, "sig"}`, signed the same way by the same key.

### evidence-commitment/1: the standard card staple

A /1 commitment may name the holder's standard-card staple (Steven's 2026-11-01
staple ruling, evidencebook#275: the standard card is shown only when the other
side asks, and a staple never carries more). The staple is evidencebook's
`Book.Staple` of `standard_history/1`: the holder's own evidence request and the
signed envelope its book answered with. The commitment names it by digest and
never carries it:

| Field | Type | Meaning |
|---|---|---|
| `standard_history` | object, optional | exactly the three members below, all required. A node that does not staple a standard card leaves it out. Profile /0 has none |
| `standard_history.derivation` | string | `standard_history/1` |
| `standard_history.request_sha256` | 64 hex | sha256 of the staple's request bytes |
| `standard_history.reply_sha256` | 64 hex | sha256 of the staple's reply bytes (the signed envelope) |

The count rule holds: the members are strings, and the card itself is not in the
commitment. A reader that is sent or fetches the two byte strings runs
evidencebook's `CheckStaple` with the commitment's `key_id` as the holder.

This step always checks the shape and the digests' form. When the staple bytes
are published beside the commitment (`nodes/commitments/standard_history/<node_id>.request.json`
and `.reply.json`; the Goose rehearsal passes them as `standard_history_request`
and `standard_history_reply` next to a node's signed commitment) it also checks
that both digests match, that the reply is an `evidence-interop/0` or `evidence-interop/3` answer, that
the request and the answer name `standard_history/1`, that the answer is
presented by the commitment's `key_id`, and that its `request_digest` is
`request_sha256`. Without the bytes the commitment still passes and the result
lists the staple as not checked; one part published without the other is refused
(`standard_history.bytes_mismatch`). With the bytes published, the pinned
capsule-cli (`scripts/staple_verify.py`) also runs `verify --history` on them as a
served `standard_history/1` answer, holding the node under the commitment's `key_id`
(never the reply's own responder): the answer's signature (`envelope_signature`), its
anchor (`anchor_match`) and its request binding (`request_binding`, the nonce) must pass
with the other envelope and card-form properties, and a failure refuses the commitment.
Where capsule-cli is not installed or the bytes are not published (a live run keeps
none), the result lists the staple as not verified. The recount against the deal's
entries and the policy (`counts_recompute`, `as_of`, `window_from_policy`) is not part
of it: a served answer carries neither. Each refusal is named:
`standard_history.malformed`, `standard_history.derivation`,
`standard_history.bytes_mismatch`, `standard_history.not_an_answer`,
`standard_history.not_its_subject` and `standard_history.request_mismatch`.

### evidence-commitment/1: the Nostr mailbox route

A /1 commitment may also say how it is asked over Nostr, in one optional
member of `ask`. It settles the open items N-4 and N-5 of the AAC Nostr
mailbox binding v0 (`spec/bindings/nostr-mailbox-v0.md`), which leaves the
relay list and the mailbox key to this profile:

| Field | Type | Meaning |
|---|---|---|
| `ask.nostr` | object, optional | the node's Nostr mailbox route; exactly the two members below, both required. A node with no mailbox leaves it out |
| `ask.nostr.mailbox_key` | 64 lowercase hex | the mailbox key (binding §3): a secp256k1 x-only public key (BIP-340), on the curve. Requests are addressed to it, it signs the replies, and it signs the node's Nostr announce event |
| `ask.nostr.relays` | list of `wss://` URLs, at least one, distinct | the relays the node reads (binding §4.3, NIP-65 read relays): a requester publishes there, and the node announces there |

The key and the relays travel together: either alone is no route, and is
refused. The mailbox key is a route, not an identity: a verifier never
compares it with `key_id`, and it proves nothing about who answers (binding
§3); the answer's own signature does. It is learned from the commitment
because the commitment is signed by `key_id` (binding N-5). They are two plain
members, not a NIP-19 `nprofile` in a retention commitment's `route` (the
other place binding N-4 names): NIP-19's bech32 forms are for display and
sharing (binding §5.3), and an absence record's `route` `nprofile` is built
from these members. Profile /0 has no `ask.nostr`.

A relay URL is written in one form, so that "distinct" compares relays, not
spellings: `wss://host[:port][/path]`, the host a lowercase DNS name or a
bracketed IPv6 literal in its compressed form, a port from 1 to 65535 other
than the default 443, no path that is a bare `/`, and no credentials, query
or fragment. `wss://RELAY.example`, `wss://relay.example:443` and
`wss://relay.example/` are refused; write `wss://relay.example`.

Each refusal is named: `ask.nostr.missing_member`, `ask.nostr.bad_mailbox_key`,
`ask.nostr.bad_relay`, `ask.nostr.duplicate_relay`, `ask.nostr.no_relays`, and
`ask.nostr.malformed` for a wrong type or an unknown member.

## Signing

The signed bytes are the commitment without `sig`, in the canonical form of
**RFC 8785, JSON Canonicalization Scheme (JCS)**, the canonicalization the
capsule format (`canonicalization_id: "jcs"`) and capsule-emit use. The
signature is Ed25519 (RFC 8032) over those bytes by the node key, and is
verified with the SubjectPublicKeyInfo key in `spki`, which must match
`key_id`. The checker canonicalizes only what this schema uses: ASCII keys,
strings, booleans, null, and integers below 2^53 (in the policy); anything
else is refused, not canonicalized approximately. Signing and verifying run
the `openssl pkeyutl` command (OpenSSL 3.0 or later).

## The count rule

A commitment is refused when, anywhere in its own members:

- a key's name contains a count word as a token (split on `_`, `-`, `.` and
  camelCase): `count`, `counts`, `total`, `totals`, `tally`, `num`, `number`,
  `quantity`, `size`, `n`, `nb`; or
- a value is a JSON number, or a string made only of decimal digits.

No field above is a number; a duration is a string. The `bytes` of the
checkpoint and of each staple are not scanned, by ruling: they are signed
artifacts the commitment carries whole, and a checkpoint or a history card
may hold sizes of its own. The commitment itself never states one.

## The check

`python3 -B scripts/check_commitment.py nodes/commitments` (the `commitments`
CI job) refuses a commitment with a missing or unknown field, a
`controller_binding` that is not `{"digest": <64 hex>}`, an `ask.nostr` that
is not a mailbox key with its relays (above), a count, a bad
signature, a policy digest that does not match the policy bytes, a policy not
signed by the commitment's key, staple or checkpoint bytes that do not match
their digest, empty checkpoint bytes, a staple not presented by its subject, a /1 card whose stream is
not its own log id or repeats another's, or a file not named
`<node_id>.json`. A `policy_uri` with a scheme other than `file:` is reported
as not fetched, not refused.
