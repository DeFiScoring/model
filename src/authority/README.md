# Authority: authenticated, single-use decisions (#47)

A person signs a decision. This module checks it against the operation that is about to run, uses it once, and keeps a durable record of what happened. **Nothing here is qualified.** Only test identities can be loaded, and only local or simulated effects can run.

| File | Purpose |
|---|---|
| `envelope.mjs` | DSSE v1 envelope with Ed25519 from `node:crypto`. No new dependency |
| `trust-policy.mjs` | Who may speak for whom, second names of one person, who may approve what |
| `decision.mjs` | Compares every bound field and returns one code |
| `ledger.mjs` | Consumption, records, recovery, policy changes, the port for the broker |
| `adapters.mjs` | Submission, knowledge, rights grants, memory, research gaps, scheduler, simulated lifecycle, hosted stub |
| `denials.mjs`, `denials.v1.json` | The next step for every refusal code |
| `command.mjs` | `dsi authority check-policy FILE`, `status …`, `explain CODE`. All only read |
| `threats.v1.json` | Threats, controls and the tests that exercise them |

See also the [trust map](../../docs/authority/trust-map.md) and the [recovery steps](../../docs/authority/recovery.md).

## What is signed

The payload is `dsi.authorization.v1`. It wraps the shared `dsi.decision.v1` and does not replace it.

| Bound fact | Field |
|---|---|
| Issuer, reviewer | `issuer`, `decision.decided_by` |
| Who may act | `actor` |
| Audience, purpose, operation | `audience`, `purpose`, `operation` |
| Task and issue scope | `task_id`, `issues` |
| Target | `repo`, `revision` |
| Bytes | `input_digest`, `patch_digest`, `decision.subject` |
| Time and identity | `decision.decided_at`, `decision.expires_at`, `decision.id` |
| Epochs | `trust_epoch` with `decision.policy_digest`, and `authority_epoch` |

A halt that is lifted, a restore and a new trust policy each end every unused decision.

## Use

```js
const ledger = new Ledger({ authority, policy });
const out = await ledger.run(envelope, request, {
  scope: 'simulated',
  perform: async ({ check, idempotency_key }) => { if (check()) throw new Error('stopped'); return send(idempotency_key); },
  probe: async () => (await wasSent() ? 'done' : 'not_done'),
});
```

- Build `request` from the facts of the code that acts, never from the envelope.
- `input_digest` must cover everything that makes the effect. Two requests with the same digest are one effect.
- Call `check()` immediately before the point of no return.
- `probe` may say `not_done` only when it is certain. Otherwise leave it out.

| `status` | Meaning |
|---|---|
| `done` | The effect happened in this call |
| `already_done` | It happened before. Nothing was repeated |
| `in_progress` | Another call has it, or a process died. See the recovery steps |
| `not_done` | It certainly did not happen. The decision is used; a new one is needed |
| `unknown` | Nobody knows. It is never repeated automatically |
| `refused` | `code` says why. The decision was not used |

`ledger.standing(request)` asks later whether a recorded decision still counts, for example a rights grant. It returns null or a code and uses nothing up.

`assurance` is `human-approval`, `model-review` or `automated-check`. It follows from the registered reviewer.

## Limits

- One host. SQLite allows one writer at a time, so 100 simultaneous requests wait for each other. A request that waits longer than 10 seconds is refused.
- An issuer key speaks for every reviewer of that issuer. Give each issuer few reviewers.
- Two names for one person are only detected when the owner registers them as one identity.
- The records are in the broker's anchor. If the anchor is lost, everything stops.
- `authority_resume` is checked directly, because the ledger is halted then. The new epoch makes it single use.

## Performance

`node test/authority/fixtures/contention.mjs 100` starts 100 workers, each with its own connection, and prints p50, p95 and the maximum. `baseline` is one plain audited transaction per worker.
