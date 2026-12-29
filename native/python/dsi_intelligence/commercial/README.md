# Dated lending review

`reconstruct` compares two frozen synthetic Comet observations on
Ethereum. Each carries an account and deployment identity, a block and
effective time, a knowledge time, raw token units, decimal scales,
USD price and vintage, method and model revision, and evidence digests.
The caller supplies the authorized observations, the canonical block
view for the stated cutoff and the allowed surface names. This checker
uses those inputs and supplies no publication permission.

Accounts with different identities are reviewed separately. For a
compatible pair of legs, the exposure driver values the change in units
at the old price. The valuation driver applies the change in price to
the new units. Their sum reconciles the change in marked USD. A change
in model or method revision is labelled before any financial attribution
is attempted. Incompatible scopes produce an indeterminate result.

The frozen example observes two units of synthetic ETH and USD 1,000
of debt on 1 March 2026. On 2 March the collateral reprices from USD
1,250 to USD 1,000 per unit, and debt increases to USD 1,200. The
review attributes USD -500 to valuation and USD 200 to exposure. The
fixture reader works those amounts out from the inputs, and a separate
native Comet calculation verifies both observed days, including the
liquidation limit. The report comparisons use exact decimal or rational
amounts before display rounding.

A correction has its own knowledge time and the digest of the original
later observation. It can revise only that same dated block. A
historical query shows what was known at its cutoff. A current query
identifies the older observed output as superseded. Offline copies
always carry a revision-check requirement. Reconnecting and checking a
current correction feed are tasks for the caller.

## Surface evidence and product handoff

The module compares typed observations from synthetic report, CSV,
JSON, app and offline fixtures. Omitted, denied and unavailable
observations require explicit reasons. The fixture includes a denied
PDF case. Testing product-rendered app and PDF output, product
permission checks, and offline-client revision UX requires separate
approved evidence. Those product acceptance items stay with #322
and the product owners. The pinned references below were read via Git
objects at `bcb131c508949493b787e931688a3d2dcaf82f7f`. The two
referenced product changes #1794 and #1802 had merged when checked.
[Offline packet](https://github.com/DeFiScoring/website/blob/bcb131c508949493b787e931688a3d2dcaf82f7f/docs/data-contracts/offline-packet.md)
[Report export](https://github.com/DeFiScoring/website/blob/bcb131c508949493b787e931688a3d2dcaf82f7f/docs/data-contracts/risk-pro-report-export.md)

The checker returns `unavailable` for unusable source observations.
It returns `partial` for an indeterminate comparison, incomplete
surface evidence or a mismatch. A denied surface with the required
disposition and reason can satisfy the chosen policy. A `full` result
applies to the supplied synthetic projections and their declared scope.

## Reproduce

Build the example from the pinned model revision using
`cargo build --manifest-path native/rust/Cargo.toml --locked --offline -p dsi-domain-tools --example answer_pack`.
From `native/python`:

```sh
export DSI_DOMAIN_PROGRAM="$(cd ../rust && pwd)/target/debug/examples/answer_pack"
export DSI_DOMAIN_PROGRAM_SHA256="$(sha256sum "$DSI_DOMAIN_PROGRAM" | cut -d ' ' -f1)"
uv run --frozen --python 3.12 pytest -q tests/commercial/test_review.py
uv run --frozen --python 3.13 pytest -q tests/commercial/test_review.py
PYTHONPATH=tests/commercial uv run --frozen python tests/commercial/bench_review.py
```

The workload uses 1, 100 and 1,000 positions, a frozen clock and the
same two snapshot shapes. It separately measures latency and peak
Python allocations. Seven samples per size on a shared host gave median
times of 0.305, 60.154 and 804.634 ms, with allocation peaks of 5,994,
279,652 and 2,974,244 bytes. These measurements cover the Python review.

All 14 tests passed on Python 3.12 and 3.13 with the installed Rust
example, including exact agreement on both dated frames. The tests
withhold totals for one unsupported method and one incomplete account
shape. They also exercise denial, stale and future facts, reorganized
blocks, changed models, incorrect units and duplicate exposure. A
missing executable is reported as an unrun integration check. Rolling
back removes this optional advisory check.
