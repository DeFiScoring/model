# Network evidence

Rendered from [`networks.v1.json`](../../evaluation/network-coverage/networks.v1.json). State of 2026-12-26. Do not edit by hand.

This is research. It has no combined score, admits no network and activates no source. Figures from sources that restrict republication are left out.

Confidence: **high** means that the project's own text was read, or a cited file was checked. **Medium** means a search summary of the page or a secondary record. **None** means no evidence.

## Research order, one question at a time

| Question | Basis | Order | Next | Confidence | Reason |
|---|---|---|---|---|---|
| Where can lending research go deeper with the calculations that exist? | Aave V3 is listed, then lending activity. | ethereum, base, arbitrum-one | solana | medium | Solana needs a reference for different lending rules. Bitcoin has no evidenced native lending. |
| Which native value is not read today? | Native exposure in the dated product record. | bitcoin, solana | none | medium | Other uncovered families are in the product record and were not examined here. The owner deferred the choice in website issue 211. |
| Which network has a source that the current product rule could consider? | A Cloudflare-native source exists. | ethereum | none | high | Every other network here is blocked by that rule. A candidate is not an active source. |

The orders answer different questions and must not be merged into one ranking.

## Native exposure

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Largest part of native value on networks that the product already reads. | medium | [native-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/first-non-evm-adapter.md) | The product record keeps the figures; their licence is under review. |
| base | No separate native asset: fees are paid in ether. | medium | [native-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/first-non-evm-adapter.md) | Ether on Base counts at Ethereum in a home-network view. |
| arbitrum-one | No native gas asset: fees are paid in ether. ARB is a protocol token. | medium | [native-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/first-non-evm-adapter.md) | Ether on Arbitrum counts at Ethereum in a home-network view. |
| solana | SOL is native value that the product does not read. | medium | [native-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/first-non-evm-adapter.md) | The product record keeps the figures; their licence is under review. |
| bitcoin | Largest single native value that the product does not read, by a wide margin. | medium | [native-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/first-non-evm-adapter.md) | The product record keeps the figures; their licence is under review. |

Not examined: bnb-smart-chain, tron, avalanche-c-chain, op-mainnet, polygon-pos.

