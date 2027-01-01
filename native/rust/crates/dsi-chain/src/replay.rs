//! Canonical history replay from an offline tape.
//!
//! The tape is a list of messages as a provider might deliver them: headers,
//! log sets, head changes and finality marks, in any order, with repeats. The
//! engine keeps every header it has seen, follows an explicit head (or most
//! work), rewinds to a common ancestor and keeps orphans as history.
//!
//! A projection is served only when it rests on a contiguous hash-linked chain
//! from the trusted start, and every block has a complete log set. Logs alone
//! never prove canonical history. A conflict with finalized history halts the
//! projection. There is no automatic way out of a halt.
use crate::finality::View;
use crate::message::{Delta, Header, Item, MAX_WORK, Op, Seen};
use crate::profiles::{Position, Profile, network};
use crate::{Error, Result};
use dsi_replay::canonical::{canonical, compare, digest, is_safe, sha256, write_str};
use dsi_replay::evidence::instant;
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::borrow::Cow;
use std::collections::{BTreeMap, HashMap};
use std::fmt::Write;
use std::sync::Arc;

const CHECKPOINT: &str = "dsi-replay-checkpoint/1";

/// The trusted block that a replay begins with. Its state is known from elsewhere.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Start {
    /// Its position.
    pub position: i64,
    /// Its hash.
    pub hash: String,
    /// Work up to it, where work selects the chain.
    pub total_work: Option<u128>,
}

/// Bounds of a replay.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// More blocks than this are never rewound. The replay halts.
    pub max_rewind: usize,
    /// How many records it holds: hashes, log entries, finality marks and
    /// incidents. Beyond it a new record is refused with `capacity_reached`.
    pub max_records: usize,
}

/// Why a replay stopped for good.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "reason", rename_all = "snake_case")]
pub enum Halt {
    /// The announced head would replace a final block.
    FinalizedConflict {
        /// Where the branches part.
        ancestor: i64,
        /// The final position.
        finalized: i64,
        /// The first block that would be lost.
        orphan_would_be: String,
    },
    /// The fork is deeper than allowed.
    RewindTooDeep {
        /// Its depth.
        depth: usize,
        /// The limit.
        max_rewind: usize,
        /// Where the branches part.
        ancestor: i64,
    },
    /// The head does not descend from the trusted start.
    UnknownAncestor {
        /// The lowest block that is held.
        position: i64,
    },
    /// Two final blocks for one position.
    FinalizedDisagreement {
        /// The position.
        position: i64,
        /// Our block there, if any.
        held: Option<String>,
        /// The other one.
        claimed: String,
    },
    /// Two log sets for one block.
    LogSetDisagreement {
        /// The block.
        block: String,
    },
    /// A canonical change needs an incident record that cannot fit.
    CapacityReached,
}
impl Halt {
    /// Its name in records.
    #[must_use]
    pub const fn reason(&self) -> &'static str {
        match self {
            Self::FinalizedConflict { .. } => "finalized_conflict",
            Self::RewindTooDeep { .. } => "rewind_too_deep",
            Self::UnknownAncestor { .. } => "unknown_ancestor",
            Self::FinalizedDisagreement { .. } => "finalized_disagreement",
            Self::LogSetDisagreement { .. } => "log_set_disagreement",
            Self::CapacityReached => "capacity_reached",
        }
    }
}

/// Something that happened to the canonical chain, or to a message.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Incident {
    /// One branch replaced another.
    Reorg {
        /// Where they part.
        ancestor: i64,
        /// The blocks that left, lowest first.
        orphaned: Vec<String>,
        /// The blocks that came, lowest first.
        replaced_by: Vec<String>,
    },
    /// The head moved back on its own chain. The blocks are not orphans.
    HeadMovedBack {
        /// The new head.
        to: i64,
        /// The blocks that left.
        removed: Vec<String>,
    },
    /// A log set was not whole, so it was not used.
    IncompleteLogs {
        /// The block.
        block: String,
        /// Entries that came.
        got: usize,
        /// Entries that the source declared.
        declared: i64,
    },
}

/// Counters.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Stats {
    /// Messages that repeat a known one.
    pub duplicates: u64,
    /// Heads that were old news.
    pub ignored_heads: u64,
    /// Forks.
    pub rewinds: u64,
    /// The deepest fork.
    pub max_rewind_seen: usize,
}

/// What is not there.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Missing {
    /// A header, by hash.
    Header(String),
    /// The log set of a block.
    Logs(String),
}

/// State of a replay.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Status {
    /// Nothing is missing.
    Ok {
        /// The last position that is served.
        served_to: i64,
    },
    /// Something is missing.
    Gap {
        /// What.
        missing: Missing,
        /// How far the answer goes.
        served_to: i64,
    },
    /// It stopped for good.
    Halted(Halt),
}
impl Status {
    /// The record in the shape of the old replay.
    #[must_use]
    pub fn to_value(&self) -> Value {
        match self {
            Self::Ok { served_to } => json!({"state": "ok", "served_to": served_to}),
            Self::Gap { missing: Missing::Header(h), served_to } => json!({"state": "gap", "missing_header": h, "served_to": served_to}),
            Self::Gap { missing: Missing::Logs(h), served_to } => json!({"state": "gap", "missing_logs": h, "served_to": served_to}),
            Self::Halted(h) => {
                let mut v = json!(h);
                v["state"] = "halted".into();
                v
            }
        }
    }
}

/// Up to which block a projection counts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Through {
    /// The head.
    Head,
    /// The final block.
    Finalized,
}

/// Balances at one block.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Projection {
    /// Whether everything up to the requested end is in it.
    pub complete: bool,
    /// The last block in it.
    pub tip: (i64, String),
    /// Account and balance, by account.
    pub balances: Vec<(String, BigInt)>,
    /// Digest over the balances and every block behind them.
    pub digest: String,
    /// State of the replay.
    pub status: Status,
    /// The requested end.
    pub through: Through,
}
impl Projection {
    /// The balance of an account, if anything ever changed it.
    #[must_use]
    pub fn balance(&self, account: &str) -> Option<&BigInt> {
        self.balances.iter().find(|(a, _)| a == account).map(|(_, b)| b)
    }
}

/// How sure an event is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Finality {
    /// Its block is final.
    Finalized,
    /// Its block can still be replaced.
    Observed,
}
/// Whether an event in a block may support a current claim, or why not.
pub type Support = std::result::Result<Finality, &'static str>;

/// What is held about a block, on any branch.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Block {
    /// Its position.
    pub position: i64,
    /// Its hash.
    pub hash: String,
    /// Its parent. The trusted start has none.
    pub parent: Option<(i64, String)>,
    /// Its time, if a source gave it.
    pub effective_at: Option<String>,
    /// When the header was first given.
    pub header: Seen,
    /// The entries, and when they were first given.
    pub logs: Option<(Vec<Item>, Seen)>,
}

