# Chain semantics and canonical replay (#21)

Nine networks, each with its own finality rule, ordering and event identity. All of them are `research_only` here. The product's admission decisions are copied from its record and are not changed: Ethereum is candidate-only and the other eight are blocked.

| File | Purpose |
|---|---|
| `profiles.mjs` | Semantics per network with pinned sources, regimes by date or epoch, known traps |
| `finality.mjs` | `finalityOf(...)`: what a named signal proves on that network |
| `replay.mjs` | `createReplay(...)`: follows a head, rewinds to a common ancestor, reports gaps, halts on conflict with finalized history |
| `replay.mjs`: `checkpoint()`, `restoreReplay(...)` | Stop and continue with the same result |
| `providers.mjs` | `compareProviders(...)`: agreement, lag, fork, or conflict with finalized history |
| `history.mjs` | Event names and order, `completeness(...)`, `compareIndexer(...)` |
| `fleet.mjs` | Several networks side by side, and layer-2 blocks tied to their Ethereum block |
| `recovery.mjs` | Identity of an endpoint, restart after an outage, joining partial backfills, an indexer that changes its past, and claims that lose their evidence |
| `source.mjs` | `chainSource(...)`: a replay as a read-only source of blocks and logs. A gap, an orphan or a halt is an error, never a shorter answer |
| `REQUIREMENTS.md` | Full node, archive node, RPC and indexer compared, from dated sources |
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

## Operations

- **Checkpoints.** A checkpoint is accepted only with the digest that was recorded apart from it. In 1,500 generated runs with two or three restarts, the final state and digest equal those of a run without a stop.
- **Providers.** Nothing is decided by majority. Upstreams that are not declared count as one. A contradicted finalized hash asks for a person.
- **Completeness.** `pruned`, `missing`, `header_only` and `skipped` are four different answers. Only `complete` and `skipped` mean that nothing is absent.
- **Indexer rows** are checked one by one: missing, orphaned, invented, altered or repeated. Rows beyond our tip are not judged.
- **Isolation.** A halt on one network changes no other. In 150 generated runs, four networks were mixed and restarted in any order, with the same result as each alone. The one link is on purpose: a layer-2 block loses its support when its Ethereum block does.
- **Identity.** `confirmNetwork` needs a shared final block. A chain ID alone is `unproven`, because a fork or a test copy can keep it.
- **Outages.** `resumePlan` keeps the head only when the provider confirms its hash. Otherwise it goes back to the final block. A contradicted final block stops everything.
- **Backfills.** `usable_to` ends at the first gap. A complete part behind the gap is counted and is not usable.
- **Changed history.** `indexerRevision` separates repairs from rewritten final history. Taking out a row of an orphaned block is a repair at any height. A late row for a final block means that the first read was short, and it asks for a person.
- **Claims.** `claimSupport` withdraws a claim when any block behind it loses support. In 4,000 generated runs over eight networks, with restarts and late messages, no claim rested on a block outside the canonical chain. The test finds that chain in another way.

## Through the website's interface

```
DSI_WEBSITE_REPO=DIR node test/domain/chains/upstream/conformance.mjs
```

Synthetic tapes of Ethereum, Bitcoin, Solana and Base go through the website's own `defineAdapter` and `runConformance`, read from Git objects at `d740b7258cf955ba16dcd1bbd9726634cf62a8a4`. Both files are byte for byte those of the revision that #21 names.

- 320 of 320 checks pass: before a fork, after it, after a restart, and after a missing header or log set arrives.
- **The 320 checks do not test orphans or gaps.** A source that serves replaced blocks or incomplete logs passes them too. That evidence is in `test/domain/chains/source.test.mjs`, which needs no website, and in the extra questions of this run:
- After the fork, both replaced blocks are refused as `orphaned`. While a part is missing, a range over it is refused. A conflict with finalized history refuses everything.
- A source without protocol finality answers `unsupported` for a finalized head.
- The two files have no import review, and `dsi compat gate` refuses them. They run only in this check, in a limited process that cannot write or connect. CI has no website clone, so it skips the check.

A header keeps the time of the block, when it was seen and which version of the source gave it, also through a checkpoint. The first sighting is kept. A message with a field that the replay does not read is refused.

## Limits

- `chainSource` offers no balances, because the replay adds up changes and does not know where they started.

- Everything runs on synthetic tapes. No provider or node was contacted, so no latency, price or availability figure is given.
- Base-specific differences from the OP Stack specification were not verified independently.
- Polygon history before milestones is unsupported, because the activation height was not verified.

Exact revision, commands and counts: [last recorded run](../replay/README.md#last-recorded-run).

Rollback: revert the pull request that added a change. To take the whole module out, see [what has to go with it](../replay/README.md#taking-a-module-out).
