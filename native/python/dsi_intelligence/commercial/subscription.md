# Subscription access assurance

The independent Python check accepts an observed subscription, a versioned price mapping, reviewed issuers and a frozen UTC time in milliseconds. Payment and clearance evidence must bind the workspace, account, subscription, item and price. Verified payment also identifies an invoice and its covered period. Provider periods use seconds for both start and end. The selected item and legacy period must agree when both are supplied. Access opens at the later of the invoice and subscription starts and ends at the earlier exclusive cutoff. A reviewed grace clearance has a fixed limit. [Model #323](https://github.com/DeFiScoring/model/issues/323)

| Collection state | Evidence required for access |
| --- | --- |
| Active, past due | Confirmed paid-through receipt and matching period. Past due can extend through a bounded, reviewed grace period. |
| Trialing | Scoped trial clearance within its approved interval and the billing period. |
| Incomplete | Pending until collection is verified. |
| Unpaid, paused, incomplete expired, canceled | Denied. |
| Unknown or inconsistent facts | Pending review. |

An active synthetic subscription with matching periods and a paid-through time of 1,800,000,000,000 ms is allowed at 1,799,999,999,999 ms and expires one millisecond later. `compare` expects separately observed middleware, scheduled SQL, membership and checkout behavior. A billing identity can remain reserved while service is denied. `replay` checks event identity, verified account-wide order and authorized replacement linkage. A conflicting event at an earlier sequence sends the account history for review. The advisory decision deals only with access.

## Pinned product replay

At website revision `cd2ae32530765360e5ebe5626f2a2e4c8bad7a59`, the subscription writer and tier helpers ran from immutable Git blobs in a Node 22 VM with a fixed clock, synthetic provider data and an in-memory row adapter. The scheduled access predicate ran against the same row in SQLite. The paired test reads the redacted capture and asserts all seven outcomes.

| Synthetic provider observation | Period written | Middleware and scheduled SQL grant paid access | Advisory access |
| --- | --- | --- | --- |
| Unpaid, past legacy end | Yes | Yes | Denied |
| Initial payment expired, past legacy end | Yes | Yes | Denied |
| Canceled control | Yes | No | Denied |
| Active with item-only end at the cutoff | No | Yes | Denied |
| Active with legacy end and cancellation at the cutoff | Yes | No | Denied |
| Active with legacy end and no cancellation at the cutoff | Yes | Yes | Denied |

At the exact legacy cancellation boundary, checkout reserved the subscription identity while paid access was denied. Membership behavior and the configured event and retrieval API versions still require evidence. The product integration should preserve both collection state and the exact invoice period of the selected price item. [Pinned writer](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/handlers/billing.js#L347-L389) · [Tier predicates](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/lib/tiers.js#L97-L127) · [Checkout reservation](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/handlers/billing.js#L45-L56)

Product billing owners should preserve raw collection state, select the exact priced item, and use one effective-rights decision across access consumers. Reconcile ambiguous historical records under review before broadening service and verify both legacy and item-period provider shapes. Keep replacement and duplicate-delivery coverage. Commercial sign-off still requires redacted product parity and a separately authorized synthetic sandbox rehearsal. [Configuration #543](https://github.com/DeFiScoring/website/issues/543), [access fixtures #223](https://github.com/DeFiScoring/website/issues/223), [webhook deduplication #87](https://github.com/DeFiScoring/website/issues/87), [commercial parent #322](https://github.com/DeFiScoring/model/issues/322).

From `native/python` run the frozen synthetic tests. The evidence check verifies the six product blobs and can also compare a fresh redacted probe capture supplied through `--capture`.

```sh
uv run --frozen pytest -q tests/commercial/test_subscription.py
python tests/commercial/verify_website_payment_evidence.py --website-git "$WEBSITE_GIT"
```
