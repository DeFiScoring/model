# Market, order and renewal assurance

[Model #332](https://github.com/DeFiScoring/model/issues/332) consumes an effective-dated policy for the exact seller, fictional market, business or consumer audience, permitted and excluded purposes, terms version, currency, and minor-unit exponent. Supply current independently verified policy digests as of the replay time. The checkout must name the same policy receipt. A change to its terms, contact, authority or expiry changes the digest, so reusing its identifier cannot substitute an amended policy. Missing tax authority or an unknown tax amount leaves the order unverified. The evaluator checks the supplied amounts and treatment without deriving legal obligations or rates.

The checkout digest binds the offer revision and policy, disclosed amounts, discount expiry, tax treatment, cadence and first renewal amount. For example, a list amount of 125 less a discount of 25 plus 9 exclusive tax is 109 due. An invoice of 109 and a linked credit of 35 yield a documented net of 74. Reconcile settlement separately with [model #325](https://github.com/DeFiScoring/model/issues/325). A required invoice cannot be substituted with a receipt. A matching receipt corroborates the invoice without duplicating its amount.

The first renewal checks an observed charge against the accepted checkout and a timely matching notice. A changed amount requires new consent. A cancellation effective at or before the renewal blocks it. Discretionary AI usage requires its own consent.

## Synthetic acceptance matrix

| Audience | Evidence | Expected result |
| --- | --- | --- |
| Personal consumer | Approved fictional market policy, exact exclusive tax, timely discount and required invoice | Match |
| Personal consumer | Discount expires at checkout, tax evidence is missing, or the invoice is missing | Blocked for expiry or unverified for missing evidence |
| Professional advisor | Business policy explicitly permits internal use and all amounts reconcile | Match |
| Professional advisor | Policy excludes client reports | Blocked for that purpose |
| Enterprise | Business team scope, approved policy and exact billing evidence | Match |
| Any | Renewal charge or notice differs from the accepted first renewal amount | New consent required |
| Any | Issued invoice has a one-unit variance, mismatched order or different tenant | Blocked |

## Pinned review and outstanding evidence

At Git revision [`cd2ae32530765360e5ebe5626f2a2e4c8bad7a59`](https://github.com/DeFiScoring/website/tree/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59), the checkout request enables promotion codes. The source establishes neither the final accepted total nor the renewal disclosure for a particular customer. The recorded regulatory-perimeter decision leaves target customer types and jurisdictions unstated, and records legal review as uncommissioned. The live merchant, tax settings and invoices need independent evidence. [Checkout builder](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/lib/stripe.js#L90-L102) · [Perimeter decision](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/docs/decisions/regulatory-perimeter.md#L39-L48) · [Configuration decision](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/docs/decisions/live-config-verification.md).

| Owner | Redacted handoff for independent review |
| --- | --- |
| Counsel and owner | Confirm seller, intended audiences, permitted markets and purposes, and exclusions. Determine required cancellation and withdrawal rights separately from voluntary guarantees. Date the decision and nominate a steward for expiry. [Perimeter #544](https://github.com/DeFiScoring/website/issues/544) |
| Finance and billing | Supply reviewed tax settings and invoice obligations. Compare the accepted checkout, renewal notice and charge, and corrected invoice or credit for one authorised synthetic order per scope. Assign a reviewer to refresh tax and invoice evidence. [Configuration #543](https://github.com/DeFiScoring/website/issues/543) |
| Product and support | Supply evidence of the exact terms shown, support contact, cancellation sequence, and invoice correction route. Refresh after a price, purpose or terms change. [Naming #545](https://github.com/DeFiScoring/website/issues/545) · [Launch evidence #331](https://github.com/DeFiScoring/model/issues/331) · [Commercial parent #322](https://github.com/DeFiScoring/model/issues/322) |

From `native/python` run `uv run --frozen pytest -q tests/commercial/test_order.py`. The seeded 1,000-order replay shuffles credits and invoices, expects 950 reconciled orders with one duplicate each and 50 missing invoices, and independently checks 40 excluded scope assessments.
