# Budgets and telemetry (#11)

- `ledger.mjs` is an append-only, hash-chained event file. Fields are an allowlist, so prompts, answers and paths cannot be written.
- `meter.mjs` reserves memory, time, tokens and steps before each dispatch and settles once. Its totals are a replay of the ledger, so a restart sees the same numbers.
- `kill-switch.mjs` stops every process that watches the switch file. A missing file means stopped.
- `economics.mjs` reports p50, p95 and cost per task accepted by an independent reviewer. A missing input makes the cost unknown.

Run `dsi inference stop` for an emergency stop and `dsi inference enable` to allow work again.

The hash chain detects edits, not a rewrite of the whole file. One process writes a ledger at a time: two writers would fork the chain, and the next open would refuse the file.
