# Emergency stop and incidents

## Stop now

You need no approval to stop.

```bash
sudo node ops/runbooks/dsi-ops.mjs stop --authority DIR --anchor DIR --by YOU --reason WHY
```

| Result | Meaning |
|---|---|
| Exit 0, `"halted": true` | Every session, grant and lease has ended. Every job is dead |
| Exit 1, `"halted": false` | Jobs are dead, but the halt was not recorded. Run it again. If `status` says `"stopping": true`, nothing new can start meanwhile. Otherwise it could |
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
| `clock_invalid` | The clock went back, or it ran ahead before and was corrected | Correct the clock. If it had run ahead, everything stays refused until the time has caught up |
| `halted`, but `status` says `"halted": false` | A stop died halfway | Run `stop` again |
| `probe_failed`, `runner_changed` | Isolation is not intact | Run no jobs. Throw the VM away |
| `submission_outcome_unknown` | A draft may exist | Look at the target by hand before anyone signs again |

For any other code: `npm run dsi -- authority explain CODE`.

## Who decides

| Decision | Who |
|---|---|
| Stop, withdraw | Anyone who operates DSI |
| Resume, submit | The owner, with a signature |
| Merge, deploy | The owner, outside DSI |

Names, contacts and response times are open owner decisions. Do not put them in this public repository.

Put no payload, path, token or customer data in a ticket. Use audit IDs and digests.
