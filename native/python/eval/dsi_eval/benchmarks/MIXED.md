# Mixed specialist load rehearsal

From `native/python/eval`, identify the installed runtime and benchmark worker
as described in the benchmark README. Generate `process.json` in the same
container or host as the runs. It declares the executable, runtime and worker
digests, host fingerprint, CPU affinity count, readable cgroup limits, fixture
candidate digest, quantization (null for the stand-in) and acceptance-policy
digest. Every run must match that declaration.

```json
{"synthetic":true,"seed":299,"loads":[1,2,4,8],"repeats":3,"memory_budget_bytes":805306368,"context_tokens":4096,"lookup_mode":"uncached","plateau_periods":8,"fault_probe":true}
```

```sh
python -m dsi_eval.benchmarks mixed mixed.json --process process.json
```

The seeded schedule fixes a plateau, a burst from a noisy submitter and a
recovery window. It mixes installed lexical retrieval, a deterministic exact
arithmetic stand-in, scripted generation, and a scripted reviewer using the
native claim-checking path. The default windows form a smoke workload. Set
`"plateau_periods":8` for 96 plateau arrivals over a 14.4 s measurement window, and
`"fault_probe":true` to inject one recovery failure per replay. The full
schedule and SHA-256 are in the report. Use the same context limit (2,048–4,096)
and `lookup_mode` for each load. In `cached` mode the worker reuses the result
of one fixed lexical query over its unchanged synthetic corpus.

At each feasible load, three fresh processes and three prewarmed processes run
the same arrival stream. A bounded queue and per-case deadline keep failed,
cancelled and rejected requests in the accounting. The worker waits for the
gateway to settle and checks for open reservations. Wall latency starts at the
planned arrival, even when the event loop admits a job late. The receipt reports
that admission delay, the time waiting after enqueue, and time in service. The
evaluator reconciles the durations, attempts and charged tokens with per-task
rows. It reports p50/p95 by workload class and counts verified completions
inside the plateau separately from the burst and recovery. Warm runs record a
separate successful warmup. CPU time and RSS describe the worker process. The
first-content metric records when the scripted provider first emits text.
GPU usage, energy and model token latency require device and backend coverage.

Fixture-verified completions per minute describe this script and its hardware.
They provide no independently accepted task count, unit cost or approved
operating range. A live sweep needs approved candidates, a longer sustained
plateau, real evaluation decisions and trustworthy device counters.

## Native tool batching

Build the locked release `lending_trace` example from `native/rust/Cargo.toml`
with `cargo build --locked --release -p dsi-finance --example lending_trace`.
From `native/python/eval`, run the separate exact-unit conversion workload
using the absolute path and SHA-256 of that binary.

```sh
python -m tests.benchmarks.tool_load --sha256 "$binary_sha256" --cases 32 --runs 7 "$lending_trace"
```

Each pair uses the same fixed input and checks every output against independent
integer expectations. The result digest, hardware, concurrency and workload
must match before comparing one process per request with one process per batch.
Reported throughput includes the measurement wrapper and process starts.

## Scripted rehearsal results

Seed 299, 4,096 context tokens, six replays per load (three cold and three
prewarmed), 32 arrivals per replay. Measurements shared the Cloud machine with
other test processes.

| Slots | Verified of 192 | Canceled | Rejected | Median verified/min | Range verified/min | Worst replay p95, ms | Peak RSS, bytes |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 114 | 13 | 65 | 157.28 | 107.65–241.81 | 1,478.2 | 33,386,496 |
| 2 | 158 | 9 | 25 | 270.73 | 144.02–287.67 | 1,027.2 | 33,480,704 |
| 4 | 168 | 20 | 4 | 267.46 | 227.38–299.71 | 583.5 | 33,529,856 |
| 8 | 174 | 18 | 0 | 271.58 | 241.76–300.14 | 822.9 | 33,562,624 |

Across 768 arrivals, 614 completed and passed the fixture check, 60 were
canceled, and 94 were rejected. No fault outcomes or open reservations were
recorded. The two higher concurrency settings reduced rejected work without a
clear separation in observed throughput. Shared host load and short samples
limit interpretation.

Schedule digest `ccffce413f2b78f7691ad126065c289b62d62823fb522e35c0f32a7770fa9e47`.
Report digest `76733e0fde39b9c5a2651f237b5f1e0292052b966dd18776c63ff4d27ee3037f`.

## Reconciliation on main

The replay from PR #362 was applied to main at `f3f0f17357686b03d8c7d05cbed56c7d9168c20d` and repeated in the four-CPU-quota Cloud container with Python 3.12.14. The baseline uses the PR worker, and the revised smoke uses the same schedule with arrival-based timing and per-task accounting. The condition columns show medians over three repetitions each.

| Slots | Baseline verified/min | Revised cold verified/min | Revised prewarmed verified/min | Revised worst queue p95 ms |
|---:|---:|---:|---:|---:|
| 1 | 228.30 | 250.18 | 233.33 | 114.78 |
| 2 | 261.75 | 262.63 | 262.10 | 254.61 |
| 4 | 297.73 | 298.27 | 299.81 | 178.03 |
| 8 | 300.28 | 292.03 | 297.89 | 84.24 |

