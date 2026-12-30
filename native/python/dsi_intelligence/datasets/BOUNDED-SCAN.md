# Near-duplicate scan limits

The detector uses the existing five-word-run comparison against the shorter text, with numeric normalization and the same integer percentages.
Identical run sets retain their canonical chains, and distinct sets retain every qualifying representative pair. The rare-run prefix cannot omit a
qualifying pair. Compact postings and one visitation marker per set avoid materializing a candidate set for each text.

The default scan admits up to 20,000 rows, 65,536 characters per text, 8 million input characters, and 500,000 indexed runs with up to 8 million
run characters. The work ceiling is 4 million posting visits and candidate comparison runs combined. Up to 50,000 matches are ordered in
2,048-entry in-memory chunks. Python callers can supply `ScanLimits` and collect aggregate `ScanStats`. CLI builds use the defaults.

`near_scan_incomplete` means the scan stopped on a limit or cancellation before returning any result. A dense corpus may require more
output than the configured limit. A signed release is rechecked before a build stores its manifest. There are no disk checkpoints to trust,
resume or clean up. Restart from the current signed release, rights and exclusion state.

Run `uv run --locked python -m tests.datasets.bench_near` from `native/python` for the seeded 1,000, 5,000 and 10,000 row benchmark.
It uses a 384 MiB address-space cap and prints run counts, comparisons, emitted pairs, wall time and peak RSS. The cap applies to benchmark
processes. Resource limits in normal builds govern the scan and its output.
