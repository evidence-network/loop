# Contributing

Changes come in by pull request. Each pull request runs these checks, and all of them must pass
before it merges:

- `nodes`: the commitment list is well formed (`python3 scripts/check_nodes.py nodes`).
- `reports`: the tests, and the reports are well formed
  (`python3 -m unittest discover -s tests`, `python3 scripts/check_reports.py reports/daily`).
- `personal-data`: no email address, phone number or public IP address in `nodes/` or
  `reports/` (`python3 scripts/check_personal_data.py`).
- `leak-lint`: no internal workflow text. Its term list is a repository secret, so a pull
  request from a fork sees only pass or fail; a maintainer can tell you what matched.
- `dco`: every commit is signed off.

`reports` and `site` always report, but a pull request that changes none of the paths they read (for example only
`docs/`) skips their heavy steps and passes in seconds; the paths are in `.github/workflows/README.md`.

A code owner (`.github/CODEOWNERS`) reviews each pull request.

## Check locally before you push

Before every push: `scripts/check.sh` (it prints its own time at the end). Its unit tests are only the modules
the change can affect (`scripts/test_impact.py` reads what each test module names and imports; a code change it
cannot place runs them all, as does `LOOP_TESTS=all`; with `ASG_CHECK_BASE` set to a commit the branch descends
from, only changes since that commit count), one process per test class in parallel
(`scripts/unittest_parallel.py`); the `reports` workflow runs every module on each pull request that
`scripts/ci-paths.py` selects it for, after each merge
and nightly, and a red run on main or a nightly opens a `ci-red` issue. Pull requests run only the fast set.

The `reports` workflow installs no step tools, so tests that need one skip there. `scripts/check.sh` runs those
of the `loop` job's step tests that the change can affect, with the tools it builds for the site
(evidence-network/loop#760), and skips the rest of the job (stage 1 strict, the cross
stage, steps 10 and 11 and the unaffected tests). The `step01-pins` workflow runs step 01's setup and tests on a pull
request that changes `steps/`, `tests/` or the pins. It is a heavy suite, about 17 minutes on an Apple-silicon Mac (timed job by job,
evidence-network/loop#489, before evidence-network/loop#495 and evidence-network/loop#498 cut one Goose rehearsal
from about 7 minutes to about 2), so it is not a pre-push step: CI runs it
after each merge that changes anything outside the `paths-ignore` list of `.github/workflows/loop.yml` and nightly,
and a failure there opens a `ci-red` issue the same day, fixed or reverted that day. `scripts/check.sh --full` runs
it locally when you want it before a push (needs go, cargo, openssl 3, bash 4+, GNU `timeout`, `flock`, Google
Chrome and network for the pinned tools). The leak scans need the `LEAK_LINT_TERMS` secret and run only in CI.

## Sign your commits off (DCO)

Each commit carries a `Signed-off-by:` line with your name and the email address you commit
with:

```sh
git commit -s -m "nodes: add <node_id>"
```

By signing off you certify the [Developer Certificate of Origin](https://developercertificate.org/):
that you wrote the change, or otherwise have the right to submit it under this repository's
license (Apache-2.0, see `LICENSE`). Forgot? `git commit --amend -s`, or for several commits
`git rebase --signoff main`, then force-push your branch.

## No personal data

This repository is public and keeps its history. Give a GitHub handle as a node's contact;
never an email address, a phone number or a home address. Anything removed later stays in the
history.
