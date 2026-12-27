//! Canonicality, ordering and finality semantics of nine networks.
//!
//! Every statement was read from the network's own specification, client or
//! documentation repository at the commit in `sources`. Semantics that changed
//! on a date are separate regimes, because a replay must apply the rule that
//! was in force at that height.
//!
//! DSI admission is always `research_only`. `product_admission` repeats the
//! recorded decision of the product, and is never derived or upgraded here.
use crate::{Error, Result};
use dsi_replay::evidence::instant;

/// What DSI may use any of these networks for.
pub const DSI_ADMISSION: &str = "research_only";
/// Where the product's decisions are recorded, with revision and policy.
pub const PRODUCT_RECORD: [&str; 3] = ["docs/decisions/cloudflare-network-admission.json", "2026-12-16.1", "cloudflare-strict-source"];

/// How a network numbers its blocks.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Position {
    /// Each block is one higher than its parent.
    Height,
    /// A slot can stay empty.
    Slot,
}

/// What makes a block final.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Rule {
    /// The consensus layer marks a checkpoint.
    CheckpointTag,
    /// Only depth, which is policy and never finality.
    WorkDepth,
    /// A rooted slot.
    RootedSlot,
    /// A certificate of stake.
    Certificate,
    /// The block of the parent chain that carries the data.
    ParentDerived,
    /// A milestone with two thirds of the voting power.
    Milestone,
    /// Acceptance by consensus.
    Acceptance,
    /// A justified block with a justified child.
    JustifiedPair,
}

/// When a regime begins.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Change {
    /// With the network, or before the oldest history that is supported.
    Start,
    /// Inside an epoch, after a slot.
    Epoch {
        /// The epoch.
        epoch: i64,
        /// The last slot under the old rule.
        after_slot: i64,
    },
    /// At a moment.
    Time(&'static str),
}

/// A rule and when it begins.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Regime {
    /// Its name.
    pub id: &'static str,
    /// The rule.
    pub rule: Rule,
    /// Its start.
    pub from: Change,
}

/// The product's own decision about a network.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Admission {
    /// The decision.
    pub decision: &'static str,
    /// What serves the network there.
    pub effective_source: &'static str,
    /// Why.
    pub reason: &'static str,
}

/// Where a statement was read.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Source {
    /// The repository.
    pub repository: &'static str,
    /// The commit.
    pub commit: &'static str,
    /// The file.
    pub path: &'static str,
    /// The day.
    pub read_on: &'static str,
}

/// One network.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Profile {
    /// CAIP-2 identifier.
    pub id: &'static str,
    /// Usual name.
    pub name: &'static str,
    /// Networks with the same mechanics share a family.
    pub family: &'static str,
    /// How blocks are numbered.
    pub position: Position,
    /// The fields that name one event.
    pub event_identity: &'static [&'static str],
    /// The parent chain, for a layer 2.
    pub anchor: Option<&'static str>,
    /// The product's decision.
    pub product_admission: Admission,
    /// The rules, oldest first.
    pub regimes: &'static [Regime],
    /// Where they were read.
    pub sources: &'static [Source],
    /// What readers get wrong.
    pub traps: &'static [&'static str],
}

impl Profile {
    /// Whether the most work selects the chain. Such a network has no protocol finality.
    #[must_use]
    pub fn by_work(&self) -> bool {
        self.regimes[0].rule == Rule::WorkDepth
    }
    /// The regime in force. When it is not clear on which side of a change a
    /// block lies, that is an error and not a guess.
    ///
    /// # Errors
    /// When the epoch, slot or time that decides is absent.
    pub fn regime_at(&self, position: Option<i64>, epoch: Option<i64>, time: Option<&str>) -> Result<&'static Regime> {
        let mut current = &self.regimes[0];
        for r in &self.regimes[1..] {
            let begun = match r.from {
                Change::Start => true,
                Change::Epoch { epoch: change, after_slot } => {
                    let epoch = epoch.ok_or(Error::usage("regime_needs_epoch"))?;
                    // The change falls inside this epoch, so only the slot can tell.
                    epoch > change || (epoch == change && position.ok_or(Error::usage("regime_needs_slot"))? > after_slot)
                }
                Change::Time(from) => instant(time.ok_or(Error::usage("regime_needs_time"))?)? >= instant(from)?,
            };
            if begun {
                current = r;
            }
        }
        Ok(current)
    }
}

