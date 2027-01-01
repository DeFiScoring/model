//! As-of cache over a key-value store. Outcomes are closed: hit, stale, miss,
//! error and not yet known. An error is never a miss, and neither becomes a
//! value. The key carries the as-of identity, so two answers for different
//! times cannot collide.
use crate::canonical::{canonical, digest, is_safe};
use crate::evidence::instant;
use crate::ledger::Status;
use crate::rational::Rat;
use crate::{Error, Result};
use serde_json::{Value, json};

/// A key-value store. A failure is text for the operator.
pub trait Store {
    /// The text under a key, or `None`.
    ///
    /// # Errors
    /// When the store does not answer.
    fn get(&self, key: &str) -> std::result::Result<Option<String>, String>;
    /// Stores a text.
    ///
    /// # Errors
    /// When the store does not accept it.
    fn put(&mut self, key: &str, text: &str) -> std::result::Result<(), String>;
}

/// What an entry is about.
#[derive(Clone, Copy, Debug)]
pub struct Id<'a> {
    /// The subject.
    pub subject_id: &'a str,
    /// The cohort that the answer belongs to.
    pub cohort: &'a str,
    /// The policy that it was made under.
    pub policy: &'a str,
}
impl Id<'_> {
    fn value(&self) -> Value {
        json!({"subject_id": self.subject_id, "cohort": self.cohort, "policy": self.policy})
    }
    /// The key in the store.
    ///
    /// # Errors
    /// Never for text.
    pub fn key(&self) -> Result<String> {
        digest(&self.value())
    }
}

/// Answer of the cache.
#[derive(Clone, Debug, PartialEq)]
pub enum Outcome {
    /// A reading that is still fresh.
    Hit(Value),
    /// The last known reading, too old to use.
    Stale(Value),
    /// Nothing is stored.
    Miss,
    /// The ledger learned it only after the moment that was asked about.
    NotYetKnown,
    /// `store_error` or `corrupt`. This is not a miss.
    Failed(&'static str),
}

fn time(reading: &Value, key: &str) -> Option<i64> {
    reading.get(key).and_then(Value::as_str).and_then(|s| instant(s).ok())
}

fn validate(reading: &Value) -> Result<(Status, i64, Option<i64>)> {
    let bad = |code| Err(Error::refused(code));
    let name = reading.get("status").and_then(Value::as_str).unwrap_or_default();
    let status = Status::stored(name).or((name == "stale").then_some(Status::Stale));
    let Some(status) = status else { return bad("bad_status") };
    if status.valued() {
        let Some(v) = reading.get("value").and_then(Value::as_str).and_then(|v| Rat::parse(v).ok()) else { return bad("bad_value") };
        if v.is_zero() != (status == Status::ObservedZero) {
            return bad("zero_status_mismatch");
        }
    } else if reading.get("value") != Some(&Value::Null) {
        return bad("failure_with_value");
    }
    let Some(known) = time(reading, "known_at") else { return bad("known_at_required") };
    let observed = time(reading, "observed_at");
    if status.valued() && observed.is_none() {
        return bad("observed_at_required");
    }
    if reading.get("observed_at").is_some() && observed.is_none() {
        return bad("bad_observed_at");
    }
    if observed.is_some_and(|o| o > known) {
        return bad("time_order");
    }
    Ok((status, known, observed))
}

/// Stores a reading. `now` is the present moment.
///
/// # Errors
/// The reason why it was not stored.
pub fn put(store: &mut impl Store, id: &Id<'_>, reading: &Value, now: &str, fresh_seconds: u32, failure_seconds: u32) -> Result<()> {
    let (status, known, observed) = validate(reading)?;
    let now = instant(now)?;
    if known > now {
        return Err(Error::refused("time_order"));
    }
    // A value ages from when it was observed. Caching it again does not renew it.
    let fresh_until = match observed {
        Some(o) if status.valued() => o + 1000 * i64::from(fresh_seconds),
        _ => now + 1000 * i64::from(fresh_seconds.min(failure_seconds)),
    };
    let entry = json!({"v": 1, "id": canonical(&id.value())?, "reading": reading, "fresh_until": fresh_until});
    let text = canonical(&json!({"seal": digest(&entry)?, "entry": entry}))?;
    store.put(&id.key()?, &text).map_err(|why| Error::refused("store_error").with(why))
}

/// Asks for a reading as it was known at `as_of`. `now` is the present moment.
///
/// # Errors
/// On malformed times or a query later than `now`.
pub fn get(store: &impl Store, id: &Id<'_>, now: &str, as_of: &str) -> Result<Outcome> {
    let (now, as_of) = (instant(now)?, instant(as_of)?);
    if as_of > now {
        return Err(Error::refused("as_of_after_now"));
    }
    let text = match store.get(&id.key()?) {
        Err(_) => return Ok(Outcome::Failed("store_error")),
        Ok(None) => return Ok(Outcome::Miss),
        Ok(Some(t)) => t,
    };
    let entry = serde_json::from_str::<Value>(&text).ok().and_then(|b| {
        let entry = b.get("entry")?;
        let sealed = digest(entry).ok()? == b.get("seal")?.as_str()?;
        let ours = entry.get("id")?.as_str()? == canonical(&id.value()).ok()?;
        let until = entry.get("fresh_until")?.as_i64().filter(|t| is_safe(*t))?;
        let reading = entry.get("reading")?;
        if !sealed || !ours || entry.get("v")?.as_u64() != Some(1) {
            return None;
        }
        let (_, known, _) = validate(reading).ok()?;
        Some((reading.clone(), known, until))
    });
    Ok(match entry {
        Some((reading, known, until)) => {
            if known > as_of {
                Outcome::NotYetKnown
            } else if now >= until {
                Outcome::Stale(reading)
            } else {
                Outcome::Hit(reading)
            }
        }
        _ => Outcome::Failed("corrupt"),
    })
}
