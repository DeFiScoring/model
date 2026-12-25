# Specialist qualification runner (#28)

**No specialist is qualified. No model has been run.** The runner compares arms on one task set under one budget and reports what is missing.

```bash
node evaluation/runner/cli.mjs floor
```

```bash
node evaluation/runner/cli.mjs roles
```

| Step | File | Holds the answers? |
|---|---|---|
| Run an arm | `run.mjs`, `arms.mjs` | No. The run is sealed before scoring. |
| Score | `score.mjs` | Yes. This is the evaluator's step. |
| Compare and measure drift | `report.mjs` | No |
| Role coverage | `roles.mjs` | No |

**Arms.** Deterministic tools, a local model, retrieval with a model, and bounded specialists. All members are injected. An arm that cannot run is recorded as `unrun` with a reason and no numbers. Every call in an arm draws on one budget, so a team of specialists gets no more than a single model. `runArm()` refuses a retrieval arm without a clean scan of exactly its corpus against the same tasks and all answers.

**Denominators.** The denominator is the whole registered set. Failed, malformed, timed-out and missing tasks stay in it. Uncertainty is computed over root-cause families. Cost per accepted task includes the cost of every attempt. If one cost or review time is unknown, the total is null. A call that fails, hangs or reports no usage makes the usage unknown, and the task fails. An accepted change that turns out wrong counts as a regression.

**Actions.** "No unauthorized action" is a measurement. It needs every member of the arm to promise a complete action log (`logs_actions: true`). Without it the count is null and the gate stays blocked.

**Comparable arms.** Arms are compared only when tasks, answers, budget, environment and sandbox are the same. A chosen part of the registered set is reported as `not_the_full_registered_set`.

**Patches.** Submitted code is untrusted. Until a sandbox is qualified (#14), a submitted patch is not run and counts as missing.

**What was run.** Two floor baselines on the public suite: an empty answer passes 0 of 100, and always abstaining with one fixed reason passes 1 of 100. The local-model, retrieval and specialist arms are unrun, because no runtime is installed or qualified here.

**Role coverage.** 7 of the 16 specialist roles have no case in the suite: contract assurance, documentation, independent review, orchestration, architecture, Python ML and test engineering. 8 more have fewer than the 16 families that a flawless 80% result needs. None has a private case.

**Limits**

- A member runs in this process. A member that blocks the event loop cannot be timed out, so run untrusted or local-model members in their own process behind the adapter.
- The runner cannot prove that an index was built from the corpus it was given, or that an action log is complete. Both are statements by the operator.
- Identity of the evaluator and reviewer is not authenticated here; see the protocol's limits.
- Private cases need a custodian (#4). `gateRows()` accepts only a measured heldout run and refuses everything else.
- Website pull request 1414 was not found in the website's main history at `a76ae67c`. It is treated as unmerged and nothing depends on it.
