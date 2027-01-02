//! What a range of history contains, and whether an indexer's rows match it.
//! Silence is never read as "nothing happened".
use crate::profiles::{Position, network};
use crate::{Error, Result, whole, word};
use dsi_replay::canonical::{canonical, compare};
use serde_json::{Map, Value};
use std::cmp::Ordering;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::ops::Bound::Excluded;

/// The fields that place an event inside its block, outermost first.
const PLACES: [&str; 5] = ["tx_index", "log_index", "instruction_index", "inner_index", "output_index"];

/// One event, or one row of an indexer.
#[derive(Clone, Debug, PartialEq)]
pub struct Event {
    /// The network, when the row names one.
    pub network: Option<String>,
    /// Position of its block.
    pub position: i64,
    /// Hash of its block.
    pub block_hash: String,
    /// Its place, in the order of `tx_index`, `log_index`, `instruction_index`,
    /// `inner_index` and `output_index`. The outer `None` means that it was not
    /// stated, and the inner one that it was stated as null.
    pub place: [Option<Option<i64>>; 5],
    /// Everything else.
    pub content: Map<String, Value>,
}
impl Event {
    /// Reads a row.
    ///
    /// # Errors
    /// When the block or a place is malformed.
    pub fn from_json(v: &Value) -> Result<Self> {
        let o = v.as_object().ok_or(Error::usage("bad_event"))?;
        let mut place = [None; 5];
        let mut content = Map::new();
        for (k, x) in o {
            if let Some(i) = PLACES.iter().position(|p| p == k) {
                let i_of = whole(x).map(Some).or(x.is_null().then_some(None));
                place[i] = Some(i_of.ok_or_else(|| Error::usage("event_identity").with(k.clone()))?);
            } else if !matches!(k.as_str(), "network" | "position" | "block_hash") {
                content.insert(k.clone(), x.clone());
            }
        }
        let network = o.get("network").map(|n| n.as_str().map(String::from).ok_or(Error::refused("wrong_chain"))).transpose()?;
        let position = o.get("position").and_then(whole).filter(|p| *p >= 0).ok_or(Error::usage("bad_position"))?;
        let block_hash = word(o.get("block_hash")).ok_or(Error::usage("event_identity").with("block_hash"))?.into();
        Ok(Self { network, position, block_hash, place, content })
    }
}

/// One name for one event. The network is part of it, so equal hashes on two networks stay apart.
///
/// # Errors
/// When the event names another network or an identity field is invalid.
pub fn event_key(id: &str, e: &Event) -> Result<String> {
    if e.network.as_deref().is_some_and(|network| network != id) {
        return Err(Error::refused("wrong_chain"));
    }
    let mut parts: Vec<Value> = vec![id.into()];
    for k in network(id)?.event_identity {
        let bad = || Error::usage("event_identity").with(*k);
        parts.push(match PLACES.iter().position(|p| p == k) {
            None if e.block_hash.is_empty() => return Err(bad()),
            None => e.block_hash.clone().into(),
            Some(i) => match e.place[i].ok_or_else(bad)? {
                None if *k == "inner_index" => Value::Null,
                Some(n) if n >= 0 => n.into(),
                _ => return Err(bad()),
            },
        });
    }
    canonical(&parts.into())
}

/// Order inside one network: position, then place in the block. There is no order between networks.
///
/// # Errors
/// For events of two networks, or of two blocks at one position.
pub fn compare_events(a: &Event, b: &Event) -> Result<Ordering> {
    if a.network != b.network {
        return Err(Error::refused("no_order_between_networks"));
    }
    if a.position == b.position && a.block_hash != b.block_hash {
        return Err(Error::refused("two_blocks_at_one_position"));
    }
    // An outer instruction comes before its inner ones.
    let place = |e: &Event| e.place.map(|p| p.flatten().unwrap_or(-1));
    Ok(a.position.cmp(&b.position).then_with(|| place(a).cmp(&place(b))))
}

/// A header as a source listed it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Link {
    /// Its position.
    pub position: i64,
    /// Its hash.
    pub hash: String,
    /// Hash of its parent.
    pub parent: String,
    /// Position of its parent. A slot network has to state it.
    pub parent_position: Option<i64>,
}
impl Link {
    fn below(&self) -> i64 {
        self.parent_position.unwrap_or(self.position - 1)
    }
}

/// What is known about a position.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Class {
    /// Header and events are held.
    Complete,
    /// Only the header is held.
    HeaderOnly,
    /// A later block proves that the slot is empty.
    Skipped,
    /// The source should have it, and it is not held.
    Missing,
    /// The source says that it no longer has it.
    Pruned,
}
/// A run of positions of one class, both ends included.
pub type Run = (Class, i64, i64);

