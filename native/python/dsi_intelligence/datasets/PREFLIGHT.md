# Dataset preflight counts

`datasets preflight INPUT.json --at TIME` reports the status of imported candidates before admission. It reports per-purpose discovered,
eligible, denied, expired, withdrawn and quarantined counts. The status counts sum to discovered. Duplicates are a subtotal of eligible passages with the same exact content for that purpose. Eligibility and role
coverage keep counting the separate sources and their grants.

Supply the optional `knowledge` configuration from `datasets build` to check withdrawals against the current signed notice.
The command records the notice digest, sequence and expiry and rechecks them before emitting the aggregate. With no knowledge
configuration the report marks withdrawal state as unavailable. Rights and facts are still evaluated at the requested `--at` time.

The command omits source identifiers and the internal per-passage rows. Preflight eligibility describes inputs that can proceed to
separate admission and release review. An approved export and its current grants and evaluator exclusion generation are required
before reporting counts for real research.

From `native/python`, run `PYTHONPATH=tests uv run --locked python -m tests.datasets.bench_preflight` for the
1,000- and 10,000-candidate grant lookup benchmark. It uses invented candidates and prints counts, wall time and peak RSS.
