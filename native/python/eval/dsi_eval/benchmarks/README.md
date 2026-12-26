# Benchmarks (#126)

No model has run here. No candidate, machine or purchase is qualified by this package. Every size and price in the sheets is an estimate from another source, and nobody has reviewed the licences.

The sheets stay in `benchmarks/hardware/` and the scenario in `benchmarks/scaling/`. This package reads them there. Their READMEs explain the numbers.

## Commands

Run them in `native/python/eval`.

| Command | Result |
|---|---|
| `python3 -m dsi_eval.benchmarks feasibility` | Which candidate fits which machine, by estimate |
| `python3 -m dsi_eval.benchmarks plan` | Every planned trial with its refusals. No row is a result |
| `python3 -m dsi_eval.benchmarks trial FILE.json` | Checks a trial. No runtime is connected yet ([#120](https://github.com/DeFiScoring/model/issues/120)), so it writes an `unrun` row and exits with 6 |
| `python3 -m dsi_eval.benchmarks report` | The scaling report. All inputs are assumed |
| `python3 -m dsi_eval.benchmarks stress` | Seeded Monte Carlo against the closed form |
| `python3 -m dsi_eval.benchmarks.measure run --runs 20 --input FILE -- COMMAND` | Measures a command at one and at two times the load |
| `python3 -m dsi_eval.benchmarks.measure compare A.json B.json` | Ratios, for equal work on an equal host only |

## How `measure` counts

- Load is the number of runs at the same time. With load 2 it does twice as many runs, so each lane does equal work.
- A run is one whole process, with its start. Time and memory come from the system, not from the command.
- p50 and p95 are nearest rank, over completed runs only. With fewer than 20 runs, p95 is the slowest run.
- Failed, timed out and cancelled runs have their own counts. A command that is not there gives an `unrun` row with empty numbers.
- Throughput includes the small starter process of each run.
- Peak memory cannot be seen below the size of that starter, about 11 MB. Then the row says so and gives no number.
- The caller marks a stub with `--stub`. A stub is never compared with a real run. Different inputs, results, loads or hosts are refused too.

## Old JavaScript and new Python

Measured on 2026-12-26 with this command:

```bash
python3 -m tests.benchmarks.legacy_workload 20
```

Host: Intel Xeon at 2.10 GHz, 4 CPUs, 16.9 GB memory, GPU absent, Node 22.24.0, Python 3.13.18. Source: commit `d1528623` with uncommitted files, this package among them.

Each run handles 12 small documents 400 times: the six contract samples, and the same six with a field missing. "Start" does no work and shows the cost of starting. Both sides gave the same result digest in each pair. All 360 runs were real and completed.

| Work | Load | Code | Wall p50, ms | Wall p95, ms | CPU p50, ms | Runs per s | Peak memory, MB |
|---|---|---|---|---|---|---|---|
| Start | 1 | old | 232 | 292 | 311 | 3.8 | 70 |
| Start | 1 | new | 81 | 101 | 80 | 9.5 | 21 |
| Start | 2 | old | 261 | 299 | 300 | 6.9 | 72 |
| Start | 2 | new | 92 | 124 | 83 | 16.7 | 21 |
| Digest | 1 | old | 335 | 451 | 428 | 2.6 | 76 |
| Digest | 1 | new | 717 | 936 | 673 | 1.3 | 21 |
| Digest | 2 | old | 425 | 571 | 399 | 4.2 | 77 |
| Digest | 2 | new | 657 | 720 | 646 | 2.9 | 22 |
| Contract check | 1 | old | 269 | 300 | 381 | 3.4 | 78 |
| Contract check | 1 | new | 765 | 838 | 764 | 1.2 | 22 |
| Contract check | 2 | old | 387 | 489 | 385 | 4.6 | 79 |
| Contract check | 2 | new | 789 | 1129 | 758 | 2.3 | 22 |

Python starts faster and needs less than a third of the memory. It is slower per document. From CPU time without the start, at load 1:

| Work for one document | Old, µs | New, µs |
|---|---|---|
| Digest | 24 | 124 |
| Contract check | 15 | 143 |

Limits: other programs used the same machine during the run, so the wall times are rough and the CPU times are the better guide. This is one container and one day. It says nothing about a model, Rust or Go. Those rows are unrun.

| Digest of | Input | Old | New |
|---|---|---|---|
| Start | `abec37f9d20a` | `40011c012ea7` | `3072866a5510` |
| Digest | `b03c858618a8` | `beb7ce11d0c7` | `bc3af3c4134e` |
| Contract check | `f6824dc30dda` | `f80bfb6dce2a` | `95b44fefd626` |

These are the first 12 characters. The full documents are not committed.

## Differences from the old code

| Old | Now | Reason |
|---|---|---|
| An unknown parameter total, fixed cache or context limit could give "fits" | `total_parameters_unknown`, `kv_unknown`, `context_limit_unknown` | Corrected in pull request 68, in files that are not on `main` yet |
| Accepted tasks could be added to a trial that failed | `accepted_without_completed_run` | An acceptance needs completed work |
| Yearly cost and break-even hours were doubles | Exact fractions | Money is never a double here. The last digit of some hours differs |
| Zero years, a residual share above 1 or more than 8,760 active hours gave a number | Unknown | The input is impossible |
| A model with an unknown cache was replayed as if it had none | It is left out, and its tasks are refused | Unknown is not zero |
| A trial started the runtime by itself | It gets a launcher as a parameter. A stub must say so | The runtime belongs to #120 |
