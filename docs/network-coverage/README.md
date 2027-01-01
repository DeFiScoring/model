# Network coverage and independent verification

Research code for [#46](https://github.com/DeFiScoring/model/issues/46). It answers "which share of market value sits on networks we can read?" with exact arithmetic, and it re-tests calculations that others wrote. It produces no score and admits no network.

| Part | File |
|---|---|
| Input rules and point-in-time selection | [`snapshot.mjs`](../../evaluation/network-coverage/snapshot.mjs) |
| Coverage shares | [`coverage.mjs`](../../evaluation/network-coverage/coverage.mjs) |
| Comparison with the website calculator | [`upstream/compare.mjs`](../../evaluation/network-coverage/upstream/compare.mjs) |
| Lending, chain-replacement and revision references | [`verification/`](../../evaluation/network-coverage/verification) |
| The served Compound and Morpho readers, with failed reads | [`live/`](../../evaluation/network-coverage/live) |
| Network evidence | [`networks.v1.json`](../../evaluation/network-coverage/networks.v1.json), shown in [network-evidence.md](network-evidence.md) |
| Results | [findings.md](findings.md) |
| December 29 verification | [Pinned coverage and protocol footprint](verification-2026-12-29.md) |

## Contract of a snapshot

A snapshot (`dsi.coverage-snapshot/1`) has `currency`, `sources` and `rows`. A row has these fields:

| Field | Rule |
|---|---|
| `asset_id`, `home_network`, `family` | One lower-case spelling. One network has one family. `unknown` is allowed for the last two, only together |
| `asset_class` | `native_l1`, `native_l2_gas`, `wrapped`, `liquid_staking`, `stablecoin`, `protocol_token` or `unknown` |
| `represents` | Required for `wrapped` and `liquid_staking`, refused for the others |
| `market_cap` | `{ "status": "observed", "value": "0" }` or `{ "status": "missing", "reason": "…" }`. A blank is refused |
| `effective_at`, `first_known_at` | The time a value describes, and the time it could first be used. UTC, whole seconds |
| `revision` | The source's revision number for that asset and effective time |
| `source_id` | Points to a source with its raw file hash, retrieval time and rights |
| `rank` | Optional. It never enters a share. Contradictions with the caps are listed |

A query states `as_of`, `known_by`, `max_age_s`, optional `top_n` and the scenarios. Any other field is refused.

- For each asset the newest effective time wins, then the highest revision. Arrival order never decides.
- Three groups are reported: `native`, `all` and `without_claims`. The last leaves out wrapped and staked assets, which repeat the value of another asset.
- A share is an exact fraction with a twelve-digit decimal. `at_most` adds assets whose home is unknown.
- A result is `withheld` with a reason when a cap is missing or stale, the total is zero, the group is empty, a class is unknown, or a tie sits on the `top_n` cut.
- `claims_without_underlying` lists wrapped and staked assets whose underlying asset is not in the snapshot. `without_claims` understates value by those.
- `may_publish_figures` is false when a used source is `unreviewed` or `restricted`.
- Malformed input is refused. Messages name a field and a row number and never repeat the input.

## Commands

```bash
npm run check
```

These need a clone of the website that has the locked commits. They read Git objects, check digests and change nothing there. The modules run in a child process with an empty environment that cannot write files or start processes. A preloaded guard refuses Node's connection calls. The guard is not a boundary against hostile code; the digest check is what limits which code runs.

```bash
DSI_WEBSITE_REPO=DIR node evaluation/network-coverage/upstream/compare.mjs
```

```bash
DSI_WEBSITE_REPO=DIR node evaluation/network-coverage/verification/compare.mjs current
```

```bash
DSI_WEBSITE_REPO=DIR node evaluation/network-coverage/live/compare.mjs
```

```bash
DSI_WEBSITE_REPO=DIR node evaluation/network-coverage/bench.mjs
```

```bash
node evaluation/network-coverage/mutate.mjs
```

Without `DSI_WEBSITE_REPO` the comparison tests are skipped, which is not a pass.

## Limits

- All snapshots here are synthetic. The historical top-100 file that the product used is not available, so its figures were not replicated.
- The lending reference covers base-currency account math. It has no efficiency mode, isolation mode, accrual or liquidation amounts.
- The Python program in the tests is a second implementation by the same author. The hand-worked cases do not depend on either program. A person still has to review both.

## Rollback

Revert the commit. Nothing outside these directories imports this code.
