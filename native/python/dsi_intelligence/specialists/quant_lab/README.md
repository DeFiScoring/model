# Quant lab (#217)

Small, repeatable experiments on made-up data. **Every number is an estimate for research. None is a score, advice or a probability of record.** A run on real data is refused, because nobody has approved one.

```bash
dsi-intelligence lab families
dsi-intelligence lab run failure-class [--seed S] [--json]
dsi-intelligence lab survivorship [--seed S]
dsi-intelligence lab factors [--seed S] [--json]
dsi-intelligence lab requirements
```

| Family | Question | Label |
|---|---|---|
| `liquidity-stress` | Does a stress state begin within three days? | two classes |
| `provider-anomaly` | Does a provider anomaly begin within three days? Rare | two classes |
| `failure-class` | Which kind of failure begins within three days? | three classes |
| `scenario-forecast` | Which value does a series have in three days? | number |
| `wind-down` | As the first one, with five entities that end and one that is listed late | two classes |

## Files

| File | Job |
|---|---|
| `features.py` | Reads `dsi.observation.v1` rows (#212) and builds point-in-time features and labels |
| `cohort.py` | Which entities have to have rows at each date, and why some have none |
| `splits.py` | Walk-forward folds and the leak checks |
| `models.py` | Baselines and one small candidate, in plain Python |
| `metrics.py` | Error, calibration, cost at a threshold, intervals, drift |
| `synthetic.py` | The five made-up histories, with gaps, late reports, corrections and a change of regime |
| `experiment.py` | Runs one experiment and writes `dsi.lab-experiment.v1` with a model card |
| `factors.py` | Freezes and runs a factor study: does one value put the entities in the order of a later outcome? |
| `tool.py` | Gives a finished experiment or study to the forecasting [specialist](../profiles/README.md) |

## Rules

- **A value counts only when it was known.** A row has `event_at` and `known_at`. A correction is a new row and counts from its own `known_at`. A value older than its limit is a gap, and a gap needs a reason.
- **A label counts only when its horizon is over and it was known.** Training uses the labels that were known when the test window starts.
- **Failed entities stay in.** A cohort (`dsi.lab-cohort.v1`) lists each entity with its start, its end and when each was known. A date asks for the entities that a reader counted in then. A missing one ends the run, unless the cohort records the reason. Without a cohort the result says `survivorship_unchecked`, and a specialist gets it as `partial`.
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

## What a cleaned history hides

`lab survivorship` runs `wind-down` twice: with all 13 entities, and after somebody removed the five that ended. The ended ones fail without a warning in the features.

| Seed `lab-1` | Brier error of the candidate | On ended entities | On living ones |
|---|---|---|---|
| All entities | 0.313 | 0.564 (167 rows) | 0.225 (472 rows) |
| Survivors only, the mistake | 0.248 | not there | 0.248 (472 rows) |

The cleaned run has the lower error on all nine of `seed-0` to `seed-9` that give a result, and a larger gain over the best baseline on eight. It says "better than the best baseline" on three of them, the whole history on none. `seed-6` gives no result, because its cleaned history trips the check for a feature that gives the label away. The history was made to show this mistake, so the size of the effect says nothing about real data.

## Factor study

`lab factors` asks for four values whether they put 40 made-up entities in the order of a later outcome. One really does, one follows it, and two are noise.

- **Frozen first.** `freeze()` takes the factors with the sign that is expected, the dates, the cohort and every factor that was tried and dropped. It gets no rows. The run needs the digest that was written down then, and refuses other data and any factor outside the study. A feature that is neither tested nor listed as dropped is refused too.
- **The test swaps histories.** Each entity gets the whole factor history of another one, 999 times. Values that move slowly agree with a slow outcome on all dates or on none, so many dates are no many proofs.
- **Every try counts.** The chances are corrected with Holm for all factors that were tried, also the dropped ones. A finding also needs an interval without zero. The interval draws blocks of dates that are at least as long as the horizon.
- **What comes with it:** the last outcome as a comparison, what is left beyond it, how much the other factors explain, each regime, and the number of entities at which the finding is lost.

| Noise only, 6,000 made-up worlds with three factors | Worlds with a false finding |
|---|---|
| All entities stay | 4.3% |
| A third may end early | 5.7% |
| For comparison: the value that never moves, judged by its dates alone | 74% to 79% |

The tests repeat this on 200 worlds of each kind. The stated rate is 5%, so entities that end early push it a little above. On `seed-0` to `seed-9` the study finds the planted factor in nine histories and calls none of the 20 noise factors a finding. It is a rank relation in made-up data and no return.

## Libraries

The lab needs no new dependency. NumPy, SciPy, Polars, scikit-learn, XGBoost, LightGBM and PyTorch were considered and not added: about 600 examples with five features fit in two seconds without them. scikit-learn and NumPy would come first, as an optional group with exact versions, when approved data is large enough or a tree model is needed as a candidate. That is a separate pull request under #120. PyTorch, Hugging Face and fine-tuning wait for approved data, an authorization and a gain that these simple models do not reach (#221).

## Open

- No real data has been used. `lab requirements` names what a real run needs.
- The interval treats groups as independent. Groups of one entity still depend on each other, so it is too narrow.
- The cohort finds an entity that is missing in the rows. When the rows and the list both leave it out, nothing here can see it, so the list needs another source.
- A label of an entity that ends within the horizon comes from fewer days. The report counts these as `label_cut_short_by_an_end`.
- Nothing proves that nobody looked at the outcomes before a freeze. The digest shows only that nothing changed after it.
- Baselines are chosen by their test result. That favours the baselines and makes a gain harder to show.
- The embargo is 0 because labels are already cut by the time they were known. `walk_forward()` accepts another one.
- Exact financial figures stay with the Rust tools. Floating-point numbers here serve statistics only.

Rollback: revert the merge commit. Nothing outside this folder uses it.
