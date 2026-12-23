# loop

The evidence network's commitment list and its daily reports.

The network is a set of nodes on a mesh. Each node keeps a book of sealed records of the
exchanges it takes part in, and answers evidence requests about them under its disclosure
policy: a record is answered to the counterparty of that exchange, and to nobody else. Two
questions are safe to answer to anyone, and every listed node answers them:

- `checkpoints`: the checkpoints the node has cut over its book; they show no record;
- `history_card/2` (`history_card/1` for a node whose plugin refuses `/2` as `derivation_unsupported`): the node's history card. `/2` stays small however long the log grows; `/1` is the whole card, which a node refuses once it passes 1 MiB.

An answer is either an artifact or a refusal the node signed over that request, so whoever
asked can check it under the key the node announces on the mesh.

## What the loop is for

Several products are built from the same parts (sealed records, books, evidence requests,
admission, settlement), and each part moves on its own release. The loop is how they keep
working together: it runs the same steps (seal, book, advertise, admit, deal and push,
settle, ask, verify, dispute, judge, report, join) against pinned versions of those parts, so
a change that breaks something shows up as a step that stops passing. On the live runs the bar
is that no step that passed stops passing, not that every step passes; on the rehearsal
population every step must pass.

One loop, two layers, picked with `loop.sh --ecosystem mesh|muse|cross|goose` (default `mesh`):

