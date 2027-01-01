# Scoped quant-lab rehearsal

PR #431 builds on PR #371, which freezes the walk-forward calendar, baseline registration and paired-loss comparison. Main at `f3f0f17357686b03d8c7d05cbed56c7d9168c20d` already contains the preregistered factor study and cumulative alarm sweep. The branch extends observation scope and outcome validity through those implementations. [PR #371](https://github.com/DeFiScoring/model/pull/371) · [PR #431](https://github.com/DeFiScoring/model/pull/431)

## Reproduction

Run from `native/python` with the locked dependencies.

```bash
uv run --offline --locked pytest tests/specialists/quant_lab
uv run --offline --locked python -m dsi_intelligence lab run failure-class --seed lab-1 --json
uv run --offline --locked python -m dsi_intelligence lab factors --seed lab-1 --json
PYTHONPATH=. uv run --offline --locked python tests/specialists/quant_lab/bench_observation_validity.py
PYTHONPATH=. uv run --offline --locked python tests/specialists/quant_lab/bench_observation_validity.py --scale
PYTHONPATH=. uv run --offline --locked python tests/specialists/quant_lab/bench_prediction_comparison.py
```

The original PR #371 head `1e00e9d3e29a6521e5522ad84622fce519019c69` reproduced all three priority bugs. A pool observation at 10 on one network acquired a stress label from a pool at 90 on a second network. A three-day negative was assigned after one day of follow-up. Converting `1e400` and `1e-400` returned positive infinity and zero. The scoped tests check exact feature and outcome sources, cadence and endpoint boundaries, competing exits, late corrections and conversion against exact rational values.

The published #431 head `215ea371fd66f5ebadc5d300947a913bd22299fe` still allowed an observational gap of 46 hours with one reading in every daily slot. It also missed a shared source from earlier in a feature window, accepted substituted inputs for a matched outcome, and rounded nonzero residual changes and means to zero. A scoped cohort could infer an outage disclosure date or omit a fully absent market from the outage counts. The additional regressions reproduce all seven failures. The new rules require explicit disclosure, quarantine contributing source lineage, verify the frozen inputs when attaching a label, and compute window arithmetic in decimal before converting.

The five experiment digests and one factor digest are pinned in `tests/specialists/quant_lab/scoped-result-lock.v3.json`. Shuffling rows and dates and changing the Python hash seed produced the same digests on CPython 3.12.14 and 3.13.5. The factor digest matches the previous #431 result. Five prediction digests changed due to exact window arithmetic and the added source-overlap exclusions. The v1 and v2 locks preserve historical results.

## Synthetic comparisons

Seed `lab-1`. Label counts cover the full registered calendar before the outer split. The first three tapes maintain their class counts. Wind-down retains 810 of 821 mature eligible outcomes. The scenario run retains 557 endpoints and censors 27 outside the registered tolerance. The factor study retains 1,541 outcomes and estimates a planted rank relation of 0.336, with a 95% block interval of [0.299, 0.369] and Holm-adjusted probability of 0.005.

| Family | Label counts | Outer pairs | Candidate / control error | Paired gain and 95% interval |
|---|---|---:|---|---|
| Liquidity stress | 497 normal, 87 stress | 460 | 0.2206 / 0.2621 | 0.0416 [−0.0160, 0.0991] |
| Provider anomaly | 541 normal, 43 anomaly | 467 | 0.1384 / 0.1282 | −0.0103 [−0.0685, 0.0479] |
| Failure class | 510 normal, 40 feed delay, 34 price gap | 467 | 0.1381 / 0.2270 | 0.0889 [0.0210, 0.1568] |
| Scenario forecast | 557 numeric endpoints | 448 | 0.4410 / 0.4365 | −0.0045 [−0.0376, 0.0286] |
| Wind-down | 635 normal, 175 stress | 611 | 0.3157 / 0.3661 | 0.0504 [0.0137, 0.0870] |

Classification uses logistic regression and the frozen prior-rate reference, with Brier loss. Numeric comparison uses ridge and persistence, with absolute error. The ridge interval covered 75% of eligible predictions at its 80% target. On the inner-fitted classifier, paired raw and temperature-scaled Brier scores were 0.1320 and 0.1274 for 243 failure-class decisions. Two folds lacked enough calibration cases for every class. Provider anomaly remained inconclusive against the registered reference.

In the 120-world shared-source null, row-group resampling excluded zero gain 77 times and the source-linked procedure excluded it five times. In the 120 planted-gain worlds, the source-linked interval covered the true effect 111 times. These simulations measure behavior under the registered synthetic sampling process.

## Performance and limits

The fixed-size benchmark holds 1,459 input rows constant and varies the network count and horizon. The scale benchmark repeats full histories across networks, preserving entity names and correction links. It times the complete observation-to-outcome builder and reports traced Python allocations separately. The alarm benchmark includes unique and repeated scores through 100,000 observations. The sweep sorts once and visits each observation once. An independent exhaustive oracle checks exact threshold selection and ties.

| Input rows | Networks | Scored decisions | Median / p95 | Traced peak |
|---:|---:|---:|---:|---:|
| 1,459 | 1 | 584 | 0.247 / 0.394 s | 0.954 MiB |
| 11,672 | 8 | 4,672 | 4.851 / 9.349 s | 9.264 MiB |
| 93,376 | 64 | 37,376 | 27.458 / 37.571 s | 73.607 MiB |

Five timed runs per size on a shared four-CPU environment with other checks active. These timings describe the prototype builder workload, including observation verification, feature calculation and outcome joining. They exclude input generation, model fitting and the separate allocation trace.

Cadence is a synthetic coverage witness for the declared sampling policy. A real study needs admitted sources with independently verified scope, coverage, finality and reporting delays. The synthetic performance and uncertainty measurements confer no qualification or production permission. Real-data trials remain blocked on signed permission and independent evaluation. Roll back by reverting #431 after preserving the exact result receipts with their generating revision. Older feature manifests and receipts require their historical reader or replay under the current coverage registration.
