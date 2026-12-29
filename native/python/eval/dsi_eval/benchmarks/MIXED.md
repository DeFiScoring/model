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
