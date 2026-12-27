# Approvals

Connects this package to the Rust authority of [#114](https://github.com/DeFiScoring/model/issues/114). Rust checks signatures, marks a decision as used and keeps the record. Python builds the request, asks, and runs one effect.

| File | Content |
|---|---|
| `service.py` | `connect()` starts `dsi-authority serve host` once for each question. Each answer has one exact form, and any other answer is a refusal |
| `operation.py` | `run()`: begin, check, perform, find out what happened, record it |
| `adapters.py` | `KnowledgeAdmission`, `Rights`, `MemoryAdmission` and `GapClosure` |

## Flow

1. `request_for()` gives the request. A person signs it outside this package.
2. The authority accepts the envelope and uses the decision. Without that, nothing runs.
3. The service calls `authenticate()`. It gives the decision only during this call, for this envelope, purpose and subject. It asks the authority again right before the write.
4. The outcome is recorded. After a failure the store is asked whether the effect is there.

| Status | Meaning |
|---|---|
| `done` | The effect is there, and it is recorded. With a `code`, the service failed after it had written |
| `not_done` | Nothing was written. A new decision is needed |
| `unknown` | Nobody can tell, or the record failed. A person settles it with `dsi-authority resolve` |
| `already_done`, `in_progress` | Another call has this effect. Nothing ran |
| `refused` | The authority said no, or gave no usable answer. Nothing ran |

After a crash, ask the store and call `AuthorityService.reconcile()`. It returns None while the crashed attempt still has time.

`Rights.problem()` and `AuthorityService.standing()` ask whether an earlier decision still counts. The release gate uses `standing` for each record.

## Limits

- No command uses this yet. The host sets the paths of the program and its store, and there is no setting for them.
- The policy of Rust accepts test identities only.
- The Rust operations do not include model claims (`claim-review`) or model calls (`read-only-inference`). Those stay refused.
- Whoever can write the files of the authority controls it. Run it as another user than the agents.

## Tests

The tests run twice: against a small stand-in, and against the real program when `DSI_AUTHORITY_BIN` names it. The stand-in proves how this package asks, and nothing about the authority. Without the variable, the second half is skipped, and a skipped test is not a pass.
