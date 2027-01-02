# Benchmarks (#126)

No model has run here. No candidate, machine or purchase is qualified by this package. Every size and price in the sheets is an estimate from another source, and nobody has reviewed the licences.

The sheets stay in `benchmarks/hardware/` and the scenario in `benchmarks/scaling/`. This package reads them there. Their READMEs explain the numbers.

## Commands

Run them in `native/python/eval`.

| Command | Result |
|---|---|
| `python3 -m dsi_eval.benchmarks feasibility` | Which candidate fits which machine, by estimate |
| `python3 -m dsi_eval.benchmarks plan` | Every planned trial with its refusals. No row is a result |
| `python3 -m dsi_eval.benchmarks trial FILE.json` | Checks a proposed trial and returns its refusal or an `unrun` row |
| `python3 -m dsi_eval.benchmarks trial RECEIPT.json --process PROCESS.json` | Checks the native trial receipt named by `trial_receipt_digest` in the process configuration |
| `python3 -m dsi_eval.benchmarks report` | The scaling report. All inputs are assumed |
| `python3 -m dsi_eval.benchmarks stress` | Seeded Monte Carlo against the closed form |
| `python3 -m dsi_eval.benchmarks inventory [DIR ...]` | Processor, memory, accelerators, installed runtimes and model files. A file that it finds is not approved by that |
| `python3 -m dsi_eval.benchmarks runtime SPEC.json --process PROCESS.json` | Stand-in generation through the installed gateway |
| `python3 -m dsi_eval.benchmarks reliability SPEC.json --process PROCESS.json` | Installed gateway with overflow and cancellation probes |
| `python3 -m dsi_eval.benchmarks search [FILES ...] -- COMMAND` | A repository question as a whole process. The command gets each job as JSON in its last argument |
| `python3 -m dsi_eval.benchmarks rates SPEC.json --process PROCESS.json` | Installed assistant and meter with scripted responses |
| `python3 -m dsi_eval.benchmarks specialists SPEC.json --process PROCESS.json` | Scripted fixture checks through the native assistant |
| `python3 -m dsi_eval.benchmarks mixed SPEC.json --process PROCESS.json` | [Seeded mixed specialist workload](MIXED.md) |
| `python3 -m dsi_eval.benchmarks.measure run --runs 20 --input FILE -- COMMAND` | Measures a command at one and at two times the load |
| `python3 -m dsi_eval.benchmarks.anomaly_run LOG --revision SHA --toolchain TEXT --seconds N` | Whether the whole anomaly benchmark ran, from the log of a release test run. See [the anomaly guide](../../../../../migration/domain/monitoring/README.md) |
| `python3 -m dsi_eval.benchmarks.anomaly_release SUMMARY` | Whether that version meets the proposed release limits, and what got worse. See [below](#release-limits-of-the-anomaly-classifier) |
| `python3 -m dsi_eval.benchmarks.measure compare A.json B.json` | Ratios, for equal work on an equal host only |

"Unavailable" ends with exit code 6 and gives no numbers. The runtime, meter, assistant and search are parameters of the functions. A result made with a stub says `stub: true`.

Use the locked installation from `native/python` for the worker and the independent environment from `native/python/eval` for the evaluator. From `native/python/eval`, identify the executable, worker and installed package before reviewing the resulting process pins:

```sh
../.venv/bin/python -I adapters/benchmark_runtime.py --identify > process.json
printf '%s\n' '{"synthetic":true,"parallel":2,"requests":4,"context_tokens":2048}' > control.json
python3 -m dsi_eval.benchmarks runtime control.json --process process.json
```

The other connected controls use the same process pins. The process reply carries worker wall time, process CPU time, the affinity count and process RSS high-water mark. The evaluator measures subprocess round-trip time independently. Native trial imports retain the measured trial's artefact and runtime references and observed load statistics. The importer's resource measurements describe the receipt checker. Resource admission still needs registered measurement policy, context and hardware coverage for the trial itself. A GPU peak stays unknown when there is no device sampler.

`adapters/repository_search.py` answers the jobs of `search` with the native assistant and the Go index, without a model. Run it from `native/python/eval`, with the Python of the runtime (see `../../README.md`) and a built `dsi-engineering`:

```bash
python3 -m dsi_eval.benchmarks search 500 -- ../.venv/bin/python adapters/repository_search.py /path/to/dsi-engineering
```

## Committed results

| File | Here |
|---|---|
| `scaling/specialists-simulated.v1.json` | Reproduced byte for byte with the assistant of commit `f6c863f`. On `main` at `315d506` the old program itself gives another digest, `cffacd537f54`, because the later assistant uses 0.03% to 0.14% more tokens in the routed arm. No count of right or wrong answers differs. The port gives that digest too |
| `scaling/throughput-measured.v1.json` | A measurement of the old code. Its seal and its derived figures are checked. It was not measured again |
| `hardware/runtime-synthetic.v1.json`, `hardware/reliability-synthetic.v1.json` | Measurements of a real server with random weights. Their seals, form and list of checks are checked. The port has run only against a stub |

## How `measure` counts

- Load is the number of runs at the same time. With load 2 it does twice as many runs, so each lane does equal work.
- A run is one whole process, with its start. Time and memory come from the system, not from the command.
- p50 and p95 are nearest rank, over completed runs only. With fewer than 20 runs, p95 is the slowest run.
- Failed, timed out and cancelled runs have their own counts. A command that is not there gives an `unrun` row with empty numbers.
- Host reports distinguish visible CPUs from the readable cgroup quota. Integer parallelism is capped by the quota rounded up. The quota still bounds sustained CPU time when it is fractional.
- Throughput includes the small starter process of each run.
- Peak memory cannot be seen below the size of that starter, about 11 MB. Then the row says so and gives no number.
- The caller marks a stub with `--stub`. A stub is never compared with a real run. Different inputs, results, loads or hosts are refused too.

## Accounting benchmark

`python3 -m tests.benchmarks.cost_load 1000 2000` measures cost aggregation against an exact fixture with one failed attempt, one completed attempt and one independent review per task. The accounting indexes completed attempts once and reuses the index for review and cost validation. The result digest is comparable across implementations.

The accounting optionally accepts an explicit `tokens_micros_per_million` tariff. It includes all charged tokens, including failed attempts. Missing token charges keep the total unknown when that tariff applies. A measured cost per accepted task requires both complete cost inputs and independent acceptance evidence. The scripted native worker's fixture checks provide neither.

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
| An unknown parameter total, fixed cache or context limit could give "fits" | `total_parameters_unknown`, `kv_unknown`, `context_limit_unknown` | The old code has the same rule since pull request 68 |
| Accepted tasks could be added to a trial that failed | `accepted_without_completed_run` | An acceptance needs completed work |
| Yearly cost and break-even hours were doubles | Exact fractions | Money is never a double here. The last digit of some hours differs |
| Zero years, a residual share above 1 or more than 8,760 active hours gave a number | Unknown | The input is impossible |
| A model with an unknown cache was replayed as if it had none | It is left out, and its tasks are refused | Unknown is not zero |
| A trial started the runtime by itself | It gets a launcher as a parameter. A stub must say so | The runtime belongs to #120 |
| Hours and money were multiplied as doubles | Exact fractions | An amount that ends in one half could come out one micro-unit too low |
| `nvidia-smi` that fails gave the state `read` with an empty list | `tool_failed` | A failed tool has read nothing |
| A server that stayed busy for 20 s after a cancel got a time until idle | Unknown | It was not seen idle |
| Resident memory that nobody can read passed the memory check | Failed | Unknown is not proof |
| The last check looked at the latest process of each model | It looks at every process that was started | An older one could be left |
| Prompt lengths that do not change the token count gave sizes that are not numbers | `token_counts_do_not_grow` | |
| A search that lost questions or gave no digest of its answers was summed up | `questions_lost`, `answers_not_reported` | Lost work is not fast work |
| The peak of some runs without a number was not a number | Unknown | |
| The peak memory of a search process came from `ru_maxrss` | On Linux from `VmHWM` | `ru_maxrss` can hold the memory of the process that started it |
| The index of the search was built by the bench | A job with `index` asks the command for it | The index belongs to #121 |

## Release limits of the anomaly classifier

For [#234](https://github.com/DeFiScoring/model/issues/234). `anomaly-release.v1.json` is a **proposal of the evaluator**. The owner has not accepted it. The result is `not_met` or `met_pending_decision`, and never a release.

```bash
python3 -m dsi_eval.benchmarks.anomaly_release summary.json --scores NEW_SCORES --baseline ACCEPTED_SCORES
```

Without the two options both are `migration/domain/monitoring/family-scores.v1.json`. The scores have to carry the digests of the reports that the run reproduced. Exit codes: 0 every limit is met, 1 one is not, 2 the input cannot be used.

The four sets after `dev` hold 123 families. A family counts as a whole, because its cases have one cause. The interval is Wilson's, at 95 percent.

| Measured on the four sets | Now | 95 percent | Limit |
|---|---|---|---|
| The whole benchmark ran | 862 of 862 outputs, 10 of 10 reports | | all |
| Families in which every incident was found | 92 of 94 | 0.926 to 0.994 | lower end at least 0.90 |
| Families in which every report was right | 70 of 80 | 0.785 to 0.931 | lower end at least 0.75 |
| Families with a false alarm in quiet time | 2 of 122 | 0.005 to 0.058 | upper end at most 0.10 |
| Quiet ticks with a false alarm | 20 of 83,672 | | at most 1 in 1,000 |
| Longest delay until an incident was found | 21 ticks | | at most 30 |
| Time of the run | 60 to 89 s in five runs on GitHub, after 67 to 98 s of build | | at most 300 s |
| Any family worse than in the accepted version | none | | none |

- **The limits come from the same results that they judge.** They leave a margin of a few families, so they notice a loss. They do not show that the classifier is good enough for anybody's purpose. That needs a target from the owner and a fresh set that the builders have not seen.
- One family that gets worse fails the check, also when the averages hold. A person can accept it by accepting new baseline scores.
- The weakest places stay visible in `families_not_clean`. `every_feed_dark` and `reorg_one_report` are never found, and of the reports in sources with random gaps 4 of 22 are right.
- Six reports are still not covered by the run: four other methods, the comparison of estimators and the finality study.
- All data is invented. No real incident was tested.

## Installed native process controls

From `native/python/eval`, use an explicitly installed runtime Python to identify
its package and the worker. Use that same executable for the invocation.

```sh
/path/to/installed/python -I adapters/benchmark_runtime.py --identify > process.json
python -m dsi_eval.benchmarks runtime synthetic.json --process process.json
python -m dsi_eval.benchmarks reliability synthetic.json --process process.json
python -m dsi_eval.benchmarks rates synthetic.json --process process.json
python -m dsi_eval.benchmarks specialists synthetic.json --process process.json
```

A sample `synthetic.json` is
`{"synthetic":true,"requests":6,"parallel":2,"context_tokens":2048}`.
The runtime exercises the real gateway with a scripted provider. The rates and
specialist controls also run the installed assistant's evidence and receipt
checks. Reliability exercises cancellation and an oversized prompt. The external
clock covers process startup and reply validation. Worker elapsed time and Linux
process high-water RSS have their own fields. GPU coverage is unknown. Every
control has null independent acceptance and unit cost.

For an existing versioned trial receipt, set `trial_receipt_digest` in the
process file to its canonical document digest. Run
`python -m dsi_eval.benchmarks trial RECEIPT.json --process process.json`.
Native schema checks, cleanup rules, load counts and distributions are validated
in the worker. Import preserves the receipt source and offers inspection only.
The current trial format does not bind the registered benchmark context,
quantization, host identity and measurement policy for a resource admission.
The CLI with no process retains its unavailable or unrun behavior.

Rollback removes the optional process flags. Qualified or random-weight
experiments still use their separately authorized native trial entry point.

## Benchmark controller memory

Large stdout can distort a benchmark's controller memory even when the
worker's own RSS is low. The controller now hashes completed stdout in
bounded chunks from its existing spool file. Failed output does not contribute
to the output digest. The spool still needs disk space for the outstanding
outputs. Use the same input, output SHA-256, runtime and filesystem when
comparing runs. Native benchmark workers get a private temporary directory
under the controller's configured `TMPDIR`. The directory is cleaned on return
or timeout, and the worker's environment otherwise retains the existing
narrow allowance.

From `native/python/eval`, run the public synthetic output benchmark on each
revision using the same interpreter and temporary volume:

```bash
python -m tests.benchmarks.output_load
```

The workload uses six runs per lane. Each run writes the same 4 MiB to stdout.
Controller peaks are traced Python allocations, measured separately from the
worker's RSS. These measurements used Python 3.12.14 on an AMD EPYC 9V74 Cloud
instance with a four-CPU quota and a 32 GiB memory limit.

| Concurrent workers | Completed before / after | Controller peak before | Controller peak after |
|---:|---:|---:|---:|
| 1 | 6 / 6 | 4.04 MiB | 0.29 MiB |
| 2 | 12 / 12 | 8.06 MiB | 0.56 MiB |
| 4 | 24 / 24 | 12.11 MiB | 0.84 MiB |

All outputs had SHA-256
`2b07811057df887086f06a67edc6ebf911de8b6741156e7a2eb1416a4b8b1b2e`.
The original implementation was measured at
`c0b411828a22ca60d443c95c467f772132ca28df` with the same benchmark harness.
Shared-host latency varied between runs. The observations support the controller
allocation bound. Use the workload's wall-time percentiles and throughput as
diagnostics when repeating it on a quiet host.
