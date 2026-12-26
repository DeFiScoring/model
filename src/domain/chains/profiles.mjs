// Per-network canonicality, ordering and finality semantics for nine networks.
//
// Every statement was read from the network's own specification, client or
// documentation repository at the commit listed under `sources`. Semantics
// that changed on a date are separate regimes, because a historical replay
// must apply the rule in force at that height.
//
// DSI admission is always "research_only". `product_admission` repeats the
// product's recorded decision and is never derived or upgraded here.

import { refusal } from "../replay/lib/refuse.mjs";
import { instant } from "../replay/lib/evidence.mjs";

const s = (repository, commit, path) => Object.freeze({ repository: `https://github.com/${repository}`, commit, path, read_on: "2026-12-24" });
const PRODUCT = Object.freeze({ record: "docs/decisions/cloudflare-network-admission.json", revision: "2026-12-16.1", policy: "cloudflare-strict-source" });
const blocked = Object.freeze({ ...PRODUCT, decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" });
const EVM_EVENT = Object.freeze(["block_hash", "tx_index", "log_index"]);

const net = (o) => Object.freeze({ dsi_admission: "research_only", product_admission: blocked, ...o, regimes: Object.freeze(o.regimes.map((r) => Object.freeze({ from: null, ...r }))), sources: Object.freeze(o.sources), traps: Object.freeze(o.traps) });

export const NETWORKS = Object.freeze({
  "eip155:1": net({
    name: "Ethereum", family: "evm-l1", position: "height", event_identity: EVM_EVENT, anchor: null, replay: "supported",
    product_admission: Object.freeze({ ...PRODUCT, decision: "candidate-only", effective_source: "fixture", reason: "candidate_not_admitted" }),
    regimes: [{ id: "casper-ffg", kind: "checkpoint_tag" }],
    sources: [s("ethereum/consensus-specs", "f6c5571616b2e22b1975a7da6757a026f909c49b", "specs/phase0/beacon-chain.md"), s("ethereum/execution-apis", "074c220c6a19b89f5c75642c23a44e036c35a60c", "src/schemas/block.yaml")],
    traps: ["`finalized` and `safe` can fail to resolve; the method then answers as for an unknown block. That is not height zero.", "Finality stalls when under two thirds of stake attests. The finalized height then stops while `latest` advances."],
  }),
  "bip122:000000000019d6689c085ae165831e93": net({
    name: "Bitcoin", family: "bitcoin", position: "height", event_identity: Object.freeze(["block_hash", "tx_index", "output_index"]), anchor: null, replay: "supported",
    regimes: [{ id: "nakamoto", kind: "work_depth" }],
    sources: [s("bitcoin-dot-org/developer.bitcoin.org", "813ba3fb5eae85cfdfffe91d12f2df653ea8b725", "devguide/payment_processing.rst"), s("bitcoin/bitcoin", "f53ba7ee780a5d49b8bdaf0339c8a8c40fd2f55b", "src/rpc/blockchain.cpp")],
    traps: ["There is no protocol finality. Six confirmations is payment policy, so depth is a caller parameter here and has no default.", "The best chain has the most cumulative work, which is not always the longest.", "`confirmations` is -1 for a block off the main chain."],
  }),
  "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp": net({
    name: "Solana", family: "solana", position: "slot", event_identity: Object.freeze(["block_hash", "tx_index", "instruction_index", "inner_index"]), anchor: null, replay: "supported",
    regimes: [{ id: "tower-bft", kind: "rooted_slot" }, { id: "alpenglow", kind: "certificate", from: Object.freeze({ epoch: 1064, after_slot: 459_652_999, date: "2026-10-21" }) }],
    sources: [s("solana-foundation/solana-com", "094f07d172c5c34c539ef6e0f6c1455877bf6512", "apps/docs/content/docs/en/defi/finality.mdx"), s("solana-foundation/solana-improvement-documents", "eeeeb966deb9169b19a81cb03368b981b8d1cb31", "proposals/0326-alpenglow.md")],
    traps: ["A slot can be skipped. A missing slot is proven skipped only by a later block whose parent slot jumps over it; otherwise it is a gap.", "Until epoch 1064 a block took about 32 slots to finalize. After it, a certificate finalizes a block regardless of later blocks.", "`confirmed` now means the same as `finalized`. Older records labelled `confirmed` do not."],
  }),
  "eip155:42161": net({
    name: "Arbitrum One", family: "arbitrum-nitro", position: "height", event_identity: EVM_EVENT, anchor: "eip155:1", replay: "supported",
    regimes: [{ id: "parent-chain-derived", kind: "l1_derived" }],
    sources: [s("OffchainLabs/arbitrum-docs", "1036aad14f200a2c7e29a6e9dd8223ee1893994c", "content/docs/how-arbitrum-works/reference/finality-and-reorgs.mdx")],
    traps: ["`block.number` inside a contract is an approximate parent-chain number, not the Arbitrum height.", "Assertion cadence neither causes nor bounds a reorg.", "Fast Feed messages carry no block hash and must not be indexed.", "Withdrawal completion on Ethereum is a separate, later event."],
  }),
  "eip155:10": net({
    name: "OP Mainnet", family: "op-stack", position: "height", event_identity: EVM_EVENT, anchor: "eip155:1", replay: "supported",
    regimes: [{ id: "l1-derived", kind: "l1_derived" }],
    sources: [s("ethereum-optimism/specs", "a372bef1a8be0bfd3a4c7c73ae956a2288696f07", "specs/protocol/derivation.md"), s("ethereum-optimism/specs", "a372bef1a8be0bfd3a4c7c73ae956a2288696f07", "specs/glossary.md")],
    traps: ["An unsafe head is a sequencer promise and can be replaced.", "A withdrawal called finalized after the dispute window is unrelated to L2 block finality."],
  }),
  "eip155:8453": net({
    name: "Base", family: "op-stack", position: "height", event_identity: EVM_EVENT, anchor: "eip155:1", replay: "supported",
    regimes: [{ id: "l1-derived", kind: "l1_derived" }],
    sources: [s("base/node", "36cedd9185512d8664721ab3fd89381ddd0fcd97", "README.md"), s("ethereum-optimism/specs", "a372bef1a8be0bfd3a4c7c73ae956a2288696f07", "specs/protocol/derivation.md")],
    traps: ["Finality is taken from the OP Stack specification that Base names as its basis. Base-specific divergence was not independently verified.", "Client releases moved to the base/base repository."],
  }),
  "eip155:137": net({
    name: "Polygon PoS", family: "polygon-pos", position: "height", event_identity: EVM_EVENT, anchor: null, replay: "supported",
    regimes: [{ id: "milestones", kind: "milestone" }],
    sources: [s("0xPolygon/Polygon-Improvement-Proposals", "82764b3d4ed4e9a71e226f93b88a6f3aad9f7e22", "PIPs/PIP-11.md"), s("maticnetwork/bor", "e4c1268d92af702c1c4ac937bb38c21f4a1ae11b", "eth/api.go"), s("0xPolygon/heimdall-v2", "85d41462ae1c5f71743c051d2457e161f3830c9b", "x/milestone/README.md")],
    traps: ["Bor's `finalized` is the latest milestone, else the latest checkpoint, and only when the stored hash matches the local block. Otherwise it returns an error.", "Before milestones, finality was probabilistic until a checkpoint. The activation height was not verified, so older history is unsupported."],
  }),
  "eip155:43114": net({
    name: "Avalanche C-Chain", family: "avalanche", position: "height", event_identity: EVM_EVENT, anchor: null, replay: "supported",
    regimes: [{ id: "snowman-synchronous", kind: "acceptance" }, { id: "helicon-continuous-execution", kind: "acceptance", from: Object.freeze({ date: "2026-09-22", scheduled_time: "2026-09-22T15:00:00Z" }) }],
    sources: [s("ava-labs/builders-hub", "a7ad87045089d11ce45a0cc73696b9a778c36e43", "content/docs/nodes/architecture/execution/index.mdx"), s("ava-labs/avalanchego", "088d735d20a9f6b5362cfe0b2740275f8e9cc53d", "RELEASES.md")],
    traps: ["Since Helicon a block is final when consensus accepts it, but its receipts exist only after execution.", "Since Helicon the `safe` and `finalized` RPC tags return the last block whose state root is committed. They lag acceptance and are not a finality signal.", "The state root of block N appears in a later header, at least five seconds later."],
  }),
  "eip155:56": net({
    name: "BNB Smart Chain", family: "bsc", position: "height", event_identity: EVM_EVENT, anchor: null, replay: "supported",
    regimes: [{ id: "fast-finality", kind: "justified_pair" }],
    sources: [s("bnb-chain/BEPs", "be0d859d041aa05cbb94d803bd1f0fcfa753598f", "BEPs/BEP126.md"), s("bnb-chain/BEPs", "be0d859d041aa05cbb94d803bd1f0fcfa753598f", "BEPs/BEP-590.md")],
    traps: ["If two thirds of validators do not vote, blocks continue without fast finality. A depth rule is then probabilistic and is labelled so.", "Published block-time figures disagree between pages of the same documentation, so no time-to-finality is asserted.", "Since BEP-590 an attestation can cover an ancestor up to three blocks back, so a header without a parent attestation does not prove the parent unjustified."],
  }),
});

export function network(id) {
  if (!Object.hasOwn(NETWORKS, id)) return Object.freeze({ replay: "unsupported", reason: "no_verified_semantics", network: id });
  return NETWORKS[id];
}

/** The regime in force. Ambiguity about which side of a change a block lies on is an error, not a guess. */
export function regimeAt(id, at = {}) {
  const n = network(id);
  if (n.replay === "unsupported") throw refusal(RangeError, "unsupported_network", id);
  let current = n.regimes[0];
  for (const r of n.regimes.slice(1)) {
    if (r.from.epoch !== undefined) {
      if (!Number.isSafeInteger(at.epoch)) throw new TypeError("regime_needs_epoch");
      if (at.epoch === r.from.epoch && !Number.isSafeInteger(at.position)) throw new TypeError("regime_needs_slot"); // the change falls inside this epoch
      if (at.epoch > r.from.epoch || (at.epoch === r.from.epoch && at.position > r.from.after_slot)) current = r;
    } else {
      if (typeof at.time !== "string") throw new TypeError("regime_needs_time");
      if (instant(at.time, "regime_time") >= instant(r.from.scheduled_time)) current = r;
    }
  }
  return current;
}
