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

## Limits

- The suite is public, so nobody can call it held out for a model. A private evaluation belongs to [#28](https://github.com/DeFiScoring/model/issues/28).
- After the first run the author of the application has read the failures. From then on it is a development set.
- The repositories are small and synthetic.
