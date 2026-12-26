# Risk laboratory (#24)

Calculators for testing risk assumptions on synthetic or cleared inputs. There is no score, no grade and no aggregate across methods.

| File | Purpose |
|---|---|
| `catalog.mjs` | 18 methods in 12 categories: units, horizon, population, missingness, uncertainty, assumptions, evidence class, failure conditions, baseline |
| `estimators.mjs` | Volatility, drawdown, historical tail, backtest, correlation, joint bounds, bootstrap |
| `liquidity.mjs` | Executable depth and slippage; constant-product swap |
| `exposure.mjs` | Look-through of wrapped collateral, reused backing, common oracle, concentration |
| `cascade.mjs` | Shock, eligibility, bounded liquidation, depth loss, shortfall |
| `contagion.mjs` | Clearing payments: exact, and bounded with an iteration limit |
| `hypotheses.mjs` | Level change, anomaly, event rate and simulation, only against a hypothesis declared before the data |
| `mechanics/` | Pools, vaults, staking receipts, stablecoins, bridges, oracles, upgrades, deployments and portfolio ratios |
| `laboratory.mjs` | Nine stresses on one invented lending system, and one shock followed to its lenders |
| `comparison.mjs` | Six stresses on that system, alone and in all 64 combinations |
| `scenario.mjs` | Reproducible scenario records, also for the stresses and their comparison |
| `sensitivity.mjs` | One parameter at a time, and all corners |

## When there is no number

| Situation | Result |
|---|---|
| Too few observations in the tail | Abstains; gives the worst loss seen, labelled as a lower bound |
| Unknown dependence | Correlation range −1 to 1, and sharp bounds on joint events |
| Cascade or clearing not settled at the limit, or bids that are absent or too thin for the collateral that must be sold | A range |
| Two perfectly collinear samples | The full range |
| Constant price | `degenerate`: a frozen feed looks the same |
| Gaps in a price series | No return across the gap; drawdown is "at least" |
| Priors that disagree, or too little data to move them | An abstention with a credible interval |
| Simulation that misses its closed form, or has under 30 events | Abstains |

`cascade` keeps three amounts apart: debt that became eligible, debt actually repaid, and debt left without backing. Bids are one shared pool, used once.

**The shortfall is one number only when the bids are deep enough.** The lower end takes what is left at the best remaining bid. The upper end sells the collateral of everybody who may have to sell into the bids that remain, in the worst order. That is a borrower past the limit at the feed price or at the market price, and one whose collateral would not repay the debt even if nobody else sold. `left_out` counts the others. Each of them could repay alone, and nothing is said about all of them selling at once. Until 26 December the code gave the lower end as the exact figure: with a debt of 900, ten units and one bid for one unit at 100 it said 0, while 800 cannot be recovered.

 `lookThrough` counts a reserve once when the evidence marks it as a reserve.

## Protocol mechanics

`mechanics/methods.mjs` states units, rounding, assumptions, version and source for each calculation. The rules were read from pinned sources and written again. No contract code is copied.

| File | Answers |
|---|---|
| `amm.mjs` | Swap, price impact, pool shares, protocol fee, result against holding, reserve value that a swap cannot raise |
| `stable-pool.mjs` | Invariant, swap and fees of a pool of similar coins. Its virtual price does not show a depeg |
| `range.mjs` | What a position in a price range holds and is worth |
| `shares.mjs` | Vault deposits and redemptions, the donation attack, staking receipts with rewards and slashing |
| `withdrawal.mjs` | Vault fees, cash that is not there, and a queue that carries a loss and gives no gain |
| `dependency.mjs` | Value that rests on one feed, bridge, issuer or admin key, each holding counted once |
| `stablecoin.mjs` | Peg module, backing as a range when a reserve is unverified, a run on reserves |
| `bridge.mjs` | Locked against minted, on its way, unbacked, paid out before final |
| `oracle.mjs` | Age of a reading, a price made of several, accounts that a late price hides |
| `governance.mjs` | State of a scheduled change, whether users can leave before it, and who a new parameter exposes |
| `deployment.mjs` | Which release ran at a block, from a #19 dossier. It refuses when that is unknown or disputed |
| `portfolio.mjs` | Loan to value, borrowing capacity, loss from a shared cause |

**Not covered:** `UNSUPPORTED` in `methods.mjs` names 14 variants, for example swaps across price ranges, hooks, burn-and-mint bridges and token votes. `method()` refuses them.

**Dependencies overlap.** The amounts behind two feeds can be the same holdings, so they must not be added. When the dependencies of a holding are not fully known, each figure is a range.

## Stress laboratory

Every figure comes from an invented system with chosen ranges. It shows how the model reacts. **It is not a likelihood and not a forecast**, and `uncertainty.probability` is always `null`.

