# Recovery steps for approvals

Look first. This changes nothing:

```bash
npm run dsi -- authority status --state DIR --anchor DIR --policy FILE
```

Exit code 0 means that nothing is open. `next` in the report names the step.

| Situation | Step |
|---|---|
| `wait` | An operation runs, or its process died. Wait for its deadline |
| `reconcile_or_resolve`, and the target can be asked | `ledger.reconcile(op_key, probe, { by })`. The probe asks the target what happened |
| The same, and nobody can ask | A person who did not run it signs `ledger.resolution(op_key, state, context)`. Then `ledger.resolve(…)`. The statement counts for this attempt only |
| `authentication_missing` | The service stored something without checking who decided. Nobody can sign that afterwards. Remove it, record `not_done`, and start again |
| `incident` | It was recorded as not done and then reported success. Check for a second effect by hand |
| `doubtful` is not empty | A withdrawn key or reviewer approved these effects. Check each one |
| `halted` | Follow [the incident guide](../../ops/runbooks/INCIDENT.md). A person signs the restart |
| Stolen or lost key | `broker.revoke({ kind: 'signing-key', id, … })` at once. No signature is needed. Then sign a new policy with another key |
| Reviewer leaves | `broker.revoke({ kind: 'actor', id, … })`. It covers every registered name of that person |
| `trust_policy_changed` | Another process adopted a new policy. Restart with that file |
| Restore from a backup | Restore as in `ops/runbooks`. Every unused approval ends. Finished effects stay known |
| The anchor is lost | Stop. Do not create a new one next to old state: used approvals would be forgotten. An owner decides |

Never repeat an effect to find out whether it happened.
