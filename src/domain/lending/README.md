# Lending reconstruction (#23)

Rebuilds Aave-V3-style accounts from an offline snapshot, twice: exactly over rationals, and in the integers that a named contract release would produce. It is a research calculation. It is not a score, a grade or a credit decision, and it never contacts a chain.

| File | Purpose |
|---|---|
| `profiles.mjs` | Rounding rules for v3.3 to v3.7, with source tag and commit |
| `position.mjs` | `reconstruct(snapshot, profile)`: collateral, debt, health factor, bounds when a price is missing |
| `events.mjs` | `scaledBalances(tape)`: balances from an event tape |
| `fixed.mjs` | uint256 arithmetic with an explicit rounding mode |
| `units.mjs` | Token decimals. An inexact conversion needs a rounding mode, or it is refused |
| `comet.mjs` | Compound III: rates, accrual, account, health, borrowing capacity, liquidation |
| `morpho.mjs` | Morpho Blue: accrual with the Taylor series, virtual shares, health, liquidation, bad debt |
| `observed.mjs` | Compound III and Morpho Blue when reads failed, are old or come from different blocks. Several positions |
| `morpho-oracle.mjs` | The composed price of a Morpho Blue market, and the precision it loses |
| `versions.mjs` | Releases with a reference, and those without one |
| `boundary.mjs` | `liquidationPrice(...)`: the exact price at which a verdict changes |

## The release matters

| Release | Balance × index | Debt value | Threshold |
|---|---|---|---|
| v3.3, v3.4 | half up | rounded down | average, truncated to a basis point |
| v3.5 to v3.7 | collateral down, debt up | rounded up | full sum, not truncated |

From v3.6, enabled collateral with a zero threshold counts toward total collateral. That changes LTV, not the health factor. Near the boundary, the release alone can flip the liquidation verdict (golden case 006), so `reconstruct` refuses to run without a profile.

A health factor of exactly 1 is not liquidatable. A missing, stale, future or non-positive price makes the account `undetermined`, with a bound when one side is still known. A bound settles the liquidation verdict only when rounding in that release could not reverse it.

## Compound III and Morpho Blue

Each module exports `METHOD` with units, rounding, assumptions and the exact source.

- **Compound III** rounds every division down, the debt too. `isLiquidatable` reads the stored index and `absorb` adds interest first, so the two can disagree. The asset limit is 24 in the source read here.
- **Morpho Blue** rounds debt up and adds interest before every decision. A health factor from stored totals is too high: see [the findings](../../../docs/network-coverage/findings.md).
- **`liquidationPrice`** starts at a price of 1. Give `{ lowest: 0n }` for Morpho Blue, which accepts a price of 0. Without it, a Morpho position that breaks only at 0 gives `{ at: null }`. It needs a verdict that changes once as the price falls. That does not hold for Aave up to v3.4, where more collateral can make an account liquidatable.

## When a read fails

An unread value is never zero, and it is not always a reason to say nothing. `observed.mjs` gives a verdict only when no possible value of the unread fields could change it.

| Unread | Still certain |
|---|---|
| One collateral, or the list of collateral | No liquidation, when the collateral that was read covers the debt alone |
| Borrow index (Compound III) | Liquidation, when the principal alone is too much. An index is never below one |
| Rate or last accrual (Morpho Blue) | Liquidation, when the debt without interest is too much |
| Price of worthless or absent collateral | Everything |
| Price in Morpho Blue | Nothing about safety, because that contract accepts a price of zero. Compound III refuses one |
| Debt | Nothing, except when the debt was read as zero |

- **Old prices.** Neither contract checks the age of a price, so there are two verdicts: `contract` uses the price, `current` counts it as unread.
- **One block.** A value from another block counts as unread.
- **Several markets.** `positions()` needs to know which markets were asked. One that did not answer makes "no breach" impossible.
- **Changes.** `change()` refuses to compare two results unless both are exact, so a failed read cannot look like a fall.

