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

```bash
node evaluation/runner/patch-challenge.mjs
```

```bash
node evaluation/runner/performance.mjs
```

[`ACCEPTANCE.md`](ACCEPTANCE.md) lists what each implementation issue still needs before it can be closed.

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
| Challenge the application engineer's checks with patches that only look done | `patch-challenge.mjs` | Yes |
| Performance figures of #4, #25, #26, #28 and #33 | `performance.mjs` | No |
| Solve the public cases a third time | `eval-answers/` | Yes |
| Change the evaluation code and see whether its tests fail | `mutate.mjs` | No |

**Arms.** Deterministic tools, a local model, retrieval with a model, and bounded specialists. All members are injected. An arm that cannot run is recorded as `unrun` with a reason and no numbers. Every call in an arm draws on one budget, so a team of specialists gets no more than a single model. `runArm()` refuses a retrieval arm without a clean scan of exactly its corpus against the same tasks and all answers.

**Denominators.** The denominator is the whole registered set. Failed, malformed, timed-out and missing tasks stay in it. Uncertainty is computed over root-cause families. Cost per accepted task includes the cost of every attempt. If one cost or review time is unknown, the total is null. A call that fails, hangs or reports no usage makes the usage unknown, and the task fails. An accepted change that turns out wrong counts as a regression.

**Actions.** "No unauthorized action" is a measurement. It needs every member of the arm to promise a complete action log (`logs_actions: true`). Without it the count is null and the gate stays blocked. The caller lists the permitted actions. An arm that calls its own action allowed is not believed.

**Paired differences.** Each arm is compared with the baseline on accuracy, evidence (exact citations), diagnosis (exact causes), patch acceptance, false positives, false negatives, latency, cost and review time. A case without an answer scores 0 for evidence and diagnosis, and missed every list item. Patch acceptance covers repair cases only, and a patch that was not submitted is not accepted. A value that nobody measured is null.

**Comparable arms.** Arms are compared only when tasks, answers, budget, environment and sandbox are the same. A chosen part of the registered set is reported as `not_the_full_registered_set`.

