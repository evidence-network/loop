# Workflows: which paths run the slow required checks

The two slowest required checks, `reports` (about 9 minutes) and `site` (about 8), run their heavy steps on a pull
request only when it changes a path the job reads. The rule is one script, `scripts/ci-paths.py`, called by the first
step of each job (`id: paths`); every heavy step is `if: steps.paths.outputs.run == 'true'`.

The job always runs and always reports under its own name, so the repository ruleset's required checks
(`reports`, `site`) stay as they are. A pull request that changes none of the paths below finishes each check in the time
it takes to check out and run the script (seconds), with the heavy steps shown as skipped.

Every other event runs both jobs in full: a push to main, the nightly schedule (`30 3 * * *` for `reports`, `30 2 * * *` for
`site`) and `workflow_dispatch` (the daily live harvest dispatches both on its branch). A diff that cannot be read
(`git fetch` of the base commit fails) also runs in full.

## How the table was found

- A test module reads what it names, and what those files name in turn: `scripts/test_impact.py` (loop#489) reads
  Python and shell for path strings, pathlib chains and imports. `ci-paths.py JOB --inputs` prints the resulting list.
- The job's own workflow steps are read the same way, plus the inputs the steps use without writing them as a path the
  reading can see (a bare `--findings findings`, `f"reports/{set}"`): the `EXTRA` table in `ci-paths.py`.
- `scripts/ci-paths.py` and its test name patterns and samples, not inputs, so they are read for nothing.
- A file is **skipped only if it is both outside that list and matches a skip pattern** below. The reading is heuristic
  (a path built with `os.path.join` is invisible to it), so the patterns are the second key: data and code that no
  pattern names always run the job, whether or not the reading placed them.

## `reports` (reports.yml)

Steps: `python3 scripts/unittest_parallel.py discover -s tests` (every `tests/test*.py`), then
`python3 scripts/check_reports.py reports/daily`.

| Input | Read by | Needs the run |
| --- | --- | --- |
| `tests/**` (modules, helpers, fixtures) | the discover step | yes |
| every script, step program and library a test names or imports: `scripts/`, `steps/`, `lab/`, `site/`, `status/`, `ops/`, `loop.sh` | the test modules | yes |
| data the tests read: `findings/`, `stats/data/`, `nodes/`, `population/`, `lab/runs/`, `reports/`, `bindings/` | the test modules, `check_reports.py` | yes |
| `reports/daily/**`, `scripts/check_reports.py`, `scripts/report_layout.py`, `scripts/check_versions_lock.py` | the check step | yes |
| the workflow files tests read (`.github/workflows/*.yml`, `.github/*.py`, `.github/scripts/`) | the test modules | yes |
| `versions.lock` | the step tests | yes (always) |
| `.github/workflows/reports.yml`, `scripts/ci-paths.py`, `scripts/test_impact.py`, `scripts/unittest_parallel.py` | the job's own definition | yes (always) |
| any other tracked path not named by a skip pattern | unknown | yes |
| `docs/**`, `*.md`, `LICENSE`, `.gitignore`, `.asg-local-check`, `.github/CODEOWNERS` that no test reads | nothing | **no** |

## `site` (stats.yml)

Steps: the seven test modules `test_site`, `test_status_page`, `test_stats_redesign`, `test_stats_contrast`,
`test_rehearsal`, `test_watch`, `test_growth` (the `-p` names in the workflow); the fixture page diff; dependency
resolution (`scripts/test_deps.py`, `resolve_deps.py`, `hydrate_findings.py`); each `steps/*.setup.sh`; `loop.sh --stage 1`;
`site/build.py`, `site/watch.py`, `site/growth.py` (which reads git history of `nodes/`); `scripts/check_personal_data.py`;
the headless render; `.github/leak_lint.py` over the built site.

| Input | Read by | Needs the run |
| --- | --- | --- |
| the seven test modules and what they name (their fixtures `tests/fixtures/stats/**`, `tests/fixtures/watch*/**`, helpers) | the test steps | yes |
| `site/**`, `status/**` | the build steps | yes |
| `loop.sh`, `steps/**`, `lab/**`, `reporter/**`, `baseline/**` | stage 1, the setup steps | yes |
| `stats/**`, `findings/**`, `nodes/**`, `population/**`, `bindings/**` | the build steps, `hydrate_findings.py` | yes |
| `scripts/test_deps.py`, `resolve_deps.py`, `hydrate_findings.py`, `check_personal_data.py`, `.github/leak_lint.py`, `.github/scripts/**` | the steps | yes |
| `versions.lock` | the dependency steps | yes (always) |
| `.github/workflows/stats.yml`, `scripts/ci-paths.py`, `scripts/test_impact.py`, `scripts/unittest_parallel.py` | the job's own definition | yes (always) |
| any other tracked path not named by a skip pattern (for example another `scripts/` file, a test helper or a fixture) | unknown | yes |
| `tests/test_*.py` that none of the seven modules names, `.github/workflows/*.yml` other than `stats.yml` | nothing | **no** |
| `docs/**`, `*.md`, `LICENSE`, `.gitignore`, `.asg-local-check`, `.github/CODEOWNERS` that no module names | nothing | **no** |

The skip patterns are `SKIP` in `scripts/ci-paths.py`; `tests/test_ci_paths.py` decides sample change sets for each job
(needs the run, skips, touches the workflow file), checks that no pattern-matched file the reading places is skipped,
and that both workflows gate every heavy step.

## Try it

    python3 -B scripts/ci-paths.py reports --paths docs/design/next-step-definitions.md --explain   # run=false
    python3 -B scripts/ci-paths.py site --paths site/build.py --explain                              # run=true
    python3 -B scripts/ci-paths.py site --inputs                                                     # what the job reads
