# Budgets and telemetry (#11)

- `ledger.mjs` is an append-only, hash-chained event file. Fields are an allowlist, so prompts, answers and paths cannot be written.
- `meter.mjs` reserves memory, time, tokens and steps before each dispatch and settles once. Its totals are a replay of the ledger, so a restart sees the same numbers.
- `kill-switch.mjs` stops every process that watches the switch file. A missing file means stopped.
- `economics.mjs` reports p50, p95 and cost per task accepted by an independent reviewer. A missing input makes the cost unknown, and so do an attempt that was never settled and a missing or empty list of the writers of an accepted task. An acceptance counts only when the reviewed attempt was settled as completed. One for work that never ran or failed makes the cost per task unknown (`accepted_work`). The reviews of the latest reviewed attempt decide, so a task that was rejected and then repaired counts as accepted, with the cost of every attempt.

Run `dsi inference stop` for an emergency stop and `dsi inference enable` to allow work again.

## What the ledger protects against

- **Edits:** the hash chain breaks.
- **Two writers:** the second one is refused with `ledger_locked`. The operating system frees the lock when the first process ends.
- **Lost lines at the end:** `FILE.head` stores the last entry. A ledger that is shorter, or that has lost this file, is refused. Keep both files together.

Someone who can change both files can still rewrite history. This finds loss and accidents, not a determined owner of the account.

## Record

Tested at `e56267a` on Node 22.24.0 with locked dependencies and synthetic data: `node --import ./test/support/no-network.mjs --test test/telemetry/*.test.mjs` gave 19 pass, 0 fail, 0 skipped. The author ran this. No person has repeated it.

Reservations per second, each with its settlement and a ledger on disk, 8 open at a time, median of 5 runs on 4 cores: **766 at 500 tasks and 695 at 1,000**. Runs of one size differ by up to a third. Command: `node benchmarks/scaling/throughput.mjs`, result in `benchmarks/scaling/throughput-measured.v1.json`.

Rollback: `git revert -m 1 MERGE`. The code before this change reads a ledger that this one wrote, including reviews with an attempt number (tried with `046a76a`). It counts acceptances by the old rule again, so do not use its cost per task.
