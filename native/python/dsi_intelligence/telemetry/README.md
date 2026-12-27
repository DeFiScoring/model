# Budgets and telemetry

- `ledger.py` is an append-only, hash-chained event file. Fields are an allowlist, so prompts, answers and paths cannot be written.
- `meter.py` reserves memory, time, tokens and steps before each dispatch and settles once. Its totals are a replay of the ledger, so a restart sees the same numbers.
- `kill_switch.py` stops every process that watches the switch file. A missing file means stopped.
- `economics.py` reports p50, p95 and cost per task accepted by an independent reviewer. See the rules below.
- `jsontext.py` reads JSON with the number rules of the legacy implementation, so that a digest over a stored line stays the same.

Run `dsi-intelligence inference stop` for an emergency stop, `dsi-intelligence inference enable` to allow work again and `dsi-intelligence inference status` to look.

## What counts as a cost

- A missing input makes the cost unknown and is named. So do an attempt that was never settled and a missing or empty list of the writers of an accepted task. Unknown tokens, energy and money are never written as zero.
- An acceptance counts only when the reviewed attempt was settled as completed. One for work that never ran or failed makes the cost per task unknown (`accepted_work`).
- The reviews of the latest reviewed attempt decide, so a task that was rejected and then repaired counts as accepted, with the cost of every attempt.

## Stores

`FILE` holds one JSON line per event. `FILE.head` is a SQLite file with the writer lock and the last entry. Keep both together. The bytes and the table are those of the legacy implementation: each side opens what the other wrote, and both obey one lock.

## What the ledger protects against

- **Edits:** the hash chain breaks.
- **Two writers:** the second one is refused with `ledger_locked`. The operating system frees the lock when the first process ends.
- **Lost lines at the end:** a ledger that is shorter than its record, or that has lost `FILE.head`, is refused.
- **A crash or a full disk:** a line that was cut short was never confirmed. The next open drops it.

Someone who can change both files can still rewrite history. This finds loss and accidents, not a determined owner of the account.

## Not proven

- Nothing else in the process may open `FILE.head`: closing a second handle would drop the lock of SQLite. No check enforces this.
- Tested on Linux only, and never against a real power loss.
