# What loop builds against each sister repository's main

Before merging a breaking change to one of these repositories, check the callers in its row. The daily live run builds
each setup at that repository's `main` (versions.lock) and stops when one fails (loop#743).
`.github/workflows/drivers.yml` runs the same builds each morning, and tests/test_drivers_list.py holds the first two
columns to the setups and versions.lock.

| Sister repository | Setups that build from its main | loop's own code that calls its API |
|---|---|---|
| action-state-group/actionstate | `12-join`, `goose` | |
| action-state-group/agent-action-capsule | `01-seal`, `02-book`, `05-deal` | |
| action-state-group/capsule-cli | `12-join`, `capsule-cli`, `goose` | |
| action-state-group/capsule-emit | `01-seal` | |
| action-state-group/capsule-evidence | `02-book`, `05-deal` | `steps/02-book.d`, `steps/05-deal.d` |
| action-state-group/capsule-engine | `goose` | |
| action-state-group/checkpointed-local-log | `02-book`, `05-deal`, `ledger-check` | `steps/02-book.d`, `steps/05-deal.d`, `steps/ledger-check.d` |
| action-state-group/evidencebook-skills | `10-judge` | |