/// The profile of a network, or a refusal. There is no default network.
///
/// # Errors
/// When nobody verified its semantics.
pub fn network(id: &str) -> Result<&'static Profile> {
    NETWORKS.iter().find(|n| n.id == id).ok_or_else(|| Error::refused("unsupported_network").with(id))
}

/// The networks whose recorded history can be replayed.
pub const NETWORKS: [Profile; 9] = [
    Profile {
        id: "eip155:1",
        name: "Ethereum",
        family: "evm-l1",
        position: Position::Height,
        event_identity: &["block_hash", "tx_index", "log_index"],
        anchor: None,
        product_admission: Admission { decision: "candidate-only", effective_source: "fixture", reason: "candidate_not_admitted" },
        regimes: &[Regime { id: "casper-ffg", rule: Rule::CheckpointTag, from: Change::Start }],
        sources: &[
            Source {
                repository: "https://github.com/ethereum/consensus-specs",
                commit: "f6c5571616b2e22b1975a7da6757a026f909c49b",
                path: "specs/phase0/beacon-chain.md",
                read_on: "2026-12-24",
            },
            Source {
                repository: "https://github.com/ethereum/execution-apis",
                commit: "074c220c6a19b89f5c75642c23a44e036c35a60c",
                path: "src/schemas/block.yaml",
                read_on: "2026-12-24",
            },
        ],
        traps: &[
            "`finalized` and `safe` can fail to resolve; the method then answers as for an unknown block. That is not height zero.",
            "Finality stalls when under two thirds of stake attests. The finalized height then stops while `latest` advances.",
        ],
    },
    Profile {
        id: "bip122:000000000019d6689c085ae165831e93",
        name: "Bitcoin",
        family: "bitcoin",
        position: Position::Height,
        event_identity: &["block_hash", "tx_index", "output_index"],
        anchor: None,
        product_admission: Admission { decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" },
        regimes: &[Regime { id: "nakamoto", rule: Rule::WorkDepth, from: Change::Start }],
        sources: &[
            Source {
                repository: "https://github.com/bitcoin-dot-org/developer.bitcoin.org",
                commit: "813ba3fb5eae85cfdfffe91d12f2df653ea8b725",
                path: "devguide/payment_processing.rst",
                read_on: "2026-12-24",
            },
            Source {
                repository: "https://github.com/bitcoin/bitcoin",
                commit: "f53ba7ee780a5d49b8bdaf0339c8a8c40fd2f55b",
                path: "src/rpc/blockchain.cpp",
                read_on: "2026-12-24",
            },
        ],
        traps: &[
            "There is no protocol finality. Six confirmations is payment policy, so depth is a caller parameter here and has no default.",
            "The best chain has the most cumulative work, which is not always the longest.",
            "`confirmations` is -1 for a block off the main chain.",
        ],
    },
    Profile {
        id: "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp",
        name: "Solana",
        family: "solana",
        position: Position::Slot,
        event_identity: &["block_hash", "tx_index", "instruction_index", "inner_index"],
        anchor: None,
        product_admission: Admission { decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" },
        regimes: &[
            Regime { id: "tower-bft", rule: Rule::RootedSlot, from: Change::Start },
            Regime { id: "alpenglow", rule: Rule::Certificate, from: Change::Epoch { epoch: 1_064, after_slot: 459_652_999 } },
        ],
        sources: &[
            Source {
                repository: "https://github.com/solana-foundation/solana-com",
                commit: "094f07d172c5c34c539ef6e0f6c1455877bf6512",
                path: "apps/docs/content/docs/en/defi/finality.mdx",
                read_on: "2026-12-24",
            },
            Source {
                repository: "https://github.com/solana-foundation/solana-improvement-documents",
                commit: "eeeeb966deb9169b19a81cb03368b981b8d1cb31",
                path: "proposals/0326-alpenglow.md",
                read_on: "2026-12-24",
            },
        ],
        traps: &[
            "A slot can be skipped. A missing slot is proven skipped only by a later block whose parent slot jumps over it; otherwise it is a gap.",
            "Until epoch 1064 a block took about 32 slots to finalize. After it, a certificate finalizes a block regardless of later blocks.",
            "`confirmed` now means the same as `finalized`. Older records labelled `confirmed` do not.",
        ],
    },
    Profile {
        id: "eip155:42161",
        name: "Arbitrum One",
        family: "arbitrum-nitro",
        position: Position::Height,
        event_identity: &["block_hash", "tx_index", "log_index"],
        anchor: Some("eip155:1"),
        product_admission: Admission { decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" },
        regimes: &[Regime { id: "parent-chain-derived", rule: Rule::ParentDerived, from: Change::Start }],
        sources: &[Source {
            repository: "https://github.com/OffchainLabs/arbitrum-docs",
            commit: "1036aad14f200a2c7e29a6e9dd8223ee1893994c",
            path: "content/docs/how-arbitrum-works/reference/finality-and-reorgs.mdx",
            read_on: "2026-12-24",
        }],
        traps: &[
            "`block.number` inside a contract is an approximate parent-chain number, not the Arbitrum height.",
            "Assertion cadence neither causes nor bounds a reorg.",
            "Fast Feed messages carry no block hash and must not be indexed.",
            "Withdrawal completion on Ethereum is a separate, later event.",
        ],
    },
    Profile {
        id: "eip155:10",
        name: "OP Mainnet",
        family: "op-stack",
        position: Position::Height,
        event_identity: &["block_hash", "tx_index", "log_index"],
        anchor: Some("eip155:1"),
        product_admission: Admission { decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" },
        regimes: &[Regime { id: "l1-derived", rule: Rule::ParentDerived, from: Change::Start }],
        sources: &[
            Source {
                repository: "https://github.com/ethereum-optimism/specs",
                commit: "a372bef1a8be0bfd3a4c7c73ae956a2288696f07",
                path: "specs/protocol/derivation.md",
                read_on: "2026-12-24",
            },
            Source {
                repository: "https://github.com/ethereum-optimism/specs",
                commit: "a372bef1a8be0bfd3a4c7c73ae956a2288696f07",
                path: "specs/glossary.md",
                read_on: "2026-12-24",
            },
        ],
        traps: &[
            "An unsafe head is a sequencer promise and can be replaced.",
            "A withdrawal called finalized after the dispute window is unrelated to L2 block finality.",
        ],
    },
    Profile {
        id: "eip155:8453",
        name: "Base",
        family: "op-stack",
        position: Position::Height,
        event_identity: &["block_hash", "tx_index", "log_index"],
        anchor: Some("eip155:1"),
        product_admission: Admission { decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" },
        regimes: &[Regime { id: "l1-derived", rule: Rule::ParentDerived, from: Change::Start }],
        sources: &[
            Source { repository: "https://github.com/base/node", commit: "36cedd9185512d8664721ab3fd89381ddd0fcd97", path: "README.md", read_on: "2026-12-24" },
            Source {
                repository: "https://github.com/ethereum-optimism/specs",
                commit: "a372bef1a8be0bfd3a4c7c73ae956a2288696f07",
                path: "specs/protocol/derivation.md",
                read_on: "2026-12-24",
            },
        ],
        traps: &[
            "Finality is taken from the OP Stack specification that Base names as its basis. Base-specific divergence was not independently verified.",
            "Client releases moved to the base/base repository.",
        ],
    },
    Profile {
        id: "eip155:137",
        name: "Polygon PoS",
        family: "polygon-pos",
        position: Position::Height,
        event_identity: &["block_hash", "tx_index", "log_index"],
        anchor: None,
        product_admission: Admission { decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" },
        regimes: &[Regime { id: "milestones", rule: Rule::Milestone, from: Change::Start }],
        sources: &[
            Source {
                repository: "https://github.com/0xPolygon/Polygon-Improvement-Proposals",
                commit: "82764b3d4ed4e9a71e226f93b88a6f3aad9f7e22",
                path: "PIPs/PIP-11.md",
                read_on: "2026-12-24",
            },
            Source {
                repository: "https://github.com/maticnetwork/bor",
                commit: "e4c1268d92af702c1c4ac937bb38c21f4a1ae11b",
                path: "eth/api.go",
                read_on: "2026-12-24",
            },
            Source {
                repository: "https://github.com/0xPolygon/heimdall-v2",
                commit: "85d41462ae1c5f71743c051d2457e161f3830c9b",
                path: "x/milestone/README.md",
                read_on: "2026-12-24",
            },
        ],
        traps: &[
            "Bor's `finalized` is the latest milestone, else the latest checkpoint, and only when the stored hash matches the local block. Otherwise it returns an error.",
            "Before milestones, finality was probabilistic until a checkpoint. The activation height was not verified, so older history is unsupported.",
        ],
    },
    Profile {
        id: "eip155:43114",
        name: "Avalanche C-Chain",
        family: "avalanche",
        position: Position::Height,
        event_identity: &["block_hash", "tx_index", "log_index"],
        anchor: None,
        product_admission: Admission { decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" },
        regimes: &[
            Regime { id: "snowman-synchronous", rule: Rule::Acceptance, from: Change::Start },
            Regime { id: "helicon-continuous-execution", rule: Rule::Acceptance, from: Change::Time("2026-09-22T15:00:00Z") },
        ],
        sources: &[
            Source {
                repository: "https://github.com/ava-labs/builders-hub",
                commit: "a7ad87045089d11ce45a0cc73696b9a778c36e43",
                path: "content/docs/nodes/architecture/execution/index.mdx",
                read_on: "2026-12-24",
            },
            Source {
                repository: "https://github.com/ava-labs/avalanchego",
                commit: "088d735d20a9f6b5362cfe0b2740275f8e9cc53d",
                path: "RELEASES.md",
                read_on: "2026-12-24",
            },
        ],
        traps: &[
            "Since Helicon a block is final when consensus accepts it, but its receipts exist only after execution.",
            "Since Helicon the `safe` and `finalized` RPC tags return the last block whose state root is committed. They lag acceptance and are not a finality signal.",
            "The state root of block N appears in a later header, at least five seconds later.",
        ],
    },
    Profile {
        id: "eip155:56",
        name: "BNB Smart Chain",
        family: "bsc",
        position: Position::Height,
        event_identity: &["block_hash", "tx_index", "log_index"],
        anchor: None,
        product_admission: Admission { decision: "blocked", effective_source: "none", reason: "no_cloudflare_native_source" },
        regimes: &[Regime { id: "fast-finality", rule: Rule::JustifiedPair, from: Change::Start }],
        sources: &[
            Source {
                repository: "https://github.com/bnb-chain/BEPs",
                commit: "be0d859d041aa05cbb94d803bd1f0fcfa753598f",
                path: "BEPs/BEP126.md",
                read_on: "2026-12-24",
            },
            Source {
                repository: "https://github.com/bnb-chain/BEPs",
                commit: "be0d859d041aa05cbb94d803bd1f0fcfa753598f",
                path: "BEPs/BEP-590.md",
                read_on: "2026-12-24",
            },
        ],
        traps: &[
            "If two thirds of validators do not vote, blocks continue without fast finality. A depth rule is then probabilistic and is labelled so.",
            "Published block-time figures disagree between pages of the same documentation, so no time-to-finality is asserted.",
            "Since BEP-590 an attestation can cover an ancestor up to three blocks back, so a header without a parent attestation does not prove the parent unjustified.",
        ],
    },
];
