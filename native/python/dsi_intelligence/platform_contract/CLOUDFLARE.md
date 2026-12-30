# Offline platform handoff

The rehearsal uses the product Git tree at `43438c2c51ea93baa4f95e34c45d653a8e134fe1`. Its request-facing Worker
already uses KV and D1. A separate analysis configuration declares a Workflow and a Queue. The pinned evidence
and entitlement documentation describe the product's own records and access rules. [Request Worker](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/wrangler.jsonc) · [Analysis Workflow](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/wrangler.analysis-workflow.jsonc) · [Entitlements](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/docs/data-contracts/entitlements.md)

| Pinned product interface | Relevance to the handoff |
|---|---|
| Account session and MCP grants | A future product adapter must resolve the account from the existing authenticated session and confirm product consent and entitlement before lookup. The offline scope is a test of record isolation. [Authentication](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/worker/lib/auth.js) · [MCP grants](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/worker/lib/mcp-grants.js) |
| Product evidence and incidents | The projection carries digest locators, exact decimal strings and synthetic scenario status. Its receipts belong to the development artifact store. Reviewed product evidence and rating incidents retain their existing contract. [Evidence items](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/docs/data-contracts/evidence-items.md) · [Incidents](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/docs/data-contracts/incidents.md) |
| Release and notice metadata | The pinned Git diff changes the product context, release manifest and revocation notice contracts. The rehearsal relies on the model repository's own verified release state and independently versioned projection schema. [Context](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/tools/intel/contracts/context.v1.json) · [Release manifest](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/tools/intel/contracts/release-manifest.v1.json) · [Revocation notice](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/tools/intel/contracts/revocation-notice.v1.json) |

## Request path

1. A separately operated Python process verifies the workflow bundle, cohort, signed scope, current release and
   notice. It repeats the deterministic Rust calculation under the configured authority. Complete results expose
   one exact field and unit. Incomplete results expose an abstention and no value.
2. An eventual offline producer can prepare projections ahead of requests, using a generation-pinned publication
   job. A trusted transport and an atomic current-release pointer are prerequisites for any shared service.
3. A future request Worker would authenticate the session, apply product entitlements, and look up a prepared
   projection for the authorized account. The thin reader checks its schema, account, request and expiry. Python
   startup, tool calls, reading workflow bundles and replay belong to the producer. A cache miss or unavailable
   projection yields a typed unavailability response.
4. Use private, uncached responses for the initial design. Any later cache must partition by account, exact
   request, schema, publisher build, signed scope, release and revocation notice. Recheck account standing before
   lookup, cap validity at the earliest expiry, and invalidate on withdrawal, consent changes or release rotation.
   Account isolation must come from the trusted session and lookup policy. A cache key only partitions reads.

The repository provides local process transport and synthetic rehearsals. Product routing, service bindings,
storage, signing ceremonies and production deployment require separate review.