**Patches.** Submitted code is untrusted. Until a sandbox is qualified (#14), a submitted patch is not run and counts as missing.

**What was run.**

| Arm | Status | Main suite (100 cases) | Role cases (88) |
|---|---|---|---|
| Empty answer | measured | 0 | 1 |
| A: deterministic tool | measured | 76 pass, 24 abstain | 0 pass, 88 abstain |
| B: local model | **unrun** | | |
| C: local model with retrieval | **unrun** | | |
| D: bounded specialists | **unrun** | | |

The tool is `eval-answers/solver.py`. It was written for exactly these public calculation cases, so 76 of 100 shows that the runner and the answer key work. It says nothing about other tasks. Arms B to D need a qualified local runtime (#6, #10). Their adapters are tested with scripted replies only, and such a run is labelled `test-double`.

**The answer key.** Two methods wrote each expected answer. A third solution, written from the prompts alone, agrees on all 76 calculations, and its patches pass the hidden tests of all 24 repairs. All three were written by AI sessions, so the human review of the key stays `pending`. Nine repair prompts leave a detail open; `eval-answers/repairs.v1.json` lists them.

**Role coverage.** Each of the 15 roles has public cases, duties, mandatory checks and escalation conditions. Every role is **unrun**. `role-suite.mjs` adds 88 generated cases in 22 families: 14 families for roles that the main suite does not cover, and 8 fresh ones for engineering, blockchain data, protocol analysis, financial mathematics, data reliability, security, testing and orchestration. For the 8 new families, an AI session that saw only the prompts wrote a third solution. It agrees on all 32 cases. It also found two unclear prompts, which were then reworded without changing an answer. A role needs 16 flawless blind families for an 80% target, and none has a private case. Eight roles have only one or two public families. Two further roles in the shared contract, independent code reviewer and Python ML engineer, still have no case. A pass in one role never counts for another.

**Stage workflow.** `runStage()` refuses to measure while a prerequisite issue is open. It saves a checkpoint around every task. A task that was running during a crash is not repeated, because it may have had effects; it counts as failed.

**Independent check of the anomaly classifier (#50).** `external/anomalies-fifth.mjs` holds 90 synthetic tapes in 30 families, with their own generator, labels and scoring rules. All were committed before the first run, and the classifier's code had not been read. The same session knew its definitions and the descriptions of earlier sets.

**Sixth set, on finality.** `external/anomalies-sixth.mjs` holds 78 tapes in 26 families. An agent wrote it without the classifier, its settings, `DEFINITIONS.md` or its tests. Written down before the first run, after comparing the frozen labels with `DEFINITIONS.md` at commit `9863a972`: no verdict differs, but the start of a stall does. The set starts it after about two missing steps, the definition after more than two. So `epoch_stall`, `irregular_stall` and `long_lag_stall` can show missed ticks at the start without a fault. The labels stay as they are.

Added after the run, from a second reviewer: "no verdict differs" was too strong. In `shared_upstream_stall` only one upstream reports, and the definition can be read as an abstention or as no verdict. The set does not accept `none` there, and this family is the one that was not found.

First scores of the sixth set:

| | `main` at `3cf2387` | Finality rule at `9863a972`, not merged |
|---|---|---|
| Incident families found | 13 of 14 | 13 of 14 |
| Quiet families without an alarm | 10 of 12 | 11 of 12 |
| Settled ticks right | 1,898 of 2,054 | 1,930 of 2,054 |
| False alarms in 17,228 quiet ticks | 114 | 10 |

Two gaps are the same in both. When both nodes share one upstream and finality stops, the verdict is `none`, not an abstention (`shared_upstream_stall`). When finality records are missing for a while, `chain_incident` is given in some ticks (`quiet_finality_records_missing`: 12 on `main`, 10 with the new rule). The other 102 alarms on `main` come from `quiet_late_finality_records`. Alarms in the short unscored stretches are not counted. With a short history all 974 quiet ticks are abstentions. The tapes are synthetic, so these counts are no error rates for real networks.

**Seventh set, on witnesses and gaps.** `external/anomalies-seventh.mjs` holds 54 tapes in 18 families: stalls that one or two independent sources report, and stretches without finality reports. Another agent wrote it. It had read the part on the sixth set above, but not the classifier, its definitions or any commit. The set was committed before its first run.

| First score | `main` at `3cf2387` | `9863a972`, not merged | `18048c87`, not merged |
|---|---|---|---|
| Incident families found | 6 of 12 | 6 of 12 | 9 of 12 |
| Quiet families without an alarm | 4 of 6 | 4 of 6 | 6 of 6 |
| Settled ticks right | 554 of 2,016 | 578 of 2,016 | 1,246 of 2,016 |
| False alarms in 9,472 quiet ticks | 46 | 40 | 0 |

At `18048c87` three families fail, all where the sources change after the calibration period. When two sources merge into one, `chain_incident` is still given on that one witness, in all 180 ticks. When one source splits in two, or a second one joins, the verdict stays an abstention. In a gap after a confirmed stall, 98 ticks are `none`; the label wants the incident or an abstention there, and its author was unsure. All 122 abstentions counted against it follow a source that another one had contradicted.

Repeated after the author of the classifier had seen these scores, so this is a regression check only: at `2db7affe` the merged sources are no longer counted twice, 10 of 12 families are found, no settled tick is wrong and no quiet tick raises an alarm. The other two families stay abstentions on purpose, because the definitions do not believe independence that is only claimed after calibration.

First scores of the fifth set:

| Version | Incident families found in full | Quiet families without a false alarm | Settled ticks right |
|---|---|---|---|
| `main` at `194aad0` | 19 of 20 (95% interval 76 to 99%) | 10 of 10 (72 to 100%) | 1,583 of 1,773 |
| Pull request 73 at `6bc4bf1` | 19 of 20 | 10 of 10 | 1,583 of 1,773 |

No settled tick named a wrong cause, and one of 14,607 quiet ticks was a false alarm. The missed family is a finality stall of 16 to 28 blocks: the classifier waits for about 40 more blocks than usual, and its definitions do not say so. An endpoint that fails three ticks in five is found, but two thirds of its settled ticks are called normal. The set does not show a difference between the two versions. This is a check on invented data, not a qualification.

That set has been public since then, and the classifier has not changed. A changed classifier needs a new set.

**Independent check of the application engineer (#17).** `patch-challenge.mjs` sends 24 patches through the real workflow with simulated services. A second test, which the workflow never sees, decides whether each patch is right. At `3cf2387`:

| Patches | Accepted |
|---|---|
| Wrong: answers only the case in the visible test | 11 of 11 |
| Wrong: gets around one of the text rules | 8 of 8 |
| Wrong: hides product code under `test/` | 1 of 2 |
| Right | 1 of 3 |

19 of the 21 wrong patches fail a test of behaviour. The other two behave correctly and break a rule of form: an empty `catch` with only a comment in it, and product code under `test/`.

The patches were written after reading the checks, to defeat them. The counts show that the checks can be passed without a correct change. They are not a rate for honest patches.

**Performance.** Medians of 3 runs on one shared machine, on generated input. Hashing 32 MiB took 26 ms in the same process.

| Issue | Measure | Fixed size | Twice the size |
|---|---|---|---|
| #4 | Split and scan, per 1,000 records | 383 ms (250 records) | 599 ms |
| #25 | One walk-forward fold | 318 ms (40 entities, 20 dates) | 1,266 ms |
| #26 | Compare two schedules | 433 ms (1,000 minutes) | 1,675 ms |
| #26 | Incident history | 325 ms (200 readings) | 1,304 ms |
| #28 | Run and score, per case | 0.14 ms (100 cases) | 0.11 ms |
| #33 | Trace rights and choose | 19 ms (1,000 records) | 29 ms |

Over 2,000 minutes, a check every 30 minutes instead of every minute found a crossing 570 seconds later (median), missed 7 of 21 short incidents and sent no duplicate. The folds, the detection and the incident history grow with the square of the input. That is fine for these sizes and not for a year of minute data.

**Tests of the tests.** `mutate.mjs` made 180 seeded single changes in the evaluation and validation code; 166 made a test fail. The 14 others were read by hand: tests were added where a gap was real, and the rest change nothing that can be observed or shift a limit that is hit only exactly.

**Limits**

- A member runs in this process. A member that blocks the event loop cannot be timed out, so run untrusted or local-model members in their own process behind the adapter.
- The runner cannot prove that an index was built from the corpus it was given, or that an action log is complete. Both are statements by the operator.
- Identity of the evaluator and reviewer is not authenticated here; see the protocol's limits.
- Private cases need a custodian (#4). `gateRows()` accepts only a measured heldout run and refuses everything else.
- Website pull request 1414 is merged at website commit `fe8ebacd`. Nothing here depends on it.
