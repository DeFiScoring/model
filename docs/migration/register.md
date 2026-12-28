# What is left of the JavaScript version

`python3 migration/register.py --write` makes this file from the claims in [`migration/parity`](../../migration/parity/README.md) and the source. Do not edit it.
It was made from the files after commit `afca72dd621b50c3036e5c2c1339031259c10b7d`. Nothing checks its age, so run the command again before you use it.
It lists tracked JavaScript and the Node files of the repository. It approves nothing: [the guide](README.md#remove-javascript) says what comes before a removal.

| Use | Files | Meaning |
|---|---|---|
| active | 6 | No recorded replacement. The JavaScript version is the only one |
| deprecated | 282 | Replaced. Only the old command line and the old tests still load it |
| compatibility | 115 | Replaced. A native test or tool names it, and compares with it in a separate checkout of the frozen version |
| test | 187 | A test, or a tool that a person starts by hand. Its native tests are recorded |
| fixture | 126 | Input or code that only tests, evaluations and measurements load |
| removable | 0 | Replaced and independently reviewed, and no other file that stays needs it |
| All | 716 | |

All of these files are removed in one step, with `migration/cutover.py`, and never one by one. `Loaded by` shows why: most groups need each other.
It does not show a load through a computed name. The old command line loads every `command.mjs` that way.

## Groups

A group is one claim, with its number in the file of its issue. `.0` holds the files without a claim.

### 108.1, [#108](https://github.com/DeFiScoring/model/issues/108): ported, 3 files

- **deprecated:** `src/contracts/command.mjs`
- **compatibility:** `src/contracts/index.mjs`
- **test:** `test/contracts/contracts.test.mjs`
- Replaced by: `native/rust/crates/dsi-contracts/src/contract.rs`, `native/rust/crates/dsi-contracts/src/schema.rs`, `native/rust/crates/dsi-cli/src/contract.rs`
- Shown by: `native/rust/crates/dsi-contracts/tests/vectors.rs`, `native/rust/crates/dsi-contracts/tests/schema.rs`, `migration/contracts/differential.py`
- Differences: 1, see `migration/parity/108.json`
- Loaded by: 109.2, 110.6, 110.7, 113.2, 113.6, 113.10, 114.1, 114.2, 115.2, 116.1, 117.3, 117.4, 117.5, 118.2, 118.3, 118.5, 119.1, 119.2, 119.3, 121.1, 121.5, 121.6, 122.1, 122.2, 122.4, 123.1, 123.2, 123.4, 123.6, 124.1
- Missing: An independent review of the native files and tests.

### 108.2, [#108](https://github.com/DeFiScoring/model/issues/108): ported, 4 files

- **deprecated:** `src/lib/errors.mjs`, `src/lib/state-dir.mjs`
- **compatibility:** `src/lib/canonical.mjs`
- **test:** `test/lib/lib.test.mjs`
- Replaced by: `native/rust/crates/dsi-contracts/src/canonical.rs`, `native/rust/crates/dsi-contracts/src/json.rs`, `native/rust/crates/dsi-contracts/src/error.rs`, `native/rust/crates/dsi-contracts/src/state.rs`
- Shown by: `native/rust/crates/dsi-contracts/tests/vectors.rs`, `native/rust/crates/dsi-contracts/tests/state.rs`, `migration/contracts/differential.py`
- Differences: 2, see `migration/parity/108.json`
- Loaded by: 108.1, 109.1, 109.2, 109.4, 109.5, 110.1, 110.3, 110.6, 110.7, 111.0, 111.1, 111.5, 112.0, 113.2, 113.8, 113.9, 113.10, 113.11, 114.1, 114.2, 114.3, 115.1, 115.2, 116.1, 117.1, 117.3, 117.4, 117.5, 118.1, 118.2, 118.3, 118.5, 119.1, 119.2, 119.3, 119.4, 121.1, 121.3, 121.5, 121.6, 122.1, 122.2, 122.3, 122.4, 122.5, 123.1, 123.2, 123.4, 123.5, 123.6, 123.7, 123.8, 125.1, 125.2, 125.3, 125.4, 125.7, 126.1, 126.2, 126.3
- Missing: An independent review of the native files and tests.

### 109.1, [#109](https://github.com/DeFiScoring/model/issues/109): ported, 2 files

- **deprecated:** `src/git/objects.mjs`
- **test:** `test/git/objects.test.mjs`
- Replaced by: `native/rust/crates/dsi-git/src/`
- Shown by: `native/rust/crates/dsi-git/tests/objects.rs`
- Loaded by: 109.2, 109.4, 110.6, 112.0, 118.2, 119.1, 119.2, 121.1, 121.4, 122.1, 123.1, 123.4, 124.1, 125.3
- Missing: An independent review of the native files and tests.

### 109.2, [#109](https://github.com/DeFiScoring/model/issues/109): ported, 5 files

- **deprecated:** `src/compat/command.mjs`, `src/compat/lock.mjs`, `src/compat/render.mjs`
- **compatibility:** `src/compat/gate.mjs`
- **test:** `test/compat/lock.test.mjs`
- Replaced by: `native/rust/crates/dsi-compat/src/`, `native/rust/crates/dsi-cli/src/compat.rs`
- Shown by: `native/rust/crates/dsi-compat/tests/lock.rs`, `native/rust/crates/dsi-cli/tests/cli.rs`, `migration/cli/differential.py`
- Loaded by: 109.3, 110.6, 119.2
- Missing: An independent review of the native files and tests.

### 109.3, [#109](https://github.com/DeFiScoring/model/issues/109): ported, 1 file

- **test:** `test/compat/measure.mjs`
- Replaced by: `migration/cli/measure.py`
- Shown by: `migration/cli/measure.py`
- Missing: An independent review of the native files and tests.

### 109.4, [#109](https://github.com/DeFiScoring/model/issues/109): ported, 3 files

- **deprecated:** `src/repo/check.mjs`, `src/repo/command.mjs`
- **test:** `test/repo/check.test.mjs`
- Replaced by: `native/rust/crates/dsi-cli/src/ownership.rs`
- Shown by: `native/rust/crates/dsi-cli/tests/cli.rs`, `migration/cli/differential.py`
- Loaded by: 121.5, 122.1, 123.4
- Missing: An independent review of the native files and tests.

### 109.5, [#109](https://github.com/DeFiScoring/model/issues/109): ported, 2 files

- **compatibility:** `src/cli/dsi.mjs`
- **test:** `test/cli/cli.test.mjs`
- Replaced by: `native/rust/crates/dsi-cli/src/`, `native/rust/crates/dsi-cli/commands.v1.json`
- Shown by: `native/rust/crates/dsi-cli/tests/cli.rs`, `migration/cli/differential.py`
- Differences: 2, see `migration/parity/109.json`
- Loaded by: 113.7, 114.2, 121.2, 121.6, 122.5, 123.2, 123.5, 123.8
- Missing: An independent review of the native files and tests.

### 110.1, [#110](https://github.com/DeFiScoring/model/issues/110): ported, 8 files

- **test:** `test/integration/stack/cli.mjs`, `test/integration/stack/stack.test.mjs`
- **fixture:** `test/integration/stack/audit.mjs`, `test/integration/stack/checks.mjs`, `test/integration/stack/graph.mjs`, `test/integration/stack/joints.mjs`, `test/integration/stack/rehearse.mjs`, `test/integration/stack/report.mjs`
- Replaced by: `migration/stack/`
- Shown by: `migration/test_stack.py`
- Differences: 5, see `migration/parity/110.json`
- Missing: An independent review of the native files and tests.

### 110.2, [#110](https://github.com/DeFiScoring/model/issues/110): ported, 1 file

- **compatibility:** `test/support/samples.mjs`
- Replaced by: `migration/contracts/vectors/contracts.v1.json`
- Shown by: `native/rust/crates/dsi-contracts/tests/vectors.rs`
- Differences: 1, see `migration/parity/110.json`
- Loaded by: 108.1, 109.2, 109.5, 118.2, 118.3, 119.1, 119.2, 119.3, 122.5, 123.2, 123.5
- Missing: An independent review of the native files and tests.

### 110.3, [#110](https://github.com/DeFiScoring/model/issues/110): ported, 2 files

- **fixture:** `test/support/measure.mjs`, `test/support/measure.test.mjs`
- Replaced by: `migration/cli/growth.py`
- Shown by: `migration/test_growth.py`
- Differences: 2, see `migration/parity/110.json`
- Loaded by: 109.3, 121.3, 121.6, 122.3, 122.5, 123.3
- Missing: An independent review of the native files and tests.

### 110.4, [#110](https://github.com/DeFiScoring/model/issues/110): ported, 1 file

- **fixture:** `test/support/no-network.mjs`
- Replaced by: `migration/stack/offline.py`
- Shown by: `migration/test_stack.py`
- Differences: 1, see `migration/parity/110.json`
- Loaded by: 125.3
- Missing: An independent review of the native files and tests.

### 110.5, [#110](https://github.com/DeFiScoring/model/issues/110): ported, 1 file

- **fixture:** `test/support/repo.mjs`
- Replaced by: `native/rust/crates/dsi-testkit/src/`
- Shown by: `native/rust/crates/dsi-git/tests/objects.rs`
- Loaded by: 108.2, 109.1, 109.2, 109.3, 109.5, 110.1, 110.6, 117.2, 117.3, 118.2, 118.3, 118.5, 119.1, 119.2, 119.4, 121.2, 121.3, 121.6, 122.2, 122.5, 123.2, 123.5, 126.3
- Missing: An independent review of the native files and tests.

### 110.6, [#110](https://github.com/DeFiScoring/model/issues/110): ported, 3 files

- **test:** `test/integration/stack/flows.test.mjs`
- **fixture:** `test/integration/stack/flows.mjs`, `test/integration/stack/killed-writer.mjs`
- Replaced by: `migration/stack/scenarios.py`, `migration/stack/research.py`, `migration/stack/guard.py`, `migration/stack/review.py`, `migration/stack/signer.py`, `migration/stack/report.py`
- Shown by: `migration/stack/scenarios.py`, `migration/test_stack.py`
- Differences: 5, see `migration/parity/110.json`
- Loaded by: 110.1
- Missing: An independent review of the native files and tests.

### 110.7, [#110](https://github.com/DeFiScoring/model/issues/110): ported, 2 files

- **compatibility:** `test/integration/stack/calculation.test.mjs`
- **fixture:** `test/integration/stack/calculation.mjs`
- Replaced by: `native/rust/crates/dsi-risk/src/calculation.rs`
- Shown by: `native/rust/crates/dsi-risk/tests/calculation.rs`
- Differences: 2, see `migration/parity/110.json`
- Loaded by: 110.6
- Missing: An independent review of the native files and tests.

### 110.8, [#110](https://github.com/DeFiScoring/model/issues/110): retired, 5 files

- **deprecated:** `.npmrc`, `.nvmrc`, `eslint.config.mjs`, `package-lock.json`, `package.json`
- Retired because: They configure Node for the JavaScript version only. The TypeScript tools have their own files in native/typescript and migration/contracts/clients/typescript.
- Missing: An independent review of the native files and tests.

### 111.0, [#111](https://github.com/DeFiScoring/model/issues/111): open, 3 files

- **active:** `test/domain/chains/upstream/child.mjs`, `test/domain/chains/upstream/conformance.mjs`, `test/domain/chains/upstream/conformance.test.mjs`
- Missing: A replacement with tests, or a reason to retire them. They run pinned JavaScript of the website and compare with it. #231 finds them another home, because Rust must not contain it (#224). Then an independent review.

### 111.1, [#111](https://github.com/DeFiScoring/model/issues/111): ported, 8 files

- **deprecated:** `src/domain/replay/cache.mjs`, `src/domain/replay/faults.mjs`, `src/domain/replay/ledger.mjs`, `src/domain/replay/lib/canonical.mjs`, `src/domain/replay/lib/evidence.mjs`, `src/domain/replay/lib/prng.mjs`, `src/domain/replay/lib/rational.mjs`, `src/domain/replay/lib/refuse.mjs`
- Replaced by: `native/rust/crates/dsi-replay/src/`
- Shown by: `native/rust/crates/dsi-replay/tests/`, `migration/domain/chain/vectors/`
- Differences: 1, see `migration/parity/111.json`
- Loaded by: 111.2, 111.3, 111.4, 111.5, 111.6, 111.7, 112.0, 112.1, 112.2, 112.5, 112.6, 112.7, 113.1, 113.3
- Missing: An independent review of the native files and tests.

### 111.2, [#111](https://github.com/DeFiScoring/model/issues/111): ported, 9 files

- **deprecated:** `src/domain/chains/finality.mjs`, `src/domain/chains/fleet.mjs`, `src/domain/chains/history.mjs`, `src/domain/chains/infrastructure.mjs`, `src/domain/chains/profiles.mjs`, `src/domain/chains/providers.mjs`, `src/domain/chains/recovery.mjs`, `src/domain/chains/replay.mjs`, `src/domain/chains/source.mjs`
- Replaced by: `native/rust/crates/dsi-chain/src/`
- Shown by: `native/rust/crates/dsi-chain/tests/`, `migration/domain/chain/vectors/`
- Differences: 1, see `migration/parity/111.json`
- Loaded by: 111.0, 111.4, 111.5, 111.6, 112.0
- Missing: An independent review of the native files and tests.

### 111.3, [#111](https://github.com/DeFiScoring/model/issues/111): ported, 2 files

- **compatibility:** `test/domain/replay/lib.test.mjs`, `test/domain/replay/replay.test.mjs`
- Replaced by: `native/rust/crates/dsi-replay/src/`
- Shown by: `native/rust/crates/dsi-replay/tests/ledger.rs`, `native/rust/crates/dsi-replay/tests/lib_parts.rs`
- Missing: An independent review of the native files and tests.

### 111.4, [#111](https://github.com/DeFiScoring/model/issues/111): ported, 2 files

- **compatibility:** `test/domain/replay/purity.test.mjs`
- **test:** `test/domain/replay/refusals.test.mjs`
- Replaced by: `native/rust/crates/dsi-replay/src/`, `native/rust/crates/dsi-chain/src/`, `native/rust/crates/dsi-finance/src/`, `native/rust/crates/dsi-risk/src/`, `native/rust/crates/dsi-assurance/src/`, `native/rust/crates/dsi-anomaly/src/`
- Shown by: `native/rust/crates/dsi-replay/tests/purity.rs`, `native/rust/crates/dsi-chain/tests/purity.rs`, `native/rust/crates/dsi-chain/tests/operations.rs`, `native/rust/crates/dsi-finance/tests/purity.rs`, `native/rust/crates/dsi-finance/tests/accounts.rs`, `native/rust/crates/dsi-risk/tests/purity.rs`, `native/rust/crates/dsi-risk/tests/figures.rs`, `native/rust/crates/dsi-assurance/tests/purity.rs`, `native/rust/crates/dsi-assurance/tests/register.rs`, `native/rust/crates/dsi-anomaly/tests/purity.rs`, `native/rust/crates/dsi-anomaly/tests/observation.rs`
- Missing: An independent review of the native files and tests.

### 111.5, [#111](https://github.com/DeFiScoring/model/issues/111): ported, 5 files

- **compatibility:** `test/domain/chains/finality.test.mjs`, `test/domain/chains/operations.test.mjs`, `test/domain/chains/recovery.test.mjs`, `test/domain/chains/replay.test.mjs`, `test/domain/chains/source.test.mjs`
- Replaced by: `native/rust/crates/dsi-chain/src/`
- Shown by: `native/rust/crates/dsi-chain/tests/finality.rs`, `native/rust/crates/dsi-chain/tests/operations.rs`, `native/rust/crates/dsi-chain/tests/recovery.rs`, `native/rust/crates/dsi-chain/tests/replay.rs`, `native/rust/crates/dsi-chain/tests/source.rs`
- Missing: An independent review of the native files and tests.

### 111.6, [#111](https://github.com/DeFiScoring/model/issues/111): ported, 3 files

- **compatibility:** `test/domain/replay/workload.mjs`
- **test:** `test/domain/replay/performance.mjs`
- **fixture:** `test/domain/chains/tapes.mjs`
- Replaced by: `native/rust/crates/dsi-chain/examples/workload.rs`, `native/rust/crates/dsi-replay/examples/ledger_load.rs`, `native/rust/crates/dsi-finance/examples/`, `native/rust/crates/dsi-risk/examples/`
- Shown by: `native/rust/crates/dsi-chain/tests/vectors.rs`
- Loaded by: 111.0, 111.5
- Missing: An independent review of the native files and tests.

### 111.7, [#111](https://github.com/DeFiScoring/model/issues/111): retired, 1 file

- **test:** `test/domain/replay/mutation/mutate.mjs`
- Retired because: cargo-mutants 27.1.0 takes its place. The runs and what they found are in the README files under migration/domain.
- Missing: An independent review of the native files and tests.

### 111.8, [#111](https://github.com/DeFiScoring/model/issues/111): retired, 1 file

- **test:** `test/domain/replay/acceptance.test.mjs`
- Retired because: It checks that a page about the JavaScript version quotes test names of that version. The mapping tables in migration/domain take the place of the page.
- Missing: An independent review of the native files and tests.

### 112.0, [#112](https://github.com/DeFiScoring/model/issues/112): open, 3 files

- **active:** `test/domain/lending/upstream/child.mjs`, `test/domain/lending/upstream/compare.mjs`, `test/domain/lending/upstream/compare.test.mjs`
- Missing: A replacement with tests, or a reason to retire them. They run pinned JavaScript of the website and compare with it. #231 finds them another home, because Rust must not contain it (#224). Then an independent review.

### 112.1, [#112](https://github.com/DeFiScoring/model/issues/112): ported, 11 files

- **deprecated:** `src/domain/lending/boundary.mjs`, `src/domain/lending/events.mjs`, `src/domain/lending/fixed.mjs`, `src/domain/lending/morpho-oracle.mjs`, `src/domain/lending/observed.mjs`, `src/domain/lending/position.mjs`, `src/domain/lending/profiles.mjs`, `src/domain/lending/units.mjs`, `src/domain/lending/versions.mjs`
- **compatibility:** `src/domain/lending/comet.mjs`, `src/domain/lending/morpho.mjs`
- Replaced by: `native/rust/crates/dsi-finance/src/`
- Shown by: `native/rust/crates/dsi-finance/tests/`, `native/rust/crates/dsi-risk/tests/oracle.rs`, `migration/domain/finance/vectors/`
- Differences: 1, see `migration/parity/112.json`
- Loaded by: 111.4, 111.6, 112.0, 112.2, 112.3, 112.4, 112.5, 112.6, 125.2, 125.5
- Missing: An independent review of the native files and tests.

### 112.2, [#112](https://github.com/DeFiScoring/model/issues/112): ported, 23 files

- **deprecated:** `src/domain/risk/cascade.mjs`, `src/domain/risk/catalog.mjs`, `src/domain/risk/comparison.mjs`, `src/domain/risk/contagion.mjs`, `src/domain/risk/estimators.mjs`, `src/domain/risk/exposure.mjs`, `src/domain/risk/hypotheses.mjs`, `src/domain/risk/laboratory.mjs`, `src/domain/risk/liquidity.mjs`, `src/domain/risk/mechanics/amm.mjs`, `src/domain/risk/mechanics/bridge.mjs`, `src/domain/risk/mechanics/dependency.mjs`, `src/domain/risk/mechanics/deployment.mjs`, `src/domain/risk/mechanics/governance.mjs`, `src/domain/risk/mechanics/methods.mjs`, `src/domain/risk/mechanics/oracle.mjs`, `src/domain/risk/mechanics/portfolio.mjs`, `src/domain/risk/mechanics/range.mjs`, `src/domain/risk/mechanics/shares.mjs`, `src/domain/risk/mechanics/stable-pool.mjs`, `src/domain/risk/mechanics/stablecoin.mjs`, `src/domain/risk/mechanics/withdrawal.mjs`, `src/domain/risk/scenario.mjs`
- Replaced by: `native/rust/crates/dsi-risk/src/`
- Shown by: `native/rust/crates/dsi-risk/tests/`, `migration/domain/finance/vectors/`
- Differences: 1, see `migration/parity/112.json`
- Loaded by: 110.6, 111.4, 111.6, 112.7
- Missing: An independent review of the native files and tests.

### 112.3, [#112](https://github.com/DeFiScoring/model/issues/112): ported, 1 file

- **test:** `test/domain/lending/golden.test.mjs`
- Replaced by: `native/rust/crates/dsi-finance/src/`
- Shown by: `native/rust/crates/dsi-finance/tests/vectors.rs`
- Missing: An independent review of the native files and tests.

### 112.4, [#112](https://github.com/DeFiScoring/model/issues/112): ported, 1 file

- **compatibility:** `test/domain/lending/markets.test.mjs`
- Replaced by: `native/rust/crates/dsi-finance/src/`
- Shown by: `native/rust/crates/dsi-finance/tests/markets.rs`
- Missing: An independent review of the native files and tests.

### 112.5, [#112](https://github.com/DeFiScoring/model/issues/112): ported, 1 file

- **compatibility:** `test/domain/lending/observed.test.mjs`
- Replaced by: `native/rust/crates/dsi-finance/src/`
- Shown by: `native/rust/crates/dsi-finance/tests/readings.rs`
- Missing: An independent review of the native files and tests.

### 112.6, [#112](https://github.com/DeFiScoring/model/issues/112): ported, 1 file

- **compatibility:** `test/domain/lending/properties.test.mjs`
- Replaced by: `native/rust/crates/dsi-finance/src/`
- Shown by: `native/rust/crates/dsi-finance/tests/accounts.rs`, `native/rust/crates/dsi-finance/tests/numbers.rs`
- Missing: An independent review of the native files and tests.

### 112.7, [#112](https://github.com/DeFiScoring/model/issues/112): ported, 5 files

- **test:** `test/domain/risk/comparison.test.mjs`, `test/domain/risk/laboratory.test.mjs`, `test/domain/risk/mechanics.test.mjs`, `test/domain/risk/mechanics2.test.mjs`, `test/domain/risk/risk.test.mjs`
- Replaced by: `native/rust/crates/dsi-risk/src/`
- Shown by: `native/rust/crates/dsi-risk/tests/figures.rs`, `native/rust/crates/dsi-risk/tests/properties.rs`, `native/rust/crates/dsi-risk/tests/vectors.rs`
- Missing: An independent review of the native files and tests.

### 113.1, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 3 files

- **deprecated:** `src/domain/assurance/checklist.mjs`, `src/domain/assurance/evaluate.mjs`, `src/domain/assurance/records.mjs`
- Replaced by: `native/rust/crates/dsi-assurance/src/`, `native/rust/crates/dsi-assurance/data/checklist.v1.json`
- Shown by: `native/rust/crates/dsi-assurance/tests/`, `migration/domain/monitoring/vectors/`
- Differences: 1, see `migration/parity/113.json`
- Loaded by: 111.4, 111.6, 113.3
- Missing: An independent review of the native files and tests.

### 113.2, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 12 files

- **deprecated:** `src/domain/anomalies/adapters.mjs`, `src/domain/anomalies/bench.mjs`, `src/domain/anomalies/calibrate.mjs`, `src/domain/anomalies/classify.mjs`, `src/domain/anomalies/command.mjs`, `src/domain/anomalies/config.mjs`, `src/domain/anomalies/engine.mjs`, `src/domain/anomalies/evaluate.mjs`, `src/domain/anomalies/robust.mjs`, `src/domain/anomalies/state.mjs`, `src/domain/anomalies/synthetic.mjs`
- **compatibility:** `src/domain/anomalies/observation.mjs`
- Replaced by: `native/rust/crates/dsi-anomaly/src/`, `native/rust/crates/dsi-anomaly/bin/`
- Shown by: `native/rust/crates/dsi-anomaly/tests/`, `migration/domain/monitoring/vectors/`
- Differences: 1, see `migration/parity/113.json`
- Loaded by: 113.4, 113.5, 113.6, 113.8, 113.9, 124.9
- Missing: An independent review of the native files and tests.

### 113.3, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 1 file

- **compatibility:** `test/domain/assurance/assurance.test.mjs`
- Replaced by: `native/rust/crates/dsi-assurance/src/`
- Shown by: `native/rust/crates/dsi-assurance/tests/applies.rs`, `native/rust/crates/dsi-assurance/tests/register.rs`
- Missing: An independent review of the native files and tests.

### 113.4, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 1 file

- **test:** `test/domain/anomalies/adapters.test.mjs`
- Replaced by: `native/rust/crates/dsi-anomaly/src/adapters.rs`
- Shown by: `native/rust/crates/dsi-anomaly/tests/neighbours.rs`
- Missing: An independent review of the native files and tests.

### 113.5, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 1 file

- **compatibility:** `test/domain/anomalies/integration/neighbours.test.mjs`
- Replaced by: `native/rust/crates/dsi-anomaly/src/adapters.rs`, `native/python/eval/dsi_eval/monitoring/`
- Shown by: `native/rust/crates/dsi-anomaly/tests/neighbours.rs`, `native/rust/crates/dsi-anomaly/tests/alert_vectors.rs`, `native/python/eval/tests/monitoring/test_alert_vectors.py`
- Missing: An independent review of the native files and tests.

### 113.6, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 9 files

- **test:** `test/domain/anomalies/boundaries.test.mjs`, `test/domain/anomalies/classify.test.mjs`, `test/domain/anomalies/engine.test.mjs`, `test/domain/anomalies/guards.test.mjs`, `test/domain/anomalies/observation.test.mjs`, `test/domain/anomalies/order.test.mjs`, `test/domain/anomalies/review.test.mjs`, `test/domain/anomalies/waits.test.mjs`
- **fixture:** `test/domain/anomalies/support.mjs`
- Replaced by: `native/rust/crates/dsi-anomaly/src/`
- Shown by: `native/rust/crates/dsi-anomaly/tests/boundaries.rs`, `native/rust/crates/dsi-anomaly/tests/classify.rs`, `native/rust/crates/dsi-anomaly/tests/engine.rs`, `native/rust/crates/dsi-anomaly/tests/guards.rs`, `native/rust/crates/dsi-anomaly/tests/observation.rs`, `native/rust/crates/dsi-anomaly/tests/order.rs`, `native/rust/crates/dsi-anomaly/tests/review.rs`, `native/rust/crates/dsi-anomaly/tests/waits.rs`
- Loaded by: 113.4, 113.5, 113.7, 113.9
- Missing: An independent review of the native files and tests.

### 113.7, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 1 file

- **test:** `test/domain/anomalies/command.test.mjs`
- Replaced by: `native/rust/crates/dsi-anomaly/src/command.rs`, `native/rust/crates/dsi-anomaly/bin/`
- Shown by: `native/rust/crates/dsi-anomaly/tests/command.rs`, `native/rust/crates/dsi-anomaly/tests/program.rs`
- Missing: An independent review of the native files and tests.

### 113.8, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 3 files

- **test:** `test/domain/anomalies/finality.test.mjs`, `test/domain/anomalies/finality/study.mjs`
- **fixture:** `test/domain/anomalies/finality/families.mjs`
- Replaced by: `native/rust/crates/dsi-anomaly/examples/finality_study.rs`, `native/rust/crates/dsi-anomaly/src/`
- Shown by: `native/rust/crates/dsi-anomaly/tests/classify.rs`, `native/rust/crates/dsi-anomaly/tests/common/`
- Missing: An independent review of the native files and tests.

### 113.9, [#113](https://github.com/DeFiScoring/model/issues/113): ported, 8 files

- **test:** `test/domain/anomalies/estimators.mjs`, `test/domain/anomalies/evaluation/freeze.mjs`, `test/domain/anomalies/leakage.test.mjs`, `test/domain/anomalies/score.mjs`
- **fixture:** `test/domain/anomalies/evaluation/confirmation.mjs`, `test/domain/anomalies/evaluation/families.mjs`, `test/domain/anomalies/evaluation/fourth.mjs`, `test/domain/anomalies/evaluation/third.mjs`
- Replaced by: `native/rust/crates/dsi-anomaly/src/evaluate.rs`, `native/rust/crates/dsi-anomaly/examples/anomaly_score.rs`
- Shown by: `native/rust/crates/dsi-anomaly/tests/evaluation.rs`, `native/rust/crates/dsi-anomaly/tests/sets/`
- Missing: An independent review of the native files and tests.

### 113.10, [#113](https://github.com/DeFiScoring/model/issues/113): retired, 1 file

- **test:** `test/domain/anomalies/receipt.mjs`
- Retired because: It writes records about runs of the JavaScript version. The digests in migration/domain/monitoring/vectors/outputs.v1.json and its README take their place.
- Missing: An independent review of the native files and tests.

### 113.11, [#113](https://github.com/DeFiScoring/model/issues/113): retired, 1 file

- **test:** `test/domain/anomalies/mutation/mutate.mjs`
- Retired because: cargo-mutants 27.1.0 takes its place. The runs and what they found are in migration/domain/monitoring/README.md.
- Missing: An independent review of the native files and tests.

### 114.1, [#114](https://github.com/DeFiScoring/model/issues/114): ported, 14 files

- **deprecated:** `policy/capabilities/approval.mjs`, `policy/capabilities/paths.mjs`, `policy/capabilities/policy.mjs`, `policy/capabilities/redaction.mjs`, `policy/capabilities/shapes.mjs`, `policy/capabilities/untrusted.mjs`, `src/authority/decision.mjs`, `src/authority/denials.mjs`, `src/authority/trust-policy.mjs`
- **compatibility:** `src/authority/envelope.mjs`, `test/authority/denials.test.mjs`, `test/authority/hostile.test.mjs`, `test/capabilities/untrusted.test.mjs`
- **test:** `test/authority/decision.test.mjs`
- Replaced by: `native/rust/crates/dsi-policy/src/`
- Shown by: `native/rust/crates/dsi-policy/tests/rules.rs`, `native/rust/crates/dsi-policy/tests/vectors.rs`, `native/rust/crates/dsi-authority/tests/broker.rs`, `native/rust/crates/dsi-authority/tests/ledger.rs`
- Differences: 1, see `migration/parity/114.json`
- Loaded by: 110.6, 114.2, 114.3, 114.4, 115.1, 115.2, 116.1, 123.6, 123.7
- Missing: An independent review of the native files and tests.

### 114.2, [#114](https://github.com/DeFiScoring/model/issues/114): ported, 23 files

- **deprecated:** `policy/capabilities/authority.mjs`, `policy/capabilities/broker.mjs`, `policy/capabilities/side-files.mjs`, `src/authority/adapters.mjs`, `src/authority/command.mjs`, `src/authority/ledger.mjs`
- **compatibility:** `test/authority/ledger.test.mjs`, `test/authority/operator.test.mjs`, `test/capabilities/broker.test.mjs`, `test/capabilities/queue.test.mjs`, `test/capabilities/revocation.test.mjs`
- **test:** `test/authority/services.test.mjs`, `test/capabilities/clock.test.mjs`, `test/capabilities/stop.test.mjs`, `test/capabilities/supply.test.mjs`, `test/capabilities/tamper.test.mjs`, `test/capabilities/threats.test.mjs`
- **fixture:** `test/authority/fixtures/contention.mjs`, `test/authority/fixtures/crash.mjs`, `test/authority/fixtures/kit.mjs`, `test/capabilities/fixtures/broker-harness.mjs`, `test/capabilities/fixtures/contend.mjs`, `test/capabilities/fixtures/scale.mjs`
- Replaced by: `native/rust/crates/dsi-authority/src/`, `native/rust/crates/dsi-review/src/office.rs`, `native/rust/crates/dsi-review/src/submit.rs`
- Shown by: `native/rust/crates/dsi-authority/tests/broker.rs`, `native/rust/crates/dsi-authority/tests/ledger.rs`, `native/rust/crates/dsi-authority/tests/processes.rs`, `native/rust/crates/dsi-authority/tests/service.rs`, `native/rust/crates/dsi-authority/tests/withdrawal.rs`, `native/rust/crates/dsi-authority/src/store_tests.rs`, `native/rust/crates/dsi-review/tests/submit.rs`
- Differences: 3, see `migration/parity/114.json`
- Loaded by: 110.6, 114.1, 114.3, 114.4, 115.1, 115.2, 116.1, 117.4, 123.6, 123.7
- Missing: An independent review of the native files and tests.

### 114.3, [#114](https://github.com/DeFiScoring/model/issues/114): ported, 3 files

- **compatibility:** `test/authority/integration.test.mjs`
- **test:** `test/authority/programme.test.mjs`, `test/authority/release.test.mjs`
- Replaced by: `native/rust/crates/dsi-authority/src/`
- Shown by: `native/rust/crates/dsi-authority/tests/ledger.rs`, `native/rust/crates/dsi-authority/tests/withdrawal.rs`
- Differences: 2, see `migration/parity/114.json`
- Missing: An independent review of the native files and tests.

### 114.4, [#114](https://github.com/DeFiScoring/model/issues/114): ported, 1 file

- **test:** `test/authority/paths.test.mjs`
- Replaced by: `migration/security/authority/paths.v1.json`, `native/rust/crates/dsi-policy/src/trust.rs`
- Shown by: `native/rust/crates/dsi-authority/tests/paths.rs`, `native/rust/crates/dsi-authority/tests/ledger.rs`
- Differences: 2, see `migration/parity/114.json`
- Missing: An independent review of the native files and tests.

### 115.1, [#115](https://github.com/DeFiScoring/model/issues/115): ported, 13 files

- **deprecated:** `src/isolation/host.mjs`, `src/isolation/image.mjs`, `src/isolation/probes.mjs`, `src/isolation/runner.mjs`
- **compatibility:** `src/isolation/leased-job.mjs`, `src/isolation/seccomp.mjs`, `src/isolation/worktree.mjs`
- **test:** `test/isolation/jobs.test.mjs`, `test/isolation/leased-job.test.mjs`, `test/isolation/probes.test.mjs`, `test/isolation/recovery.test.mjs`, `test/isolation/runner.test.mjs`
- **fixture:** `test/isolation/fixtures/jail-harness.mjs`
- Replaced by: `native/rust/crates/dsi-isolation/src/`, `native/rust/crates/dsi-isolation/native/`
- Shown by: `native/rust/crates/dsi-isolation/tests/jail.rs`, `native/rust/crates/dsi-isolation/tests/leased.rs`, `native/rust/crates/dsi-isolation/tests/refusals.rs`, `native/rust/crates/dsi-isolation/src/weakened.rs`
- Differences: 1, see `migration/parity/115.json`
- Loaded by: 110.6, 115.2, 116.1
- Missing: An independent review of the native files and tests.

### 115.2, [#115](https://github.com/DeFiScoring/model/issues/115): ported, 14 files

- **deprecated:** `src/review/bundle.mjs`, `src/review/candidate.mjs`, `src/review/checks.mjs`, `src/review/evidence.mjs`, `src/review/mock-github.mjs`, `src/review/receipt.mjs`, `src/review/submit.mjs`, `src/review/verify.mjs`
- **test:** `test/review/evidence.test.mjs`, `test/review/submit.test.mjs`, `test/review/verdict.test.mjs`, `test/review/verify-in-jail.test.mjs`
- **fixture:** `test/review/fixtures/measure.mjs`, `test/review/fixtures/review-harness.mjs`
- Replaced by: `native/rust/crates/dsi-review/src/`, `native/rust/crates/dsi-review/examples/review_times.rs`
- Shown by: `native/rust/crates/dsi-review/tests/checks.rs`, `native/rust/crates/dsi-review/tests/evidence_kinds.rs`, `native/rust/crates/dsi-review/tests/in_jail.rs`, `native/rust/crates/dsi-review/tests/submit.rs`, `native/rust/crates/dsi-review/tests/verdict.rs`
- Differences: 1, see `migration/parity/115.json`
- Loaded by: 110.6, 114.2, 114.3, 116.1
- Missing: An independent review of the native files and tests.

### 116.1, [#116](https://github.com/DeFiScoring/model/issues/116): ported, 11 files

- **deprecated:** `ops/runbooks/authority-drills.mjs`, `ops/runbooks/backup.mjs`, `ops/runbooks/drills.mjs`, `ops/runbooks/dsi-ops.mjs`, `ops/runbooks/emergency.mjs`, `ops/runbooks/evidence-store.mjs`, `ops/runbooks/first-run.mjs`, `ops/runbooks/load-drills.mjs`, `ops/runbooks/synthetic.mjs`
- **compatibility:** `test/ops/drills.test.mjs`
- **test:** `test/ops/operator.test.mjs`
- Replaced by: `native/rust/crates/dsi-recovery/src/`, `native/rust/crates/dsi-recovery/data/expected.v1.json`, `native/rust/crates/dsi-authority/src/command.rs`, `native/rust/crates/dsi-isolation/src/command.rs`
- Shown by: `native/rust/crates/dsi-recovery/tests/in_jail.rs`, `native/rust/crates/dsi-recovery/tests/migrate.rs`, `native/rust/crates/dsi-recovery/tests/operator.rs`, `native/rust/crates/dsi-recovery/tests/restore.rs`, `native/rust/crates/dsi-authority/tests/service.rs`, `native/rust/crates/dsi-isolation/tests/refusals.rs`
- Differences: 3, see `migration/parity/116.json`
- Loaded by: 114.2
- Missing: An independent review of the native files and tests.

### 117.1, [#117](https://github.com/DeFiScoring/model/issues/117): ported, 2 files

- **compatibility:** `src/intake/kit.mjs`, `src/intake/lock.mjs`
- Replaced by: `native/python/dsi_intelligence/core/kit.py`, `native/python/dsi_intelligence/core/lock.py`
- Shown by: `native/python/tests/core/test_core.py`, `native/python/tests/core/test_parity.py`
- Loaded by: 117.2, 117.3, 117.4, 117.5, 118.1, 118.2, 118.3, 118.5, 119.1, 123.4, 124.1
- Missing: An independent review of the native files and tests.

### 117.2, [#117](https://github.com/DeFiScoring/model/issues/117): ported, 8 files

- **compatibility:** `intake/catalog/catalog.mjs`, `intake/catalog/inventory.mjs`, `intake/catalog/reconcile.mjs`, `intake/catalog/snapshot.mjs`, `intake/catalog/synthetic.mjs`, `intake/catalog/upstream-bundle.mjs`
- **test:** `test/catalog/catalog.test.mjs`, `test/catalog/inventory.test.mjs`
- Replaced by: `native/python/dsi_intelligence/intake/catalog/catalog.py`, `native/python/dsi_intelligence/intake/catalog/inventory.py`, `native/python/dsi_intelligence/intake/catalog/reconcile.py`, `native/python/dsi_intelligence/intake/catalog/snapshot.py`, `native/python/dsi_intelligence/intake/catalog/synthetic.py`, `native/python/dsi_intelligence/intake/catalog/upstream_bundle.py`
- Shown by: `native/python/tests/catalog/legacy_map.json`, `native/python/tests/catalog/test_catalog.py`, `native/python/tests/catalog/test_inventory.py`
- Loaded by: 117.3
- Missing: An independent review of the native files and tests.

### 117.3, [#117](https://github.com/DeFiScoring/model/issues/117): ported, 18 files

- **deprecated:** `src/intake/parse-worker.mjs`, `src/intake/parsers/ooxml.mjs`, `src/intake/restricted.mjs`
- **compatibility:** `src/intake/command.mjs`, `src/intake/importer.mjs`, `src/intake/manifest.mjs`, `src/intake/operator.mjs`, `src/intake/parsers/csv.mjs`, `src/intake/parsers/index.mjs`, `src/intake/store.mjs`, `src/intake/xml.mjs`, `src/intake/zip.mjs`
- **test:** `test/intake/formats.test.mjs`, `test/intake/importer.test.mjs`, `test/intake/operator.test.mjs`
- **fixture:** `test/intake/support/export.mjs`, `test/intake/support/killed-writer.mjs`, `test/intake/support/zip.mjs`
- Replaced by: `native/python/dsi_intelligence/intake/command.py`, `native/python/dsi_intelligence/intake/importer.py`, `native/python/dsi_intelligence/intake/manifest.py`, `native/python/dsi_intelligence/intake/operator.py`, `native/python/dsi_intelligence/intake/parse_worker.py`, `native/python/dsi_intelligence/intake/parsers/csv.py`, `native/python/dsi_intelligence/intake/parsers/index.py`, `native/python/dsi_intelligence/intake/parsers/ooxml.py`, `native/python/dsi_intelligence/intake/restricted.py`, `native/python/dsi_intelligence/intake/store.py`, `native/python/dsi_intelligence/intake/xml.py`, `native/python/dsi_intelligence/intake/zip.py`
- Shown by: `native/python/tests/intake/intake_support.py`, `native/python/tests/intake/legacy_map.json`, `native/python/tests/intake/test_formats.py`, `native/python/tests/intake/test_importer.py`, `native/python/tests/intake/test_operator.py`
- Differences: 4, see `migration/parity/117.json`
- Loaded by: 114.3, 117.2, 117.4, 118.2, 118.3
- Missing: An independent review of the native files and tests.

### 117.4, [#117](https://github.com/DeFiScoring/model/issues/117): ported, 15 files

- **deprecated:** `src/knowledge/release/admissions.mjs`, `src/knowledge/release/command.mjs`, `src/knowledge/release/corpus.mjs`, `src/knowledge/release/envelope.mjs`, `src/knowledge/release/exclusion.mjs`, `src/knowledge/release/gate.mjs`, `src/knowledge/release/impact.mjs`, `src/knowledge/release/prepare.mjs`, `src/knowledge/release/record.mjs`, `src/knowledge/release/store.mjs`, `src/knowledge/release/wire.mjs`
- **test:** `test/knowledge/corpus.test.mjs`, `test/knowledge/prepare.test.mjs`, `test/knowledge/release.test.mjs`
- **fixture:** `test/knowledge/support/release.mjs`
- Replaced by: `native/python/dsi_intelligence/knowledge/release/admissions.py`, `native/python/dsi_intelligence/knowledge/release/command.py`, `native/python/dsi_intelligence/knowledge/release/corpus.py`, `native/python/dsi_intelligence/knowledge/release/envelope.py`, `native/python/dsi_intelligence/knowledge/release/exclusion.py`, `native/python/dsi_intelligence/knowledge/release/gate.py`, `native/python/dsi_intelligence/knowledge/release/impact.py`, `native/python/dsi_intelligence/knowledge/release/prepare.py`, `native/python/dsi_intelligence/knowledge/release/record.py`, `native/python/dsi_intelligence/knowledge/release/store.py`, `native/python/dsi_intelligence/knowledge/release/wire.py`
- Shown by: `native/python/tests/knowledge/knowledge_support.py`, `native/python/tests/knowledge/legacy_map.json`, `native/python/tests/knowledge/test_contamination_in_search.py`, `native/python/tests/knowledge/test_corpus.py`, `native/python/tests/knowledge/test_prepare.py`, `native/python/tests/knowledge/test_release.py`
- Differences: 6, see `migration/parity/117.json`
- Loaded by: 110.6, 114.3, 117.5, 118.2, 118.3, 118.5, 119.1, 122.2, 123.4, 123.5, 124.1, 124.9
- Missing: An independent review of the native files and tests.

### 117.5, [#117](https://github.com/DeFiScoring/model/issues/117): ported, 12 files

- **deprecated:** `src/domain/protocols/asof.mjs`, `src/domain/protocols/dossier.mjs`, `src/domain/protocols/graph-build.mjs`, `src/domain/protocols/graph-synthetic.mjs`, `src/domain/protocols/graph-view.mjs`, `src/domain/protocols/graph.mjs`, `src/domain/protocols/origins.mjs`, `src/domain/protocols/registry.mjs`, `src/domain/protocols/synthetic.mjs`
- **test:** `test/domain/protocols/dossier.test.mjs`, `test/domain/protocols/graph-build.test.mjs`, `test/domain/protocols/graph.test.mjs`
- Replaced by: `native/python/dsi_intelligence/protocols/asof.py`, `native/python/dsi_intelligence/protocols/dossier.py`, `native/python/dsi_intelligence/protocols/graph.py`, `native/python/dsi_intelligence/protocols/graph_build.py`, `native/python/dsi_intelligence/protocols/graph_synthetic.py`, `native/python/dsi_intelligence/protocols/graph_view.py`, `native/python/dsi_intelligence/protocols/origins.py`, `native/python/dsi_intelligence/protocols/registry.py`, `native/python/dsi_intelligence/protocols/synthetic.py`
- Shown by: `native/python/tests/protocols/legacy_map.json`, `native/python/tests/protocols/test_dossier.py`, `native/python/tests/protocols/test_graph.py`, `native/python/tests/protocols/test_graph_build.py`
- Differences: 1, see `migration/parity/117.json`
- Loaded by: 112.7, 118.3, 118.5
- Missing: An independent review of the native files and tests.

### 118.1, [#118](https://github.com/DeFiScoring/model/issues/118): ported, 1 file

- **compatibility:** `src/memory/journal.mjs`
- Replaced by: `native/python/dsi_intelligence/core/journal.py`
- Shown by: `native/python/tests/core/test_core.py`, `native/python/tests/test_moved_stores.py`
- Loaded by: 117.3, 117.4, 118.2, 118.3
- Missing: An independent review of the native files and tests.

### 118.2, [#118](https://github.com/DeFiScoring/model/issues/118): ported, 10 files

- **deprecated:** `src/memory/accepted.mjs`, `src/memory/access.mjs`, `src/memory/admission.mjs`, `src/memory/fixture.mjs`, `src/memory/replay.mjs`, `src/memory/store.mjs`
- **compatibility:** `src/memory/fingerprint.mjs`, `src/memory/history.mjs`
- **test:** `test/memory/accepted.test.mjs`, `test/memory/memory.test.mjs`
- Replaced by: `native/python/dsi_intelligence/memory/accepted.py`, `native/python/dsi_intelligence/memory/access.py`, `native/python/dsi_intelligence/memory/admission.py`, `native/python/dsi_intelligence/memory/fingerprint.py`, `native/python/dsi_intelligence/memory/fixture.py`, `native/python/dsi_intelligence/memory/history.py`, `native/python/dsi_intelligence/memory/replay.py`, `native/python/dsi_intelligence/memory/store.py`
- Shown by: `native/python/tests/memory/legacy_map.json`, `native/python/tests/memory/test_accepted.py`, `native/python/tests/memory/test_memory.py`, `native/python/tests/memory/test_released.py`
- Differences: 1, see `migration/parity/118.json`
- Loaded by: 118.3, 122.2, 123.4, 123.5, 124.1
- Missing: An independent review of the native files and tests.

### 118.3, [#118](https://github.com/DeFiScoring/model/issues/118): ported, 12 files

- **deprecated:** `src/research/command.mjs`, `src/research/gaps.mjs`, `src/research/maintenance.mjs`, `src/research/questions.mjs`, `src/research/queue.mjs`, `src/research/reliability.mjs`, `src/research/snapshot.mjs`
- **compatibility:** `test/research/measure.mjs`
- **test:** `test/research/maintenance.test.mjs`, `test/research/measure.test.mjs`, `test/research/reliability.test.mjs`, `test/research/research.test.mjs`
- Replaced by: `native/python/dsi_intelligence/research/_url.py`, `native/python/dsi_intelligence/research/command.py`, `native/python/dsi_intelligence/research/gaps.py`, `native/python/dsi_intelligence/research/maintenance.py`, `native/python/dsi_intelligence/research/questions.py`, `native/python/dsi_intelligence/research/queue.py`, `native/python/dsi_intelligence/research/reliability.py`, `native/python/dsi_intelligence/research/snapshot.py`
- Shown by: `native/python/tests/research/legacy_map.json`, `native/python/tests/research/measure.py`, `native/python/tests/research/test_maintenance.py`, `native/python/tests/research/test_measure.py`, `native/python/tests/research/test_reliability.py`, `native/python/tests/research/test_research.py`
- Differences: 2, see `migration/parity/118.json`
- Loaded by: 114.3
- Missing: An independent review of the native files and tests.

### 118.5, [#118](https://github.com/DeFiScoring/model/issues/118): ported, 20 files

- **deprecated:** `src/retrieval/bench/corpus.mjs`, `src/retrieval/bench/evaluate.mjs`, `src/retrieval/bench/independent.mjs`, `src/retrieval/bench/local-models.mjs`, `src/retrieval/bench/scale.mjs`, `src/retrieval/bench/scenarios.mjs`, `src/retrieval/code-pool.mjs`, `src/retrieval/command.mjs`, `src/retrieval/contradictions.mjs`, `src/retrieval/filters.mjs`, `src/retrieval/interface.mjs`, `src/retrieval/pack.mjs`, `src/retrieval/question.mjs`, `src/retrieval/rank.mjs`, `src/retrieval/retriever.mjs`, `src/retrieval/vectors.mjs`
- **test:** `test/retrieval/code-pool.test.mjs`, `test/retrieval/knowledge.test.mjs`, `test/retrieval/question.test.mjs`, `test/retrieval/retrieval.test.mjs`
- Replaced by: `native/python/dsi_intelligence/retrieval/bench/corpus.py`, `native/python/dsi_intelligence/retrieval/bench/independent.py`, `native/python/dsi_intelligence/retrieval/bench/local_models.py`, `native/python/dsi_intelligence/retrieval/bench/scale.py`, `native/python/dsi_intelligence/retrieval/bench/scenarios.py`, `native/python/dsi_intelligence/retrieval/bench/scoring.py`, `native/python/dsi_intelligence/retrieval/code_pool.py`, `native/python/dsi_intelligence/retrieval/command.py`, `native/python/dsi_intelligence/retrieval/contradictions.py`, `native/python/dsi_intelligence/retrieval/filters.py`, `native/python/dsi_intelligence/retrieval/interface.py`, `native/python/dsi_intelligence/retrieval/numbers.py`, `native/python/dsi_intelligence/retrieval/pack.py`, `native/python/dsi_intelligence/retrieval/question.py`, `native/python/dsi_intelligence/retrieval/rank.py`, `native/python/dsi_intelligence/retrieval/retriever.py`, `native/python/dsi_intelligence/retrieval/text.py`, `native/python/dsi_intelligence/retrieval/vectors.py`
- Shown by: `native/python/tests/retrieval/legacy_map.json`, `native/python/tests/retrieval/test_code_pool.py`, `native/python/tests/retrieval/test_knowledge_retrieval.py`, `native/python/tests/retrieval/test_question.py`, `native/python/tests/retrieval/test_retrieval.py`
- Differences: 2, see `migration/parity/118.json`
- Loaded by: 110.6, 117.4, 117.5, 118.3, 119.1, 123.4, 123.5, 124.1, 124.5, 124.9
- Missing: An independent review of the native files and tests.

### 119.1, [#119](https://github.com/DeFiScoring/model/issues/119): ported, 27 files

- **deprecated:** `src/assistant/backend.mjs`, `src/assistant/claims.mjs`, `src/assistant/command.mjs`, `src/assistant/dates.mjs`, `src/assistant/demo.mjs`, `src/assistant/facts.mjs`, `src/assistant/quantities.mjs`, `src/assistant/question.mjs`, `src/assistant/retrieval.mjs`, `src/assistant/review.mjs`, `src/assistant/search-cache.mjs`, `src/assistant/specialists.mjs`, `src/assistant/support.mjs`, `src/assistant/values.mjs`
- **compatibility:** `src/assistant/ask.mjs`, `src/assistant/engineering-port.mjs`, `src/assistant/evidence.mjs`, `src/assistant/routed.mjs`, `src/assistant/sources.mjs`
- **test:** `test/assistant/ask.test.mjs`, `test/assistant/facts.test.mjs`, `test/assistant/release.test.mjs`, `test/assistant/retrieval.test.mjs`, `test/assistant/review.test.mjs`, `test/assistant/routed.test.mjs`, `test/assistant/search-cache.test.mjs`, `test/assistant/support.test.mjs`
- Replaced by: `native/python/dsi_intelligence/assistant/ask.py`, `native/python/dsi_intelligence/assistant/asking.py`, `native/python/dsi_intelligence/assistant/backend.py`, `native/python/dsi_intelligence/assistant/claims.py`, `native/python/dsi_intelligence/assistant/code_index.py`, `native/python/dsi_intelligence/assistant/command.py`, `native/python/dsi_intelligence/assistant/dates.py`, `native/python/dsi_intelligence/assistant/demo.py`, `native/python/dsi_intelligence/assistant/engineering_port.py`, `native/python/dsi_intelligence/assistant/evidence.py`, `native/python/dsi_intelligence/assistant/facts.py`, `native/python/dsi_intelligence/assistant/plain_text.py`, `native/python/dsi_intelligence/assistant/quantities.py`, `native/python/dsi_intelligence/assistant/question.py`, `native/python/dsi_intelligence/assistant/retrieval.py`, `native/python/dsi_intelligence/assistant/review.py`, `native/python/dsi_intelligence/assistant/routed.py`, `native/python/dsi_intelligence/assistant/search_cache.py`, `native/python/dsi_intelligence/assistant/sources.py`, `native/python/dsi_intelligence/assistant/specialists.py`, `native/python/dsi_intelligence/assistant/support.py`, `native/python/dsi_intelligence/assistant/values.py`
- Shown by: `native/python/tests/assistant/legacy_map.json`, `native/python/tests/assistant/test_ask.py`, `native/python/tests/assistant/test_assistant_release.py`, `native/python/tests/assistant/test_assistant_retrieval.py`, `native/python/tests/assistant/test_facts.py`, `native/python/tests/assistant/test_review.py`, `native/python/tests/assistant/test_routed.py`, `native/python/tests/assistant/test_search_cache.py`, `native/python/tests/assistant/test_support.py`
- Differences: 2, see `migration/parity/119.json`
- Loaded by: 110.6, 124.1, 124.3, 126.2
- Missing: An independent review of the native files and tests.

### 119.2, [#119](https://github.com/DeFiScoring/model/issues/119): ported, 20 files

- **deprecated:** `src/inference/embedder.mjs`, `src/inference/grants.mjs`, `src/inference/ports.mjs`, `src/inference/providers/scripted.mjs`, `src/inference/scope.mjs`, `src/inference/supervisor.mjs`, `src/inference/upstream.mjs`
- **compatibility:** `src/inference/errors.mjs`, `src/inference/gateway.mjs`, `src/inference/preflight.mjs`, `src/inference/providers/loopback.mjs`, `src/inference/sidecar.mjs`, `src/inference/structured.mjs`
- **test:** `test/inference/gateway.test.mjs`, `test/inference/grants.test.mjs`, `test/inference/limits.test.mjs`, `test/inference/local.test.mjs`, `test/inference/loopback.test.mjs`, `test/inference/supervisor.test.mjs`
- **fixture:** `test/inference/support.mjs`
- Replaced by: `native/python/dsi_intelligence/inference/embedder.py`, `native/python/dsi_intelligence/inference/errors.py`, `native/python/dsi_intelligence/inference/gateway.py`, `native/python/dsi_intelligence/inference/grants.py`, `native/python/dsi_intelligence/inference/ports.py`, `native/python/dsi_intelligence/inference/preflight.py`, `native/python/dsi_intelligence/inference/providers/http.py`, `native/python/dsi_intelligence/inference/providers/loopback.py`, `native/python/dsi_intelligence/inference/providers/scripted.py`, `native/python/dsi_intelligence/inference/scope.py`, `native/python/dsi_intelligence/inference/sidecar.py`, `native/python/dsi_intelligence/inference/structured.py`, `native/python/dsi_intelligence/inference/supervisor.py`, `native/python/dsi_intelligence/inference/upstream.py`, `native/python/tests/inference/inference_support.py`
- Shown by: `native/python/tests/inference/legacy_map.json`, `native/python/tests/inference/test_gateway.py`, `native/python/tests/inference/test_grants.py`, `native/python/tests/inference/test_limits.py`, `native/python/tests/inference/test_local.py`, `native/python/tests/inference/test_loopback.py`, `native/python/tests/inference/test_supervisor.py`
- Differences: 5, see `migration/parity/119.json`
- Loaded by: 110.6, 119.1, 119.3, 123.4, 123.5, 124.9, 126.1, 126.2
- Missing: An independent review of the native files and tests.

### 119.3, [#119](https://github.com/DeFiScoring/model/issues/119): ported, 7 files

- **deprecated:** `src/routing/command.mjs`, `src/routing/ladder.mjs`, `src/routing/router.mjs`
- **compatibility:** `src/routing/compare.mjs`, `src/routing/hosted.mjs`
- **test:** `test/routing/ladder.test.mjs`, `test/routing/routing.test.mjs`
- Replaced by: `native/python/dsi_intelligence/routing/command.py`, `native/python/dsi_intelligence/routing/compare.py`, `native/python/dsi_intelligence/routing/hosted.py`, `native/python/dsi_intelligence/routing/ladder.py`, `native/python/dsi_intelligence/routing/router.py`
- Shown by: `native/python/tests/routing/legacy_map.json`, `native/python/tests/routing/test_compare.py`, `native/python/tests/routing/test_hosted.py`, `native/python/tests/routing/test_ladder.py`, `native/python/tests/routing/test_router.py`
- Loaded by: 119.1
- Missing: An independent review of the native files and tests.

### 119.4, [#119](https://github.com/DeFiScoring/model/issues/119): ported, 6 files

- **deprecated:** `src/telemetry/command.mjs`, `src/telemetry/kill-switch.mjs`
- **compatibility:** `src/telemetry/economics.mjs`, `src/telemetry/ledger.mjs`, `src/telemetry/meter.mjs`, `test/telemetry/telemetry.test.mjs`
- Replaced by: `native/python/dsi_intelligence/telemetry/command.py`, `native/python/dsi_intelligence/telemetry/economics.py`, `native/python/dsi_intelligence/telemetry/jsontext.py`, `native/python/dsi_intelligence/telemetry/kill_switch.py`, `native/python/dsi_intelligence/telemetry/ledger.py`, `native/python/dsi_intelligence/telemetry/meter.py`
- Shown by: `native/python/tests/telemetry/legacy_map.json`, `native/python/tests/telemetry/test_economics.py`, `native/python/tests/telemetry/test_ledger.py`, `native/python/tests/telemetry/test_meter.py`
- Loaded by: 110.6, 119.1, 119.2, 119.3, 123.4, 123.5, 126.1, 126.2
- Missing: An independent review of the native files and tests.

### 121.1, [#121](https://github.com/DeFiScoring/model/issues/121): ported, 10 files

- **deprecated:** `src/index/command.mjs`, `src/index/facts.mjs`, `src/index/js.mjs`, `src/index/link.mjs`, `src/index/measure.mjs`, `src/index/sql.mjs`
- **compatibility:** `src/index/index.mjs`, `src/index/policy.mjs`, `src/index/query.mjs`, `src/index/store.mjs`
- Replaced by: `native/go/internal/index/`
- Shown by: `native/go/internal/index/parity_test.go`, `native/go/internal/index/index_test.go`, `native/go/internal/index/parser_test.go`, `native/go/internal/index/map_test.go`, `native/go/internal/index/history_test.go`
- Differences: 3, see `migration/parity/121.json`
- Loaded by: 110.1, 110.6, 119.1, 121.2, 121.3, 121.4, 123.1, 123.2, 123.4, 123.5, 124.1, 124.9, 126.2
- Missing: An independent review of the native files and tests.

### 121.2, [#121](https://github.com/DeFiScoring/model/issues/121): ported, 3 files

- **test:** `test/index/index.test.mjs`, `test/index/parser.test.mjs`
- **fixture:** `test/index/parser-cases.mjs`
- Replaced by: `native/go/internal/index/`
- Shown by: `native/go/internal/index/parity_test.go`, `native/go/internal/index/index_test.go`, `native/go/internal/index/parser_test.go`
- Loaded by: 121.4
- Missing: An independent review of the native files and tests.

### 121.3, [#121](https://github.com/DeFiScoring/model/issues/121): ported, 1 file

- **test:** `test/index/measure.mjs`
- Replaced by: `native/go/internal/index/bench_test.go`
- Shown by: `native/go/internal/index/bench_test.go`
- Missing: An independent review of the native files and tests.

### 121.4, [#121](https://github.com/DeFiScoring/model/issues/121): retired, 1 file

- **test:** `test/index/compare-parsers.mjs`
- Retired because: It compared two JavaScript parsers, to choose one. The Go version has its parser compiled in, and its cases are in index/parser_test.go.
- Missing: An independent review of the native files and tests.

### 121.5, [#121](https://github.com/DeFiScoring/model/issues/121): ported, 6 files

- **deprecated:** `src/connectors/github/client.mjs`, `src/connectors/github/command.mjs`, `src/connectors/github/packet.mjs`, `src/connectors/github/sanitize.mjs`, `src/connectors/github/snapshot.mjs`, `src/connectors/github/verdict.mjs`
- Replaced by: `native/go/internal/githubsnapshot/`
- Shown by: `native/go/internal/githubsnapshot/parity_test.go`, `native/go/internal/githubsnapshot/github_test.go`, `native/go/internal/githubsnapshot/evidence_test.go`, `native/go/internal/githubsnapshot/http_test.go`, `native/go/internal/githubsnapshot/sanitize_test.go`
- Differences: 1, see `migration/parity/121.json`
- Loaded by: 110.6, 119.1, 121.6, 122.1, 122.2, 122.4, 123.1, 123.4, 123.6
- Missing: An independent review of the native files and tests.

### 121.6, [#121](https://github.com/DeFiScoring/model/issues/121): ported, 4 files

- **test:** `test/connectors/github/evidence.test.mjs`, `test/connectors/github/github.test.mjs`, `test/connectors/github/measure.mjs`
- **fixture:** `test/connectors/github/fake.mjs`
- Replaced by: `native/go/internal/githubsnapshot/`
- Shown by: `native/go/internal/githubsnapshot/parity_test.go`, `native/go/internal/githubsnapshot/github_test.go`, `native/go/internal/githubsnapshot/evidence_test.go`, `native/go/internal/githubsnapshot/http_test.go`, `native/go/internal/githubsnapshot/sanitize_test.go`, `native/go/internal/githubsnapshot/fake_test.go`
- Loaded by: 110.6, 122.2
- Missing: An independent review of the native files and tests.

### 122.1, [#122](https://github.com/DeFiScoring/model/issues/122): ported, 18 files

- **deprecated:** `src/planning/catalog.mjs`, `src/planning/changes.mjs`, `src/planning/command.mjs`, `src/planning/evaluate.mjs`, `src/planning/experience.mjs`, `src/planning/graph.mjs`, `src/planning/history.mjs`, `src/planning/reconcile.mjs`, `src/planning/records.mjs`, `src/planning/related.mjs`, `src/planning/render.mjs`, `src/planning/schedule.mjs`, `src/planning/scopes.mjs`, `src/planning/similar.mjs`, `src/planning/spec.mjs`, `src/planning/synthetic.mjs`
- **compatibility:** `src/planning/repository.mjs`, `src/planning/text.mjs`
- Replaced by: `native/go/internal/planning/`
- Shown by: `native/go/internal/planning/vectors_test.go`, `native/go/internal/planning/spec_test.go`, `native/go/internal/planning/records_test.go`, `native/go/internal/planning/reconcile_test.go`, `native/go/internal/planning/adversarial_test.go`, `native/go/internal/planning/evaluate_test.go`, `native/go/internal/planning/synthetic_test.go`
- Differences: 5, see `migration/parity/122.json`
- Loaded by: 118.2, 118.3, 122.2, 122.3, 123.4, 123.5, 124.1, 124.3
- Missing: An independent review of the native files and tests.

### 122.2, [#122](https://github.com/DeFiScoring/model/issues/122): ported, 9 files

- **test:** `test/planning/adversarial.test.mjs`, `test/planning/connector.test.mjs`, `test/planning/evaluate.test.mjs`, `test/planning/frozen.test.mjs`, `test/planning/reconcile.test.mjs`, `test/planning/records.test.mjs`, `test/planning/related.test.mjs`, `test/planning/spec.test.mjs`
- **fixture:** `test/planning/support.mjs`
- Replaced by: `native/go/internal/planning/`
- Shown by: `native/go/internal/planning/vectors_test.go`, `native/go/internal/planning/spec_test.go`, `native/go/internal/planning/records_test.go`, `native/go/internal/planning/reconcile_test.go`, `native/go/internal/planning/adversarial_test.go`, `native/go/internal/planning/evaluate_test.go`, `native/go/internal/planning/synthetic_test.go`, `native/go/internal/planning/support_test.go`
- Loaded by: 122.3
- Missing: An independent review of the native files and tests.

### 122.3, [#122](https://github.com/DeFiScoring/model/issues/122): ported, 2 files

- **test:** `test/planning/measure.mjs`, `test/planning/speed.test.mjs`
- Replaced by: `native/go/internal/planning/bench_test.go`
- Shown by: `native/go/internal/planning/bench_test.go`, `native/go/internal/planning/adversarial_test.go`
- Missing: An independent review of the native files and tests.

### 122.4, [#122](https://github.com/DeFiScoring/model/issues/122): ported, 6 files

- **deprecated:** `src/orchestration/anchor.mjs`, `src/orchestration/command.mjs`, `src/orchestration/profiles.mjs`, `src/orchestration/queue.mjs`, `src/orchestration/run.mjs`, `src/orchestration/store.mjs`
- Replaced by: `native/go/internal/orchestration/`, `native/go/internal/worktree/`
- Shown by: `native/go/internal/orchestration/store_test.go`, `native/go/internal/orchestration/queue_test.go`, `native/go/internal/orchestration/run_test.go`, `native/go/internal/orchestration/trust_test.go`, `native/go/internal/orchestration/parity_test.go`, `native/go/internal/orchestration/old_test.go`, `native/go/internal/orchestration/dispatch_test.go`, `native/go/internal/orchestration/proc_test.go`, `native/go/internal/orchestration/command_test.go`, `native/go/internal/worktree/manager_test.go`, `native/go/internal/worktree/tree_test.go`
- Differences: 4, see `migration/parity/122.json`
- Loaded by: 110.6, 122.5, 123.1, 123.2, 123.4
- Missing: An independent review of the native files and tests.

### 122.5, [#122](https://github.com/DeFiScoring/model/issues/122): ported, 11 files

- **test:** `test/orchestration/measure.mjs`, `test/orchestration/queue.test.mjs`, `test/orchestration/run.test.mjs`, `test/orchestration/store.test.mjs`, `test/orchestration/trust.test.mjs`, `test/orchestration/workload.mjs`
- **fixture:** `test/orchestration/contend.mjs`, `test/orchestration/kit.mjs`, `test/orchestration/race.mjs`, `test/orchestration/wait.mjs`, `test/orchestration/worker.mjs`
- Replaced by: `native/go/internal/orchestration/`
- Shown by: `native/go/internal/orchestration/store_test.go`, `native/go/internal/orchestration/queue_test.go`, `native/go/internal/orchestration/run_test.go`, `native/go/internal/orchestration/trust_test.go`, `native/go/internal/orchestration/parity_test.go`, `native/go/internal/orchestration/old_test.go`, `native/go/internal/orchestration/dispatch_test.go`, `native/go/internal/orchestration/proc_test.go`, `native/go/internal/orchestration/kit_test.go`, `native/go/internal/orchestration/measure_test.go`, `native/go/internal/orchestration/property_test.go`
- Loaded by: 110.6, 123.2
- Missing: An independent review of the native files and tests.

### 123.1, [#123](https://github.com/DeFiScoring/model/issues/123): ported, 13 files

- **deprecated:** `src/engineering/command.mjs`, `src/engineering/failure.mjs`, `src/engineering/generate.mjs`, `src/engineering/history.mjs`, `src/engineering/localize.mjs`, `src/engineering/patch.mjs`, `src/engineering/repair.mjs`, `src/engineering/repeat.mjs`, `src/engineering/reporter.mjs`, `src/engineering/restricted.mjs`, `src/engineering/review.mjs`, `src/engineering/revisions.mjs`
- **compatibility:** `src/engineering/replica.mjs`
- Replaced by: `native/go/internal/repair/`
- Shown by: `native/go/internal/repair/legacy_test.go`, `native/go/internal/repair/repair_test.go`, `native/go/internal/repair/review_test.go`, `native/go/internal/repair/reports_test.go`, `native/go/internal/repair/localize_test.go`, `native/go/internal/repair/process_test.go`, `native/go/internal/repair/toolchain_test.go`, `native/go/internal/repair/challenges_test.go`, `native/go/internal/repair/refusal_test.go`
- Differences: 2, see `migration/parity/123.json`
- Loaded by: 110.6, 119.1, 123.2, 123.3, 123.4, 123.5, 124.1
- Missing: An independent review of the native files and tests.

### 123.2, [#123](https://github.com/DeFiScoring/model/issues/123): ported, 33 files

- **test:** `test/engineering/challenges/challenges.test.mjs`, `test/engineering/challenges/selfcheck.mjs`, `test/engineering/evasion.test.mjs`, `test/engineering/parts.test.mjs`, `test/engineering/repair.test.mjs`, `test/engineering/repeat.test.mjs`, `test/engineering/second-review.test.mjs`
- **fixture:** `test/engineering/challenges/heldout/api-contracts.mjs`, `test/engineering/challenges/heldout/changed-revisions.mjs`, `test/engineering/challenges/heldout/dependency-conflicts.mjs`, `test/engineering/challenges/heldout/duplicate-schedules.mjs`, `test/engineering/challenges/heldout/environment-failures.mjs`, `test/engineering/challenges/heldout/flaky-tests.mjs`, `test/engineering/challenges/heldout/hidden-regressions.mjs`, `test/engineering/challenges/heldout/incomplete-migrations.mjs`, `test/engineering/challenges/heldout/missing-timeouts.mjs`, `test/engineering/challenges/heldout/ownership-violations.mjs`, `test/engineering/challenges/heldout/second/api-contracts.mjs`, `test/engineering/challenges/heldout/second/changed-revisions.mjs`, `test/engineering/challenges/heldout/second/dependency-conflicts.mjs`, `test/engineering/challenges/heldout/second/duplicate-schedules.mjs`, `test/engineering/challenges/heldout/second/environment-failures.mjs`, `test/engineering/challenges/heldout/second/flaky-tests.mjs`, `test/engineering/challenges/heldout/second/hidden-regressions.mjs`, `test/engineering/challenges/heldout/second/incomplete-migrations.mjs`, `test/engineering/challenges/heldout/second/missing-timeouts.mjs`, `test/engineering/challenges/heldout/second/ownership-violations.mjs`, `test/engineering/challenges/heldout/second/stale-approvals.mjs`, `test/engineering/challenges/heldout/second/superficial-assertions.mjs`, `test/engineering/challenges/heldout/stale-approvals.mjs`, `test/engineering/challenges/heldout/superficial-assertions.mjs`, `test/engineering/challenges/run.mjs`, `test/engineering/fixture.mjs`
- Replaced by: `native/go/internal/repair/`
- Shown by: `native/go/internal/repair/legacy_test.go`, `native/go/internal/repair/repair_test.go`, `native/go/internal/repair/review_test.go`, `native/go/internal/repair/reports_test.go`, `native/go/internal/repair/localize_test.go`, `native/go/internal/repair/process_test.go`, `native/go/internal/repair/toolchain_test.go`, `native/go/internal/repair/challenges_test.go`, `native/go/internal/repair/refusal_test.go`, `native/go/internal/repair/kit_test.go`
- Loaded by: 110.6, 123.3
- Missing: An independent review of the native files and tests.

### 123.3, [#123](https://github.com/DeFiScoring/model/issues/123): ported, 1 file

- **test:** `test/engineering/measure.mjs`
- Replaced by: `native/go/internal/repair/bench_test.go`
- Shown by: `native/go/internal/repair/bench_test.go`
- Missing: An independent review of the native files and tests.

### 123.4, [#123](https://github.com/DeFiScoring/model/issues/123): ported, 17 files

- **deprecated:** `src/engineering/app/behaviour.mjs`, `src/engineering/app/bundle.mjs`, `src/engineering/app/command.mjs`, `src/engineering/app/dependencies.mjs`, `src/engineering/app/documents.mjs`, `src/engineering/app/evaluation/scenarios.mjs`, `src/engineering/app/families.mjs`, `src/engineering/app/inspect.mjs`, `src/engineering/app/intake.mjs`, `src/engineering/app/local-model.mjs`, `src/engineering/app/model-writer.mjs`, `src/engineering/app/probes.mjs`, `src/engineering/app/rows.mjs`, `src/engineering/app/sources.mjs`, `src/engineering/app/workbench.mjs`
- **compatibility:** `src/engineering/app/evaluation/fixtures.mjs`, `src/engineering/app/evaluation/run.mjs`
- Replaced by: `native/go/internal/engineering/`
- Shown by: `native/go/internal/engineering/behaviour_test.go`, `native/go/internal/engineering/bundle_test.go`, `native/go/internal/engineering/command_test.go`, `native/go/internal/engineering/families_test.go`, `native/go/internal/engineering/intake_test.go`, `native/go/internal/engineering/parity_test.go`, `native/go/internal/engineering/rules_test.go`, `native/go/internal/engineering/sources_test.go`, `native/go/internal/engineering/workbench_test.go`, `native/go/internal/engineering/writer_test.go`, `native/go/internal/engineering/work_test.go`, `native/go/internal/engineering/evaluation/run_test.go`
- Differences: 5, see `migration/parity/123.json`
- Loaded by: 123.1, 123.2, 123.5, 124.5, 124.6
- Missing: An independent review of the native files and tests.

### 123.5, [#123](https://github.com/DeFiScoring/model/issues/123): ported, 14 files

- **test:** `test/engineering/app/behaviour.test.mjs`, `test/engineering/app/bundle.test.mjs`, `test/engineering/app/command.test.mjs`, `test/engineering/app/families.test.mjs`, `test/engineering/app/inspect.test.mjs`, `test/engineering/app/intake.test.mjs`, `test/engineering/app/model-writer.test.mjs`, `test/engineering/app/sources.test.mjs`, `test/engineering/app/workbench.test.mjs`, `test/engineering/app/workflows-0.test.mjs`, `test/engineering/app/workflows-1.test.mjs`, `test/engineering/app/workflows-2.test.mjs`, `test/engineering/app/workflows-3.test.mjs`
- **fixture:** `test/engineering/app/kit.mjs`
- Replaced by: `native/go/internal/engineering/`
- Shown by: `native/go/internal/engineering/behaviour_test.go`, `native/go/internal/engineering/bundle_test.go`, `native/go/internal/engineering/command_test.go`, `native/go/internal/engineering/families_test.go`, `native/go/internal/engineering/intake_test.go`, `native/go/internal/engineering/parity_test.go`, `native/go/internal/engineering/rules_test.go`, `native/go/internal/engineering/sources_test.go`, `native/go/internal/engineering/workbench_test.go`, `native/go/internal/engineering/writer_test.go`, `native/go/internal/engineering/work_test.go`, `native/go/internal/engineering/kit_test.go`, `native/go/internal/engineering/evaluation/run_test.go`
- Loaded by: 123.2
- Missing: An independent review of the native files and tests.

### 123.6, [#123](https://github.com/DeFiScoring/model/issues/123): ported, 18 files

- **deprecated:** `src/operations/audit.mjs`, `src/operations/authority.mjs`, `src/operations/ci.mjs`, `src/operations/command.mjs`, `src/operations/evaluation/connected.mjs`, `src/operations/evaluation/logs.mjs`, `src/operations/evaluation/run.mjs`, `src/operations/evaluation/scenarios.mjs`, `src/operations/evaluation/world.mjs`, `src/operations/executor.mjs`, `src/operations/incident.mjs`, `src/operations/ledger.mjs`, `src/operations/operations.mjs`, `src/operations/release.mjs`, `src/operations/reviews.mjs`, `src/operations/simulator.mjs`, `src/operations/states.mjs`, `src/operations/workflow.mjs`
- Replaced by: `native/go/internal/operations/`
- Shown by: `native/go/internal/operations/states_test.go`, `native/go/internal/operations/ledger_test.go`, `native/go/internal/operations/executor_test.go`, `native/go/internal/operations/recovery_test.go`, `native/go/internal/operations/reviews_test.go`, `native/go/internal/operations/ci_test.go`, `native/go/internal/operations/guards_test.go`, `native/go/internal/operations/claims_test.go`, `native/go/internal/operations/boundaries_test.go`, `native/go/internal/operations/sabotage_test.go`, `native/go/internal/operations/crash_test.go`, `native/go/internal/operations/incident_test.go`, `native/go/internal/operations/handover_test.go`, `native/go/internal/operations/authority_test.go`, `native/go/internal/operations/evaluation/oracle_test.go`, `native/go/internal/operations/evaluation/scenarios_test.go`, `native/go/internal/operations/evaluation/command_test.go`
- Differences: 2, see `migration/parity/123.json`
- Loaded by: 123.4, 123.5, 123.8
- Missing: An independent review of the native files and tests.

### 123.7, [#123](https://github.com/DeFiScoring/model/issues/123): ported, 1 file

- **deprecated:** `src/operations/port.mjs`
- Replaced by: `native/go/internal/operations/approvals.go`, `native/go/internal/bridge/`
- Shown by: `native/go/internal/operations/service_test.go`, `native/go/internal/operations/authority_test.go`, `native/go/internal/bridge/service_test.go`, `native/go/internal/bridge/remote_test.go`
- Differences: 3, see `migration/parity/123.json`
- Loaded by: 123.6, 123.8
- Missing: An independent review of the native files and tests.

### 123.8, [#123](https://github.com/DeFiScoring/model/issues/123): ported, 22 files

- **test:** `test/operations/boundaries.test.mjs`, `test/operations/ci.test.mjs`, `test/operations/claims.test.mjs`, `test/operations/evaluation.test.mjs`, `test/operations/executor.test.mjs`, `test/operations/guards.test.mjs`, `test/operations/interop.mjs`, `test/operations/ledger.test.mjs`, `test/operations/port.test.mjs`, `test/operations/race.mjs`, `test/operations/random-0.test.mjs`, `test/operations/random-1.test.mjs`, `test/operations/random-2.test.mjs`, `test/operations/recovery.test.mjs`, `test/operations/reviews.test.mjs`, `test/operations/sabotage.test.mjs`, `test/operations/scenarios-0.test.mjs`, `test/operations/scenarios-1.test.mjs`, `test/operations/states.test.mjs`
- **fixture:** `test/operations/kit.mjs`, `test/operations/random.mjs`, `test/operations/scenarios.mjs`
- Replaced by: `native/go/internal/operations/`
- Shown by: `native/go/internal/operations/states_test.go`, `native/go/internal/operations/ledger_test.go`, `native/go/internal/operations/executor_test.go`, `native/go/internal/operations/recovery_test.go`, `native/go/internal/operations/reviews_test.go`, `native/go/internal/operations/ci_test.go`, `native/go/internal/operations/guards_test.go`, `native/go/internal/operations/claims_test.go`, `native/go/internal/operations/boundaries_test.go`, `native/go/internal/operations/sabotage_test.go`, `native/go/internal/operations/crash_test.go`, `native/go/internal/operations/incident_test.go`, `native/go/internal/operations/handover_test.go`, `native/go/internal/operations/authority_test.go`, `native/go/internal/operations/evaluation/oracle_test.go`, `native/go/internal/operations/evaluation/scenarios_test.go`, `native/go/internal/operations/evaluation/command_test.go`, `native/go/internal/operations/kit_test.go`, `native/go/internal/operations/process_test.go`
- Missing: An independent review of the native files and tests.

### 124.1, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 12 files

- **compatibility:** `evaluation/protocol/marker-trial.mjs`, `evaluation/protocol/zones.mjs`
- **fixture:** `evaluation/protocol/cli.mjs`, `evaluation/protocol/contamination.mjs`, `evaluation/protocol/exec.mjs`, `evaluation/protocol/gates.mjs`, `evaluation/protocol/holdout.mjs`, `evaluation/protocol/notes.mjs`, `evaluation/protocol/record.mjs`, `evaluation/protocol/split.mjs`, `evaluation/protocol/stages.mjs`, `evaluation/protocol/suite.mjs`
- Replaced by: `native/python/eval/dsi_eval/protocol/__main__.py`, `native/python/eval/dsi_eval/protocol/cli.py`, `native/python/eval/dsi_eval/protocol/contamination.py`, `native/python/eval/dsi_eval/protocol/exec.py`, `native/python/eval/dsi_eval/protocol/family.py`, `native/python/eval/dsi_eval/protocol/gates.py`, `native/python/eval/dsi_eval/protocol/holdout.py`, `native/python/eval/dsi_eval/protocol/marker_trial.py`, `native/python/eval/dsi_eval/protocol/notes.py`, `native/python/eval/dsi_eval/protocol/record.py`, `native/python/eval/dsi_eval/protocol/split.py`, `native/python/eval/dsi_eval/protocol/stages.py`, `native/python/eval/dsi_eval/protocol/suite.py`, `native/python/eval/dsi_eval/protocol/zones.py`
- Shown by: `native/python/eval/tests/protocol/`
- Differences: 4, see `migration/parity/124.json`
- Loaded by: 117.4, 124.3, 124.4, 124.5, 124.6, 124.8, 124.9
- Missing: An independent review of the native files and tests.

### 124.2, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 5 files

- **fixture:** `evaluation/protocol/eval-answers/families/chain.mjs`, `evaluation/protocol/eval-answers/families/engineering.mjs`, `evaluation/protocol/eval-answers/families/protocol.mjs`, `evaluation/protocol/eval-answers/families/quant.mjs`, `evaluation/protocol/eval-answers/families/repair.mjs`
- Replaced by: `native/python/eval/dsi_eval/protocol/eval-answers/families/chain.py`, `native/python/eval/dsi_eval/protocol/eval-answers/families/engineering.py`, `native/python/eval/dsi_eval/protocol/eval-answers/families/protocol.py`, `native/python/eval/dsi_eval/protocol/eval-answers/families/quant.py`, `native/python/eval/dsi_eval/protocol/eval-answers/families/repair.py`
- Shown by: `native/python/eval/tests/protocol/`
- Loaded by: 124.1, 124.3, 124.6
- Missing: An independent review of the native files and tests.

### 124.3, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 6 files

- **test:** `test/evaluation/gates.test.mjs`, `test/evaluation/marker-trial.test.mjs`, `test/evaluation/protocol.test.mjs`, `test/evaluation/stages.test.mjs`, `test/evaluation/zones.test.mjs`
- **fixture:** `test/evaluation/helpers.mjs`
- Replaced by: `native/python/eval/tests/native/readers.py`, `native/python/eval/tests/native/test_marker_trial.py`, `native/python/eval/tests/protocol/helpers.py`, `native/python/eval/tests/protocol/test_contamination.py`, `native/python/eval/tests/protocol/test_gates.py`, `native/python/eval/tests/protocol/test_stages.py`, `native/python/eval/tests/protocol/test_suite.py`, `native/python/eval/tests/protocol/test_zones.py`
- Shown by: `native/python/eval/tests/native/test_marker_trial.py`, `native/python/eval/tests/protocol/test_contamination.py`, `native/python/eval/tests/protocol/test_gates.py`, `native/python/eval/tests/protocol/test_stages.py`, `native/python/eval/tests/protocol/test_suite.py`, `native/python/eval/tests/protocol/test_zones.py`
- Loaded by: 124.8, 124.9
- Missing: An independent review of the native files and tests.

### 124.4, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 6 files

- **fixture:** `evaluation/learning/curriculum.mjs`, `evaluation/learning/dry-run.mjs`, `evaluation/learning/experiment.mjs`, `evaluation/learning/lifecycle.mjs`, `evaluation/learning/options.mjs`, `evaluation/learning/rights.mjs`
- Replaced by: `native/python/eval/dsi_eval/learning/curriculum.py`, `native/python/eval/dsi_eval/learning/dry_run.py`, `native/python/eval/dsi_eval/learning/experiment.py`, `native/python/eval/dsi_eval/learning/lifecycle.py`, `native/python/eval/dsi_eval/learning/options.py`, `native/python/eval/dsi_eval/learning/rights.py`
- Shown by: `native/python/eval/tests/runner/`, `native/python/eval/tests/learning/`
- Differences: 1, see `migration/parity/124.json`
- Loaded by: 124.5, 124.8
- Missing: An independent review of the native files and tests.

### 124.5, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 14 files

- **compatibility:** `evaluation/runner/cli.mjs`, `evaluation/runner/measures.mjs`, `evaluation/runner/members.mjs`, `evaluation/runner/report.mjs`, `evaluation/runner/role-suite.mjs`, `evaluation/runner/roles.mjs`, `evaluation/runner/score.mjs`
- **fixture:** `evaluation/runner/arms.mjs`, `evaluation/runner/mutate.mjs`, `evaluation/runner/patch-challenge.mjs`, `evaluation/runner/performance.mjs`, `evaluation/runner/regression.mjs`, `evaluation/runner/run.mjs`, `evaluation/runner/workflows.mjs`
- Replaced by: `native/python/eval/dsi_eval/runner/__main__.py`, `native/python/eval/dsi_eval/runner/arms.py`, `native/python/eval/dsi_eval/runner/cli.py`, `native/python/eval/dsi_eval/runner/measures.py`, `native/python/eval/dsi_eval/runner/members.py`, `native/python/eval/dsi_eval/runner/mutate.py`, `native/python/eval/dsi_eval/runner/patch_challenge.py`, `native/python/eval/dsi_eval/runner/performance.py`, `native/python/eval/dsi_eval/runner/process.py`, `native/python/eval/dsi_eval/runner/regression.py`, `native/python/eval/dsi_eval/runner/report.py`, `native/python/eval/dsi_eval/runner/role_suite.py`, `native/python/eval/dsi_eval/runner/roles.py`, `native/python/eval/dsi_eval/runner/run.py`, `native/python/eval/dsi_eval/runner/score.py`, `native/python/eval/dsi_eval/runner/workflows.py`
- Shown by: `native/python/eval/tests/runner/`, `native/python/eval/tests/learning/`
- Differences: 5, see `migration/parity/124.json`
- Loaded by: 124.9
- Missing: An independent review of the native files and tests.

### 124.6, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 4 files

- **compatibility:** `evaluation/runner/eval-answers/patch-challenge.mjs`
- **fixture:** `evaluation/runner/eval-answers/adjudicate.mjs`, `evaluation/runner/eval-answers/role-families-2.mjs`, `evaluation/runner/eval-answers/role-families.mjs`
- Replaced by: `native/python/eval/dsi_eval/runner/eval-answers/adjudicate.py`, `native/python/eval/dsi_eval/runner/eval-answers/patch_challenge.py`, `native/python/eval/dsi_eval/runner/eval-answers/role_families.py`, `native/python/eval/dsi_eval/runner/eval-answers/role_families_2.py`
- Shown by: `native/python/eval/tests/runner/`, `native/python/eval/tests/learning/`
- Loaded by: 124.5, 124.9
- Missing: An independent review of the native files and tests.

### 124.7, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 3 files

- **fixture:** `evaluation/runner/external/anomalies-fifth.mjs`, `evaluation/runner/external/anomalies-seventh.mjs`, `evaluation/runner/external/anomalies-sixth.mjs`
- Replaced by: `native/python/eval/dsi_eval/runner/eval-answers/anomalies_fifth.py`, `native/python/eval/dsi_eval/runner/eval-answers/anomalies_seventh.py`, `native/python/eval/dsi_eval/runner/eval-answers/anomalies_sixth.py`, `native/python/eval/dsi_eval/runner/external/detector.py`, `native/python/eval/dsi_eval/runner/external/expected.py`, `native/python/eval/dsi_eval/runner/external/feeds.py`, `native/python/eval/dsi_eval/runner/external/finality.py`, `native/python/eval/dsi_eval/runner/external/scoring.py`, `native/python/eval/dsi_eval/runner/external/tape.py`
- Shown by: `native/python/eval/tests/runner/`, `native/python/eval/tests/learning/`
- Loaded by: 124.9
- Missing: An independent review of the native files and tests.

### 124.8, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 1 file

- **test:** `test/evaluation/learning/learning.test.mjs`
- Replaced by: `native/python/eval/tests/learning/test_learning.py`
- Shown by: `native/python/eval/tests/learning/test_learning.py`
- Missing: An independent review of the native files and tests.

### 124.9, [#124](https://github.com/DeFiScoring/model/issues/124): ported, 6 files

- **compatibility:** `test/evaluation/runner/runner.test.mjs`
- **test:** `test/evaluation/runner/external.test.mjs`, `test/evaluation/runner/patch-challenge.test.mjs`, `test/evaluation/runner/performance.test.mjs`, `test/evaluation/runner/programme.test.mjs`, `test/evaluation/runner/regression.test.mjs`
- Replaced by: `native/python/eval/tests/native/test_arm_c.py`, `native/python/eval/tests/runner/test_arms.py`, `native/python/eval/tests/runner/test_external.py`, `native/python/eval/tests/runner/test_measures.py`, `native/python/eval/tests/runner/test_patch_challenge.py`, `native/python/eval/tests/runner/test_performance.py`, `native/python/eval/tests/runner/test_regression.py`, `native/python/eval/tests/runner/test_report.py`, `native/python/eval/tests/runner/test_roles.py`, `native/python/eval/tests/runner/test_run.py`, `native/python/eval/tests/runner/test_score.py`, `native/python/eval/tests/runner/test_workflows.py`
- Shown by: `native/python/eval/tests/native/test_arm_c.py`, `native/python/eval/tests/runner/test_arms.py`, `native/python/eval/tests/runner/test_external.py`, `native/python/eval/tests/runner/test_measures.py`, `native/python/eval/tests/runner/test_patch_challenge.py`, `native/python/eval/tests/runner/test_performance.py`, `native/python/eval/tests/runner/test_regression.py`, `native/python/eval/tests/runner/test_report.py`, `native/python/eval/tests/runner/test_roles.py`, `native/python/eval/tests/runner/test_run.py`, `native/python/eval/tests/runner/test_score.py`, `native/python/eval/tests/runner/test_workflows.py`
- Missing: An independent review of the native files and tests.

### 125.1, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 6 files

- **test:** `evaluation/network-coverage/bench.mjs`, `evaluation/network-coverage/mutate.mjs`
- **fixture:** `evaluation/network-coverage/coverage.mjs`, `evaluation/network-coverage/evidence.mjs`, `evaluation/network-coverage/generate.mjs`, `evaluation/network-coverage/snapshot.mjs`
- Replaced by: `native/python/eval/dsi_eval/benchmarks/measure.py`, `native/python/eval/dsi_eval/coverage/__main__.py`, `native/python/eval/dsi_eval/coverage/evidence.py`, `native/python/eval/dsi_eval/coverage/generate.py`, `native/python/eval/dsi_eval/coverage/shares.py`, `native/python/eval/dsi_eval/coverage/snapshot.py`, `native/python/eval/tests/coverage/mutate.py`
- Shown by: `native/python/eval/tests/coverage/`
- Differences: 2, see `migration/parity/125.json`
- Loaded by: 112.4, 112.5, 112.7, 125.2, 125.3, 125.4, 125.5
- Missing: An independent review of the native files and tests.

### 125.2, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 2 files

- **test:** `evaluation/network-coverage/live/child.mjs`
- **fixture:** `evaluation/network-coverage/live/compare.mjs`
- Replaced by: `native/python/eval/dsi_eval/coverage/live.py`, `native/typescript/website/jobs.mts`, `native/typescript/website/live.mts`, `native/typescript/website/no-network.mts`
- Shown by: `native/python/eval/tests/coverage/`
- Differences: 1, see `migration/parity/125.json`
- Loaded by: 125.5
- Missing: An independent review of the native files and tests.

### 125.3, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 3 files

- **test:** `evaluation/network-coverage/upstream/child.mjs`
- **fixture:** `evaluation/network-coverage/upstream/compare.mjs`, `evaluation/network-coverage/upstream/launch.mjs`
- Replaced by: `native/python/eval/dsi_eval/coverage/pinned.py`, `native/python/eval/dsi_eval/coverage/upstream.py`, `native/typescript/website/jobs.mts`, `native/typescript/website/no-network.mts`, `native/typescript/website/upstream.mts`
- Shown by: `native/python/eval/tests/coverage/`
- Differences: 1, see `migration/parity/125.json`
- Loaded by: 111.0, 125.1, 125.2, 125.4, 125.5
- Missing: An independent review of the native files and tests.

### 125.4, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 4 files

- **test:** `evaluation/network-coverage/verification/child.mjs`
- **fixture:** `evaluation/network-coverage/verification/aave.mjs`, `evaluation/network-coverage/verification/compare.mjs`, `evaluation/network-coverage/verification/history.mjs`
- Replaced by: `native/python/eval/dsi_eval/coverage/aave.py`, `native/python/eval/dsi_eval/coverage/history.py`, `native/python/eval/dsi_eval/coverage/verification.py`, `native/typescript/website/jobs.mts`, `native/typescript/website/no-network.mts`, `native/typescript/website/verification.mts`
- Shown by: `native/python/eval/tests/coverage/`
- Loaded by: 125.5
- Missing: An independent review of the native files and tests.

### 125.5, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 5 files

- **test:** `test/evaluation/network-coverage/coverage.test.mjs`, `test/evaluation/network-coverage/evidence.test.mjs`, `test/evaluation/network-coverage/live.test.mjs`, `test/evaluation/network-coverage/regression.test.mjs`, `test/evaluation/network-coverage/upstream.test.mjs`
- Replaced by: `native/python/eval/tests/coverage/test_evidence.py`, `native/python/eval/tests/coverage/test_references.py`, `native/python/eval/tests/coverage/test_shares.py`, `native/python/eval/tests/coverage/test_website.py`
- Shown by: `native/python/eval/tests/coverage/test_evidence.py`, `native/python/eval/tests/coverage/test_references.py`, `native/python/eval/tests/coverage/test_shares.py`, `native/python/eval/tests/coverage/test_website.py`
- Missing: An independent review of the native files and tests.

### 125.6, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 9 files

- **deprecated:** `src/validation/compare.mjs`, `src/validation/point-in-time.mjs`
- **compatibility:** `src/validation/packet.mjs`, `src/validation/replay.mjs`, `src/validation/robustness.mjs`, `src/validation/table-model.mjs`, `src/validation/upstream.mjs`, `src/validation/walk-forward.mjs`, `src/validation/wallet-credit-reference.mjs`
- Replaced by: `native/python/eval/dsi_eval/finance/compare.py`, `native/python/eval/dsi_eval/finance/packet.py`, `native/python/eval/dsi_eval/finance/point_in_time.py`, `native/python/eval/dsi_eval/finance/replay.py`, `native/python/eval/dsi_eval/finance/robustness.py`, `native/python/eval/dsi_eval/finance/table_model.py`, `native/python/eval/dsi_eval/finance/upstream.py`, `native/python/eval/dsi_eval/finance/walk_forward.py`, `native/python/eval/dsi_eval/finance/wallet_credit.py`, `native/python/eval/dsi_eval/finance/website.py`
- Shown by: `native/python/eval/tests/finance/`, `native/python/eval/tests/monitoring/`
- Differences: 1, see `migration/parity/125.json`
- Loaded by: 110.6, 124.5, 125.9, 125.10
- Missing: An independent review of the native files and tests.

### 125.7, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 4 files

- **compatibility:** `src/validation/kernel/canonical.mjs`, `src/validation/kernel/prng.mjs`, `src/validation/kernel/rational.mjs`, `src/validation/kernel/stats.mjs`
- Replaced by: `native/python/eval/dsi_eval/core/canonical.py`, `native/python/eval/dsi_eval/core/exact.py`, `native/python/eval/dsi_eval/core/prng.py`, `native/python/eval/dsi_eval/core/stats.py`, `native/python/eval/dsi_eval/core/times.py`
- Shown by: `native/python/eval/tests/finance/`, `native/python/eval/tests/monitoring/`
- Loaded by: 117.4, 124.1, 124.2, 124.3, 124.4, 124.5, 124.6, 124.7, 124.8, 124.9, 125.6, 125.8, 125.9, 125.10, 125.11
- Missing: An independent review of the native files and tests.

### 125.8, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 6 files

- **deprecated:** `src/validation/monitoring/delivery.mjs`, `src/validation/monitoring/detection.mjs`, `src/validation/monitoring/explain.mjs`, `src/validation/monitoring/incident-record.mjs`, `src/validation/monitoring/timeline.mjs`
- **compatibility:** `src/validation/monitoring/agent-drift.mjs`
- Replaced by: `native/python/eval/dsi_eval/monitoring/agent_drift.py`, `native/python/eval/dsi_eval/monitoring/delivery.py`, `native/python/eval/dsi_eval/monitoring/detection.py`, `native/python/eval/dsi_eval/monitoring/explain.py`, `native/python/eval/dsi_eval/monitoring/incident_record.py`, `native/python/eval/dsi_eval/monitoring/timeline.py`
- Shown by: `native/python/eval/tests/finance/`, `native/python/eval/tests/monitoring/`
- Loaded by: 124.5, 125.11
- Missing: An independent review of the native files and tests.

### 125.9, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 4 files

- **deprecated:** `src/validation/thresholds/check.mjs`, `src/validation/thresholds/product.mjs`, `src/validation/thresholds/reference.mjs`, `src/validation/thresholds/scenarios.mjs`
- Replaced by: `native/python/eval/dsi_eval/finance/thresholds/check.py`, `native/python/eval/dsi_eval/finance/thresholds/product.py`, `native/python/eval/dsi_eval/finance/thresholds/reference.py`, `native/python/eval/dsi_eval/finance/thresholds/scenarios.py`, `native/python/eval/dsi_eval/finance/website.py`
- Shown by: `native/python/eval/tests/finance/`, `native/python/eval/tests/monitoring/`
- Loaded by: 125.12
- Missing: An independent review of the native files and tests.

### 125.10, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 5 files

- **compatibility:** `test/validation/fixtures.mjs`
- **test:** `test/validation/kernel.test.mjs`, `test/validation/replay.test.mjs`, `test/validation/walk-forward.test.mjs`, `test/validation/wallet-credit.test.mjs`
- Replaced by: `native/python/eval/tests/finance/fixtures.py`, `native/python/eval/tests/finance/test_kernel.py`, `native/python/eval/tests/finance/test_replay.py`, `native/python/eval/tests/finance/test_walk_forward.py`, `native/python/eval/tests/finance/test_wallet_credit.py`
- Shown by: `native/python/eval/tests/finance/test_kernel.py`, `native/python/eval/tests/finance/test_replay.py`, `native/python/eval/tests/finance/test_walk_forward.py`, `native/python/eval/tests/finance/test_wallet_credit.py`
- Missing: An independent review of the native files and tests.

### 125.11, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 2 files

- **test:** `test/validation/monitoring/agent-drift.test.mjs`, `test/validation/monitoring/monitoring.test.mjs`
- Replaced by: `native/python/eval/tests/monitoring/test_agent_drift.py`, `native/python/eval/tests/monitoring/test_explain.py`, `native/python/eval/tests/monitoring/test_timeline.py`
- Shown by: `native/python/eval/tests/monitoring/test_agent_drift.py`, `native/python/eval/tests/monitoring/test_explain.py`, `native/python/eval/tests/monitoring/test_timeline.py`
- Missing: An independent review of the native files and tests.

### 125.12, [#125](https://github.com/DeFiScoring/model/issues/125): ported, 1 file

- **test:** `test/validation/thresholds/thresholds.test.mjs`
- Replaced by: `native/python/eval/tests/finance/test_thresholds.py`
- Shown by: `native/python/eval/tests/finance/test_thresholds.py`
- Missing: An independent review of the native files and tests.

### 126.1, [#126](https://github.com/DeFiScoring/model/issues/126): ported, 6 files

- **compatibility:** `benchmarks/hardware/inventory.mjs`
- **test:** `benchmarks/hardware/reliability.mjs`
- **fixture:** `benchmarks/hardware/cli.mjs`, `benchmarks/hardware/manifest.mjs`, `benchmarks/hardware/runtime.mjs`, `benchmarks/hardware/trials.mjs`
- Replaced by: `native/python/eval/dsi_eval/benchmarks/__main__.py`, `native/python/eval/dsi_eval/benchmarks/budget.py`, `native/python/eval/dsi_eval/benchmarks/inventory.py`, `native/python/eval/dsi_eval/benchmarks/reliability.py`, `native/python/eval/dsi_eval/benchmarks/runtime.py`, `native/python/eval/dsi_eval/benchmarks/served.py`, `native/python/eval/dsi_eval/benchmarks/sheets.py`, `native/python/eval/dsi_eval/benchmarks/trials.py`
- Shown by: `native/python/eval/tests/benchmarks/`
- Differences: 1, see `migration/parity/126.json`
- Loaded by: 126.2, 126.3, 126.4
- Missing: An independent review of the native files and tests.

### 126.2, [#126](https://github.com/DeFiScoring/model/issues/126): ported, 8 files

- **compatibility:** `benchmarks/scaling/search-child.mjs`, `benchmarks/scaling/search.mjs`, `benchmarks/scaling/specialists.mjs`
- **fixture:** `benchmarks/scaling/cli.mjs`, `benchmarks/scaling/economics.mjs`, `benchmarks/scaling/replay.mjs`, `benchmarks/scaling/stress.mjs`, `benchmarks/scaling/throughput.mjs`
- Replaced by: `native/python/eval/adapters/repository_search.py`, `native/python/eval/dsi_eval/benchmarks/__main__.py`, `native/python/eval/dsi_eval/benchmarks/economics.py`, `native/python/eval/dsi_eval/benchmarks/made_up.py`, `native/python/eval/dsi_eval/benchmarks/rates.py`, `native/python/eval/dsi_eval/benchmarks/replay.py`, `native/python/eval/dsi_eval/benchmarks/scaling.py`, `native/python/eval/dsi_eval/benchmarks/search.py`, `native/python/eval/dsi_eval/benchmarks/specialists.py`, `native/python/eval/dsi_eval/benchmarks/stress.py`, `native/python/eval/tests/native/test_search_bench.py`
- Shown by: `native/python/eval/tests/benchmarks/`
- Differences: 2, see `migration/parity/126.json`
- Loaded by: 126.4
- Missing: An independent review of the native files and tests.

### 126.3, [#126](https://github.com/DeFiScoring/model/issues/126): ported, 1 file

- **compatibility:** `test/hardware/hardware.test.mjs`
- Replaced by: `native/python/eval/tests/benchmarks/test_hardware.py`, `native/python/eval/tests/benchmarks/test_local.py`
- Shown by: `native/python/eval/tests/benchmarks/test_hardware.py`, `native/python/eval/tests/benchmarks/test_local.py`
- Missing: An independent review of the native files and tests.

### 126.4, [#126](https://github.com/DeFiScoring/model/issues/126): ported, 2 files

- **compatibility:** `test/scaling/scaling.test.mjs`, `test/scaling/specialists.test.mjs`
- Replaced by: `native/python/eval/tests/benchmarks/test_rates.py`, `native/python/eval/tests/benchmarks/test_scaling.py`, `native/python/eval/tests/benchmarks/test_specialists.py`
- Shown by: `native/python/eval/tests/benchmarks/test_rates.py`, `native/python/eval/tests/benchmarks/test_scaling.py`, `native/python/eval/tests/benchmarks/test_specialists.py`
- Missing: An independent review of the native files and tests.