/// A summary for people.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Snapshot {
    /// The final block.
    pub finalized: (i64, String),
    /// Hashes of the orphans, sorted.
    pub orphans: Vec<String>,
    /// What happened.
    pub incidents: Vec<Incident>,
    /// Counters.
    pub stats: Stats,
    /// Hash of the head.
    pub tip: String,
}

/// A saved state. The digest has to be recorded apart from the text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Checkpoint {
    /// The state as canonical JSON, with its own digest inside.
    pub text: String,
    /// Digest of the state.
    pub digest: String,
}

/// Why the wanted head can contradict finality without that being a conflict.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Stale {
    /// It was announced before the latest mark.
    Marked,
    /// It is a repeat of an older announcement.
    Repeat,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct Extra {
    effective_at: Option<String>,
    seen: Seen,
}
#[derive(Clone, Debug)]
struct Held {
    position: i64,
    parent: Option<(i64, u32)>,
    work: Option<u128>,
    total_work: Option<u128>,
    learned: u32,
    extra: Option<Box<Extra>>,
}
#[derive(Clone, Debug)]
struct Entry {
    account: u32,
    delta: Delta,
}
#[derive(Clone, Debug)]
struct LogSet {
    items: Box<[Entry]>,
    seen: Option<Box<Seen>>,
}
/// Everything about one hash. A hash can be known before its header is.
#[derive(Clone, Debug, Default)]
struct Slot {
    header: Option<Held>,
    logs: Option<LogSet>,
    head: Option<Option<i64>>,
    claimed: Option<i64>,
    orphaned: Option<u64>,
    children: Vec<u32>,
}
/// Short numbers for repeated texts.
#[derive(Clone, Debug, Default)]
struct Names {
    ids: HashMap<Arc<str>, u32>,
    names: Vec<Arc<str>>,
}
impl Names {
    fn id(&mut self, name: &str) -> u32 {
        if let Some(i) = self.ids.get(name) {
            return *i;
        }
        let (i, name): (_, Arc<str>) = (u32::try_from(self.names.len()).unwrap_or(u32::MAX), name.into());
        self.names.push(name.clone());
        self.ids.insert(name, i);
        i
    }
    fn get(&self, name: &str) -> Option<u32> {
        self.ids.get(name).copied()
    }
    fn text(&self, id: u32) -> &str {
        &self.names[id as usize]
    }
}

/// A walk from a hash towards the chain. It is kept while the chain does not
/// change, so a gap that fills slowly is not walked from the top each time.
#[derive(Clone, Debug)]
struct Walk {
    target: u32,
    path: Vec<u32>,
    next: u32,
}

/// One network's replay.
#[derive(Clone, Debug)]
pub struct Replay {
    profile: &'static Profile,
    start: Start,
    limits: Limits,
    hashes: Names,
    accounts: Names,
    slots: Vec<Slot>,
    headers: Vec<u32>,
    logs: Vec<u32>,
    heads: Vec<u32>,
    claimed: Vec<u32>,
    orphans: BTreeMap<u64, u32>,
    orphan_count: u64,
    by_seq: HashMap<i64, u32>,
    chain: Vec<u32>,
    /// How many blocks of the chain, from the start, have their logs.
    filled: usize,
    finalized: (i64, u32),
    wanted: u32,
    halted: Option<Halt>,
    last_seq: i64,
    stale: Option<Stale>,
    pending: Vec<(i64, String)>,
    incidents: Vec<Incident>,
    stats: Stats,
    walks: Vec<Walk>,
    records: usize,
}

impl Replay {
    /// A replay that knows only its trusted start.
    ///
    /// # Errors
    /// On an unsupported network, or a start that is malformed.
    pub fn new(network_id: &str, start: Start, limits: Limits) -> Result<Self> {
        let profile = network(network_id)?;
        if start.hash.is_empty() || !is_safe(start.position) || start.total_work.is_some_and(|w| w >> 126 != 0) {
            return Err(Error::usage("bad_start"));
        }
        if limits.max_records == 0 {
            return Err(Error::refused("capacity_reached"));
        }
        let max_records = limits.max_records.min(1 << 31); // so every number of a record fits u32
        let mut r = Self {
            profile,
            limits: Limits { max_records, ..limits },
            hashes: Names::default(),
            accounts: Names::default(),
            slots: vec![],
            headers: vec![],
            logs: vec![],
            heads: vec![],
            claimed: vec![],
            orphans: BTreeMap::new(),
            orphan_count: 0,
            by_seq: HashMap::new(),
            chain: vec![],
            filled: 1,
            finalized: (start.position, 0),
            wanted: 0,
            halted: None,
            last_seq: -1,
            stale: None,
            pending: vec![],
            incidents: vec![],
            stats: Stats::default(),
            walks: vec![],
            records: 0,
            start,
        };
        let id = r.intern(&r.start.hash.clone());
        r.hold(id, Held { position: r.start.position, parent: None, work: None, total_work: Some(r.start.total_work.unwrap_or(0)), learned: 0, extra: None });
        r.slots[id as usize].logs = Some(LogSet { items: Box::new([]), seen: None });
        r.logs.push(id);
        r.chain.push(id);
        Ok(r)
    }

    fn intern(&mut self, hash: &str) -> u32 {
        let id = self.hashes.id(hash);
        if id as usize == self.slots.len() {
            self.slots.push(Slot::default());
            self.records += 1;
        }
        id
    }
    fn hold(&mut self, id: u32, mut h: Held) {
        h.learned = u32::try_from(self.headers.len()).unwrap_or(u32::MAX);
        self.slots[id as usize].header = Some(h);
        self.headers.push(id);
    }
    fn header(&self, id: u32) -> Option<&Held> {
        self.slots[id as usize].header.as_ref()
    }
    /// Position of a block whose header is held.
    fn position(&self, id: u32) -> i64 {
        self.header(id).map_or(i64::MIN, |h| h.position)
    }
    fn name(&self, id: u32) -> String {
        self.hashes.text(id).to_string()
    }
    fn names(&self, ids: &[u32]) -> Vec<String> {
        ids.iter().map(|i| self.name(*i)).collect()
    }
    fn tip(&self) -> u32 {
        self.chain[self.chain.len() - 1]
    }
    /// Index of the canonical block at a position.
    fn index_of(&self, position: i64) -> Option<usize> {
        if self.profile.position == Position::Height {
            let i = usize::try_from(position.checked_sub(self.start.position)?).ok()?;
            return (i < self.chain.len()).then_some(i);
        }
        self.chain.binary_search_by_key(&position, |id| self.position(*id)).ok()
    }
    fn at(&self, position: i64) -> Option<u32> {
        self.index_of(position).map(|i| self.chain[i])
    }
    fn on_chain(&self, id: u32) -> bool {
        self.header(id).is_some_and(|h| self.at(h.position) == Some(id))
    }

