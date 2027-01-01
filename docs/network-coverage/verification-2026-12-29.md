# Pinned network coverage verification

Model revision `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`. Website `main` was read through Git objects at `43438c2c51ea93baa4f95e34c45d653a8e134fe1`. [Model issue #46](https://github.com/DeFiScoring/model/issues/46)

The website's coverage calculator has SHA-256 `097f7b38d46d9d7d6091dfe54c876527327adbc47ebe24dd76d838742f61e0be`, identical to the already pinned comparison input. The evaluator repeated 2,000 generated snapshots. Both implementations returned shares for 1,906 snapshots and refused 94. All 15,248 compared shares agreed within the recorded tolerance. The hand-computed fixture remains 5 covered out of 8 total. The reference refuses blank, negative, nonfinite and duplicate caps and reports empty and zero denominators explicitly. The website still accepts a network assigned to two families and does not report rank conflicts. The independent reference refuses the family conflict and flags the inconsistent rank while deriving its share from observed caps. [Pinned website calculator](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/scripts/coverage/non-evm-coverage.mjs)

The protocol footprint column reports whether a V3 module appears at the pinned Aave Address Book tree of 23 December. Its MIT-licensed source provides a dated listing. Confidence is high for the listing itself. The activity column repeats the qualitative, research-only signal recorded on 26 December with medium confidence. No restricted quantities are reproduced. The technical policy column comes from the website's admission record and has no adoption inputs. [Aave Address Book tree](https://github.com/aave-dao/aave-address-book/tree/6959f9df029db21c0ba7c087279a22c35125e6ca/src/ts) · [Dated activity evidence](network-evidence.md) · [Website decision record](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/docs/decisions/cloudflare-network-admission.json)

| Network | Activity within the five-network study | Aave V3 Address Book | Website policy |
|---|---|---|---|
| Ethereum | Largest observed TVL in the study | Ethereum module and additional instances | Candidate-only, fixture |
| Base | In the next group with Solana | Base module | Blocked |
| Arbitrum One | Below Ethereum, Base and Solana | Arbitrum module | Blocked |
| Solana | In the next group with Base | No V3 module found in the pinned tree | Blocked |
| Bitcoin | Smallest observed TVL in the study | No V3 module found in the pinned tree | Blocked |
| Optimism | Outside this five-network activity study | Optimism module | Blocked |
| Polygon PoS | Outside this five-network activity study | Polygon module | Blocked |

A listing gives a research lead. Current deployment activity, historical TVL and the full ranked asset universe need their own dated evidence and reuse rights. The authorized historical snapshot was unavailable, so exact historical replication remains open. Network policy requires its own finality, source and owner evidence.

## Offline chain coverage and product policy

The product revision `cd2ae32530765360e5ebe5626f2a2e4c8bad7a59` contains the same conformance kit, adapter interface, admission record and coverage calculator bytes as the earlier pin. Its production record has 25 entries. [Pinned product admission record](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/docs/decisions/cloudflare-network-admission.json)

| Network | Replay coverage | Required evidence or unsupported capability | Product decision |
|---|---|---|---|
| Ethereum | Verified for the pinned offline adapter fixture | Exact block hash, complete logs and a canonical finalized checkpoint. Historical account state and proof availability remain unverified. | Candidate-only, effective source is fixture |
| Optimism | Experimental, synthetic OP Stack histories | Posted batch and canonical Ethereum anchor. Sequencer head alone cannot establish settlement. | Blocked |
| Arbitrum One | Experimental, synthetic Nitro histories | Posted batch and canonical Ethereum anchor. Historical blobs need retained evidence. | Blocked |
| Base | Experimental, synthetic OP Stack histories | Posted batch, canonical Ethereum anchor and complete L2 logs. | Blocked |
| Polygon PoS | Experimental, synthetic milestones | Correct milestone and eligible vote weights for the selected range. | Blocked |
| BNB Smart Chain | Experimental, synthetic finality votes | Justified block and direct justified child, or an explicitly weaker confirmation policy. | Blocked |
| Avalanche C-Chain | Experimental, synthetic acceptance records | Regime-specific acceptance. Preserve execution and settlement separately when the regime requires both. | Blocked |
| Solana | Experimental, synthetic slots | Parent-linked slot coverage and the applicable root or stake certificate. Silence cannot prove a slot was skipped. | Blocked |
| Bitcoin | Experimental, synthetic most-work forks | Block work and configured confirmation depth. A protocol-finalized head is unsupported. | Blocked |
| Other 16 production entries | Unsupported by the Rust replay | No chain profiles or conformance claims in this comparison. Cross-chain messages establish evidence on their source network only. | Blocked |

Experimental rows have offline fixtures and pinned policy comparisons. Admission still requires a provider-specific capture, retention and rights evidence and owner approval. Transaction receipt proofs, arbitrary storage, historical state, and fee reads are beyond the offline replay interface. [Rust replay evidence](https://github.com/DeFiScoring/model/pull/422)

| Source class | Product requirement it could support | Required verification |
|---|---|---|
| Full node | Validate headers and recent event history on a separately operated service | Prove retained ranges and recovery to the last finalized checkpoint. A pruned node leaves historical gaps. |
| Archive node | Retrieve past state or receipts where the client retains them | Check each method at pinned oldest and newest blocks. EVM historical proofs also need the relevant trie data and a trusted header. |
| RPC | Bounded hash-pinned reads behind the existing adapter | Verify chain ID and genesis, exact requested range, independent upstream provenance and errors on gaps. Record egress, retention and terms. |
| Indexer | Search and candidate selection | Check each returned event against canonical evidence and track the index watermark. Absence of a row cannot establish a zero observation. |
| Hybrid | Keep authoritative backfill and search independently verifiable | Reconcile both against identical ranges and pinned checkpoints. Record the cost of the same workload, including recovery. |

The opt-in strict policy currently excludes self-hosted nodes, external RPC, tunnels to third-party nodes and public fallback endpoints. The comparison leaves egress, restore time, rights and monthly cost unresolved until each deployment has dated evidence. A future Worker interface can serve bounded immutable result pages from a separately authorized evidence store. Bind each page to chain and genesis, range and block hashes, effective and knowledge cutoffs, source generation, finality, and the checkpoint and response digests. Serve an explicit gap or stale result when the latest complete cohort is unavailable. Keep node operation, bulk backfill and replay outside request handling, subject to the selected product policy. [Pinned product chain-state contract](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/docs/data-contracts/chain-state-inputs.json)

## Reproduction

With `DSI_WEBSITE_REPO` pointing to local Git objects and `AAVE_BOOK_REPO` pointing to the local public Address Book repository, run from the model root:

```bash
git -C "$DSI_WEBSITE_REPO" show 43438c2c51ea93baa4f95e34c45d653a8e134fe1:scripts/coverage/non-evm-coverage.mjs | sha256sum
git -C "$AAVE_BOOK_REPO" ls-tree -r --name-only 6959f9df029db21c0ba7c087279a22c35125e6ca src/ts | rg 'AaveV3(Ethereum|Base|Arbitrum|Optimism|Polygon|Solana|Bitcoin)'
cd native/python/eval
python3 -m unittest discover -s tests/coverage -t .
python3 -m dsi_eval.coverage upstream
python3 -m dsi_eval.coverage digest 10000
python3 -m dsi_eval.coverage digest 20000
```

The coverage suite passed 93 tests with zero failures and zero skips under Python 3.12 and Node 22.24.0. The comparison input digest is `ede719a0b6f3cee134f03a2f17078cbf7c56955ff50e097fcb8d7fe47dbd96fa`. The report digest is `c21c23665c0de99ea062dc4eafa5d05b8def4551fd34b668787dce2030e3fc3d`.

| Generated rows | Median wall time | Peak process RSS | Result digest |
|---|---:|---:|---|
| 10,000 | 2.21 s | 29.0 MiB | `ebf5b2601dde467213f1d7062ea7edd34f9d55c66d95ac871ad54c9348c614ad` |
| 20,000 | 6.68 s | 45.5 MiB | `9d9a7938d5e182a708f6125eca51405e2daf1ccb6df8a5b5d654235b950d7352` |

Five fresh processes ran each load on a shared Linux host with a four-core quota and concurrent legacy tests. Peak RSS is the largest child high-water mark. The digests match the earlier inputs and calculations. The timing includes interpreter startup and is specific to this run. Reverting this evidence refresh restores the earlier documentation.
