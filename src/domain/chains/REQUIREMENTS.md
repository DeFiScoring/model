# What each kind of source needs and can prove

Read on 2026-12-25 from the projects' own documentation or code. Names in brackets are keys in [`requirements.sources.v1.json`](requirements.sources.v1.json), which holds the address and the digest of each page. These are published figures. Nothing here was measured, bought or switched on.

## Own node

| Network | Full node | Archive node | Also needs |
|---|---|---|---|
| Ethereum | Geth: at least 8 GB memory (16 GB advised) and 2 TB SSD [geth-readme]. Reth: 1.2 TB NVMe [reth-requirements]. With the complete chain, clients measured 1.7 to 2.2 TB in September 2026 [ethorg-node] | Geth, path-based: about 2 TB, or about 6.5 TB with the data for historical proofs [geth-archive]. Reth: 2.31 TB measured [reth-storage], 2.8 TB advised [reth-requirements] | A consensus client. Beacon data adds 15 to 90 GB [ethorg-node] |
| Base | 32 GB memory, 64 GB advised, NVMe. Disk is a formula: twice the chain, plus the snapshot, plus 20% [base-node]. Reth's page says 2 TB [reth-requirements] | Reth's page says 4.1 TB [reth-requirements] | An Ethereum execution endpoint and a beacon endpoint [base-env] |
| Arbitrum One | 64 GB memory, 128 GB advised, "several terabytes" of NVMe [arb-hardware]. The published snapshot is about 2.3 to 2.4 TB [arb-full] | The path-based snapshot is about 3.7 TB. The older format is "considerably larger" [arb-archive] | An Ethereum execution endpoint and a beacon endpoint with historical blobs [arb-l1] |
| Solana | 12 cores and 256 GB memory. An RPC node with all account indexes: 16 cores and 512 GB. Separate NVMe disks of 1 TB, 1 TB and 500 GB. 1 Gbit/s [agave-requirements] | Not practical on one RPC node: old blocks come from Bigtable [agave-rpc] or from Old Faithful archives [old-faithful]. A node keeps no past account state | Nothing |
| Bitcoin | 750 GB, or 7 GB when pruned [bitcoin-config]. Core 32.1 itself assumes 897 GiB [bitcoin-chainparams] | No such thing. Past state must be computed from the blocks | `-txindex` for lookups by transaction [bitcoin-init] |

## History that is no longer everywhere

- **Ethereum blocks before the merge.** Clients may drop them since May 2025 [eip-7642]. A node can answer with error 4444, "pruned history unavailable" [execution-filter]. `earliest` means the lowest block that this node has, which need not be the first [execution-block].
- **Blobs.** Kept for 4,096 epochs, about 18 days [eip-4844]. A Base or Arbitrum node that was off for longer needs a source of older blobs.
- **Base.** A node with `--full` keeps 13,392,000 blocks, about 31 days [base-env].
- **Bitcoin.** Pruning cannot be undone without a full download [bitcoin-init].

So "the source has nothing" and "nothing happened" are different answers. `completeness()` keeps `pruned`, `missing` and `skipped` apart.

## What "final" means

| Network | Final | Trap |
|---|---|---|
| Ethereum | `finalized` | `safe` is weaker [execution-block] |
| Base | Derived from finalized Ethereum blocks [op-glossary] | An unsafe block is only the sequencer's promise |
| Arbitrum One | Its batch is in a finalized Ethereum block [arb-finality] | `latest` can be reversed |
| Solana | A certificate from 80% of stake in one round, or 60% in each of two. This rule holds since 21 October 2026, epoch 1064 [solana-finality] | `confirmed` now equals `finalized`. Records from before do not follow this rule |
| Bitcoin | Never. Depth is a policy | There is no tag |

`createFleet().supports()` applies the second and third row: a layer-2 block is final only when its Ethereum block is.

## How a reader can check completeness

| Source | Check | Limit |
|---|---|---|
| Own node | It validates every block | One client's error affects every node that runs it |
| RPC service, Ethereum family | Rebuild the receipts root from all receipts of a block | A log query alone cannot show that something is missing. A range beyond the head must fail, not be cut [execution-filter] |
| Solana RPC | `getBlocks` over at most 500,000 slots [solana-getblocks]. A later block whose parent slot jumps over a slot shows that it was skipped | No proof for a client was found |
| Bitcoin | A Merkle proof shows that a transaction is in a block [bitcoin-proof]. Filter headers can be compared between peers [bip-157] | Neither shows that an address had no other transaction |
| Indexer | Compare rows with canonical blocks: `compareIndexer()` | Missing rows look like no activity |

## Service and indexer limits

| Product | Statement |
|---|---|
| Chainstack | The block range of `eth_getLogs` is capped by plan. A wider range gives an error [chainstack-limits] |
| Alchemy | The range depends on the plan. A response is capped at 150 MB [alchemy-methods] |
| The Graph | Has a setting for the largest expected reorganization. After a larger one the data might be inconsistent [graph-env] |
| Ponder | Recovers from reorganizations up to 180 seconds old by default and 600 at most. An older one stops it [ponder-chains] |

No statement about reorganizations was found from Chainstack or Alchemy. Two brands can share one upstream, so `compareProviders()` counts undeclared upstreams as one.

## Which one for research

| Need | Fits | Why |
|---|---|---|
| Fixtures and replay | Recorded tapes, no source | This is the only one in use |
| Recent canonical history | A full node, or two independent RPC services pinned by block hash | Both show a replaced block |
| Past balances | An archive node, or an RPC archive checked by proof against an own header | A bare answer cannot be checked |
| Fast search | An indexer beside one of the above | Never alone |

This is a judgement, not a measurement, and it admits no source.

## Conflicts and gaps

- Memory for Base: 32 GB from Base, at least 128 GB from Reth's page, which is older.
- Bitcoin disk: 750 GB against 897 GiB. The second includes a margin.
- No figure was found for Arbitrum bandwidth, for the full Solana history, or for a Base disk size from Base.
- The pages of Base, SQD, Goldsky and Quicknode could not be opened from here, so nothing on this page rests on them.
- Prices were not collected. `monthlyCost()` stays `unknown` until dated quotes are supplied.
