# Approvals

Connects this package to the Rust authority of [#114](https://github.com/DeFiScoring/model/issues/114). Rust checks signatures, marks a decision as used and keeps the record. Python builds the request, asks, and runs one effect.

| File | Content |
|---|---|
| `service.py` | `connect()` starts `dsi-authority serve host` once for each question. Each answer has one exact form, and any other answer is a refusal |
| `operation.py` | `run()`: begin, check, perform, find out what happened, record it |
| `adapters.py` | `KnowledgeAdmission`, `Rights`, `MemoryAdmission`, `GapClosure` and `HostedGate` |
| `worker.py` | Sessions for `ask`: each model request is decided by `dsi-authority serve worker` |
| `command.py` | `dsi-intelligence approvals` for rights, passages, memory and research gaps |

## Command

| Command | Purpose |
|---|---|
| `dsi-intelligence approvals request rights\|knowledge\|memory\|gap INPUT.json --at TIME` | Print the request that a person has to sign. Asks no authority and approves nothing |
| `dsi-intelligence approvals apply rights\|knowledge\|memory\|gap INPUT.json --envelope FILE --at TIME --program FILE --state DIR --anchor DIR --policy FILE --tools FILE` | Carry out one signed decision |

- The five places of the authority have no default. A wrong default would start a second record of what was approved.
- `rights` takes `grant`, `context` and `people`. `knowledge` takes `record_id`, `grant`, `grant_context`, `framing`, `exclusion`, `context` and `people`. `context` holds `purpose`, `actor`, `task_id`, `issue`, `repo` and `revision`. `people` gives the registered name of each person in the material.
- `memory` takes `experience`, `receipts`, `release`, `exclusion`, `context` and `people`. An entry that the store would refuse for its form or its receipts is refused before anybody signs it. Whoever proposed it, wrote the change or ran the checks counts as an author.
- `gap` takes `gap_id`, `record_ids`, `release`, `exclusion` and `context`. The records have to be in the active release and in the admission log. Whoever exported them or granted their rights counts as an author.
- `release` holds `dir`, `watermark`, `keyring`, `channel`, `purpose` and `audience`, as for `ask --knowledge`. It says what was withdrawn, so an expired notice stops the approval.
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

## Hosted fallback

Hosted inference stays off, and `HostedGate` does not change that: it passes only a stub, and a real transport ends as `real_transfer_not_authorized`. It adds what `routing/hosted.py` keeps only in memory.

- One consent carries one call, also after a restart. A second delivery is `already_done`, and a second call inside the first is `consent_already_used`.
- A timeout or an outage ends as `unknown`. A new approval for the same transfer does not repeat it.
- A reply that breaks its caps ends as `done`, with `ok: false` in the result, because the data has left.
- A call past the gate, with a decision that nobody signed, reaches no transport.

## Sessions for `ask`

`dsi-intelligence ask --backend FILE --authority FILE …` asks the authority before each model request, once a second while it runs, and afterwards to record the use. The shipped policy allows `internal` text for a `repository-analyst` and refuses `restricted`. Without the option, only public text goes to a model.

```json
{"program": "/…/dsi-authority", "state": "/…", "anchor": "/…", "policy": "/…/policy.json", "tools": "/…/tools.json",
 "sessions": [{"role": "repository-analyst", "actor": "analyst", "purpose": "answer", "task_id": "task.read", "session": "TOKEN"}]}
```

1. Print the pin of the backend with `dsi-intelligence inference pin BACKEND.json` and put it into the tools file. It changes with the configuration of the model.
2. Open a session with `session.open` of the authority. This package does not sign and opens none.
3. Write the file with mode 600. It holds the token, so a file that others can read is refused. The token never appears in an argument, an answer or a message.

- A missing, late or odd answer means no. The reason goes to standard error as `authority: CODE`. The answer only says `inference_policy_denied`.
- A session has one role. With `--routed`, each role needs its own. The shipped policy lets no reviewer role call a model, so a routed run with a review is refused.
- The receipt of an answer still names `model.local` as its author, and not the actor of the session.

## Limits

- The hosted stub has an adapter and no command.
- The policy of Rust accepts test identities only.
- The Rust operations do not include model claims (`claim-review`) or model calls (`read-only-inference`). Those stay refused.
- Whoever can write the files of the authority controls it. Run it as another user than the agents.

## Tests

The tests run twice: against a small stand-in, and against the real program when `DSI_AUTHORITY_BIN` names it. The stand-in proves how this package asks, and nothing about the authority. Without the variable, the second half is skipped, and a skipped test is not a pass.
