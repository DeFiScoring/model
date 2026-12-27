//! The messages of a tape, as a provider might deliver them. Decoding checks
//! every field. An unknown one is refused, because a value that is dropped in
//! silence looks like one that was checked.
use crate::profiles::{Position, Profile};
use crate::{Error, Result, whole, word};
use dsi_replay::evidence::instant;
use num_bigint::BigInt;
use serde_json::Value;
use std::fmt;

/// The greatest work of one block that is accepted. The sum over 2^32 blocks then fits in 128 bits.
pub const MAX_WORK: u128 = 1 << 95;

/// When a source gave a message, and which version of that source.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Seen {
    /// When.
    pub observed_at: Option<String>,
    /// Which version.
    pub source_generation: Option<String>,
}

/// An exact change of a balance.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Delta {
    /// It fits in 64 bits.
    Small(i64),
    /// It does not.
    Large(Box<BigInt>),
}
impl Delta {
    /// Reads the one spelling of a whole number: no plus sign, no leading zero, no negative zero.
    #[must_use]
    pub fn parse(s: &str) -> Option<Self> {
        let digits = s.strip_prefix('-').unwrap_or(s);
        if s != "0" && (digits.is_empty() || digits.starts_with('0') || !digits.bytes().all(|b| b.is_ascii_digit())) {
            return None;
        }
        s.parse().map(Self::Small).ok().or_else(|| s.parse().ok().map(|b| Self::Large(Box::new(b))))
    }
}
impl fmt::Display for Delta {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Small(i) => i.fmt(f),
            Self::Large(b) => b.fmt(f),
        }
    }
}

/// One entry of a log set.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Item {
    /// Its place in the set, from 0.
    pub ordinal: i64,
    /// The account.
    pub account: String,
    /// The change.
    pub delta: Delta,
}

/// A block header.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Header {
    /// Height or slot.
    pub position: i64,
    /// Its hash.
    pub hash: String,
    /// Hash of the parent.
    pub parent: String,
    /// Position of the parent. A slot network has to state it.
    pub parent_position: Option<i64>,
    /// Proof of work.
    pub work: Option<u128>,
    /// Time of the block.
    pub effective_at: Option<String>,
    /// When it was seen.
    pub seen: Seen,
}

/// The content of a message.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Op {
    /// A header.
    Header(Header),
    /// The log set of a block.
    Logs {
        /// The block.
        block_hash: String,
        /// How many entries the source says there are.
        total: i64,
        /// The entries.
        items: Vec<Item>,
        /// When it was seen.
        seen: Seen,
    },
    /// The best block, as the source says.
    Head {
        /// Its hash.
        hash: String,
        /// Orders the heads. Without it, the last to arrive wins.
        seq: Option<i64>,
    },
    /// A finality mark.
    Finalized {
        /// Position of the block.
        position: i64,
        /// Its hash.
        hash: String,
    },
}

fn hash_of(m: &Value, key: &str) -> Result<String> {
    word(m.get(key)).map(String::from).ok_or(Error::refused("bad_hash"))
}

impl Op {
    /// Decodes the message of one network. The network itself is checked by the caller.
    ///
    /// # Errors
    /// With the reason, when anything is missing, malformed or unknown.
    pub fn from_json(m: &Value, profile: &Profile) -> Result<Self> {
        let op = m.get("op").and_then(Value::as_str).unwrap_or_default();
        let known: &[&str] = match op {
            "header" => &["position", "hash", "parent", "parent_position", "work", "effective_at", "observed_at", "source_generation"],
            "logs" => &["block_hash", "total", "items", "observed_at", "source_generation"],
            "head" => &["hash", "seq"],
            "finalized" => &["position", "hash"],
            _ => return Err(Error::refused("unknown_message").with(op)),
        };
        if let Some(k) = m.as_object().into_iter().flatten().map(|(k, _)| k).find(|k| !matches!(k.as_str(), "network" | "op") && !known.contains(&k.as_str())) {
            return Err(Error::refused("unknown_field").with(k.clone()));
        }
        let detail = m.get("hash").or_else(|| m.get("block_hash")).and_then(Value::as_str).unwrap_or_default();
        let bad = |code| Error::refused(code).with(detail);
        let time = |k: &str| match m.get(k) {
            None => Ok(None),
            Some(v) => v.as_str().filter(|s| instant(s).is_ok()).map(|s| Some(s.to_string())).ok_or_else(|| bad("bad_time")),
        };
        let (effective_at, observed_at) = (time("effective_at")?, time("observed_at")?);
        let source_generation = match m.get("source_generation") {
            None => None,
            v => Some(word(v).ok_or_else(|| bad("bad_source_generation"))?.to_string()),
        };
        let seen = Seen { observed_at, source_generation };
        if profile.by_work() && matches!(op, "head" | "finalized") {
            return Err(Error::refused(if op == "head" { "head_is_selected_by_work" } else { "no_protocol_finality" }));
        }
        let position = || m.get("position").and_then(whole).ok_or_else(|| bad("bad_position"));
        Ok(match op {
            "header" => {
                let position = position()?;
                let slot = profile.position == Position::Slot;
                let parent_position = match m.get("parent_position") {
                    None => None,
                    Some(v) => Some(whole(v).ok_or_else(|| bad(if slot { "slot_parent_required" } else { "height_not_contiguous" }))?),
                };
                let work = m.get("work").map(|w| w.as_str().map_or_else(|| whole(w).map(|i| i.to_string()), |s| Some(s.to_string())));
                let work = match work {
                    None => None,
                    Some(t) => {
                        let t = t.filter(|t| !t.starts_with('0') && t.bytes().all(|b| b.is_ascii_digit())).and_then(|t| t.parse().ok());
                        Some(t.filter(|w| *w <= MAX_WORK).ok_or_else(|| bad("work_required"))?)
                    }
                };
                Self::Header(Header { position, hash: hash_of(m, "hash")?, parent: hash_of(m, "parent")?, parent_position, work, effective_at, seen })
            }
            "logs" => {
                let item = |x: &Value| {
                    let o = x.as_object().filter(|o| o.len() == 3)?;
                    let delta = o.get("delta").and_then(Value::as_str).and_then(Delta::parse)?;
                    Some(Item { ordinal: whole(o.get("ordinal")?)?, account: o.get("account")?.as_str()?.into(), delta })
                };
                let items = m.get("items").and_then(Value::as_array).and_then(|a| a.iter().map(item).collect()).ok_or_else(|| bad("bad_logs"))?;
                Self::Logs { block_hash: hash_of(m, "block_hash")?, total: m.get("total").and_then(whole).ok_or_else(|| bad("bad_logs"))?, items, seen }
            }
            "head" => {
                let seq = match m.get("seq") {
                    None => None,
                    Some(v) => Some(whole(v).filter(|s| *s >= 0).ok_or_else(|| bad("bad_head_seq"))?),
                };
                Self::Head { hash: hash_of(m, "hash")?, seq }
            }
            _ => Self::Finalized { position: position()?, hash: hash_of(m, "hash")? },
        })
    }
}
