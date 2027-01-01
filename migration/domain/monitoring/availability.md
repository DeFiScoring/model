# Is a source there at all? The availability monitor

Record for [#229](https://github.com/DeFiScoring/model/issues/229). The code is `native/rust/crates/dsi-anomaly/src/availability.rs`.
It runs beside the classifier, which stays the default. The opt-in shadow projection is separate from the classifier and the original availability output.
All tapes are synthetic. The author of the monitor also wrote them, so they are not a blind test.

## Scoped shadow evidence

`Monitor::shadow` reads one calibrated subject at a completed decision tick. It carries the record ID, digest, event time, collection time and known time separately for each source's last response and last progression. The scope includes network head sources. A fresh empty poll can be distinguished from a stopped endpoint and from a provider returning old observations. A late correction received now does not move the effective event time forward unless it actually supplies a newer event.

Count independent origins after joining the alias relationships, including those declared by silent sources. A shared-failure group identifies correlated observations; the collector or the upstream service may still be responsible. Recent movement needs two independent sources. When heads are unavailable or recent progression cannot be established, the projection records what would resolve the ambiguity.

Reports of a block removal include the evidence IDs. Matching independent reports can corroborate the same replacement and ancestor. A source's `linked` label is not a verified replay at this boundary. A single report, a mirrored report, an inconsistent transition and a raw `linked` claim therefore cannot become a confirmed incident in the shadow projection. Only a separate verified replay can establish the chain conclusion. The ordinary `dsi.availability/1` and classifier output are kept for historical comparisons.

The monitor checkpoints use `dsi.availability-state/2` to retain the additional evidence. Restart by replaying the source records when a version 1 checkpoint is encountered. The checksum detects damaged checkpoints and does not authenticate their provenance. The scoped view refuses more than 32 calibrated sources or 32 open removal blocks, and at most 32 reports can be shown per removal. Bounds also apply to the waiting-record and report stores.

From `native/rust`:

```bash
cargo run --release --locked --offline -p dsi-anomaly --example availability_shadow -- one_reorg_report 70007 45
cargo run --release --locked --offline -p dsi-anomaly --example availability_shadow -- one_reorg_report 70007 45 restart-reverse
cargo run --release --locked --offline -p dsi-anomaly --example availability_study -- shadow
```

The first two commands use the same public synthetic tape and produce identical scoped receipts. They include the ordinary classifier's findings on the same record prefix and whether its availability signal agrees. The study freezes the existing default policy, uses seeds 81001–81005 for the 20 public held-out generators and compares source-level flags. This is a new seeded sample from known generators, so it remains research evidence. Corroboration and requests for evidence are separate from detected feed failures and from confirmed reorganization counts.

## Plan, committed before a held-out tape was scored

Control: `classify` with `Config::default()`. Challenger: `availability` with `Policy::default()`.

The operating point comes from the seven development families with six seeds each
(`cargo run --release --locked -p dsi-anomaly --example availability_study -- grid`).
`least_missed` is 3, like the classifier. `odds` is 10,000: the smallest tried power of ten without a false tick on them.

| Tapes | Digest of records and truth |
|---|---|
| Development, 7 families, seeds 11 to 16 | `60a3b6a97c4d9bb7a9a2da864f322e0a6f7c712e40aec0a73de1a4982f8e629a` |
| Held out, 20 families, seeds 70001 to 70010 | `8a3a3ce7f64851729af12a72e747062ef318e9d237243905ec8252e2613a6fb0` |

Both methods answer the same question: was this feed, on this subject, at this tick, silent, empty or stale?
A finding of the classifier counts when it names the feed with one of nine causes in `tests/tapes/study.rs`. Abstentions that name the feed count too.
An incident is found when the feed is flagged during it. The 12 ticks after an incident count as neither quiet nor part of it.

The challenger fails when one of these does not hold on the held-out tapes:

1. No reorganization is confirmed from reports of one source or one upstream, or from reports of different blocks.
2. It misses fewer incidents than the control in total.
3. It has no more false quiet ticks than the control in total.
4. It finds no fewer incidents than the control in any family.
5. Its median delay is at most 2 ticks longer than that of the control.
6. A replay with restarts and records in another order gives the same digest.

If one fails, the result is reported as it is and the policy is not tuned on these tapes.
If all hold, the monitor may be proposed for adoption. Adoption itself needs a review by a person.

The commit with this plan is the first one of the pull request. The sections below were added after the tapes were scored.

## Result

| Held-out tapes, 200 | Classifier | Monitor |
|---|---|---|
| Incidents found | 320 of 380 (95% interval 0.80 to 0.88) | 380 of 380 (0.99 to 1.00) |
| Alarms that were right | 320 of 320 | 380 of 380 |
| False ticks among 132,748 quiet ones | 0 | 0 |
| Delay in ticks, median and longest | 4 and 16 | 4 and 12 |
| 20 tapes with reports that do not confirm a reorganization | 0 questions, 0 confirmed | 20 questions, 0 confirmed |
| 10 tapes with two independent reports of the same blocks | 0 confirmed | 10 confirmed |

The intervals treat each incident as independent. Several incidents share a tape, so the intervals are too narrow.

All six conditions hold. **That does not show that the monitor finds more outages.** All 60 incidents that the classifier misses are in `chain_stands_feeds_dark`.
There it says `chain_halt` in 352 of 412 answers, which is a fair explanation of the same silence. The truth of these tapes only knows silent feeds. Without that family both find 320 of 320.
The classifier with a limit of 1 or 2 instead of 3 cadences also finds 380 of 380 without a false tick, because it then names the feeds before the halt.
So the condition "fewer missed incidents at an equal false-alarm budget" of the issue is not shown, and **adoption is not proposed**.

What it does show:

- One report of a reorganization no longer disappears. It opens a question for 10 ticks and never becomes a confirmation.
- The reason has a name: silent, empty, stale, too little quorum, everything dark with a moving chain, a standing chain, or nothing at all.

One more comparison was made after the result was known, so it is a hint and no evidence: the two development families with random gaps, on 10 fresh seeds.
Each row finds 20 of 20 outages.

| Method | False ticks among 13,752 | Median delay |
|---|---|---|
| Classifier, 3 cadences (default) | 20 | 4 |
| Classifier, 8 cadences | 1 | 8 |
| Monitor, `odds` 1,000 | 2 | 6 |
| Monitor, `odds` 10,000 (default) | 0 | 8 |

On feeds with random gaps the monitor trades delay for fewer false alarms, much like a longer limit of the classifier would. It needs no longer limit on steady feeds for that.

## Why the classifier missed the published cases

Baseline on `92456b545a9c`, release build. The numbers of `family-scores.v1.json` were reproduced.

| Family | Reported | What happens |
|---|---|---|
| `every_feed_dark` | 10 misses | It is not blind. From the fourth tick on it says `all_sources_failed` with the names of all feeds. The label asks for `insufficient_evidence`, and the answer has the category `unknown`. The two names differ, not the finding |
| `reorg_one_report` | 10 misses | A real gap. `chain_findings` looks only at stored readings that used a removed block. When no reading did, the report leaves no trace |
| `quiet_random_gaps` | 9 false ticks in 960 | The silence limit of a feed with random gaps is too short for its longest usual gaps |
| `random_gaps_then_outage` | 11 false quiet ticks, 4 of 13 alarms right | The same cause. Four of the ticks name the right feed before the label begins |

The monitor calls the first family `dark` and asks for evidence in the second, for every published seed. The labels, the vectors and the classifier did not change.

## Historical availability output

- **Two clocks.** The observation clock of a source moves with every arrival, the event clock only with a newer effective time or a greater height. A late correction does not make a feed fresh. A reading dated ahead of its own collection does not either.
- **Rhythm.** The usual distance between readings and the share of missing ones come from the window before the start. A feed is silent when it missed so many in a row that chance alone does it once in 10,000 readings, and never fewer than 3. One or two long gaps in the window count as faults, three or more as habit. With fewer than 12 expected readings there is no judgement (`not_judged`).
- **Independence.** Only upstream groups that were learned before the start count. A source that names another upstream later joins that group and never adds one.
- **Reorganizations.** `confirmed` needs a linked replay of the headers, or two independent groups for the same removed block. Everything else is `evidence_requested` and ends after 10 ticks.
- **Time.** `advance(until)` decides every tick, also without any record. Records that come after their tick was decided are refused and counted. A record without a time is refused and gives its source no credit.
- **Restart.** A checkpoint belongs to one policy and one set of rhythms. The shadow evidence fields are stored in format v2. A version 1 checkpoint needs replay from the original records.
- **Bounds.** 20,000 waiting records, 4,096 sources, 4,096 open reports across sources, and 32 open reports for each source. The 5,000-tick test prints the sampled checkpoint sizes and verifies that the largest differs from the smallest by less than 100 bytes.

A policy with other numbers has another digest. The rhythms name it, so a replay with another policy is refused.

## Commands

In `native/rust`:

```bash
cargo test --release --locked -p dsi-anomaly --test availability -- --show-output
```

```bash
cargo run --release --locked -p dsi-anomaly --example availability_study -- held_out
```

Other parts of the study: `grid`, `development`, `manifest`, `sweep`, `words`, `gaps`, `shadow`. A debug build checks the first seed of each held-out family and prints how many it checked. The workflow `native-anomaly.yml` makes a release build and checks all 200 original tapes.

## Mutation

`cargo-mutants` 27.1.0 changed `availability.rs` in 246 places. In the first pass 189 were caught, 26 did not compile, 1 never ended and 30 were not caught. New tests cover them, an unused helper was removed, and two counters became flags. The survivors and every change of the rewritten function were tried again on the final code.

One is left: `run_of_misses` rounds a share up in its twelfth decimal place, and rounding it down changes no limit that the tests could name.

Two groups of changes of the first pass showed real holes in the tests, not in the code: a restart that lost the waiting records, and a digest that was always the same. Both have a test now.

## Limits

- Synthetic tapes only, by the same author. An independent set has to come from #220 before anyone proposes adoption.
- A chain that stands still in the view of two independent nodes gives `chain_stands`. That is no proof of a halt.
- A source that nobody calibrated is refused, so a feed that starts after the window is not watched until the next calibration.
- Three or more long gaps in the window are taken as habit, so a feed that failed often is watched less strictly.
- The rhythm does not know hours or weekdays. A feed that rests at night can look silent at night.
- Nothing sends an alert, and no threshold in use has changed.

## Rollback

Revert the merge commit, or remove `availability.rs`, its line in `lib.rs`, its tests, its example and this file. Nothing reads its snapshots.

## Dated evidence and source independence in the shadow replay

This update is based on `f3f0f17357686b03d8c7d05cbed56c7d9168c20d` and uses Rust 1.97.0. The optional `dsi.availability-shadow/1` view follows the collector's last distinct poll and the effective date of its last usable reading or advancing head. A late observation can restore response evidence while the reading remains stale. A correction must name the retained revision of the same source, subject and effective date and increase its revision number. It replaces that citation from its first-known time. Withdrawing the current reading immediately removes its support. A recent revision of an old reading supplies evidence of a stale response or a withdrawn value. The poll and effective clocks retain their original dates. Historical readings outside the two retained citations require a replay from the dated input log. The ordinary monitor and classifier keep their existing output formats and policy.

Upstream aliases observed through the cutoff join a source's component even when a relay later goes silent or returns to its calibrated label. Only an origin established in calibration contributes a vote. Each source retains at most eight alternate origin names. Exceeding that bound withholds independent quorum for the scoped view and requests a more complete replay. A shared origin explains why reports may be correlated. The view still asks for verified hash-linked replay when removals are reported. Conflicting replacements remain visible even if a report claims linked evidence or agrees on the orphan alone.

The synthetic offline runner compares the exact affected feed sets and surfaces classifier abstentions through the existing `comparison` field. The specialist consumes that field and the explicit evidence gaps before generating. Its scope is the same public synthetic subject and cutoff as the Rust replay. The product reference was read through Git objects at website revision `43438c2c51ea93baa4f95e34c45d653a8e134fe1`. Compatibility drift includes the alert and narrative surfaces. Evidence here exercises the offline interfaces, including inert delivery and corrections, with no product or customer operation.

### Reproduction

Run in `native/rust` with the locked inputs:

```bash
cargo fmt -p dsi-anomaly -- --check
cargo clippy --locked --offline -p dsi-anomaly --all-targets -- -D warnings
cargo test --locked --offline -p dsi-anomaly --no-fail-fast
cargo test --release --locked --offline -p dsi-anomaly --no-fail-fast -- --show-output > anomaly.log 2>&1
cargo build --release --locked --offline -p dsi-anomaly --example availability_study --example availability_shadow --example anomaly_load
target/release/examples/availability_study shadow > availability-study.json
target/release/examples/availability_shadow two_outages_and_recovery 70007 50
target/release/examples/availability_shadow two_outages_and_recovery 70007 50 restart-reverse
target/release/examples/availability_shadow conflicting_sources 70007 35
target/release/examples/anomaly_load bench --events 100000
target/release/examples/anomaly_load bench --events 200000
```

Run the release commands with the same toolchain in a second checkout at the base revision for the comparison. The `shadow` study fixes the policy and five published seeds 81001–81005. The case-manifest digest is `9136d8f4ac6a525af8a76c5ba2d6ec81058889bf6b493a635acfd6349d9b26e2` and the policy digest is `ed6a53e8adb06f8d1d1dd363472619b1b54df7e3762c33a739f26e580de47f1d`. The study reports per-family missed incidents, alarm precision, false quiet ticks, delay, abstention and reorganization requests. A feed incident is a flag during the frozen window. Changing a signal's label alone adds no detection. A request to verify the chain adds no automatic confirmation. The tapes are public synthetic cases and independent qualification still requires a separate evaluator and an independent corpus.

To reproduce the specialist handoff, set `DSI_AVAILABILITY_SHADOW_PROGRAM` to the built example's absolute path and `DSI_AVAILABILITY_SHADOW_SHA256` to the SHA-256 of those bytes. From `native/python`, use the locked environment to run `PYTHONPATH=.:tests python -m pytest -q tests/specialists/profiles/test_shadow_monitor.py tests/specialists/profiles/shadow_runtime.py`. From `native/python/eval` run `python -m unittest discover -s tests/monitoring -v`. For the complete release gate use the log validator in #401 with the exact code revision, Rust version and elapsed seconds as documented in [README.md](README.md). For the Session 27 handoff, rehearse #397's timeline tests only with pinned offline authority and calculation binaries.

Checkpoint version `dsi.availability-state/3` includes response dates, revision lineage and alias bounds. The monitor also records the replacement height and block timestamp for new removal reports. Reports within a chain and orphaned block must agree on replacement hash, height, block time and ancestor position to corroborate. A disagreement keeps the original dated record references and reports `conflicting_reports`. Restoring a version 3 checkpoint that lacks the new coordinates preserves the evidence without permitting those reports to vote. The monitor refuses earlier checkpoint versions. To recover, rebuild from the immutable dated observations and the same calibration window. To roll back, disable the optional shadow reader or return to the earlier build and rebuild its checkpoint from the same replay log.

### Frozen shadow study results

The base and candidate produced the same study JSON, SHA-256 `4506b7dfd9aaeba0272457a116c95c77b6f68a260a1f8a29af0a1fcf57578b9d`. The new regressions add dated correction, reverted alias, alias bound and simultaneous failure checks outside this frozen study. The five seeded runs per family produced these feed-interval results.

| Family | Labelled feed intervals | Classifier misses | Classifier false quiet ticks | Shadow misses | Shadow false quiet ticks |
|---|---:|---:|---:|---:|---:|
| `all_feeds_dark` | 30 | 0 | 0 | 0 | 0 |
| `asynchronous_outage` | 10 | 0 | 0 | 0 | 0 |
| `asynchronous_quiet` | 0 | 0 | 0 | 0 | 0 |
| `burst_gaps_quiet` | 0 | 0 | 0 | 0 | 2 |
| `chain_stands_feeds_dark` | 30 | 30 | 0 | 0 | 0 |
| `corrections_while_silent` | 10 | 0 | 0 | 0 | 0 |
| `late_and_out_of_order` | 0 | 0 | 0 | 0 | 0 |
| `level_jump` | 0 | 0 | 0 | 0 | 0 |
| `mirrored_reorg_reports` | 0 | 0 | 0 | 0 | 0 |
| `mirrors_dark` | 20 | 0 | 0 | 0 | 0 |
| `no_value_answers` | 10 | 0 | 0 | 0 | 0 |
| `outage_in_quiet_hours` | 10 | 0 | 0 | 0 | 0 |
| `outage_in_the_window` | 10 | 0 | 0 | 0 | 0 |
| `quiet_hours` | 0 | 0 | 0 | 0 | 0 |
| `removed_source` | 10 | 0 | 0 | 0 | 0 |
| `reorg_reports_of_other_blocks` | 0 | 0 | 0 | 0 | 0 |
| `short_resets` | 0 | 0 | 0 | 0 | 0 |
| `total_silence` | 30 | 0 | 0 | 0 | 0 |
| `two_outages_and_recovery` | 20 | 0 | 0 | 0 | 0 |
| `two_reorg_reports` | 0 | 0 | 0 | 0 | 0 |
| All | 190 | 30 | 0 | 0 | 2 |
| Excluding `chain_stands_feeds_dark` | 160 | 0 | 0 | 0 | 2 |

Across all families 160 of the classifier's 160 alarm runs and 190 of the shadow monitor's 192 alarm runs overlapped labelled intervals. Median delay was four and three one-minute ticks respectively. Longest delays were 13 and 9 ticks. Out of 66,418 quiet feed ticks the shadow monitor flagged two. Its removal view requested evidence on all ten unconfirmed tapes and confirmed zero removals. It also kept five sets of reports from independent groups pending verified replay. The matched false-alarm and independent qualification gates remain open. The change is limited to the opt-in shadow path.

### Reserve balance and verified replay controls

The release integration tests exercise a synthetic reserve balance of 1,000 tokens and a drop to 600 at tick 25. Three independent sources report the common movement in the positive case. The controls hold the balance steady, give the lower value to one provider only, or remove the values from all sources. The test checks the downward finding, detection delay, exact reading digests, and when each cited reading first became available. It records each case and its observed delay under `dsi.synthetic-reserve-control/1` in the Cargo output.

The neighboring chain fixture replaces a branch in the deterministic Rust chain replay, obtains the actual orphaned blocks and converts that result through the existing adapter. The ordinary classifier then identifies the reorganization. The separate shadow view asks for verified replay when a provider reports a removal, even when two independent reports agree or a report claims it used linked headers. Shadow evidence has no path to financial actions, grading or production changes.

### Offline integration evidence

Python 3.12.14 passed the 23 shadow tests against both debug and release executables, including byte-identical replay after reversing input order and restoring from a checkpoint. The final release executable's SHA-256 was `add36d62f5733b0f680aaa35ba0b384e6c08cbd4a1481571d524c6d0bf2df3bf`. In `conflicting_sources 70007 35`, all feeds reported and the independent prices disagreed. The classifier emitted `conflicting_sources`, the specialist reported `shadow_classifier_uncertain`, and the inference callback saw zero dispatches. Both replay orders and the seed spelling `070007` produced SHA-256 `86e4983660d92bd7c759761a6eb9883576f80db7576120def2ddaaa9df6ab35a`.

The 26 handover and specialist timeline tests passed in isolation with the #397 interfaces pinned at `54b8cc0238d63ff6f3ba4a30668a711709ade679`. The replay covers replaced liquidation evidence, missing blocks, stale prices, assurance changes, simultaneous incidents and late arrival. The observer used the installed authority and domain tools from the synthetic assurance rehearsal. Session 02's validator tests passed 10 of 10 at #401 head `5edd566832c6a03c6b006fdb0c6383484bd67e09`. These overlay checks leave the upstream PR branches untouched.

All 52 Python monitoring checks passed with the product object available. The pinned product state-machine check ran 4,000 synthetic timelines using Node 22.24.0, with byte-verified input from current website `worker/lib/alert-state.js` blob `ecafce5bd6b2eb8812e8250eff9fd203f48cb93f`. The suite also checks hysteresis, correction lineage, unresolved delivery, duplicate notices and safe explanation fallback. Customer delivery and real qualification require separate owner approval and evidence.

### Bounded replay measurements

The release `anomaly_load` command ran on the same Linux x86-64 cloud instance and locked Rust toolchain for both revisions. Each row is one run at each revision on a shared instance. The throughput measurements describe those runs. Use an isolated repetition to assess timing regressions.

| Requested records | Actual records | Base records/s | Candidate records/s | Base peak RSS KiB | Candidate peak RSS KiB | Peak slots / buffer in both builds |
|---:|---:|---:|---:|---:|---:|---:|
| 100,000 | 100,016 | 1,456 | 1,857 | 24,932 | 24,716 | 10,240 / 257 |
| 200,000 | 200,042 | 1,441 | 2,378 | 25,012 | 24,948 | 10,240 / 258 |

Both builds produced classifier output digest `5254a374ef9f351c25b46555b6f8ebeed474d786de3719675359b9f28ca89909` for the smaller run and `5559182450f10c47c203a2f964cc34b2ffc9b93e8a1a21cd766e313a7758aec2` for the larger run. The paired replay also matched input, calibration, classifier, ordinary availability and ordinary replay digests at all 15 installed specialist cutoffs. Four full shadow receipts changed as intended, covering feed silence, missing observations and corrections. In the 5,000-tick release replay, checkpoint samples ranged from 3,809 to 3,819 bytes on the base and 4,707 to 4,717 bytes on the candidate. Both retained zero waiting records and zero removal reports at every sample.
