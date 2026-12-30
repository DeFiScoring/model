# Refund and invoice assurance

For [model #325](https://github.com/DeFiScoring/model/issues/325), `eligibility` requires a supplied, effective policy from a verified reviewer and a scoped, undisputed capture. The fixtures vary days 13, 14 and 15 and the inclusion of the exact 14-day instant. The validator implements elapsed UTC days when explicitly reviewed. Local calendar policy and ambiguous rights require review.

`replay` binds workspace, account, order, invoice, payment, currency and integer minor units to one business intent and retry key. A dispatch attempt reserves the amount. After a lost reply, a provider acceptance must be reconciled against the original reference. An absent result permits a retry only when the original intent has no provider reference and the retry has its own audit entry. A separately authorized partial refund needs a fresh intent and enough remaining capture balance.

Provider acceptance before retry supersedes an earlier absent result. An older positive callback that conflicts with the retry record pauses dispatch for reconciliation. A failure reported without the known provider reference keeps the accepted amount reserved. Settlement requires an observed amount and currency for the same intent. A conflicting observation leaves the affected invoice unverified.

Cash settlement and audit completeness are recorded separately. For example, a subtotal of 105 plus 15 tax less 20 prepayment credit yields 100 due. A verified settlement of 35 leaves 65 net. A pending refund leaves captured cash at 100. A subsequent dispute sends that reconciliation to review.

## Pinned product observation

At website revision `cd2ae32530765360e5ebe5626f2a2e4c8bad7a59`, the Git-pinned refund helper sent a mocked request with the idempotency header absent. The synthetic provider returned a pending response. Separately, the admin source looks in five recent invoices and recognizes the charge field alone. Product regression coverage should include an earlier eligible invoice and the configured provider payment representations. [Client request options](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/lib/stripe.js#L62-L74) · [Refund helper](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/lib/stripe.js#L148-L159) · [Admin handler](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/worker/handlers/admin/subscriptions.js#L118-L178)

## Support and finance handoff

1. Acknowledge the request and verify the original invoice, selected capture, amount available and agent permission. Connect earlier, split or disputed payments to the original evidence or escalate.
2. Use the reviewed jurisdiction, timezone and eligibility boundary. Escalate missing or ambiguous policy, including possible mandatory rights or a request exactly at the cutoff.
3. Persist an audit intent and the provider idempotency binding before dispatch. If the result is unknown, tell the customer the request is under review and reconcile before retrying. Record delays and escalate through the approved support route and hours.
4. After verified settlement, reconcile the amount and related credit or correction. Notify the customer and retain only records authorized by the reviewed policy. Verify cancellation independently.

In a separately authorized no-money sandbox, finance and support should independently verify provider acceptance followed by a lost reply, duplicate delivery, stable-key reconciliation, an earlier invoice, independent partial payments, failed audit writes and settlement. Model fixtures provide expectations for that rehearsal. Owner decisions on jurisdiction, eligibility, timing, taxes and remedies remain open. [Configuration #543](https://github.com/DeFiScoring/website/issues/543), [admin #819](https://github.com/DeFiScoring/website/issues/819), [commercial parent #322](https://github.com/DeFiScoring/model/issues/322).

Run the frozen synthetic tests and verify the source used by the redacted observation from `native/python`. The retry fixture covers 1,000 redeliveries of one retry within a single business operation.

```sh
uv run --frozen pytest -q tests/commercial/test_refund.py
python tests/commercial/verify_website_payment_evidence.py --website-git "$WEBSITE_GIT"
```
