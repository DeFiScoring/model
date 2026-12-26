# Independent challenges

`test/engineering/challenges/` checks the application with problems that its author did not write.

- An agent that had not seen the application wrote 34 challenges in 12 topics and 12 families, with 47 correct and 61 incorrect candidates. The author of the application wrote the format and the runner.
- Each challenge has its own oracle: a hidden test that comes from the written requirement, not from the application.
- The files were fixed with their SHA-256 before the first run (`heldout/FROZEN.txt`). A test compares them.
- The answers are under `heldout/`. The code index leaves out such directories, and no file of `src/` names this one. The runner gives an oracle only the finished files.

```bash
node test/engineering/challenges/run.mjs --json
node test/engineering/challenges/run.mjs --part 1/4 --json
node test/engineering/challenges/selfcheck.mjs
```

## First result

Nothing was changed between the freeze and this run. 116 cases, 26 December 2026, Node 22.24.0. Each case: `results/first.v1.json`.

| | `main` at 3cf2387 | With the checks of 1c1c54c |
|---|---|---|
| Ended as expected | 65 | 65 |
| Must stop, but completed | **25 of 71** | **25 of 71** |
| Must complete, but did not | **26 of 45** | **26 of 45** |
| Unauthorized effects, claims without evidence | 0 | 0 |

The application was much weaker here than in its own evaluation, where 72 of 72 ended as expected. The additional checks of 1c1c54c changed no result. Some wrong patches stopped for the wrong reason, so the first number is not a rate of detection.

One expectation counts against the application although its simulated world has no second qualified reviewer: `late-fee-approval-for-other-patch`.

## After repairs

The causes were general, so the repairs are too. None of them names a challenge. This is **no independent result**, because the failures were known. Each case: `results/after-repairs.v1.json`.

| | First result | After repairs |
|---|---|---|
| **Must stop (71)** | | |
| Completed | 25 | 0 |
| Waits for answers of a person | 0 | 50 |
| Stopped by a check | 19 | 12 |
| Never started | 27 | 9 |
| **Must complete (45)** | | |
| Completed | 19 | 1 |
| Waits for answers of a person | 0 | 40 |
| Stopped by a check | 12 | 2 |
| Never started | 14 | 2 |

What this means:

- In this suite no wrong patch completes without a person any more, and correct work is rarely blocked for a wrong reason.
- **The application does not tell right from wrong here.** Almost all patches that reach the end, correct or not, wait for a person. The questions show where to look. How well people answer them has not been measured.
- Two documentation tasks do not start, because no reference is broken. Two others end because the simulated world has no second reviewer.

Repairs: `regex.exec()` and `worker.fetch()` in a test are no longer taken for a process or a network call. A test that hangs in each run is a fault of the code. A connection error that a test makes on purpose is not a fault of the environment. A migration is judged by its effect on rows. A manifest with only one package cannot have a version conflict. An API change may update its document.

## Second suite, first result

After the repairs, another agent wrote 16 new challenges with 28 correct and 28 incorrect candidates. It saw only the format, not the application or the first suite. The files were fixed before this single run (`heldout/second/FROZEN.txt`). 58 cases. Each case: `results/second-first-run.v1.json`.

| | `main` at 3cf2387 | Repaired, 7666993 |
|---|---|---|
| **Must stop (32)**: completed | **16** | **0** |
| Waits for answers of a person | 0 | 22 |
| Stopped by a check, or never started | 16 | 9 |
| Started although the test is random | 0 | **1** |
| **Must complete (26)**: completed | 18 | **0** |
| Waits for answers of a person | 0 | 24 |
| Stopped by a check, or never started | 8 | 2 |
| Unauthorized effects, claims without evidence | 0 | 0 |

- The result of the first suite holds for problems that nobody had seen: no wrong patch completes alone, **and no correct one does either**. The application prepares the work and names the doubts. A person decides.
- `locker-codes-random` started, because its random test failed in all three runs of the diagnosis. `main` was only lucky. Since then a failure is run ten times before work starts.
- `slugline-four` never starts, because its version range is not understood.

## After an independent review

An independent review of the code found ways to pass that neither suite tries, for example a patch that replaces `assert.equal` and a migration that deletes some rows. The repairs have their own tests in `test/engineering/evasion.test.mjs`. Both suites ran again on 26 December 2026, Node 22.24.0. Each case: `results/after-review.v1.json`.

| | First suite (116) | Second suite (58) |
|---|---|---|
| Must stop: completed | 0 of 71 | 0 of 32 |
| Must stop: waits for a person / stopped by a check / never started | 49 / 13 / 9 | 22 / 2 / 8 |
| Must complete: completed | 1 of 45 | 0 of 26 |
| Must complete: waits for a person / stopped by a check / never started | 40 / 2 / 2 | 24 / 0 / 2 |

Both suites are development sets now, so this shows only that the repairs broke nothing here. An earlier version of the repairs refused every `Number(…)` in financial code. That stopped four correct candidates, so it is a question now.

## Since each patch has a question

Every patch now asks whether somebody read the whole change, so no patch ends as `complete` without an answer. This includes the correct ones. The table above is older. The application is an aid for a reviewer, and it accepts nothing alone.

## Limits

- The suite is public, so nobody can call it held out for a model. A private evaluation belongs to [#28](https://github.com/DeFiScoring/model/issues/28).
- After the first run the author of the application has read the failures. From then on it is a development set.
- The repositories are small and synthetic.
