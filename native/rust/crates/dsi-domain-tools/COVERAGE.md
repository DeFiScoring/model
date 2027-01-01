# What the calculations cover

For [#215](https://github.com/DeFiScoring/model/issues/215) and [#228](https://github.com/DeFiScoring/model/issues/228). One row for each method of `dsi-domain-tools`, and after that everything that has no method. `tests/coverage.rs` fails when a method, a version, a reference or a gap is missing here.

An independent check is an agreement on synthetic cases. It is no qualification, and no network or protocol is admitted by this page. A number after a reference counts the cases that run through the tool in every test run. `by hand` means that the expected value was worked out from the rule and not taken from the engine.

## Lending

| Method | Version | Rule read in | Not covered | No whole number when | Independent check |
|---|---|---|---|---|---|
| `lending.aave.accounts` | 1 | v3.3.0 to v3.7.0 of aave-v3-origin | Efficiency and isolation mode, siloed borrowing, v2 and v4 | A price that is missing, old or zero gives a part | oracle of #125, 94 |
| `lending.aave.seizure` | 2 | v3.3.0 to v3.7.0. v3.7 takes an eight-decimal base currency | Efficiency and isolation modes, share transfers, write-offs and later releases | Missing, zero or stale price evidence, overflow | oracle of #125, 47, for v3.3 and v3.4. Published contract vectors of v3.3 to v3.6, 60 for each. v3.7 is checked against hand-worked cases |
| `lending.aave.rates` | 2 | v3.3.0 to v3.7.0 | Curves that are not the published one, v3.3 reserves without virtual accounting, later releases | Overflow | Published contracts of v3.3 to v3.6, 60 for each. The v3.7 source uses the same calculations, and the same hand-worked rate cases pass |
| `lending.aave.interest` | 1 | v3.3.0 to v3.7.0 | A rate that changes within the period | Overflow | Published contracts of v3.3 to v3.6, 60 for each, and by hand |
| `lending.comet.account` | 1 | compound-finance/comet `f766f515`, extended asset list | The older release with 15 assets | Zero price, overflow | oracle of #125, 47 |
| `lending.comet.accrue` | 1 | compound-finance/comet `f766f515` | Changes of the curves within the period | Overflow | oracle of #125, 47 |
| `lending.comet.rates` | 1 | compound-finance/comet `f766f515` | Rewards | Overflow | by hand |
| `lending.comet.first_safe_price` | 1 | compound-finance/comet `f766f515` | More than one asset | No price is high enough | oracle of #125, 47 |
| `lending.comet.quote` | 1 | compound-finance/comet `f766f515` | Whether the protocol has the collateral | Zero price | oracle of #125, 47 |
| `lending.morpho.position` | 1 | morpho-blue 1.0.0 | Interest models: the rate is an input | Overflow | oracle of #125, 46 |
| `lending.morpho.liquidate` | 1 | morpho-blue 1.0.0 | What a callback of the liquidator does | Overflow | oracle of #125, 46 |
| `lending.morpho.oracle_price` | 1 | morpho-blue-oracles `faf932e4` | Other oracle contracts | A feed that was not read, a quote of zero | oracle of #125, 46 |

## Leverage and exposure

| Method | Version | Rule read in | Not covered | No whole number when | Independent check |
|---|---|---|---|---|---|
| `exposure.leverage` | 1 | own definition | Fees and price effects of a loop | - | oracle of #125, 47, and by hand |
| `exposure.recursive_borrowing` | 1 | own definition | Interest, caps, gas, a price that moves while the loop is built, more than 64 rounds | - | by hand, and as a geometric sum |
| `exposure.positions` | 1 | compound-finance/comet `f766f515`, morpho-blue 1.0.0 | Aave accounts, other protocols, positions on more than one chain in one question | A value that was not read, or a place that did not answer, gives a part with bounds | Recorded answers of the old code, 27 |
| `exposure.liquidation_price` | 1 | own definition | Contract rounding, a move of more than one price | Any missing price | oracle of #125, 47, and by hand |
| `exposure.loan_to_value` | 1 | own definition | - | - | Python of #112, 60 |
| `exposure.borrow_capacity` | 1 | own definition | Caps, isolation mode | - | Python of #112, 60 |
| `exposure.factor_loss` | 1 | own definition | Estimated correlation: the factors are stated | - | Python of #112, 60 |
| `exposure.look_through` | 1 | own definition | Reserves that nobody marked as such | A wrapper that nothing explains fully gives a part (`backing_not_explained`) | oracle of #125, 47 |
| `exposure.concentration` | 1 | own definition | - | Nothing held. An unknown owner gives a part with a range (`owners_not_known`) | oracle of #125, 47, together with the one above |
| `exposure.reuse` | 1 | own definition | - | Unknown backing gives a part | by hand |
| `exposure.common_oracle` | 1 | own definition | - | An unknown upstream gives a part | by hand |
| `exposure.dependency` | 1 | own definition | Links that nobody listed | A list that is not complete gives a part | Python of #112, 60 |

## Liquidity, vaults and bridges

| Method | Version | Rule read in | Not covered | No whole number when | Independent check |
|---|---|---|---|---|---|
| `liquidity.constant_product` | 1 | uniswap/v2-core | Other fees, tokens with a transfer fee | Overflow | Python of #112, 60 |
| `liquidity.exact_output` | 1 | uniswap/v2-core | The same | Overflow | Python of #112, 60 |
| `liquidity.pool_shares` | 1 | uniswap/v2-core | The protocol fee | Overflow | Python of #112, 60 deposits. Withdrawals by hand |
| `liquidity.against_holding` | 1 | uniswap/v2-core | Fees outside the pool | Nothing held at the start | by hand |
| `liquidity.reserve_value` | 1 | uniswap/v2-core | Pools with another curve | - | by hand |
| `liquidity.stable_swap` | 1 | curve-contract `574f4402` | A ramp of the amplification, crypto pools | Overflow | Python of #112, 60, within the last units of the iteration |
| `liquidity.range_position` | 1 | uniswap/v3-core `5ea68a77` | Swaps across ticks, fees that were not collected, hooks of v4 | Overflow | Python of #112, 60 |
| `liquidity.depth` | 1 | own definition | Bids that nobody recorded | No bid recorded. Too few bids give a part (`book_exhausted`) | by hand |
| `liquidity.withdrawal_queue` | 1 | lidofinance/core `7f496389` | Several rates in one batch | Overflow | Python of #112, 60 |
| `shares.vault` | 1 | OpenZeppelin 5.4.0 (ERC-4626) | Performance fees | Overflow | Python of #112, 60, and by hand |
| `shares.vault_with_fees` | 1 | openzeppelin-contracts `c64a1edb`, example | Fees that stay in the vault | Overflow | Python of #112, 60, and by hand |
| `shares.staking` | 1 | lidofinance/core `7f496389` | A loss that is not reported yet | Overflow | Python of #112, 60 |
| `bridge.reconcile` | 1 | own definition, lock and mint | Burn and mint, liquidity networks, the exit window of a rollup | Messages that contradict each other give a part | by hand |

## Prices

| Method | Version | Rule read in | Not covered | No whole number when | Independent check |
|---|---|---|---|---|---|
| `oracle.reading` | 1 | own definition | Whether a feed is honest | No round yet. An old or invalid price gives a part | by hand |
| `oracle.composed` | 1 | own definition | The same | One part without a usable price. With an old one the state is `partial` | by hand |
| `oracle.deviation` | 1 | own definition | Which feed is right. Prices of different pairs | Fewer than two usable prices. One that is left out, or an unknown upstream, gives a part. A question with only one feed is wrong in itself (`bad_feeds`) | by hand |

## Stress scenarios

| Method | Version | Rule read in | Not covered | No whole number when | Independent check |
|---|---|---|---|---|---|
| `stress.liquidation_cascade` | 1 | own definition | Behaviour outside the stated rule | `not_converged` and `shortfall_is_a_range` give a part | oracle of #125, 46. Weaker evidence: that reference was not written blind |
| `stress.forced_selling` | 1 | own definition | More than one asset | `book_exhausted` and `not_converged` give a part | oracle of #125, 46, and by hand |
| `stress.clearing` | 1 | own definition (Eisenberg and Noe) | Costs of a default, several dates | No single solution | Python of #112, 60 |
| `stress.redemption_run` | 1 | own definition | - | - | Python of #112, 60 |
| `stress.stablecoin_backing` | 1 | own definition | Coins that back themselves, coins with debt auctions | A reserve that nobody checked gives a part with a range (`reserves_not_verified`) | by hand |
| `stress.peg_module` | 1 | dss-psm `7d717d88` | The debt ceiling | Overflow | Python of #112, 60 |

## Chains

| Method | Version | Rule read in | Not covered | No whole number when | Independent check |
|---|---|---|---|---|---|
| `chain.finality` | 1 | The rules that `dsi-chain` records for each network | Other networks | `finality_unknown` gives a part | by hand |
| `chain.replay` | 1 | The same | Transactions are not executed | Gaps and blocks deeper than the limit give a part | Recorded tapes of the old code, also with a restart in the middle |
| `chain.completeness` | 1 | The same | - | A gap or a broken link gives a part | by hand |
| `chain.providers` | 1 | The same | Whether two providers share an owner that nobody stated | Too few independent providers, or a contradiction, gives a part | by hand |

## Assurance and governance

| Method | Version | Rule read in | Not covered | No whole number when | Independent check |
|---|---|---|---|---|---|
| `assurance.claim` | 2 | own definition | Applicability within the stated scope. Optional withdrawal evidence and a deployment-bound governance proposal timeline | `claim_unknown` abstains. Missing comparisons or a withdrawal under an otherwise applicable claim yield a partial result. The timeline reports its own evidence standing | Recorded legacy answers and independently specified completeness, governance and withdrawal cases |
| `assurance.gaps` | 1 | own definition | The same | - | Recorded answers of the old code |
| `governance.timelock` | 1 | OpenZeppelin 5.4.0 | Other timelocks | - | by hand |
| `governance.exit_window` | 1 | OpenZeppelin 5.4.0, and own definition | Turnout and capture of a vote | An unknown delay gives a part | by hand |

## No method

A question about these is refused (`method_unknown`), and the nearest method is no substitute.

| Mechanics | Why |
|---|---|
| `algorithmic-stablecoin` | The backing is the coin's own market, so no reserve value exists. |
| `balancer-weighted` | Source not read. |
| `burn-and-mint-bridge` | Nothing is locked, so there is nothing to compare claims with. |
| `collateralized-debt-stablecoin` | Liquidation auctions are not modelled. |
| `curve-amplification-ramp` | The amplification is taken as fixed. |
| `curve-crypto-pool` | Another invariant with a moving price scale. |
| `fee-on-transfer-token` | The pool receives less than was sent. |
| `governance-token-vote` | Turnout and capture have no defensible model here. |
| `liquidity-network-bridge` | Claims are met from separate pools. |
| `rebasing-token-in-pool` | The balance changes without a transfer. |
| `rollup-exit-window` | Proof and challenge periods depend on the rollup release. |
| `uniswap-v3-swap` | Swaps across ticks and fee growth are not modelled. Only the holdings of one position are. |
| `uniswap-v4-hooks` | A hook can change every rule of a pool. |
| `vault-performance-fee` | Each vault dilutes its holders in its own way. |
| Aave v2, Aave v4, Compound v2 | The source was not read |
| Compound III with 15 assets | Not compared with the release that was read |
| Volatility, tails, correlation | They are floating point estimates of `dsi-risk`, for the research laboratory and not for this tool |

## Shocks

| Shock | Methods | Limit |
|---|---|---|
| Liquidation | `lending.aave.seizure`, `lending.morpho.liquidate`, `stress.liquidation_cascade`, `stress.forced_selling` | The bids are stated. Nobody forecasts them |
| Oracle failure or delay | `oracle.reading`, `oracle.composed`, `oracle.deviation`, `exposure.common_oracle`, a `frozen` feed in both cascades | - |
| Depeg and run | `stress.stablecoin_backing`, `stress.redemption_run`, `stress.peg_module` | No auction and no algorithmic coin |
| Concentration | `exposure.concentration`, `exposure.look_through` | - |
| Bridge | `bridge.reconcile`, `exposure.dependency` with links of the kind `bridge` | Lock and mint |
| Interest | `lending.aave.rates`, `lending.aave.interest`, `lending.comet.rates`, `lending.comet.accrue`, `lending.morpho.position` | For Morpho the rate is an input |
| Correlated exposure | `exposure.factor_loss`, `exposure.dependency`, `stress.clearing` | The dependence is stated and not estimated |

`dsi-risk` `laboratory` runs nine such stresses on one invented system.

## Networks

`dsi-chain` knows the finality rule of these. Each one is `research_only` here, and the last column is the decision of the product. This tool changes neither.

| Network | Name | Product |
|---|---|---|
| `eip155:1` | Ethereum | candidate-only |
| `bip122:000000000019d6689c085ae165831e93` | Bitcoin | blocked |
| `solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp` | Solana | blocked |
| `eip155:42161` | Arbitrum One | blocked |
| `eip155:10` | OP Mainnet | blocked |
| `eip155:8453` | Base | blocked |
| `eip155:137` | Polygon PoS | blocked |
| `eip155:43114` | Avalanche C-Chain | blocked |
| `eip155:56` | BNB Smart Chain | blocked |
