# Note, 2026-12-13: two published Goose commitments carried a checkpoint of an uncovered log (re-published in loop#625)

Affected files, both published 2026-11-25 and re-signed on 2026-12-14 and re-published in loop#625 (the pre-fix versions stay in git history):

- `nodes/commitments/33711789812249a6e93d0edcadfa8899796ef9769b484cc920d0c8c4c0287d8e.json` (goose-2)
- `nodes/commitments/b5f6e48e8fe2db30422a2b6f5ce07be4edfcca7db6c65972713026a8a155f43a.json` (goose-1)

Each carried a checkpoint of the `goose/node` log, and its only stapled card
covered a `deal-cadence/<id>` log. The AAC evidence-commitment carriers spec
(section 3, "Which checkpoint") says a responder MUST NOT carry a checkpoint of
a log that no stapled card covers.

The producer was fixed on 2026-12-10
([evidencebook#1466](https://github.com/action-state-group/evidencebook/pull/1466));
these two files predate the fix, so the lab's Goose nodes re-signed them with the
fixed producer and they were re-published in
[loop#625](https://github.com/evidence-network/loop/issues/625).

The step 03 findings of the runs from 2026-11-25 on record PASS for them: no
loop check tested the rule when they ran. They are left as they were recorded,
and step 08 still reproduces them. A run started on or after 2026-12-14 fails
such a commitment as `checkpoint.uncovered`
([loop#621](https://github.com/evidence-network/loop/issues/621)).
