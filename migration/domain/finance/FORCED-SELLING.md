# Forced selling order-book depth

The Rust `stress.cascade` oracle adapter uses `dsi-risk::forced_selling`.
The corresponding domain tool is `stress.forced_selling`. It models one
asset with stated prices, bids, thresholds, bonuses and close factors.
This scenario uses up bids in price order and permits sales at a loss.
The separate `stress.break_even_cascade` model has its own execution
rule and results.

The working book removes each fully consumed bid from the front. Partially
filled bids keep their remaining size. A live oracle
with no remaining bid has no closing price even if the liquidation repaid
all debt. A frozen oracle retains its price. The hand-worked tests check
repayment and collateral conservation, bidder and borrower order,
settlement with a loss, depleted bids, zero debt and a round cap.

## Reproduce

From the repository root:

```sh
cargo test --manifest-path native/rust/Cargo.toml --locked --offline --release \
  -p dsi-risk --test forced_selling --test oracle
cargo run --manifest-path native/rust/Cargo.toml --locked --offline --release \
  -p dsi-risk --example forced_selling_load
```

For the baseline, copy the example into a separate worktree at
`1d7a4b12f8fe32fd9fbdee9d06f9f974eedc862d` and run the same command there.
Use the same toolchain and machine for both builds. The example runs 15
samples at 256 rounds with 4,096 levels and 512 rounds with 8,192
levels. Its timed section includes sorting, exact scenario execution and
construction of the outcome. Both workloads use one unit per bid and
leave resting depth after the last repayment. The tests separately
exercise losses, partly filled bids and complete depletion.

For an independent comparison, generate public `dsi_eval.finance vectors`
at seeds 1 and 13 with 1,400 and 2,800 cases. Feed only `cases.jsonl` to
the baseline and changed `oracle_answers` binaries and run the existing
`dsi_eval.finance judge` against each result. Session 12 retains the
expected output generator and privately generated cases.

Rolling back restores the previous vector-based bid consumption. Outputs
and receipts produced before rollback are compatible. Measurements apply
to these deterministic scenarios with synthetic inputs.
