# Frozen evaluation set

34 families, 5 seeds each, 170 synthetic tapes. Every name, price and hash is invented.

**Who wrote it.** A separate Claude agent, not the author of the classifier. It read `DEFINITIONS.md`, `observation.mjs`, and `world()` with the helpers above it in `synthetic.mjs`. It did not open or run the classifier, its settings, its tests or the development family table. One search also printed a few lines from further down `synthetic.mjs`: helper signatures and the onset and length ranges of the development scenarios. No development family or label was visible.

**This is not a blind test.** The tapes and labels are public in this repository. Anyone who tunes the classifier can read them. A result here shows behaviour on cases written by someone else, nothing more. If the classifier is changed after its results here are seen, say so with the result.

**Dates.** Written on 2026-12-24. Scenarios start between 2026-04-02 and 2026-06-28. Development uses January 2026. Each tape has 90 calibration ticks before the start and 90 ticks after it. One tick is one minute.

## Use

- `node test/domain/anomalies/evaluation/freeze.mjs` rebuilds the manifest and fails if a byte changed.
- `--write` writes it. Do this only for a deliberate new version, and give the reason in the pull request.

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