These short runs leave four and eight slots in the same observed throughput range. Shared-host interference matters. The boundary and timer corrections affect which work finishes on time, so variations in accepted fixture work are part of the recorded result.

The longer schedule used `"plateau_periods":8`, `"fault_probe":true`, and loads `[2,4]`. Each repetition had 116 arrivals. The measured first-token, energy and GPU metrics remain unavailable.

| Slots | Verified of 696 | Failed | Canceled | Rejected | Cold verified/min | Prewarmed verified/min | Worst queue p95 ms | Peak RSS MiB |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2 | 673 | 6 | 8 | 9 | 353.94 | 360.05 | 101.10 | 33.13 |
| 4 | 684 | 6 | 6 | 0 | 363.85 | 364.01 | 27.29 | 33.13 |

All six injected failures per load remained in the denominator. The worker left no open reservations. Four slots reduced queue wait and no arrivals were rejected in that observed sample. The median worker CPU averaged 0.074 and 0.064 cores at two and four slots. Neither this observation nor RSS establishes device capacity for a real candidate. The scale recommendation remains to defer until equivalent independently accepted workloads and attributable costs can be compared.

The four-load schedule digest is `ccffce413f2b78f7691ad126065c289b62d62823fb522e35c0f32a7770fa9e47`. The longer schedule digest is `922b03e76726aa6ed53f1a5b0d34cefaa7c18d8174850c9344f2bd79ce91178c`. Report digests in order are `24fb62502d070f2ac723771d86cc2091fd06dbad81134e27192259bed2f57e37`, `79b5d137e31c343ced9f9adb4f53561763245d42c5410a32803f18fdeb8f954c`, and `b64836e5ead6d75ccb43d171a473e9d07040040e3860218a557112113f4255a0`.

## Deployment measurements to collect

The installed-runtime benchmark can be profiled with the public retrieval
development set. From `native/python/eval`, use the same installed runtime
interpreter that produced `process.json`. The evaluator retains grading data.

```bash
python -m dsi_eval.portfolio retrieval --seed session-13-public-regression -- \
  "$DSI_RUNTIME_PYTHON" -I -m cProfile -o retrieval.prof tests/portfolio/retrieval_worker.py
python -c 'import pstats; pstats.Stats("retrieval.prof").sort_stats("cumtime").print_stats(30)'
```

On the installed runtime identified by
`8c7dfdcb4a387b90fd2d6a3d3cb778f1b7c87de6284723e0409e53359acbb092`,
the profile covered 165 queries. It recorded 2.09 s cumulative in eligible
document selection and 0.66 s in cache-key construction within 5.47 s
cumulative in search. These are instrumented times and include work called
by the listed functions. The result digest was
`99b9dda92c0d2568c6f37ea3db5f920fefd19adc28828f1458df05c75b476a85`.
The independent rubric judged 66 of 75 answerable cases correct and 49 of 90
cases requiring some abstention correct. This reproduced Session 13's public
retrieval control. Profile eligibility, rights filtering and key construction
before considering a native ranking kernel. A reuse experiment needs an
immutable release and the same cutoff, purpose, audience, exclusion and
revocation state. Repeat the evidence and abstention checks after any change.

At 24 exact unit conversions per worker, batching the installed Rust example
raised wrapper throughput by 1.78×, 1.20×, 2.09× and 1.37× at 1, 2, 4 and 8
slots in a shared-host run. The two-slot p95 was 1.05× the per-process
baseline, so throughput alone does not establish a tail-latency improvement.
The independent output SHA-256 was
`7330dbc10cb1b36f0dfebd9982fd68fcf471f41ac84ffe36cd8203a9d8d5264b`.
Repeat with `tool_load --cases 24 --runs 3` and the locked binary. Batch
only work with compatible authorization and deadlines.

For approved models, compare the pinned runtime and each permitted
quantization at the same context sizes and arrival schedule. Measure cold
load time, RSS, usable VRAM, KV-cache growth, overflow, cancellation, energy
where available, and paired quality. In each arm reserve the measured resident
weights once and a per-slot allowance for KV and scratch at the registered
context ceiling. Choose the smallest slot count that meets the accepted
throughput and tail-latency requirements with memory headroom. There was no
usable GPU device, approved model, or energy and pricing evidence for this
Cloud run. The fixtures establish no model or hardware deployment capacity.

Attributable cost per accepted task is the measured infrastructure, energy,
storage, and reviewer cost of the entire measurement window divided by
independently accepted completions in that window. Count the cost of rejected,
failed, and cancelled attempts as well. If a valid billable host-hour rate is
available, multiply it by elapsed billable host-hours before dividing. For
metered CPU pricing, multiply by metered CPU-hours instead. Synthetic fixture
checks do not supply the acceptance denominator, so the rehearsal keeps
accepted-task cost unknown.
