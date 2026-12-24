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
- **Sealed candidates.** `submit` stores the exact bytes. Reviewers get frozen copies, and a review names their digest. A verification also needs a passed, independent receipt for that digest and base commit.
- **People settle disagreements only.** A person cannot replace a missing review or a failed verification.
- **Bounded work.** Steps, wall time, attempts, running tasks and reserved tokens have limits. Retries back off.
- **No recursion.** Only the orchestrator adds tasks, and a model cannot be the orchestrator. A subtask is read-only and has no subtasks.
- **One profile by default.** Fan-out needs a stated comparison and two to four read-only tasks. Different or missing answers go to a person.
- **Abstention.** Work that no profile covers is refused as unsupported. It is not sent to the nearest profile.

## Limits

- The store trusts the actor IDs that it receives. #3 must bind an ID to a real identity. Two IDs that one person or process controls look separate here.
- A lease is a record. #14 must enforce it on a real worktree. A process that ignores the store is not stopped by it.
- At-most-once covers writes that use `beginEffect`.
- #13 and #14 are not on `main`, so this uses the shared contracts and synthetic steps only.
- `node:sqlite` is marked experimental in Node 22.
