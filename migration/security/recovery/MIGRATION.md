# Move the authority from JavaScript to Rust

Both versions have the same tables, so nothing is converted. The Rust version gets a copy. **The original stays as it is, and that is the way back.** This was tried with a synthetic state that the JavaScript version wrote.

No real state exists that this was tried on. The switch itself needs the reviewed cutover of [#110](https://github.com/DeFiScoring/model/issues/110).

## Before

1. End every service that uses the authority.
2. Stop the original, and look at it. `audit.ok` must be true.
3. Copy both folders to a safe place, the anchor apart from the state.

## Move

The new folders must not exist. Keep the new anchor on another disk than the new state. `FILE` is the adopted trust policy. Leave it out only if there is no ledger.

```bash
dsi-recovery migrate --state OLD --anchor OLD_ANCHOR --to-state NEW --to-anchor NEW_ANCHOR --policy FILE
```

It refuses, and leaves nothing behind, if one of these checks fails:

| Check | Code |
|---|---|
| The original is halted, and the stop is finished | `original_not_halted`, `original_stop_unfinished` |
| Both files are whole, and hold only the tables that this version creates | `authority_corrupt`, `authority_schema` |
| Neither file is older than the other | `authority_rolled_back`, `anchor_rolled_back` |
| The audit chain is whole, and every operation has its entries | `audit_broken` |
| The policy is the adopted one | `trust_policy_not_current` |
| Every row of every table arrived, and the original did not change meanwhile | `original_changed` |
| After the start of the copy, used approvals, withdrawals, duties and operations are the same | `copy_not_equal` |

The report is in `migration.json` in the new folder. It has the number of rows and a digest for each table, but no content.

If the program is killed, remove the two new folders and run it again. A new state without its anchor does not open.

## Start

The copy is halted. Its epoch is a million ahead, so a signature for one of the two never counts at the other. Sessions, leases and open approvals are gone. A person signs `dsi-authority resume` for the copy. **Never resume both.**

## Go back

1. Stop the copy.
2. Compare:

   ```bash
   dsi-recovery compare --state OLD --anchor OLD_ANCHOR --to-state NEW --to-anchor NEW_ANCHOR
   ```

3. Exit 0: the copy has recorded nothing that the original lacks. Use the original again and resume it with a signature.
4. Exit 3: the copy has used an approval, begun an operation or withdrawn something, or one of the two is not halted. Do not go back. The approval would count again, and the withdrawal would be lost. A resume of the copy counts as such a step, so go back before it, or stay.
