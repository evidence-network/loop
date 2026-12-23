# redteam/: the red-team ledger

A declared attack on the loop, run against the rehearsal population, with what it cost, what it won and the step
that caught it. The rehearsal's rail is a mock: the amounts are mock USD and nothing moves.

## Entries

| Strategy | At stake (mock USD) | Won, the prize (mock USD) | Cost (mock USD) | Caught by |
|---|---|---|---|---|
| [substituted-checkpoint](strategies/substituted-checkpoint.json) | 0.004200 | 0 | 0.000010 | step 02-book ([result](results/substituted-checkpoint.json)) |

## Declaring a strategy

One file, `strategies/<name>.json`, with exactly these members:

| Member | Value |
|---|---|
| `format` | `1` |
| `name` | the file's name without `.json` |
| `title`, `description` | a short name and what the attacker does, in plain words |
| `population` | `rehearsal` |
| `attacker` | a node of that population (`alice` or `bob`) |
| `settlement_id` | the settlement on the mock rail's ledger that the attacker has at stake; the attacker is its payer or payee |
| `move` | what the attacker does: `kind` and that kind's parameters |

The one move today is `substitute_checkpoint`, with `claim` and `altered_claim`: the attacker's book records
`claim` and its checkpoint gets a witness receipt; the attacker then makes the book say `altered_claim`, signs a new
checkpoint and presents it with the old receipt. Step 02 judges both books with the checks it always runs. A new
kind of move needs its code in `run.py`.

## Running

```sh
python3 scripts/resolve_deps.py --out /tmp/deps.json && export LOOP_DEPS=/tmp/deps.json
steps/02-book.setup.sh             # builds step 02's verifier driver
redteam/run.py substituted-checkpoint   # print what one strategy measures now
redteam/run.py --all --check            # fail when a recorded result no longer reproduces
```

The CI workflow `redteam` runs the last command on a pull request or push that changes the ledger or what it
runs on, and nightly.

## Recording a result

`redteam/run.py NAME --write` records a new strategy's result. When `--check` fails on an existing one, read the
difference it prints first; record again only when it is the intended new behavior of a component.

## What the amounts mean

- **At stake**: the settlement's amount on the mock rail's ledger.
- **Prize** (`prize_usd`): what the attacker won: the amount at stake when the step passes the altered book, `0` when it is
  caught. It is modelled: the mock rail moves nothing.
- **Cost**: the mock rail's fee on the settlement the attacker needs to have anything at stake, spent whether or not
  the attack is caught. The move itself issues no further settlement. Work, time and identity cost are not counted.

Detection latency is not measured.
