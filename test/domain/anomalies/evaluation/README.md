# Frozen evaluation set

34 families, 5 seeds each, 170 synthetic tapes. Every name, price and hash is invented.

**Who wrote it.** A separate Claude agent, not the author of the classifier. It read `DEFINITIONS.md`, `observation.mjs`, and `world()` with the helpers above it in `synthetic.mjs`. It did not open or run the classifier, its settings, its tests or the development family table. One search also printed a few lines from further down `synthetic.mjs`: helper signatures and the onset and length ranges of the development scenarios. No development family or label was visible.

**This is not a blind test.** The tapes and labels are public in this repository. Anyone who tunes the classifier can read them. A result here shows behaviour on cases written by someone else, nothing more. If the classifier is changed after its results here are seen, say so with the result.

**Dates.** Written on 2026-12-24. Scenarios start between 2026-04-02 and 2026-06-28. Development uses January 2026. Each tape has 90 calibration ticks before the start and 90 ticks after it. One tick is one minute.

## Use

- `node test/domain/anomalies/evaluation/freeze.mjs` rebuilds the manifests of both sets and fails if a byte changed.
- `--write` writes the manifest of the second set only. Do this only for a deliberate new version, and give the reason in the pull request.

## How to read a label

- `from` and `to` are half open. `from` is the tick at which the evidence first exists in the world. Readings arrive a few seconds after their tick, so a verdict at exactly `from` cannot see them yet.
- A tick and subject without a label means `none`.
- A flapping fault is one episode. Healthy ticks inside it carry the same label.
- A lasting level change is labelled for 6 ticks at most, because the level then becomes the usual one.
- `corrected_at` is a tick number, not a time. `corrected` is the verdict that a recomputation should give.
- `accept` names a second category that is equally defensible.

## Families

| Family | Label | Why |
|---|---|---|
| `silent_provider` | `provider_incident` | One provider sends nothing |
| `thin_provider` | `provider_incident` | One provider is 20 to 55 percent complete and skips ticks, on one subject |
| `growing_block_lag` | `provider_incident` | One provider reads blocks that are 3 and later up to 14 ticks old |
| `late_index` | `provider_incident` | One provider's readings become known 4 to 9 minutes late |
| `stuck_value_fresh_stamp` | `provider_incident` | One value repeats to the last digit under fresh times while the market drifts away |
| `sporadic_missing_rows` | `provider_incident` | One provider reports `missing` on about 3 of 4 ticks |
| `repeated_rows` | `provider_incident` | One provider delivers each fact 2 to 4 times under new IDs |
| `schema_rescaled` | `provider_incident` | A new schema multiplies one provider's values by 1,000 under the same unit |
| `clock_ahead` | `provider_incident` | One provider dates its readings two hours into the future |
| `corrected_history` | `provider_incident`, corrected to `none` | One provider is wrong alone and restates every wrong value later |
| `outage_then_backfill` | `provider_incident` | One provider is absent and sends everything later. A backfill does not undo the fault |
| `two_providers_fail` | `provider_incident` | One provider is silent and another is wrong. Two independent sources still agree |
| `jump_inside_outage` | `provider_incident` | A real move happens during an outage. The provider fault has precedence |
| `three_mirrors_jump` | `shared_upstream_failure` | Three providers on one upstream jump. Two independent sources do not |
| `claimed_new_upstream` | `shared_upstream_failure` | A mirror claims a new upstream as its pair jumps. Lineage comes from calibration |
| `market_drop` | `legitimate_change` | Three independent sources fall together by 3.5 to 8 percent |
| `staggered_jump` | `provider_incident` for 3 ticks, then `legitimate_change` for 3 | See below |
| `flash_crash` | `legitimate_change` | All sources fall 6 percent and are back after 3 ticks. The return is also a change |
| `volatility_regime` | `legitimate_change` | All sources swing far beyond the calibration spread on every tick, so the whole regime is labelled |
| `reorg_two_reports` | `chain_incident` | Two node sources report the same reorganization, and it orphans blocks that were read |
| `reorg_between_readings` | `chain_incident` | Hash-linked headers show a two-block reorganization. No reading used those blocks. See below |
| `reorg_one_report` | `insufficient_evidence` | One source reports a reorganization without linked headers. Confirmation is absent |
| `finality_stall` | `chain_incident` | Both node sources repeat one finalized block while heads advance. The label starts when the next one was due |
| `other_network_halts` | `chain_incident` on the second network only | Both nodes of `net.second` stop. The first network must stay `none` |
| `model_restated` | `model_revision` | The value moves with a new model, and the same past times are restated under it |
| `every_feed_dark` | `insufficient_evidence` | No provider reports while the chain advances. Nothing is left to compare |
| `three_way_split` | `unknown` | Three independent sources give three different values |
| `unknown_lineage_votes` | `unknown` | One known source and two with an unknown upstream jump. One known source does not. See below |
| `protocol_identity_lost` | `insufficient_evidence` | Every reading of one subject loses its protocol |
| `quiet_no_activity` | none | All providers affirm `no_activity` on many ticks |
| `quiet_format_change` | none | A schema name changes and decimals are cut, with an effect far below the threshold |
| `quiet_rough_noise` | none | Rough noise on one subject and occasional spikes on the other, both also present in calibration |
| `quiet_slow_and_small` | none | A slow drift, a step of 900 ppm and a provider offset of 1,100 ppm |
| `quiet_one_node_silent` | none | One node source stops. The other one and all feeds are healthy |

## Where two categories are accepted