    /// The hash one step further from `id` towards the chain, or `None` at the chain or at a gap.
    fn below(&self, id: u32) -> Option<u32> {
        self.header(id).and_then(|h| h.parent).filter(|_| !self.on_chain(id)).map(|p| p.1)
    }
    fn set_chain(&mut self, keep: usize, path: &[u32]) {
        self.chain.truncate(keep);
        self.filled = self.filled.min(keep);
        self.chain.extend(path.iter().rev());
        self.walks.clear();
    }

    /// Moves the canonical path to the wanted head, if that is fully linked.
    fn follow(&mut self) {
        loop {
            if self.wanted == self.tip() {
                return;
            }
            // Take the kept walk out instead of copying it.
            let kept = self.walks.iter().position(|w| w.target == self.wanted).map(|i| self.walks.swap_remove(i));
            let mut w = kept.unwrap_or(Walk { target: self.wanted, path: vec![], next: self.wanted });
            while let Some(parent) = self.below(w.next) {
                w.path.push(w.next);
                w.next = parent;
            }
            let Some(ancestor) = self.header(w.next).map(|h| h.position) else {
                if let Some((position, (parent, _))) = w.path.last().and_then(|l| self.header(*l)).and_then(|h| Some((h.position, h.parent?)))
                    && parent <= self.start.position
                {
                    return self.halt(Halt::UnknownAncestor { position });
                }
                // Otherwise it is a gap, and status() reports it. One head and one mark can wait at a time.
                self.walks.truncate(1);
                self.walks.push(w);
                return;
            };
            let keep = self.index_of(ancestor).map_or(self.chain.len(), |i| i + 1);
            let depth = self.chain.len() - keep;
            if depth > 0 && ancestor < self.finalized.0 {
                if let Some(stale) = self.stale.take() {
                    // Finality outranks an older head: fall back to the final block, or stay for a repeat.
                    self.wanted = if stale == Stale::Repeat { self.tip() } else { self.finalized.1 };
                    self.stats.ignored_heads += 1;
                    continue;
                }
                let orphan_would_be = self.name(self.chain[keep]);
                return self.halt(Halt::FinalizedConflict { ancestor, finalized: self.finalized.0, orphan_would_be });
            }
            if depth > self.limits.max_rewind {
                return self.halt(Halt::RewindTooDeep { depth, max_rewind: self.limits.max_rewind, ancestor });
            }
            if depth > 0 && self.room(1).is_err() {
                return self.halt(Halt::CapacityReached);
            }
            let dropped = self.chain[keep..].to_vec();
            if depth > 0 {
                let gone = self.names(&dropped);
                if w.path.is_empty() {
                    // A rollback: nothing replaced these blocks, so they are not orphans.
                    self.note(Incident::HeadMovedBack { to: ancestor, removed: gone });
                    return self.set_chain(keep, &[]);
                }
                self.stats.rewinds += 1;
                self.stats.max_rewind_seen = self.stats.max_rewind_seen.max(depth);
                let replaced_by = w.path.iter().rev().map(|i| self.name(*i)).collect();
                self.note(Incident::Reorg { ancestor, orphaned: gone, replaced_by });
            }
            self.set_chain(keep, &w.path);
            for id in &w.path {
                if let Some(seq) = self.slots[*id as usize].orphaned.take() {
                    self.orphans.remove(&seq);
                }
            }
            for id in dropped {
                self.orphan(id);
            }
            return;
        }
    }
    fn orphan(&mut self, id: u32) {
        self.slots[id as usize].orphaned = Some(self.orphan_count);
        self.orphans.insert(self.orphan_count, id);
        self.orphan_count += 1;
    }
    fn note(&mut self, i: Incident) {
        self.records += 1;
        self.incidents.push(i);
    }
    fn halt(&mut self, h: Halt) {
        self.halted.get_or_insert(h);
    }

    /// Applies a message as it came. After a halt, nothing is read any more.
    ///
    /// # Errors
    /// With the reason, when the message is refused. Nothing of it is kept then.
    pub fn apply_json(&mut self, m: &Value) -> Result<()> {
        if self.halted.is_some() {
            return Ok(());
        }
        let from = m.get("network").and_then(Value::as_str).unwrap_or_default();
        if from != self.profile.id {
            return Err(Error::refused("wrong_chain").with(from));
        }
        self.apply(Op::from_json(m, self.profile)?)
    }

    pub(crate) fn apply_with_reserved(&mut self, m: &Value, reserved: usize) -> Result<()> {
        let cap = self.limits.max_records;
        self.limits.max_records = cap.saturating_sub(reserved);
        let result = self.apply_json(m);
        self.limits.max_records = cap;
        result
    }

    /// Applies a message of this replay's own network.
    ///
    /// # Errors
    /// As [`Replay::apply_json`].
    pub fn apply(&mut self, op: Op) -> Result<()> {
        if self.halted.is_some() {
            return Ok(());
        }
        match op {
            Op::Header(h) => self.apply_header(h)?,
            Op::Logs { block_hash, total, items, seen } => self.apply_logs(&block_hash, total, items, seen)?,
            Op::Head { hash, seq } => self.apply_head(&hash, seq)?,
            Op::Finalized { position, hash } => {
                if self.profile.by_work() {
                    return Err(Error::refused("no_protocol_finality"));
                }
                if self.room(1).is_err() && position <= self.finalized.0 {
                    let ours = self.at(position);
                    if ours.map_or(position >= self.start.position, |id| self.hashes.text(id) != hash) {
                        self.halt(Halt::FinalizedDisagreement { position, held: ours.map(|id| self.name(id)), claimed: hash });
                    }
                    return Ok(());
                }
                self.room(1)?;
                self.pending.push((position, hash));
                self.records += 1;
            }
        }
        self.settle_finality();
        while self.chain.get(self.filled).is_some_and(|id| self.slots[*id as usize].logs.is_some()) {
            self.filled += 1;
        }
        Ok(())
    }
    fn room(&self, additional: usize) -> Result<()> {
        if self.records.saturating_add(additional) <= self.limits.max_records { Ok(()) } else { Err(Error::refused("capacity_reached")) }
    }