/// What a range contains.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Completeness {
    /// `complete`, `pruned`, `gap` or `broken_link`.
    pub state: &'static str,
    /// Positions of each class, in the order of [`Class`].
    pub counts: [i64; 5],
    /// The runs, ascending.
    pub ranges: Vec<Run>,
    /// Position, stated parent and held block where a link does not fit.
    pub broken: Vec<(i64, String, String)>,
}

/// Classifies every position from `from` to `to`. `headers` are of one branch,
/// `bodies` names the blocks with a complete event set, and `retained_from` is
/// the lowest position that the source says it still has. The work depends on
/// the number of headers, and not on the size of the range.
///
/// # Errors
/// On a malformed range, conflicting header coordinates, or two blocks at one position.
pub fn completeness(id: &str, from: i64, to: i64, headers: &[Link], bodies: &HashSet<&str>, retained_from: i64) -> Result<Completeness> {
    let slots = network(id)?.position == Position::Slot;
    if from < 0 || retained_from < 0 || to < from || !dsi_replay::canonical::is_safe(to) {
        return Err(Error::usage("bad_range"));
    }
    let mut by: BTreeMap<i64, &Link> = BTreeMap::new();
    let mut positions = HashMap::new();
    for h in headers {
        if !dsi_replay::canonical::is_safe(h.position) || !h.parent_position.is_none_or(dsi_replay::canonical::is_safe) {
            return Err(Error::usage("bad_position"));
        }
        if slots && h.parent_position.is_none_or(|p| p >= h.position) {
            return Err(Error::usage("slot_parent_required"));
        }
        if !slots && h.below() != h.position - 1 {
            return Err(Error::usage("parent_position_mismatch"));
        }
        if let Some(old) = by.insert(h.position, h) {
            if old.hash != h.hash {
                return Err(Error::refused("two_branches"));
            }
            if old.parent != h.parent || old.below() != h.below() {
                return Err(Error::refused("header_contradiction"));
            }
        }
        if positions.insert(h.hash.as_str(), h.position).is_some_and(|old| old != h.position) {
            return Err(Error::refused("header_contradiction"));
        }
    }
    let mismatch = |h: &&Link| by.get(&h.below()).filter(|p| p.hash != h.parent).map(|p| (h.position, h.parent.clone(), p.hash.clone()));
    let broken: Vec<_> = by.values().filter_map(mismatch).collect();
    let mut out = Completeness { state: "", counts: [0; 5], ranges: vec![], broken };
    let mut add = |class: Class, a: i64, b: i64| {
        let (a, b) = (a.max(from), b.min(to));
        if a > b {
            return;
        }
        out.counts[class as usize] += b - a + 1;
        match out.ranges.last_mut() {
            Some(last) if last.0 == class => last.2 = b,
            _ => out.ranges.push((class, a, b)),
        }
    };
    // A position without a block is pruned below the retention limit, and missing above it.
    let absent = |add: &mut dyn FnMut(Class, i64, i64), a: i64, b: i64| {
        add(Class::Pruned, a, b.min(retained_from - 1));
        add(Class::Missing, a.max(retained_from), b);
    };
    // The lowest parent that this block or a later one names: every slot above it is accounted for.
    let mut lowest: Vec<i64> = by.values().map(|h| if slots { h.below() } else { h.position }).collect();
    for i in (1..lowest.len()).rev() {
        lowest[i - 1] = lowest[i - 1].min(lowest[i]);
    }
    let parents: BTreeSet<i64> = if slots {
        for h in by.values() {
            // On a single branch no held block can sit strictly between a block and its parent.
            if by.range((Excluded(h.below()), Excluded(h.position))).next().is_some() {
                return Err(Error::refused("two_branches"));
            }
        }
        by.values().map(|h| h.below()).filter(|p| !by.contains_key(p)).collect()
    } else {
        BTreeSet::new()
    };
    let mut next = from;
    for ((position, h), lowest) in by.iter().zip(lowest) {
        // Between the block before and this one: first nothing is known, then slots that are proven empty, except where a block has to be.
        if *position > next {
            let known = lowest.clamp(next, *position);
            absent(&mut add, next, known - 1);
            let mut at = known;
            for gap in parents.range(known..*position) {
                add(Class::Skipped, at, gap - 1);
                absent(&mut add, *gap, *gap);
                at = gap + 1;
            }
            add(Class::Skipped, at, position - 1);
        }
        if *position >= next {
            add(if bodies.contains(h.hash.as_str()) { Class::Complete } else { Class::HeaderOnly }, *position, *position);
            next = position + 1;
        }
    }
    absent(&mut add, next, to);
    let [_, header_only, _, missing, pruned] = out.counts;
    out.state = if !out.broken.is_empty() {
        "broken_link"
    } else if missing + header_only > 0 {
        "gap"
    } else if pruned > 0 {
        "pruned"
    } else {
        "complete"
    };
    Ok(out)
}

