# Chain semantics and canonical replay (#21)

Nine networks, each with its own finality rule, ordering and event identity. All of them are `research_only` here. The product's admission decisions are copied from its record and are not changed: Ethereum is candidate-only and the other eight are blocked.

| File | Purpose |
|---|---|
| `profiles.mjs` | Semantics per network with pinned sources, regimes by date or epoch, known traps |
| `finality.mjs` | `finalityOf(...)`: what a named signal proves on that network |
| `replay.mjs` | `createReplay(...)`: follows a head, rewinds to a common ancestor, reports gaps, halts on conflict with finalized history |
| `infrastructure.mjs` | RPC, indexer, full, archive and hybrid sources compared; `monthlyCost(...)` from the caller's prices |

## Rules worth knowing

- **Ethereum**: `finalized` can fail to resolve. That is not height zero.
- **OP Mainnet, Base, Arbitrum One**: finality comes from Ethereum. A sequencer head is a promise.
- **Solana**: a skipped slot is proven only by a later block that jumps over it. The finality rule changed after slot 459,652,999, inside epoch 1064 (21 October 2026), so older records labelled `confirmed` mean something else.
- **Avalanche**: since the Helicon upgrade, the RPC `finalized` tag lags consensus acceptance and is not the finality rule. Its activation time comes from a schedule and was not confirmed against the chain.
- **Polygon PoS**: `finalized` is the latest milestone, else the latest checkpoint, and only when its hash matches.
- **BNB Smart Chain**: fast finality needs a justified block with a justified child. Without it, depth is only probabilistic.
- **Bitcoin**: there is no protocol finality. Depth is a caller parameter without a default.

A batch must carry the hash of its last L2 block, and that hash must match the held chain.

Messages can repeat. Headers, logs and finality marks can arrive in any order. Heads need an order: give each a `seq`, or the last one to arrive wins. A head older than a finality mark yields to it. A head first announced after the mark that contradicts it halts the projection. While the announced head or a finality mark is unresolved, blocks above finality support no claim.

A gap is reported and is never filled. A conflict with finalized history halts the projection, and there is no automatic way out.

## Limits

- Everything runs on synthetic tapes. No provider or node was contacted, so no latency, price or availability figure is given.
- Base-specific differences from the OP Stack specification were not verified independently.
- Polygon history before milestones is unsupported, because the activation height was not verified.

Rollback: remove this directory and `test/domain/chains/`. The website comparison in `test/domain/lending/upstream/` imports it.
