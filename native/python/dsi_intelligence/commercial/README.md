# Commercial evaluation and dated review

## Dated lending review

[Model #326](https://github.com/DeFiScoring/model/issues/326) compares two frozen synthetic Compound III account observations on Ethereum. The supported case has one collateral asset, one debt asset, a fixed borrow index and dated market factors. Supply the deployment and account, method and source revisions, finalized block, event and knowledge times, raw units, decimal scales, USD price vintages, the times those prices became known and evidence digests. The caller supplies authorized observations, withdrawals, canonical blocks, allowed surfaces and a trusted replay such as the registered domain-tools client.

Every account row binds a replayed `lending.comet.account/1` receipt to the exact account, position inputs, prices, evidence and cutoff. The report checks collateral and debt independently using exact rational units, then uses the Rust result for the liquidation threshold, flag and account borrowing capacity. A missing, incomplete, mismatched or scenario receipt withholds observed figures. Values that cannot be represented exactly at the supported scale also withhold the review. The published output records the observed basis, unit, source and view revisions and receipt digest for each account.

The frozen review describes 1–2 March 2026. Two synthetic ETH remain in collateral while the price moves from USD 1,250 to USD 1,000. Marked collateral falls from USD 2,500 to USD 2,000 through valuation. Debt rises from USD 1,000 to USD 1,200 through new exposure. The liquidation threshold falls from USD 2,000 to USD 1,600. Account borrowing capacity falls from 750 to 200 synthetic base tokens. The receipt gives the account limit. Market cash, execution depth and slippage remain unobserved. Neither dated account is liquidatable at its respective snapshot. A change in model, method or market factors is identified before amounts are attributed. Incompatible or missing positions produce an indeterminate result and cannot be treated as zero.

Later on 2 March, the corrected source revises the second debt value to USD 1,100 for the same block. The correction links to the original digest and records the USD -100 adjustment separately from the revised USD +100 exposure change between dates. The original as-of view retains the information available at its cutoff. A current review marks affected old copies as superseded. Disconnected recipients need a current revision check when they reconnect. A withdrawal prevents a cited observation from appearing current.

### Synthetic comprehension cases

| Question to ask a reader | Evidence the explanation must convey |
| --- | --- |
| Did the borrower remove collateral? | Both days show two units. Collateral fell USD 500 because price changed. |
| Did the debt token depeg or did the borrower take on more debt? | In the frozen review the price held at USD 1 and debt grew by USD 200. In the separate depeg case, token units stayed constant and marked debt fell USD 100. |
| Does 200 units of borrowing capacity mean 200 units can be withdrawn from the market? | The figure is the receipt-backed borrowing capacity in the named base asset. The review has no market-liquidity observation or trade quote. |
| Was USD 100 repaid between the second report and its correction? | Both values describe the same block. USD -100 is a source correction and the revised exposure change across the two dates is USD +100. |
| What does an absent second position mean? | The comparison is indeterminate. The remaining figures describe the first observed position. |
| Can a scenario receipt be read as an observed account balance? | The observed report withholds it. A scenario needs its own identified evidence and labelled presentation. |
| Can an offline copy discover a later correction by itself? | It needs a visible revision check against current evidence when it reconnects. |

These cases are deterministic checks of the explanation and its limits. Human comprehension testing remains separate.

### Surface evidence and product handoff

The module compares exact typed observations from the app, report, CSV, JSON, PDF and offline paths before display rounding. Keep reason codes for unavailable, omitted and denied surfaces. The synthetic review reconciles the authorized paths and explicitly denies the PDF in its test policy. The same receipt-bound fields must be projected after formatting. The offline result carries a revision-check requirement.

At pinned website revision [`cd2ae32530765360e5ebe5626f2a2e4c8bad7a59`](https://github.com/DeFiScoring/website/tree/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59), the offline packet and multi-wallet snapshot changes had merged. Verify deployed rendering, report and export permissions, offline revision UX and any product-specific comprehension outcomes with permitted evidence under [model #322](https://github.com/DeFiScoring/model/issues/322). Product acceptance stays with its owners. [Two-reader product acceptance #803](https://github.com/DeFiScoring/website/issues/803) · [Personal report #871](https://github.com/DeFiScoring/website/issues/871) · [Cross-surface decision #872](https://github.com/DeFiScoring/website/issues/872).

The independent native calculations are checked against hand-worked fixtures without changing the coverage oracle in [model #293](https://github.com/DeFiScoring/model/issues/293). The exact receipt, field, unit and observed basis are available for the specialist explanation and the hypothetical case stays outside the observed totals. The report has its own local representation pending a reviewed offline product projection. [Specialist #291](https://github.com/DeFiScoring/model/issues/291) · [Offline projection #309](https://github.com/DeFiScoring/model/issues/309).

### Reproduce

Build the pinned synthetic Rust runner and run the two Python environments. Supply the expected build SHA-256 from the reproducibility record. The example uses a synthetic receipt build identity and no authority session.

```sh
cargo build --manifest-path native/rust/Cargo.toml --locked --offline -p dsi-domain-tools --example answer_pack
export DSI_DOMAIN_PROGRAM="$(pwd)/native/rust/target/debug/examples/answer_pack"
export DSI_DOMAIN_PROGRAM_SHA256="<verified sha256>"
cd native/python
uv run --offline --frozen --python 3.12 pytest -q tests/commercial/test_review.py
uv run --offline --frozen --python 3.13 pytest -q tests/commercial/test_review.py
uv run --offline --frozen --python 3.12 python tests/commercial/bench_review.py
```

The benchmark uses a frozen clock and 1, 100 and 1,000 positions per view. A bounded stand-in supplies synthetic receipts for the Python measurement. The installed Rust integration runs separately. A missing binary leaves that check unrun.

## Paid review evaluation audit

This offline validator uses the four-arm design in the product evaluation
proposal and checks the product price fixture at website commit
`bcb131c508949493b787e931688a3d2dcaf82f7f`. It does not import either the website
billing code or the internal DSI economics model.

Freeze and digest a plan with six strata and twenty held-out cases per stratum,
the incident and regression groups, evidence and deterministic reference digests,
the four model configurations, approved adjudicators, the scorer and the tariff
revision. Each result binds exactly one case and arm to that plan. Include every
material annotated numeric assertion as an exact integer, unit, reference field
and receipt digest. Warnings have explicit identifiers. The audit derives missing
warnings and altered assertions from the frozen references, then checks the
independent verdict and delivery outcome. It tracks unrun arms explicitly.
`compare_settings` validates that equal spending and ordinary settings use the
same cases, arm identities and evidence.

Untrusted, estimated or unobserved usage is nonbillable. Input counts include
recorded cached input, and output counts include recorded reasoning. Receipt
replay checks quote, reservation, usage settlement, reversal and statement in
integer nano-USD. Provider neurons, provider cost, customer tariff and observed
review time have separate fields. Aggregate first and retain sub-micro-dollar
residuals. An interrupted attempt is visible and blocks an audit decision until
reconciled. Duplicate receipts and charges are errors. A failed AI route must
preserve the base report, fall back to the template and have no customer debit.

The quality criterion is an eligible-subset improvement of five percentage
points with a paired incident bootstrap interval above zero. Observed human
review time has a separate fifteen percent criterion. Simulated review times
cannot satisfy it. The audit emits evidence about a study and cannot open a
commercial route. The product pilot owners supply independent judgments,
verified provider settlement evidence and the approved quality decision.

Run the original synthetic fixture using:

```sh
cd native/python
uv run --frozen pytest -q tests/commercial/test_paid_ai.py
```

At the fixture tariffs, three 2,000/350-token smaller calls and one 3,000/450-token
larger call reconcile to 2,902,500 nano-USD. Splitting the total once produces
2,902 whole micro-USD with 500 nano-USD residue. Rollback removes the advisory
validator. The product keeps its existing authoritative report and permissions.
