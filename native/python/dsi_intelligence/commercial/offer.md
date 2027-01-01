# Offer and quota assurance

[Model #324](https://github.com/DeFiScoring/model/issues/324) compares an offer using independently captured observations of the published promise, entitlement policy, usage display, effective enforcement and delivered release. Supply version 1 observations with a source Git revision, capture and expiry times, the exact workspace and member role, and the feature, purpose and audience. Missing, stale, conflicting or foreign evidence cannot confirm a promise. Compare rollout, cancellation effects and use rights separately from numeric allowances.

The advisory quota check consumes a catalog at the same revision and a current usage observation in the same scope, unit and window. For example, 9 used plus 1 requested against a cap of 10 is within the limit. The next request at 10 used exceeds it. Disabled, absent, metered, negotiated and explicitly unbounded limits have distinct outcomes. A negotiated limit needs a capped override for the exact scope with a current interval and a verified issuer. Quota agreement alone grants no report access.

## Synthetic acceptance matrix

| Audience | Offer and evidence | Expected result |
| --- | --- | --- |
| Personal | Pro local PDF with current matching release, rollout, personal use and cancellation evidence | Match |
| Personal | The same feature with a disabled rollout on the delivered release | Mismatch |
| Professional advisor | Plus client PDF with a personal or professional internal-use licence | Client delivery licence missing |
| Enterprise | Team PDF with matching current internal professional-use evidence | Match |
| Enterprise | Client PDF using an internal professional-use licence | Client delivery licence missing |
| Enterprise | Client PDF with current matching client-delivery evidence across all five surfaces | Synthetic match |
| Enterprise | Unbounded promise against a finite cap and a stale release | Limit mismatch and release unverified |

## Pinned website observations

Reviewed Git revision [`cd2ae32530765360e5ebe5626f2a2e4c8bad7a59`](https://github.com/DeFiScoring/website/tree/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59). In an offline Node 22 VM the existing helpers allowed one unit of an unregistered synthetic key and returned a display maximum of zero. The test stores the two observed values and requires the independent quota check to return `unverified/unknown_limit`. To reproduce the observation, evaluate the pinned tier module with a disposable runtime, then compare its decision and display helpers using plan Pro and key `qa.unregistered`. Route use and deployment remain unverified. [Tier helpers](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/lib/tiers.js#L83-L94) · [Quota handler](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/handlers/quota.js#L116).


All nine quota-display keys are present in each of the four ten-key tier catalogs. The remaining key is the history duration, which the history handler applies separately. The worker source scan found no call to the permissive helper outside its definition. The separate quota consumer refuses zero from the display helper before updating usage. The demonstrated discrepancy is therefore at the helper level. [Display key sets](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/handlers/quota.js#L31-L48) · [History cap](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/handlers/health-score.js#L140-L148) · [Quota consumer](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/lib/tiers.js#L209-L214).

| Source behavior at the pinned revision | Evidence or decision needed |
| --- | --- |
| Pricing selects the Pro local report path when its report flag is enabled. The flag-off branch shows a separate Plus PDF row. The checked-in site default is off. Plan-rights code distinguishes creating new reports from portability of existing reports after expiry. | Product and release owners should exercise both flag branches, separation from issued and team reports, and post-cancellation portability on the delivered revision. [Pricing](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/pricing/index.html#L173-L205) · [Site default](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/_config.yml#L93) · [Plan rights](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/lib/plan-rights.js#L39-L48) · [Personal reports #871](https://github.com/DeFiScoring/website/issues/871) |
| The pricing comparison describes Enterprise linked wallets and history as unlimited. The tier defaults define finite caps of 100,000 linked wallets and 36,500 history days. | Entitlement owners should confirm effective enforcement and overrides, audit all referenced keys, and align the finite limits with approved contract or fair-use language. [Pricing](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/pricing/index.html#L154-L160) · [Tier defaults](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/lib/tiers.js#L65-L79) · [Wallet enforcement](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/handlers/wallets.js#L126-L141) · [Access fixtures #223](https://github.com/DeFiScoring/website/issues/223) |
| The terms limit the data licence to personal, non-commercial use. | Commercial and legal owners should supply approved client-delivery rights and the supported audience before confirming a professional offer. [Terms](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/terms.md#L28-L34) · [Perimeter #544](https://github.com/DeFiScoring/website/issues/544) · [Commercial parent #322](https://github.com/DeFiScoring/model/issues/322) |

From `native/python` run `uv run --frozen pytest -q tests/commercial/test_offer.py`. The suite checks all four plans at numeric boundaries and compares a 1,000-row shuffled fixture against the same authoritative expected result.
