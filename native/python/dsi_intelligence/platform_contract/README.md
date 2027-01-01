# Platform contract

What a platform may ask about a stored [workflow report](../workflows/README.md), and what it gets. Issue [#219](https://github.com/DeFiScoring/model/issues/219).

**Proposed and not deployed.** It opens no port and sends nothing. No product code uses it, and nothing here changes the product.

## Commands

| Command | Purpose |
|---|---|
| `dsi-intelligence platform serve [--website DIR] [--knowledge FILE] [--exclusion FILE]` | Answers `platform.report` on its own input and output, in the [process protocol](../../../../migration/contracts/README.md) |
| `dsi-intelligence platform describe` | Prints the request, the result, the refusals and the MCP tool as JSON |

`contract.v1.json` is the one schema. The publisher, the consumer and the MCP tool all come from it.

## Request

```json
{"schema": "dsi.platform-request.v1", "kind": "protocol_intelligence", "report": "ID", "audience": "public",
 "network": "net.synthetic", "revision": "COMMIT", "max_age_ms": 900000}
```

| Kind | Has besides the evidence |
|---|---|
| `protocol_intelligence` | Statements and incidents |
| `explanation` | Statements: the words of the calculation |
| `incident_report` | Incidents: category, cause, sources, certainty and period |
| `evidence_report` | Nothing more |

## Result

Each result names its request, report, network, source revision, research release, as-of time, expiry, program and output digests, model state and review state. Every statement and incident cites a calculation in the evidence list.

- **No score.** There is no field for a score, grade or probability, and an unknown field makes a consumer refuse the whole result.
- **No model text.** Nobody has read the claims of the model, so the result only counts them under `withheld`.
- **No quotes and no question.** Sources appear as locators and digests.
- **It ends.** `expires_at` is the as-of time plus the `max_age_ms` of the request, at most 15 minutes.

## Refusals

| Code | Kind | When |
|---|---|---|
| `not_available` | refused | The report is unknown, changed, failed, or holds anything that is not public. The reader cannot tell which. The operator sees the reason on the error output |
| `authority_unavailable` | unavailable | An internal reader. The Rust policy has no operation for this yet |
| `wrong_network`, `revision_changed` | drift | The report is about something else |
| `stale_report` | drift | Its time is over, or lies ahead |
| `evidence_withdrawn` | drift | A source is no longer released. The sources are read again for every request |
| `source_unreadable` | unavailable | The sources could not be read again |
| `invalid_platform_request`, `unknown_command` | usage | The form or the version is wrong |

A message is never an authorization. `audience` says who will read the result, and the server that asks has to set it from its own session.

## For a consumer

`consumer.py` is the model of what has to be checked before anything is shown. [`consumer-vectors.v1.json`](../../tests/platform_contract/consumer-vectors.v1.json) has one good pair and its changed forms, for a consumer in any language.

Rules for a cache:

- **Key:** the digest of the whole request and of the publisher (`cache_key`). The audience is in the request, so two audiences never share an entry.
- **End:** never after `expires_at`.
- **Withdrawal:** an entry does not notice it. Who caches has to drop every entry when a research release is replaced or a revocation arrives, or accept up to 15 minutes of delay. A page that must not show withdrawn research does not cache.
- **Refusals** are not cached.

## The product

Read at [`79c4a56f`](https://github.com/DeFiScoring/website/tree/79c4a56f6b032c8f9bb788e4f457481c422c83ed), which was also its `main` on 27 December 2026. The product has no licence file, so no code or text was copied.

| Interface of the product | What it means here |
|---|---|
| [`docs/api/v2/mcp.md`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/docs/api/v2/mcp.md), [`mcp-tools.schema.json`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/docs/api/v2/mcp-tools.schema.json) | Closed read-only tools with a scope and a list of outgoing fields. `mcp_tool` has the same shape. The product is also not deployed there |
| [`worker/lib/mcp-grants.js`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/worker/lib/mcp-grants.js) | Consent and scopes. **Gap:** it has no scope `intelligence:read` |
| [`docs/api/v2/openapi.json`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/docs/api/v2/openapi.json) | Ratings, evidence and stress. **Gap:** it has no path and no error codes for a report of this kind |
| [`docs/data-contracts/entitlements.md`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/docs/data-contracts/entitlements.md) | One module decides each plan right. **Gap:** no right covers this result |
| [`docs/data-contracts/evidence-items.md`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/docs/data-contracts/evidence-items.md) | Reviewed evidence with a stance. Evidence here has no reviewer and no stance, so it must not enter that store |
| [`docs/data-contracts/incidents.md`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/docs/data-contracts/incidents.md) | Incidents of rating changes. Incidents here are about data sources of a synthetic cohort, so the two must not be mixed |
| [`worker/handlers/explain.js`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/worker/handlers/explain.js) | The product explains its own score with its own model. This contract does not replace it |
| [`wrangler.jsonc`](https://github.com/DeFiScoring/website/blob/79c4a56f6b032c8f9bb788e4f457481c422c83ed/wrangler.jsonc) | **Gap:** no binding leads to separate compute |

## Handoff, for a later decision

1. **Where it runs.** A Worker cannot start a local program. The publisher needs its own computer, and its answers have to reach the Worker over an authenticated connection. Neither exists.
2. **Time.** One answer took 545 ms at the median through the TypeScript client on a computer with 4 cores, mostly the start of Python and the second reading of the sources. A page should not wait for a new workflow: run it before, and ask only for the stored report.
3. **TypeScript.** The typed reader takes the exact `contract.v1.json` artifact and verifies its pinned digest. It validates the same consumer vectors as Python and calls `platform.report` through the local process transport. [#127](https://github.com/DeFiScoring/model/issues/127)
4. **Before anybody outside may read a result:** a qualified model or none, rights to real data, an independent evaluation, a Rust operation for internal readers, a scope and a plan right in the product, and the approval of the owner.

## Limits

- `not_available` hides which reason applies, and it does not hide the time that the answer took.
- The result is not signed. Its digests show a change only to somebody who has the report.
- Only synthetic data fits the schema. Real data needs version 2 and a check of its rights.

## Tests

`uv run pytest tests/platform_contract`. `DSI_ANOMALY_BIN` names the built Rust program. Without it one case is skipped, and a skipped test is not a pass.

### Optional specialist process command

`platform.specialist` is an opt-in projection of one synthetic liquidity scenario. It shares the existing process protocol with `platform.report`. Start `platform serve` with `--synthetic-cohort-digest DIGEST` and `--specialist-tools ABSOLUTE_PRIVATE_FILE`. The operator supplies the SHA-256 of reviewed synthetic cohort bytes and the existing domain-tools session configuration. Requests cannot supply either setting. The offline client calls `readSpecialist` through the existing TypeScript process transport.

The publisher checks the requested revision, public audience, chain and age. It verifies the bundle, profile, exact cohort bytes, assumed source and the receipts and deterministic evidence derived from one `liquidity.constant_product` call. It repeats that call through the registered Rust program and authority and requires the complete receipt to match. The supported response gives `amount_out` as a decimal integer string in raw units of the output reserve. An abstention has a reason and a null value. The projection includes a request digest, program and receipt digests, the pinned synthetic cohort digest, effective and expiry times, and an explicit scenario basis. It refuses external research sources, unsupported profiles, missing operator pins, private audiences, source alterations and unreplayable calculations.

The TypeScript reader validates the full shape, exact request identity and time bounds. Its result has synthetic and development-only status. The standard `platform.report` and public `platform.specialist` commands remain available on a process configured for public synthetic fixtures.

The installed test uses a local synthetic authority, the Rust domain binary and the installed Python CLI, then calls the TypeScript process client. Set `DSI_SPECIALIST_MEASURE=30` to measure 30 calls. The transport intentionally starts a fresh process for each call. The first call is reported separately from the warmed-file-cache distribution. The test also checks cancellation before dispatch and direct process cleanup. Replay calls use the bounded timeout of the existing authority client.


### Account-scoped specialist command

For a single-account rehearsal, supply `--specialist-operator FILE` alongside the existing cohort and tool flags.
This mode serves `platform.specialist.scoped` on the local process connection. Other report commands are refused
on that connection. The TypeScript entry point is `readScopedSpecialist`.

The owner-only operator file contains the schema `dsi.platform-specialist-operator.v1`, the trusted account,
a public keyring, a signed `permit` envelope and a `knowledge` configuration for a synthetic, public research
release. Use the existing offline envelope format with payload type `dsi.platform-specialist-scope.v1`.
The signed scope names an exact account, revision, synthetic cohort, release, revocation notice, one to 128
report digests, and issue and expiry times in milliseconds. Its lifetime is at most 15 minutes. Keep the
signing key outside the publisher. Requests supply the account, release and notice that the caller expects
and embed the existing specialist request. The operator binding and signed scope govern access.

Before reading the report and again before returning the projection, the process verifies the permit and the
signed current release and notice. A permitted report must name that release. Return expiry is bounded by the
report, permit, release and notice. The response includes the account and accepted scope digest alongside the
synthetic projection. The typed reader verifies both request identities and separates abstentions from values.

See the [Cloudflare handoff](CLOUDFLARE.md) for the read-only product boundary and [verification](VERIFICATION.md)
for test commands and results. To roll back the scoped rehearsal, remove its operator file and stop using the
scoped command. Preserve the existing public commands for standalone synthetic fixtures.
