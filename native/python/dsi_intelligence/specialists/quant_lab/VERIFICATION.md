# Scoped quant-lab rehearsal

The change is stacked on PR #371 at `6385977d830769ea7cb83e663dbb48cf7b0c366f`. That head contains the frozen calendar, baseline registration and paired-loss comparison. Main at `f3f0f17357686b03d8c7d05cbed56c7d9168c20d` already contains the preregistered factor study and cumulative alarm sweep. The branch adds observation scope and outcome validity to those implementations. [PR #371](https://github.com/DeFiScoring/model/pull/371)

## Reproduction

From `native/python` with the locked dependencies:

```bash
uv run --locked pytest tests/specialists/quant_lab
uv run --locked python -m dsi_intelligence lab run failure-class --seed lab-1 --json
uv run --locked python -m dsi_intelligence lab factors --seed lab-1 --json
PYTHONPATH=. uv run --locked python tests/specialists/quant_lab/bench_observation_validity.py
PYTHONPATH=. uv run --locked python tests/specialists/quant_lab/bench_prediction_comparison.py
```

Four assertions reproduced the original failures on the PR #371 head. A pool observation at 10 on one network acquired a stress label from an observation at 90 on a second network. A three-day negative was assigned with one day of follow-up. The two decimal estimates yielded infinity and zero. The regression tests now check scoped source and outcome digests, exact date boundaries, reorganization and outage markers, competing exits, returning markets, late corrections, visibility, invalid inputs and conversion against exact rational values.

The current five experiment digests and one factor digest are pinned in `tests/specialists/quant_lab/scoped-result-lock.v3.json`. A replay with shuffled input and a different Python hash seed produced the same six digests on CPython 3.12.14 and 3.13.5. The v1 and v2 lock files remain with the historical results.

## Synthetic comparisons

Seed `lab-1`. Counts cover the full registered calendar before the outer split. The first three class tapes have complete cadence and retain their class counts. The wind-down run retains 810 eligible outcomes from 821 mature eligible decisions, including the five ending markets. Eleven outcomes lack follow-up after the exit. The old scenario run recorded 584 outcomes. The endpoint policy retains 557 and excludes 27 for missing readings in the tolerance window. The preregistered factor study uses 1,541 outcomes, down from 1,544. The planted factor's rank relation is 0.336, with a 95% block interval of [0.299, 0.369] and Holm-adjusted probability of 0.005.

| Family | Label counts after scoped eligibility | Outer pairs | Candidate / control error | Paired gain and 95% interval | Candidate / control alarm cost |
|---|---|---:|---:|---|---:|
| Liquidity stress | 497 normal, 87 stress | 472 | 0.2228 / 0.2597 | 0.0369 [−0.0179, 0.0916] | 214 / 360 |
| Provider anomaly | 541 normal, 43 anomaly | 472 | 0.1371 / 0.1270 | −0.0101 [−0.0657, 0.0456] | 132 / 155 |
| Failure class | 510 normal, 40 feed delay, 34 price gap | 472 | 0.1367 / 0.2249 | 0.0882 [0.0233, 0.1531] | 149 / 290 |
| Scenario forecast | 557 numeric endpoints | 448 | 0.4410 / 0.4365 | −0.0045 [−0.0376, 0.0286] | — |
| Wind-down | 635 normal, 175 stress | 639 | 0.3118 / 0.3646 | 0.0528 [0.0134, 0.0922] | 481 / 593 |

Classification uses logistic regression and the frozen prior-rate reference, with Brier loss. Numeric comparison uses ridge and persistence, with absolute error. A false alarm costs one research unit and a missed event costs five. The ridge interval covered 75% of eligible predictions at its 80% target. On the inner-fitted classifier, paired raw and temperature-scaled Brier scores were 0.1295 and 0.1254 for 248 failure-class decisions. Two folds lacked enough calibration cases for every class. Provider anomaly worsened from 0.1550 to 0.1560 after scaling. This rehearsal supports deferring real-data trials until admitted point-in-time sources, outcome completeness witnesses, signed approval and independent holdout evaluation are available.

In the 120-world shared-source null, row-group resampling excluded zero gain 77 times and the source-linked procedure excluded it five times. In the 120 planted-gain worlds, the source-linked interval covered the true effect 111 times. These simulations measure behavior under the registered synthetic sampling process.

## Bounded work

The benchmark holds 1,459 input rows and the same number of entities fixed while varying independent networks and horizon length. It measures seven elapsed runs, with additional allocation peaks traced separately. Timings are directional and depend on host load. It also checks unique and repeated alarm scores, and the long-input decimal rejection path. The sweep sorts once and visits each observation once. The existing exhaustive reference enumerates thresholds independently.

| Networks | Horizon | Scored / missing / pending | p50 / p95 | Traced peak |
|---:|---:|---|---:|---:|
| 1 | 3 days | 584 / 0 / 0 | 351 / 971 ms | 0.967 MiB |
| 2 | 3 days | 584 / 0 / 0 | 205 / 672 ms | 0.992 MiB |
| 8 | 3 days | 584 / 0 / 0 | 219 / 402 ms | 1.092 MiB |
| 8 | 14 days | 508 / 28 / 48 | 417 / 857 ms | 1.040 MiB |
| 8 | 42 days | 302 / 10 / 272 | 206 / 476 ms | 0.911 MiB |

Shuffled unique-score alarm sweeps measured 30 / 36 ms at 10,000 rows and 431 / 615 ms at 100,000 rows, with 0.661 and 7.523 MiB traced peaks. The matching 40-score runs measured 11 / 23 ms and 455 / 883 ms, with 0.659 and 7.505 MiB peaks. Ten thousand rejections of prebuilt 100,000-character decimal strings took 17 ms median and 35 ms p95 with a 0.096 MiB peak. The pairing benchmark's source-linked comparison took 7.5 ms p95 and 0.203 MiB at 472 decisions, and 146 ms p95 and 2.24 MiB at 4,720 decisions. Timing samples carry no machine-specific pass threshold.

## Scope of verification

The fixture and benchmark inputs are public synthetic data. Coverage policy is declared per target. The tests cover the registered daily any-event target and the numeric endpoint target with a fixed tolerance. General missing-data inference, real provider finality, permissions, qualification and commercial claims require separate evidence and review.