    fn apply_header(&mut self, m: Header) -> Result<()> {
        let bad = |code| Err(Error::refused(code).with(m.hash.clone()));
        if !is_safe(m.position) {
            return bad("bad_position");
        }
        let (id, parent) = (self.hashes.get(&m.hash), self.hashes.get(&m.parent));
        if let Some(prev) = id.and_then(|i| self.slots[i as usize].header.as_mut()) {
            // Everything that a repeat states has to agree with what is held. The start has no parent and no work here.
            let differs = prev
                .parent
                .is_some_and(|(at, id)| Some(id) != parent || m.parent_position.is_some_and(|p| p != at) || m.work.is_some_and(|w| prev.work != Some(w)));
            if prev.position != m.position || differs {
                return bad("header_contradiction");
            }
            if let Some(t) = m.effective_at {
                let extra = prev.extra.get_or_insert_default();
                match &extra.effective_at {
                    Some(old) if instant(old)? != instant(&t)? => return Err(Error::refused("header_contradiction").with(m.hash)),
                    Some(_) => {}
                    None => extra.effective_at = Some(t),
                }
            }
            self.stats.duplicates += 1;
            return Ok(());
        }
        let before = m.position - 1;
        match self.profile.position {
            Position::Height if m.parent_position.is_some_and(|p| p != before) => return bad("height_not_contiguous"),
            Position::Slot if m.parent_position.is_none_or(|p| p >= m.position) => return bad("slot_parent_required"),
            _ => {}
        }
        let at = m.parent_position.unwrap_or(before);
        let claimed = |i: Option<u32>| i.and_then(|i| self.slots[i as usize].claimed);
        let held = parent.and_then(|p| self.header(p)).map(|h| h.position);
        if held.is_some_and(|p| p != at) || claimed(id).is_some_and(|p| p != m.position) || claimed(parent).is_some_and(|p| p != at) || m.hash == m.parent {
            return bad("parent_position_mismatch");
        }
        if m.work.is_some_and(|w| w == 0 || w > MAX_WORK) || (self.profile.by_work() && m.work.is_none()) {
            return bad("work_required");
        }
        self.room(usize::from(id.is_none()) + usize::from(parent.is_none()))?;
        let (id, parent) = (self.intern(&m.hash), self.intern(&m.parent));
        if self.slots[parent as usize].claimed.replace(at).is_none() {
            self.claimed.push(parent);
        }
        let extra = Extra { effective_at: m.effective_at, seen: m.seen };
        let extra = (extra != Extra::default()).then(|| Box::new(extra));
        self.hold(id, Held { position: m.position, parent: Some((at, parent)), work: m.work, total_work: None, learned: 0, extra });
        if self.profile.by_work() {
            self.slots[parent as usize].children.push(id);
            self.choose_by_work(id);
        } else {
            self.follow();
        }
        Ok(())
    }

    fn apply_logs(&mut self, block: &str, total: i64, mut items: Vec<Item>, seen: Seen) -> Result<()> {
        if block == self.start.hash {
            self.stats.duplicates += 1; // the start state already contains them
            return Ok(());
        }
        items.sort_by_key(|i| i.ordinal);
        let whole = i64::try_from(items.len()) == Ok(total) && (0..total).eq(items.iter().map(|i| i.ordinal));
        let id = self.hashes.get(block);
        let held = id.and_then(|i| self.slots[i as usize].logs.as_ref());
        if let (true, Some(prev)) = (whole, held) {
            let same =
                prev.items.len() == items.len() && prev.items.iter().zip(&items).all(|(a, b)| a.delta == b.delta && self.accounts.text(a.account) == b.account);
            if same {
                self.stats.duplicates += 1;
            } else {
                self.halt(Halt::LogSetDisagreement { block: block.into() });
            }
            return Ok(());
        }
        if !whole {
            self.room(1)?;
            self.note(Incident::IncompleteLogs { block: block.into(), got: items.len(), declared: total });
            return Ok(());
        }
        self.room(items.len().saturating_add(usize::from(id.is_none())))?;
        self.records += items.len();
        let items = items.into_iter().map(|i| Entry { account: self.accounts.id(&i.account), delta: i.delta }).collect();
        let id = self.intern(block);
        self.slots[id as usize].logs = Some(LogSet { items, seen: (seen != Seen::default()).then(|| Box::new(seen)) });
        self.logs.push(id);
        Ok(())
    }

    /// Heads need an order. `seq` states it, and an older one is ignored.
    /// Without `seq`, arrival is the order and the last head wins. A head below
    /// finality on our own chain is old news, or means the final block if its
    /// `seq` is the newest. So is a repeat, without `seq`, of a head that
    /// finality has since ruled out. A head that is first announced after the
    /// mark that contradicts it halts.
    fn apply_head(&mut self, hash: &str, seq: Option<i64>) -> Result<()> {
        if self.profile.by_work() {
            return Err(Error::refused("head_is_selected_by_work"));
        }
        let known = self.hashes.get(hash);
        if seq.and_then(|s| self.by_seq.get(&s)).is_some_and(|other| Some(*other) != known) {
            return Err(Error::refused("head_seq_conflict").with(hash));
        }
        self.room(1)?;
        let id = self.intern(hash);
        let settled = self.on_chain(id) && self.position(id) < self.finalized.0;
        let before = self.slots[id as usize].head;
        if seq.is_some_and(|s| s <= self.last_seq) || (settled && seq.is_none()) {
            self.stats.ignored_heads += 1;
        } else {
            self.wanted = if settled { self.finalized.1 } else { id };
            self.stale = (!settled && seq.is_none() && before.is_some()).then_some(Stale::Repeat);
            self.follow();
        }
        self.set_head(id, seq);
        self.last_seq = self.last_seq.max(seq.unwrap_or(-1));
        Ok(())
    }
    fn set_head(&mut self, id: u32, seq: Option<i64>) {
        match self.slots[id as usize].head.replace(seq) {
            None => self.heads.push(id),
            Some(Some(old)) => drop(self.by_seq.remove(&old)),
            Some(None) => {}
        }
        if let Some(s) = seq {
            self.by_seq.insert(s, id);
        }
    }

    /// A finality mark waits until its header is held and linked, so marks and
    /// headers can arrive in either order. Finality outranks the head: if the
    /// final block is on another branch, the canonical path moves to it.
    fn settle_finality(&mut self) {
        self.pending.sort_by_key(|p| p.0);
        while self.halted.is_none() && !self.pending.is_empty() {
            let (position, hash) = self.pending[0].clone();
            let id = self.hashes.get(&hash);
            if position <= self.finalized.0 {
                let ours = self.at(position);
                if ours.map_or(position >= self.start.position, |o| Some(o) != id) {
                    return self.halt(Halt::FinalizedDisagreement { position, held: ours.map(|o| self.name(o)), claimed: hash });
                }
                self.placed();
                continue;
            }
            let Some((id, held)) = id.and_then(|i| Some((i, self.header(i)?.position))) else { return };
            if held != position {
                return self.halt(Halt::FinalizedDisagreement { position, held: None, claimed: hash });
            }
            let (before, was_stale) = (self.wanted, self.stale);
            if !self.on_chain(id) {
                (self.wanted, self.stale) = (id, None);
                self.follow();
                if self.halted.is_some() {
                    return;
                }
                if !self.on_chain(id) {
                    (self.wanted, self.stale) = (before, was_stale);
                    return;
                }
            }
            self.finalized = (position, id);
            self.placed();
            // The announced head still counts if it builds on the final block.
            (self.wanted, self.stale) = (before, Some(Stale::Marked));
            self.follow();
        }
    }
    fn placed(&mut self) {
        self.pending.remove(0);
        self.records -= 1;
    }

