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
| `scenario.mjs` | Reproducible scenario records; sensitivity |

## When there is no number

| Situation | Result |
|---|---|
| Too few observations in the tail | Abstains; gives the worst loss seen, labelled as a lower bound |
| Unknown dependence | Correlation range −1 to 1, and sharp bounds on joint events |
| Cascade or clearing not settled at the limit, or no bid left for held collateral | A range |
| Two perfectly collinear samples | The full range |
| Constant price | `degenerate`: a frozen feed looks the same |
| Gaps in a price series | No return across the gap; drawdown is "at least" |
| Priors that disagree, or too little data to move them | An abstention with a credible interval |
| Simulation that misses its closed form, or has under 30 events | Abstains |

`cascade` keeps three amounts apart: debt that became eligible, debt actually repaid, and debt left without backing. Bids are one shared pool, used once. `lookThrough` counts a reserve once when the evidence marks it as a reserve.

## Evidence

- Clearing agrees with a Python program that tries every default set, on 400 random networks.
- Estimators agree with the Python standard library on 40 random series. Quantile interval ranks, backtests, correlation intervals and change points agree on 12 more, and event-rate intervals agree with a numerical integral.
- Conservation of collateral, debt and bids holds on 400 random cascades.
- The level-change test keeps its false-positive rate at or below 10% at a nominal 5%, over 200 null series.

## Limits

- Cascades assume that bids are not refilled and that liquidators need break-even. Real liquidators differ.
- Clearing has no default costs, so it understates losses where default is expensive.
- `governance.capture` has no calculator: no defensible population or outcome exists.
- A reserve that is not marked as one cannot be recognised and is counted again.
- The anomaly level is approximate, and needs at least 100 reference points.
- The replay contract of #25 expects a `score` and a `grade`. These modules produce neither, so they are not registered there.
- Nothing was calibrated on real data. Issue #25 owns validation.

Rollback: remove this directory and `test/domain/risk/`.
