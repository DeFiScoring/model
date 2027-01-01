# Operator runbook

Issue [#116](https://github.com/DeFiScoring/model/issues/116), for the requirements of [#31](https://github.com/DeFiScoring/model/issues/31). Status: **provisional, not qualified**. Its author drilled it on synthetic state. A second operator has not repeated it.

In an emergency, go to [INCIDENT.md](INCIDENT.md). For the step from the JavaScript version, go to [MIGRATION.md](MIGRATION.md).

Every command prints JSON and uses the [shared exit codes](../../../contracts/exit-codes.v1.json). `$STATE` is a private folder outside every checkout. `$ANCHOR` is on a different disk.

## The anchor

The anchor holds what must never go backwards: the epoch, the fencing counter, every withdrawal, every operation, the trust policy and the list of backups.

- Never put it in the same backup as the rest. If both go back together, withdrawn rights return and nothing can notice.
- Copy it often, to a place of its own. An older copy is refused.
- If it is lost, no backup can be restored. An owner decides then.

## Install

1. Use a Linux x86-64 virtual machine that you can throw away. Install Git and the Rust version in `native/rust/rust-toolchain.toml`. Node is not needed.
2. Check out a reviewed commit. Note its full ID.
3. In `native/rust`, run `cargo build --release --locked`. The programs are in `target/release`.
4. Run `cargo test --locked`.

## First run

It uses synthetic data only. `--disposable-vm` states that you may lose this VM.

```bash
sudo dsi-recovery first-run --disposable-vm NAME
```

It gives one answer, one denial and one patch receipt, and compares them with the [published digests](../../../native/rust/crates/dsi-recovery/data/expected.v1.json). Exit 6 means that the patch part did not run.

Then create the real state with `dsi-authority init`, see the [runbook of the authority](../authority/RUNBOOK.md#start-and-serve).

## Back up

Use the commit that is running as `--revision`. Name indexes with `--rebuild`: they are listed, not saved.

```bash
dsi-recovery backup --out "$BACKUPS/2026-01-01" --anchor "$ANCHOR" --revision COMMIT --store authority:authority="$STATE/authority" --store knowledge:evidence="$STATE/knowledge" --rebuild code-index
```

| Store | Backed up | Why |
|---|---|---|
| Authority | Yes | Audit history, used approvals |
| Evidence, receipts, tasks, attempts | Yes | Cannot be rebuilt |
| Code index, retrieval index | No | Rebuild from pinned sources |
| Runner | No | Disposable |
| Anchor, watermarks | Separately | See above. Name other ones with `--floor` |
| Signing keys, blind evaluation store | Never by this tool | Separate custody |

A backup of the research store holds `source-key.bin`, which hides the source that an ID stands for. Without it, the same sources would get new IDs. So a backup is as private as the store itself. Backups are not encrypted. Keep them on an encrypted disk. How long to keep them is an open owner decision. A store of plain files is not copied at one moment, so stop its writers first.

## Restore

The target must be a new folder. The state in use is not changed.

1. Check the copy:

   ```bash
   dsi-recovery verify --backup DIR
   ```

2. Restore it:

   ```bash
   dsi-recovery restore --backup DIR --to "$STATE-restored" --anchor "$ANCHOR"
   ```

3. Read the result. `withheld` counts records that were withdrawn, or that rest on one. They are not on the restored disk. `lost_audit_entries` is the loss window.
4. Rebuild every index under `rebuild` from the restored stores. Never copy an old index: it can hold withdrawn text.
5. Check the [private Python stores](#private-python-stores) and the [tasks](#tasks).
6. Point DSI at the new folder. It is halted.
7. Start again with a signature: `dsi-authority resume`. Old sessions, leases and approvals stay void.

After an interruption, run the same command again. It removes its own unfinished folder first. Once a restore has reached the anchor, the old state no longer opens.

### Checked restore of private stores and tasks

Stop the old runtime and its writers before taking or checking a copy. Keep the current Python journal watermarks, the complete metering journals and their companions, and the task anchor in trusted locations outside the backup. For metering, use the surviving quiesced attempts directory or an independently retained current copy. A checkpoint from before the last activity cannot prove the current cost. If the current records were lost, leave metering unproven.

Use the reviewed installed Python and Go executables. Supply the verifier and external reference together for each kind of store in the backup:

```bash
dsi-recovery restore --backup "$BACKUP" --to "$RESTORED" --anchor "$ANCHOR" \
  --python-watermarks "$MARKS" --python-verifier "$DSI_INTELLIGENCE" \
  --metering-baseline "$KEPT_ATTEMPTS" \
  --task-anchor "$TASK_ANCHOR_DIR" --task-verifier "$DSI_ENGINEERING"
```

The command stages a private copy and discards the old inference switch. Both checks must report current, cover every staged plain store, and find zero held task leases. An unproven or refused result leaves the destination and current authority untouched. If a surviving task store still has expired leases, run the normal scheduler sweep under current authority and take a fresh backup after reviewing its state. If only a rolled-back task copy survives, its existing adoption procedure requires a fresh signed decision and sends unfinished work to a person.

The `verification` record contains the checked store names and canonical report digests, plus the recovered authority generation, epoch, fencing floor, and audit head. Keep this record with the backup digest. The restored runtime starts halted and inference starts stopped. An independent operator reviews the evidence and obtains a fresh authority resume decision before separately enabling inference. Keep unresolved reservations charged until reconciled through the existing metering process.

The advisory restore lock covers staging and cleanup in the target directory. If another restore has that directory locked, wait for it to finish before retrying. Before the anchor is advanced, a failed checked restore leaves the old state available at its existing halt status. After the anchor advances, recover again into a fresh directory using the surviving anchor. The previous database is stale and the authority refuses it.

A signed release store lies outside `DSI_HOME`. It checks itself when it is opened, and needs its current signed notice.

### Private Python stores

These are `attempts`, `research` and `verified` in `DSI_HOME`. Save each one with the kind `files`, and name the watermarks:

```bash
dsi-recovery backup --out "$BACKUPS/2026-01-01" --anchor "$ANCHOR" --floor "$DSI_HOME/watermarks" --revision COMMIT --store authority:authority="$DSI_HOME/authority" --store attempts:files="$DSI_HOME/attempts" --store research:files="$DSI_HOME/research" --store verified:files="$DSI_HOME/verified"
```

Use the checked restore above for cutover. The older `--unchecked` mode allows copying specific stores into a halted quarantine for inspection:

```bash
dsi-recovery restore --backup DIR --to "$STATE-restored" --anchor "$ANCHOR" --unchecked attempts --unchecked research --unchecked verified
```

Keep quarantined stores out of service. Even a quarantine restore advances the authority anchor. Compare the copy with the retained watermarks before an import attaches new marks to old data. [Journal checker](https://github.com/DeFiScoring/model/pull/172) · [Research watermark](https://github.com/DeFiScoring/model/pull/176)

```bash
dsi-intelligence restored check "$STATE-restored" --watermarks "$DSI_HOME/watermarks"
```

| Exit code | Do |
|---|---|
| 0 | Go on |
| 1 | Keep `unproven` stores out of service. Supply the separately retained metering baseline or rebuild research from the current admitted export after the owner reviews its provenance |
| 3 | Do not use the copy. Take a newer backup. If there is none, the owner of the store decides. Never edit or copy a watermark to get past this |

A restore leaves every file `inference.switch` out and names it under `inference_stopped`, so inference is stopped in the copy. After the checks, a person runs `dsi-intelligence inference enable`.

### Tasks

Save the folder `tasks` with the kind `files`. Its anchor is `tasks.anchor.json` in `DSI_ANCHOR_DIR`, or in the folder `$DSI_HOME-anchor`. It is not the anchor of the authority. Never put it in a backup. Compare the copy with it:

```bash
dsi tasks restored "$STATE-restored" --anchor "$DSI_HOME-anchor"
```

| Exit code | Do |
|---|---|
| 0 | Go on |
| 1 | Nobody can tell how old the copy is: the anchor is missing, is older than the copy, or comes out of it. The owner of the store decides |
| 3 | `store_rolled_back`: the copy is older than the anchor. The store refuses every change until a person signs `store_adopt`. Then all unfinished tasks wait for a person, and no lease of the copy counts. No command asks for that signature yet: only a program of the host can, with `AdoptRestored`. Any other code: do not use the copy |

`leases` counts tasks that a worker held when the copy was made.

## Go back

A restore changes neither the backup nor the old state. If the copy is not good, restore another backup into a new folder. What was withdrawn since then stays withdrawn, because the anchor keeps it. Do not go back to the old state: it no longer opens.

## Update and downgrade

1. Stop and make a backup.
2. Build the new commit and run its tests and `first-run`.
3. Look at the state with `overview`, then resume.

To go back, build the old commit. If the tables changed, the old version refuses the state with `authority_schema`. Restore the backup from step 1. Everything since then is lost, except withdrawals and the record of operations.

## Drills

One drill runs all three languages on one machine: `native/go/internal/orchestration/drill_test.go`. The job `Native integration` runs it with the installed programs.

```bash
cargo test --locked -p dsi-recovery
```

With real jobs and small disks, as root on a VM that you can throw away:

```bash
cargo test --locked -p dsi-recovery --features jail-tests
```

`tests.v1.json` names each drill of the JavaScript version and the test that repeats it.
