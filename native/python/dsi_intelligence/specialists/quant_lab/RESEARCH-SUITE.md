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
