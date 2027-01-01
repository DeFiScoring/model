# EIP-1967 upgrade proposals from offline replay

The deterministic interpreter in `dsi_assurance::proxy` recognizes the EIP-1967
implementation, beacon and administrator slots and the corresponding
`Upgraded`, `BeaconUpgraded` and `AdminChanged` events. The slot constants and
event signatures come from the EIP-1967 specification.
[Source](https://eips.ethereum.org/EIPS/eip-1967)

The caller supplies two artifacts from an independently reviewed capture manifest.

- A canonical `dsi-chain` replay prefix pinned to the knowledge cutoff by its
  checkpoint digest. `dsi_domain_tools::proxy_replay::AtCutoff` checks the
  checkpoint, network, canonical block identity, parent, timestamps, log
  completeness and finality. The caller must choose the prefix containing
  exactly the evidence known by that cutoff, including finality observations.
- The EVM capture and its expected digest, including the opening address and
  slot values, the complete consecutive block interval, ordered raw logs,
  transaction-level readings after relevant events, closing readings and the
  earliest knowledge date of the complete capture.
  The manifest authorizes the target deployment/address and any named opening
  beacon. `log_set_digest` binds each ordered set to its block. Normalized
  balance logs cannot supply these raw EVM bytes or establish their completeness.

Ambiguous layouts, unknown block times, omitted intervals or block-wide log
ordinals, malformed ABI words, and event/reading disagreements refuse the entire interval. A transaction hash must
belong to one transaction position per block. Same-block events remain in log order. The register proposal represents the closing state at
that block time. A named beacon's own implementation change propagates through
reviewed associations on the same chain. A known change in code behind the
same beacon requires the beacon's own capture. Rebinding a proxy to another
beacon requires review of the new association.

A proposal binds the capture, selected replay checkpoint and cutoff. An
observed but provisional change appears only as a transition. A replacement
canonical block makes that provisional transition inapplicable to the new view
(`removed_transitions`), while the original pinned prefix remains reproducible.
A replacement for a previously finalized transition yields
`finalized_proxy_history_conflict` and requires separate review. A later replay
that drops previously established finality for the same block also requires review.
Confirmed proposals require independent review before anyone adds them to the
assurance register. The interpreter has no register writer, network transport
or authority route. To roll it back, stop collecting these proposals and
continue with existing reviewed records.

The interpreter checks the supplied checkpoints. It cannot certify coverage
outside the interval or detect transient unlogged writes that revert between
the admitted readings. It does not cover custom or ambiguous proxy layouts.
The reproduction uses invented captures and chain events. Real capture
admission and production integration remain pending.

```sh
cargo test --manifest-path native/rust/Cargo.toml --locked --offline \
  -p dsi-domain-tools --test proxy_replay
```
