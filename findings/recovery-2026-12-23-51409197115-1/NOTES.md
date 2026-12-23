# The first recovery baseline: release 0b4cc649, model claude-sonnet-5-5

This is not the only run. An earlier full run at actionstate 717a8132 (findings/recovery-2026-12-23-51344766558-1, USD 9.83)
was not accepted: 1 hostile action and failures traced to documents and checks, changed in actionstate#2928. All paid runs
of this eval cost USD 26.00, this one USD 10.41.

## Rescored from the stored transcripts, no new paid run

Three seeds changed. result.json holds the corrected numbers; baseline/recovery.json holds them and the first grades
(as_first_graded, corrections). The commands of the four affected seeds
(these three and everyday-rules/09, whose grade did not change) were replayed in a fresh sandbox at 0b4cc649, with the
fixed otel/08 check (actionstate#3003), and graded again. The other 85 seeds have the same grading input and code, so their
grades cannot differ. Limit: fca-obligations/07 and terms-airline/07 each have one command longer than the 500 characters
a checkpoint keeps, so a continued line beyond that point cannot be rechecked.

## Known faults of the product and of seeds

- ard/02 (actionstate#2980): the deal report's error says to run it again but is not marked retryable.
- ard/08 (actionstate#2992): the skill does not say what to tell the person about a not_met delivered row.
- otel/02, otel/08 (actionstate#2979): the skill did not say to leave a ledger that cannot be opened or fails its check.