## Protocol footprint

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Aave V3 is listed, with separate Lido, EtherFi and Horizon instances. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | A listing does not prove that a market is active. |
| base | Aave V3 is listed. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | A listing does not prove that a market is active. |
| arbitrum-one | Aave V3 is listed. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | A listing does not prove that a market is active. |
| solana | No Aave V3 listing. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | Absence from one file does not prove that no deployment exists. |
| bitcoin | No Aave V3 listing. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | Wrapped bitcoin on other networks belongs to those networks' risk, not to Bitcoin. |
| bnb-smart-chain | Aave V3 is listed. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | A listing does not prove that a market is active. |
| tron | No Aave V3 listing. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | Absence from one file does not prove that no deployment exists. |
| avalanche-c-chain | Aave V3 is listed. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | A listing does not prove that a market is active. |
| op-mainnet | Aave V3 is listed. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | A listing does not prove that a market is active. |
| polygon-pos | Aave V3 is listed. | high | [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | A listing does not prove that a market is active. |

## Defi activity

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Largest total value locked of the networks compared. | medium | [llama-chains](https://defillama.com/chains) | Figures are left out because the source restricts republication. The order was checked in the source's public API on 2026-12-26. How the source counts was not reviewed. |
| base | Second group by value locked, close to Solana and TRON. | medium | [llama-chains](https://defillama.com/chains) | Figures are left out because the source restricts republication. The order was checked in the source's public API on 2026-12-26. How the source counts was not reviewed. |
| arbitrum-one | Smaller than Ethereum, Base and Solana by value locked. | medium | [llama-chains](https://defillama.com/chains) | Figures are left out because the source restricts republication. The order was checked in the source's public API on 2026-12-26. How the source counts was not reviewed. |
| solana | Second group by value locked, close to Base and TRON. | medium | [llama-chains](https://defillama.com/chains) | Figures are left out because the source restricts republication. The order was checked in the source's public API on 2026-12-26. How the source counts was not reviewed. |
| bitcoin | Smallest value locked of the five. | medium | [llama-chains](https://defillama.com/chains) | Figures are left out because the source restricts republication. The order was checked in the source's public API on 2026-12-26. How the source counts was not reviewed. |

Not examined: bnb-smart-chain, tron, avalanche-c-chain, op-mainnet, polygon-pos.

## Lending relevance

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Largest lending deposits of the networks compared, led by Aave and Morpho. | medium | [llama-lending](https://defillama.com/protocols/lending) | Figures are left out because the source restricts republication. Seen through a search summary only. |
| base | Lending is large, and Morpho is much larger than Aave V3 there. | medium | [llama-lending](https://defillama.com/protocols/lending) | One lending protocol is close to the whole network total, so the counting method needs a check. Figures are left out because the source restricts republication. Seen through a search summary only. |
| arbitrum-one | Aave V3 is the largest lender, followed by Morpho, Fluid and Compound V3. | medium | [llama-lending](https://defillama.com/protocols/lending) | Figures are left out because the source restricts republication. Seen through a search summary only. |
| solana | Kamino is the main lender found. Its rules are not Aave rules, so a new reference is needed. | medium | [llama-lending](https://defillama.com/protocols/lending) | Jupiter Lend was not found. Figures are left out because the source restricts republication. Seen through a search summary only. |
| bitcoin | No evidence | none | none | No native lending protocol was evidenced. That is missing evidence, not proof of none. |
| tron | JustLend is the main lender found. | low | [llama-lending](https://defillama.com/protocols/lending) | Two pages of the source disagree widely about its size. |

Not examined: bnb-smart-chain, avalanche-c-chain, op-mainnet, polygon-pos.

## History

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Full nodes drop old state, so past balances need an archive node of about 2 TB to 12 TB. Clients may drop history from before the Merge. | high | [eth-archive](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/nodes-and-clients/archive-nodes/index.md), [eth-node](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/nodes-and-clients/run-a-node/index.md) | Size depends on the client. |
| base | Archive nodes are supported on large local disks. | medium | [base-node](https://docs.base.org/base-chain/node-operators/performance-tuning) | Archive size was not found. |
| arbitrum-one | An archive snapshot is about 3.7 TB. Blocks before 22,207,817 also need an older node type. | high | [arb-archive](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/docs/run-a-node/more-types/run-archive-node.mdx) | Sizes change. |
| solana | Nodes normally keep a rolling window. Older history comes from a separate store. | medium | [sol-ledger](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/docs/content/docs/en/defi/exchange.mdx), [sol-node](https://docs.anza.xyz/operations/requirements) | Who serves full history, and on what terms, is open. |
| bitcoin | A default node keeps the whole chain, about 750 GB. A pruned node cannot serve old blocks. | medium | [btc-node](https://bitcoin.org/en/bitcoin-core/features/requirements) | Address balances need an extra index. |
| avalanche-c-chain | An archive needs about 12.5 TB. | high | [avax-node](https://github.com/ava-labs/builders-hub/blob/a7ad870/content/docs/nodes/system-requirements.mdx) | None noted. |

Not examined: bnb-smart-chain, tron, op-mainnet, polygon-pos.

## Provider independence

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Several consensus and execution clients exist and anyone can run a node. | medium | [eth-clients](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/nodes-and-clients/client-diversity/index.md) | The published client shares are from 2025 and contradict each other in one place. |
| base | One operator orders transactions. Public endpoints are rate limited, are not for production and lost trace methods in October 2026. | medium | [l2beat-base](https://github.com/l2beat/l2beat/blob/main/packages/config/src/projects/base/base.ts), [base-limits](https://docs.base.org/specifications/transactions/throughput-and-limits) | The operator claim was read at source, the endpoint terms through a search summary. |
| arbitrum-one | One operator orders transactions. The documents list several third-party providers. | medium | [l2beat-arb](https://github.com/l2beat/l2beat/blob/main/packages/config/src/projects/arbitrum/arbitrum.ts) | No statement that public endpoints are unsuitable for production was found. |
| solana | Public endpoints are for development. Production use needs a private provider. | high | [sol-rpc](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/docs/content/docs/en/rpc/providers.mdx) | Client shares were not found. |
| bitcoin | Anyone can run a full node on modest hardware, so no provider is required. | medium | [btc-node](https://bitcoin.org/en/bitcoin-core/features/requirements) | The rights to use hosted explorers commercially are unclear in the product record. |
| bnb-smart-chain | Public endpoints are rate limited and refuse log queries. | high | [bnb-rpc](https://github.com/bnb-chain/bnb-chain.github.io/blob/22396cc/docs/bnb-smart-chain/developers/json_rpc/json-rpc-endpoint.md) | Other providers were not examined. |

Not examined: tron, avalanche-c-chain, op-mainnet, polygon-pos.

## Finality

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Economic finality after about two epochs, near 13 minutes. | high | [eth-pos](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/consensus-mechanisms/pos/index.md), [arb-final](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/docs/how-arbitrum-works/reference/finality-and-reorgs.mdx) | Finality can stall when a third of the stake does not vote. |
| base | Inclusion within a second, batch on Ethereum in about 2 minutes, final after about 20 minutes. | medium | [base-final](https://docs.base.org/specifications/transactions/transaction-finality) | Use Base's own documents: it left the Superchain in 2026. |
| arbitrum-one | The latest block is a promise by the sequencer. The safe and finalized tags follow Ethereum after the batch is posted. | high | [arb-final](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/docs/how-arbitrum-works/reference/finality-and-reorgs.mdx) | Dispute periods apply to withdrawals, not to this. |
| solana | Since epoch 1064, on 21 October 2026, votes certify a block directly, with a target near 150 milliseconds. Before that it took about 32 slots. | high | [sol-alpenglow](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/media/content/upgrades/alpenglow.mdx), [sol-final](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/docs/content/docs/en/defi/finality.mdx) | The time is a target. One press report gave a longer time at launch. |
| bitcoin | Probabilistic only. Six confirmations is a convention, not a rule. | medium | [btc-pay](https://developer.bitcoin.org/devguide/payment_processing.html) | A threshold is a policy that a person must choose. |
| bnb-smart-chain | Fast finality in about two blocks, with a probabilistic fallback. | high | [bnb-final](https://github.com/bnb-chain/bnb-chain.github.io/blob/22396cc/docs/bnb-smart-chain/introduction.md) | Two official pages give different times. |
| tron | A block is final once 19 of 27 producers have built on it. | high | [tron-final](https://github.com/tronprotocol/documentation-en/blob/8c9f30a/docs/mechanism-algorithm/dpos.md) | Producer concentration was not examined. |
| avalanche-c-chain | Final in under a second by repeated sampling. | high | [avax-final](https://github.com/ava-labs/builders-hub/blob/a7ad870/content/docs/primary-network/avalanche-consensus.mdx) | The safety is a tunable probability. |
| op-mainnet | Unsafe, safe and finalized stages. Final after about 13 minutes or more. | high | [op-final](https://github.com/ethereum-optimism/docs/blob/8a4bf24/op-stack/transactions/transaction-finality.mdx) | The page gives ranges of up to 30 minutes. |
| polygon-pos | No evidence | none | none | Not found. |

## Reorganization

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Short replacements happen before finality. Reverting a final block costs at least a third of the stake. | high | [eth-pos](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/consensus-mechanisms/pos/index.md) | A design statement, not a measured frequency. |
| base | Blocks can be replaced until they are derived from Ethereum data. | medium | [base-final](https://docs.base.org/specifications/transactions/transaction-finality) | A design statement, not a measured frequency. |
| arbitrum-one | After posting, only a replacement on Ethereum can replace blocks. Fraud proofs do not. | high | [arb-final](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/docs/how-arbitrum-works/reference/finality-and-reorgs.mdx) | A design statement, not a measured frequency. |
| solana | A processed block can still be skipped. Reversing a final block needs more than 20% of the stake to act against the rules. | high | [sol-final](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/docs/content/docs/en/defi/finality.mdx) | A design statement, not a measured frequency. |
| bitcoin | The newest block is replaced now and then by accident. The risk falls with depth. | medium | [btc-pay](https://developer.bitcoin.org/devguide/payment_processing.html) | No measured frequency was collected. |

Not examined: bnb-smart-chain, tron, avalanche-c-chain, op-mainnet, polygon-pos.

## Operating cost

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Recommended node: 4 or more cores, 32 GB memory, fast disk of 4 TB. | high | [eth-node](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/nodes-and-clients/run-a-node/index.md) | Archive storage comes on top. No price was collected. |
| base | 8 or more cores, 32 GB to 64 GB memory, fast local disk. | medium | [base-node](https://docs.base.org/base-chain/node-operators/performance-tuning) | No price was collected. |
| arbitrum-one | Minimum 8 cores and 64 GB memory, recommended 16 cores and 128 GB. | high | [arb-node](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/partials/_hardware-requirements.mdx) | No price was collected. |
| solana | An indexed read node needs about 16 cores and 512 GB memory. | medium | [sol-node](https://docs.anza.xyz/operations/requirements) | The largest requirement found. No price was collected. |
| bitcoin | Lowest of the five: about 750 GB of disk by default. | medium | [btc-node](https://bitcoin.org/en/bitcoin-core/features/requirements) | No price was collected. |

Not examined: bnb-smart-chain, tron, avalanche-c-chain, op-mainnet, polygon-pos.

## Data licence

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | Bulk data is offered by two public programmes, with unclear reuse rights. | medium | [aws-data](https://github.com/awslabs/open-data-registry/blob/main/datasets/aws-public-blockchain.yaml), [bq-data](https://github.com/blockchain-etl/public-datasets/blob/master/README.md), [llama-terms](https://defillama.com/terms), [gecko-terms](https://www.coingecko.com/en/api_terms) | Aggregator figures need a written licence, and no dataset with an explicit public-domain grant was found. |
| base | Bulk data is offered by one public programme, with unclear reuse rights. | medium | [aws-data](https://github.com/awslabs/open-data-registry/blob/main/datasets/aws-public-blockchain.yaml), [llama-terms](https://defillama.com/terms), [gecko-terms](https://www.coingecko.com/en/api_terms) | Aggregator figures need a written licence, and no dataset with an explicit public-domain grant was found. |
| arbitrum-one | Bulk data is offered by one public programme and planned by another, with unclear reuse rights. | medium | [aws-data](https://github.com/awslabs/open-data-registry/blob/main/datasets/aws-public-blockchain.yaml), [bq-data](https://github.com/blockchain-etl/public-datasets/blob/master/README.md), [llama-terms](https://defillama.com/terms), [gecko-terms](https://www.coingecko.com/en/api_terms) | Aggregator figures need a written licence, and no dataset with an explicit public-domain grant was found. |
| solana | Bulk data is offered by one public programme, with unclear reuse rights. | medium | [bq-data](https://github.com/blockchain-etl/public-datasets/blob/master/README.md), [llama-terms](https://defillama.com/terms), [gecko-terms](https://www.coingecko.com/en/api_terms) | Aggregator figures need a written licence, and no dataset with an explicit public-domain grant was found. |
| bitcoin | Bulk data is offered by two public programmes, with unclear reuse rights. | medium | [aws-data](https://github.com/awslabs/open-data-registry/blob/main/datasets/aws-public-blockchain.yaml), [bq-data](https://github.com/blockchain-etl/public-datasets/blob/master/README.md), [llama-terms](https://defillama.com/terms), [gecko-terms](https://www.coingecko.com/en/api_terms) | Aggregator figures need a written licence, and no dataset with an explicit public-domain grant was found. |

Not examined: bnb-smart-chain, tron, avalanche-c-chain, op-mainnet, polygon-pos.

## Cloudflare

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | The Ethereum Gateway supports mainnet as a paid add-on. The product record lists it as a candidate only. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | No provider is active, and cost is unknown. |
| base | Not on the Ethereum Gateway list. The product record blocks Base for lack of a Cloudflare-native source. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | A Worker can still call another provider over HTTPS. No provider was tested. |
| arbitrum-one | Not on the Ethereum Gateway list. The product record blocks Arbitrum for lack of a Cloudflare-native source. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | A Worker can still call another provider over HTTPS. No provider was tested. |
| solana | Not on the Ethereum Gateway list. The product record blocks Solana for lack of a Cloudflare-native source. The owner deferred the choice of a first network outside the EVM family. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md), [issue-211](https://github.com/DeFiScoring/website/issues/211) | A Worker can still call another provider over HTTPS. No provider was tested. |
| bitcoin | Not on the Ethereum Gateway list. The product record blocks Bitcoin for lack of a Cloudflare-native source. The owner deferred the choice of a first network outside the EVM family. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md), [issue-211](https://github.com/DeFiScoring/website/issues/211) | A Worker can still call another provider over HTTPS. No provider was tested. |
| bnb-smart-chain | Not on the Ethereum Gateway list. The product record blocks BNB Smart Chain for lack of a Cloudflare-native source. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | A Worker can still call another provider over HTTPS. No provider was tested. |
| tron | Not on the Ethereum Gateway list. The product record blocks TRON for lack of a Cloudflare-native source. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | A Worker can still call another provider over HTTPS. No provider was tested. |
| avalanche-c-chain | Not on the Ethereum Gateway list. The product record blocks Avalanche for lack of a Cloudflare-native source. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | A Worker can still call another provider over HTTPS. No provider was tested. |
| op-mainnet | Not on the Ethereum Gateway list. The product record blocks OP Mainnet for lack of a Cloudflare-native source. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | A Worker can still call another provider over HTTPS. No provider was tested. |
| polygon-pos | Not on the Ethereum Gateway list. The product record blocks Polygon for lack of a Cloudflare-native source. | high | [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/), [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | A Worker can still call another provider over HTTPS. No provider was tested. |

## Maintenance

| Network | Finding | Confidence | Sources | Limitation |
|---|---|---|---|---|
| ethereum | The next hard fork, Glamsterdam, is live on the Sepolia testnet, and the Hoodi testnet was scheduled for 15 December 2026. It changes gas costs. | high | [eth-next](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/roadmap/glamsterdam/index.md) | The mainnet date is tentative. Activation on Hoodi was not confirmed. |
| base | Four upgrades activated between May and November 2026. The last one cut block time from 2 seconds to 200 milliseconds. | high | [base-code](https://github.com/base/base/blob/7f94f84/crates/common/chains/src/config.rs) | A window counted in blocks does not span constant time across that date. |
| arbitrum-one | Two system upgrades in 2026. | high | [arb-up](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/docs/notices/arbos61-upgrade-notice.mdx) | Only one official notice was read; the other date comes from a third party. |
| solana | Slot time fell from 400 to 200 milliseconds and consensus changed, both in October 2026. A planned release removes 31 read methods. | high | [sol-slots](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/media/content/upgrades/reduced-slot-times.mdx), [sol-alpenglow](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/media/content/upgrades/alpenglow.mdx), [sol-removal](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/media/content/upgrades/rpc-v2-0-and-agave-rpc-removal.mdx) | Slot windows do not span constant time across October 2026. |
| bitcoin | One major client release in April 2026, and a slower rate of change than the other four. | medium | [btc-core](https://github.com/bitcoin-core/bitcoincore.org/blob/master/_releases/31.0.md) | A contested soft-fork proposal was closed in 2026. Only its status was checked. |

Not examined: bnb-smart-chain, tron, avalanche-c-chain, op-mainnet, polygon-pos.

## Sources

| Source | Date stated | Date read | Rights |
|---|---|---|---|
| [native-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/first-non-evm-adapter.md) | 2026-12-15 | 2026-12-24 | unreviewed |
| [admission-record](https://github.com/DeFiScoring/website/blob/6f483efd7ae75cefc3a2544af292173508a89386/docs/decisions/cloudflare-network-admission.md) | 2026-12-16 | 2026-12-24 | unreviewed |
| [aave-book](https://github.com/aave-dao/aave-address-book/blob/main/src/ts/AaveAddressBook.ts) | undated | 2026-12-24 | public |
| [llama-chains](https://defillama.com/chains) | 2026-12-26 | 2026-12-26 | restricted |
| [llama-lending](https://defillama.com/protocols/lending) | 2026-12-17 | 2026-12-24 | restricted |
| [llama-terms](https://defillama.com/terms) | undated | 2026-12-24 | unreviewed |
| [gecko-terms](https://www.coingecko.com/en/api_terms) | undated | 2026-12-24 | unreviewed |
| [eth-archive](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/nodes-and-clients/archive-nodes/index.md) | 2026-09 | 2026-12-24 | public |
| [eth-node](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/nodes-and-clients/run-a-node/index.md) | undated | 2026-12-24 | public |
| [eth-pos](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/consensus-mechanisms/pos/index.md) | undated | 2026-12-24 | public |
| [eth-clients](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/developers/docs/nodes-and-clients/client-diversity/index.md) | 2025-10 | 2026-12-24 | public |
| [eth-next](https://github.com/ethereum/ethereum-org-website/blob/master/public/content/roadmap/glamsterdam/index.md) | 2026-12 | 2026-12-24 | public |
| [base-node](https://docs.base.org/base-chain/node-operators/performance-tuning) | undated | 2026-12-24 | public |
| [base-final](https://docs.base.org/specifications/transactions/transaction-finality) | undated | 2026-12-24 | public |
| [base-limits](https://docs.base.org/specifications/transactions/throughput-and-limits) | 2026-10-08 | 2026-12-24 | public |
| [base-code](https://github.com/base/base/blob/7f94f84/crates/common/chains/src/config.rs) | undated | 2026-12-24 | public |
| [l2beat-base](https://github.com/l2beat/l2beat/blob/main/packages/config/src/projects/base/base.ts) | 2026-12-24 | 2026-12-24 | public |
| [l2beat-arb](https://github.com/l2beat/l2beat/blob/main/packages/config/src/projects/arbitrum/arbitrum.ts) | 2026-12-24 | 2026-12-24 | public |
| [arb-archive](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/docs/run-a-node/more-types/run-archive-node.mdx) | 2026-12-23 | 2026-12-24 | public |
| [arb-final](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/docs/how-arbitrum-works/reference/finality-and-reorgs.mdx) | 2026-12-23 | 2026-12-24 | public |
| [arb-node](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/partials/_hardware-requirements.mdx) | 2026-12-23 | 2026-12-24 | public |
| [arb-up](https://github.com/OffchainLabs/arbitrum-docs/blob/1036aad/content/docs/notices/arbos61-upgrade-notice.mdx) | 2026-12-23 | 2026-12-24 | public |
| [sol-final](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/docs/content/docs/en/defi/finality.mdx) | 2026-12-24 | 2026-12-24 | public |
| [sol-ledger](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/docs/content/docs/en/defi/exchange.mdx) | 2026-12-24 | 2026-12-24 | public |
| [sol-rpc](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/docs/content/docs/en/rpc/providers.mdx) | 2026-12-24 | 2026-12-24 | public |
| [sol-node](https://docs.anza.xyz/operations/requirements) | undated | 2026-12-24 | public |
| [sol-alpenglow](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/media/content/upgrades/alpenglow.mdx) | 2026-11 | 2026-12-24 | public |
| [sol-slots](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/media/content/upgrades/reduced-slot-times.mdx) | 2026-10 | 2026-12-24 | public |
| [sol-removal](https://github.com/solana-foundation/solana-com/blob/7e2bec2/apps/media/content/upgrades/rpc-v2-0-and-agave-rpc-removal.mdx) | 2026-12-24 | 2026-12-24 | public |
| [btc-node](https://bitcoin.org/en/bitcoin-core/features/requirements) | undated | 2026-12-24 | public |
| [btc-pay](https://developer.bitcoin.org/devguide/payment_processing.html) | undated | 2026-12-24 | public |
| [btc-core](https://github.com/bitcoin-core/bitcoincore.org/blob/master/_releases/31.0.md) | 2026-04-19 | 2026-12-24 | public |
| [cf-net](https://developers.cloudflare.com/web3/ethereum-gateway/reference/supported-networks/) | 2026-04-16 | 2026-12-24 | public |
| [aws-data](https://github.com/awslabs/open-data-registry/blob/main/datasets/aws-public-blockchain.yaml) | undated | 2026-12-24 | unreviewed |
| [bq-data](https://github.com/blockchain-etl/public-datasets/blob/master/README.md) | undated | 2026-12-24 | unreviewed |
| [bnb-final](https://github.com/bnb-chain/bnb-chain.github.io/blob/22396cc/docs/bnb-smart-chain/introduction.md) | 2026-12-24 | 2026-12-24 | public |
| [bnb-rpc](https://github.com/bnb-chain/bnb-chain.github.io/blob/22396cc/docs/bnb-smart-chain/developers/json_rpc/json-rpc-endpoint.md) | 2026-12-24 | 2026-12-24 | public |
| [tron-final](https://github.com/tronprotocol/documentation-en/blob/8c9f30a/docs/mechanism-algorithm/dpos.md) | 2026-12-18 | 2026-12-24 | public |
| [avax-node](https://github.com/ava-labs/builders-hub/blob/a7ad870/content/docs/nodes/system-requirements.mdx) | 2026-12-24 | 2026-12-24 | public |
| [avax-final](https://github.com/ava-labs/builders-hub/blob/a7ad870/content/docs/primary-network/avalanche-consensus.mdx) | 2026-12-24 | 2026-12-24 | public |
| [op-final](https://github.com/ethereum-optimism/docs/blob/8a4bf24/op-stack/transactions/transaction-finality.mdx) | 2026-04-06 | 2026-12-24 | public |
| [issue-211](https://github.com/DeFiScoring/website/issues/211) | 2026-12-23 | 2026-12-24 | unreviewed |
