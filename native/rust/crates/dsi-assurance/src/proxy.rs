//! EIP-1967 observations from an independently admitted offline replay capture.
//!
//! The ABI and slots are documented in https://eips.ethereum.org/EIPS/eip-1967.
//! This module interprets recorded bytes and emits proposals for human review.

use crate::records::Record;
use crate::{Error, Result};
use dsi_replay::canonical::digest;
use dsi_replay::evidence::instant;
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashSet};

/// EIP-1967 slot for a direct implementation address.
pub const IMPLEMENTATION_SLOT: &str = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc";
/// EIP-1967 slot for the beacon address.
pub const BEACON_SLOT: &str = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50";
/// EIP-1967 slot for the proxy administrator.
pub const ADMIN_SLOT: &str = "0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103";
/// First event topic for `Upgraded(address)`.
pub const UPGRADED: &str = "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b";
/// First event topic for `BeaconUpgraded(address)`.
pub const BEACON_UPGRADED: &str = "0x1cf3b03a6cf19fa2baba4df148e9dcabedea7f8a5c07840e207e5c089be95d3e";
/// First event topic for `AdminChanged(address,address)`.
pub const ADMIN_CHANGED: &str = "0x7e644d79422f17c01e4894b5f4f588d331ebfa28653d42ae832dc59e38c9798f";
const ZERO: &str = "0x0000000000000000000000000000000000000000";
const MAX_BLOCKS: usize = 256;
const MAX_LOGS_PER_BLOCK: usize = 4096;
const MAX_LOGS: usize = 16_384;
const MAX_DATA_HEX: usize = 8192;

/// A block independently checked by the chain replay.
pub struct Replayed {
    /// Canonical block hash.
    pub hash: String,
    /// Canonical parent hash.
    pub parent_hash: String,
    /// Time the block took effect.
    pub effective_at: String,
    /// Time the block became known.
    pub observed_at: String,
    /// Whether the pinned replay confirms finality.
    pub finalized: bool,
}

/// An offline canonical view built from the messages known at the supplied cutoff.
pub trait Replay {
    /// Canonical network ID.
    fn network(&self) -> &str;
    /// Knowledge time for this replay prefix.
    fn cutoff(&self) -> &str;
    /// Digest of the replay checkpoint admitted at the cutoff.
    fn checkpoint(&self) -> &str;
    /// Canonical block at a height. Refuses when lineage or finality evidence is unavailable.
    fn block(&self, height: i64) -> Result<Replayed>;
}

/// Exact storage words, or the admitted result of reading a registered beacon's implementation.
/// Code hashes are SHA-256 from the same observation, never derived from an address.
#[derive(Clone, Debug, Serialize)]
pub enum Reading {
    /// Read all three proxy slots at one point.
    Slots {
        /// Full 32-byte storage words keyed by their slot.
        words: BTreeMap<String, String>,
        /// Admitted implementation code digest, when known.
        code_hash: Option<String>,
    },
    /// Read the implementation address from an admitted beacon observation.
    BeaconImplementation {
        /// ABI word returned by the beacon's implementation method.
        word: String,
        /// Admitted implementation code digest, when known.
        code_hash: Option<String>,
    },
}

#[derive(Clone, Debug, Serialize)]
/// A raw EVM log in receipt order, with a matching reading after a tracked event.
pub struct Log {
    /// Transaction hash.
    pub transaction: String,
    /// Zero-based index of the transaction in the block.
    pub transaction_index: u32,
    /// Block-wide log index.
    pub log_index: u32,
    /// Address that emitted the log.
    pub emitter: String,
    /// Ordered ABI topics.
    pub topics: Vec<String>,
    /// Hex-encoded ABI data.
    pub data: String,
    /// Admission-bound reading immediately after the observed event.
    pub after: Option<Reading>,
}

#[derive(Clone, Debug, Serialize)]
/// Raw evidence for one block inside the declared interval.
pub struct BlockCapture {
    /// Canonical block height.
    pub height: i64,
    /// Expected block hash.
    pub hash: String,
    /// Digest of the admitted log set and transaction-level readings for this block.
    pub logs_digest: String,
    /// Complete ordered logs from the declared capture.
    pub logs: Vec<Log>,
    /// Reading at the end of the block.
    pub closing: Reading,
}

