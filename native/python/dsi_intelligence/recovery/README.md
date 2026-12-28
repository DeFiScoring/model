# Restored stores

`dsi-intelligence restored check DIR --watermarks DIR` says whether a restored copy of `DSI_HOME` may be used. It reads only, and it creates no file or folder.

A backup is older than the stores that it replaces. What was withdrawn, reverted or refused in the meantime would come back. So each journal also has a watermark outside its folder, and a backup never holds one ([`dsi-recovery`](https://github.com/DeFiScoring/model/pull/167)). Name the folder of the watermarks that stayed on the machine.

| Exit code | State | Meaning |
|---|---|---|
| 0 | `current` | Every journal has at least the entries that its watermark confirms, and the research index is that of the last import |
| 1 | `unproven` | Nothing is damaged, but nobody can tell the age of something. A person decides |
| 3 | `refused` | The research index is not that of the last import, a journal is older than its watermark, belongs to another history or has none, or a file is damaged or missing |

| Store | Checked |
|---|---|
| `attempts`, `verified`, `research/admissions`, `research/maintenance`, `research/queue`, `research/review` | The chain of the journal, against its watermark |
| `research` | The index and each file that it names, and whether it is the index of the last import. `unproven` without a watermark, or when an import stopped halfway |
| `attempts/ledgers`: every `*.jsonl` file in `attempts` except the journal | The chain, and the record of the last entry beside it. A damaged, shortened or missing one is `refused`. A sound one is `unproven`, because nothing outside the copy says how new it is. `unsettled` counts reservations without a settlement. Their cost is unknown. Nothing is given back for them |
| `attempts/inference.switch` | `refused` when it allows inference: somebody can have stopped it after the backup. A stop is `current` at any age |

## Before you use a copy

- A research store gets its watermark with its next import by this package. The Node 22 intake writes none: after an import by it, the check refuses until this package imports.
- Run the check first. An import into an old copy gives it a new watermark, and then nothing shows its age.
- With `unproven` for `research`, import the newest export again. Admissions are safe: their journal has a watermark.
- `dsi-recovery restore` leaves the permission for inference out, so a restored copy is stopped. For a copy that was made in another way, run `dsi-intelligence inference stop` with `DSI_HOME` set to the copy. Enable it after the check.
- The tasks are checked by `dsi tasks restored`, see the [runbook](../../../../migration/security/recovery/RUNBOOK.md#tasks).
- A signed release store lies outside `DSI_HOME` and is not checked here. Opening it checks the signature, the watermark and the notices.
- Whoever can write the watermarks can make an old copy look current.
