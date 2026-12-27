# Approvals

Connects this package to the Rust authority of [#114](https://github.com/DeFiScoring/model/issues/114). Rust checks signatures, marks a decision as used and keeps the record. Python builds the request, asks, and runs one effect.

| File | Content |
|---|---|
| `service.py` | `connect()` starts `dsi-authority serve host` once for each question. Each answer has one exact form, and any other answer is a refusal |
| `operation.py` | `run()`: begin, check, perform, find out what happened, record it |
| `adapters.py` | `KnowledgeAdmission`, `Rights`, `MemoryAdmission` and `GapClosure` |
| `command.py` | `dsi-intelligence approvals` for rights and for passages |

## Command

| Command | Purpose |
|---|---|
| `dsi-intelligence approvals request rights\|knowledge INPUT.json --at TIME` | Print the request that a person has to sign. Asks no authority and approves nothing |
| `dsi-intelligence approvals apply rights\|knowledge INPUT.json --envelope FILE --at TIME --program FILE --state DIR --anchor DIR --policy FILE --tools FILE` | Carry out one signed decision |

- The five places of the authority have no default. A wrong default would start a second record of what was approved.
- `rights` takes `grant`, `context` and `people`. `knowledge` takes `record_id`, `grant`, `grant_context`, `framing`, `exclusion`, `context` and `people`. `context` holds `purpose`, `actor`, `task_id`, `issue`, `repo` and `revision`. `people` gives the registered name of each person in the material.
- `grant_context` is the context under which the grant was signed. A passage is admitted only while that grant stands.
- The exporter of the source and the person who granted the rights count as authors, so they cannot admit the passage.
- With `exclusion: null`, everything counts as evaluation material and nothing is admitted.
- The result has no text of the source. Exit code 0 means `done` or `already_done`, 3 `refused` or `not_done`, and 1 that somebody has to look.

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

- Memory and research gaps have adapters and no command yet.
- The policy of Rust accepts test identities only.
- The Rust operations do not include model claims (`claim-review`) or model calls (`read-only-inference`). Those stay refused.
- Whoever can write the files of the authority controls it. Run it as another user than the agents.

## Tests

The tests run twice: against a small stand-in, and against the real program when `DSI_AUTHORITY_BIN` names it. The stand-in proves how this package asks, and nothing about the authority. Without the variable, the second half is skipped, and a skipped test is not a pass.
