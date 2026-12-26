# Frozen evaluation set

34 families, 5 seeds each, 170 synthetic tapes. Every name, price and hash is invented.

**Who wrote it.** A separate Claude agent, not the author of the classifier. It read `DEFINITIONS.md`, `observation.mjs`, and `world()` with the helpers above it in `synthetic.mjs`. It did not open or run the classifier, its settings, its tests or the development family table. One search also printed a few lines from further down `synthetic.mjs`: helper signatures and the onset and length ranges of the development scenarios. No development family or label was visible.

**This is not a blind test.** The tapes and labels are public in this repository. Anyone who tunes the classifier can read them. A result here shows behaviour on cases written by someone else, nothing more. If the classifier is changed after its results here are seen, say so with the result.

**Dates.** Written on 2026-12-24. Scenarios start between 2026-04-02 and 2026-06-28. Development uses January 2026. Each tape has 90 calibration ticks before the start and 90 ticks after it. One tick is one minute.

## Use

- `node test/domain/anomalies/evaluation/freeze.mjs` rebuilds the manifests of all sets and fails if a byte changed.
- `--write` writes the manifest of the fourth set only. Do this only for a deliberate new version, and give the reason in the pull request.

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

# Third set

30 families, 4 seeds each, 120 tapes, in `third.mjs` and `third.v1.json`. Scenarios start between 2026-10-02 and 2026-12-20, and no two tapes share a time. Each tape has 110 ticks after its start. Written on 2026-12-24.

**Why it exists.** The results on the first two sets have been seen and used. They no longer say anything independent about the classifier. This set was written after that, to give one more reading on cases that the author of the classifier did not choose.

**Who wrote it.** A separate Claude agent, not the author of the classifier. It read `DEFINITIONS.md`, `observation.mjs`, `world()` with the helpers around it in `synthetic.mjs`, the first two sets, this file and `freeze.mjs`. It did not open or run the classifier, its settings, its tests or any result, and it did not read the Git history. It did see that `DEFINITIONS.md` has a section written after the second set was scored, so it knows which rules changed.

**This is not a blind test.** The tapes and labels are public in this repository. The set loses its independence once its results have been used to change the classifier.

**Which definitions.** The labels follow `DEFINITIONS.md` with the section "Added after the second set was scored". Three families test that section: `error_equal_to_new_model`, `error_near_zero` and `quiet_slow_blocks`.

**Without the incident.** `thirdScenario({ family, seed, incident: false })` builds the same tape without its incident and without labels. Use it to see what an incident changes. A quiet family has no incident, so both tapes are the same.

