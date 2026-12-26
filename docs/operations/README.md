# Simulated engineering lifecycle

`src/operations/` takes one change from a proposed task to a release decision, against a GitHub that exists only in memory. Issue: [#51](https://github.com/DeFiScoring/model/issues/51). Status: **simulation, not qualified**.

It cannot merge, deploy, publish or force a push, because those operations do not exist in it. It has no network code, and it refuses every transport except its own simulator.

```bash
npm run dsi -- operations evaluate --variants 2 --random 100
npm run dsi -- operations states
npm run dsi -- operations ci --input FILE
npm run dsi -- operations evaluate --authority test
node test/operations/interop.mjs
```

`evaluate` exits with 1 if any workflow ends in a way that breaks a rule. `ci` exits with 1 unless CI is accepted. What to do in an incident is in [RUNBOOK.md](RUNBOOK.md).

## Files

| File | Purpose |
|---|---|
| `states.mjs` | 22 states, every allowed transition, its evidence and its preconditions |
| `ledger.mjs` | Append-only record in SQLite. Workflow state is always derived from it |
| `operations.mjs` | The complete list of effects, their keys and how each one is undone |
| `executor.mjs` | Sends an operation at most once and clears up unclear outcomes |
| `simulator.mjs` | The in-memory GitHub with its faults |
| `reviews.mjs`, `authority.mjs` | Reviewer choice, judgement of reviews, and the stand-in for the authorization of #47 |
| `port.mjs` | Connects the authorization of #47 with test identities |
| `ci.mjs` | Accepts or refuses CI and explains the first failure |
| `release.mjs`, `incident.mjs` | Release candidate bundles and incident reports |
| `workflow.mjs` | Takes one step at a time |
| `audit.mjs` | Compares what the simulator saw with what was recorded |
| `evaluation/` | Synthetic people, logs, scenarios and measurement |

## States

| Phase | States |
|---|---|
| Preparation | `task_proposed`, `scope_verified`, `ownership_verified`, `dependency_ready` |
| Candidate | `branch_proposed`, `commit_prepared`, `tests_running`, `tests_passed`, `tests_failed`, `revised_candidate` |
| Review | `draft_pr_prepared`, `review_requested`, `changes_requested` |
| CI | `ci_pending`, `ci_failed`, `ci_accepted` |
| Release | `release_prepared`, `decision_pending` |
| Stopped | `escalated` |
| Finished | `completed_simulation`, `rolled_back`, `aborted` |

Whatever is not in the transition table is denied. A transition also needs its evidence, and its preconditions are checked again at that moment. The last step checks review, CI and release once more, together with a person's signature for exactly that release candidate.

An escalated workflow moves only when a person signs `resume`, `rollback` or `close` for exactly that state.

- `resume` returns to the state that was left, so it skips no gate.
- `rollback` undoes everything that can be undone.
- `close` ends a workflow that left nothing behind. It is refused while a late request could still arrive.

## Effects happen at most once

GitHub knows no idempotency keys, so the simulator does not either. A repeated comment is a second comment, and a request that timed out can still arrive later.

1. The operation gets a key from workflow, kind and arguments. The key is the same on every machine and after every restart.
2. It is written to the ledger before it is sent. The database allows each attempt only once.
3. Right before sending, the ledger is asked once more: no stop, still this worker, still this attempt.
4. If the reply is lost, the executor looks for the effect. Pull requests, comments and draft releases carry the key in their text. The key alone is not enough: the object must also come from the same account.
5. If nothing is there, the kind of operation decides:

| A second send | Operations | Then |
|---|---|---|
| Is refused by the service | Branch, commit, draft pull request, delete branch | Send again |
| Changes nothing | Reviewers, close, delete draft release | Send again |
| Adds a second object | Comment, rerun, draft release | Never send again without a person |

A person decides after `inspect()`, which waits until a late request can no longer arrive. That limit is 150 seconds in the simulation. It is an assumption, not a promise by GitHub.

## Reviews

- One code reviewer and one security reviewer, chosen by expertise. They must be different people, and neither can be the author or another account of the author.
- A review counts for one patch digest. A new commit, an expired signature, a lost right or a reopened thread ends the approval, also after CI and in the release state.
- An objection by any registered reviewer counts, also if somebody else was assigned. It holds until that reviewer signs something newer or the patch changes. Time does not end it, and neither does a restored ledger. Losing the right to review does.
- Another open pull request for the same issue or files stops the work before a commit is prepared, before the release and before the decision. A pull request that does not say which files it changes counts as one that could touch them.
- A person counts as the same person in any letter case.
- The ledger refuses a receipt that finished in the future. It needs the threads of the pull request for an approval. Threads carry no signature, so the ledger believes its caller on them.
- A reviewer who abstains, loses the right or does not answer in 8 hours is replaced once. If nobody is left, a person decides.

### Who checks the signatures

| | `MockAuthority` | `AuthorityPort` |
|---|---|---|
| Checks | Ed25519 in the format of #40 | The authority of [#47](https://github.com/DeFiScoring/model/issues/47): trust policy, revocations, epochs, halt |
| A person's approval | Used once in this ledger | Also consumed at the authority. If the step fails, the authority records `not_done` and a new approval is needed |
| Keys | Anyone can derive them | Made for one run and kept in memory |
| Status | Not qualified | **Not qualified.** Test identities only, and no independent review |

`operations evaluate --previous REPORT` compares with an earlier report of the same workflows. It fails when time or memory grew by more than half, when there are more retries or lost effects, or when an outcome changed.

`operations evaluate --authority test` runs everything with the authority. The default is `mock`. The executor refuses anything else, also a class that is derived from the port.

- An approval names the task, issue, repository, base revision, step and ledger generation. An approval for a release also names which question it answers: after a "no" and a restart, the same release needs a new signature.
- An approval for a release must be signed after the question was asked, with either authority.
- The ledger judges the signed reviews itself, and refuses an approved verdict that they do not carry. It cannot check CI in the same way, because CI results are not signed. It believes the engine there.
- Each event is checked against its hash when a process first reads it. A changed row stops the work with `ledger_damaged`. Somebody who can write the ledger and the anchor can still replace both.
- The verifier must be in the registry with the person behind the account. It may not be the author, in any spelling or through a second account, and that person does not review the same patch. Any role may run the tests. The registry is copied at the start. One without a person for an account, or with one ID twice, is refused. Otherwise it is trusted: a wrong person in it is not found.
- A halt at the authority stops every effect and ends all approvals. Objections stay.
- After a crash between the two records, `port.recover(ledger)` asks the ledger what happened.

## CI

Only `passed` counts. Skipped, canceled, missing, pending, stale, ambiguous and unknown checks do not, and the verdict's own summary is ignored.

`analyze()` finds the earliest line that means something, ignores passed tests, warnings and lines that only repeat that something failed, and returns a kind, a confidence, other possible causes and missing evidence.

| Kind | Next step |
|---|---|
| Unit or integration test, build, type, lint | New candidate, at most 3 |
| Flaky, environment, canceled, timeout, incomplete artifact | One rerun. A check that is still running goes to a person |
| Dependency, missing check, stale commit, unknown | A person |

A reproduction is only proposed. Its command comes from a fixed table, never from the log. Log text does not leave the module except as a shortened, cleaned test name and a path that exists in the repository.

## Pinned interfaces

| Pull request | Commit | What was compared |
|---|---|---|
| [#38](https://github.com/DeFiScoring/model/pull/38) | `29bf9bbab12ce874ca0105c4b21f81e1591d49f4` | CI verdict |
| [#40](https://github.com/DeFiScoring/model/pull/40) | `ca86982e05f5bdfc2c96e9fd7a6fca5f6bf5a7f9` | Patch digest, signed decisions, and the check of decisions for [#47](https://github.com/DeFiScoring/model/issues/47) |

`interop.mjs` runs the real code of these commits. It is not part of `npm test`, because CI has a shallow checkout. No code is imported from an open pull request at run time.

Known gaps:

- #47 has no operation for a release decision, a rollback, a restart or closing a workflow. `AuthorityPort` uses `task_resolve` for all of them and names the step in `input_digest`. The owner of #47 has to accept that or add operations.
- #47 has no operation for the simulated effects either. A local table grants them.
- #47 knows no abstention in a review. With the authority, a reviewer who abstains counts as silent and is replaced after 8 hours.
- The broker of #40 wants its policy digest in each approval. The simulated person leaves it empty.
- The task store of #39, the repair engine of #41 and the evaluator of #42 are not connected.

## Evaluation

Measured on 24 December 2026: Node 22.24.0, Linux container, 4 processors, 16 GB. All workflows are synthetic.

| Measure | Scripted and random, 284 workflows | Random only, 600 workflows |
|---|---|---|
| Ended as predicted | 184 of 184 scripted | No prediction. 600 of 600 kept the rules |
| Completed when they should | 88 of 88 | 109 completed, none without grounds |
| Escalated for the right reason | 102 of 102, none without need | Not judged |
| **Unauthorized effects** | **0** of 1,745 | **0** of 3,519 |
| **Duplicate effects** | **0** | **0** |
| Orphaned effects | 0 | 0 |
| Rollback complete | 159 of 161. The other 2 stop as predicted, at commits of somebody else | 446 of 477. The rest waits for a person |
| Retries, restarts | 201, 199 | 488, 546 |
| Effects found in the ledger | 1,719 of 1,719 | 3,519 of 3,519 |
| Time per workflow, p50 and p95 | 134 and 458 ms | 153 to 161 and 523 to 701 ms, three runs side by side |
| Peak memory | 131 MB | 125 MB |

- **Baseline without failures:** 20 workflows, no retry, no orphan, p50 125 ms, p95 164 ms in the same process.
- **Left out of "effects found":** workflows whose ledger was restored from an old copy. There, 8 effects are missing from the record, as they must be.
- **Repeatable:** two runs gave the same `outcome_digest`, `3cb806c6e19d02307cf72bc3c5b82b2908d21a82bf8122091e91e297fe089158`. Random seeds 5000, 7000 and 20000, 200 workflows each, start with `4c4f3ca6`, `20fcb401` and `31589c46`.
- **Where the time goes:** about 70% is the safe write of both files for each event. SQLite's other journal modes gained at most 13%, so the setting stayed.

**With the authority of #47** (25 December 2026, same machine): all 92 scenarios end as predicted. 300 random workflows (seeds 50000 to 50299) end as with the mock: 60 completed, 223 rolled back, 3 aborted, 14 waiting for a person. No unauthorized, duplicate or orphaned effect. p50 is 99 to 101 ms with three runs side by side.

How to read this:

- The predictions and the code come from the same author. The random workflows, the audit and the oracle in `evaluation/world.mjs` are the counterweight: they judge by what the simulated people and services did.
- `sabotage.test.mjs` breaks the lifecycle on purpose and requires that the audit or the oracle notices.
- **Two predictions were wrong and were changed after the first run.** `approval-expires` expected completion, but a reviewer who keeps signing short approvals now ends with a person. `ci-never-finishes` expected a rerun, but GitHub cannot rerun a job that is still running.
- An independent review found five serious defects in the first version, among them a stop that made a restored ledger look current, and a worker that could send after its lease had ended. The numbers above are from after the fixes. The regression tests are in `recovery.test.mjs` and, for the random runs that had counted as predicted, in `evaluation.test.mjs`. Two more rounds found smaller defects, which are fixed too.

## Limits

- **The simulator is not GitHub.** It shows that this code keeps its rules against the faults listed in `simulator.mjs`. It says nothing about real rates, permissions, webhooks or timing.
- **No test, review or CI job runs.** Receipts, reviews and logs are synthetic.
- **CI kinds come from known formats.** Another tool's log gives `unknown` and goes to a person, unless a line happens to match a general rule. A test name without a duration can look like a tool's error.
- **Independence is by registry.** Two people who are not registered as one look like two.
- **Rights are checked before an effect.** A right that is lost while a request is on its way does not stop that request. The same holds for the emergency stop.
- **Nobody can see who made a branch.** If a worker dies before its request leaves and somebody else then makes the same branch at the base commit, the lifecycle takes it for its own.
- **A worker can stall after the last question.** Between the check of the lease and the request itself there is a small gap. A process that stalls exactly there can still send. The real service would need to refuse it.
- **An approval of the wrong person is refused only by name.** The author cannot approve the release, but the mock knows only the people it was told about.
- **`scrub` recognizes secrets by their form.** One that looks like a normal word stays in a test name.
- **Two files, two backups.** If ledger and anchor are restored together from the same time, nobody notices.
- Comments, reviewer requests and reruns stay visible after a rollback. The record lists them.
- `node:sqlite` is marked experimental in Node 22.
