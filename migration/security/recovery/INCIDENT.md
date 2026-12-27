# Emergency stop and incidents

## Stop now

You need no approval to stop.

```bash
sudo dsi-recovery stop --state DIR --anchor DIR --by YOU --reason WHY
```

| Result | Meaning |
|---|---|
| Exit 0, `"halted": true` | Every session, grant and lease has ended. Every job is dead |
| Exit 1, `"halted": false`, `"announced": true` | Jobs are dead, and everything that asks the authority is refused. The halt is not recorded. `authority` says why. Repair that and run it again |
| Exit 1, `"announced": false` | Jobs are dead, but services could go on. End them by hand |
| Exit 1, `survived` not empty | A job is still running |
| Exit 1, `still_enabled` above 0 | A switch of a service could not be set |

Add `--switch FILE` for each service with its own stop file. The file must then read `stopped` or be missing.

If it exits 1 twice, shut the virtual machine down. That is always safe.

The stop ends every DSI job on this machine. With `--runner DIR` it ends the jobs of one runner only. It does not reach a process that never asks the authority. Stop local model servers yourself.

## Then

1. Do not resume yet. Do not delete anything.
2. Look, and keep the output. Exit 4 means that the audit was changed.

   ```bash
   dsi-recovery overview --state DIR --anchor DIR
   ```

3. Look at `unsettled`. That work never reported its use, so it stays charged in full. Compare it with the provider's own numbers.
4. Copy the state and the anchor to separate places.
5. Look for operations that were cut off: `dsi-authority status`. The [runbook of the authority](../authority/RUNBOOK.md#look-first) says what to do with each one. Never repeat an effect to find out whether it happened.
6. Withdraw what you no longer trust with `dsi-authority revoke`.
7. Remove dead jobs. Jobs of a supervisor that still runs are kept.

   ```bash
   sudo dsi-recovery sweep --runner DIR
   ```

8. Fix the cause. Resume with a signature: `dsi-authority resume`.

## What to withdraw

| Suspicion | Kind | ID |
|---|---|---|
| A model, person or service acts wrongly | `actor` | Actor ID |
| A key was lost | `signing-key` | Key ID |
| A tool or runner is compromised | `tool-digest` | Its digest |
| An approval was a mistake | `approval` | Decision ID |
| A record is wrong or its source was withdrawn | `record` | Record ID |
| The same text exists under several IDs | `record-digest` | Content digest |

A withdrawal is permanent and survives every restore. Records that rest on a withdrawn record go with it.

## Common failures

| Code | Meaning | Do |
|---|---|---|
| `authority_unavailable`, `disk_full` | State cannot be read or written | Check disk space and the mount. Nothing is allowed until then |
| `authority_rolled_back` | The state is older than the anchor | Restore a backup. Do not edit the anchor |
| `anchor_rolled_back` | The anchor is older than the state | Find the newer anchor |
| `anchor_missing` | No anchor | Stop. Look for its copy |
| `authority_corrupt` | A file is damaged | Restore a backup |
| `authority_permissions` | Others can read the folder | Find out who changed it. Then `chmod 700` |
| `clock_invalid` | The clock went back, or it ran ahead before and was corrected | See `reset-clock` in the [runbook of the authority](../authority/RUNBOOK.md) |
| `halted`, but `overview` says `"halted": false` | A stop died halfway | Run `stop` again |
| `audit_broken` | Somebody changed the audit | Stop. Keep both folders. Then restore a backup from before the change. A restart is refused |
| `authority_busy` | Another process holds the lock. Nothing is damaged | A stop is announced all the same. Find the process, end it, and repeat |
| `store_needs_a_check` | A backup holds plain files, and nobody checks their rights | Let the owner of that store look at it, then repeat with `--unchecked NAME` |
| `probe_failed`, `runner_changed` | Isolation is not intact | Run no jobs. Throw the VM away |

For any other code of the authority: `dsi-authority explain CODE`.

## Who decides

| Decision | Who |
|---|---|
| Stop, withdraw | Anyone who operates DSI |
| Resume, confirm the time, resolve an operation, submit | A registered person, with a signature |
| Merge, deploy | The owner, outside DSI |

Names, contacts and response times are open owner decisions. Do not put them in this public repository. Put no payload, path, token or customer data in a ticket. Use audit IDs and digests.
