//! A replay as a read-only chain source: network, head, block and logs.
//!
//! It answers only from canonical blocks with complete records. A gap, an
//! orphan, a halt or a missing time is an error, never a shorter list or an
//! older block. Balances are not offered: the replay adds up changes and does
//! not know where they started.
use crate::message::Delta;
use crate::profiles::Position;
use crate::replay::{Block, Missing, Replay, Status};
use crate::{Error, Result};
use dsi_replay::evidence::instant;

/// Which head is asked for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tag {
    /// The last canonical block.
    Latest,
    /// The last final block.
    Finalized,
}
/// A block header with its time.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Dated {
    /// Its position.
    pub number: i64,
    /// Its hash.
    pub hash: String,
    /// Hash of its parent.
    pub parent_hash: String,
    /// Its time, in whole seconds since 1970.
    pub timestamp: i64,
}
/// One log entry with its block.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Log {
    /// Position of the block.
    pub block_number: i64,
    /// Hash of the block.
    pub block_hash: String,
    /// Place in the block.
    pub log_index: i64,
    /// The account.
    pub account: String,
    /// The change.
    pub delta: Delta,
}

/// The source. Its errors are `unavailable`, `unsupported`, `bad_range` and `range_too_large`, with the reason as detail.
#[derive(Clone, Copy, Debug)]
pub struct ChainSource<'a> {
    replay: &'a Replay,
    genesis: &'a str,
    max_range: i64,
}
fn no<T>(why: impl Into<String>) -> Result<T> {
    Err(Error::refused("unavailable").with(why))
}

impl<'a> ChainSource<'a> {
    /// `genesis` tells the chain apart from its ID. A log query covers at most `max_range` positions.
    #[must_use]
    pub const fn new(replay: &'a Replay, genesis: &'a str, max_range: u32) -> Self {
        Self { replay, genesis, max_range: max_range as i64 }
    }
    fn live(&self) -> Result<Status> {
        match self.replay.status() {
            Status::Halted(h) => no(format!("halted:{}", h.reason())),
            s => Ok(s),
        }
    }
    fn canonical(&self, hash: Option<&str>) -> Result<Block> {
        let Some(b) = hash.and_then(|h| self.replay.block(h)) else { return no("block_not_held") };
        if self.replay.canonical_at(b.position) != Some(&b.hash) {
            return no(if self.replay.supports(&b.hash) == Err("orphaned") { "orphaned" } else { "not_canonical" });
        }
        Ok(b)
    }

    /// The network and its first block.
    ///
    /// # Errors
    /// After a halt.
    pub fn identify_network(&self) -> Result<(&'static str, &'a str)> {
        self.live()?;
        Ok((self.replay.profile().id, self.genesis))
    }
    /// Position and hash of the head.
    ///
    /// # Errors
    /// When it is not resolved, or the network has no protocol finality.
    pub fn head(&self, tag: Tag) -> Result<(i64, String)> {
        let state = self.live()?;
        let (position, hash) = match tag {
            Tag::Finalized if self.replay.profile().by_work() => return Err(Error::refused("unsupported").with("no_protocol_finality")),
            Tag::Finalized => self.replay.finalized(),
            Tag::Latest if matches!(state, Status::Gap { missing: Missing::Header(_), .. }) => return no("head_unresolved"),
            Tag::Latest => self.replay.head(),
        };
        Ok((position, hash.into()))
    }
    /// A block by position, by hash or by both.
    ///
    /// # Errors
    /// When it is not canonical, or its parent or time is not held.
    pub fn block(&self, position: Option<i64>, hash: Option<&str>) -> Result<Dated> {
        self.live()?;
        let b = self.canonical(hash.or_else(|| self.replay.canonical_at(position?)))?;
        if position.is_some_and(|p| p != b.position) {
            return no("block_and_hash_disagree");
        }
        let (Some((_, parent_hash)), Some(time)) = (b.parent, b.effective_at) else { return no("parent_or_time_not_held") };
        Ok(Dated { number: b.position, hash: b.hash, parent_hash, timestamp: instant(&time)?.div_euclid(1000) })
    }
    /// The logs from `from` to `to`, and the last block. Every canonical block
    /// of the range must be held with its complete logs. For a slot network a
    /// skipped slot must be proven by the block after it.
    ///
    /// # Errors
    /// When anything in the range is not held.
    pub fn logs(&self, from: i64, to: i64) -> Result<(Vec<Log>, (i64, String))> {
        self.live()?;
        let size = to.checked_sub(from).filter(|s| *s >= 0).ok_or(Error::usage("bad_range"))?;
        if size >= self.max_range {
            return Err(Error::refused("range_too_large").with(self.max_range.to_string()));
        }
        let slots = self.replay.profile().position == Position::Slot;
        let Some(end) = self.replay.canonical_at(to).map(String::from) else {
            return no(if slots { "range_end_is_not_a_block" } else { "block_not_held" });
        };
        let (mut blocks, mut hash) = (vec![], end.clone());
        loop {
            let b = self.canonical(Some(&hash))?;
            if let Err(why) = self.replay.supports(&hash) {
                return no(why);
            }
            let Some((below, parent)) = b.parent.clone() else { return no("before_the_start") };
            blocks.push(b);
            if below < from {
                break;
            }
            hash = parent;
        }
        let logs = blocks.into_iter().rev().flat_map(|b| {
            let items = b.logs.map(|l| l.0).unwrap_or_default();
            items.into_iter().map(move |x| Log {
                block_number: b.position,
                block_hash: b.hash.clone(),
                log_index: x.ordinal,
                account: x.account,
                delta: x.delta,
            })
        });
        Ok((logs.collect(), (to, end)))
    }
}