The website's alert check has the opposite behaviour: see [the findings](../../../docs/network-coverage/findings.md).

## Evidence

- `test/domain/lending/markets_reference.py`: a second implementation for Compound III and Morpho. Both agree on 4,000 generated cases, and on about 1,000 oracle prices.
- `test/domain/lending/observed.test.mjs`: for 3,000 positions with unread fields, every combination of extreme values goes into the full reference. A verdict holds in all of them, and a withheld one has both outcomes among them.

- `test/domain/lending/golden.v1.json`: 18 hand-derived cases, committed before the implementation and before the website adapter was opened. Case 009 was wrong and is corrected; its `errata` entry records the change.
- `test/domain/lending/reference.py`: a second implementation on Python fractions. Both agree on 2,090 jobs.
- `test/domain/lending/upstream/compare.mjs`: comparison with the pinned website.

## Comparison with the website

```
DSI_WEBSITE_REPO=DIR node test/domain/lending/upstream/compare.mjs
```

This is the first comparison, with an older website revision. For the current state see [the findings](../../../docs/network-coverage/findings.md).

It reads Git objects at `a76ae67c40f6171a22bb0bbcb54da8df5bf349c5`, checks ten SHA-256 digests and stops on drift. The website modules run in a separate process that cannot write files, start processes, see environment variables or open connections. Each divergence must equal what a named rule predicts, or the run fails. Exit 2 means that the comparison did not run.

Seed 20261224, 2,000 generated cases per area. The lending cases sit on the liquidation boundary on purpose, so **their rates are not expected product rates**.

| Website module | Divergence | Cases of 2,000 |
|---|---|---|
| `lending/aave-replay.js` | Uses the rounding of v3.4 and earlier. The eligibility verdict differs from v3.7 | 654 (of 2,018) |
| | Averages in enabled collateral with a zero threshold, which v3.3 to v3.5 leave out. The verdict differs from v3.3 | 202 (of 2,018) |
| | Its manifest has no price time, so an old price cannot be refused (a format limit) | 1 golden case |
| | Reports a debt that rounds to zero as no debt | 1 golden case |
| `position-math.js` | Uses the rounding of v3.4 and earlier. The verdict differs from v3.7 | 231 |
| `chain/fork-recovery.js` | `classifyFork` returns `none` when the new header has the same or a lower height than the stored tip and every block it compares matches | 251, of which 115 replace a finalized block |
| `ingest-contract.js` | Restatements have no source revision, so a late older one becomes current. A redelivered page is recognised and dropped | 779 |
| Network admission record | None | 0 of 9 |

Smallest fork example: stored blocks 100, 101 and 102, finalized height 102, and a new block 102 with a different hash on parent 101. The scan starts below the new height, finds block 101 equal and returns `none`. `ingest-outbox.js` names this function as the route for exactly that signal.

These modules are read as code. Whether a live route uses each result was not traced. The website's own rules are deliberate in places, so each row is a question for its owners, not a verdict.

## Limits

- Aave v2, Aave v4, Compound v2 and the older Compound III with 15 assets are not covered. `methodFor()` refuses them.
- `morpho-oracle.mjs` covers one oracle contract. A market can use any other.
- Releases v3.3 to v3.5 test the base threshold before the efficiency-mode threshold. A resolved leg cannot express a zero base with a non-zero mode threshold, so such an account must be excluded.
- Efficiency modes, isolation mode and siloed borrowing must be resolved into each leg first.
- Contract source was read, not executed. No fork test was run.
- Fixtures are synthetic. No real account was reconstructed.
- `src/domain/risk/mechanics/deployment.mjs` picks a calculation from a #19 dossier. Only a synthetic dossier exists so far.

Exact revision, commands and counts: [last recorded run](../replay/README.md#last-recorded-run).

Rollback: revert the pull request that added a change. To take the whole module out, see [what has to go with it](../replay/README.md#taking-a-module-out).
