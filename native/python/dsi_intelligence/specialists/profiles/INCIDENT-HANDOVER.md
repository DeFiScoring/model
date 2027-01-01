# Incident rehearsal

The regression library uses dated synthetic records and the installed Rust chain, oracle, lending, assurance and monitoring tools. The specialist proposes scripted sentences. The claim guard controls which sentences survive and marks their evidence. Every output remains unqualified and research-only.

| Incident | Causal evidence | Accepted explanation | Withheld claim or remaining uncertainty |
| --- | --- | --- | --- |
| Quiet timeline | Complete block and matching current provider reports, recent oracle round, valid review, and full book | The ratio is `1/10`. The simulated sale fills 12 units. | An estimate label on the exact chain result is rejected. |
| A reorganization removes a liquidation | The replacement block differs from the original by hash. Finality covers the parent only. | The replacement tip is visible. After the replacement is finalized, the ratio is `6/25`. | The ratio is withheld pending finality. Provider agreement on the orphan cannot corroborate the replacement. |
| A block range is missing | Rust reports a gap before the requested balance and continues to return available independent evidence. | The replay is incomplete. | The balance at the missing block and calculations that use it are withheld. |
| Providers disagree and a third mirrors one | Three reports resolve to two independent upstreams. The same height has different hashes. | The provider comparison reports a fork. | Provider consensus and the downstream ratio are withheld. |
| Pool depth drops by 80% | Dated depth loss is projected into the standalone anomaly monitor and the liquidity simulation. | Independent monitor observations support a downward movement. The simulation reports eight unsold units. The lending ratio remains `1/10`. | The earlier fully filled scenario cannot explain the depleted book. The monitor finding cannot supply a financial number or authorize an action. |
| A responding feed keeps an old price | The response is inside the cutoff and its round was last updated 7,200 seconds ago. | The price is stale. | The stale answer cannot feed a risk ratio. |
| A contract is upgraded after its review | The current implementation differs from the reviewed one. | The review is invalidated. The separate lending ratio still reads `1/10`. | The earlier review cannot support a claim about the upgraded code. |
| Multiple incidents occur together | The missing chain range, stale oracle, conflicting providers, liquidity loss and upgrade retain separate receipts. | Available explanations keep their distinct limitations. | The downstream ratio stays withheld while its prerequisites are incomplete. |

For a handoff, the native receipt must agree with the specialist receipt on method, build, result digest, basis and completeness. Finality follows the block hash and height together. Each linked output field must match the exact input slot, including its type. The original observation time and knowledge cutoff carry forward. The provider comparison must cover the same canonical coordinates and cutoff before the workflow can use it.

The recorded replay recomputes deterministic Rust results and reuses the recorded specialist replies. It checks full report digests as well as accepted claims and calculation references, withheld claim digests and reasons, uncertainty, and tool receipt identities. A changed question cannot use a recorded reply. The harness reconstructs causal delivery order from the known times before reordering-independent native replay. The standalone anomaly monitor runs on the same reserve observations for the quiet and liquidity cases. Provider and oracle monitoring in the other cases use the installed `chain.providers` and `oracle.reading` methods.

With the locked Python environment synced, reproduce from the repository root.

```sh
cargo build --manifest-path native/rust/Cargo.toml --release --locked --offline \
  -p dsi-authority -p dsi-domain-tools -p dsi-anomaly
cd native/python
export DSI_AUTHORITY_BIN="$PWD/../rust/target/release/dsi-authority"
export DSI_DOMAIN_TOOLS_BIN="$PWD/../rust/target/release/dsi-domain-tools"
export DSI_ANOMALY_BIN="$PWD/../rust/target/release/dsi-anomaly"
uv run --no-sync pytest -q tests/specialists/profiles/test_handover.py tests/specialists/scenarios
```

Native Integration treats skipped cases, including missing binaries, as failures. Supply all three installed executables for the local rehearsal. Rollback reverts the branch changes and withholds downstream calculations whose input lineage cannot be verified.