| Stress | Parameters, low to high | Base | Range | Strongest |
|---|---|---|---|---|
| Collateral price | fall 10% to 45%, bids lost 0 to 70% | 46,814 | 0 to 467,865 * | bids lost |
| Liquidity | bids lost 0 to 95%, fall 15% to 35% | 79,347 | 884 to 797,216 | bids lost |
| Stablecoin depeg | fall 2% to 30%, bids lost 0 to 90% | 6,040 * | 0 to 248,580 * | fall |
| Stablecoin run | redeemed 5% to 80%, discount 2% to 30% | 0.998 per coin | 0 to 1.013 | redeemed |
| Oracle delay | fall 5% to 40%, 0 to 90% of it shown | 276,000 hidden | 0 to 788,000 | part shown |
| Borrowing rate | 3% to 150% a year, 1 to 60 days | 0 | 0 to 939,918 eligible | rate |
| Shared protocol | pool loses 2% to 60% | 91,500 missed | 0 to 782,774 | pool loss |
| Provider failure | 0 to 2 upstreams fail, fall 10% to 40% | 54,317 * | 0 to 189,995 * | fall |
| Concentration | largest holder 5% to 60%, fall 5% to 30% | 96,396 | 0 to 666,421 * | largest holder |

\* At some points the bids are too thin or absent. There the shortfall is only a range, and the table uses its upper end. **No shortfall in this section, exact or not, covers a sale by the borrowers in `left_out`.** If they all sold at once, more could be lost.

- Total debt is about 1.4 million. Amounts are in the quote currency.
- **Corners can mislead.** For the stablecoin run the lowest value lies inside the range, so the laboratory also evaluates a grid.
- **Stopped feeds can look harmless.** At the base point the shortfall is smaller when feeds stop than when they work, because no liquidation happens and no bids are used. The debt is still there and is exposed to any further fall.

### May losses be added up?

No. `comparison.mjs` puts six stresses on the same system with one measure: debt left without backing. The sizes were chosen, and nothing is said about how often two of them come together.

| Level | All together | Each alone, added up | |
|---|---|---|---|
| Mild | 0 to 12,600 | 0 | Cannot be decided |
| Middle | 34,370 to 276,740 | 35,381 to 38,077 | Cannot be decided |
| Severe | 293,791 to 1,224,539 | 190,925 to 203,225 | At least 44% more together |

At the severe level:

| Pair | Together | Beyond the sum |
|---|---|---|
| Collateral falls, one large borrower | 501,951 | 346,126 more. The large borrower alone costs nothing |
| Collateral falls, both crypto feeds stop | 96,800 to 155,474 | 351 to 59,025 less, while 788,000 of bad debt is hidden |
| Collateral falls, bids disappear | 59,221 to 728,860 | Cannot be decided |

- **A range can still decide.** At the middle level the same pair costs 119,688 to 153,334, and the two losses alone add up to 35,381. So it costs more together, whatever the collateral without bids is worth.
- **The order of importance is not fixed, and often not known.** Alone, the stablecoin fall costs 35,100 to 47,400 and concentration nothing. As the last stress added to all others, neither has a known sign: concentration lies between −591,719 and 1,092,639. 50 of the 64 combinations give only a range at the severe level.
- **Withdrawn.** Earlier versions of this page said that the middle level costs 3% less together, and that concentration costs 161,891 as the last stress. Both rested on the best bid alone.
- **A lower loss is not always better.** A stopped feed prevents sales, so the first measure falls while the hidden debt rises. Both are given.
- **More stresses can cost less.** They share the same bids and the same borrowers, so a loss is not counted twice.
- **Convergence.** Every cascade ends within 17 of its 60 rounds, and 600 rounds give the same result. Grids of 3, 5 and 9 points give the same ranges, except for the stablecoin run (highest 1.011 instead of 1.013 with 3 points).

## Evidence

- Mechanics agree with two Python implementations on 6,400 generated cases (14 kinds), and with hand cases. The stable pool is solved there by halving its equation and agrees to 20 units of 10⁻¹⁸.

- Clearing agrees with a Python program that tries every default set, on 400 random networks.
- Estimators agree with the Python standard library on 40 random series. Quantile interval ranks, backtests, correlation intervals and change points agree on 12 more, and event-rate intervals agree with a numerical integral.
- Conservation of collateral, debt and bids holds on 400 random cascades.
- On 400 more, every order in which the borrowers can sell was tried in plain numbers. Each result lies in the stated range, and for a single seller it is the upper end.
- Old and new code were compared on 20,000 generated cascades. Everything except the shortfall is the same. 6,138 single figures became ranges, 150 of which were an exact 0.
- The level-change test keeps its false-positive rate at or below 10% at a nominal 5%, over 200 null series.

## Limits

- Cascades assume that bids are not refilled and that liquidators need break-even. Real liquidators differ.
- Clearing has no default costs, so it understates losses where default is expensive.
- `governance.capture` has no calculator: no defensible population or outcome exists.
- A reserve that is not marked as one cannot be recognised and is counted again.
- The anomaly level is approximate, and needs at least 100 reference points.
- The replay contract of #25 expects a `score` and a `grade`. These modules produce neither, so they are not registered there.
- Nothing was calibrated on real data. Issue #25 owns validation.

Exact revision, commands and counts: [last recorded run](../replay/README.md#last-recorded-run).

Rollback: revert the pull request that added a change. To take the whole module out, see [what has to go with it](../replay/README.md#taking-a-module-out).
