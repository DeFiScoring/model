# Data anomalies (#50)

Tells a real change of a protocol or chain from data that is wrong, late, repeated or incomplete. It works on synthetic records, sends nothing and sets no product threshold.

```
records -> validate -> order by known time -> state per subject -> one verdict per tick -> restate after a correction
                                    calibration (frozen before the first decision) ^
```

- `observation.mjs`: the record format, its checks and exact decimal arithmetic
- `synthetic.mjs`: the incident generator, with labels and development families
- `calibrate.mjs`: usual spread, delay, cadence and lineage from a frozen window
- `classify.mjs`: the rules. `DEFINITIONS.md` says what each verdict means
- `state.mjs`, `engine.mjs`: bounded history, replay in any delivery order, snapshots
- `robust.mjs`: the spread estimators that can be compared
- `adapters.mjs`: conversions for #21, #22, #25, #26, the evidence contract and #30
- `evaluate.mjs`: scoring, and a simple monitor to compare with
- `bench.mjs`: replay of 100,000 and more events

## Use

```bash
npm run dsi -- anomalies families
npm run dsi -- anomalies run shared_upstream_error --seed dev-1
npm run dsi -- anomalies replay FILE
npm run dsi -- anomalies bench --events 100000 --restarts 10
```

## What it guarantees

- **Nothing from the future.** A verdict for time T uses only records that were known by T. A test cuts every development tape at four ticks and gets the same verdicts.
- **History stays.** A correction adds a restatement next to the verdict and never replaces it. When the needed history is no longer stored, the restatement says so and gives no outcome.
- **Copies are not votes.** Providers behind one upstream count once. Lineage comes from the calibration. A later claim can only reduce independence.
- **Every verdict names its evidence** by record ID and digest, with the features and limits that decided it.
- **It abstains** with `insufficient_evidence` or `unknown`, and a cause. An abstention neither raises nor clears an alert.
- **Bounded memory.** Subjects, providers, chain sources, stored readings and the delivery buffer all have limits. What goes over a limit is refused and counted.
- **Order does not matter** inside the lateness window (two minutes by default). A record that arrives later is refused and counted, never applied quietly.
- **No text is executed or followed.** Records are data. Unknown fields and malformed names are refused.

## Results

Four frozen sets were written by separate agents that did not see the classifier. **Only the first score on a set is independent.** After each score the classifier was fixed, so every later number on that set is tuned and too good.

| First score on each set | Set 1, `e4b7b49` | Set 2, `3b0990a` | Set 3, `759fa61` | Set 4, `194aad0` |
|---|---|---|---|---|
| Families, tapes, incidents | 34, 170, 230 | 27, 108, 176 | 30, 120, 216 | 32, 128, 136 |
| Incidents found | 210/230 | 164/176 | 212/216 | 132/136 |
| Alarms that were right | 217/235 | 132/155 | 178/280 | 113/150 |
| False-positive ticks in quiet time | 542/24,169 | 18/14,759 | 168/20,838 | 40/23,906 |
| Wrong verdicts during incidents | 0/3,731 | 24/3,385 | 32/3,979 | 0/3,180 |
| Corrected ticks recomputed right | 54/54 | 52/52 | 48/60 | 41/83 |
| Simple monitor: found, alarms right | 42/230, 42/136 | 44/176, 36/145 | 25/216, 28/316 | 38/136, 32/261 |

**A new set still finds new weaknesses.** Expect that of real data as well.

- **Set 3:** 86 of the 102 wrong alarms came from one family, a chain with one block every four minutes, where most answers are repeats.
- **Set 4:** 35 of the 37 wrong alarms came from two families in which a source reads after random waits. All 4 missed incidents were mirrors that served an old block on a slow chain. The full result is in [`fourth.first-score.v1.json`](../../../test/domain/anomalies/evaluation/fourth.first-score.v1.json).

After the first score on set 4, new development families were written for these conditions, and the fixes were chosen on those. The largest effect was on a chain with random block times: 394 of 800 quiet ticks were called a halt, and none are now.

