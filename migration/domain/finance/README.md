# Finance and risk: port record

Issue: #112. Epic: #107. Legacy revision: `6e18a8c988e2a4f3e82999c4239e382057e52034`.

The JavaScript files stay in place until people approve the removal gate. This page maps each one and records every known difference.

Nothing here is a score, a grade, a probability of default or a credit decision. A quantity that nobody can state gives a refusal or an abstention with its reason.

## Vectors

| File | What it holds | Where the answers come from |
|---|---|---|
| `vectors/lending-golden.v1.json` | 18 lending accounts | Worked out by hand before the first implementation. It is the legacy file `golden.v1.json`, unchanged |
| `vectors/markets.v1.jsonl` | 200 cases of Compound III and Morpho Blue | The independent Python reference `markets_reference.py` |
| `vectors/lending.v1.jsonl` | Random calls of every lending module | The legacy code at the revision above |
| `vectors/risk-reference.v1.jsonl` | 924 cases of 17 kinds of calculation | The three independent Python references `reference.py`, `mechanics_reference.py` and `mechanics2_reference.py` |
| `vectors/risk.v1.jsonl` | 1,672 calls of 51 functions, as the legacy tests made them | The legacy code. `refused` is the code of this port, and `legacy` is the old answer where it was not the same |
| `vectors/oracle.v1.jsonl` | 700 cases of 14 families. All have an engine since #228 | The independent Python oracle of #125, seed 1. The cases are from `d8809cda8cd1b028d80404e91c4add6dee89241b`, the answers from `ce805cad6952f8a4ec9dd6d71935237373ecc627` |
| `vectors/aave-contracts.v1.jsonl` | 720 cases: 60 liquidation calls, 60 rate curves and 60 interest factors for each of v3.3 to v3.6 | The published contracts, see [below](#the-published-contracts) |
| `vectors/domain-calls.v1.jsonl`, `domain-answers.v1.jsonl` | 268 questions to `dsi-domain-tools`, at least one for each of its methods, and the answers in the same order | This port. They show a change and prove no number |
| `vectors/dossier-views.v1.jsonl` | 6 whole views of the synthetic Aave dossier, 4 contracts each | The legacy code |

All data is synthetic. A frozen answer of the old code shows that the port agrees with it. It does not show that either one is right. The Python references were written apart from the JavaScript, but by the same earlier sessions. The oracle of #125 is a separate check, see [below](#the-independent-oracle).

## The published contracts

`contract/aave.py` compiles the pinned Aave npm packages and the tagged v3.7 source archive, then asks those contracts in a local virtual machine. It uses the published compiler and checks the digests of the source archives and the compiler. Contract sources are external inputs. The commands are at the top of the file.

- The harness stands in for tokens, prices and the storage of a pool. It has one collateral, one debt and two other balances, indexes of one, and no efficiency or isolation mode.
- On 2026-12-27, seed 1 with 60 cases for each family and release became the vectors above. Seed 27122026 with 1,000 cases each, 12,000 in all, agrees to the last unit and is not stored. `DSI_AAVE_CASES=FILE cargo test -p dsi-domain-tools --test contracts` compares such a file.
- v3.5 rounds the value of a debt up, and the debt that all collateral pays for. When the seizures of v3.4 and v3.5 are asked under the name of the other release, 5 of the 120 stored ones differ, so the vectors notice the wrong rule.
- The frozen npm contract vectors end at v3.6. Regenerating the 180 v3.6 vectors with the updated harness reproduced the frozen records. The v3.7 release comparison uses the tagged source archive as described below.
- The same session wrote the harness and the engine. A second person has to repeat it and read the harness.

## Aave v3.7 seizure quote and reserve rates

The v3.7.0 source at commit `cff15de6d1271b0c800fc001f4aea4c263e8a597`
uses a floor for gross and pre-bonus collateral, a ceiling for the fee and
for the debt paid by fully seized collateral, and a ceiling for the base
value of debt. The cross-price conversion floors before applying the
bonus. The close-factor threshold and dust minimum are fixed at 2,000 and
1,000 whole units of an eight-decimal base currency. The quote refuses
another base precision. Close-factor multiplication still rounds half up.
[LiquidationLogic.sol](https://github.com/aave-dao/aave-v3-origin/blob/cff15de6d1271b0c800fc001f4aea4c263e8a597/src/contracts/protocol/libraries/logic/LiquidationLogic.sol)
[PercentageMath.sol](https://github.com/aave-dao/aave-v3-origin/blob/cff15de6d1271b0c800fc001f4aea4c263e8a597/src/contracts/protocol/libraries/math/PercentageMath.sol)

`lending.aave.seizure` uses method version 2. Its v3.7 answers quote the
amounts before share transfers, treasury fee adjustment and bad-debt
write-offs. Efficiency and isolation modes require other inputs. Older
releases retain their calculation rules. The receipt still requires fresh
and final observed evidence. Callers must pin version 2 to request the
expanded method.

The v3.7 interest-rate strategy removes an unused import from v3.6.
The strategy arithmetic and the three fixed-point operations it calls
(`rayMul`, `rayDiv` and `percentMul`) are unchanged. `lending.aave.rates`
also uses method version 2. Its inputs describe one reserve using the
published curve and virtual balances.
[DefaultReserveInterestRateStrategyV2.sol](https://github.com/aave-dao/aave-v3-origin/blob/cff15de6d1271b0c800fc001f4aea4c263e8a597/src/contracts/misc/DefaultReserveInterestRateStrategyV2.sol)

The independent Python oracle covers v3.3 and v3.4 seizure. The local EVM
comparison for v3.7 used compiler 0.8.27, the release's Shanghai target and
seed 240026. Both Rust profiles agreed with the 600 contract-generated
cases. They include 117 liquidations, 73 dust refusals, 10 healthy
positions, 108 valid rate curves, 92 rate refusals and 200 interest
factors. The vector file SHA-256 was
`5637ae4be47c335d937882fe03f64f2df1c1b7a7ed0d0e9227e00020f120cf89`.
The pinned source archive SHA-256 was
`4d926df5f6fe12100aaa8f26032cfc37026f623f4711ad938e1cedd3466bddf3`.

With the downloads and pinned dependencies listed in `contract/aave.py`
available, run the harness from the model root and pass its vectors to the
existing domain-tool test.

```bash
python3 migration/domain/finance/contract/aave.py --packages PACKAGES --compiler SOLC_JS --release aave-v3.7 --count 200 --seed 240026 > v37-cases.jsonl
# From native/rust, use the absolute path from the previous command.
DSI_AAVE_CASES=/path/to/v37-cases.jsonl cargo test --release --locked --offline -p dsi-domain-tools --test contracts
```

Independent review can repeat the contract comparison using evaluator-controlled cases. Rolling back the earlier v3.7 engine change restores receipt method version 1 for both tools and its v3.7 refusals.

## Source files

| Legacy file in `src/domain/` | Rust |
|---|---|
| `lending/fixed.mjs` | `dsi-finance` `u256`, `interest` |
| `lending/units.mjs` | `dsi-finance` `units` |
| `lending/profiles.mjs`, `versions.mjs` | `dsi-finance` `release` |
| `lending/position.mjs` | `dsi-finance` `position` |
| `lending/events.mjs` | `dsi-finance` `events` |
| `lending/comet.mjs`, `morpho.mjs`, `morpho-oracle.mjs`, `observed.mjs`, `boundary.mjs` | `dsi-finance`, a module of the same name each |
| `risk/scenario.mjs`, `catalog.mjs`, `exposure.mjs`, `laboratory.mjs`, `comparison.mjs`, `contagion.mjs`, `estimators.mjs`, `hypotheses.mjs`, `cascade.mjs`, `liquidity.mjs` | `dsi-risk`, a module of the same name each |
| `risk/mechanics/*.mjs`, 12 files | `dsi-risk` `mechanics`, a module of the same name each |

## Test files

| Legacy file in `test/domain/` | Rust |
|---|---|
| `lending/golden.test.mjs`, `golden.v1.json` | `dsi-finance/tests/vectors.rs` |
| `lending/markets.test.mjs` | `dsi-finance/tests/markets.rs` |
| `lending/observed.test.mjs` | `dsi-finance/tests/readings.rs` |
| `lending/properties.test.mjs` | `dsi-finance/tests/accounts.rs`, `numbers.rs` |
| `lending/reference.py`, `markets_reference.py`, `risk/*_reference.py`, `risk/reference.py` | Kept. They are Python and independent of both versions. Their answers are frozen in the vectors |
| `risk/risk.test.mjs`, `mechanics.test.mjs`, `mechanics2.test.mjs`, `laboratory.test.mjs`, `comparison.test.mjs` | `dsi-risk/tests/figures.rs`, `properties.rs`, `vectors.rs` |
| `lending/upstream/` | **Kept outside Rust**, by a decision of the owner on 2026-12-27. It runs lending modules of the website, in JavaScript, against the reference, and a Rust crate cannot run them. The three files stay where they are. They test the website and the old code, not `dsi-finance`, so they need another home before the old code is removed |

### A calculation without a score

`dsi-risk` `calculation` ports `test/integration/stack/calculation.mjs`, a proposal of #110. It compares a calculation with a separate one, case by case, and refuses a metric or a result that looks like a score, a grade or a rating. `tests/calculation.rs` holds the legacy tests and the scenario `research_without_a_score_is_validated_without_inventing_one`. Three report digests equal the legacy ones. Differences: `sCore`, `pD`, `PDs` and `recommendations` are refused too, an empty assumption is refused, and two methods with one name are not separate. A run that panics is not caught. The first assertion of the scenario is not here, because it is about the validation of scoring models.

## Differences from the legacy code

In each one the port refuses something, gives another reason, or states the same answer in one form.

### Lending

| Input | Legacy | Rust |
|---|---|---|
| A negative amount, or one that is no whole number | A refusal in most places | Cannot be written, or is refused when it is read |
| A sum above 256 bits | A larger number | Refused (`u256_overflow`), as in the contract |
| A decimal text with zeros at its end beyond the decimals of the token | Refused as inexact | Accepted, because the value is exact |
| A decimal text with more than 77 places | Accepted | Refused |
| An event with an unknown field or an empty name | Accepted | Refused (`unknown_field`, `bad_name`) |
| A snapshot without a list of accounts or legs | A plain language error | Refused (`bad_accounts`, `bad_legs`) |
| Both an amount and shares for one Morpho liquidation | Refused | Cannot be written. A size of zero is refused (`one_amount_required`) |
| A Morpho limit of zero, as in an idle market | Refused | Accepted. Nothing can be borrowed there |
| A Morpho loan as large as limit minus debt | Called the capacity | Called the headroom. `borrowable` gives the largest loan that the contract accepts. It can be smaller, because new shares round up |
| A Morpho feed answer above 2^255 - 1 | Accepted | Refused (`invalid_price`), as in the contract |
| A Compound quote at a base price of zero | 0 | Refused (`missing_price`), as in the contract |
| A Compound asset with a scale of zero | A division by zero | Refused (`bad_scale`) |

`liquidation_price` takes the lowest price that the market accepts as a parameter. Pass `LowestPrice::Zero` for Morpho Blue. A Morpho position can break only at a price of 0, and a search from 1 does not find that.

### Risk

| Input | Legacy | Rust |
|---|---|---|
| A field that is missing or that nothing reads | Ignored, or one of several codes | Refused (`malformed_input`) |
| A JSON number where an amount belongs | Accepted | Refused, because a number loses digits |
| An incomplete declaration of a hypothesis | One code for each field | `declaration_incomplete` |
| Two positions with one name | Added up | Refused (`position_listed_twice`) |
| A negative bid | Accepted | Refused |
| A number that is not finite | Accepted in some places | Refused (`finite_number_required`) |
| A network of more than 512 institutions | Not limited | Refused (`too_many_nodes`) |
| Two values for one position | Compared as text | Compared as numbers |
| A vault whose offset is above 18 | `bad_offset` | `malformed_input` |
| A dossier claim without an object | A plain language error, or `undefined` in the answer | A refusal that names the claim |

The confidence level of a tail is shown as an exact fraction. Times have no `.000`. Peg and fee calculations name their inputs in the same way. The names of some refusals differ, and `risk.v1.jsonl` records each of the 72 cases.

`breach.closed_form` can differ in the 12th significant digit, because `libm` and the JavaScript engine round a logarithm differently. That was so in 2 of about 1,000 random cases.

A look through nested vaults now visits each vault once. The legacy walk took a time that doubled with each shared level.

## The independent oracle

Session 06 wrote the oracle of #125 in Python before its author read the old lending and risk code. `dsi-risk/examples/oracle_answers.rs` reads its cases and writes answers. The judge of #125 then calculates each expected value again. The adapter in `dsi-risk/tests/oracle/` only renames fields and does one division, or one step of a price.

| Seed | Cases | Agree | No engine | Different | SHA-256 of the cases | SHA-256 of the answers |
|---|---|---|---|---|---|---|
| 1 | 1,400 | 1,027 | 373 | 0 | `c92c5510d70d5c2af21f432006d0e21e1294820b168d988c057acb7adc2c966c` | `62a78cbfee9b2a061757a71dfac20a4e437d4f50cd39b0696d8aa8b8dc163785` |
| 2 | 7,000 | 5,133 | 1,867 | 0 | `a6d528905b8ccec279d91c3f39a2359077dd21aa8d48c7178f84eee002347bc0` | `98c942ad06a54cd7889ad36431b8fb6e25e84e67346c0aada1b8bcd05165d64b` |
| 3 | 7,000 | 5,133 | 1,867 | 0 | `bd08389fe99652030a3e1337b03e6a1fced53fae3ffebf5bfeccbfd740109a19` | `dfc79135d6a48829eede768c7ca6473a3c9866a97b1ad4e9de1bc661b102944a` |
| 4 | 7,000 | 5,133 | 1,867 | 0 | `75c19733b6456f3120234a4519bf529c082d758736095768eedf239d34bdbaf3` | `6f40397a0c30335de3f7733290aa626371811f086190e6acc66e250928fdc0e5` |
| 5 | 7,000 | 5,133 | 1,867 | 0 | `169d1077822bb6c6fe0039d2805b349e35cc147a278c205fd5a767e7be65f7fd` | `2b84274d9702c9d82ef22d34d6193b4cae62555c45a9980e4f58196046b18f8c` |

- The judge says `incomplete`, not `agrees`, because four families have no engine here: `aave.seizure`, `measure.leverage`, `measure.liquidation_price` and `stress.cascade`. The old code has none for them either. The last one is a textbook rule, where liquidators also sell at a loss.
- The author of the oracle reported three defects of the old code: the Morpho and Compound rows of the table above. They were corrected here before the first run. That run then found a sum that overflowed before a bad factor was seen, which is corrected too. So these seeds are no longer a blind test of those four rules.
- The upper end of a shortfall equals the exact worst order of sales in 1,820 of 1,957 cases, is higher in 106 and was not judged in 31.
- `stress.break_even_cascade` was not written blind and is weaker evidence.

**A blind check.** The session of #125 then ran `dsi-risk` at `f5295485a3504266bd473af2ac33d1a722f2b0ae` on 8 random seeds of 20,000 cases each that this port had not seen. It reports 117,336 that agree, 0 that differ and 42,664 without an engine. The upper end of a shortfall was never below the worst case. During that run one case differed, and there the oracle was wrong: it multiplied the factors of a Morpho price in another order than the contract, so it missed an overflow. The oracle is corrected in `241aa37e05120e97d62b834f0472bf4e2962a719`.

**The sign of a feed answer.** A Chainlink feed answers with an `int256`. An answer above 2^255 - 1 is negative for the contract, and both sides now refuse it as `invalid_price`, before every other reason. Both sides changed at `ce805cad6952f8a4ec9dd6d71935237373ecc627` of #125. Its judge then ran again:

| Seed | Cases | Agree | No engine | Different | SHA-256 of the cases | SHA-256 of the answers |
|---|---|---|---|---|---|---|
| 1 | 1,400 | 1,027 | 373 | 0 | `c92c5510d70d5c2af21f432006d0e21e1294820b168d988c057acb7adc2c966c` | `27e3a93004ef6a19c986056e1895eb3e2d5f1b7ef88d87fe7c36e6fc539f855e` |
| 6 | 20,000 | 14,667 | 5,333 | 0 | `97a5956cdc3a2a7ee7fc10487527fda6fa539f5091eae0ae78329c2248e79be3` | `4932844f988de7613ba3ad6f90ba906cc597797db93777960fc41583e6e853cc` |
| 7 | 20,000 | 14,667 | 5,333 | 0 | `bd7b07ece778a81d2a79d91a348b1acbda92e31385d7a479b2ad8ac763655e7f` | `4c280fac7ebe3f2235f93748a4d30b293e40c37996ac9ef7823d6917ea0de5f6` |

The session of #125 repeated its blind check on `a63e2016c7d9ab9a5fae9e6d5dc8c582e20a330e` with the oracle at `3d89fda`: 160,000 cases, 117,336 agree, 0 differ, 42,664 have no engine. 968 of the cases use the new rule. That session reported these numbers. They were not measured again here.

### The four families that had no engine

[#228](https://github.com/DeFiScoring/model/issues/228) adds an engine for each. The old code has none, so there is nothing to port, and the runs above stay as they were measured. The answers of the ten older families are the same before and after, byte for byte (seed 6, 14,667 cases).

| Family | Rust | Limits |
|---|---|---|
| `aave.seizure` | `dsi-finance` `seizure` | Engine coverage runs from `aave-v3.3` through `aave-v3.7`. The independent Python seizure oracle covers v3.3 and v3.4. The v3.7 path uses eight-decimal base units and pinned release arithmetic. The caller supplies the health factor and total debt, with mode-specific inputs resolved separately. |
| `measure.leverage` | `dsi-risk` `measures` | A definition, and no statement about a contract |
| `measure.liquidation_price` | `dsi-risk` `measures` | The exact price of one asset while all others stay. `dsi-finance` `boundary` is another method: it searches the integers of one market |
| `stress.cascade` | `dsi-risk` `forced_selling` | One asset. Liquidators also sell at a loss. `stress.break_even_cascade` is another rule, in `cascade`, and neither stands in for the other |

The rules come from the docstrings of the oracle and from the release notes that they name. The author of these engines read those docstrings and example cases first. After the first run one cascade differed: collateral that is worth nothing counts as no collateral. For that, and later for the refusals below, the author also read the code of the oracle. So this is agreement with an independently written program, and not a blind test.

| Seed | Cases | Agree | No engine | Different | SHA-256 of the cases | SHA-256 of the answers |
|---|---|---|---|---|---|---|
| 1, before | 1,400 | 1,027 | 373 | 0 | `c92c5510d70d5c2af21f432006d0e21e1294820b168d988c057acb7adc2c966c` | `27e3a93004ef6a19c986056e1895eb3e2d5f1b7ef88d87fe7c36e6fc539f855e` |
| 1 | 1,400 | 1,400 | 0 | 0 | `c92c5510d70d5c2af21f432006d0e21e1294820b168d988c057acb7adc2c966c` | `8fb3adbbb213ea7c53be70fdebe7acb694291802a478e3bdd5cf703197034d09` |
| 6 | 20,000 | 20,000 | 0 | 0 | `97a5956cdc3a2a7ee7fc10487527fda6fa539f5091eae0ae78329c2248e79be3` | `8f999ef45e8b533857453d3e7662fb4dd3e27d87cc507d0f06fb536f291e9455` |
| 7 | 20,000 | 20,000 | 0 | 0 | `bd7b07ece778a81d2a79d91a348b1acbda92e31385d7a479b2ad8ac763655e7f` | `85d4ad9ba77d98caa85255addad99505f0832eae5f4d0b7b898b72493e82e0b3` |
| 3889981313 | 40,000 | 40,000 | 0 | 0 | `4e7be1b1b2ed1b57972d10ad27681fcbdf86d19a3dfd5c9a914c677684bc0750` | `a06927a537aec0c27c0e915805f9e15d36eb9f5855a526b470d212b1d7e51626` |
| 2841887850 | 40,000 | 40,000 | 0 | 0 | `f2f9dc0b3124133545915fef4d854f7eb54fd88347a8bc05a1940232b51a8b6b` | `e02ee7c4b0d31419f69ea5e965947682c1fcc7753039d465edfc0f9ecba584ef` |

**Broken and extreme inputs.** In 36,000 cases of these families one to three fields were changed to zero, the largest number, one more than it, a negative number, null or rubbish. No number differed. In 6 to 7 percent both sides gave no number and called the reason differently. This run found two defects, which are corrected: a seizure did not notice that the value of the collateral overflows when the whole debt may be repaid, where the contract reverts, and a bonus above 100 percent was accepted. Two differences are left on purpose. The cascade refuses a price of zero before the shock, because here zero means that no price was read. It also refuses more than 1,000 rounds.

### Point-in-time lending and bounded stress checks

The base for these checks is `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`. The website reference is read-only at `43438c2c51ea93baa4f95e34c45d653a8e134fe1`. Its recorded compatibility drift includes `worker/lib/loan-health.js`. The calculations use the pinned protocol sources above and synthetic fixtures, including an independently worked health-factor boundary for every supported Aave profile.

The refreshed website groups accounts by chain and canonical EVM address, and withholds results when chain labels are ambiguous. A domain call binds one chain through its evidence and receives already separated account netting sets. Translating revised product positions into those sets requires a reviewed adapter for the refreshed website revision.

| Method | Verified boundary | Evidence and limits |
|---|---|---|
| Aave fixed account | Disabled collateral and zero balances are excluded before valuation. A counted leg with a zero price is refused. At 100 collateral, 80% threshold and 80 debt, health is exactly one. A one-unit loss crosses the boundary. | All five Aave release profiles. Each wallet remains a separate netting set. The snapshot can still contain distinct legs with the same asset label. |
| Deployment-to-method lookup | Implementation and release claims must both cover the requested block. End blocks and review expiries are exclusive. Future, withdrawn, conflicting and cross-network evidence cannot select a method. The answer intersects the windows of agreeing claims. | Claim dates and the implementation entity are required for non-synthetic views. The lookup selects a calculation from dossier evidence. Deployed bytecode verification and admission remain separate. |
| Exact leverage and liquidation price | Assets over positive equity and the price of one collateral leg with the other prices held constant use exact fractions. The market-specific first-safe-integer search remains available. | Independent oracle compares the definitions. The returned hypothetical price has the caller's quote unit. |
| Aave seizure | The release rules determine close factor, debt and collateral caps, fees, dust and smallest-unit rounding. | The pinned v3.7 liquidation source was checked at `cff15de6d1271b0c800fc001f4aea4c263e8a597`. It supports a quote about the specified input. Reserve flags, grace periods, share settlement and deployed status require additional verified state. |
| Loss-taking and break-even cascades | Both accept 1 through 1,000 rounds. A stop inside that range preserves the explicit nonconvergence outcome and its bounds. A larger requested limit is refused. | The two-asset break-even fixture repays 80 and 96 across two rounds while consuming all 5/2 units of shared bid depth. It leaves 14 out of 190 debt. At a two-round limit, the result reports a shortfall range of 0 through 14. |

Use the crate tests and the independent finance judge to repeat the checks. The Rust adapter reads the case inputs. The judge recomputes the expected values from those cases and compares them with the Rust results. Its Python expected-output generator and rules belong to the independent evaluation workstream.

```bash
# From native/rust
cargo test --locked --offline -p dsi-finance -p dsi-risk -p dsi-domain-tools --no-fail-fast
cargo test --release --locked --offline -p dsi-finance -p dsi-risk -p dsi-domain-tools --no-fail-fast
cargo clippy --locked --offline -p dsi-finance -p dsi-risk --all-targets -- -D warnings
cargo build --release --locked --offline -p dsi-finance -p dsi-risk --example oracle_answers --example lending_load --example risk_load

# From native/python/eval
python3 -m dsi_eval.finance vectors --seed 240025 --count 14000 --out FINANCE_CASES
../../rust/target/release/examples/oracle_answers < FINANCE_CASES/cases.jsonl > results.jsonl
python3 -m dsi_eval.finance judge --cases FINANCE_CASES/cases.jsonl --results results.jsonl
```

Independent review can rerun the documented seed and use fresh evaluator-controlled inputs. The Python seizure oracle still covers v3.3 and v3.4. The local EVM supplies release-specific evidence for the later versions. This change uses no persisted runtime state or schema migration. To roll back, restore the previous build and keep any result that depends on a superseded method or uncertain deployment out of subsequent analysis.

The independent judge agreed on 14,000 cases across all 14 families, with zero missing results, unsupported cases or discrepancies. The base and candidate output files were byte-identical. The four families from #228 accounted for 934 seizure cases and 933 cases each for leverage, liquidation price and forced selling. The judge treated 1,267 different refusal reason strings as equivalent. For the break-even shortfall it checked 861 exact ranges and 54 conservative upper bounds. The judge left 18 bounds unjudged under its convergence rules. The case SHA-256 was `5e32a134e57180fe80d348ef2b01f50232b5f34c6a13dbac9a60905fdff26783`. The engine output SHA-256 was `a04229428371553d50c79b6a43fbd66fa70869646c535dc4a51bf2c5ffff7203`.

The independent portfolio evaluator also exercised the candidate's installed `answer_pack` via the typed receipt boundary. It counted nine calculated, seven partial, ten refused and one unsupported case, with zero incorrect or unrun cases. Position-level agreement covered 520 Comet and 517 Morpho entries. The standalone installed-portfolio test passed. The report retains the evaluator fixture revision `1d7a4b12f8fe32fd9fbdee9d06f9f974eedc862d`. The candidate executable was pinned separately by SHA-256 `b430dcb0de5ca72b443db71f96892e57ee0ad63b5f638d1e2f21260b5adb9419`. Run the portfolio checks as documented in the [independent evaluator guide](../../../native/python/eval/dsi_eval/coverage/README.md).

The locked website comparison used commit `d740b7258cf955ba16dcd1bbd9726634cf62a8a4` and 4,003 Comet and Morpho calculation rows. Its digest was `34c49bd8e82622d30b2724a2659a91d6b1d04b264aa9892a93da647e5102653f`, the recorded value, with zero changed rows or unexplained boundary cases. The later website compatibility drift and the locked comparison refer to different revisions.

The matched load replay used Rust 1.97.0 release builds on Linux x86-64, seed `240024`, and the same input files on both revisions. The lending runs used `lending_load generate 200 240024` and 400 snapshots at the second size. The risk runs used `risk_load generate 1000 240024 20` and 2,000 jobs per family at the second size. Replay each file through the matching example's `run` command.

| Workload | Base units/s | Candidate units/s | Base p50/p95 µs | Candidate p50/p95 µs | Base/candidate peak RSS KiB |
|---|---:|---:|---:|---:|---:|
| 20,000 accounts | 2,096 | 3,393 | 40,390 / 108,866 | 22,920 / 67,866 | 4,960 / 4,948 |
| 40,000 accounts | 3,954 | 3,434 | 18,703 / 61,808 | 17,377 / 80,026 | 4,936 / 4,952 |
| 1,000 cascade jobs | 178 | 162 | 1,778 / 24,594 | 1,791 / 25,625 | 4,196 / 4,196 |
| 2,000 cascade jobs | 178 | 205 | 1,836 / 24,720 | 1,612 / 23,618 | 4,300 / 4,304 |

Lending latency is for one 100-account snapshot. Risk latency is for one 20-account cascade. The observations describe single runs on a shared runner under concurrent verification load. Throughput changes need an isolated repeat. Both builds returned the same output digests at each size: lending `08439dfa7621c88c2b753402f85c2889c8d7f2f441faaf3bee8621e9809f05ee` and `48ffeb97cb31a22ade4073d789b578f58ad731ee606e790342d06e7d75cf4962`, risk `cbb4748a918c0c2ae9a956a74c83f31da21045ff6e950af21036a866afa7925d` and `21ad2f424e27ea6e1a2354cfa2b654dfaf4a88001bf238bdca61dda0f48ad78f`.

## Portfolio evidence and sensitivity

`exposure.positions` treats portfolio searches and individual readings as separate records.
Each calculation requires evidence pinned to the portfolio's claimed block. A missing block
or evidence across different heights gives an explicit abstention. The shared call checker
continues to reject evidence from another chain and to abstain on conflicting hashes or
unconfirmed blocks. A fresh block observation can still contain an old oracle price.
The current verdict applies the smaller of the call and input price-age limits. The contract
verdict retains an observed stale price when the named contract would still read it.

A blank search name or repeated search for the same venue is refused. Named unanswered
venues remain visible alongside any confirmed breach. The receipt only covers its stated
search and supported Compound III and Morpho Blue methods. It keeps each position's collateral
and debt in its own liquidation set. Correlated oracle groups count a position once per upstream
and refuse negative gross values or two holders for the same position identity.

The Aave fixed-point API checks counted token units, indices, liquidation thresholds and
loan-to-value limits before doing arithmetic. The mixed-decimal fixture uses two synthetic
collaterals and a six-decimal debt. Reducing either collateral price alone leaves the account
healthy. The prices 120 and 45 place it exactly at the `1` health boundary. Reducing the second
price to 44 moves the exact health ratio to `124/125` and the contract verdict to eligible.
The same fixture verifies that the v3.7 borrowing limit is rounded down before subtracting debt.

## Where numbers are not exact

Amounts, prices, thresholds and losses are whole numbers or exact fractions. Floating point is used only for statistics, which have no exact form: volatility, correlation, intervals, p-values and simulated paths. The workspace forbids it elsewhere, and each file that uses it says so at its top. `libm` gives the same bits on every platform.

## Checks

`lending_trace` and `risk_trace` run recorded calls. `lending_load` and `risk_load` measure. Neither the legacy program that made the recordings nor its output is in this repository, except the frozen files above.

| Check | Result on 2026-12-26 |
|---|---|
| 148,400 random lending calls (seeds 1, 2 and 3) against the legacy code, before the three corrections of the oracle | Every answer is the same, byte for byte |
| 51,000 random risk calls (seeds 2 and 3) against the legacy code | The same, except for the differences above |
| 9 stresses and 3 levels of comparison | The same. 0.46 s, legacy 1.65 s |
| 112 questions about 28 whole dossier views | The same. The first version of the port refused every whole view, because it read the address as text. The recorded test calls had left out inputs above 6,000 characters. `dossier-views.v1.jsonl` guards this now |

### Cost

4 cores, release build, one thread. The digest of all answers is the same as with the legacy code at the first size.

| `lending_load` | 20,000 accounts | 40,000 accounts | Legacy, 20,000 |
|---|---|---|---|
| Accounts per second | 23,385 | 24,491 | 6,665 |
| A snapshot of 100 accounts, p50 and p95 | 3.9 and 5.5 ms | 3.9 and 5.2 ms | 13.6 and 20.3 ms |
| A snapshot that is refused, p50 and p95 | 0.46 and 0.72 ms | 0.48 and 0.70 ms | not measured |
| Compound III accounts per second | 1,011,844 | 1,108,852 | 666,300 |
| Peak memory | 6.2 MB | 6.2 MB | 163 MB |

| `risk_load`, calls per second, with p50 and p95 in µs | 1,000 of each | 2,000 of each | Legacy, 1,000 |
|---|---|---|---|
| Cascade with 20 accounts | 1,277 (802, 1,102) | 1,206 (827, 1,257) | 612 (1,541, 2,564) |
| Cascade refused at its last account | 17,894 (53, 74) | 16,492 (53, 85) | not measured |
| Clearing of 12 institutions | 3,601 (253, 521) | 3,460 (260, 533) | 1,276 (703, 1,397) |
| Tail of 500 losses | 3,083 (316, 379) | 2,916 (319, 471) | 172 (5,350, 7,416) |
| Volatility of 365 days | 5,225 (183, 229) | 4,870 (189, 284) | 1,503 (572, 1,017) |
| Vault | 77,981 (13, 16) | 71,044 (13, 19) | 25,110 (35, 65) |
| Peak memory | 5.5 MB | 5.6 MB | 119 MB |

A cascade grows with its accounts: 8.2 ms for 200 and 16.9 ms for 400 at the median.

These functions hold no state between two calls. There is nothing to restore after a crash, and a caller cancels by not making the next call.

Another program used the machine during these runs, for both versions. On 2026-12-27, with less load, the port rebuilt 26,521 and 26,458 lending accounts per second at the two sizes, and 1,310 and 1,309 cascades.

### Mutation

`cargo-mutants` 27.1.0 changed `dsi-finance` in 521 places. 456 were caught, 41 did not compile, 3 ran out of time and 21 were not caught. Four of these swap `|` for `^` on bits that never overlap, and one repeats a filter that comes again later, so no input can show them. New tests cover the others. After the corrections of the oracle, 85 changes of the Compound III, Morpho Blue and account functions were tried: 84 caught, 1 did not compile.

`dsi-risk` was changed in 1,682 places: 1,341 were caught, 228 did not compile, 12 ran out of time and 101 were not caught. New tests cover 68 of these gaps. They include a composed price with a feed at zero, bootstrap blocks that start at every place with the same chance, and a correlation of large numbers. Three more were in a condition of the stress lab that was always true. It was removed. The changes that were not caught, and all code that came later, were tried again. Of the 1,746 changes that the present code allows, 1,479 are caught, 231 do not compile, 6 run out of time and 30 are not caught.

The 30 that are not caught were read one by one:

- 27 cannot change a result by more than rounding. They compare with `<=` in place of `<` where both ways give the same number, stop a series or a search a little earlier or later, square a sign away, visit a row that is replaced anyway, or skip a sale of nothing.
- Three are not reachable from the listed stresses. A cascade there always ends within 60 rounds, so the guard for one that does not end is not shown to work. No listed stress has its lowest point inside its ranges, and the only range of whole numbers starts at 0.

Changes that ran out of time make a loop endless or very slow.

## Limits

- Contract source was read and not executed. No fork test was run, and no real account was rebuilt.
- Aave v2, Aave v4, Compound v2 and the older Compound III with 15 assets are refused.
- Efficiency modes, isolation mode and siloed borrowing must be resolved into each leg first.
- `mechanics::deployment` finds a calculation from a dossier view. Only a synthetic dossier exists.
- A stress says what follows from its stated numbers. It gives no probability for them.
