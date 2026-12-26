# Runbook for the simulated lifecycle

Everything here acts on the simulation. Nothing reaches GitHub. For a real emergency stop of DSI jobs, use the runbook of [#31](https://github.com/DeFiScoring/model/issues/31).

The calls are methods of `Ledger` and `Engine`. There is no command for them yet, because no service runs this lifecycle.

## Stop everything

`ledger.halt({ by, reason }, now)`. It needs no approval and works on a restored ledger too, which still has to be adopted afterwards. No new effect starts after it. Outcomes of requests that are already on their way are still recorded.

To go on, a person signs `stopSubject(ledger)` and calls `ledger.resumeAll(envelope, now)`. If anything was recorded after the signature, it must be signed again.

## A workflow is escalated

1. Read `ledger.view(wf).reason` and the incident report. The step that stopped the workflow returns it, and `engine.incident(wf)` builds it again.
2. Call `engine.inspect(wf)`. It finds out what happened to every unclear operation.
3. Fix the cause.
4. Sign `resolutionSubject(view, action)` with `resume`, `rollback` or `close` and call `engine.resolve(wf, action, envelope)`.

| Reason | Meaning | Usual action |
|---|---|---|
| `operation_outcome_unknown` | A comment, rerun or draft release may exist | Inspect, then resume |
| `branch_head_moved`, `branch_disappeared` | Somebody else changed the branch | Find out who. Then roll back |
| `base_moved` | The base has new commits | Roll back and propose the task again |
| `review_rejected`, `reviewer_missing` | No approval is possible | Roll back, or register a reviewer and resume |
| `review_keeps_lapsing` | The review lapsed again after three renewals, because it expired, a right was lost or a thread was reopened | Clear up the cause, then resume |
| `ci_dependency`, `ci_missing_check`, `ci_unknown` | A new candidate cannot fix it | Fix CI, or roll back |
| `ci_failed_again` | The one rerun failed too | Treat it as a real failure |
| `dependency_disappeared`, `issue_not_open` | The reason for the change is gone | Roll back |
| `create_branch_conflict`, `create_branch_reference_exists` | Somebody else made a branch with this name | Find out whose it is. It is not touched. Then close |
| `no_human_decision` | Nobody decided within 48 hours | Resume. The wait starts again |
| `actor_revoked`, `operation_not_allowed` | The engine may not do this | Decide whether it should. Do not widen rights to clear a queue |
| `attempts_exhausted` | The service failed three times | Wait, then resume |
| `history_was_restored` | An old ledger was adopted | Inspect, then roll back |

## A rollback is incomplete

`resolve()` returns `incomplete` with a reason. The workflow stays escalated, and the approval stays valid.

| Reason | Do |
|---|---|
| `branch_has_foreign_commits` | Save the other person's commits elsewhere. Put the branch back or delete it by hand |
| `attempts_exhausted` | Wait for the service |
| `effects_left` | Look at `transport.traces()` |

Then call `resolve(wf, "rollback")` again. It needs no new signature.

## The ledger was restored or damaged

| Code | Do |
|---|---|
| `history_was_restored` | Look for the newer file first. If it is lost, sign `adoptionSubject(ledger)` and call `ledger.adopt()` |
| `anchor_missing`, `ledger_missing` | Do not start with an empty one. Look for the file |
| `verify().ok` is false with `broken_at` | Keep the file as evidence. Restore a good copy. A damaged ledger cannot be adopted |

Adoption stops everything, sends each unfinished workflow to a person and voids every older approval, also that of a rollback that had begun. A rollback then also finds effects that the ledger no longer knows, by their name and marker.