**Set 5 is the first independent score of the version after those fixes.** Session 06 wrote its tapes, labels and scorer without reading the classifier, and committed them before the first run (90 tapes, 30 families, [pull request 69](https://github.com/DeFiScoring/model/pull/69), commits `bf5d9cf` and `2c23443`). Its author had read the definitions, helper code of set 4 and one result. The rules differ from the table above, so the numbers cannot be compared with it.

| Set 5 at `6bc4bf1` | Result |
|---|---|
| Incident families found in full | 19 of 20 (95% interval 76% to 99%) |
| Quiet families without an alarm | 10 of 10 (72% to 100%) |
| Ticks inside incidents, after the start, that were right | 1,583 of 1,773. The other 190 read `none`, and no cause was wrong |
| Quiet ticks with a false alarm | 1 of 14,607 |

The version before the fixes scores the same, so set 5 **does not show that the fixes help**. It found two weaknesses:

- **A short finality stall was not reported.** The limit was never below 40 blocks, so stalls of 16 to 28 blocks read `none` in all 124 ticks. The rule has changed since (next section).
- **An endpoint that fails 3 ticks in 5** is found every time, but 66 of 102 ticks read `none`. Nothing was changed for this.

### Finality stalls

**What the old rule got wrong.** It allowed 40 blocks on every chain. That is 10 seconds at four blocks a second and almost 7 hours at one block in ten minutes. No source supports 40.

**What finality looks like in the sources**

| Network | Rhythm | Source |
|---|---|---|
| Ethereum | The final block moves by whole epochs of 32 slots. The rules let finality recover after an epoch without enough votes. The protocol starts its inactivity penalty when the delay exceeds 4 epochs | `ethereum/consensus-specs` at `f6c55716`, `specs/phase0/beacon-chain.md` |
| Arbitrum One | Follows the final block of Ethereum, about 13 minutes behind | `OffchainLabs/arbitrum-docs` at `1036aad1`, `finality-and-reorgs.mdx` |
| Base, OP Mainnet | A final Ethereum block finalizes one or more layer-2 blocks | `ethereum-optimism/specs` at `a372bef1`, `derivation.md` |
| Bitcoin | No protocol finality. A depth is the caller's choice | See `chains/profiles.mjs` |

So finality has a rhythm that block time does not show. **The aim is to say when a chain has missed more finality updates than is usual for it.** It is not to say when a protocol is in danger. For Ethereum that aim is stricter than the protocol's own limit of 4 epochs.

**The rule now** reads the rhythm from the calibration window and allows two missing updates (`finality_missed`), because one missed epoch is ordinary. With 3 to 7 updates in the window it abstains. Eight is the limit because the true median lies above the longest of 8 waits with a chance of only 1 in 256. A wait up to half above the usual limit counts as the ordinary tail and raises the limit. A longer one counts as a fault inside the window and does not.

Development scenarios, 7 rhythms, 8 kinds and 5 seeds each (`finality/study.mjs`). **The author of the rule wrote them.**

| Rule | Stalls found, of 105 | Withheld | Quiet ticks with a false alarm, of 31,530 |
|---|---|---|---|
| Old, 40 blocks | 90 | 0 | 25 |
| Old, 10 blocks | 100 | 0 | 25 |
| Old, 3 blocks | 105 | 0 | 25 |
| New, 1 missing update | 95 | 10 | 45 |
| **New, 2 missing updates** | **95** | **10** | **5** |
| New, 3 missing updates | 95 | 10 | 2 |

| Ticks until a full stall is found, median and longest | Old, 40 | Old, 3 | New, 2 | New, 3 |
|---|---|---|---|---|
| Epochs of 6.4 minutes | 19, 20 | 19, 20 | 19, 20 | 24, 24 |
| Layer 2 that follows those epochs | 17, 19 | 17, 19 | 17, 19 | 22, 23 |
| Certificates, 0.4 s blocks | 2, 2 | 2, 2 | 4, 4 | 5, 5 |
| Depth of 8 blocks, 30 s blocks | not found | 3, 3 | 4, 4 | 5, 5 |
| Irregular votes | 5, 6 | 5, 6 | 6, 6 | 6, 6 |
| Depth of 6 blocks, 10-minute blocks | not found | 34, 38 | 24, 28 | 34, 38 |
| Five updates in the calibration window | 105, 109 | 105, 109 | withheld | withheld |

- **A lower block count is a real alternative.** Three blocks find every stall here, and also claim the sparse ones that the new rule withholds. But it alarms where updates are irregular. On 40 further quiet tapes with irregular votes, whose seeds were used for no choice, the old rule alarmed on 17 with 40 blocks and also with 3. The new rule alarmed on 3 (6 of 4,800 ticks).
- **The new rule is two ticks slower on fast chains.** The floor of three minutes causes that.
- **All 5 false alarms** come from one layer-2 family with irregular delays, in which two updates are missing.
- **Sets 1 to 4 give the same counts as before**, and the slowest find on the older development set is 18 ticks instead of 16. Set 5 now gives 20 of 20 families and 1,707 of 1,773 ticks. **That is a regression check, not a score**, because the change was made after its result was known.
- **Two nodes with one upstream** are one report. Their stall is withheld since 26 December, on 1,313 of the quiet ticks. Before that nothing was said.

**Set 6 is the independent score of this rule.** Session 06 had it written by an agent that had not read the classifier, its settings, the definitions or these tests. Tapes, labels and scoring were frozen before the first run (78 tapes, 26 families, all about finality, [pull request 80](https://github.com/DeFiScoring/model/pull/80)).

| Set 6 | Old rule, `3cf2387` | New rule, `9863a97` | After the two fixes below |
|---|---|---|---|
| Incident families found in full | 13 of 14 | 13 of 14 | 14 of 14 |
| Quiet families without an alarm | 10 of 12 | 11 of 12 | 12 of 12 |
| Right ticks inside incidents, after the start | 1,898 of 2,054 | 1,930 of 2,054 | 2,022 of 2,054 |
| Quiet ticks with a false alarm | 114 of 17,228 | 10 of 17,228 | 0 of 17,228 |

**Only the middle column is a score of the new rule.** The last one is a regression check, because the set was known by then. It led to two fixes:

- A stall that only one lineage reports read `none`. It is `insufficient_evidence` now, as the definitions ask.
- When nobody reported the final block for a while, the silence itself counted as waiting. The rule now looks at the last moment that the mark was reported.

**Set 7 is the independent score of those two fixes.** Same author rules, 54 new tapes, 18 families, one run at `18048c8`:

| Set 7 | `9863a97` | `18048c8` |
|---|---|---|
| Incident families found in full | 6 of 12 | 9 of 12 |
| Quiet families without an alarm | 4 of 6 | 6 of 6 |
| Right ticks inside incidents, after the start | 578 of 2,016 | 1,246 of 2,016 |
| Quiet ticks with a false alarm | 40 of 9,472 | 0 of 9,472 |

Three families failed:

- **Two nodes moved to one upstream after calibration** and still counted as two witnesses. That was a fault (180 ticks), because a later claim may reduce independence. It is fixed for heads, finality, reorganizations and the clock. No independent score covers this fix.
- **One upstream split in two (336 ticks), or a new node joined (114 ticks)**, and the stall was withheld. This is by definition: nobody has checked the new independence. Calibrating again ends it. It is a real cost, and it was not changed to raise the score.

In set 6, 974 of the quiet ticks are abstentions, all on tapes with a short history. An AI wrote and scored both sets. That is not a human review.

After all fixes, the finality rule included (**tuned**):

| | Development | Set 1 | Set 2 | Set 3 | Set 4 |
|---|---|---|---|---|---|
| Incidents found | 300/300 | 210/230 | 176/176 | 216/216 | 136/136 |
| Alarms that were right | 296/310 | 217/225 | 144/152 | 182/194 | 121/141 |
| False-positive ticks in quiet time | 21/28,146 | 0/24,169 | 0/14,759 | 0/20,838 | 20/23,906 |
| Abstained during incidents | 1,589/7,256 | 384/3,731 | 1,055/3,385 | 777/3,979 | 180/3,180 |
| Median and longest delay in ticks | 2, 18 | 2, 17 | 1, 10 | 2, 12 | 2, 21 |

- Two weaknesses of set 4 were left as they are. After a correction, only 41 of 83 old ticks get the expected new verdict. Both families behind that restate values in batches or twice. And 469 of 23,906 quiet ticks are abstentions, most of them during the longest silence on a tape.
- A source with random waits still raises some false alarms: 9 of 960 ticks in set 4.
- Set 1 was scored again with the later, stricter scorer. Its 20 missed incidents are two families whose labels no longer match the clarified definitions. The labels were not changed.
- An incident counts as found when a verdict names its category in time, or abstains when the label is an abstention.
- The verdict is a category and not a probability. As a stand-in for calibration, alarms with certainty `high` were right in 134/211 cases on the first score of set 3 (138/138 after the fixes), and `limited` ones in 44/69 (44/56).
- **Lead time.** Where both find an incident, the simple monitor is often one tick earlier, because this classifier waits for a second reading. It finds far fewer incidents and is wrong far more often.
- Precision, recall, delay and abstention for each family are in [`measurements.v1.json`](../../../test/domain/anomalies/receipts/measurements.v1.json).

### Which spread estimator

On the three sets, median absolute deviation, interquartile range, standard deviation and a moving average find the same incidents. A fixed limit of 20,000 ppm raises many more false alarms. The difference shows when the calibration window itself contains spikes. Moves found, out of 10, with no false alarm for any method:

| Spikes in calibration | Move | MAD | IQR | Standard deviation | Moving average | Fixed |
|---|---|---|---|---|---|---|
| none | 3,000 ppm | 10 | 10 | 10 | 10 | 0 |
| 5% | 3,000 ppm | 10 | 10 | 0 | 0 | 0 |
| 5% | 25,000 ppm | 10 | 10 | 5 | 4 | 10 |
| 20% | 3,000 ppm | 5 | 2 | 0 | 0 | 0 |
| 20% | 25,000 ppm | 10 | 10 | 0 | 0 | 10 |

So MAD is the default.

### Scale

On 4 cores, one thread, with `--expose-gc`. `measurements.v1.json` has the exact numbers.

| Run | Records | Records per second | Time | Memory in use, peak |
|---|---|---|---|---|
| Default | 100,016 | 9,000 | 11 s | 3 MB |
| Double | 200,042 | 8,500 | 23 s | 3 MB |
| Ten crashes | 100,016 | 8,600 | 12 s | 12 MB |
| Simple monitor, same tape | 111,185 | 180,000 | 1 s | not measured, it holds the whole tape |

Peak process memory was 233 to 372 MB. At most 10,240 readings were stored, and at most 258 records waited in the buffer.

Doubling the events doubles the time and leaves the memory in use the same. Ten simulated crashes, each restored from a snapshot, give the same output digest as an uninterrupted run. The larger memory there is the snapshot text itself, about 8 MB, and the engine that it replaces.

### Mutation tests

`mutation/mutate.mjs` changes one operator at a time in a temporary copy and runs the tests.

| Run | Changes | Caught | Timed out | Survived |
|---|---|---|---|---|
| Seed 1, before new tests | 98 | 60 | 5 | 33 |
| Seed 2, after new tests | 98 | 83 | 0 | 15 |

After seed 2, more tests were added. They catch 4 of the 15 survivors. A few of the others change nothing that can be seen, such as the order of equal values. The rest are exact limits that no test covers, for example exactly 30 finality samples. The whole run was not repeated after that.

On 26 December the lines of the finality rule were checked alone: 39 changes, 32 caught, 7 survived. New tests catch two of the seven. One of them was a real gap: nothing tested that a stall also needs enough new blocks. Without that condition, a chain that slows to a quarter of its speed raises 15 to 29 false alarms per tape on three of the rhythms. With it, two of the three raise none, and irregular votes raise 0 and 3 on two tapes. Of the other five, four decide events at exactly the same millisecond or a block count exactly at the limit. The last one concerns a stall that outlasts the stored history: the distance to the head reports the same stall.

The same scenario shows two limits that were left as they are. A chain with a block every ten minutes that slows to one in forty is reported as halted. On a chain with a block every 30 seconds, slowing down can be reported as repeated deliveries by the providers.

## Classifier training is not needed

The rules find the incidents in all sets, and the remaining errors come from missing evidence or from the wording of a definition. A trained classifier would not add evidence. Nothing was trained. Look at this again only when real, cleared incident data shows a family that the rules miss repeatedly.

## Limitations

- All data is synthetic. No result here says how well this works on a real feed.
- The evaluation sets are public, so none is a blind test.
- A provider that was already wrong during calibration looks normal. A constant offset is accepted as usual.
- A stuck value with fresh timestamps is found only after the market has moved further than the usual spread. That took up to 17 ticks.
- When a second fault ends, its effect on the last readings can show for a few more ticks.
- A move that reaches providers at different times first looks like a provider fault.
- A block that became canonical again after a reorganization stays excluded.
- A correction is recomputed only for the last 40 verdicts of a subject.
- The replay runs in one thread. The simple monitor is much faster, because it reads one feed and explains nothing.

## Still needed from others

- **#25, #26, #21 and #22** are on `main` now. `integration/neighbours.test.mjs` tests the adapters against them.
- **An independent reviewer** has to repeat the receipt.
- **Real use** needs cleared calibration data, a decision on thresholds and a person's approval. None of that is part of #50.

## Repeat the measurements

```bash
node test/domain/anomalies/receipt.mjs --compare test/domain/anomalies/receipts
```

This runs every test, score and replay again and compares the digests. It takes about 5 minutes on four cores. `measurements.v1.json` has the results for each family.

```bash
node test/domain/anomalies/mutation/mutate.mjs --per-file 14
```

## Rollback

Nothing else imports this directory, and it stores nothing. Remove `src/domain/anomalies/` and `test/domain/anomalies/`.
