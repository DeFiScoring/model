//! Deterministic fault rehearsal. [`crawl`] drives a paged source into a ledger
//! through a plan of faults. Each page is committed together with its
//! checkpoint. [`smallest_failure`] reduces a failing plan to a minimal one.
use crate::ledger::{Batch, Counts, Delivery, Ledger};
use crate::prng::{Prng, shrink_list};
use crate::{Error, Result};
use serde_json::Value;
use std::collections::{HashMap, VecDeque};

/// What can go wrong with one page.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fault {
    /// Nothing arrives.
    Timeout,
    /// The page arrives twice.
    DuplicatePage,
    /// The process stops before everything is written.
    CrashBeforeCommit,
    /// The page is stored, and the sender does not hear about it.
    LostAck,
    /// The items come in another order.
    ReorderedItems,
}
impl Fault {
    /// Every fault.
    pub const ALL: [Self; 5] = [Self::Timeout, Self::DuplicatePage, Self::CrashBeforeCommit, Self::LostAck, Self::ReorderedItems];
}

/// Every try: the page, and the fault that hit it.
pub type Tries = Vec<(usize, Option<Fault>)>;

/// How a crawl ended.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum End {
    /// Every page is stored. The number says how many items were refused.
    Complete {
        /// Refused items.
        rejected: usize,
    },
    /// It gave up at this page.
    Stopped {
        /// Why.
        reason: &'static str,
        /// The page.
        at: usize,
    },
}

/// Settings of a crawl.
#[derive(Clone, Debug)]
pub struct Plan<'a> {
    /// Name of the stream and frozen source generation whose checkpoint is used.
    pub stream: &'a str,
    /// Page and fault. Each entry fires once, in order.
    pub faults: &'a [(usize, Fault)],
    /// Further tries after the first.
    pub max_retries: usize,
    /// Writes before an injected crash.
    pub crash_after: usize,
}
impl<'a> Plan<'a> {
    /// A plan with five retries and a crash after one write.
    #[must_use]
    pub const fn new(stream: &'a str, faults: &'a [(usize, Fault)]) -> Self {
        Self { stream, faults, max_retries: 5, crash_after: 1 }
    }
}

/// Drives the pages into the ledger. `clock` gives the next `known_at`. The
/// second result lists each try with its fault.
///
/// # Errors
/// When the ledger refuses a time, or holds a checkpoint outside the input pages.
pub fn crawl(ledger: &mut Ledger, pages: &[Vec<Value>], plan: &Plan<'_>, rng: &mut Prng, mut clock: impl FnMut() -> String) -> Result<(End, Tries)> {
    let mut queue: HashMap<usize, VecDeque<Fault>> = HashMap::new();
    for (page, fault) in plan.faults {
        queue.entry(*page).or_default().push_back(*fault);
    }
    let (mut log, mut rejected) = (vec![], 0);
    'pages: loop {
        let n = match ledger.checkpoint(plan.stream) {
            None => 0,
            Some(v) => v.as_u64().and_then(|n| usize::try_from(n).ok()).ok_or(Error::refused("checkpoint_is_no_page"))?,
        };
        if n == pages.len() {
            return Ok((End::Complete { rejected }, log));
        }
        let page = pages.get(n).ok_or(Error::refused("checkpoint_after_end"))?;
        for _ in 0..=plan.max_retries {
            let fault = queue.get_mut(&n).and_then(VecDeque::pop_front);
            log.push((n, fault));
            if fault == Some(Fault::Timeout) {
                continue; // nothing arrived, so nothing is written
            }
            let mut items = page.clone();
            if fault == Some(Fault::ReorderedItems) {
                rng.shuffle(&mut items);
            }
            let attempt_id = format!("{}:{n}", plan.stream);
            let mut send = |ledger: &mut Ledger, interrupt_after| {
                let known_at = clock();
                let checkpoint = Some((plan.stream, (n + 1).into()));
                ledger.deliver(&Batch { attempt_id: &attempt_id, known_at: &known_at, items: &items, checkpoint, interrupt_after })
            };
            if fault == Some(Fault::CrashBeforeCommit) {
                match send(ledger, Some(plan.crash_after)) {
                    Err(e) if e.code != "injected_interruption" => return Err(e),
                    _ => continue,
                }
            }
            match send(ledger, None)? {
                Delivery::AttemptIdReused => return Ok((End::Stopped { reason: "attempt_id_reused", at: n }, log)),
                Delivery::Applied(Counts { dead, .. })
                | Delivery::Partial(Counts { dead, .. })
                | Delivery::Failed(Counts { dead, .. })
                | Delivery::Replayed(Counts { dead, .. }) => {
                    rejected += dead;
                }
            }
            if matches!(fault, Some(Fault::DuplicatePage | Fault::LostAck)) {
                send(ledger, None)?;
            }
            continue 'pages;
        }
        return Ok((End::Stopped { reason: "retries_exhausted", at: n }, log));
    }
}

/// The smallest plan, by removal, for which `fails` still holds.
pub fn smallest_failure<T: Clone>(plan: &[T], mut fails: impl FnMut(&[T]) -> bool) -> Option<Vec<T>> {
    if fails(plan) { Some(shrink_list(plan, fails)) } else { None }
}
