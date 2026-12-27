# Versions

[`versions.lock`](versions.lock) is the loop's dependency policy: what the loop's own runs build and run. One row per dependency:

```
<name> <repository> <ref>
```

`<ref>` is one of:

- `main`, or a branch prefix and `*` (`lab/asg-*`): a **floating** row. Every run resolves it, once, to the commit that
  branch (the newest `lab/asg-YYYY-MM-DD` for a `*` row) points at when the run starts, builds from that commit and
  records it. Allowed only on a repository of the `action-state-group`, `Mesh-LLM` or `ethanyzhang` owner.
- a full 40-hex commit SHA or a released version tag: a **fixed** row, which a pull request moves.

`scripts/check_versions_lock.py` refuses any other ref (a plain branch name, a short SHA).

## What floats and what is fixed

| Rows | Ref | Why |
| --- | --- | --- |
| the ASG repositories: `capsulectl`, `capsulectl-book`, `capsule-cli`, `capsule-viewer`, `evidencebook`, `evidencebook-crate`, `capsule-evidence-store`, `checkpointed-local-log`, `aac-rust`, `evidence-request`, `capsules-evidence-request`, `capsule-emit`, `aac-go`, `inference-deals`, `goose-g1`, `capsule-engine` | `main` | we iterate fast; a pin only hides a break or a fix on a dependency's main |
| `mesh-llm` | `lab/asg-*` (the newest `lab/asg-YYYY-MM-DD` branch of `ethanyzhang/mesh-llm`) | the lab host build floats like the demo nodes' build did (Steven, 2026-11-26); it was fixed at 3f8da458 from loop#518 until Mesh-LLM/mesh-llm#3066 (which step 06 needs) reached main on 2026-12-01, and floats again since loop#652 |
| `demo-mesh-llm` | fixed commit 3f8da458 (lab/asg-2026-11-26) | the build the demo nodes Brattain and Shockley run; the demo finding pins it, so it is a record, not a lag behind the lab row |
| `pay-lightning` | `main` | the payment plugin's own main |
| `capsules` | `main` | the plugin's own main; main's 0.1.25 failed live step 12 only through capsules-plugin#445 (fixed at 8294e632, verified on the lab, loop#524) |
| `demo-capsules` | fixed commit 251f6eb | the build the demo nodes Brattain and Shockley run; the demo finding pins it, so it is a record, not a lag behind main |
| `lexe-wallet` | fixed commit | a pull request not merged upstream, which no daily branch carries |
| `older-reader` | fixed release `actionstate/v0.45.0` | the published capsulectl and capsulectl-book that check answers under `evidence-interop/0` and `/1`, installed by the sha256 in `steps/older-reader.sha256`; main's books read `/3` only from evidencebook#3289 on, and a node with an older log keeps answering under the older versions. Findings name it when it read an answer |
| `reporter` | fixed commit | this repository's own reporter |

Temporary exception (2026-12-27): `goose-g1` is held at e6649809, the commit before actionstate#3289, because the history card
checker does not yet read the new log format (steps 03 and 12 fail on the Goose path). It goes back to `main` when it does.

A person outside ASG does not use these files: JOIN-LAB.md installs the latest published capsulectl and capsulectl-book binaries with `scripts/get_release_tools.py`, resolved at the time they run and digest-checked, so nothing is pinned by hand.

## What a run does

Every top-level run entry (`scripts/live_daily.sh`, `scripts/run_daily.sh`, `loop.sh`, CI's loop job, `scripts/check.sh --full`, and
`lab/lab.sh tools|check` when nothing resolved before them) calls `scripts/resolve_deps.py` once, before anything is built. It writes the run's
**snapshot**, `deps.json` (name, repository, ref, the commit, and the branch read), atomically, and exports its path as `LOOP_DEPS`.
Everything nested reads that file and never resolves again, so one run builds and judges against one set of commits even when a
repository's main moves while the run is going. A repository that cannot be reached, or has no such branch, stops the run naming it; there
is no fallback to an older commit. The test suites use made-up commits (`scripts/test_deps.py`) and never touch the network.