- `staggered_jump`, first 3 ticks: `provider_incident` or `legitimate_change`. First one provider is alone ahead of two that agree, then another is alone behind two that agree. That is the literal provider rule. The move is also real, and from the second tick two sources agree on it.
- `reorg_between_readings`: `chain_incident` or `none`. The network did reorganize, but nothing about the subject needs an explanation.
- `unknown_lineage_votes`: `unknown` or `insufficient_evidence`. Two known sources conflict, and the independent source that would settle it is absent.

## Judgement calls

- The definitions do not say how long a reorganization stays the verdict. These labels use 3 ticks.
- In `every_feed_dark`, "one provider is absent" is true of each provider. The label is an abstention because the tape cannot show whether the feeds or our own collection failed.

# Second set: confirmation

27 families, 4 seeds each, 108 tapes, in `confirmation.mjs` and `confirmation.v1.json`. Scenarios start between 2026-07-02 and 2026-09-29. Written on 2026-12-24.

**Why it exists.** The author of the classifier has seen the results on the first set, so that set no longer counts as independent. The same separate agent wrote this one, under the same reading limits. It did not see the classifier, its tests or any result. It is public too, so it is not a blind test, and it loses its independence once its results have been used to change the classifier.

**Which definitions.** These labels follow the version of `DEFINITIONS.md` that answers the questions raised by the first set. That version was written after the first results were seen. The first set keeps its original labels, and some of them no longer match: `every_feed_dark` is now `unknown`, `reorg_between_readings` and `reorg_one_report` are now `none`, and `reorg_two_reports` now holds for 10 ticks.

| Family | Label | Why |
|---|---|---|
| `correction_corrected` | `provider_incident`, corrected to `none` | One provider is wrong. Its first correction is wrong too, the second is right. `corrected_at` is the second |
| `negative_levels` | `provider_incident` on one subject, `legitimate_change` on the other | All values are negative. One provider loses the sign. On the other subject all sources move together |
| `slow_provider_stops` | `provider_incident` | A provider that reports every third tick stops. The label starts at its first missed update |
| `silent_among_idle` | `provider_incident` | Three providers affirm `no_activity`, one says nothing. Silence is not low activity |
| `whole_number_rounding` | `provider_incident` | One provider rounds to whole numbers at a level of 90 to 400, so one step is at least 2,500 ppm |
| `migrated_pair_unconfirmed` | `provider_incident` | Two providers move to an unknown schema and to a new value. They cannot confirm each other, and the third source does not |
| `creeping_mirrors` | `shared_upstream_failure` | Two mirrors drift away slowly. The label starts when the offset reaches 1,500 ppm |
| `one_upstream_two_networks` | `shared_upstream_failure` on the first network, `provider_incident` on the second | One upstream fails. It has two providers on the first network and one on the second |
| `back_to_back` | `provider_incident`, `shared_upstream_failure`, `legitimate_change` | Three incidents follow each other without a gap |
| `halt_during_wrong_value` | `provider_incident`, `chain_incident`, `provider_incident` | The network halts while one provider is wrong. The chain has precedence during the halt |
| `reorg_touches_one_subject` | `chain_incident` on one subject for 10 ticks | Linked headers remove one block. Only `market.two` used it, because it is read 48 seconds later in each tick |
| `lone_new_model` | `model_revision` to the end | One provider has a new model that never gets a calibration |
| `new_model_then_other_fault` | `model_revision`, `provider_incident`, `model_revision` | A second provider is wrong for a while. The provider fault has precedence |
| `late_movers` | `legitimate_change`, with `provider_incident` for 3 ticks on one subject | One provider follows a move 1 tick late on one subject and 4 ticks late on the other |
| `slow_market_jump` | `legitimate_change` for 12 ticks | Every source reports every second tick, so 6 readings take 12 ticks |
| `reorg_rumour_on_used_blocks` | `insufficient_evidence` for 10 ticks | One unlinked report removes blocks that were read |
| `one_lineage` | `insufficient_evidence` on the moving subject only | Three mirrors of one upstream report a jump on one subject. The other subject is calm and stays `none` |
| `short_calibration` | `insufficient_evidence` on the whole tape | 34 calibration ticks leave 22 samples. A threshold needs 30 |
| `dark_without_chain` | `insufficient_evidence` on the second network, `legitimate_change` on the first | The second network has no chain source and all its feeds go silent |
| `dark_while_chain_moves` | `unknown` | All providers of one subject fail while the chain advances |
| `one_against_one` | `unknown` | Two independent sources disagree, and there is no third |
| `quiet_slow_provider` | none | One provider reports every fourth tick, also in calibration |
| `quiet_near_zero` | none | A level crosses zero all the time, also in calibration |
| `quiet_confirmed_migration` | none | Two of four providers change schema and rounding. Two others confirm the value |
| `quiet_one_node_stops_finalizing` | none | One of three node sources stops finalizing |
| `quiet_idle_market` | none | All providers affirm `no_activity` on about a third of the ticks, also in calibration |
| `quiet_reorg_above_readings` | none | Both nodes report a reorganization. All readings used older blocks |

No label of this set accepts a second category.

Judgement calls:

- `late_movers`: the provider label starts at the second reading that disagrees, because one reading apart is not reported. The move is labelled for 6 ticks from its start, and the provider fault has precedence inside that time.
- `slow_market_jump`: the definitions count readings and say "about 6 ticks". This label counts readings.
- `creeping_mirrors`: a verdict may come later than the label starts, because the calibrated threshold can be above 1,500 ppm.
- `short_calibration`: calm ticks are labelled too, because without a threshold nothing shows that they are usual.
