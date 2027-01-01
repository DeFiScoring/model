# Financial evaluation

This folder holds the port of `src/validation/` and an independent oracle that judges the financial engine of [#112](https://github.com/DeFiScoring/model/issues/112) from outside. The oracle shares no code with that engine. Agreement on these synthetic cases is no qualification, no score and no release.

## Judge an engine

```bash
python3 -m dsi_eval.finance vectors --seed S --count N --out FOLDER
# The engine reads FOLDER/cases.jsonl and writes RESULTS.
python3 -m dsi_eval.finance judge --cases FOLDER/cases.jsonl --results RESULTS
```

`vectors` writes `cases.jsonl` and `expected.jsonl`, and never over an existing file. Give the engine only the first one. Case number `i` depends on the seed and on `i` alone, so equal arguments give equal bytes. `judge` does not read `expected.jsonl`: it computes each expected value again from the input.

Use `--suite seizure-releases` for a separate, balanced stream covering Aave v3.3 through v3.7. The default vector stream retains its existing case IDs and contents.

| Exit code | Meaning |
|---|---|
| 0 | `vectors` wrote the files, or every case agrees |
| 1 | At least one value differs, or an answer cannot be used |
| 2 | An argument or a case file cannot be read |
| 3 | `vectors` would write over a file |
| 4 | The input of a case does not match its digest |
| 5 | Nothing differs, but answers are missing or unsupported |

## Lines

Each file is JSON Lines in UTF-8: one object per line, at most 1 MiB. The order of the lines has no meaning. An unknown schema version is refused.

**`dsi.finance-case/1`**, the input of the engine:

```json
{"schema":"dsi.finance-case/1","id":"measure.leverage/8","family":"measure.leverage","input":{"collateral_value":"65090","debt_value":"0","ltv":"1"},"input_digest":"2960236305afa05c0ddb5d10d61b90a9cc667f6551b48d8482611b416e62e0e9"}
```

`input_digest` is the SHA-256 of the canonical JSON of `input` (sorted keys, no spaces, `dsi_eval.core.canonical`).

**`dsi.finance-result/1`**, the answer of the engine. It has either `output` or `unsupported`, never both:

```json
{"schema":"dsi.finance-result/1","id":"measure.leverage/8","input_digest":"2960…","output":{"status":"ok","value":{"equity":"65090","ltv":"0","leverage":"1","solvent":true,"max_loop_leverage":null}}}
{"schema":"dsi.finance-result/1","id":"aave.seizure/2","input_digest":"6e13…","unsupported":"no seizure in this engine"}
```

The result envelope admits only the schema, case ID, input digest and one
of the two result fields. The judge rejects an extra field even if the
audited output agrees, so an unchecked amount cannot travel with an
agreement result.

**`dsi.finance-expected/1`** has the fields `id`, `input_digest` and `output` of a result. Its `shortfall` has another form, see [the shortfall range](#the-shortfall-range).

`output` is one of:

- `{"status":"ok","value":{…}}`
- `{"status":"unknown","reason":…}`: the input is valid but no number can be given, for example because a price was not read or is zero.
- `{"status":"refused","reason":…}`: the input is not valid.

### Numbers

- An amount that a contract holds is a text with a whole number in its smallest unit: `"115792089237316195423570985008687907853269984665640564039457584007913129639935"`.
- An exact result is a reduced fraction or a whole number as text: `"3/2"`, `"4"`, `"-1/8"`. It is never rounded.
- Inputs that are shares or prices of a scenario can be decimal texts: `"0.85"`.
- JSON numbers appear only for small counts: decimals, basis points, seconds, rounds.
- Texts are compared letter for letter. `"1"`, `1` and `"1.0"` are three different values.

## Families

| Family | Input | Rounding |
|---|---|---|
| `aave.account` | `release`, `as_of`, `max_price_age_seconds`, `base_decimals`, `legs` | By release, table `RULES` in `oracle/aave.py` |
| `aave.seizure` | `release` (v3.3 through v3.7), `base_decimals`, `collateral`, `debt`, `total_debt_base`, `health_factor_wad`, `debt_to_cover` | Release-specific rounding for debt values, repay caps, collateral and protocol fees |
| `comet.account` | `principal`, `borrow_index`, `base`, `assets` | Down; a new principal goes up |
| `comet.accrue` | Principals, indexes, both curves, `seconds` | Down |
| `comet.first_safe_price` | An account with one `asset` | Smallest price that passes |
| `comet.quote` | `asset`, `base`, `storefront_factor`, `amount` | Down |
| `morpho.position` | Market totals, `shares`, `collateral`, `price`, `lltv`, `rate`, `seconds` | Debt up, limit down |
| `morpho.liquidate` | The same and `seized` | As the white paper |
| `morpho.oracle_price` | `base` and `quote`, each with `feeds` | Down |
| `measure.exposure`, `measure.leverage`, `measure.liquidation_price` | Values and thresholds | None, exact |
| `stress.cascade` | `price`, `shock`, `oracle`, `positions`, `bids`, `max_rounds` | None, exact |
| `stress.break_even_cascade` | The same and `bonus`, `close_factor`, `depth_lost`, `min_repay` | None, exact |

In `morpho.oracle_price` a feed is a Chainlink feed, and its answer is an `int256`. An observed answer above 2^255 - 1 is negative for the contract, so it is `refused` with `invalid_price`, on either side and before any other finding. An answer that was not observed is not judged.

The docstring of each file in `oracle/` says where its formulas come from. Generate a few cases to see every field.

Aave seizure expectations use the published liquidation logic for the release under test. V3.5 and v3.6 round debt values and collateral-capped repayment up. V3.7 also floors gross and pre-bonus collateral, rounds the fee on the bonus up, and requires eight decimals for the base currency. [Aave v3.5 source](https://github.com/aave-dao/aave-v3-origin/blob/6138e1fda45884b6547d094a1ddeef43dcab4977/src/contracts/protocol/libraries/logic/LiquidationLogic.sol) · [Aave v3.6 source](https://github.com/aave-dao/aave-v3-origin/blob/5a230ec82fcb10afc7fe7cffa8978752fb17aa2b/src/contracts/protocol/libraries/logic/LiquidationLogic.sol) · [Aave v3.7 source](https://github.com/aave-dao/aave-v3-origin/blob/cff15de6d1271b0c800fc001f4aea4c263e8a597/src/contracts/protocol/libraries/logic/LiquidationLogic.sol)

The two cascades differ on purpose. `stress.cascade` is a textbook rule in which liquidators also sell at a loss. `stress.break_even_cascade` follows the rules of the risk laboratory. It was written from their description, not blind, and is weaker evidence.

### The shortfall range

Changed on 26 December, after pull request 106. **The answer to `stress.break_even_cascade` has one more field, `shortfall`. An engine that does not give it differs.** The cases, their digests and all other families are unchanged, so the schema versions are too.

The engine gives all four parts and nothing else:

```json
"shortfall":{"value":null,"lower":"0","upper":"800","left_out":{"accounts":0,"debt":"0"}}
```

| Part | Meaning | Checked |
|---|---|---|
| `lower` | Unpaid debt when every remaining unit is worth the best remaining bid. Without a bid, only debt without units counts | Equal |
| `upper` | Unpaid debt when everybody who may have to sell sells all units into the remaining bids | Not below the exact worst case. More is allowed and reported |
| `value` | The number, when `lower` and `upper` are equal; otherwise null | Follows from the two ends that the engine gives |
| `left_out` | Borrowers with debt who do not have to sell, and their debt | Equal |

A borrower may have to sell when units × price × threshold is below the debt at the price of the feed or of the market, or when the units, sold alone into the remaining bids, bring less than the debt.

The oracle gives `{"lower","worst_case","left_out"}`. `worst_case` is the exact largest loss over all orders of the sellers. It can be found for up to 12 sellers. With more, `worst_case` is null, `upper` is only checked against `lower`, and the case is `unsupported` with the reason `oracle:more_than_12_sellers`. The generated cases have at most 6 borrowers.

When the state is `not_converged`, the oracle gives null and `value` has to be null. The other parts must be there, and are not judged.

## The judgement

`judge` prints one `dsi.finance-judgement/1` object.

| Field | Meaning |
|---|---|
| `status` | `agrees`, `differs` or `incomplete` |
| `cases`, `agree`, `families` | Case totals and agreement. Each family splits agreement into `ok`, `unknown` and `refused`, and counts `mismatch`, `unsupported`, `missing` and `invalid`. Multiple differing fields in one case count as one mismatch |
| `not_covered` | Families without any case. They were not judged |
| `discrepancies` | `id`, `family`, `field`, `expected`, `got` for every field that differs |
| `missing`, `unsupported` | Cases without a number. They never count as agreement |
| `invalid` | Lines that are no result, two results for one case, answers for another input |
| `unexpected` | Results for cases that do not exist |
| `other_reason` | Both sides withhold the number with the same status and give different nonempty string reasons. This counts as agreement |
| `shortfall_ranges` | How many upper ends are `exact`, `loose` or `not_judged`, and the loosest one as a share of the debt that is left |
| `cases_sha256`, `results_sha256` | Digests of the bytes that were read |

## Installed Rust comparison

Build the release example from the repository root and run the evaluator from `native/python/eval`. Use a fresh `run` directory on each invocation.

```sh
cargo build --manifest-path native/rust/Cargo.toml --release --locked -p dsi-risk --example oracle_answers
cd native/python/eval
engine="$PWD/../../rust/target/release/examples/oracle_answers"
for suite in all seizure-releases; do
  count=15000
  if [ "$suite" = seizure-releases ]; then count=10000; fi
  dest="run/$suite"
  python3 -m dsi_eval.finance vectors --seed session25-independent-v1 --count "$count" --suite "$suite" --out "$dest"
  "$engine" < "$dest/cases.jsonl" > "$dest/results.jsonl"
  python3 -m dsi_eval.finance judge --cases "$dest/cases.jsonl" --results "$dest/results.jsonl" > "$dest/judgement.json"
done
```

The installed example built from `f3f0f17357686b03d8c7d05cbed56c7d9168c20d` agreed on all 25,000 cases. The default run covered 2,000 `aave.account` cases and 1,000 cases in each of the other 13 families. It counted 13,556 `ok`, 1,193 `unknown` and 251 `refused`, including 1,332 equivalent withheld outcomes with different reasons. The supplemental run counted 2,000 `ok` seizure cases per release, including liquidation, dust refusal and healthy outcomes. Each family had zero mismatched, unsupported, missing and invalid cases.

| Suite | Cases SHA-256 | Results SHA-256 |
|---|---|---|
| `all` | `a7689a27d55bff575e18f71e46ac4a9fdc569d32d3c71e3a053391b540643c0f` | `a850e5844ea2e04d69bd1a6930ee024e33c056da5a9ff98d457852b8a98ac518` |
| `seizure-releases` | `b71f03ac7623d8c8b486ed5eb15b250ef79b73f418289aa2e30a4ed0379e9031` | `940f7c811bb3ca77d3eb8d53642e03830d94d7b324585a904e4206bb3996cfdc` |

The Python 3.12.14 judge completed all nine timed runs of the 15,000-case suite on a shared host with a four-CPU quota. This measures the judge reading the cases and installed engine results, including Python startup.

```sh
python3 -m dsi_eval.benchmarks.measure run --runs 3 --timeout 120 \
  --label 'Judge 15,000 financial cases' -- python3 -m dsi_eval.finance judge \
  --cases run/all/cases.jsonl --results run/all/results.jsonl
```

| Concurrent judges | Completed | Wall p50 | Wall p95 | Cases judged/s across runs | Peak RSS per process |
|---|---:|---:|---:|---:|---:|
| 1 | 3 | 7.92 s | 10.52 s | 1,699 | 40.75 MiB |
| 2 | 6 | 10.23 s | 11.40 s | 2,845 | 40.70 MiB |

All runs produced the same judgement digest. The measurement receipt digest was `1df95744d8f3d32e1a6f7b0e7c1b9566a16ee91e9fe5b17a4696aa8417149a2c`.

## Limits

- Aave releases outside v3.3–v3.7 return `unsupported_release`. The seizure fixture describes one call after balances and prices have been obtained, and the portfolio method covers Comet and Morpho. [Portfolio coverage](../coverage/README.md#independent-multi-position-lending-comparison)
- It covers one collateral asset in both cascades, no isolation or efficiency mode, and no interest between two rounds.
- `upstream.py` and `thresholds/product.py` compare with pinned website code. They check its digests here, but the caller has to pass the function that runs it. Without a clone or that function the answer is `unavailable`.