    /// Only blocks that this header links to the start can change the choice.
    fn choose_by_work(&mut self, added: u32) {
        let mut linked = vec![];
        let mut next = vec![added];
        let mut i = 0;
        while let Some(&id) = next.get(i) {
            i += 1;
            let total = self.header(id).filter(|h| h.total_work.is_none()).and_then(|h| Some(self.header(h.parent?.1)?.total_work? + h.work?));
            if let (Some(total), Some(h)) = (total, self.slots[id as usize].header.as_mut()) {
                h.total_work = Some(total);
                linked.push(id);
                next.extend(&self.slots[id as usize].children);
            }
        }
        // The first one learned wins a tie, and the current tip beats an equal one.
        let rank = |id: u32| self.header(id).map_or((0, 0), |h| (h.total_work.unwrap_or(0), u32::MAX - h.learned));
        let tip = self.tip();
        if let Some(best) = linked.into_iter().max_by_key(|id| rank(*id)).filter(|b| rank(*b).0 > rank(tip).0) {
            self.wanted = best;
            self.follow();
        }
    }

    /// Whether an unplaced finality mark names another block at a position that is held.
    fn disputed(&self) -> bool {
        self.pending.iter().any(|(p, hash)| self.at(*p).is_some_and(|o| self.hashes.text(o) != hash))
    }

    /// The state, and what is missing.
    #[must_use]
    pub fn status(&self) -> Status {
        if let Some(h) = &self.halted {
            return Status::Halted(h.clone());
        }
        let (tip, final_position) = (self.position(self.tip()), self.finalized.0);
        let served_to = if self.disputed() { final_position } else { tip };
        if self.wanted != self.tip() {
            let mut next = self.walks.iter().find(|w| w.target == self.wanted).map_or(self.wanted, |w| w.next);
            while let Some(parent) = self.below(next) {
                next = parent;
            }
            return Status::Gap { missing: Missing::Header(self.name(next)), served_to };
        }
        if let Some((_, hash)) = self.pending.first() {
            return Status::Gap { missing: Missing::Header(hash.clone()), served_to };
        }
        match self.chain.get(self.filled) {
            Some(hole) => Status::Gap { missing: Missing::Logs(self.name(*hole)), served_to: self.position(*hole) },
            None => Status::Ok { served_to: tip },
        }
    }

    /// Balances from complete, contiguous blocks.
    ///
    /// # Errors
    /// After a halt, when nothing is served.
    pub fn projection(&self, through: Through) -> std::result::Result<Projection, Halt> {
        let status = self.status();
        if let Status::Halted(h) = status {
            return Err(h);
        }
        let last = if through == Through::Finalized || self.disputed() { self.finalized.0 } else { i64::MAX };
        let served = self.chain[..self.filled].partition_point(|id| self.position(*id) <= last);
        let mut sums: Vec<Option<(i128, Option<BigInt>)>> = vec![None; self.accounts.names.len()];
        let mut evidence = String::from("[");
        for (i, id) in self.chain[..served].iter().enumerate() {
            let comma = if i > 0 { "," } else { "" };
            let _ = write!(evidence, "{comma}[{},", self.position(*id));
            write_str(&mut evidence, self.hashes.text(*id));
            evidence.push(']');
            for x in self.slots[*id as usize].logs.iter().flat_map(|l| &l.items) {
                let sum = sums[x.account as usize].get_or_insert((0, None));
                match &x.delta {
                    Delta::Small(d) => sum.0 += i128::from(*d), // at most 2^31 records of 64 bits
                    Delta::Large(d) => *sum.1.get_or_insert_default() += &**d,
                }
            }
        }
        evidence.push(']');
        let sums = sums.into_iter().enumerate().filter_map(|(i, s)| Some((self.accounts.names[i].to_string(), s?)));
        let mut balances: Vec<(String, BigInt)> = sums.map(|(a, (small, large))| (a, large.unwrap_or_default() + small)).collect();
        balances.sort_by(|a, b| compare(&a.0, &b.0));
        let tip = self.chain[served - 1];
        let name = if through == Through::Head { "head" } else { "finalized" };
        let mut text = String::from("{\"balances\":{");
        for (i, (account, balance)) in balances.iter().enumerate() {
            text.push_str(if i > 0 { "," } else { "" });
            write_str(&mut text, account);
            let _ = write!(text, ":\"{balance}\"");
        }
        let _ = write!(text, "}},\"evidence\":{evidence},\"network\":\"{}\",\"through\":\"{name}\",\"tip\":{{\"hash\":", self.profile.id);
        write_str(&mut text, self.hashes.text(tip));
        let position = self.position(tip);
        let _ = write!(text, ",\"position\":{position}}}}}");
        let complete = matches!(status, Status::Ok { .. }) || (through == Through::Finalized && position == self.finalized.0);
        Ok(Projection { complete, tip: (position, self.name(tip)), balances, digest: sha256(text.as_bytes()), status, through })
    }

    /// Whether an event in this block may support a current claim.
    ///
    /// # Errors
    /// The reason why it may not.
    pub fn supports(&self, block_hash: &str) -> Support {
        if self.halted.is_some() {
            return Err("projection_halted");
        }
        let id = self.hashes.get(block_hash).ok_or("unknown_block")?;
        let slot = &self.slots[id as usize];
        let Some(h) = &slot.header else { return Err(if slot.logs.is_some() { "stream_only_no_header" } else { "unknown_block" }) };
        if !self.on_chain(id) {
            return Err(if slot.orphaned.is_some() { "orphaned" } else { "not_linked_to_canonical_chain" });
        }
        if slot.logs.is_none() {
            return Err("logs_incomplete");
        }
        if h.position <= self.finalized.0 {
            Ok(Finality::Finalized)
        } else if self.wanted != self.tip() {
            Err("canonical_head_unresolved")
        } else if !self.pending.is_empty() {
            Err("finality_unresolved")
        } else {
            Ok(Finality::Observed)
        }
    }

