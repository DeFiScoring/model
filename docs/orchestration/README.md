# Task orchestration

## Native dispatcher and worktrees

The Go dispatcher runs the reviewed task specification and the Rust authority fences each writer. Session 11 owns plan construction and evidence. Session 12 consumes the existing task dependencies, profiles, scopes and budgets at dispatch. A proposed write scope becomes usable through the store claim and authority grant. [Planner handoff](https://github.com/DeFiScoring/model/pull/414) · [Native migration](https://github.com/DeFiScoring/model/issues/122)

- An aged task can reserve a slot under its profile cap. An unrelated profile can use spare capacity. Fair ordering and reservations are local to a dispatcher. The shared store enforces active-slot, token and profile limits and handles concurrent lease claims atomically.
- The dispatcher retires pending tasks whose prerequisites are rejected or expired, including their transitive dependants. The store records `dependency_failed` without handing out a lease or charging an attempt. A prerequisite awaiting human review still blocks its dependants.
- A late step keeps its local worker, worktree, scope and resource reservations until it returns. The old authority token is released after the step drains. A competing claimant waits within its remaining store lease and configured wait instead of using up an attempt on every authority refusal. A stopped dispatcher drains active steps and signals cancellation at the caller's deadline. Create a fresh dispatcher to resume from the durable queue.
- The worktree manager checks the lease under the workspace lock before removing an older or interrupted copy. The normal sweep clears abandoned directories. Lock marker files are retained so competing processes continue to lock the same inode.

### Rehearsal and rollback

From `native/go`, run the synthetic dispatcher and worktree suites with the pinned Go toolchain:

```bash
GOMAXPROCS=4 go test -count=1 -v ./internal/orchestration -run '^TestSyntheticAssignmentRehearsal$'
go test -count=1 ./internal/orchestration/... ./internal/worktree ./internal/engineering
go test -race -count=20 -run '^(TestAWriteDoesNotStartWhenTheLeaseEndsAfterItsAnnouncement|TestAFailedQuestionStopsTheStep)$' ./internal/orchestration
DSI_AUTHORITY_BIN=/absolute/path/to/dsi-authority go test -tags authority ./internal/orchestration ./internal/bridge
```

The 48- and 96-assignment runs use two dispatchers on the same store, eight worktree names, three queue owners and two writer profiles. Each run checks one effect per verified task, independent review, non-overlapping effects, and empty lease, lock and waiter tables. The interruption run cancels one task, checks its two blocked dependants, retries a pre-write failure, and exhausts the step-timeout retry budget. First-start latency runs from dispatch start to the first worker callback, so it includes dependency and resource wait. Same-owner overtakes count later independent assignments that start earlier. The workloads use synthetic callbacks. The tagged suite separately checks the installed Rust authority with synthetic principals.

For `dependency_failed`, inspect and replace the failed prerequisite in a new reviewed assignment. For `steps_still_running`, let isolation terminate the outstanding step and verify the lease and cleanup state before resuming. Normal rollback stops dispatchers, restores the previous Go binary and reopens the existing store. The SQLite schema and wire contracts are compatible. Preserve the current anchor and journal across rollback. The worktree manager's installed runner integration requires a disposable Linux host with root and an isolation probe. [Runner setup](https://github.com/DeFiScoring/model/blob/main/native/go/README.md)

## Legacy implementation and comparison evidence

`src/orchestration/` keeps task state and decides who may write, when, and what must be reviewed. It starts no model and no command itself. Issue: [#16](https://github.com/DeFiScoring/model/issues/16).

- `profiles.v1.json`: 16 responsibilities. A profile names work, whether it can write and which reviews it can give. It grants nothing.
- `store.mjs`: durable state in SQLite, one transaction per change.
- `queue.mjs`: waits for a worktree in order.
- `run.mjs`: runs one write task: deterministic tools, one writer, a verifier, then a security reviewer. The caller supplies the steps.
- `dsi tasks list|show|cancel|profile`

The native Go dispatcher accepts a batch of proposed tasks in any input order.
It records in-batch parents and prerequisites first, preserves the input order
of returned tasks, and rejects cycles or missing references atomically. It
dispatches a dependent only after its prerequisites verify. A task whose token
request or profile slot can never fit the configured limits is reported before
the dispatcher calls its planner.

## States

| From | To | When |
|---|---|---|
| `proposed` | `scoped` | The orchestrator accepts the task |
| `scoped` | `leased` | A writer gets the worktree and a fencing token. Read-only tasks go straight to `running` |
| `leased` | `running` | The holder starts |
| `leased`, `running` | `scoped` | The lease expires or the holder gives up |
| `running` | `verified` | Every required review allows the sealed candidate |
| `running` | `rejected` | Every required review denies it |
| `running` | `awaiting_human` | Reviews disagree or abstain, a write is uncertain, retries are used up or research conflicts |
| `awaiting_human` | `verified`, `rejected`, `scoped` | A person decides |
| any open state | `expired` | Canceled, or a step or wall budget is used up |

`verified` is not an approval to submit or merge.

## Rules

- **One writer.** A worktree has one lease, and write scopes in one repository cannot overlap. Each grant has a higher fencing token, so a late holder is refused.
- **No repeated write.** The writer announces each write with a key before it happens. After a restart, a finished write returns its recorded result. A write with no recorded result stops the task, and a person states what happened.
- **No self-review.** Everyone who ever held the task is an author. An author cannot review it, and the two reviewers must be different identities. Letter case does not make a new identity.
- **Sealed candidates.** `submit` stores the exact bytes. The digest covers the candidate only. `digestOf` can supply the digest that another verifier uses. Reviewers get frozen copies, and a review names their digest. A verification also needs a passed, independent receipt for that digest and base commit.
- **No return from a backup.** A small anchor file outside the database records how far the store got. A database that is older than its anchor refuses every change. A person can adopt it with an approval of what `rollback()` returns. The CLI shows `rolled_back` until then. All unfinished work then goes to a person, and new fencing tokens are above all earlier ones.
- **People settle disagreements only.** A person cannot replace a missing review or a failed verification.
- **Bounded work.** Steps, wall time, attempts, running tasks and reserved tokens have limits. Retries back off.
- **No recursion.** Only the orchestrator adds tasks, and a model cannot be the orchestrator. A subtask is read-only and has no subtasks.
- **One profile by default.** Fan-out needs a stated comparison and two to four read-only tasks. Different or missing answers go to a person.
- **Abstention.** Work that no profile covers is refused as unsupported. It is not sent to the nearest profile.

## Waiting for a worktree

`lease()` answers at once. `leaseWhenFree()` in `queue.mjs` waits in order, and `runTask({ waitMs })` uses it.

- **Order.** Each waiting task has a numbered place. While somebody waits, a caller without a place is refused with `worktree_is_awaited`.
- **One writer.** A place is no permission. Only `lease()` grants, in the same single transaction as before.
- **Quiet.** A waiter looks without the write lock. It looks less often when more tasks are ahead, and at least every 100 ms.
- **Bounded.** `waitMs` limits the wait, and `maxWaiting` (64) limits the queue. Refusals that waiting cannot change are given at once.
- **Stops.** Canceling the task, the caller's `signal`, or a code from `stopped()` ends the wait. `stopped()` is asked before every look and directly before the grant. For the authority of #47, pass `() => (authority.meta().halted ? "halted" : null)`.
- **Crashes.** The lease of a dead holder expires as before. A dead waiter loses its place after `holdMs` (3 seconds).
- **Restore.** Places are not part of the protected history. Adopting a restored store empties the queue.

### Measured

`node test/orchestration/measure.mjs 1,2,4,8,16,32 5 queue` starts real processes that all want one worktree. Each leases it four times and keeps it for 10 ms. "Before" is revision `194aad0`, where a caller asks again every 2 ms: `node test/orchestration/measure.mjs 1,2,4,8,16 3 retry OTHER_CHECKOUT`. Median of 5 runs now, of 3 runs before, and of a single run before with 32 processes. Node 22.24.0, 4 processors, one container.

| Processes | Wait, p95, ms: before → now | Longest wait, ms | Grants per second | Most tasks that overtook one task | Peak MiB of one process |
|---|---|---|---|---|---|
| 1 | 6 → 7 | 6 → 7 | 69 → 65 | 0 → 0 | 68 → 68 |
| 2 | 67 → 27 | 67 → 27 | 66 → 59 | 3 → 0 | 69 → 70 |
| 4 | 221 → 68 | 221 → 68 | 57 → 59 | 9 → 0 | 69 → 70 |
| 8 | 1666 → 139 | 1736 → 155 | 18 → 57 | 21 → 0 | 73 → 68 |
| 16 | 2494 → 311 | 3316 → 348 | 18 → 52 | 43 → 2 | 83 → 70 |
| 32 | 7795 → 648 | 8907 → 735 | 14 → 51 | 95 → 8 | 85 → 70 |

- The delay now grows in step with the number of processes. Before, one process took the worktree again and again while others starved, so its median wait was only 5 ms.
- With one or two processes the queue costs about a tenth of the throughput.
- Two causes were removed. Each refused attempt had written to disk twice, also when no lease had expired. And SQLite sleeps up to 100 ms between tries for its lock, in no order, so joining the queue now tries again every millisecond.
- Tasks that ask within a few milliseconds of each other can still join in another order. That is the overtaking that remains.

### Mixed work and dead workers

`node test/orchestration/workload.mjs 1,2,4,8,16,32 3 1` starts real processes that share four worktrees. Add `calm` for a run in which nobody dies. Each worker has six tasks. Seven of ten tasks hold their worktree for 10 ms, one of four for 50 ms and one of twenty for 200 ms. One of four tasks writes to a directory that others write to as well. One of four workers is killed in the middle of its second task, and a new worker takes the rest of its list. A lease lasts 1.5 seconds. Median of 3 runs, 26 December 2026, Node 22.24.0, 4 processors, one container. **Calm / with killed workers:**

| Workers | Tasks per second | Wait, median, ms | Wait, p95, ms | Longest wait, ms | Most later tasks served first | CPU per task, ms | Killed |
|---|---|---|---|---|---|---|---|
| 1 | 47 / 3.6 | 2.3 / 2.2 | 6 / 6.6 | 6 / 6.6 | 0 / 0 | 34 / 40 | 1 |
| 2 | 29 / 6.3 | 2.9 / 2.7 | 201 / 1487 | 201 / 1487 | 0 / 0 | 34 / 38 | 1 |
| 4 | 35 / 12 | 11 / 9.4 | 143 / 1451 | 280 / 1492 | 0 / 0 | 35 / 36 | 1 |
| 8 | 57 / 19 | 26 / 26 | 307 / 1720 | 331 / 1823 | 0 / 0 | 37 / 38 | 2 |
| 16 | 49 / 21 | 150 / 134 | 586 / 1880 | 645 / 3380 | 1 / 1 | 39 / 42 | 4 |
| 32 | 57 / 22 | 387 / 294 | 1025 / 4018 | 1093 / 5720 | 2 / 2 | 51 / 51 | 8 |

- Each run checks that every task ended once, that no worktree and no shared directory had two writers, and that lease numbers only rise. All 36 runs passed.
- **A dead worker costs the others about one lease.** That is most of the difference. A shorter lease costs less then, but a worker that stands still for longer than its lease loses its task.
- Nobody starved. In the worst run, 6 later tasks went first.
- One process used at most 79 MiB.
- The hold times are small and made up. With minutes of real work, the time for the queue does not matter.

The figures of the section above were measured again on the same day with 3 runs now and 2 before. The 95th percentile with 16 processes was 326 ms now and 2,751 ms before.

## Limits

- **Without `authenticate`, reviews are accepted unsigned.** A person's approval is refused. Reviews are stored with `authenticated: false`, and the reason is `unsigned_reviews_passed` instead of `reviews_passed`. `verified` is then no evidence of independent review. Pass a function that checks the signed envelopes of #3 and #18. The CLI has none yet.
- After an unfinished write, a person signs the task together with what happened to each write (`returnSubject()`). The task then has its whole wall time again.
- A parent whose research is missing or in conflict goes to a person, also when nobody called `reconcile`. All hypotheses of a fan-out are added, or none, and each needs its own actor.
- **The digest of a patch does not name its task.** `authenticate` receives `task` (ID, repository and base), so that it can compare them with what was signed. The scheduler of #47 checks the same facts with its own request. A check that ignores it lets a decision for one task be used first on another task with the same patch.
- The store refuses a decision, also of a person, that was already used for a write task with another base, scope, title or goal. It cannot notice the first wrong use. In a database from before this rule it knows the used reviews by their exact envelope, but not the used approvals of people. Two stores do not know of each other; the shared ledger of #47 has to stop a reuse there.
- A clock that went back since the last change of the task stops writing and sealing (`clock_moved_back`).
- A sealed candidate waits one day for its reviews (`reviewMs`). Then it expires and gives its worktree back.
- The store checks the scope and the number of files only when the candidate has `files` with a `path`. Of any other form it knows nothing.
- The key of a write is stored and printed, so a key that looks like a secret is refused. The same write under another key counts as another write.
- An author or a reviewer of a task cannot settle its disagreement as the person. Only the orchestrator or a person cancels a task, and a receipt must name somebody who wrote the candidate.
- `runTask` first takes back what a dead worker left. Before its lease is over the task is refused with `wrong_state`, because the worker may still be alive.
- The store trusts the actor IDs that it receives. Two IDs that one person or process controls look separate here.
- A lease is a record. #14 must enforce it on a real worktree. A process that ignores the store is not stopped by it.
- The CLI keeps the anchor in `DSI_ANCHOR_DIR`, or in a directory next to `DSI_HOME`, and refuses a place inside `DSI_HOME`. Do not back up the anchor together with the database. If both go back, the store cannot see it. A crash between a commit and the anchor update leaves the anchor one step behind until the next change.
- At-most-once covers writes that use `beginEffect`.
- #13 and #14 are not on `main`, so this uses the shared contracts and synthetic steps only.
- `node:sqlite` is marked experimental in Node 22.