#[derive(Clone, Debug, Serialize)]
/// Immutable capture pinned by the admitted manifest.
pub struct Capture {
    /// Network of the monitored deployment.
    pub chain_id: String,
    /// Assurance register deployment ID.
    pub deployment_id: String,
    /// Monitored address.
    pub address: String,
    /// Canonical height of the opening observation.
    pub opening_height: i64,
    /// Canonical hash of the opening block.
    pub opening_hash: String,
    /// Reading at the close of the opening block.
    pub opening: Reading,
    /// The registered ID corresponding to the opening beacon address, when relevant.
    pub opening_beacon_id: Option<String>,
    /// Inclusive height of the last captured block.
    pub through: i64,
    /// When the reviewed capture, including all its raw readings, became known.
    pub known_at: String,
    /// Consecutive captures after the opening block.
    pub blocks: Vec<BlockCapture>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct State {
    implementation: String,
    beacon: String,
    admin: String,
    code_hash: Option<String>,
    beacon_contract: bool,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
/// One ordered change observed and checked against a reading.
pub struct Transition {
    /// Monitored deployment ID.
    pub deployment_id: String,
    /// Height of the event block.
    pub height: i64,
    /// Canonical event block hash.
    pub block_hash: String,
    /// Transaction hash of the event.
    pub transaction: String,
    /// Block-wide log index of the event.
    pub log_index: u32,
    /// Observed implementation, beacon or administrator slot.
    pub surface: &'static str,
    /// Prior address.
    pub old_target: String,
    /// New address.
    pub new_target: String,
    /// Whether the pinned replay confirms finality.
    pub finalized: bool,
}

/// None of these records has been admitted. Provisional transitions carry no change record.
#[derive(Clone, Debug, Serialize)]
pub struct Proposals {
    /// Network on which the captured address was observed.
    pub chain_id: String,
    /// Digest of the admitted raw capture.
    pub capture_digest: String,
    /// Digest of the admitted canonical replay checkpoint.
    pub checkpoint_digest: String,
    /// Replay's knowledge cutoff.
    pub known_at: String,
    /// Monitored address.
    pub address: String,
    /// Whether every proposed record still requires independent admission.
    pub review_required: bool,
    /// Proposed opening deployment when its evidence is final.
    pub finalized_deployment: Option<Value>,
    /// Proposed register changes for finalized blocks.
    pub finalized_changes: Vec<Value>,
    /// Checked transitions in block and log order, including provisional events.
    pub transitions: Vec<Transition>,
}

fn hex(text: &str, digits: usize) -> bool {
    text.len() == digits && text.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}

fn word(value: &str) -> Result<String> {
    let v = value.strip_prefix("0x").filter(|v| hex(v, 64)).ok_or_else(|| Error::refused("malformed_address_word"))?;
    if !v[..24].bytes().all(|c| c == b'0') {
        return Err(Error::refused("malformed_address_word"));
    }
    Ok(format!("0x{}", &v[24..]))
}

fn hash(value: &str) -> bool {
    value.strip_prefix("0x").is_some_and(|v| hex(v, 64))
}

fn state(read: &Reading) -> Result<State> {
    let (implementation, beacon, admin, code_hash, beacon_contract) = match read {
        Reading::Slots { words, code_hash } => {
            if words.len() != 3 {
                return Err(Error::refused("slot_reading_incomplete"));
            }
            let at = |slot| word(words.get(slot).ok_or_else(|| Error::refused("slot_reading_missing"))?);
            (at(IMPLEMENTATION_SLOT)?, at(BEACON_SLOT)?, at(ADMIN_SLOT)?, code_hash, false)
        }
        Reading::BeaconImplementation { word: value, code_hash } => (word(value)?, ZERO.into(), ZERO.into(), code_hash, true),
    };
    if (implementation == ZERO) == (beacon == ZERO) {
        return Err(Error::refused("proxy_kind_unknown"));
    }
    if code_hash.as_ref().is_some_and(|s| !hex(s, 64)) {
        return Err(Error::refused("code_hash_malformed"));
    }
    Ok(State { implementation, beacon, admin, code_hash: code_hash.clone(), beacon_contract })
}

fn same_slots(a: &State, b: &State) -> bool {
    (&a.implementation, &a.beacon, &a.admin, a.beacon_contract) == (&b.implementation, &b.beacon, &b.admin, b.beacon_contract)
}

fn linked_beacon_code_changed(previous: &State, next: &State) -> bool {
    previous.beacon != ZERO && previous.beacon == next.beacon && previous.code_hash.as_ref().zip(next.code_hash.as_ref()).is_some_and(|(a, b)| a != b)
}

enum Event {
    Code(String),
    Beacon(String),
    Admin(String, String),
}

fn event(log: &Log) -> Result<Option<Event>> {
    let bad = || Error::refused("proxy_event_malformed");
    match log.topics.first().map(String::as_str) {
        Some(UPGRADED | BEACON_UPGRADED) => {
            if log.topics.len() != 2 || log.data != "0x" {
                return Err(bad());
            }
            let target = word(&log.topics[1])?;
            Ok(Some(if log.topics[0] == UPGRADED { Event::Code(target) } else { Event::Beacon(target) }))
        }
        Some(ADMIN_CHANGED) => {
            let data = log.data.strip_prefix("0x").filter(|s| hex(s, 128)).ok_or_else(bad)?;
            if log.topics.len() != 1 {
                return Err(bad());
            }
            Ok(Some(Event::Admin(word(&format!("0x{}", &data[..64]))?, word(&format!("0x{}", &data[64..]))?)))
        }
        _ => Ok(None),
    }
}

fn next(event: Event, previous: &State, after: &State) -> Result<(&'static str, String, String)> {
    let mut expected = previous.clone();
    let changes_code = !matches!(event, Event::Admin(..));
    let delta = match event {
        Event::Code(v) => ("implementation", std::mem::replace(&mut expected.implementation, v.clone()), v),
        Event::Beacon(v) => ("beacon", std::mem::replace(&mut expected.beacon, v.clone()), v),
        Event::Admin(old, new) if old == previous.admin && !previous.beacon_contract => ("admin", std::mem::replace(&mut expected.admin, new.clone()), new),
        Event::Admin(..) => return Err(Error::refused("event_slot_conflict")),
    };
    if linked_beacon_code_changed(previous, after) {
        return Err(Error::refused("beacon_history_required"));
    }
    if !same_slots(&expected, after) || delta.1 == delta.2 || (!changes_code && previous.beacon == ZERO && previous.code_hash != after.code_hash) {
        return Err(Error::refused("event_slot_conflict"));
    }
    Ok(delta)
}

fn check_block(replay: &dyn Replay, height: i64, hash: &str, previous: Option<&str>, cut: i64) -> Result<Replayed> {
    let block = replay.block(height)?;
    if block.hash != hash {
        return Err(Error::refused("block_removed_from_replay"));
    }
    if previous.is_some_and(|p| p != block.parent_hash) {
        return Err(Error::refused("proxy_history_gap"));
    }
    if instant(&block.observed_at)? > cut || instant(&block.effective_at)? > instant(&block.observed_at)? {
        return Err(Error::refused("proxy_not_known_at_cutoff"));
    }
    Ok(block)
}

fn deployment(c: &Capture, opening: &State, block: &Replayed, cutoff: &str, evidence: &str) -> Result<Option<Value>> {
    if !block.finalized {
        return Ok(None);
    }
    let proxy = if opening.beacon_contract {
        "none"
    } else if opening.beacon == ZERO {
        "direct"
    } else {
        "beacon"
    };
    if (proxy == "beacon") != c.opening_beacon_id.is_some() {
        return Err(Error::refused("beacon_deployment_unknown"));
    }
    let record = json!({"kind":"deployment", "id":c.deployment_id, "revision":1, "chain_id":c.chain_id,
        "proxy":proxy, "beacon_id":c.opening_beacon_id, "code_hash": if proxy == "beacon" { None } else { opening.code_hash.as_deref() },
        "depends_on":[], "effective_at":block.effective_at, "known_at":cutoff, "evidence":[evidence]});
    Record::read(&record)?;
    Ok(Some(record))
}

fn change(c: &Capture, block: &Replayed, cutoff: &str, evidence: &str, state: &State, surface: &str) -> Result<Value> {
    let evidence = [evidence];
    let id = format!("upgrade.{}", &digest(&json!([c.chain_id, c.deployment_id, block.hash, surface]))?[..32]);
    let record = json!({"kind":"change", "id":id, "revision":1, "subject_id":c.deployment_id,
        "surface":if surface == "admin" { "admin" } else { "implementation" },
        "stage":"executed", "confidence":"confirmed", "effective_at":block.effective_at, "known_at":cutoff, "evidence":evidence,
        "new_code_hash":if surface == "admin" { None } else { state.code_hash.as_deref() }});
    Record::read(&record)?;
    Ok(record)
}

/// Digest of one block's ordered raw log set and attached readings.
///
/// # Errors
/// If canonical serialization fails.
pub fn log_set_digest(height: i64, hash: &str, logs: &[Log]) -> Result<String> {
    digest(&json!([height, hash, logs]))
}

fn bounded_reading(reading: &Reading) -> bool {
    match reading {
        Reading::Slots { words, code_hash } => {
            words.len() <= 3 && words.iter().all(|(k, v)| k.len() <= 66 && v.len() <= 66) && code_hash.as_ref().is_none_or(|s| s.len() <= 64)
        }
        Reading::BeaconImplementation { word, code_hash } => word.len() <= 66 && code_hash.as_ref().is_none_or(|s| s.len() <= 64),
    }
}

fn bounded_logs(blocks: &[BlockCapture]) -> bool {
    let mut count = 0;
    for block in blocks {
        count += block.logs.len();
        if count > MAX_LOGS
            || block.logs.len() > MAX_LOGS_PER_BLOCK
            || !hash(&block.hash)
            || !hex(&block.logs_digest, 64)
            || !bounded_reading(&block.closing)
            || block.logs.iter().any(|log| {
                !hash(&log.transaction)
                    || !log.emitter.strip_prefix("0x").is_some_and(|s| hex(s, 40))
                    || log.topics.len() > 4
                    || log.topics.iter().any(|topic| !hash(topic))
                    || log.data.len() > MAX_DATA_HEX
                    || !log.data.strip_prefix("0x").is_some_and(|s| s.len() % 2 == 0 && hex(s, s.len()))
                    || log.after.as_ref().is_some_and(|r| !bounded_reading(r))
            })
        {
            return false;
        }
    }
    true
}

/// Interpret one complete interval. The expected digest comes from the admitted evidence manifest.
///
/// Same-block intermediate values are kept in log order. Assurance is a block-time view, so
/// only the closing configuration is proposed at that time, even if it matches the opening.
/// An administrator or beacon change makes an explicit change proposal for review.
///
/// # Errors
/// Invalid identity, intervening gaps, a replaced block, ambiguous layout or inconsistent logs and state.
pub fn propose(replay: &dyn Replay, capture: &Capture, expected_digest: &str) -> Result<Proposals> {
    if replay.network() != capture.chain_id
        || !capture.chain_id.starts_with("eip155:")
        || !capture.address.strip_prefix("0x").is_some_and(|v| hex(v, 40))
        || capture.address == ZERO
        || capture.deployment_id.len() > 128
        || capture.opening_beacon_id.as_ref().is_some_and(|s| s.len() > 128)
        || capture.known_at.len() > 40
        || !hash(&capture.opening_hash)
        || !hex(replay.checkpoint(), 64)
    {
        return Err(Error::refused("proxy_identity_mismatch"));
    }
    if capture.opening_height < 0
        || capture.blocks.len() > MAX_BLOCKS
        || capture.opening_height.checked_add(i64::try_from(capture.blocks.len()).unwrap_or(i64::MAX)) != Some(capture.through)
    {
        return Err(Error::refused("proxy_history_gap"));
    }
    if !bounded_reading(&capture.opening) || !bounded_logs(&capture.blocks) {
        return Err(Error::refused("proxy_capture_limits"));
    }
    let value = serde_json::to_value(capture).map_err(|_| Error::refused("proxy_capture_malformed"))?;
    let actual = digest(&value)?;
    if expected_digest != actual {
        return Err(Error::refused("proxy_capture_digest_mismatch"));
    }
    let cut = instant(replay.cutoff())?;
    let captured_at = instant(&capture.known_at)?;
    if captured_at > cut {
        return Err(Error::refused("proxy_not_known_at_cutoff"));
    }
    let first = check_block(replay, capture.opening_height, &capture.opening_hash, None, captured_at)?;
    let mut current = state(&capture.opening)?;
    let provenance = digest(&json!([&actual, replay.checkpoint(), replay.cutoff()]))?;
    let evidence = format!("evidence.proxy.{}", &provenance[..32]);
    let initial = deployment(capture, &current, &first, replay.cutoff(), &evidence)?;
    let mut result = Proposals {
        chain_id: capture.chain_id.clone(),
        capture_digest: actual,
        checkpoint_digest: replay.checkpoint().into(),
        known_at: replay.cutoff().into(),
        address: capture.address.clone(),
        review_required: true,
        finalized_deployment: initial,
        finalized_changes: vec![],
        transitions: vec![],
    };
    let mut parent = first.hash;
    let mut parent_finalized = first.finalized;
    for (n, b) in capture.blocks.iter().enumerate() {
        if i64::try_from(n).ok().and_then(|n| capture.opening_height.checked_add(n + 1)) != Some(b.height) {
            return Err(Error::refused("proxy_history_gap"));
        }
        if log_set_digest(b.height, &b.hash, &b.logs)? != b.logs_digest {
            return Err(Error::refused("proxy_logs_digest_mismatch"));
        }
        let block = check_block(replay, b.height, &b.hash, Some(&parent), captured_at)?;
        if block.finalized && !parent_finalized {
            return Err(Error::refused("proxy_finality_conflict"));
        }
        apply_block(capture, b, &block, &mut current, &mut result, replay.cutoff(), &evidence)?;
        parent = block.hash;
        parent_finalized = block.finalized;
    }
    Ok(result)
}

/// Identify previously observed transitions whose block is no longer canonical.
/// A missing or halted replay is a refusal, never evidence of a reorg.
///
/// # Errors
/// A different chain, an unavailable replay block, or contradictory finalized history.
pub fn removed_transitions<'a>(replay: &dyn Replay, previous: &'a Proposals) -> Result<Vec<&'a Transition>> {
    if replay.network() != previous.chain_id || instant(replay.cutoff())? < instant(&previous.known_at)? {
        return Err(Error::refused("proxy_identity_mismatch"));
    }
    let mut removed = Vec::new();
    for row in &previous.transitions {
        let current = replay.block(row.height)?;
        if row.finalized && (!current.finalized || current.hash != row.block_hash) {
            return Err(Error::refused("finalized_proxy_history_conflict"));
        }
        if current.hash != row.block_hash {
            removed.push(row);
        }
    }
    Ok(removed)
}

