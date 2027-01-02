# Synthetic model versus control study

The suite runs the existing quant lab on liquidity stress, provider anomaly,
failure classification, scenario forecasting and wind-down fixtures. It uses
the existing logistic classifier and ridge forecaster. The primary control
predicts from the last observable state or value. Classification also
compares with the training-only single-threshold rule and prior rate.
Forecasting includes the training mean as a secondary control. These are
deterministic research comparisons using synthetic inputs. An authoritative
financial calculation or product score remains the responsibility of the
Rust tools and the product's separate decision process.

Two seeds, the candidate configurations, the primary loss, alarm costs,
group-assignment rule and positive-gain criterion are frozen before running.
The four walk-forward folds apply a one-horizon embargo. The target is paired
to the exact scoped decision, fold, horizon and observation identity. Alarm
thresholds use the existing exact cumulative sweep on training rows. The
outer report includes Brier loss or absolute error, precision-recall and
calibration for classifiers, alarm counts, forecast interval coverage, and
abstentions and outcome coverage separately.

The temporal pass allows earlier observations of the same group. The
unseen-group pass holds out the first quarter of declared groups ranked by a
digest of the family, seed and group, with a minimum of one group. Every fit,
including inner calibration, excludes these groups. A protocol name spans
its chains and deployments. The existing fixtures without a protocol name
use the declared synthetic entity as a proxy for a protocol. The matching
intervals cluster whole protocols and join clusters with shared lineage.
Small held-out groups can yield point estimates with insufficient evidence
for an interval. Regime slices use the decision date relative to the fixture's
registered change point.

The suite reports a consistent positive synthetic temporal result only when
the lower paired bound is above zero in both seeds for the persistence control
and, in classification, the single-threshold control. No secondary-control,
regime or unseen-group result selects a candidate or overrides the criterion.
Intervals condition on the invented calendar and these fixture rules. The
fixtures plant some leading signals, and neither those signals nor their
absence establishes what will happen in a real protocol.

## Reproduce

From native/python with the repository's pinned environment:

~~~sh
python -m dsi_intelligence.specialists.quant_lab.research_suite freeze > /tmp/lab-plan.json
python -m dsi_intelligence.specialists.quant_lab.research_suite run /tmp/lab-plan.json \
  --digest "$(jq -er .digest /tmp/lab-plan.json)" > /tmp/lab-study.json
python -m pytest -q tests/specialists/quant_lab
~~~

For independent verification, obtain the expected digest from the registered
record before running. The convenience command above reads it from the frozen
local file. The runner compares that digest and the complete registration
against its installed source bytes before it constructs data. The report
binds each synthetic tape and manifest, both evaluations, paired observation
digests, training memberships, prediction digests and the registered plan.

The threshold oracle tests exercise duplicates, permutations, boundary
probabilities, asymmetric costs and exact ties. The existing
bench_observation_validity.py and bench_prediction_comparison.py scripts
measure threshold and paired-loss behavior separately from fitting.

## Real-data boundary

A real comparison needs explicit training approval for a particular admitted
release, source rights and publication-time and observation-time evidence. It
also needs independently defined protocol groups, an inclusive historical
cohort, noncensored target coverage, verified Rust calculation inputs, frozen
costs and a separate independent holdout. New model libraries or more complex
candidates need their own review and a justified comparison. These few
synthetic histories support a reproducible small statistical experiment.
They do not supply a reason to run a boosted or neural model.

## Registered results

The committed research-plan.v1.json has digest
c99666f06145a3a185e2b7ea9686348bc67b4b5472afca5875502641ebe9417f.
The report digest is 8106bfce5291466bda06aeb88b0445ee3f5e0cb4d4abdecca143c4130427b9df.
The report JSON bytes have SHA-256
232bb0584a8a127b5546524ca282071e4ec005bc39333ea96d0d9ea3007228df.

Positive gain means lower loss than persistence. Classification uses Brier
loss and forecasting uses mean absolute error. The unseen-group point estimates
have no interval because only two or three synthetic groups were held out.

