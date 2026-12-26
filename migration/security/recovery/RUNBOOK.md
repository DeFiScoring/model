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
| Keys, blind evaluation store | Never by this tool | Separate custody |

Backups are not encrypted. Keep them on an encrypted disk. How long to keep them is an open owner decision. A store of plain files is not copied at one moment, so stop its writers first.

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
5. Point DSI at the new folder. It is halted.
6. Start again with a signature: `dsi-authority resume`. Old sessions, leases and approvals stay void.

After an interruption, run the same command again. It removes its own unfinished folder first. Once a restore has reached the anchor, the old state no longer opens.

Stores with their own watermark also need their current signed notice before they serve. This tool has not been tested with them.

## Update and downgrade

1. Stop and make a backup.
2. Build the new commit and run its tests and `first-run`.
3. Look at the state with `overview`, then resume.

To go back, build the old commit. If the tables changed, the old version refuses the state with `authority_schema`. Restore the backup from step 1. Everything since then is lost, except withdrawals and the record of operations.

## Drills

```bash
cargo test --locked -p dsi-recovery
```

With real jobs and small disks, as root on a VM that you can throw away:

```bash
cargo test --locked -p dsi-recovery --features jail-tests
```

`tests.v1.json` names each drill of the JavaScript version and the test that repeats it.