fn apply_block(c: &Capture, b: &BlockCapture, block: &Replayed, current: &mut State, result: &mut Proposals, cutoff: &str, evidence: &str) -> Result<()> {
    let mut last: Option<(u32, &str)> = None;
    let mut transactions = HashSet::new();
    let (mut code_changed, mut admin_changed) = (false, false);
    for (ordinal, log) in (0..).zip(&b.logs) {
        if log.log_index != ordinal {
            return Err(Error::refused("proxy_log_gap"));
        }
        let new_transaction = last.is_none_or(|(tx, _)| log.transaction_index != tx);
        if last.is_some_and(|(tx, hash)| log.transaction_index < tx || !new_transaction && log.transaction != hash)
            || new_transaction && !transactions.insert(log.transaction.as_str())
        {
            return Err(Error::refused("log_order_conflict"));
        }
        last = Some((log.transaction_index, &log.transaction));
        if log.emitter != c.address {
            continue;
        }
        let Some(decoded) = event(log)? else {
            if let Some(after) = &log.after
                && &state(after)? != current
            {
                return Err(Error::refused("slot_change_without_event"));
            }
            continue;
        };
        let observed = state(log.after.as_ref().ok_or_else(|| Error::refused("event_without_slot_reading"))?)?;
        let (surface, old, target) = next(decoded, current, &observed)?;
        code_changed |= surface != "admin";
        admin_changed |= surface == "admin";
        *current = observed;
        result.transitions.push(Transition {
            deployment_id: c.deployment_id.clone(),
            height: b.height,
            block_hash: b.hash.clone(),
            transaction: log.transaction.clone(),
            log_index: log.log_index,
            surface,
            old_target: old,
            new_target: target,
            finalized: block.finalized,
        });
    }
    let closing = state(&b.closing)?;
    if !same_slots(&closing, current) || (current.beacon == ZERO && closing.code_hash != current.code_hash) {
        return Err(Error::refused("slot_change_without_event"));
    }
    // A proxy cannot explain a code change within its existing beacon. Require the
    // beacon's own capture before treating this interval as an unchanged one.
    if linked_beacon_code_changed(current, &closing) {
        return Err(Error::refused("beacon_history_required"));
    }
    *current = closing;
    if block.finalized {
        if code_changed {
            result.finalized_changes.push(change(c, block, cutoff, evidence, current, "implementation")?);
        }
        if admin_changed {
            result.finalized_changes.push(change(c, block, cutoff, evidence, current, "admin")?);
        }
    }
    Ok(())
}
