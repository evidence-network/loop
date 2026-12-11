# Joining the evidence network (lab)

This is the lab edition of the join guide. It changes while the lab runs;
`JOIN.md` replaces it when the network opens to everyone.

## What a node does

**The request.** A node keeps a book: an append-only log of signed records
about the work it did, with signed checkpoints over it. Anyone may send the
node an evidence request, a small signed question about that book. The node
answers with a signed artifact, or with a signed refusal that says why. If
nothing comes back in time, the asker records the absence. Those are the
only three outcomes, and the asker can check each of them later, offline.
Two questions are open to everyone, strangers included: `checkpoints` (what
the book has committed to) and `history_card/1` (a summary derived from it).
Nothing in either answer reveals a single record.

**The halves.** Every exchange has two sides, and each side keeps its own
record of it in its own book: its half. Neither half is the truth on its own.
When the two halves agree, the exchange is settled. When they disagree, that
disagreement is itself the recorded state, and nobody guesses which side is
right.

**The tiers.** How much evidence a decision needs depends on what is at
stake. A small exchange can go ahead on what a node publishes about itself;
a larger one asks for more, such as a fresh, signed answer to the asker's own
request, with proof that the records it relies on are in the book. A node
that publishes nothing can still take part, at the smallest tier.

**Judgment.** The asker decides, under its own written policy, and reads each
source for what it is: the node's own statements as the node's, a third
party's as that party's. Nothing is pooled into one number. There is no
score, no ranking and no leaderboard. A refusal to answer limits what a node
is trusted with; it does not ban it.

What a node publishes about itself is its **commitment**: its keys, how to
ask it, which questions it answers, and the digest of the sharing policy it
answers under. A node's key is bound to whoever runs it, its **controller**,
by a record both keys sign. The binding says that one controller holds both
keys; it never says who that is.

## Joining, with join.sh

`join.sh` is the one command. On the latest published release it:

1. binds your node key to your controller key (a `controller-binding/0`
   record, signed by both, and the controller class);
2. creates your book and cuts its first checkpoint;
3. writes your commitment in step 03's format (`evidence-commitment/1`,
   [steps/03-advertise.md](steps/03-advertise.md)), signed by your node key,
   with your sharing policy, signed too, beside it (`disclosure-policy.json`):
   the defaults as a `disclosure-pack/0` member, or your own `--policy` file as
   you wrote it (it is not converted).
   It staples one `history_card/1` answer per book your node serves, each
   given to a stranger: a throwaway stranger asks `checkpoints`, then
   `history_card/1` of each book, and the requests and answers are kept for
   anyone to check. The books are the profiles under `--home` signed by your
   node key (see `./join.sh --help`); the book the join creates is always one;
4. probes your node as a stranger with `capsulectl book doctor --probe`, into
   `doctor.json`.

It writes `join.json`, which lists what was done and what is still only your
own word: what is self-attested, unwitnessed, unchecked, unbound or unshared.

### What you need

- Linux (x86-64 or arm64) or macOS (Apple silicon), `openssl` 3, `python3` and `git`. capsulectl and capsulectl-book are the
  published release binaries: no Go toolchain and no source build.
- Two Ed25519 private keys in PKCS#8 PEM: your node key and your controller
  key. They must differ. To make them:

  ```sh
  openssl genpkey -algorithm ed25519 -out node-key.pem
  openssl genpkey -algorithm ed25519 -out controller-key.pem
  chmod 600 node-key.pem controller-key.pem
  ```

  Keep the controller key off the node once the binding is signed.

### Steps

```sh
git clone https://github.com/evidence-network/loop && cd loop

# 1. Install the latest released capsulectl and capsulectl-book (binaries, each checked against
#    the release's SHA256SUMS). It prints the two exports join.sh reads; nothing to re-pin when
#    a release is published.
eval "$(python3 scripts/get_release_tools.py)"

# 2. Join.
./join.sh --name my-node --node-key node-key.pem \
  --controller-key controller-key.pem --out join-out

# 3. Read what it did, and what is still unchecked.
cat join-out/join.json

# 4. Publish: open a pull request adding exactly the two files join.sh named
#    when it finished, both named by your node id (<id>):
#      join-out/publish/<id>.json          as nodes/commitments/<id>.json
#      join-out/publish/policies/<id>.json as nodes/commitments/policies/<id>.json
#    Copy those two only: an --out you used before may hold another key's files.
```

The watch page shows your node once it is listed in `nodes/`
([nodes/README.md](nodes/README.md)) and a daily run has included it.

Your book and its profile live under `~/.local/share/evidence-network/my-node`
(`--home` moves them). join.sh never touches your own capsulectl
configuration, and it never pushes anything.

Options: `--controller-class` (default `operator_key`: a plain Ed25519 key you
hold), `--policy FILE` (a sharing policy; default capsulectl-book's documented
defaults: history to counterparties, adjudications to their subjects),
`--answers-within` (how soon you answer; default `PT1H`).

### Checking a join

The loop's step 12 checks what join.sh wrote:

```sh
steps/12-join --population population/rehearsal --out findings/12-join
```

It verifies your commitment with step 03's checker, reads what
`book doctor --probe` found (both answers verify and match the policy, and the
binding names your node key), verifies the stranger's kept answers under the
keys your commitment advertises with the released capsulectl-book, and checks
that they match the advertised policy. Its `finding.json` says `PASS`, `FAIL`
or `NOT_CHECKED`; a `PASS` names in `detail` what lies outside its assertion,
with the issue that owns it.

## What the lab build does not do yet

These are never shown as checked.

- No `binding-verifier` is pinned, so your key reads as unbound for
  grouping: the second-language check of your binding record writes no
  verdict.
- Your binding's revocation, and your key's role in it (the verifier takes
  either of the binding's two keys), are not checked.
- Mesh nodes keep their book in the capsules plugin. The released plugin has
  its own `join` and `doctor --probe` (capsules-plugin PR #81) and signs and
  serves the commitment (PR #75); step 12 asks the node through the daily
  reporter and, through the node's own console, reads the controller binding
  its `doctor` reports against the one its commitment names. It does not run
  the plugin's `join` or `doctor --probe` itself. The released plugin's
  `join` binds the node key to its controller (capsules-plugin PR #121); until
  a lab node runs it, step 12 reads that node's binding as unbound. The released plugin's
  join switch (capsules-plugin PR #85, off by default) sends the reporter node
  a signed join/1; step 12 does not read what the reporter received yet.
- No witness is registered, so checkpoints are unwitnessed.
