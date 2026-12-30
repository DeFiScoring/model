# Point-in-time contract assurance

Model base `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`. The website reference is `43438c2c51ea93baa4f95e34c45d653a8e134fe1`, inspected through read-only Git objects. [Issues #20, #113, #269 and #230](https://github.com/DeFiScoring/model/issues/230)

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

The specialist binds each assurance sentence to one result and its exact `state` or `completeness.statement` line. The sentence repeats only that value in bounded wording. A raw `applies` state can never supersede a withheld projection. The tool receipt carries missing fields, scope and citations. A withheld or unverified outcome and a review requirement remain visible in escalation even when the deterministic tool successfully calculated its answer.

### Handoff to Session 23

The anomaly and availability protocols are separate producers. Preserve canonical block identity, effective and observed clocks, source origins, and any disputes when sharing a monitoring observation. Use `observed` or `inferred` for unverified incident evidence. Only a separately reviewed record may carry `confirmed`. Neither source count nor a provider-outage label establishes a chain incident. An admission system must supply withdrawals and the exact offline replay prefix at the knowledge cutoff. [Existing anomaly evidence boundary](availability.md)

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

The [47 frozen legacy register jobs](vectors/assurance.v1.jsonl) retain their bytes. The [added standing vectors](vectors/assurance-standing.v1.jsonl) specify the expected answers, times and causes for the two unconfirmed incident paths and a contradictory beacon chain. The legacy output format and process protocol are preserved. Older readers must use the completeness result before drawing an assurance conclusion.

The interpreter has no network transport. Real capture admission, authorization for actual research sources, and independently reviewed findings remain separate gates. Roll back by reverting this change and resuming from the last reviewed register and replay manifest. A caller that sends the new confidence values or withdrawal field must also revert its producer before using the older binaries.
