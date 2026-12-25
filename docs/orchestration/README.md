# Task orchestration

`src/orchestration/` keeps task state and decides who may write, when, and what must be reviewed. It starts no model and no command itself. Issue: [#16](https://github.com/DeFiScoring/model/issues/16).

- `profiles.v1.json`: 16 responsibilities. A profile names work, whether it can write and which reviews it can give. It grants nothing.
- `store.mjs`: durable state in SQLite, one transaction per change.
- `run.mjs`: runs one write task: deterministic tools, one writer, a verifier, then a security reviewer. The caller supplies the steps.
- `dsi tasks list|show|cancel|profile`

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

## Queue delay

`node test/orchestration/measure.mjs [PROCESSES] [RUNS]` starts real processes that all want one worktree. Each keeps it for 10 ms and tries again every 2 ms. Synthetic input, Node 22.24.0, 4 processors, one container. Median (lowest to highest) in milliseconds. 5 runs.

| | 8 processes | 16 processes | Growth |
|---|---|---|---|
| Wait of one process | 119 (14 to 349) | 457 (10 to 1147) | 3.8 |
| Wait of the last process | 346 (243 to 349) | 946 (746 to 1147) | 2.7 |

The delay grows faster than the number of processes. Every attempt takes the database lock, also one that finds the worktree taken. There is no queue order either, so a process can wait much longer than one that came later. This is acceptable for a few writers. More need a longer pause between attempts, or a queue.

## Limits

- **Without `authenticate`, reviews are accepted unsigned.** A person's approval is refused. Reviews are stored with `authenticated: false`, and `verified` is then no evidence of independent review. Pass a function that checks the signed envelopes of #3 and #18. The CLI has none yet.
- The store trusts the actor IDs that it receives. Two IDs that one person or process controls look separate here.
- A lease is a record. #14 must enforce it on a real worktree. A process that ignores the store is not stopped by it.
- The CLI keeps the anchor in `DSI_ANCHOR_DIR`, or in a directory next to `DSI_HOME`, and refuses a place inside `DSI_HOME`. Do not back up the anchor together with the database. If both go back, the store cannot see it. A crash between a commit and the anchor update leaves the anchor one step behind until the next change.
- At-most-once covers writes that use `beginEffect`.
- #13 and #14 are not on `main`, so this uses the shared contracts and synthetic steps only.
- `node:sqlite` is marked experimental in Node 22.