| Family | Label | Why |
|---|---|---|
| `long_absence_two_returns` | `provider_incident` | One provider is away for 34 to 40 ticks while the market moves. On one subject it returns healthy and the label ends. On the other it first serves its old value for 6 to 12 ticks |
| `small_error_among_five` | `provider_incident` | One of five independent sources is wrong by 3,500 to 5,500 ppm |
| `zero_instead_of_error` | `provider_incident` | One provider reports an affirmed zero on about 7 of 10 ticks. Three others report the usual level |
| `one_lagging_replica` | `provider_incident` | Every second reading of one provider is 7 to 11 ticks old |
| `two_answers_for_one_time` | `provider_incident` | One provider gives two values for the same time. One of them is right |
| `five_minute_rough_feeds` | `provider_incident` | All sources report every fifth tick with noise of up to 1,800 ppm. One is wrong by 4.5 to 7 percent |
| `late_correction_shows_move` | `provider_incident`, corrected to `legitimate_change` for 6 ticks, then to `none` | One provider is wrong during a real move. Its corrections arrive 20 to 30 ticks after the last wrong value |
| `failure_spreads_and_shrinks` | `provider_incident`, `shared_upstream_failure`, `provider_incident` | One of three mirrors fails, then all three, then another one stays down |
| `two_subjects_two_causes` | `shared_upstream_failure` on one subject, `provider_incident` on the other | Two mirrors are wrong by 6,000 to 12,000 ppm. An unrelated provider is incomplete on the other subject. The two incidents overlap |
| `halt_then_mirrors_stay_down` | `chain_incident`, then `shared_upstream_failure` | The network halts. When it continues, both mirrors of one upstream stay down |
| `stall_here_outage_there` | `chain_incident` on the first network, `provider_incident` on the second | Finality stalls on one network. During that time one provider fails on the other |
| `reorg_leaves_one_behind` | `chain_incident` for 10 ticks, then `provider_incident` | Two nodes report a reorganization of blocks that were read. One provider keeps reading the abandoned branch, with wrong values |
| `half_on_new_model` | `model_revision` | Two of four sources move to a new model and shift by 5,000 to 9,000 ppm. They roll back on one subject and stay on the other |
| `error_equal_to_new_model` | `model_revision`, `provider_incident`, `model_revision` | One provider has a new model. Another is wrong by the same amount. The first has no vote, and two others can decide |
| `error_near_zero` | `provider_incident` | A level crosses zero all the time, also in calibration. One provider is off by many times the usual size |
| `staircase_move` | `legitimate_change` for 14 ticks | All sources rise in three steps, 4 ticks apart. The label ends 6 ticks after the last step |
| `reopens_at_new_level` | `legitimate_change` for 6 ticks | A market is idle for 14 to 22 ticks and opens 2.5 to 4.5 percent higher |
| `true_here_false_there` | `legitimate_change` on the first network, `provider_incident` on the second | The same move of 4,000 to 6,500 ppm is seen by all sources on one network and by a single one on the other |
| `heads_stop_feeds_go_on` | `unknown` | Both node sources stop while all feeds show newer blocks |
| `two_against_two` | `unknown` | Two independent sources move and two do not |
| `dark_then_mirrors_stay_down` | `unknown`, then `shared_upstream_failure` | All feeds are silent while the chain advances. Then all return except both mirrors of one upstream |
| `spike_between_slow_readings` | `insufficient_evidence` | One source shows a spike that is over before the two slower sources report again |
| `second_source_just_joined` | `insufficient_evidence` on one subject, on the whole tape | The second source of that subject has 8 readings in calibration, so no spread between the two is known |
| `rumour_then_confirmed` | `insufficient_evidence`, then `chain_incident` | One node reports a reorganization of blocks that were read. The second node reports the same blocks 4 ticks later |
| `quiet_constant_offset` | none | One provider is always 8,000 ppm higher, also in calibration |
| `quiet_slow_blocks` | none | A block appears every fourth tick, also in calibration. Requests in between repeat the last answer |
| `quiet_uneven_schedule` | none | Sources read up to 27 seconds apart, and one delivers up to 20 seconds late, also in calibration |
| `quiet_routine_corrections` | none | One source restates every reading 20 ticks later by at most 300 ppm, also in calibration |
| `quiet_node_behind` | none | One node source is always 3 to 6 blocks behind |
| `quiet_regular_cycle` | none | The level swings 6,000 ppm each way every 48 ticks, also in calibration |

Two families accept a second category:

- `spike_between_slow_readings`, last tick: `insufficient_evidence` or `none`. The return is also a move that nobody confirms, but the level is the usual one again.
- `rumour_then_confirmed`, ticks 10 to 13 after the first report: `chain_incident` or `none`. The definitions do not say whether the 10 ticks count from the reorganization or from its confirmation.

Judgement calls:

- `half_on_new_model`: the label ends with the rollback, because the old model has a calibration. The two sources that never changed show that the level is the usual one. While the new model runs, two sources agree on a new value, but the model explains it.
- `two_against_two`: each side has two independent sources that agree. That is a conflict, and a conflict comes before a real change.
- `failure_spreads_and_shrinks`: the shared label needs every mirror, so one failing mirror is a provider fault.
- `one_lagging_replica` and `zero_instead_of_error`: healthy ticks inside the episode carry the same label, as in the first set.
- `reopens_at_new_level`: idle ticks are `none`. The label counts 6 readings from the opening.
- `heads_stop_feeds_go_on`: the label starts at the first head that does not grow. A verdict may need longer to see it. The same holds for the halt in `halt_then_mirrors_stay_down`.
- `reorg_leaves_one_behind`: the wrong provider is a further finding during the 10 ticks of the reorganization, because the chain has precedence.

