# Restored stores

`dsi-intelligence restored check DIR --watermarks DIR` says whether a restored copy of `DSI_HOME` may be used. It reads only, and it creates no file or folder.

A backup is older than the stores that it replaces. What was withdrawn, reverted or refused in the meantime would come back. So each journal also has a watermark outside its folder, and a backup never holds one ([`dsi-recovery`](https://github.com/DeFiScoring/model/pull/167)). Name the folder of the watermarks that stayed on the machine.

| Exit code | State | Meaning |
|---|---|---|
| 0 | `current` | Every journal has at least the entries that its watermark confirms |
| 1 | `unproven` | Nothing is damaged, but nobody can tell the age of something. A person decides |
| 3 | `refused` | A journal is older than its watermark, belongs to another history or has none, or a file is damaged or missing |

| Store | Checked |
|---|---|
| `attempts`, `verified`, `research/admissions`, `research/maintenance`, `research/queue`, `research/review` | The chain of the journal, against its watermark |
| `research` | The index and each file that it names. Always `unproven`: it has no watermark, so a passage that was held after the backup looks open again |
| `attempts/calls.jsonl`, `attempts/inference.switch` | Only whether they exist. Always `unproven` |

## Before you use a copy

- With `unproven` for `research`, import the newest export again. Admissions are safe: their journal has a watermark.
- The emergency stop can be lost with a copy. Run `dsi-intelligence inference stop` first, and enable it again after the check.
- A signed release store lies outside `DSI_HOME` and is not checked here. Opening it checks the signature, the watermark and the notices.
- Whoever can write the watermarks can make an old copy look current.
