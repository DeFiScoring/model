# Incident rehearsal

One synthetic timeline supplies the chain replay, provider observations, oracle reading, liquidity scenario and assurance comparison. Rust executes the tools through the installed service. The scripted specialist only chooses sentences to propose. The risk stage derives its inputs from exact fields of checked earlier receipts.

| Incident | Expected downstream explanation |
| --- | --- |
| A reorganization removes a liquidation | The replacement is visible and the ratio is withheld until its block is finalized. After finalization the ratio is `6/25`. |
| A block range is missing | The replay reports a gap. A balance affected by the missing block cannot feed a risk figure. |
| Providers disagree and a third mirrors one | The comparison reports a fork with two independent upstreams. The risk explanation is withheld. |
| The available depth drops by 80% | The scenario retains the eight unsold units and the incomplete-sale warning. The independent observed lending ratio still reads `1/10`. |
| A price stops updating | The reading reports an age of 7,200 seconds and a stale price. No risk ratio is issued. |
| The contract is upgraded after its audit | The assurance explanation says invalidated. It cannot turn the independently calculated ratio into an assurance endorsement. |

The quiet timeline produces complete results. Combined incidents retain each gap. Historical questions exclude later records, and reversing the input order reproduces the same report digests.

The review of #397 found an output-only identity that could alias equal values from distinct blocks, a finality check that considered height without the hash, and copied values that were never checked against the upstream fields. The follow-up binds the receipt, source field and target slot, carries the original cutoff as the earliest knowledge time for the derived evidence, and requires the final hash as well as the height. [Original handover PR](https://github.com/DeFiScoring/model/pull/397)

The provider and price monitoring layers use the installed `chain.providers` and `oracle.reading` methods. The separate anomaly shadow replay remains a seeded check of observation availability. The integration CI treats missing binaries and skipped test cases as failures.

```sh
cargo build --manifest-path native/rust/Cargo.toml --release --locked -p dsi-authority -p dsi-domain-tools
cd native/python
export DSI_AUTHORITY_BIN="$PWD/../rust/target/release/dsi-authority"
export DSI_DOMAIN_TOOLS_BIN="$PWD/../rust/target/release/dsi-domain-tools"
uv run --no-sync pytest -q tests/specialists/profiles/test_handover.py tests/specialists/scenarios
```
