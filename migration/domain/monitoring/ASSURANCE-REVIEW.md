# Point-in-time contract assurance

Model main `5f06d780c6318ef6348ce9b78e1150bd3e9442f7` and typed domain provider `a7109699065b1189a53f406c79c2896b8a5dd196`. The website drift check used `cd2ae32530765360e5ebe5626f2a2e4c8bad7a59` through read-only Git objects. [Issues #20, #113, #269 and #230](https://github.com/DeFiScoring/model/issues/230)

The contract register carries dated deployments, proposals, executed changes, audit scopes, findings and incidents. The effective cutoff answers when an observation applied. The knowledge cutoff limits which revisions and withdrawals the reviewer can use. A dependency whose deployment takes effect later stays unresolved in the earlier graph. Its deployment record and sources cannot contribute to that answer.

| Evidence standing | What reaches a reader |
|---|---|
| A direct report of an incident | `incident_observed`, with its cited record, and a review requirement |
| An inference from indirect evidence | `incident_inferred`, with its cited record, and a review requirement |
| A correction or contradiction | The revision known by the cutoff. A disputed incident withholds a positive statement |
| Missing graph, compiler or source evidence | `unverified` or `incomplete`, with the comparison and missing fields |
| An externally reviewed claim with every recorded part matched | `complete_within_scope`, limited to the recorded deployment, version, period and scope |

Confirmation in the register requires reviewed input. A source's report, a mirrored source or an anomaly label confers no confirmation. The scope comparison makes no safety determination. A cross-chain beacon link or conflicting implementation records withholds the statement, including when a code hash happens to match. The [EIP-1967 replay guide](PROXY-REPLAY.md) describes the raw inputs and guards. Product control-event changes include additional protocol-specific events and filtered log retrieval. They do not establish completeness for the full-log EIP-1967 capture required by the Rust interpreter. [Website control events](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/worker/lib/control-events.js)

## Defensive review checklist

- Pin the chain, deployment and capture manifest. Check the complete claimed block range, the log coordinates, the canonical parent links and the finality evidence at the knowledge cutoff. Verify a beacon association on the proxy's chain before attributing implementation evidence. [EIP-1967](https://eips.ethereum.org/EIPS/eip-1967)
- Compare the audited component, source revision, compiler settings and code hash to the implementation in force. Check the report period and withdrawal standing. An upgrade or a rollback needs a dated scope review. Confirm that remediation was reviewed before treating a finding as closed. [Assurance vectors](vectors/assurance.v1.jsonl)
- Keep proposals and queued actions separate from execution and pause observations. Check named governance, oracle, bridge and privilege assumptions for changes. Preserve independent source origins, disputes and corrected incident dates. [Website qualification targets](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/docs/intel/qualification-targets.md)

Last checked against the pinned product history of 29 December 2026. Open evidence needs include independently admitted raw log sets, dated beacon associations, current withdrawal notices and reviewed protocol-specific event mappings. The published product interface contains more event families than the EIP-1967 interpreter handles.

## Specialist boundary

Version 2 of `assurance.claim` still accepts the original `records` and `claim_id` request. An optional `withdrawn` list carries source identifiers and the dates when withdrawal became known. The projection lists only withdrawals that affect a used record at the cutoff. These dates can withhold an answer and confer no authority. The tool has no global revocation feed.

An optional `governance_proposal` object accepts the proposal `id` and control `surface`. The tool derives the deployment from the review and verifies its recorded chain before returning timeline events. Each event carries its original confidence, record revision, digest, sources, effective time and knowledge time. Timeline proposal IDs are scoped to a deployment and surface, so a cancellation elsewhere cannot close the reviewed proposal. Withdrawals keep their record references and withhold the affected events. Conflicting execution and cancellation observations require review. The `recorded` status describes the available events and makes no assertion about completeness. Existing calls keep their original result shape and legacy proposal summary. Use the timeline for evidence about a specific proposal.

The specialist binds each assurance sentence to one result and its exact `state` or `completeness.statement` line. The sentence repeats only that value in bounded wording. A raw `applies` state can never supersede a withheld projection. The tool receipt carries missing fields, scope and citations. A withheld or unverified outcome and a review requirement remain visible in escalation even when the deterministic tool successfully calculated its answer.

### Handoff to Session 23

The anomaly and availability protocols are separate producers. Preserve canonical block identity, effective and observed clocks, source origins, and any disputes when sharing a monitoring observation. Use `observed` or `inferred` for unverified incident evidence. Only a separately reviewed record may carry `confirmed`. Neither source count nor a provider-outage label establishes a chain incident. An admission system must supply withdrawals and the exact offline replay prefix at the knowledge cutoff. [Existing anomaly evidence boundary](availability.md)

An isolated rehearsal of the timeline and handover from `54b8cc0238d63ff6f3ba4a30668a711709ade679` passed 26 tests with the installed Rust tools. A downstream handover that uses assurance as positive evidence should check `complete_within_scope` explicitly. A successful calculation can still report a withheld, unverified or review-required claim. [PR #397](https://github.com/DeFiScoring/model/pull/397)

## Reproduction

Run the locked checks from `native/rust`:

```bash
cargo test --locked --offline -p dsi-assurance -p dsi-domain-tools
cargo clippy --locked --offline --all-targets -p dsi-assurance -p dsi-domain-tools -- -D warnings
cargo build --locked --offline --release -p dsi-authority -p dsi-domain-tools --bins
cargo build --locked --offline --release -p dsi-assurance --example assurance_load
```

The Python scenario tests use the real local Rust binaries with per-test synthetic authority. The model output is scripted. Run from `native/python` with the locked environment:

```bash
export DSI_AUTHORITY_BIN="$PWD/../rust/target/release/dsi-authority"
export DSI_DOMAIN_TOOLS_BIN="$PWD/../rust/target/release/dsi-domain-tools"
PYTHONPATH="$PWD:$PWD/tests" python -m pytest -q tests/specialists/profiles tests/specialists/scenarios
```

The [47 frozen legacy register jobs](vectors/assurance.v1.jsonl) retain their bytes. The [added standing vectors](vectors/assurance-standing.v1.jsonl) specify the expected answers, times and causes for the two unconfirmed incident paths and a contradictory beacon chain. The legacy output format and process protocol are preserved. Older readers must use the completeness result before drawing an assurance conclusion. The locked Rust run passed 120 tests. The Python specialist, scenario and domain-tool run passed 196 tests. Both had zero failures and zero skips. All 46 focused legacy assurance checks passed.

## Replay measurements

Linux release builds used Rust 1.97.0 and a four-core quota while other checks shared the host. For each register size, the base and candidate read the same generated input. The first size was also replayed in a fresh candidate process. The register keeps every accepted revision, and these measurements include the in-memory input. A restart needs the source records. This measurement is independent of anomaly checkpoint recovery.

```bash
target/release/examples/assurance_load generate 8334 22 > register-100008.jsonl
target/release/examples/assurance_load generate 16668 22 > register-200016.jsonl
target/release/examples/assurance_load run < register-100008.jsonl
target/release/examples/assurance_load run < register-200016.jsonl
target/release/examples/assurance_load graph 1000
target/release/examples/assurance_load graph 2000
target/release/examples/assurance_load graph 4000
```

| Register records | Base / candidate insert rate per second | Candidate evaluation p50 / p95 | Base / candidate elapsed | Peak RSS |
|---|---:|---:|---:|---:|
| 100,008 | 33,256 / 25,162 | 0.76 / 5.69 ms | 56.16 / 58.99 s | 555 MiB |
| 200,016 | 27,368 / 20,581 | 0.86 / 4.70 ms | 106.25 / 112.06 s | 1,111 MiB |

The candidate refused a malformed record per insert with p95 of 0.62 µs and 0.71 µs at the two sizes. Its fresh-process replay of 100,008 records took 56.14 s. The input files had SHA-256 `7293fa32c0afef63baa380ee8823d3180f5b49605a19bee82c8e748cecb1d8cb` and `078b9856f2eca2a2c23f04e599172065911b4f00715046cba4b07fa0a6c41009`. The recorded result digests for the two sizes were `c7536de713ddb36d151eda6d68fa3f362fc8c490a7f52ddce0dadf9c09be8c5b` and `974d5c2761bc285ca3aa1ea725ffaacfadcbc74d578d97baa377a0dbe6235caf` on both revisions. The fresh-process replay produced the first digest again.

| Graph dependencies | Base projection p50 / p95 | Candidate projection p50 / p95 | Candidate peak RSS |
|---|---:|---:|---:|
| 1,000 | 2.41 / 13.10 ms | 1.97 / 8.29 ms | 9.1 MiB |
| 2,000 | 6.83 / 35.58 ms | 7.46 / 29.77 ms | 16.7 MiB |
| 4,000 | 15.48 / 82.99 ms | 21.90 / 106.94 ms | 31.0 MiB |

The fixed graph runs each test 200 projections and assert exact review and withdrawal counts. Both register runs took longer on the candidate, and the 4,000-dependency projection was slower in this sample. The shared host makes these timings unsuitable for a capacity estimate. The paired measurement file has SHA-256 `32647fbe5cff86d16bcc5867a365d670b72013db4c4091adb421d402f8d656b7`.

The interpreter has no network transport. Real capture admission, authorization for actual research sources, and independently reviewed findings remain separate gates. Roll back by reverting this change and resuming from the last reviewed register and replay manifest. A caller that sends the new confidence values or withdrawal field must also revert its producer before using the older binaries.
