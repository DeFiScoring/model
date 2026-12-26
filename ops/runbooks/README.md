# Operator runbook

Issue [#31](https://github.com/DeFiScoring/model/issues/31). Status: **provisional, not qualified**. One session wrote and drilled it on synthetic state. A second operator has not repeated it.

In an emergency, go to [INCIDENT.md](INCIDENT.md).

Every command prints JSON and uses the [shared exit codes](../../contracts/exit-codes.v1.json). In the commands below, `$STATE` is a private directory outside every checkout, and `$ANCHOR` is on a different disk or volume.

## The anchor

The anchor holds what must never go backwards: the epoch, the fencing counter, every revocation, and the list of backups.

- Never put it in the same backup as the rest. If both go back together, withdrawn rights return and nothing can notice.
- Copy it often, to a place of its own. An older copy is refused.
- If it is lost, no backup can be restored. Start with a new authority and admit evidence again.

## Install

1. Use a Linux x86-64 virtual machine that you can throw away. Install Node 22, `git`, `gcc` and static libc.
2. Check out a reviewed commit. Note its full ID.
3. Run `npm ci`. Install scripts are off, and the lock file fixes every version.
4. Run `npm run check`. Skipped isolation tests mean that this machine cannot run jobs.

For a machine without network, fill an npm cache elsewhere with the same lock file, copy it over, and use `npm ci --offline --cache DIR`. This has not been tested.

## First run

It uses synthetic data only. Add `--disposable-vm NAME` to state that you may lose this VM. Your name goes into the record.

```bash
sudo node ops/runbooks/dsi-ops.mjs isolation --runner "$STATE/runner" --disposable-vm NAME
```

```bash
sudo node ops/runbooks/dsi-ops.mjs first-run --disposable-vm NAME
```

The second command gives one answer, one denial and one patch receipt, and compares them with [expected.v1.json](expected.v1.json). Exit 6 means that the patch part did not run.

Then create the real state:

```bash
node ops/runbooks/dsi-ops.mjs init --authority "$STATE/authority" --anchor "$ANCHOR"
```

## Back up

Use the commit that is running as `--revision`. Name indexes with `--rebuild`: they are listed, not saved.

```bash
node ops/runbooks/dsi-ops.mjs backup --out "$BACKUPS/2026-01-01" --anchor "$ANCHOR" --revision COMMIT --store authority:authority="$STATE/authority" --store knowledge:evidence="$STATE/knowledge" --rebuild code-index
```

| Store | Backed up | Why |
|---|---|---|
| Authority | Yes | Audit history, used approvals |
| Evidence, receipts, tasks, attempts | Yes | Cannot be rebuilt |
| Code index, retrieval index | No | Rebuild from pinned sources |
| Runner | No | Disposable |
| Anchor, watermarks | Separately | See above |
| Keys, blind evaluation store | Never by this tool | Separate custody |

Backups are not encrypted. Keep them on an encrypted disk. How long to keep them is an open owner decision.

## Restore

The target must be a new directory. The state in use is not changed.

1. Check the copy: `node ops/runbooks/dsi-ops.mjs verify --backup DIR`
2. Restore it:

   ```bash
   node ops/runbooks/dsi-ops.mjs restore --backup DIR --to "$STATE-restored" --anchor "$ANCHOR"
   ```

3. Read the result. `withheld` counts records that were withdrawn, or that depend on one. They are not on the restored disk. `lost_audit_entries` is the loss window.
4. Rebuild every index under `rebuild` from the restored stores. Never copy an old index: it can hold withdrawn text.
5. Point DSI at the new directory and run `status`. It is halted.
6. Resume with a human signature (below).

After an interruption, run the same command again. It removes its own partial directory first. Once a restore has reached the anchor, the old state no longer opens, because the anchor has moved on.

Stores with their own watermark (knowledge releases #8, memory #27) also need their current signed notice before they serve. This tool has not been tested with them.

The task store of #16 has its own anchor file. A copy older than that file is refused until a person adopts it, which sends all open tasks to a person. The file must not be in the backup. Backup refuses a store that contains a file named like an anchor or watermark (`floor_inside_store`): move that file next to `$ANCHOR` first. If its default place is among the receipts, the receipts cannot be backed up until it is moved.

## Resume

1. `node ops/runbooks/dsi-ops.mjs resume-request --authority DIR --anchor DIR` prints what to sign.
2. The owner signs a `human-approval` decision with that subject, epoch and policy digest, on their own machine. `signDecision` in `policy/capabilities/approval.mjs` shows the format. No DSI process may hold that key.
3. `node ops/runbooks/dsi-ops.mjs resume --authority DIR --anchor DIR --principals FILE --decision FILE`

A signature works once, for this halt only. Old sessions, leases and approvals stay void.

## Update and downgrade

1. Stop (see INCIDENT.md) and make a backup.
2. Check out the new commit, then run `npm ci` and `npm run check`.
3. Run `first-run`, `status`, and resume.

To go back, check out the old commit. If the state schema changed, the old code refuses the new state with `authority_schema`. Restore the backup from step 1. Everything since then is lost, except revocations.

## Drills

```bash
sudo node ops/runbooks/dsi-ops.mjs drill --disposable-vm NAME
```

| Drill | Shows |
|---|---|
| `lost-state` | Withdrawn records, pending approvals and old leases stay dead after a restore |
| `corrupt-backup` | Damaged and forged copies are refused |
| `incompatible-schema` | Old code refuses new state; the earlier backup restores |
| `stale-revocation` | An old or missing anchor is refused |
| `interrupted-restore` | A crash at each of four stages leaves nothing half-made in use |
| `disk-full` | Backup and restore refuse; a full authority disk allows nothing |
| `kill-switch` | Running jobs end and cannot deliver |
| `kill-switch-without-authority` | Jobs end even if the halt cannot be recorded |
| `abandoned-runner` | The next start removes a crashed supervisor's job |
| `outdated-permissions` | A backup from before every change of rights brings none of them back: used approvals, a left reviewer, a withdrawn key, an old policy, an old lease |
| `stale-audit-watermark` | Lost audit entries are counted exactly, and nobody can shrink or hide the gap |
| `killed-restore` | The same four stages as `interrupted-restore`, with a real `SIGKILL` |
| `restore-at-size` | Time and completeness at two sizes |
| `expired-lease` | A job ends when its lease does, and its output is refused |
| `stop-during-verification` | A stop in the middle of a verification leaves no receipt |
| `withdrawal-during-restore` | A withdrawal in the middle of a restore is honoured, or refused so that somebody notices |
| `disk-fills-during-restore` | The disk fills in the middle. Nothing half-made stays, and a repeat works |
| `clock-ran-ahead` | A backup from a time a year ahead comes back safely after two signatures |
| `stop-under-load` | Three jobs with five processes each end while three processes write without a pause |

### Measured on synthetic state

One small cloud VM, one or two runs each, with a few records unless the row says more. These are not targets. Real targets need real sizes and the owner's acceptance.

| Measure | Time |
|---|---|
| Backup | 4 and 5 ms |
| Restore after loss of everything but the anchor | 7 and 9 ms |
| Stop with one running job | 34 and 35 ms |
| Stop with an unusable authority | 32 and 31 ms |
| Stop three jobs under load | 51 and 58 ms, first job dead after 19 and 27 ms |
| Sweep one abandoned job | 11 and 14 ms |
| Restore 50 records and 1,000 audit entries | 24 and 23 ms, 45 of 45 allowed records back, 5 withdrawn ones absent |
| Restore 1,000 records and 50,000 audit entries, 11 MB | 441 and 535 ms, 900 of 900 back, 100 absent |
| Stop in the middle of a verification | 35 and 36 ms, first job dead after 6 ms both times |
| End a job whose lease ran out | 9 and 11 ms |

Restores take longer than before (288 and 305 ms at 1,000 records), because a recovery now checks the whole audit first.

In `lost-state`, the loss window was three audit entries: everything after the backup. The revocations among them were kept.

## Not qualified

- No independent operator has followed this runbook.
- Restore with the real knowledge, memory and task stores.
- Offline installation.
- Loss of the whole machine. The drills delete files, not disks.
- A copy of a store of plain files is not one moment in time. Stop writers first.
