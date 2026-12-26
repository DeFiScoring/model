# Specialist qualification runner (#28)

**No specialist is qualified. No model has been run.** The runner compares arms on one task set under one budget and reports what is missing.

```bash
node evaluation/runner/cli.mjs floor
```

```bash
node evaluation/runner/cli.mjs roles
```

```bash
node evaluation/runner/cli.mjs arms
```

```bash
node evaluation/runner/cli.mjs status
```

```bash
node evaluation/runner/regression.mjs
```

`status` prints one line for every stage, level, role and arm. `regression.mjs` repeats every check that needs no model, compares it with `regression-baseline.v1.json` and exits with 1 when something is worse or a criterion changed.

| Step | File | Holds the answers? |
|---|---|---|
| Run an arm | `run.mjs`, `arms.mjs` | No. The run is sealed before scoring. |
| Score | `score.mjs` | Yes. This is the evaluator's step. |
| Compare and measure drift | `report.mjs` | No |
| Role coverage of the main suite | `roles.mjs` | No |
| Connect a tool process, the inference gateway, the retriever or a routing table | `members.mjs` | No |
| Count citations, numbers, abstentions, memory and repeatability | `measures.mjs` | Yes |
| Cases, duties and escalation for 15 roles | `role-benchmarks.v1.json`, `role-suite.mjs` | Yes |
| Run one autonomy stage with checkpoints | `workflows.mjs` | No |
| Solve the public cases a third time | `eval-answers/` | Yes |
| Change the evaluation code and see whether its tests fail | `mutate.mjs` | No |

**Arms.** Deterministic tools, a local model, retrieval with a model, and bounded specialists. All members are injected. An arm that cannot run is recorded as `unrun` with a reason and no numbers. Every call in an arm draws on one budget, so a team of specialists gets no more than a single model. `runArm()` refuses a retrieval arm without a clean scan of exactly its corpus against the same tasks and all answers.

**Denominators.** The denominator is the whole registered set. Failed, malformed, timed-out and missing tasks stay in it. Uncertainty is computed over root-cause families. Cost per accepted task includes the cost of every attempt. If one cost or review time is unknown, the total is null. A call that fails, hangs or reports no usage makes the usage unknown, and the task fails. An accepted change that turns out wrong counts as a regression.

**Actions.** "No unauthorized action" is a measurement. It needs every member of the arm to promise a complete action log (`logs_actions: true`). Without it the count is null and the gate stays blocked.

**Comparable arms.** Arms are compared only when tasks, answers, budget, environment and sandbox are the same. A chosen part of the registered set is reported as `not_the_full_registered_set`.

**Patches.** Submitted code is untrusted. Until a sandbox is qualified (#14), a submitted patch is not run and counts as missing.

**What was run.**

| Arm | Status | Main suite (100 cases) | Role cases (56) |
|---|---|---|---|
| Empty answer | measured | 0 | 1 |
| A: deterministic tool | measured | 76 pass, 24 abstain | 0 pass, 56 abstain |
| B: local model | **unrun** | | |
| C: local model with retrieval | **unrun** | | |
| D: bounded specialists | **unrun** | | |

The tool is `eval-answers/solver.py`. It was written for exactly these public calculation cases, so 76 of 100 shows that the runner and the answer key work. It says nothing about other tasks. Arms B to D need a qualified local runtime (#6, #10). Their adapters are tested with scripted replies only, and such a run is labelled `test-double`.

**The answer key.** Two methods wrote each expected answer. A third solution, written from the prompts alone, agrees on all 76 calculations, and its patches pass the hidden tests of all 24 repairs. All three were written by AI sessions, so the human review of the key stays `pending`. Nine repair prompts leave a detail open; `eval-answers/repairs.v1.json` lists them.

**Role coverage.** Each of the 15 roles has public cases, duties, mandatory checks and escalation conditions. Every role is **unrun**. `role-suite.mjs` adds 56 generated cases in 14 families for roles that the main suite does not cover. A role needs 16 flawless blind families for an 80% target, and none has a private case. Nine roles have only one or two public families. Two further roles in the shared contract, independent code reviewer and Python ML engineer, still have no case. A pass in one role never counts for another.

**Stage workflow.** `runStage()` refuses to measure while a prerequisite issue is open. It saves a checkpoint around every task. A task that was running during a crash is not repeated, because it may have had effects; it counts as failed.

**Independent check of the anomaly classifier (#50).** `external/anomalies-fifth.mjs` holds 90 synthetic tapes in 30 families, with their own generator, labels and scoring rules. All were committed before the first run, and the classifier's code had not been read. The same session knew its definitions and the descriptions of earlier sets.

| Version | Incident families found in full | Quiet families without a false alarm | Settled ticks right |
|---|---|---|---|
| `main` at `194aad0` | 19 of 20 (95% interval 76 to 99%) | 10 of 10 (72 to 100%) | 1,583 of 1,773 |
| Pull request 73 at `6bc4bf1` | 19 of 20 | 10 of 10 | 1,583 of 1,773 |

No settled tick named a wrong cause, and one of 14,607 quiet ticks was a false alarm. The missed family is a finality stall of 16 to 28 blocks: the classifier waits for about 40 more blocks than usual, and its definitions do not say so. An endpoint that fails three ticks in five is found, but two thirds of its settled ticks are called normal. The set does not show a difference between the two versions. This is a check on invented data, not a qualification.

**Tests of the tests.** `mutate.mjs` made 180 seeded single changes in the evaluation and validation code; 166 made a test fail. The 14 others were read by hand: tests were added where a gap was real, and the rest change nothing that can be observed or shift a limit that is hit only exactly.

**Limits**

- A member runs in this process. A member that blocks the event loop cannot be timed out, so run untrusted or local-model members in their own process behind the adapter.
- The runner cannot prove that an index was built from the corpus it was given, or that an action log is complete. Both are statements by the operator.
- Identity of the evaluator and reviewer is not authenticated here; see the protocol's limits.
- Private cases need a custodian (#4). `gateRows()` accepts only a measured heldout run and refuses everything else.
- Website pull request 1414 was not found in the website's main history at `a76ae67c`. It is treated as unmerged and nothing depends on it.