**Used.** The first score was taken at `759fa61`. The classifier was changed afterwards because of it, so this set no longer counts as independent either. The first scores of all three sets are in [`src/domain/anomalies/README.md`](../../../../src/domain/anomalies/README.md).

# Fourth set

32 families, 4 seeds each, 128 tapes, in `fourth.mjs` and `fourth.v1.json`. Scenarios start between 2027-01-04 and 2027-03-27, and no two tapes share a time. Each tape has 90 to 640 calibration ticks before its start and 120 ticks after it. Written on 2026-12-25.

**Why it exists.** The results on the first three sets have been used, so none of them is independent any more. This set asks about eight areas: block times, activity that comes and goes, shared upstreams, late corrections, real changes, few observations, conflicts and revisions. 12 of the 32 families are quiet, because false alarms are the main worry.

**Who wrote it.** A separate Claude agent, not the author of the classifier. The classifier, its README and all results had been removed from its checkout. It read `DEFINITIONS.md`, `observation.mjs`, `world()` with the helpers around it in `synthetic.mjs`, the first three sets, this file, `freeze.mjs` and the rules of the repository. A search for names also printed the signatures of the helpers below the development families in `synthetic.mjs`, and the onset and length ranges of the development scenarios. It did not see a development family. It knows from this file and from `DEFINITIONS.md` which rules changed after the third set.

**This is not a blind test.** The tapes and labels are public in this repository. The set loses its independence once its results have been used to change the classifier.

**Which definitions.** The labels follow `DEFINITIONS.md` with the section "Added after the third set was scored".

**Without the incident.** `fourthScenario({ family, seed, incident: false })` builds the same tape without its incident and without labels, as in the third set. After a halt, the blocks of the two tapes differ.

