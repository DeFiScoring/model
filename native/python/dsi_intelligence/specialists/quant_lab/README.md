# Quant lab (#217)

Small, repeatable experiments on made-up data. **Every number is an estimate for research. None is a score, advice or a probability of record.** A run on real data is refused, because nobody has approved one.

```bash
dsi-intelligence lab families
dsi-intelligence lab run failure-class [--seed S] [--json]
dsi-intelligence lab requirements
```

| Family | Question | Label |
|---|---|---|
| `liquidity-stress` | Does a stress state begin within three days? | two classes |
| `provider-anomaly` | Does a provider anomaly begin within three days? Rare | two classes |
| `failure-class` | Which kind of failure begins within three days? | three classes |
| `scenario-forecast` | Which value does a series have in three days? | number |

## Files

| File | Job |
|---|---|
| `features.py` | Reads `dsi.observation.v1` rows (#212) and builds point-in-time features and labels |
| `splits.py` | Walk-forward folds and the leak checks |
| `models.py` | Baselines and one small candidate, in plain Python |
| `metrics.py` | Error, calibration, cost at a threshold, intervals, drift |
| `synthetic.py` | The four made-up histories, with gaps, late reports, corrections and a change of regime |
| `experiment.py` | Runs one experiment and writes `dsi.lab-experiment.v1` with a model card |
| `tool.py` | Gives a finished experiment to the forecasting [specialist](../profiles/README.md) |

## Rules

- **A value counts only when it was known.** A row has `event_at` and `known_at`. A correction is a new row and counts from its own `known_at`. A value older than its limit is a gap, and a gap needs a reason.
- **A label counts only when its horizon is over and it was known.** Training uses the labels that were known when the test window starts.
- **Folds go forward in time.** An incident stays on one side, and so do examples with equal features and label.
- **A leak ends the run without a result.** The checks run again on the finished folds: late features or labels, shared groups or copies, and one feature that gives the label away. The limit for the last one (0.98) was chosen on this made-up data.
- **Equal budget.** All models get the same rows and features, and the report counts their steps. Thresholds and interval widths come from training rows only.
- **A candidate is compared with the best baseline on the same test rows.** The interval draws whole groups again. "Better" needs an interval above zero.
- **Abstention.** A model gives no class or interval for a case with too many gaps, and no class below a confidence of 0.5. The report counts these cases.
- The digest of a result covers the data, the split and all numbers, rounded to six decimals. The tests pin it on Python 3.12 and 3.13.

## What the candidates achieve on ten seeds

| Family | Candidate | Better than the best baseline | No difference shown | Worse |
|---|---|---|---|---|
| `liquidity-stress` | logistic | 6 | 4 | 0 |
| `provider-anomaly` | logistic | 1 | 9 | 0 |
| `failure-class` | logistic | 9 | 1 | 0 |
| `scenario-forecast` | ridge | 1 | 8 | 1 |

Seeds are `seed-0` to `seed-9`. For the forecast, "the last value stays" is as good as the candidate. The rare anomalies are too few for the logistic model. The data follows invented rules, so they say nothing about real markets.

## Libraries

The lab needs no new dependency. NumPy, SciPy, Polars, scikit-learn, XGBoost, LightGBM and PyTorch were considered and not added: about 600 examples with five features fit in two seconds without them. scikit-learn and NumPy would come first, as an optional group with exact versions, when approved data is large enough or a tree model is needed as a candidate. That is a separate pull request under #120. PyTorch, Hugging Face and fine-tuning wait for approved data, an authorization and a gain that these simple models do not reach (#221).

## Open

- No real data has been used. `lab requirements` names what a real run needs.
- The interval treats groups as independent. Groups of one entity still depend on each other, so it is too narrow.
- Baselines are chosen by their test result. That favours the baselines and makes a gain harder to show.
- The embargo is 0 because labels are already cut by the time they were known. `walk_forward()` accepts another one.
- Exact financial figures stay with the Rust tools. Floating-point numbers here serve statistics only.

Rollback: revert the merge commit. Nothing outside this folder uses it.
