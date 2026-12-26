# Emergency stop and incidents

## Stop now

You need no approval to stop.

```bash
sudo node ops/runbooks/dsi-ops.mjs stop --authority DIR --anchor DIR --by YOU --reason WHY
```

| Result | Meaning |
|---|---|
| Exit 0, `"halted": true` | Every session, grant and lease has ended. Every job is dead |
| Exit 1, `"halted": false` | Jobs are dead, but the halt was not recorded. Run it again. With `"announced": true`, everything that asks the broker is refused meanwhile. Otherwise it could go on |
| Exit 1, `survived` not empty | A job is still running |
| Exit 1, `switches_thrown` too low | A service switch could not be set |

Add `--switch FILE` for each service with its own stop file, such as the local model gateway of #11. The file must then read `stopped` or be missing.

If it exits 1, shut the virtual machine down. That is always safe.

The stop reaches jobs of this runner on this machine. It does not reach a process that never asks the broker. Stop local model servers yourself.

## Then

1. Do not resume yet. Do not delete anything.
2. Run `node ops/runbooks/dsi-ops.mjs status --authority DIR --anchor DIR`. Keep the output. `audit.ok: false` means that the log was changed.
3. Look at `unsettled`. That work never reported its use, so it stays charged in full. Compare it with the provider's own numbers.
4. Copy the state directory and the anchor to separate places.
5. Withdraw what you no longer trust:

   ```bash
   node ops/runbooks/dsi-ops.mjs revoke --authority DIR --anchor DIR --kind record --id ID --by YOU --reason WHY
   ```

6. Remove dead jobs: `sudo node ops/runbooks/dsi-ops.mjs sweep --runner DIR`
7. Fix the cause. Resume as in [README.md](README.md#resume).

## What to withdraw

| Suspicion | `--kind` | `--id` |
|---|---|---|
| A model, person or service acts wrongly | `actor` | Actor ID |
| A tool or runner is compromised | `tool-digest` | Its digest |
| An approval was a mistake | `approval` | Decision ID |
| A record is wrong or its source was withdrawn | `record` | Record ID |
| The same text exists under several IDs | `record-digest` | Content digest |

A withdrawal is permanent and survives every restore. Records that depend on a withdrawn record go with it.

## Common failures

| Code | Meaning | Do |
|---|---|---|
| `authority_unavailable` | State cannot be read or written | Check disk space and the mount. Nothing is allowed until then |
| `authority_rolled_back` | State is older than the anchor | Restore a backup. Do not edit the anchor |
| `anchor_rolled_back` | The anchor is older than the state | Find the newer anchor |
| `anchor_missing` | No anchor | Stop. Look for its copy |
| `authority_corrupt` | A file is damaged | Restore a backup |
| `clock_invalid` | The clock went back, or it ran ahead before and was corrected | Correct the clock. If it had run ahead, see [below](#the-clock-ran-ahead) |
| `halted`, but `status` says `"halted": false` | A stop died halfway | Run `stop` again |
| `audit_broken`, or `audit.ok: false` | Somebody changed the audit | Stop. Keep a copy of both directories. Then restore a backup from before the change. A restart is refused |
| `authority_busy` | Another process holds the lock. Nothing is damaged. A stop is announced all the same. Find the process, end it, and repeat |
| `store_needs_a_check` | A backup holds plain files, and nobody checks their rights | Let the owner of that store look at it, then repeat with `--unchecked NAME` |
| `probe_failed`, `runner_changed` | Isolation is not intact | Run no jobs. Throw the VM away |
| `submission_outcome_unknown` | A draft may exist | Look at the target by hand before anyone signs again |

For any other code: `npm run dsi -- authority explain CODE`.

## The clock ran ahead

Everything is refused with `clock_invalid`, although the clock is right again. `status` shows how far ahead it was in `clock_ahead_ms`. For a few minutes, just wait. Otherwise:

1. Run `stop` as above. A clock reset works only while everything is halted.
2. Correct the clock, and compare it with a second source.
3. Ask for what has to be signed. Write the present time in UTC:

   ```bash
   node ops/runbooks/dsi-ops.mjs clock-request --authority DIR --anchor DIR --to 2026-01-31T12:00:00Z
   ```

4. The owner checks the time and signs `subject` and `epoch`, as for a restart. The host's clock must be within 5 minutes of the signed time.
5. Use it:

   ```bash
   node ops/runbooks/dsi-ops.mjs clock-reset --authority DIR --anchor DIR --to 2026-01-31T12:00:00Z --principals FILE --decision FILE
   ```

6. Everything is still halted. Resume with a second signature, as in [README.md](README.md#resume).

No old session, grant, lease or approval comes back. Withdrawals stay. Never edit the time in the files by hand.

## Who decides

| Decision | Who |
|---|---|
| Stop, withdraw | Anyone who operates DSI |
| Resume, confirm the time, submit | The owner, with a signature |
| Merge, deploy | The owner, outside DSI |

Names, contacts and response times are open owner decisions. Do not put them in this public repository.

Put no payload, path, token or customer data in a ticket. Use audit IDs and digests.