/// One canonical block with its complete events.
#[derive(Clone, Debug)]
pub struct Canonical<'a> {
    /// Its position.
    pub position: i64,
    /// Its hash.
    pub hash: &'a str,
    /// Its events.
    pub events: &'a [Event],
}

/// How an indexer's rows differ from the canonical blocks. Each kind of fault has its own list of event keys.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct IndexerReport {
    /// `consistent`, `behind` or `inconsistent`.
    pub state: &'static str,
    /// The positions that were judged.
    pub judged: (i64, i64),
    /// Events without a row.
    pub missing: Vec<String>,
    /// Rows of a block that is not canonical.
    pub orphaned: Vec<String>,
    /// Rows without an event.
    pub invented: Vec<String>,
    /// Rows whose content differs.
    pub altered: Vec<String>,
    /// Rows that came more than once.
    pub repeated: Vec<String>,
    /// Rows at a position that is not held.
    pub unjudged: usize,
    /// Rows above the position that the indexer says it reached.
    pub above_watermark: usize,
}

/// The content of the named fields, as one text.
pub(crate) fn content(e: &Event, fields: &[&str]) -> Result<Vec<Value>> {
    let read = |f: &&str| match PLACES.iter().position(|p| p == f) {
        Some(i) => e.place[i].map(Value::from),
        None => e.content.get(*f).cloned(),
    };
    fields.iter().map(|f| read(f).ok_or_else(|| Error::usage("field_missing").with(*f))).collect()
}

/// Compares an indexer's rows with canonical blocks. `fields` names the
/// content that has to match. Rows above our tip cannot be judged.
///
/// # Errors
/// When either side is malformed, or the rows are of another network.
pub fn compare_indexer(id: &str, blocks: &[Canonical<'_>], rows: &[Event], indexed_to: i64, fields: &[&str]) -> Result<IndexerReport> {
    network(id)?;
    let positions = || blocks.iter().map(|b| b.position);
    let (Some(first), Some(last)) = (positions().min(), positions().max()) else { return Err(Error::refused("no_canonical_blocks")) };
    if fields.is_empty() {
        return Err(Error::usage("fields_required"));
    }
    let at: HashMap<i64, &str> = blocks.iter().map(|b| (b.position, b.hash)).collect();
    if at.len() != blocks.len() {
        return Err(Error::refused("two_branches"));
    }
    if at.values().collect::<HashSet<_>>().len() != blocks.len() {
        return Err(Error::refused("header_contradiction"));
    }
    let text = |e: &Event| canonical(&content(e, fields)?.into());
    let mut want = HashMap::new();
    for b in blocks {
        for e in b.events {
            if e.position != b.position || e.block_hash != b.hash {
                return Err(Error::usage("event_of_another_block"));
            }
            if want.insert(event_key(id, e)?, (b.position, text(e)?, false)).is_some() {
                return Err(Error::refused("canonical_event_repeated"));
            }
        }
    }
    let mut out = IndexerReport { judged: (first, last.min(indexed_to)), ..IndexerReport::default() };
    let mut got = HashSet::new();
    for r in rows {
        let k = event_key(id, r)?;
        out.above_watermark += usize::from(r.position > indexed_to);
        let Some(ours) = at.get(&r.position) else {
            out.unjudged += 1;
            continue;
        };
        if !got.insert(k.clone()) {
            out.repeated.push(k.clone());
        }
        if *ours != r.block_hash {
            out.orphaned.push(k);
        } else if let Some((position, content, present)) = want.get_mut(&k) {
            *present = true;
            if (*position, content.as_str()) != (r.position, text(r)?.as_str()) {
                out.altered.push(k);
            }
        } else {
            out.invented.push(k);
        }
    }
    out.missing = want.into_iter().filter_map(|(key, (position, _, present))| (position <= indexed_to && !present).then_some(key)).collect();
    let mut wrong = false;
    for list in [&mut out.missing, &mut out.orphaned, &mut out.invented, &mut out.altered, &mut out.repeated] {
        list.sort_by(|a, b| compare(a, b));
        wrong |= !list.is_empty();
    }
    out.state = if wrong {
        "inconsistent"
    } else if indexed_to < last {
        "behind"
    } else {
        "consistent"
    };
    Ok(out)
}
