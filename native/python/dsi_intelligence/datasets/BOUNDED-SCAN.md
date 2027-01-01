# Near-duplicate scan limits

The detector uses the existing five-word-run comparison against the shorter text, with numeric normalization and the same integer percentages.
Identical run sets retain their canonical chains, and distinct sets retain every qualifying representative pair. The rare-run prefix cannot omit a
qualifying pair. Compact postings and one visitation marker per set avoid materializing a candidate set for each text.
Verbatim copies reuse normalization and tokenization within the scan. Every copy still counts against the row and input-character budgets.

The default scan admits up to 20,000 rows, 65,536 characters per text, 8 million input characters, and 500,000 indexed runs with up to 8 million
run characters. The work ceiling is 4 million posting visits and candidate comparison runs combined. Up to 50,000 matches are sorted using canonical ID ranks computed once per input row. Python callers can supply `ScanLimits` and collect aggregate `ScanStats`. CLI builds use the defaults.

`near_scan_incomplete` means the scan stopped on a limit or cancellation before returning any result. A dense corpus may require more
output than the configured limit. A signed release is rechecked before a build stores its manifest. There are no disk checkpoints to trust,
resume or clean up. Restart from the current signed release, rights and exclusion state.

Run `uv run --locked python -m tests.datasets.bench_near` from `native/python` for the seeded 1,000, 5,000 and 10,000 row benchmark.
It uses a 384 MiB address-space cap and prints run counts, comparisons, emitted pairs, wall time and peak RSS for distinct template variants
and verbatim copies. The cap applies to benchmark processes. Resource limits in normal builds govern the scan and its output.

Matched runs on Linux x86-64 with Python 3.12.14 compared the same fixture against `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`.
The 90% verbatim-copy workload used seed 292 and four repeated synthetic reserve templates. Times are medians of three subprocesses.

| Rows | Exact matches | Baseline seconds | Candidate seconds | Candidate peak RSS (MiB) |
|---:|---:|---:|---:|---:|
| 1,000 | 905 | 0.0876 | 0.0261 | 15.09 |
| 5,000 | 4,517 | 0.3892 | 0.0417 | 17.52 |
| 10,000 | 9,003 | 1.1887 | 0.1130 | 20.72 |

The nine matched runs for distinct variants preserved match counts, scan counters and refusal states. All 0% runs completed. At 5%, the
1,000- and 5,000-row scans emitted 1,083 and 21,976 matches. The 10,000-row run at 5% and all 90% variant runs refused at the
50,000-match ceiling before emitting any result. Peak candidate RSS across all cases was 60.42 MiB.

The canonical ID ordering change was also compared with the previous PR revision `9a7a20a919ab5b861b32caf2071805f654b8db67`.
All 12 workloads preserved the same counters, match counts and refusal states in three repetitions. At 10,000 rows, the 90%
verbatim-copy workload emitted 9,003 pairs in a median 0.075 seconds (baseline 0.094 seconds) and peaked at 20.82 MiB RSS.
The 5% variant workload reached the result limit in 0.667 seconds (baseline 0.991 seconds) and peaked at 60.50 MiB RSS.
The 0% variant workload was slower on the shared machine (0.867 versus 0.646 seconds) and peaked at 58.17 MiB RSS.