    /// The network's profile.
    #[must_use]
    pub const fn profile(&self) -> &'static Profile {
        self.profile
    }
    /// How many records are held, as [`Limits::max_records`] counts them.
    #[must_use]
    pub const fn records(&self) -> usize {
        self.records
    }
    /// The record limit.
    #[must_use]
    pub const fn max_records(&self) -> usize {
        self.limits.max_records
    }
    /// Hash of the canonical block at a position.
    #[must_use]
    pub fn canonical_at(&self, position: i64) -> Option<&str> {
        self.at(position).map(|i| self.hashes.text(i))
    }
    /// The final block.
    #[must_use]
    pub fn finalized(&self) -> (i64, &str) {
        (self.finalized.0, self.hashes.text(self.finalized.1))
    }
    /// The last canonical block.
    #[must_use]
    pub fn head(&self) -> (i64, &str) {
        (self.position(self.tip()), self.hashes.text(self.tip()))
    }
    /// What is held about a block, on any branch.
    #[must_use]
    pub fn block(&self, hash: &str) -> Option<Block> {
        let slot = &self.slots[self.hashes.get(hash)? as usize];
        let h = slot.header.as_ref()?;
        let extra = h.extra.as_deref().cloned().unwrap_or_default();
        let logs = slot.logs.as_ref().map(|l| (self.items(l), l.seen.as_deref().cloned().unwrap_or_default()));
        Some(Block {
            position: h.position,
            hash: hash.into(),
            parent: h.parent.map(|(p, id)| (p, self.name(id))),
            effective_at: extra.effective_at,
            header: extra.seen,
            logs,
        })
    }
    fn items(&self, l: &LogSet) -> Vec<Item> {
        let item = |(i, e): (usize, &Entry)| Item {
            ordinal: i64::try_from(i).unwrap_or(i64::MAX),
            account: self.accounts.text(e.account).into(),
            delta: e.delta.clone(),
        };
        l.items.iter().enumerate().map(item).collect()
    }
    /// A summary for people.
    #[must_use]
    pub fn snapshot(&self) -> Snapshot {
        let mut orphans = self.names(&self.orphans.values().copied().collect::<Vec<_>>());
        orphans.sort_by(|a, b| compare(a, b));
        let (position, hash) = self.finalized();
        Snapshot { finalized: (position, hash.into()), orphans, incidents: self.incidents.clone(), stats: self.stats, tip: self.name(self.tip()) }
    }

    /// Everything that later messages can depend on, in the order in which it was learned.
    #[must_use]
    pub fn checkpoint(&self) -> Checkpoint {
        let mut t = String::with_capacity(256 * self.headers.len());
        let _ = write!(t, "{{\"max_rewind\":{},\"network\":\"{}\",\"schema\":\"{CHECKPOINT}\",\"start\":{{\"hash\":", self.limits.max_rewind, self.profile.id);
        write_str(&mut t, &self.start.hash);
        let _ = write!(t, ",\"position\":{}", self.start.position);
        if let Some(w) = self.start.total_work {
            let _ = write!(t, ",\"total_work\":\"{w}\"");
        }
        t.push_str("},\"state\":{\"chain\":");
        let name = |t: &mut String, id: u32| write_str(t, self.hashes.text(id));
        list(&mut t, &self.chain, |t, id| name(t, *id));
        t.push_str(",\"claimed\":");
        let pair = |t: &mut String, id: u32, n: Option<i64>| {
            t.push('[');
            name(t, id);
            let _ = write!(t, ",{}]", n.map_or("null".into(), |n| n.to_string()));
        };
        list(&mut t, &self.claimed, |t, id| pair(t, *id, self.slots[*id as usize].claimed));
        t.push_str(",\"finalized\":{\"hash\":");
        name(&mut t, self.finalized.1);
        let _ = write!(t, ",\"position\":{}}},\"halted\":", self.finalized.0);
        plain(&mut t, &json!(self.halted));
        t.push_str(",\"headers\":");
        list(&mut t, &self.headers, |t, id| self.write_header(t, *id));
        t.push_str(",\"heads\":");
        list(&mut t, &self.heads, |t, id| pair(t, *id, self.slots[*id as usize].head.flatten()));
        t.push_str(",\"incidents\":");
        list(&mut t, &self.incidents, |t, i| plain(t, &json!(i)));
        let _ = write!(t, ",\"lastSeq\":{},\"logs\":", self.last_seq);
        list(&mut t, &self.logs, |t, id| self.write_logs(t, *id));
        t.push_str(",\"orphans\":");
        list(&mut t, self.orphans.values(), |t, id| pair(t, *id, Some(self.position(*id))));
        t.push_str(",\"pending\":");
        list(&mut t, &self.pending, |t, (position, hash)| plain(t, &json!({"position": position, "hash": hash})));
        t.push_str(",\"stale\":");
        plain(&mut t, &json!(self.stale));
        t.push_str(",\"stats\":");
        plain(&mut t, &json!(self.stats));
        t.push_str(",\"wanted\":");
        name(&mut t, self.wanted);
        t.push_str("}}");
        let digest = sha256(t.as_bytes());
        t.insert_str(1, &format!("\"digest\":\"{digest}\","));
        Checkpoint { text: t, digest }
    }
    fn write_header(&self, t: &mut String, id: u32) {
        let Some(h) = self.header(id) else { return };
        let extra = h.extra.as_deref();
        t.push('{');
        let maybe = |t: &mut String, key: &str, v: Option<&String>| {
            if let Some(v) = v {
                let _ = write!(t, "\"{key}\":");
                write_str(t, v);
                t.push(',');
            }
        };
        maybe(t, "effective_at", extra.and_then(|e| e.effective_at.as_ref()));
        t.push_str("\"hash\":");
        write_str(t, self.hashes.text(id));
        t.push(',');
        maybe(t, "observed_at", extra.and_then(|e| e.seen.observed_at.as_ref()));
        t.push_str("\"parent\":");
        match h.parent {
            None => t.push_str("null,\"parent_position\":null"),
            Some((position, parent)) => {
                write_str(t, self.hashes.text(parent));
                let _ = write!(t, ",\"parent_position\":{position}");
            }
        }
        let _ = write!(t, ",\"position\":{},", h.position);
        maybe(t, "source_generation", extra.and_then(|e| e.seen.source_generation.as_ref()));
        let number = |w: Option<u128>| w.map_or("null".into(), |w| format!("\"{w}\""));
        let _ = write!(t, "\"total_work\":{},\"work\":{}}}", number(h.total_work), number(h.work));
    }
    fn write_logs(&self, t: &mut String, id: u32) {
        let Some(l) = &self.slots[id as usize].logs else { return };
        t.push('[');
        write_str(t, self.hashes.text(id));
        t.push(',');
        let mut ordinal = 0;
        list(t, &l.items, |t, e| {
            t.push_str("{\"account\":");
            write_str(t, self.accounts.text(e.account));
            let _ = write!(t, ",\"delta\":\"{}\",\"ordinal\":{ordinal}}}", e.delta);
            ordinal += 1;
        });
        if let Some(s) = &l.seen {
            t.push_str(",{");
            for (i, (k, v)) in [("observed_at", &s.observed_at), ("source_generation", &s.source_generation)]
                .into_iter()
                .filter_map(|(k, v)| Some((k, v.as_ref()?)))
                .enumerate()
            {
                let _ = write!(t, "{}\"{k}\":", if i > 0 { "," } else { "" });
                write_str(t, v);
            }
            t.push('}');
        }
        t.push(']');
    }

    /// Checks the dated records of a replay against a snapshot cutoff.
    ///
    /// An admitted, dated checkpoint is still required: the replay does not
    /// assign timestamps to undated records such as head and finality marks.
    ///
    /// # Errors
    /// When a retained header or log time is malformed or later than the cutoff.
    pub fn verify_as_of(&self, as_of: i64) -> Result<()> {
        let headers = self.headers.iter().filter_map(|&id| self.header(id)?.extra.as_deref()).flat_map(|e| [&e.effective_at, &e.seen.observed_at]).flatten();
        let logs = self.logs.iter().filter_map(|&id| self.slots[id as usize].logs.as_ref()?.seen.as_deref()?.observed_at.as_ref());
        for time in headers.chain(logs) {
            if instant(time)? > as_of {
                return Err(Error::refused("checkpoint_after_as_of"));
            }
        }
        Ok(())
    }

    /// Continues from a checkpoint. `expected` is the digest that was recorded
    /// apart from the checkpoint when it was made. A checkpoint that only
    /// agrees with itself proves nothing about who wrote it.
    ///
    /// # Errors
    /// When the bytes, the network or the shape are not the expected ones.
    pub fn restore(text: &str, expected: &str, network_id: &str, max_records: usize) -> Result<Self> {
        let unknown = || Error::refused("unknown_checkpoint");
        // Our own bytes are canonical already. A checkpoint in another layout is brought into that form first.
        let own = format!("{{\"digest\":\"{expected}\",");
        let text: Cow<'_, str> = match text.strip_prefix(&own).filter(|rest| sha256(format!("{{{rest}").as_bytes()) == expected) {
            Some(_) => text.into(),
            None => {
                let mut v: Value = serde_json::from_str(text).map_err(|_| unknown())?;
                if v.get("schema").and_then(Value::as_str) != Some(CHECKPOINT) {
                    return Err(unknown());
                }
                v.as_object_mut().and_then(|o| o.remove("digest"));
                if digest(&v)? != expected {
                    return Err(Error::drift("checkpoint_digest_mismatch"));
                }
                v.to_string().into()
            }
        };
        let saved: Saved<'_> = serde_json::from_str(&text).map_err(|_| unknown())?;
        if saved.schema != CHECKPOINT {
            return Err(unknown());
        }
        if saved.network != network_id {
            return Err(Error::refused("wrong_chain").with(saved.network));
        }
        let start =
            Start { position: saved.start.position, hash: saved.start.hash.into(), total_work: saved.start.total_work.map(|w| number(&w)).transpose()? };
        let mut r = Self::new(network_id, start, Limits { max_rewind: saved.max_rewind, max_records })?;
        r.load(saved.state).ok_or(Error::refused("bad_checkpoint"))?;
        r.room(0)?;
        Ok(r)
    }
    /// Fills an empty replay. `None` means that the state contradicts itself.
    fn load(&mut self, s: State<'_>) -> Option<()> {
        (self.headers, self.logs, self.chain) = (vec![], vec![], vec![]);
        self.slots[0] = Slot::default();
        for h in s.headers {
            if h.hash.is_empty() || !is_safe(h.position) || h.parent.is_some() != h.parent_position.is_some() {
                return None;
            }
            let id = self.intern(&h.hash);
            let parent = h.parent.map(|p| self.intern(&p));
            let extra = Extra { effective_at: h.effective_at, seen: Seen { observed_at: h.observed_at, source_generation: h.source_generation } };
            let read = |w: Option<Cow<'_, str>>| w.map(|w| number(&w)).transpose().ok();
            let held = Held {
                position: h.position,
                parent: h.parent_position.zip(parent),
                work: read(h.work)?,
                total_work: read(h.total_work)?,
                learned: 0,
                extra: (extra != Extra::default()).then(|| Box::new(extra)),
            };
            if self.header(id).is_some() || (held.parent.is_none() && h.hash != self.start.hash) {
                return None;
            }
            self.hold(id, held);
            if let Some(p) = parent.filter(|_| self.profile.by_work()) {
                self.slots[p as usize].children.push(id);
            }
        }
        for entry in s.logs {
            let (hash, items, seen) = match entry {
                SavedLogs::Seen(h, i, s) => (h, i, Seen { observed_at: s.observed_at, source_generation: s.source_generation }),
                SavedLogs::Bare(h, i) => (h, i, Seen::default()),
            };
            let id = self.intern(&hash);
            if self.slots[id as usize].logs.is_some() || (id == 0 && !items.is_empty()) || !(0..).zip(&items).all(|(ordinal, i)| i.ordinal == ordinal) {
                return None;
            }
            self.records += items.len();
            let items =
                items.into_iter().map(|i| Some(Entry { account: self.accounts.id(&i.account), delta: Delta::parse(&i.delta)? })).collect::<Option<_>>()?;
            self.slots[id as usize].logs = Some(LogSet { items, seen: (seen != Seen::default()).then(|| Box::new(seen)) });
            self.logs.push(id);
        }
        for (hash, seq) in s.heads {
            let id = self.intern(&hash);
            self.set_head(id, seq);
        }
        for (hash, position) in s.claimed {
            let id = self.intern(&hash);
            if self.slots[id as usize].claimed.replace(position).is_some() {
                return None;
            }
            self.claimed.push(id);
        }
        for (hash, position) in s.orphans {
            let id = self.hashes.get(&hash)?;
            if self.header(id)?.position != position || self.slots[id as usize].orphaned.is_some() {
                return None;
            }
            self.orphan(id);
        }
        self.chain = s.chain.iter().map(|h| self.hashes.get(h).filter(|i| self.header(*i).is_some())).collect::<Option<_>>()?;
        self.finalized = (s.finalized.position, self.hashes.get(&s.finalized.hash)?);
        self.wanted = self.intern(&s.wanted);
        self.pending = s.pending.into_iter().map(|p| (p.position, p.hash.into_owned())).collect();
        self.records += s.incidents.len() + self.pending.len();
        (self.halted, self.last_seq, self.stale, self.incidents, self.stats) = (s.halted, s.last_seq, s.stale, s.incidents, s.stats);
        self.filled = self.chain.iter().take_while(|id| self.slots[**id as usize].logs.is_some()).count();
        let start = self.header(0)?;
        if self.chain.first() != Some(&0)
            || self.filled == 0
            || start.position != self.start.position
            || start.parent.is_some()
            || start.work.is_some()
            || start.total_work != Some(self.start.total_work.unwrap_or(0))
            || self.at(self.finalized.0) != Some(self.finalized.1)
        {
            return None;
        }
        if !self.headers.iter().copied().filter(|id| *id != 0).all(|id| self.valid_link(id)) {
            return None;
        }
        let valid_links = self.chain.windows(2).all(|pair| {
            let parent = self.position(pair[0]);
            self.header(pair[1]).and_then(|h| h.parent) == Some((parent, pair[0]))
        });
        let valid_orphans = self.orphans.values().all(|id| !self.on_chain(*id));
        (valid_links && valid_orphans).then_some(())
    }

    fn valid_link(&self, id: u32) -> bool {
        let Some(h) = self.header(id) else { return false };
        let Some((at, parent)) = h.parent else { return false };
        let distance = h.position.checked_sub(at);
        let ordered = match self.profile.position {
            Position::Height => distance == Some(1),
            Position::Slot => distance.is_some_and(|d| d > 0),
        };
        let held = self.header(parent);
        if !ordered || self.slots[parent as usize].claimed != Some(at) || held.is_some_and(|p| p.position != at) {
            return false;
        }
        if h.work.is_some_and(|w| w == 0 || w > MAX_WORK) {
            return false;
        }
        if self.profile.by_work() {
            let Some(work) = h.work else { return false };
            let total = held.and_then(|p| p.total_work);
            return match total {
                Some(total) => total.checked_add(work).is_some_and(|total| h.total_work == Some(total)),
                None => h.total_work.is_none(),
            };
        }
        h.total_work.is_none()
    }
}
impl View for Replay {
    fn hash_at(&self, position: i64) -> Option<&str> {
        self.canonical_at(position)
    }
}