What the run builds from those commits:

- Go (`capsulectl`, `capsulectl-book`, `capsule-cli`, the Goose node's `capsulectl-deal`, `aac-go`): from a checkout at the commit. capsule-cli at its
  commit replaces the release actionstate's `go.mod` names, in a run-local `go.mod`, so the commit the run recorded is the one in the binary. The
  same go.mod replaces the viewer's Go module with the `report/viewer/go` of the run's `actionstate` commit, and the page runtime is staged from that commit's `report/viewer/ts/`
  (`scripts/pageruntime.sh --stage`, node and npm needed): step 11's report page is built by the viewer at that commit, `capsulectl.viewer-built`
  stamps what was built, and step 11 runs only the stamped binaries (loop#562). A host that runs step 11 needs node and npm for the setup and Chrome for the page's render check. The stapled history-card check stays on `capsule-cli`.
- Rust (steps 02, 05, `ledger-check`): the driver builds against checkouts of capsule-evidence (the capsule-evidence-store crate) and checkpointed-local-log, with agent-action-capsule and
  evidence-request patched to their checkouts where capsule-evidence's own requirements admit them (`steps/rust_main_deps.py`). A crate whose
  requirement does not admit another's main keeps the release it names (evidencebook main asked for agent-action-capsule ^0.13 while that
  repository's main was 0.15, until action-state-group/evidencebook#1154 moved it to 0.15.0); `bin/<driver>.deps.json` beside each driver records
  `checkout` or `registry <version>` for every crate, so an older release is on record and never silent. A direct dependency of a driver that does not
  resolve to its checkout fails the setup naming it.
- Python (`capsule-emit`): `pip install` of a checkout at the commit, its third-party dependencies held to `steps/01-seal.constraints.txt`; the venv's
  `pip freeze` is kept in `01-seal/built-from.freeze`.
- Lab binaries (`mesh-llm`, `capsules`, `pay-lightning`): built by whoever stages the lab (`lab/lab.sh stage`, LAB-BRINGUP.md), with a `BIN.commit`
  stamp naming the full commit; `lab/lab.sh check` fails naming the mismatch when a stamp is missing or is not the resolved commit, and
  `lab/lab.sh running` proves the nodes run those binaries by sha256.

## What a run records

- `RUN.json` (the reporter's day record) carries `dependencies`: `[{name, repository, sha}]` for every row of `versions.lock`, a floating row at the commit
  it resolved to and a fixed row at its pin. It replaces `versions_lock_sha256`; a run from before it keeps that field and still checks.
- A findings directory carries the snapshot as `deps.json`, and `steps/finding.py check` holds each finding's `pinned` entries to it: a floating row to the
  snapshot's commit, a fixed row to the current lock. A finding keeps verifying after main moves on.
- `scripts/live_daily.sh` puts the snapshot in its run record (`<name>.json`, `dependencies`).
- `baseline/live.json` records, per ecosystem, the fixed pins it ran under and the `dependencies` (commits) of the run it was taken from. Floating rows are not
  pins there: they move every run, so only the step results are compared (`scripts/ecosystem_gate.py`: a step that was PASS may not go red).

A red day names the exact commits that ran: read `dependencies` in that day's `RUN.json`, or `deps.json` in its findings.

## Moving a fixed row

Change that one line and open a pull request. A fixed row of the mesh baseline moves with a live run under the new pin and a baseline update
(`scripts/ecosystem_gate.py verify`; loop#503):

```diff
-lexe-wallet Mesh-LLM/lexe-wallet-plugin 9f830c1...
+lexe-wallet Mesh-LLM/lexe-wallet-plugin <new full SHA>
```

The lab build is a lab build, not a release. The `pay-lightning-pr-*` rows are retired (loop#565): ln-payments-plugin main carries every fix they
named, `lab/lab.sh stage` builds plain main and the lab roll installs it on the paying nodes. The `mesh-llm-pr-<N>` rows are retired: the lab branch squashes the open PRs onto main and names each in its commit
message, so a run carries them without a row.
