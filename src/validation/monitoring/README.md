# Alert timelines and explanations (#26)

Everything here is inert and synthetic. No code can reach a person, a queue, a network address or a customer-facing route, and no model is called.

| File | Purpose |
|---|---|
| `timeline.mjs` | Independent replay of crossings, hysteresis, dwell, coverage loss and recovery; the timeline as known at a past time; ledger and incidents |
| `delivery.mjs` | Notices sent to in-memory sinks only. A lost acknowledgement stays `unresolved`. |
| `detection.mjs` | Shared repricing against a fixed schedule: lead time, misses, false alerts and duplicates |
| `explain.mjs` | Checks a generated explanation against a deterministic fact record |

**Corrections.** A revised reading never rewrites history. The ledger keeps the first entry and adds `retracted` or `amended` with the time the revision arrived. An incident keeps one id through all of it.

**Explanations.** A draft is a list of typed claims with text. The checker recomputes each claim, and accepts text only when every number is the declared rendering of the named field and every word is in a small fixed vocabulary, a field label or the subject's name. Advice, certainty, causes, other protocol names and copied instructions fail because the checker cannot verify them, not because they are on a list. A refused draft becomes the deterministic template. A withdrawn, stale, altered or other-tenant record shows no number at all.

**Checked against the product.** With `DSI_WEBSITE_CHECKOUT` set to a checkout of commit `a76ae67c`, a test compares `timeline()` with the pinned `worker/lib/alert-state.js` on 4,000 random timelines. Events, times, state and coverage agree. The product code reads binary numbers, so the test uses values that both sides represent exactly.

**Limits.** The vocabulary is English and strict, so good drafts will often be refused; the cost is a plainer text, not a wrong one. Whether local summaries are ever worth it is not measured here. The delta (score change) alert kind is not covered. The detection comparison is a method, tested on invented paths; it says nothing yet about the product's real lead time.