fn number(s: &str) -> Result<u128> {
    s.parse().map_err(|_| Error::refused("bad_checkpoint"))
}
fn list<T>(t: &mut String, xs: impl IntoIterator<Item = T>, mut write: impl FnMut(&mut String, T)) {
    t.push('[');
    for (i, x) in xs.into_iter().enumerate() {
        if i > 0 {
            t.push(',');
        }
        write(t, x);
    }
    t.push(']');
}
/// Writes a small value of ours. Its integers are counts and checked positions.
fn plain(t: &mut String, v: &Value) {
    t.push_str(&canonical(v).unwrap_or_default());
}

#[derive(Deserialize)]
struct Saved<'a> {
    #[serde(borrow)]
    schema: Cow<'a, str>,
    #[serde(borrow)]
    network: Cow<'a, str>,
    max_rewind: usize,
    #[serde(borrow)]
    start: SavedStart<'a>,
    #[serde(borrow)]
    state: State<'a>,
}
#[derive(Deserialize)]
struct SavedStart<'a> {
    position: i64,
    #[serde(borrow)]
    hash: Cow<'a, str>,
    #[serde(borrow, default)]
    total_work: Option<Cow<'a, str>>,
}
#[derive(Deserialize)]
struct Mark<'a> {
    position: i64,
    #[serde(borrow)]
    hash: Cow<'a, str>,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct State<'a> {
    #[serde(borrow)]
    headers: Vec<SavedHeader<'a>>,
    #[serde(borrow)]
    logs: Vec<SavedLogs<'a>>,
    #[serde(borrow)]
    chain: Vec<Cow<'a, str>>,
    #[serde(borrow)]
    heads: Vec<(Cow<'a, str>, Option<i64>)>,
    #[serde(borrow)]
    claimed: Vec<(Cow<'a, str>, i64)>,
    #[serde(borrow)]
    orphans: Vec<(Cow<'a, str>, i64)>,
    #[serde(borrow)]
    finalized: Mark<'a>,
    #[serde(borrow)]
    wanted: Cow<'a, str>,
    halted: Option<Halt>,
    last_seq: i64,
    stale: Option<Stale>,
    incidents: Vec<Incident>,
    #[serde(borrow)]
    pending: Vec<Mark<'a>>,
    stats: Stats,
}
#[derive(Deserialize)]
struct SavedHeader<'a> {
    position: i64,
    #[serde(borrow)]
    hash: Cow<'a, str>,
    #[serde(borrow)]
    parent: Option<Cow<'a, str>>,
    parent_position: Option<i64>,
    #[serde(borrow)]
    work: Option<Cow<'a, str>>,
    #[serde(borrow)]
    total_work: Option<Cow<'a, str>>,
    effective_at: Option<String>,
    observed_at: Option<String>,
    source_generation: Option<String>,
}
#[derive(Deserialize)]
struct SavedItem<'a> {
    #[serde(borrow)]
    account: Cow<'a, str>,
    #[serde(borrow)]
    delta: Cow<'a, str>,
    ordinal: i64,
}
#[derive(Deserialize)]
struct SavedSeen {
    observed_at: Option<String>,
    source_generation: Option<String>,
}
#[derive(Deserialize)]
#[serde(untagged)]
enum SavedLogs<'a> {
    Seen(#[serde(borrow)] Cow<'a, str>, #[serde(borrow)] Vec<SavedItem<'a>>, SavedSeen),
    Bare(#[serde(borrow)] Cow<'a, str>, #[serde(borrow)] Vec<SavedItem<'a>>),
}

/// What is known about a slot.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SlotClass {
    /// It has a block.
    Block,
    /// A later block proves that it had none.
    Skipped,
    /// A later block proves that it had one, and it is not held.
    Gap,
    /// Nothing proves either.
    Unknown,
}

/// The longest range of slots that one call answers, less one.
const MAX_SLOTS: i64 = 10_000_000;

/// Classifies every slot from `from` to `to`. `blocks` holds slot and parent slot.
///
/// # Errors
/// When the range is reversed, or has more than ten million slots.
pub fn classify_slots(blocks: &[(i64, i64)], from: i64, to: i64) -> Result<Vec<(i64, SlotClass)>> {
    let safe = dsi_replay::canonical::is_safe;
    if ![from, to].into_iter().chain(blocks.iter().flat_map(|b| [b.0, b.1])).all(safe) || !(0..=MAX_SLOTS).contains(&(to - from)) {
        return Err(Error::usage("bad_range"));
    }
    let held: std::collections::HashSet<i64> = blocks.iter().map(|b| b.0).collect();
    let index = |s: i64| usize::try_from(s - from).ok().filter(|_| s <= to);
    let mut out: Vec<_> = (from..=to).map(|s| (s, if held.contains(&s) { SlotClass::Block } else { SlotClass::Unknown })).collect();
    for (slot, parent) in blocks {
        for s in (parent + 1).max(from)..(*slot).min(to + 1) {
            if let Some(x) = index(s).map(|i| &mut out[i]).filter(|x| x.1 == SlotClass::Unknown) {
                x.1 = SlotClass::Skipped;
            }
        }
    }
    for (_, parent) in blocks.iter().filter(|b| !held.contains(&b.1)) {
        if let Some(i) = index(*parent) {
            out[i].1 = SlotClass::Gap;
        }
    }
    Ok(out)
}
