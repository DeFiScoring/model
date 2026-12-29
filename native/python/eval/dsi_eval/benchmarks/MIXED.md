# Mixed specialist load rehearsal

From `native/python/eval`, identify the installed runtime and the pinned
benchmark worker as described in the benchmark README. Example plan:

```json
{"synthetic":true,"seed":299,"loads":[1,2,4,8],"repeats":3,"memory_budget_bytes":805306368}
```

```sh
python -m dsi_eval.benchmarks mixed mixed.json --process process.json
```

The seeded schedule fixes a plateau, a burst from a noisy submitter and a
recovery window. It mixes installed lexical retrieval, a deterministic exact
arithmetic stand-in, scripted generation, and a scripted reviewer using the
native claim-checking path. The windows are short so this can run as a
reproducible smoke workload. The schedule and SHA-256 are in the report.

At each feasible load, three fresh processes and three prewarmed processes run
the same arrival stream. A bounded queue and per-case deadline keep failed,
cancelled and rejected requests in the accounting. The worker waits for the
gateway to settle and checks for open reservations. The installed workers
record process RSS high-water marks and latency distributions with sample counts.
This provider has no distinct first-token measurement or GPU observations. Both
fields retain missing coverage.

Fixture-verified completions per minute describe this script and its hardware.
They provide no independently accepted task count, unit cost or approved
operating range. A live sweep needs approved candidates, a longer sustained
plateau, real evaluation decisions and trustworthy device counters. Rollback
removes the optional replay command and leaves dispatcher settings in place.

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
