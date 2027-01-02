# Quant lab (#217)

Small, repeatable experiments on made-up data. **Every number is an estimate for research. None is a score, advice or a probability of record.** A run on real data is refused, because nobody has approved one.

```bash
dsi-intelligence lab families
dsi-intelligence lab run failure-class [--seed S] [--json]
dsi-intelligence lab survivorship [--seed S]
dsi-intelligence lab factors [--seed S] [--json]
dsi-intelligence lab feature-table
dsi-intelligence lab requirements
```

| Family | Question | Label |
|---|---|---|
| `liquidity-stress` | Is a stress state observed within three days? | two classes |
| `provider-anomaly` | Is a provider anomaly observed within three days? Rare | two classes |
| `failure-class` | Which kind of failure is observed first within three days? | three classes |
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
| `experiment.py` | Runs one prediction experiment and writes `dsi.lab-experiment.v3` with a model card |
| `comparison.py` | Pairs outer losses by decision and measures uncertainty across related entity histories |
| `factors.py` | Freezes and runs a factor study: does one value put the entities in the order of a later outcome? |
| `tool.py` | Gives a finished experiment or study to the forecasting [specialist](../profiles/README.md) |

## Rules

- **A value counts only when it was known.** A row has `event_at` and `known_at`. A correction is a new row and counts from its own `known_at`. A value older than its limit is a gap, and a gap needs a reason.
- **Full scope identifies a subject.** The entity, network, protocol, deployment, version and market travel together. The network is required. Observation IDs must match their content. A correction must reference an earlier revision of the same scoped event. Explicit source groups still travel across scopes so the split can quarantine shared evidence.
- **A label counts after its horizon ends and its evidence is known.** The v2 feature manifest declares units, target mode, coverage cadence or endpoint tolerance, and maximum reporting delay. Each fold rebuilds training labels at the test start minus the embargo. Corrections can restate a result at a later cutoff, with a different digest.
- **Coverage depends on the target.** A classification label uses the first confirmed event in `(decision, horizon end]`. A negative requires a confirmed observation in every registered cadence interval. Consecutive readings and both horizon boundaries must also be no more than one cadence interval apart. The numeric target uses the latest confirmed value in the final tolerance window, including the horizon endpoint. Synthetic cadence is one day, numeric tolerance is 12 hours and reports must first arrive within 48 hours. A correction to a timely report is evaluated at its own availability time.
- **Failures stay visible.** Missing follow-up is censored. An outage, reorg, unconfirmed record, conflicting report or a report outside the permitted delay can leave the outcome unknown. A known exit cuts off the spell, including when a market later returns. A confirmed qualifying event before the exit can still be scored. The report counts outcomes and reasons by network and decision date for the observable cohort. The cohort section accounts for expected decisions and members missing entirely from the tape.
- **Removed and returning entities keep their recorded history.** A scoped cohort (`dsi.lab-cohort.v2`) records each eligibility spell and the disclosure dates of its beginning and end. A decision uses the spells visible on that date. A member with no observable rows requires a recorded explanation. Partial follow-up is counted separately. Scoped gaps require an explicit `known_at` disclosure time. A disclosed outage counts as unknown even when the market supplied zero rows. Without a cohort the result says `survivorship_unchecked` and the specialist receives it as `partial`.
- **Folds follow the declared calendar.** Freeze eligible training examples before attaching outer outcomes. Quarantine predictions sharing a declared source with training, including earlier contributors to a feature window or persistence baseline. Equal features alone leave both independent observations eligible. Refuse an outcome join if it changes the frozen inputs of the same decision.
- **A leak ends the run.** Checks look for late features or labels, duplicate decisions, shared lineage across the split and proxy features. The proxy limit is 0.98 on this synthetic data.
- **Equal budget.** Main comparisons use the same rows and features, and the report counts training steps. Thresholds and interval widths come from training rows only. A separate temperature-scaling comparison shares one early fit between both arms. It selects a fixed-grid temperature on a later, lineage-disjoint subset of the training fold and measures raw and scaled probabilities on the same outer decisions.
- **The reference is fixed by label kind.** The classification reference is `prior-rate`. The numeric reference is `last-observation`. Lowest outer loss is shown only in `outer_test_diagnostic`. Join candidate and reference losses by fold, scoped subject, observation time, horizon and stable example ID.
- **Abstention.** A model gives no class or interval for a case with too many gaps, and no class below a confidence of 0.5. The report counts both arms' abstentions on the paired observations. Loss still measures the underlying estimates on those rows.
- Each result digests the canonically ordered visible tape. The split digests the exact training examples and separately identifies the scored outcomes and their source rows. Prediction digests cover binary64 representations before metrics are rounded to six decimals.
- Values enter as exact decimal text. The standalone converter rejects nonfinite inputs, overflow, nonzero underflow and relative conversion error above `1e-15`. Model inputs use the narrower range `1e-100` through `1e100` in the registered units, plus true zero. Changes and means are derived in decimal before conversion, which preserves small residuals through cancellation. A change between two allowed extremes may reach `2e100`. The model range bounds intermediates for statistics that square values. Syntax, conversion and result validation failures refuse the run before publication.

## Market feature table

`lab feature-table` emits a versioned, deterministic research table over an invented market tape. The manifest registers available liquidity and its window change in USD, utilization and liquidation pressure as fractions, the largest counterparty exposure share as a fraction, and absolute oracle deviation in basis points. The demo supplies those quantities as explicit fixture inputs. Real financial quantities would first need an authoritative observed input or a verified Rust calculation with the stated units.

