# Native contract conformance

The #108 baseline is model commit `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`. The independent legacy oracle ran from the inventory reference `315d506cc887fe0871a93ced8a59ce8870487e5a`. The schemas under [`contracts/schemas`](../../contracts/schemas) remain the source of truth. This change extends the shared fixtures and checks at the existing v1 boundary.

| Contract surface | Coverage observed |
| --- | --- |
| Canonical JSON and SHA-256 | Equivalent nested Unicode, escaped and unescaped spellings produced identical canonical bytes and digests. Normalization-distinct keys stayed distinct. The suite also checked null and missing members, the safe integer edge and signed small fractions. |
| Exact text and time | The shared exact-amount and UTC fixtures cover decimal and integer strings, uint256 range and calendar boundaries. The two-request stream round-tripped amounts beyond the JSON safe integer range as text. |
| Schemas, identifiers and errors | Task, Evidence, Citation, Permission, Decision and Receipt fixtures checked nested fields, unknown versions and schema rules. Request and response vectors checked identifier lengths, deadline type and bounds, missing fields, digest spelling and result/error exclusivity. |
| Signature interoperability | The deterministic synthetic Ed25519 fixtures reproduce the canonical payload and DSSE pre-authentication bytes. The Rust suite verified the published signature and the reference clients checked framing bytes. Authority and key standing are separate from transport. |
| Process protocol | Sixteen caller/peer pairs ran. Direct server streams checked ordering, duplicate IDs, malformed bytes, exact 8 MiB framing and a one-byte overflow, plus termination without processing a following valid frame. Caller cases checked mismatched responses, missing programs, deadline and process-group cancellation. |

## Reproduction results

Toolchains were Rust 1.97.0, Go 1.27.5, CPython 3.12.14 and Node 22.24.0. The installed TypeScript adapter used its locked development dependencies. The fixtures are synthetic and the legacy oracle was used only as a test reference.

| Check | Result |
| --- | --- |
| Regenerate from the frozen oracle and rerun `generate.py --check` | Byte-identical |
| Legacy-to-Rust differential | 11,340 contract values and 5,000 documents, zero differences |
| Reference clients | Python 230, Go 176 and TypeScript 203 checks, zero differences |
| Cross-language process interoperability | 276 checks, zero differences |
| Native contract crate | 23 tests passed, zero failed or ignored |
| Native consumers | Python wire 18, Go wire 11 and TypeScript adapter 36 tests passed, zero failed or skipped |
| Migration unittest suite | 87 passed, zero failed or skipped |

SHA-256 of extended fixture files:

| File | Digest |
| --- | --- |
| `documents.v1.json` | `cf87fa13d2c4e1d4126b81b41852a36a504b0e310b03605ca1e297c12d40ba47` |
| `messages.v1.json` | `b200e1442ffc651a5c7890de52f91606e557cb96a0981dcddd796c31f59e5a06` |
| `signatures.v1.json` | `deb6c022c0119c821fca0501dd15fcb42c421c455df83134cb2280fffc0e827f` |

Use the [shared check commands](README.md#checks). Build the Go peer with `go -C migration/contracts/clients/go build -o /tmp/dsi-peer-go .`. For installed consumers run `uv run --locked --project native/python pytest -q native/python/tests/core/test_wire.py`, `go -C native/go test ./internal/wire` and `npm --prefix native/typescript run check` after installing the locked TypeScript dependencies.

Seven subprocess samples at each load sent 100 and 200 exact-text requests then a malformed frame. All valid responses preceded a typed refusal. Median throughput ranges across the four peers were 182–1,477 and 339–6,179 responses per second, respectively. Across-peer medians ranged from 68 to 549 ms and 32 to 591 ms. Sample p95 ranged from 135 to 1,215 ms and 48 to 1,141 ms. Largest child peak RSS was 54,800 and 56,076 KiB. Cancellation probes used 100 and 200 ms deadlines on the same long-running command and returned typed timeouts, including startup overhead. Other checks were running on the host. These observations describe the rehearsal and are insufficient for a scaling or latency claim.

Existing readers, persisted data, schema files, authority, dependency locks and CI rules retain the same interfaces. A future incompatible change requires an explicit new contract version and review through [#108](https://github.com/DeFiScoring/model/issues/108) and [#110](https://github.com/DeFiScoring/model/issues/110). Revert this change to remove the added fixtures and harness coverage. Independent reproduction remains an issue-closing requirement.