| Family | Label | Why |
|---|---|---|
| `pow_chain_halts` | `chain_incident` | Blocks come at random, 10 minutes apart on average. Then there is none for more than an hour |
| `two_second_chain_halts` | `chain_incident` | A chain with a block every 2 seconds stops for 12 to 22 ticks |
| `fast_chain_one_feed_behind` | `provider_incident` | Blocks every 0.4 seconds. One provider reads blocks that are 4 to 8 ticks old, in a calm market |
| `outage_inside_silence` | `provider_incident` | The others affirm `no_activity`. One provider says that its endpoint is down |
| `dark_inside_silence` | `unknown` | In a silent period nobody affirms the silence any more, while the chain advances |
| `pow_mirrors_keep_old_block` | `shared_upstream_failure` | On a chain with random waits, two mirrors keep one old block while others read new ones |
| `two_upstreams_in_turn` | `shared_upstream_failure` twice | The two mirrors of one upstream are wrong. A few ticks after they recover, the two mirrors of another one are down |
| `twin_stays_right` | `provider_incident` | One of two mirrors is wrong. The other one agrees with the independent sources |
| `batches_for_some_values` | `provider_incident`, two parts corrected to `none` | One provider is wrong for 16 ticks. The first 10 values are corrected in two batches, 40 ticks later and more. The last 6 never are |
| `correction_withdrawn` | `provider_incident`, corrected to `provider_incident` | A wrong value is corrected, and then a second correction brings it back. `corrected_at` is the second |
| `volatility_stays_high` | `legitimate_change` to the end | All sources swing by 1.5 to 3 percent on every tick, from the onset on |
| `step_then_half_back` | `legitimate_change` twice, 6 ticks each | All sources rise by 3 to 5 percent and later lose half of it |
| `trend_speeds_up` | `legitimate_change` | All sources rise by 100 ppm in a tick, then by 4,000 to 6,000. The label starts at the fast part and ends 6 ticks after its last step |
| `sparse_source_wrong` | `provider_incident` | One source reports every eighth tick beside three dense ones. 4 to 6 of its readings are wrong |
| `move_between_sparse_updates` | `legitimate_change` for 6 ticks | Three dense sources move. The fourth reports every twelfth tick and shows the move 7 to 11 ticks later |
| `random_gaps_then_outage` | `provider_incident` | Every source skips about 4 of 10 ticks at random, but never more than 4 in a row. Then one stops |
| `three_ways_then_one_apart` | `unknown`, then `provider_incident` | Three sources give three values. Then one of them returns, and the other is alone |
| `split_here_move_there` | `unknown` on one subject, `legitimate_change` on the other | Three independent sources against three on one subject. On the other one all six move together |
| `new_model_during_move` | `model_revision` on one subject, `legitimate_change` on the other | Everybody moves. At the same tick one source changes its model on one subject, and it goes back later |
| `one_restates_its_past` | `model_revision` to the end | One of three sources moves to a new model and restates 18 to 34 past values of each subject under it |
| `quiet_fast_blocks` | none | A block every 0.4 seconds. Sources read 5 and 10 blocks apart |
| `quiet_pow_long_wait` | none | Random waits. One of them has 95 percent of the length of the longest one in calibration |
| `quiet_uneven_blocks` | none | A block every 4 to 10 ticks. One node hears of each one up to 90 seconds late |
| `quiet_bursts` | none | Busy for 4 to 10 ticks, then silent for 5 to 20, always affirmed |
| `quiet_longest_silence` | none | All sources affirm `no_activity` for 42 ticks or more. No silence in calibration is longer than 20 |
| `quiet_correction_batches` | none | Every 40 ticks one source restates its last 30 readings by at most 300 ppm |
| `quiet_steady_trend` | none | The level rises by 180 ppm in every tick |
| `quiet_always_volatile` | none | All sources swing together by up to 6,000 ppm each way |
| `quiet_ten_minute_readings` | none | Every source reports every tenth tick |
| `quiet_random_gaps` | none | Every source skips about 4 of 10 ticks at random |
| `quiet_three_known_levels` | none | Three sources always differ, by 5,000 and 9,000 ppm |
| `quiet_known_models_alternate` | none | One source changes between two models every 40 ticks. Calibration has both |

Every quiet tape shows the same behaviour in calibration. The one exception is the length of the silence in `quiet_longest_silence`.

One family accepts a second category:

- `pow_mirrors_keep_old_block`, until the second new block: `shared_upstream_failure` or `none`. The pair is only one reading apart, and one reading apart is not reported.

Judgement calls:

- `pow_chain_halts` and `two_second_chain_halts`: the label starts at the first tick at which the wait is longer than every wait in calibration. Before that, nothing separates a halt from an ordinary wait, so those ticks are `none`. The third set started such a label at the first head that did not grow, which is the same rule on a regular chain.
- `random_gaps_then_outage`: the same rule for one source. The label starts when its gap is longer than every gap it had in calibration, and ends with its next reading.
- `quiet_longest_silence`: the length is new, but every source affirms it. The definitions ask for no more.
- `dark_inside_silence`: the market was silent before, but silence is not low activity unless a provider says so.
- `volatility_stays_high`: the whole rest of the tape is labelled, as in the first set, because the calibration window ends before the first decision and every tick is a new change.
- `twin_stays_right`: the shared label needs every provider behind the upstream, so this is a provider fault.
- `split_here_move_there`: each side has three sources that agree. That is a conflict, and a conflict comes before a real change.
- `new_model_during_move`: the model has precedence over the real change. The label ends with the rollback, because the old model has a calibration.
- `one_restates_its_past`: the past ticks were `none` and carry no label. A recomputation of them may give `model_revision`, which the format cannot say for a tick without a label.
- `sparse_source_wrong` and `outage_inside_silence`: the label is one episode. Ticks between two sparse readings carry it too.