Each row names the exact network, protocol, deployment, version, market, entity and decision time. Binary64 estimates are written as round-trip text. Each cell has the IDs of its input observations or the observations that explain a gap, such as a stale reading. The report binds those IDs to immutable record digests, source digests and evidence times. True zero and missing values stay distinct. Two different numeric readings for the same contributing instant refuse the build. Corroboration at one instant supplies no elapsed time for a change.

The historical cohort supplies the denominator, including a declared market that reported no rows and earlier decisions of an inactive market. The report separates reference and current missingness by network and feature. Distribution distances are descriptive drift diagnostics. The reference period includes its declared end. The table contains only decisions and their evidence, with no follow-up outcomes.

`known_at` is the earliest time a source could be known, as established by the admitted data process. The builder checks event, knowledge and fetch chronology and admits a correction only at its knowledge time. This synthetic table is a retrospective knowability test. A real feature export still needs Session 04's verified release, publication and rights evidence and the independent cohort, with a registered input contract for each quantity.

## Historical version 1 results on ten seeds

| Family | Candidate | Better than the best baseline | No difference shown | Worse |
|---|---|---|---|---|
| `liquidity-stress` | logistic | 6 | 4 | 0 |
| `provider-anomaly` | logistic | 1 | 9 | 0 |
| `failure-class` | logistic | 9 | 1 | 0 |
| `scenario-forecast` | ridge | 1 | 8 | 1 |

Seeds are `seed-0` to `seed-9`. The historical comparison selected its baseline on those test rows and resampled within-entity groups as independent. The version 1 digests remain in `tests/specialists/quant_lab/result-lock.json`. The version 2 digests are in `tests/specialists/quant_lab/prediction-result-lock.v2.json`.

## What a cleaned history hides

`lab survivorship` runs `wind-down` twice: with all 13 entities, and after somebody removed the five that ended. The ended ones fail without a warning in the features.

| Historical v1, seed `lab-1` | Brier error of the candidate | On ended entities | On living ones |
|---|---|---|---|
| All entities | 0.313 | 0.564 (167 rows) | 0.225 (472 rows) |
| Survivors only, the mistake | 0.248 | not there | 0.248 (472 rows) |

On v2 with seed `lab-1`, candidate Brier error is 0.312524 with all 13 entities and 0.238645 after keeping only the eight survivors. The registered baseline also benefits from the cleaned cohort. Mean paired gain falls from 0.053697 to 0.043081. This fixture isolates how removing ended entities can improve absolute error and also change the reference comparison.

## Reading the version 3 model card

Each fold logs its cutoff, counts, exclusions and a digest over the full training inputs. Candidate records also digest their pre-outcome predictions, including decisions for which no label was available. A corrected outcome changes the outcome digest while an unchanged earlier prediction retains its digest. A probability-loss or absolute-error point estimate includes all observed paired decisions. Its research interval resamples whole synthetic entity histories. Entities that share source lineage form a single cluster. The reported bounds also include a cluster-robust Student t interval with degrees of freedom based on the effective cluster count. Dependence over time within each history is preserved, and comparisons condition on the fixed calendar and deterministic regime of the fixture. The interval does not estimate variability from shared random calendar shocks. Fewer than six effective clusters yields `insufficient_evidence` with no interval or superiority verdict. Effective cluster count is squared total observations divided by the sum of squared cluster sizes.

From `native/python`, reproduce the locked tests with `uv run --locked pytest tests/specialists/quant_lab`. Run the seeded comparison with `uv run --locked python tests/specialists/quant_lab/bench_prediction_comparison.py`. The simulation fixes 120 worlds for each of an independent null, a shared-source null and a shared-source planted gain. A proportion near 50% has about ±9 percentage points of Monte Carlo uncertainty at this size. The benchmark reports the pairing and resampling cost for 472 and 4,720 rows. Its timing samples and separately traced allocation peaks exclude model fitting and input construction.

In the shared-source null, resampling individual row groups excluded the true zero gain in 77 of 120 worlds. The v2 interval excluded it in 5. For the planted gain, the v2 interval contained the true effect in 111 of 120 worlds and showed a positive gain in 87. These counts apply to the seeded synthetic process.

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

The lab's synthetic fixtures have roughly 600 labelled examples and five features. It uses the Python standard library. Any new modelling dependency or optional package group requires a separate pull request under #120. Fine-tuning requires approved data and authorization (#221).

## Open

- No real data has been used. `lab requirements` names what a real run needs.
- The cohort finds an entity that is missing in the rows. When the rows and the list both leave it out, nothing here can see it, so the list needs another source.
- A scoped cohort must declare a market's distinct eligibility spell whenever the market returns. A later listing cannot prove the earlier spell's outcome.
- Nothing proves that nobody looked at the outcomes before a freeze. The digest shows only that nothing changed after it.
- The embargo defaults to zero. A synthetic experiment can declare `embargo_ms` before the run.
- Exact financial figures stay with the Rust tools. Floating-point numbers here serve statistics only.

Version 1 feature manifests and older experiment and factor-result receipts are historical. The current lab requires a new coverage and cohort registration and a replay from the original observations. Keep existing result locks with their source revision. To roll back, revert the scoped validity change and use its predecessor's receipts only with that revision. See the [synthetic verification record](VERIFICATION.md) for reproduction commands and measurements.