| Family | Seed | Temporal pairs | Temporal gain vs persistence, 95% interval | Unseen-group gain |
|---|---|---:|---|---:|
| Liquidity stress | portfolio-1 | — | Proxy-feature audit refused | −0.02045 |
| Liquidity stress | portfolio-2 | 469 | 0.01168 [−0.07047, 0.09382] | 0.01116 |
| Failure classification | portfolio-1 | 469 | 0.14335 [0.11038, 0.17632] | 0.11734 |
| Failure classification | portfolio-2 | 467 | 0.06442 [0.01512, 0.11372] | 0.05365 |
| Provider anomaly | portfolio-1 | 470 | 0.02301 [−0.03964, 0.08566] | 0.06144 |
| Provider anomaly | portfolio-2 | 469 | 0.01980 [−0.01737, 0.05696] | 0.01209 |
| Scenario forecasting | portfolio-1 | 457 | −0.03682 [−0.07210, −0.00154] | −0.03304 |
| Scenario forecasting | portfolio-2 | 450 | −0.00040 [−0.01887, 0.01806] | −0.00075 |
| Wind-down | portfolio-1 | 634 | 0.02293 [−0.05498, 0.10083] | Proxy-feature audit refused |
| Wind-down | portfolio-2 | 636 | −0.02295 [−0.07238, 0.02648] | 0.01743 |

Neither refused run bypassed the existing feature-gives-the-label-away audit.
Failure classification beat persistence in both temporal seeds. Its first
seed was inconclusive against the single-threshold rule, with gain 0.07633 and
interval [−0.01227, 0.16492]. The second seed's gain against persistence fell
from 0.09483 before the simulated regime change to −0.00960 after it. For
provider anomalies in the first seed, the temporal candidate raised 93 false
alarms, missed 17 events, and achieved average precision 0.3782. Forecast pairs
covered about 95%–97% of planned temporal decisions, with ridge interval
coverage available for about 76%–77% of scored decisions. None of the five
families met the preregistered positive-gain criterion.

| Family | Tape and configuration digest for portfolio-1 | For portfolio-2 |
|---|---|---|
| Liquidity stress | bff5a734b2c7e6b18428b07492e62d361c5e6d44480b47595bdabdfad6eb860b | c1fc1d63352704d61cd8fef0addebb8b37f7dde4fb3b579944150cdc9c3fb713 |
| Failure classification | 8657dc28dcb93c2ba68a2c459b840db66177064ff7d9f08f0af75f6a60981bc6 | e018f3f0da646440012b4c04cb7d6bf5c949eb733155a2a42c0721d78787db9e |
| Provider anomaly | ab4ab271a829ca50c773c57a6306c3a5d18c713fa3ebbd468a047b04acc16041 | 8d1471e13e228eccf9eab6177b7502ee7bdfe8755e72baf5e3228cb7f2d54b86 |
| Scenario forecasting | 8b633e4989ff0577a111e76c7d144dc29796546f72fe2f1162efa72e612dd8f2 | 729aaf0cc8130d4666e7a6d200ca718c995e3247c905f969afb62bde0b21f86c |
| Wind-down | e3d1a9eeeecd6e998e05c1134ceaf1d5538e2add3071cf00be2feb370c6befde | 3eac12a7ef44ed878816ebf78cea7ff4a48897979e73d0a931c63d91aab2cd65 |

## Threshold and pairing measurements

The exact threshold sweep and brute-force parity tests keep equal scores
together, include the no-alarm sentinel and choose the highest threshold at
equal cost. The study uses the existing sweep unchanged.

| Public synthetic workload | p95 on shared runner | Peak traced allocation |
|---|---:|---:|
| 10,000 distinct thresholds | 236 ms | 0.66 MiB |
| 100,000 distinct thresholds | 1,603 ms | 7.52 MiB |
| 100,000 scores over 40 bins | 648 ms | 7.51 MiB |
| Paired comparison, 472 rows | 33 ms | 0.20 MiB |
| Paired comparison, 4,720 rows | 502 ms | 2.24 MiB |

Reproduce from native/python by calling sweep(n, bins) from
tests.specialists.quant_lab.bench_observation_validity for the first three
rows and performance(n) from tests.specialists.quant_lab.bench_prediction_comparison
with eight and 80 entities for the last two. The measurements exclude training
and do not imply a financial operating budget.
