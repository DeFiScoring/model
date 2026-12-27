# Operating the authority

For test identities only. No real key or permission is configured, and nothing here is approved for production.

`STORE` stands for `--state DIR --anchor DIR --policy FILE`. Keep both directories outside every checkout, readable by the user of the authority only, and never in the same backup. Build the program with `cargo build --release --locked -p dsi-authority` in `native/rust`.

## Look first

```bash
dsi-authority status STORE
```

This changes nothing. Exit 0 means that nothing is open, doubtful or stopped and that the audit is whole.

| Report | Step |
|---|---|
| `next` is `wait` | An operation runs, or its process died. Wait for its deadline |
| `next` is `reconcile_or_resolve` | If the target can be asked, its service asks and sends `operation.reconcile`. Otherwise a person states the outcome with `resolve` |
| `next` is `incident` | It was recorded as not done and then reported success. Look for a second effect by hand |
| `doubtful` is not empty | A withdrawn key or person approved these effects. Check each one |
| `audit.ok` is false | Stop. Keep both files as they are. Only an older copy can be restored (#116) |

Never repeat an effect to find out whether it happened. `dsi-authority explain CODE` gives the step for any refusal.

## Stop and withdraw

These work at once and need no signature, because they only take something away.

```bash
dsi-authority halt --state DIR --anchor DIR --by operator-1 --reason "what happened"
```

```bash
dsi-authority revoke signing-key KEY_ID STORE --by operator-1 --reason "lost"
```

`revoke` also takes `actor`, `tool-digest`, `approval`, `record` and `record-digest`. An actor is withdrawn under every registered name.

From the first moment of `halt` every request is refused, also when the store is locked or damaged. Exit 6 with `stop announced` means that everything is refused but the halt is not recorded: repair the disk or the store and repeat it. `NOT STOPPED` means that the anchor directory cannot be written: end the processes of the services by hand.

## Give something back

A registered person has to sign, for exactly the present state. Write who asks and why into a file:

```json
{ "purpose": "recovery", "actor": "host-1", "task_id": "task.restart", "issue": 114, "repo": "owner/name", "revision": "FULL COMMIT ID", "authors": ["host-1"] }
```

1. Ask what has to be signed. Nothing changes.

```bash
dsi-authority resume STORE --context context.json
```

2. The person reads the request and signs it with their own tool. The key never comes to this host.
3. Hand in the decision. It counts once.

```bash
dsi-authority resume STORE --context context.json --decision decision.json
```

The same two steps apply to:

| Command | When |
|---|---|
| `resume` | After a halt. Everything of before the halt stays closed |
| `reset-clock UTC` | The clock ran ahead and was corrected. Halt first, and resume afterwards |
| `resolve OP_KEY done` or `not_done` | Nobody can ask the target. The statement counts for this attempt only |
| `adopt-policy FILE` | A new trust policy with the next epoch. Restart the services with that file |

## Start and serve

`init STORE` makes a new authority with its first trust policy. It never replaces one. If the anchor is lost, do not make a new one beside old state: used approvals would be forgotten. An owner decides then.

```bash
dsi-authority serve worker STORE --tools tools.json
```

`tools.json` holds `{ "NAME": { "version": "…", "digest": "SHA-256" } }`. Use `serve host` only for the services that perform effects.

## Drill

`cargo test --locked -p dsi-authority` repeats all of this with synthetic people: the stop of a running flow, a damaged store, a killed process at five moments, an older copy, a clock that ran ahead and a new policy.
