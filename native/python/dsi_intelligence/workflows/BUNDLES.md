# Workflow bundle verification

The bundle manifest and bundle ID retain their version 1 representation. The reader limits the manifest to 8 KiB
for at most nine fixed members. The request keeps its 1 MiB CLI limit, the cohort uses `MAX_COHORT`, and the calculation
and derived JSON members use `MAX_OUTPUT` per member. The reader rejects missing or unexpected members, nonregular files,
wrong sizes and changed content before returning a snapshot. All members are hashed in chunks of at most 64 KiB.

`bundle.read_selected` verifies the whole snapshot and returns only the named members. Status selects the report.
Replay materializes its request, cohort, record and report, and compares all regenerated member digests against the
old manifest. Callers that need every member can continue to use `bundle.read`.

Run the synthetic benchmark from `native/python` with
`uv run --locked python -m tests.workflows.bench_bundle`. It runs each of 1, 16 and 64 MiB with a same-size cohort
and calculation, one and four readers, three rounds per combination, and an isolated process per reader mode.
It reports bytes read per reader, total retained payload, peak traced allocations, peak RSS growth and p95 latency.
The full-reader mode provides a reference with the same integrity coverage. Verification can use more I/O than the
returned payload size because an unselected member can still invalidate a workflow.