- **Per ecosystem**: the same steps 01 to 12, run inside one ecosystem with its own fixtures
  and nodes. Today that is `mesh`: mesh nodes running the capsules plugin. `muse` has no steps
  yet; each of its steps reads `NOT_CHECKED`. `goose` (ecosystem 2, loop#315) covers all twelve rows:
  its rehearsal runs two evidencebook Goose nodes (`steps/goose.setup.sh` installs them) and the steps with a
  Goose input run on it (today steps 01, 02, 03, 04, 05, 06, 07 and 12; each node is a capsulectl-deal profile on the x-deal-v1 deal profile, built with capsule-engine by the same setup; 02, 04, 07 and 12 also need capsulectl (steps/12-join.setup.sh), 01, 04 and 06 aac-go (steps/01-seal.setup.sh), 03 and 12 the capsule-cli that verifies the stapled history_card/2 (steps/capsule-cli.setup.sh), and 02 the step 02 driver (steps/02-book.setup.sh)); every other row reads `NOT_CHECKED` naming the issue it waits on.
- **Across ecosystems**: steps where two ecosystems meet (one side admits and deals with the
  other, both sides seal their half, an outside verifier checks the pair), numbered 13 and up
  and run only under `cross`. The first is step 13, `ask-across` (below): an evidence request answered across
  ecosystems, `goose` to `mesh` and `mesh` to `goose` first. It runs as its own stage, `loop.sh --stage cross
  --ecosystem cross`: on the rehearsal population a mesh node and a Goose node ask each other, and live no cross request is
  exchanged yet, so each live cell names the carrier gap that owns it ([loop#442](https://github.com/evidence-network/loop/issues/442),
  [loop#443](https://github.com/evidence-network/loop/issues/443)). Results are on the status page. No other `cross` step exists yet.

### Run the Goose demo

What it needs, before you run it:

- **git and python3** to start the command.
- **System packages**, which the command checks first and, if one is missing, answers with the one install line for your system: curl, openssl 3 (as `openssl`), flock, a C compiler, python3 3.10 or later with its venv module, and network. On Debian or Ubuntu, as root (when you are not root, put `sudo` in front of each of the two commands):
  `apt-get update && apt-get install -y ca-certificates git curl openssl util-linux build-essential python3 python3-venv`. On a Mac: `xcode-select --install`, then `brew install git openssl@3 python3 flock`.
- **Node.js 20 or later, with npm,** to build the report page's runtime. The command checks it before it builds anything, and only when that build is not already in place; if it is missing or too old, the command prints these steps. Do not rely on `apt install nodejs`: Ubuntu 24.04's is version 18 and has no npm. On Linux: download the Linux x64 or ARM64 binaries (`.tar.xz`, which include npm) of the newest Node.js LTS from https://nodejs.org/en/download, unpack the file you downloaded with `tar -xJf FILENAME` (FILENAME is the name of the file you downloaded), then run `export PATH="FULLPATH/bin:$PATH"` (this lasts only in this terminal; to keep it, add that line, with FULLPATH, the full path of the unpacked folder, filled in, to your `~/.bashrc` or `~/.zshrc`). On a Mac: run the macOS installer (`.pkg`, which includes npm) from the same page, or `brew install node`, then open a new terminal window. Then check that `node --version` shows v20 or later and `npm --version` prints a number, and run the command from that terminal.
- **On a Mac also** bash 4 or later and GNU timeout: `brew install bash coreutils`. The command says so when they are missing.
- **Go 1.27.0 or later and Rust 1.88.0 or later (cargo and rustc):** the command installs them itself when your machine has none that new (on current Debian and Ubuntu releases the packaged Go and Rust are older than this). It downloads the pinned Go release from go.dev and the pinned rustup installer from static.rust-lang.org (`steps/toolchain.lock`: exact versions, each file's sha256 checked before it is unpacked or run), then rustup downloads the pinned Rust release from static.rust-lang.org, checked against its release manifest. It says so before it does, and puts them only under `~/.cache/evidence-network-loop/toolchain` (`$LOOP_TOOLS/toolchain`): no system path, no shell profile, and a Go or Rust you already have that is new enough is used as it is. If a download is blocked, install Go and Rust by hand from https://go.dev/dl/ and https://rustup.rs and run the command again.

Then:

```sh
./loop.sh --ecosystem goose
```

One command, once the machine list above is installed. The first time, and whenever a dependency's `main` has moved since, it installs the Goose tools (a few minutes, longer when it has to download Go and Rust; `scripts/goose_tools.sh` does the same on its own, and `scripts/goose_tools.sh --check` installs nothing and prints nothing: it exits 0 when the Goose tools are installed, 1 when they are not). It then runs a simulated purchase between a buyer and a seller (2 to 3 minutes; it is a
simulated payment, no money moves), checks each step, and ends with each step in plain words (what it checked, or what is left unchecked), whether the
purchase and the seller's history card were checked, whether a purchase happened, what was bought and for how much, who
paid and was paid (the buyer and the seller, each with its key), what the seller's history card says (the seller's own statement, not recounted by
the run), the page to open (`status.html` in the run's findings folder), and one closing line:

- `DONE` (exit 0): the purchase happened and every step that runs on Goose passed; the other steps are not wired for Goose yet.
- `FAILED` (exit 3): what failed and what to do next. The purchase may still have happened; the line says so.
- `NOTHING RAN` (exit 4): only after `--no-install` when the tools are missing, or when an install finished but left a tool
  missing. Run `scripts/goose_tools.sh`, then the command again. Exit 2 is a
  missing bash 4 or GNU timeout, before anything ran, with the same word and the fix.

The twelve steps, in the order `loop.sh` names them. Each asserts one fact and writes one finding. The Mesh and Goose columns say what the step checks in each ecosystem; whether a step passes today is on the status page ([status/README.md](status/README.md)), not here.

| # | Step | What it proves | Mesh | Goose |
|---|---|---|---|---|
| 01 | `seal` | A capsule sealed by one implementation verifies in a second language. | capsule-emit seals a record with the node's key; the AAC Go verifier passes Class 1 and recomputes the capsule id. | The same check on a capsule the Goose node sealed. |
| 02 | `book` | The record is in a book at a position, under a signed checkpoint that verifies. | evidencebook's verifier checks the record, its checkpoint and the witness receipt. | The same check on the Goose node's book. |
| 03 | `advertise` | Each node's commitment is published, fetched back and verified. | The commitment is published to a git carrier, read back, and checked: fields, no counts, signature, policy digest. | The same check on the Goose node's commitment, including its history card. |
| 04 | `admit` | The buyer's admission decision (GO or NO) is sealed in the buyer's book; on the rehearsal population the step also checks that it came before the deal and the deal obeyed it. | Live: the capsules plugin's decisions are read from the node's ledger and judged against their stated source. Rehearsal: the order is checked on fixture decisions; the loop does not own the policy behind them. | The same check on the decision the Goose buyer seals. |
| 05 | `deal` | Both sides seal halves of one deal and push them; each holds and cites the other's. | Two nodes seal their halves, push them at completion, and each receiver seals a record citing the half it holds. | Each Goose node's x-deal-v1 deal report verifies with `capsulectl-deal verify --bundle`, signed by the listed node key and checkpoint key, and both sides hold one deal id and offer digest. |
| 06 | `settle` | The exchange's settlement is on the rail and final, its band is derived, and the nodes' disclosed settlement counts are checked. | A paid exchange's settlement is matched to the payment hash its payer sealed, and each node's settlements are compared with its counterparty's signed bundle (Lightning has no public ledger, [loop#247](https://github.com/evidence-network/loop/issues/247)). | The buyer's payer leg and the seller's payee leg, each signed by its node, carry the payment reference: the mock rail's settlement id in the rehearsal, the payment hash of one real Lightning payment between two lab wallets live (the Goose nodes hold no wallet). Each node's signed count of its settlements on lightning ([evidencebook#920](https://github.com/action-state-group/evidencebook/issues/920)) is compared with the mock rail's ledger in the rehearsal and with the lab wallets' payment log, since the nodes' profiles started, live. |
| 07 | `ask` | A later request is sealed before it is sent, then answered or recorded absent by its deadline. | A node asks another for an exchange and for `history_card/1`; the answer is a signed artifact or a signed refusal under the advertised policy. | The same check, with the two Goose nodes asking each other for `history_card/2` through their mailboxes, within PT2M (the node asks through no window under 90 seconds). |
| 08 | `verify` | An outsider reproduces every finding of the run, offline, from its bundle alone. | Re-derives every step's finding offline from the run's bundle; a result that differs is a FAIL, and a step it cannot re-derive leaves step 08 `NOT_CHECKED` ([loop#193](https://github.com/evidence-network/loop/issues/193)). | Not wired for Goose yet: `NOT_CHECKED`, [loop#193](https://github.com/evidence-network/loop/issues/193). |
| 09 | `dispute` | The referee's signed Result on a pair of twin answers is held by each node it concerns, with the same bytes. On Mesh a dispute is an adjudication only, so that is all this step checks. | The referee seals the Result and delivers it; each node seals an `adjudication_received` record citing it. | Not wired for Goose yet: `NOT_CHECKED`, [loop#315](https://github.com/evidence-network/loop/issues/315). |
| 10 | `judge` | A deterministic pack runs over a window of the run's records, and its sealed Results cite every record in it. | The pack runs over the records step 08 reproduced; its Results verify offline. | Not wired for Goose yet: `NOT_CHECKED`, [loop#315](https://github.com/evidence-network/loop/issues/315). |
| 11 | `report` | The report page renders only from verified inputs, every number has a denominator, and the page's digest is sealed in a book. | The page is built from steps 08 and 10, with no score, by the viewer in the `evidencebook` commit the run resolved (`report/viewer/`); the node seals its digest. | Not wired for Goose yet: `NOT_CHECKED`, [loop#315](https://github.com/evidence-network/loop/issues/315). |
| 12 | `join` | One command on the pinned release joins a node, and a stranger's probe of it verifies. | Rehearsal: `join.sh` binds the key, creates the book and commitment, and probes the node with `capsulectl book doctor --probe`. Live: the reporter probes each node as a stranger. | One command on the pinned Goose release (`loop_join`) opens the book and returns the signed commitment, then a stranger's `history_card/2` probe through the node's mailbox. The node's key is not bound to a controller. |

Across ecosystems, one step so far:

| # | Step | What it proves | Pairs |
|---|---|---|---|
| 13 | `ask-across` | A party in one ecosystem asks a listed node of another for evidence about one interaction, and the answer (signed records or a signed refusal) verifies under the key the node is listed with, or its absence is recorded by the request's own deadline. It is about the evidence request, not a deal. | `goose` to `mesh` and `mesh` to `goose`, one row each in `pairs.json`; the finding is the worst row. Step 07's judge decides each; step 08 re-derives every row. See [steps/13-ask-across](steps/13-ask-across) and [steps/13-ask-across.md](steps/13-ask-across.md). |

The next definitions of steps 02, 03, 04, 05, 09 and 12, for books on a shelf of facts, are in
[docs/design/next-step-definitions.md](docs/design/next-step-definitions.md). None is switched on yet;
each is switched on with the release that supports it.

The Goose column describes the rehearsal population (two Goose nodes on a mock rail). Steps 01, 03 and 07 also have a live Goose input; step 06 uses a real Lightning payment between lab wallets when the live run pays.

Two gates hold the bar. The rehearsal gate runs after merge: `loop.sh --stage 1 --strict` (steps 01, 02,
03, 12, 07 and 08), then the cross stage (step 13) and steps 10 and 11, runs against the rehearsal population
(simulated nodes on a mock rail, no real payments) on every push to main that changes the loop's inputs,
nightly, and by hand (`.github/workflows/loop.yml`), and fails if any step fails; a failed run on main opens a
`ci-red` issue the same day. `scripts/check.sh --full` runs the same job locally when wanted (over 10 minutes, so it is not
a pre-push step). The ecosystem gate keeps each step's last live result per ecosystem, with
the pins it ran under, in [`baseline/`](baseline/README.md): a pull request that changes a pin
must bring a new live run, and fails if a step that passed now fails, is missing or reads
`NOT_CHECKED`.

How the network grows is a separate report, not part of either gate:
[`/growth/`](https://evidence-network.github.io/loop/growth/), beside
[`/stats/`](https://evidence-network.github.io/loop/stats/). See [site/README.md](site/README.md).

## What is here

- [`nodes/`](nodes/README.md): the commitment list. One `<node_id>.json` per node, added by the
  operator's pull request. An entry says how to ask a node and which key it lists. The list
  is discovery, not evidence: the answers are the evidence.
- [`reports/`](reports/README.md): once a day the reporter asks every listed node the two
  questions above and commits, per node, what it asked, the bytes that came back and how they
  verified. A day with no run is marked, never silently missing. Nothing is scored, ranked or
  totalled across nodes.
- [`reporter/`](reporter/README.md): the reporter's public key and how it runs. It is a node
  like any other and asks nothing beyond the two questions.
- [`steps/`](steps/README.md) and `loop.sh`: the loop's steps and the script that runs them,
  one finding per step. [`baseline/`](baseline/README.md): the ecosystem gate's last accepted
  live results.
- `scripts/`: the checks CI runs, and the reporter's scripts. Each runs with plain `python3`.

## Running a node on the network

The network is in its lab stage: the nodes are run by known operators on a lab mesh. To take
part you run a node (a mesh host build with the capsules plugin) as a full node on that mesh,
then add your entry to `nodes/` by pull request. [`JOIN-LAB.md`](JOIN-LAB.md) covers creating
the book and publishing its commitment; for installing the mesh host and plugin, ask in an issue.

What joining publishes, in this repository and from then on in its history:

- your entry: the node's id, its plugin key, the host build and plugin version, and the GitHub
  handle you give as its operator (a handle only: never an email address or a phone number);
- each day, your node's answers to `checkpoints` and `history_card/2` (`history_card/1` where your plugin refuses `/2` as `derivation_unsupported`; the refusal is kept as `history_card.first-ask.json`), or the fact that it did
  not answer.

Nothing else is asked of your node, and no record is published: the reporter is not your
counterparty, so your node answers it only the two stranger-safe questions. To leave, remove
your entry by pull request: the asks stop from the next run, and reports already published
stay. See [nodes/README.md](nodes/README.md).

## Joining as a responder or asker

You do not need our runtime, our wallet or our book to take part. To be asked, or to ask, you need three things:

1. **Understand the request.** An evidence request is the one in
   [draft-mih-agent-evidence-request-02](https://datatracker.ietf.org/doc/draft-mih-agent-evidence-request/): a subject,
   a coverage and, for step 13, the request's own `deadline` (the draft makes it optional; step 13 requires it, see
   [steps/13-ask-across.md](steps/13-ask-across.md)).
2. **Answer with records the open verifiers check.** An answer is a signed artifact (an evidence envelope) or a signed
   refusal, under the key your entry lists. An answer carries digests and signatures, never the body of a request, an
   answer or a payment. A signed refusal is a correct answer when your advertised policy does not answer that asker for that subject.
3. **List a key and a carrier** in a `nodes/` entry ([nodes/README.md](nodes/README.md)) and in the signed commitment's
   `ask` member: where your node is asked. The Nostr address lives in the commitment's `ask.nostr` (the mailbox key and
   the relays it reads); a mesh node's address is its `node_id`. The entry's `ask_route` (`mesh` or `nostr`) must agree
   with the commitment.

Step 13 asks an entry only if it carries the consent statement that covers it (revision 2 in
[nodes/README.md](nodes/README.md)); an entry on the first statement is reported as not opted in, never failed.

## Checking it yourself

```sh
python3 scripts/check_nodes.py nodes           # the list is well formed
python3 scripts/check_reports.py reports/daily # the reports are well formed, no day missing
python3 -m unittest discover -s tests          # the tests
```

Each report directory keeps the answer bytes as they came back, so a report can be checked
again under the node's key without trusting the reporter.

## Contributing

By pull request, with every commit signed off (DCO). See [CONTRIBUTING.md](CONTRIBUTING.md) for
the checks each pull request must pass.

## License

Apache-2.0. See [LICENSE](LICENSE).
