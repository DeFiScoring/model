//! Turns one verified decision into at most one effect, and remembers it (#47).
//!
//! The records live in the broker's anchor file, for three reasons: they commit
//! in the same transaction as the halt, the epoch and the revocations; a backup
//! never contains them, so a restore cannot make a used decision fresh; and
//! there is no second store that could disagree.
//!
//! ```text
//! begin   verify, consume, record 'started'          one transaction
//! check   immediately before the effect              still allowed?
//! effect  outside any transaction
//! finish  record 'done', 'not_done' or 'unknown'     one transaction
//! ```
//!
//! A crash after begin leaves `started`. Nothing repeats the effect: somebody
//! finds out what happened (`reconcile`), or a person states it (`resolve`).
use crate::broker::map;
use crate::fault::{Fault, Result, error};
use crate::side_files::random_hex;
use crate::store::{Authority, Chain, Meta, NORMAL, URGENT};
use dsi_contracts::digest;
use dsi_contracts::error::{DsiError, Kind};
use dsi_contracts::time::utc_text;
use dsi_policy::approval::Expected;
use dsi_policy::decision::{Accepted, Context as Checked, Reject, Request, check_decision};
use dsi_policy::policy::Policy;
use dsi_policy::shapes::hash;
use dsi_policy::shapes::{as_count, has_exact_keys, is_reason, strings};
use dsi_policy::signing::base64_exact;
use dsi_policy::trust::{Trust, scoped_purpose};
use serde_json::{Map, Value, json};
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;
use std::time::{Duration, Instant};

pub(crate) const DDL: &str = "
CREATE TABLE anchor.trust (id INTEGER PRIMARY KEY CHECK (id = 1), epoch INTEGER NOT NULL, digest TEXT NOT NULL);
CREATE TABLE anchor.operations (op_key TEXT NOT NULL, attempt INTEGER NOT NULL, decision_id TEXT NOT NULL UNIQUE, envelope_digest TEXT NOT NULL, operation TEXT NOT NULL, actor TEXT NOT NULL, reviewer TEXT NOT NULL,
    keyid TEXT NOT NULL, assurance TEXT NOT NULL, epoch INTEGER NOT NULL, ends INTEGER NOT NULL, state TEXT NOT NULL CHECK (state IN ('started','done','not_done','unknown')), token_hash TEXT NOT NULL, started_at INTEGER NOT NULL,
    deadline INTEGER NOT NULL, finished_at INTEGER, result_digest TEXT, code TEXT, conflict INTEGER NOT NULL DEFAULT 0, begin_audit TEXT NOT NULL, end_audit TEXT, PRIMARY KEY (op_key, attempt));
";
pub(crate) const SUBJECTS: &str = "CREATE TABLE anchor.operation_subjects (op_key TEXT NOT NULL, attempt INTEGER NOT NULL,
    subject_digest TEXT NOT NULL, PRIMARY KEY (op_key, attempt));";
/// The code of a record whose service has not asked who decided.
const UNASKED: &str = "authentication_missing";

fn refuse<T>(code: &'static str) -> Result<T> {
    Err(Fault::Deny(code))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
/// How far an operation got.
pub enum State {
    /// It began and nobody has said how it ended.
    Started,
    /// The effect happened.
    Done,
    /// The effect happened.
    NotDone,
    /// Nobody knows. A person or a probe has to say.
    Unknown,
}
impl State {
    /// The name in the store.
    pub const fn name(self) -> &'static str {
        match self {
            State::Started => "started",
            State::Done => "done",
            State::NotDone => "not_done",
            State::Unknown => "unknown",
        }
    }
    /// The state with this name.
    pub fn from_text(s: &str) -> Option<Self> {
        [State::Started, State::Done, State::NotDone, State::Unknown].into_iter().find(|x| x.name() == s)
    }
    fn open(self) -> bool {
        matches!(self, State::Started | State::Unknown)
    }
}

/// A refusal. `audit_id` is None when it could not be written down. It is still a refusal.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Refused {
    /// The reason.
    pub code: &'static str,
    /// The entry in the audit, if one could be written.
    pub audit_id: Option<String>,
}
/// Lets its holder act once. The token is stored only as a digest.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Ticket {
    /// Names the effect.
    pub op_key: String,
    /// The number of the attempt.
    pub attempt: i64,
    /// Proves that this process began it.
    pub token: String,
    /// The time by which it has to end.
    pub deadline: i64,
}
#[derive(Clone, Debug)]
/// The answer to the wish to begin.
pub enum Begun {
    /// The only answer that lets anybody act. One decision gives at most one.
    Started {
        /// Needed for every later step.
        ticket: Ticket,
        /// The decision that permits it.
        accepted: Box<Accepted>,
    },
    /// The effect happened before. It is not repeated.
    AlreadyDone {
        /// Names the effect.
        op_key: String,
        /// The digest of its result, if one was recorded.
        result_digest: Option<String>,
    },
    /// Another attempt is running.
    InProgress {
        /// Names the effect.
        op_key: String,
    },
    /// An earlier attempt has no known outcome.
    Unknown {
        /// Names the effect.
        op_key: String,
    },
}

/// The request fields that the caller of an operation of the authority itself supplies.
#[derive(Clone, Debug)]
pub struct Context {
    /// The purpose of the operation.
    pub purpose: String,
    /// Who acts.
    pub actor: String,
    /// The task.
    pub task_id: String,
    /// The issue.
    pub issue: i64,
    /// The repository.
    pub repo: String,
    /// The commit.
    pub revision: String,
    /// Everybody who worked on the subject. None of them may approve it.
    pub authors: Vec<String>,
}
impl Context {
    /// Reads an object with exactly these fields. None when one is missing, unknown or malformed.
    pub fn from_value(v: &Value) -> Option<Self> {
        if !has_exact_keys(v, &["purpose", "actor", "task_id", "issue", "repo", "revision", "authors"]) {
            return None;
        }
        let s = |k: &str| v[k].as_str().map(str::to_owned);
        let c = Self {
            purpose: s("purpose")?,
            actor: s("actor")?,
            task_id: s("task_id")?,
            issue: as_count(&v["issue"])?,
            repo: s("repo")?,
            revision: s("revision")?,
            authors: strings(&v["authors"])?.into_iter().map(str::to_owned).collect(),
        };
        // The same rules as for every request.
        c.request("authority_resume", "authority", "permission", &"0".repeat(64)).is_valid().then_some(c)
    }
    /// A request without a patch whose subject is also its input.
    pub fn request(&self, operation: &str, audience: &str, subject_kind: &str, subject: &str) -> Request {
        Request {
            operation: operation.to_owned(),
            audience: audience.to_owned(),
            purpose: self.purpose.clone(),
            actor: self.actor.clone(),
            task_id: self.task_id.clone(),
            issue: self.issue,
            repo: self.repo.clone(),
            revision: self.revision.clone(),
            input_digest: subject.to_owned(),
            patch_digest: None,
            subject_kind: subject_kind.to_owned(),
            subject_digest: subject.to_owned(),
            authors: self.authors.clone(),
        }
    }
}

/// An effect that the ledger may run.
pub trait Effect {
    /// Only effects inside this host or a simulation. A real external one is refused before the decision is used.
    fn external(&self) -> bool {
        false
    }
    /// The service has to check who decided. Until it calls [`Act::confirm`], the record says that it did not.
    fn asks(&self) -> bool {
        false
    }
    /// Causes the effect once.
    fn perform(&mut self, act: &Act) -> std::result::Result<Value, DsiError>;
    /// Tells after a failure what happened. `Done` and `NotDone` count; anything else is unknown.
    fn probe(&mut self) -> State {
        State::Unknown
    }
}
/// What an effect gets to work with.
pub struct Act<'a> {
    ledger: &'a Ledger<'a>,
    /// The running attempt.
    pub ticket: &'a Ticket,
    /// The decision that permits it.
    pub decision: &'a Value,
    ends: Instant,
}
impl Act<'_> {
    /// Ask immediately before the point of no return. An error means: do not act.
    pub fn check(&self) -> std::result::Result<(), DsiError> {
        self.ledger.check(self.ticket).map_or(Ok(()), |r| Err(error(r.code)))
    }
    /// The last question before the effect.
    pub fn confirm(&self) -> std::result::Result<(), DsiError> {
        self.ledger.confirm(self.ticket)
    }
    /// The same for every attempt at this effect.
    pub fn idempotency_key(&self) -> &str {
        &self.ticket.op_key
    }
    /// The time that is left. Zero means: stop.
    pub fn remaining(&self) -> Duration {
        self.ends.saturating_duration_since(Instant::now())
    }
}
/// How [`Ledger::run`] ended.
#[derive(Clone, Debug)]
pub enum Ran {
    /// A rule refused it. Nothing happened.
    Refused(Refused),
    /// Somebody else has this effect, or had it. Nothing ran.
    NotStarted(Begun),
    /// It ran.
    Ended {
        /// How it ended.
        state: State,
        /// Why it did not end as `done`.
        code: Option<String>,
        /// What the effect returned.
        result: Option<Value>,
        /// Names the effect.
        op_key: String,
        /// How strong the identity of the reviewer is.
        assurance: &'static str,
    },
}

#[derive(Clone, Debug)]
struct Row {
    op_key: String,
    attempt: i64,
    decision_id: String,
    operation: String,
    actor: String,
    reviewer: String,
    keyid: String,
    assurance: String,
    epoch: i64,
    ends: i64,
    state: State,
    token_hash: String,
    started_at: i64,
    deadline: i64,
    result_digest: Option<String>,
    code: Option<String>,
    conflict: bool,
    begin_audit: String,
    end_audit: Option<String>,
}
fn row(r: &rusqlite::Row) -> rusqlite::Result<Row> {
    let state: String = r.get("state")?;
    Ok(Row {
        op_key: r.get("op_key")?,
        attempt: r.get("attempt")?,
        decision_id: r.get("decision_id")?,
        operation: r.get("operation")?,
        actor: r.get("actor")?,
        reviewer: r.get("reviewer")?,
        keyid: r.get("keyid")?,
        assurance: r.get("assurance")?,
        epoch: r.get("epoch")?,
        ends: r.get("ends")?,
        // The table allows no other state. If one is there all the same, nobody knows what happened.
        state: State::from_text(&state).unwrap_or(State::Unknown),
        token_hash: r.get("token_hash")?,
        started_at: r.get("started_at")?,
        deadline: r.get("deadline")?,
        result_digest: r.get("result_digest")?,
        code: r.get("code")?,
        conflict: r.get::<_, i64>("conflict")? != 0,
        begin_audit: r.get("begin_audit")?,
        end_audit: r.get("end_audit")?,
    })
}

struct Outcome<'a> {
    result_digest: Option<&'a str>,
    code: Option<&'a str>,
    by: &'a str,
    /// Somebody else than the executor says so.
    found: bool,
}

/// The statement of an envelope that has been verified before. Null when it is no such thing.
pub(crate) fn statement(e: &Value) -> Value {
    e["payload"].as_str().and_then(base64_exact).and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or(Value::Null)
}

/// Gives each signed decision at most one effect.
pub struct Ledger<'a> {
    a: &'a Authority,
    trust: RefCell<Rc<Trust>>,
    max_backward_ms: i64,
}

impl<'a> Ledger<'a> {
    /// The first policy of a new authority is host configuration. Every later one needs [`Ledger::adopt_policy`].
    pub fn install(a: &'a Authority, trust: Trust) -> std::result::Result<Self, DsiError> {
        a.tx(NORMAL, |now, m| {
            if a.has_ledger("trust")? {
                return Err(Fault::Authority("trust_policy_exists"));
            }
            a.create_tables(DDL)?;
            a.create_tables(SUBJECTS)?;
            a.run("INSERT INTO anchor.trust VALUES (1, ?, ?)", &[&trust.epoch, &trust.digest])?;
            let at = now.unwrap_or(0).max(m.last_seen_ms);
            a.audit(json!({ "at": at, "event": "trust.install", "policy": trust.digest, "trust_epoch": trust.epoch, "code": "done" }))
        })?;
        Self::open(a, trust)
    }
    /// Opens the ledger with this policy, which has to be the adopted one.
    pub fn open(a: &'a Authority, trust: Trust) -> std::result::Result<Self, DsiError> {
        if !a.has_ledger("trust")? {
            return Err(error("trust_policy_missing"));
        }
        let l = Self { a, trust: RefCell::new(Rc::new(trust)), max_backward_ms: Policy::shipped().max_backward_ms };
        if !l.is_current()? {
            return Err(error("trust_policy_not_current"));
        }
        Ok(l)
    }
    /// The trust policy in force.
    pub fn trust(&self) -> Rc<Trust> {
        Rc::clone(&self.trust.borrow())
    }
    /// The store below.
    pub fn authority(&self) -> &Authority {
        self.a
    }
    /// False when another process has adopted a new policy. Whoever decides by [`Ledger::trust`] has to ask first: a key that
    /// the new policy withdraws still counts in the old one.
    pub fn is_current(&self) -> Result<bool> {
        let t = self.trust.borrow();
        self.a.exists("SELECT 1 FROM anchor.trust WHERE epoch = ? AND digest = ?", &[&t.epoch, &t.digest])
    }
}

type Revoked<'b> = &'b dyn Fn(&str, &str) -> Result<bool>;

impl<'a> Ledger<'a> {
    fn check_now(&self, envelope: &Value, request: &Request, now: i64, epoch: i64) -> Result<std::result::Result<Accepted, &'static str>> {
        let trust = self.trust();
        let revoked: Revoked = &|k, i| self.a.is_revoked(k, i);
        match check_decision(envelope, request, &Checked { trust: &trust, authority_epoch: epoch, now, revoked }) {
            Ok(a) => Ok(Ok(a)),
            Err(Reject::Code(c)) => Ok(Err(c)),
            Err(Reject::Unreadable(e)) => Err(e),
        }
    }
    /// For a restart or a clock reset, which the ledger cannot record because it is halted then.
    pub(crate) fn authority_problem(&self, envelope: &Value, request: &Request, now: i64, epoch: i64) -> Result<Option<&'static str>> {
        if !self.is_current()? {
            return Ok(Some("approver_not_authorized"));
        }
        Ok(self.check_now(envelope, request, now, epoch)?.err().map(|_| "approval_mismatch"))
    }

    /// One transaction. A refusal rolls back, then is audited by itself. The clock never runs backwards for a decision.
    fn tx<T>(&self, event: &str, fields: &Map<String, Value>, mut f: impl FnMut(i64, &Meta) -> Result<T>) -> std::result::Result<T, Refused> {
        let run = self.a.tx(NORMAL, |now, m| {
            let Some(now) = now.filter(|n| *n >= m.last_seen_ms - self.max_backward_ms) else {
                return refuse("clock_invalid");
            };
            self.a.observe_time(now)?;
            f(now.max(m.last_seen_ms), m)
        });
        let code = match run {
            Ok(x) => return Ok(x),
            Err(Fault::Deny(c) | Fault::Authority(c @ ("halted" | "authority_busy"))) => c,
            Err(_) => "authority_unavailable",
        };
        let entry = |at: i64| {
            let mut e = fields.clone();
            e.extend([("at".to_owned(), at.into()), ("event".to_owned(), event.into()), ("code".to_owned(), code.into())]);
            Value::Object(e)
        };
        let written = self.a.tx(NORMAL, |now, m| {
            let now = now.filter(|_| code != "clock_invalid");
            if let Some(t) = now {
                self.a.observe_time(t)?;
            }
            self.a.audit(entry(now.unwrap_or(0).max(m.last_seen_ms)))
        });
        let audit_id = match written {
            Ok(id) => id,
            Err(e) => {
                // Otherwise nothing can be recorded. It is still a refusal.
                if code == "halted" || e.code() == "halted" {
                    self.a.note_refusal(entry(0));
                }
                None
            }
        };
        Err(Refused { code, audit_id })
    }
    /// Only registered names and digests reach the audit.
    fn fields(r: Option<&Request>) -> Map<String, Value> {
        map(match r.filter(|r| r.is_valid()) {
            Some(r) => json!({ "operation": r.operation, "op": r.operation_key(), "task": hash(&r.task_id) }),
            None => json!({ "operation": null, "op": null, "task": null }),
        })
    }
    fn last(&self, op_key: &str) -> Result<Option<Row>> {
        self.a.get("SELECT * FROM anchor.operations WHERE op_key = ? ORDER BY attempt DESC LIMIT 1", &[&op_key], row)
    }
    /// Who wrote for this task according to the broker, on top of what the caller says.
    fn with_writers(&self, r: &Request) -> Result<Request> {
        let mut r = r.clone();
        for w in self.a.all("SELECT actor FROM duties WHERE task_id = ? AND duty = 'write'", &[&r.task_id], |x| x.get::<_, String>(0))? {
            if !r.authors.contains(&w) {
                r.authors.push(w);
            }
        }
        Ok(r)
    }

    fn begin_in(&self, envelope: &Value, request: Option<&Request>, now: i64, m: &Meta) -> Result<Begun> {
        if m.halted {
            return refuse("halted");
        }
        if !self.is_current()? {
            return refuse("trust_policy_changed");
        }
        let Some(request) = request.filter(|r| r.is_valid()) else {
            return refuse("request_malformed");
        };
        if scoped_purpose(&request.operation).is_some() && self.a.is_revoked("record-digest", &request.subject_digest)? {
            return refuse("decision_revoked");
        }
        let accepted = match self.check_now(envelope, &self.with_writers(request)?, now, m.epoch)? {
            Ok(a) => a,
            Err(code) => return refuse(code),
        };
        let op_key = request.operation_key();
        let last = self.last(&op_key)?;
        // A second delivery learns the state. It never runs the effect.
        match last.as_ref().map(|l| l.state) {
            Some(State::Done) => return Ok(Begun::AlreadyDone { op_key, result_digest: last.and_then(|l| l.result_digest) }),
            Some(State::Unknown) => return Ok(Begun::Unknown { op_key }),
            Some(State::Started) => return Ok(Begun::InProgress { op_key }),
            Some(State::NotDone) | None => {}
        }
        let id = accepted.decision_id();
        if self.a.exists("SELECT 1 FROM anchor.operations WHERE decision_id = ?", &[&id])?
            || self.a.exists("SELECT 1 FROM approvals_used WHERE approval_id = ?", &[&id])?
        {
            return refuse("decision_used");
        }
        let token = random_hex(32)?;
        let attempt = last.map_or(0, |l| l.attempt) + 1;
        let ends = accepted.expires_at();
        let trust = self.trust();
        let max_run = trust.limit(&request.operation).map_or(0, |l| l.max_run_ms);
        let deadline = (now + max_run).min(ends);
        let envelope_digest = digest(envelope)?;
        let mut e = Self::fields(Some(request));
        e.extend(map(json!({
            "at": now, "event": "operation.begin", "attempt": attempt, "actor": request.actor, "reviewer": accepted.reviewer(),
            "decision": hash(id), "envelope": envelope_digest, "assurance": accepted.assurance, "code": "allowed",
        })));
        let audit = self.a.audit(Value::Object(e))?;
        self.a.run(
            "INSERT INTO anchor.operations (op_key, attempt, decision_id, envelope_digest, operation, actor, reviewer, keyid, assurance, epoch, ends, state, token_hash, started_at, deadline, begin_audit) VALUES (?,?,?,?,?,?,?,?,?,?,?,'started',?,?,?,?)",
            &[
                &op_key, &attempt, &id, &envelope_digest, &request.operation, &request.actor, &accepted.reviewer(), &accepted.keyid, &accepted.assurance,
                &m.epoch, &ends, &hash(&token), &now, &deadline, &audit,
            ],
        )?;
        if scoped_purpose(&request.operation).is_some() {
            // Older anchors get the table on their next scoped begin. Existing tickets cannot acquire a subject retroactively.
            if !self.a.has_ledger("operation_subjects")? {
                self.a.create_tables(SUBJECTS)?;
            }
            self.a.run("INSERT INTO anchor.operation_subjects VALUES (?, ?, ?)", &[&op_key, &attempt, &request.subject_digest])?;
        }
        Ok(Begun::Started { ticket: Ticket { op_key, attempt, token, deadline }, accepted: Box::new(accepted) })
    }

    /// Verifies and consumes. With `asks` the record counts as unauthenticated until [`Ledger::confirm`].
    /// A request that is None was malformed, and that refusal is audited too.
    pub fn begin(&self, envelope: &Value, request: Option<&Request>, asks: bool) -> std::result::Result<Begun, Refused> {
        self.tx("operation.begin", &Self::fields(request), |now, m| {
            let b = self.begin_in(envelope, request, now, m)?;
            let confirm = asks || request.is_some_and(|r| scoped_purpose(&r.operation).is_some());
            if let (Begun::Started { ticket: t, .. }, true) = (&b, confirm) {
                self.a.run("UPDATE anchor.operations SET code = ? WHERE op_key = ? AND attempt = ?", &[&UNASKED, &t.op_key, &t.attempt])?;
            }
            Ok(b)
        })
    }

    /// Whether this decision would count now. Uses nothing up and records nothing, so it permits no effect.
    pub fn verify(&self, envelope: &Value, request: Option<&Request>) -> std::result::Result<Accepted, &'static str> {
        self.look(request, |r, now, epoch| {
            let checked = self.check_now(envelope, r, now, epoch)?;
            if checked.is_ok() && scoped_purpose(&r.operation).is_some() && self.a.is_revoked("record-digest", &r.subject_digest)? {
                return Ok(Err("decision_revoked"));
            }
            Ok(checked)
        })
    }
    /// Whether somebody objected to this. Unlike an approval, a signed `deny` does not end with its lifetime, a stop or a
    /// restart: otherwise a stop would remove the objection, and the next approval would count alone. Everything else is
    /// checked as of now. It can only hold something back, so no other outcome gets through here.
    pub fn objection(&self, envelope: &Value, request: Option<&Request>) -> std::result::Result<Accepted, &'static str> {
        self.look(request, |r, now, epoch| {
            // Not verified yet. Whatever these say, the statement is accepted only if its signature covers them.
            let s = statement(envelope);
            let then = s["authority_epoch"].as_i64().filter(|e| *e <= epoch).unwrap_or(epoch);
            let last = s["decision"]["expires_at"].as_str().and_then(dsi_contracts::time::utc_millis).map_or(now, |end| now.min(end.saturating_sub(1)));
            let found = self.check_now(envelope, r, last, then)?;
            Ok(found.and_then(|a| if a.decision()["outcome"] == "deny" { Ok(a) } else { Err("not_allowed") }))
        })
    }
    /// Whether this reviewer can still decide about anything, for whoever asks one for a review: registered, not
    /// withdrawn under any name, and with a key that counts now. None if so. It says nothing about a decision that is
    /// already there: [`Ledger::verify`] and [`Ledger::standing`] do.
    pub fn reviewer_problem(&self, id: &str) -> Option<&'static str> {
        let found = self.now(|now, _| {
            let trust = self.trust();
            let Some(who) = trust.principal(id) else { return Ok(Err("reviewer_unknown")) };
            if !who.active || self.any_revoked(id)? {
                return Ok(Err("reviewer_withdrawn"));
            }
            for (keyid, key) in trust.keys_for(id, now) {
                if !self.a.is_revoked("signing-key", keyid)? && !self.a.is_revoked("actor", &key.issuer)? {
                    return Ok(Ok(()));
                }
            }
            Ok(Err("key_withdrawn"))
        });
        found.err()
    }
    fn look(
        &self,
        request: Option<&Request>,
        check: impl Fn(&Request, i64, i64) -> Result<std::result::Result<Accepted, &'static str>>,
    ) -> std::result::Result<Accepted, &'static str> {
        self.now(|now, epoch| match request.filter(|r| r.is_valid()) {
            Some(r) => check(&self.with_writers(r)?, now, epoch),
            None => refuse("request_malformed"),
        })
    }
    /// Reads at one moment, while nothing is halted and the policy is current.
    fn now<T>(&self, check: impl Fn(i64, i64) -> Result<std::result::Result<T, &'static str>>) -> std::result::Result<T, &'static str> {
        if self.a.stopping() {
            return Err("halted");
        }
        let asked = self.a.read(|| {
            let m = self.a.same_moment()?;
            if m.halted {
                return refuse("halted");
            }
            if !self.is_current()? {
                return refuse("trust_policy_changed");
            }
            let Some(now) = self.a.now().filter(|n| *n >= m.last_seen_ms - self.max_backward_ms) else {
                return refuse("clock_invalid");
            };
            check(now.max(m.last_seen_ms), m.epoch)
        });
        match asked {
            Ok(r) => r,
            Err(Fault::Deny(c)) => Err(c),
            Err(_) => Err("authority_unavailable"),
        }
    }

    fn of_ticket(&self, t: &Ticket) -> Result<Option<Row>> {
        let r = self.a.get("SELECT * FROM anchor.operations WHERE op_key = ? AND attempt = ?", &[&t.op_key, &t.attempt], row)?;
        Ok(r.filter(|r| r.token_hash == hash(&t.token)))
    }
    /// Why a started operation may no longer have its effect, or None.
    fn lost(&self, r: &Row, now: i64, epoch: i64) -> Result<Option<&'static str>> {
        if r.state != State::Started {
            return Ok(Some("operation_not_started"));
        }
        if r.epoch != epoch {
            return Ok(Some("authority_epoch_changed"));
        }
        if !self.is_current()? {
            return Ok(Some("trust_policy_changed"));
        }
        if now >= r.deadline {
            return Ok(Some("operation_deadline"));
        }
        if let Some(why) = self.withdrawn(r)? {
            return Ok(Some(why));
        }
        if scoped_purpose(&r.operation).is_some() {
            let Some(digest) = self.ticket_subject(r)? else {
                return Ok(Some("authentication_missing"));
            };
            if self.a.is_revoked("record-digest", &digest)? {
                return Ok(Some("decision_revoked"));
            }
        }
        Ok(self.any_revoked(&r.actor)?.then_some("actor_withdrawn"))
    }
    fn ticket_subject(&self, r: &Row) -> Result<Option<String>> {
        if !self.a.has_ledger("operation_subjects")? {
            return Ok(None);
        }
        self.a.get("SELECT subject_digest FROM anchor.operation_subjects WHERE op_key = ? AND attempt = ?", &[&r.op_key, &r.attempt], |row| row.get(0))
    }
    fn any_revoked(&self, id: &str) -> Result<bool> {
        for n in self.trust().aliases_of(id) {
            if self.a.is_revoked("actor", &n)? {
                return Ok(true);
            }
        }
        Ok(false)
    }
    /// Whether the signature behind a record has been withdrawn, by revocation or by a newer trust policy.
    fn withdrawn(&self, r: &Row) -> Result<Option<&'static str>> {
        let trust = self.trust();
        let Some(key) = trust.key_of(&r.keyid).filter(|k| k.active) else {
            return Ok(Some("key_withdrawn"));
        };
        if self.a.is_revoked("signing-key", &r.keyid)? || self.a.is_revoked("actor", &key.issuer)? {
            return Ok(Some("key_withdrawn"));
        }
        if !trust.principal(&r.reviewer).is_some_and(|p| p.active) || self.any_revoked(&r.reviewer)? {
            return Ok(Some("reviewer_withdrawn"));
        }
        Ok(self.a.is_revoked("approval", &r.decision_id)?.then_some("decision_revoked"))
    }
    /// For a decision that others rely on later, such as a rights grant: None while it is recorded as done and nobody
    /// has withdrawn it. Uses nothing up. The executor who recorded it does not matter any more.
    pub fn standing(&self, request: Option<&Request>) -> Option<&'static str> {
        if let Some(r) = request.filter(|r| r.is_valid() && scoped_purpose(&r.operation).is_some()) {
            return self
                .now(|now, epoch| {
                    let Some(row) = self.last(&r.operation_key())?.filter(|row| row.state == State::Done && !row.conflict) else {
                        return refuse("not_recorded");
                    };
                    if row.actor != r.actor {
                        return refuse("wrong_actor");
                    }
                    if let Some(reason) = self.withdrawn(&row)? {
                        return refuse(reason);
                    }
                    if self.a.is_revoked("record-digest", &r.subject_digest)? {
                        return refuse("decision_revoked");
                    }
                    if row.epoch != epoch {
                        return refuse("authority_epoch_changed");
                    }
                    let trust = self.trust();
                    if !trust.principal(&row.actor).is_some_and(|p| p.active) || self.any_revoked(&row.actor)? {
                        return refuse("actor_withdrawn");
                    }
                    let Some(limit) = trust.limit(&r.operation) else {
                        return refuse("operation_not_enabled");
                    };
                    if !limit.purposes.contains(&r.purpose) {
                        return refuse("wrong_purpose");
                    }
                    if !trust.principal(&row.reviewer).is_some_and(|p| p.roles.iter().any(|role| limit.reviewer_roles.contains(role))) {
                        return refuse("reviewer_not_allowed");
                    }
                    let Some(key) = trust.key_of(&row.keyid).filter(|k| k.from <= now && now < k.to) else {
                        return refuse("key_outside_window");
                    };
                    if !trust.issuer(&key.issuer).is_some_and(|issuer| issuer.audiences.contains(&r.audience) && issuer.principals.contains(&row.reviewer)) {
                        return refuse("issuer_not_allowed");
                    }
                    if now >= row.ends {
                        return refuse("decision_expired");
                    }
                    Ok(Ok(()))
                })
                .err();
        }
        if self.a.stopping() {
            return Some("halted");
        }
        let asked = self.a.read(|| {
            if self.a.same_moment()?.halted {
                return Ok(Some("halted"));
            }
            if !self.is_current()? {
                return Ok(Some("trust_policy_changed"));
            }
            let r = match request.filter(|r| r.is_valid()) {
                Some(r) => self.last(&r.operation_key())?,
                None => None,
            };
            match r.filter(|r| r.state == State::Done && !r.conflict) {
                Some(r) => self.withdrawn(&r),
                None => Ok(Some("not_recorded")),
            }
        });
        asked.unwrap_or(Some("authority_unavailable"))
    }

    /// None while the effect may still happen. Call it immediately before the point of no return.
    pub fn check(&self, t: &Ticket) -> Option<Refused> {
        let out = self.tx("operation.check", &Map::new(), |now, m| {
            let Some(r) = self.of_ticket(t)? else {
                return refuse("operation_unknown");
            };
            if m.halted {
                return refuse("halted");
            }
            self.lost(&r, now, m.epoch)?.map_or(Ok(()), refuse)
        });
        out.err()
    }

    /// Recording what happened needs no authority: it works while halted and with a wrong clock. None means that the
    /// executor may still be about to act.
    fn record(&self, op_key: &str, attempt: i64, mut state: State, o: &Outcome, now: Option<i64>, m: &Meta) -> Result<Option<State>> {
        let at = now.unwrap_or(0).max(m.last_seen_ms);
        let Some(cur) = self.a.get("SELECT * FROM anchor.operations WHERE op_key = ? AND attempt = ?", &[&op_key, &attempt], row)? else {
            return refuse("operation_unknown");
        };
        if cur.state == State::Done || cur.state == state {
            return Ok(Some(cur.state));
        }
        // The service has not asked who decided, or nobody knows that it did. Even if the effect is there, it must never
        // count as signed. Somebody has to remove it and record `not_done`. The mark stays then, for a service that
        // stores something late.
        let unasked = cur.code.as_deref() == Some(UNASKED);
        if unasked && state == State::Done {
            state = State::Unknown;
        }
        if cur.state == state {
            return Ok(Some(state));
        }
        // Before the deadline the executor may still be about to act, so nobody else may say that it did not.
        if o.found && state == State::NotDone && cur.state == State::Started && at < cur.deadline {
            return Ok(None);
        }
        // The effect did happen although somebody had recorded that it did not.
        let conflict = cur.state == State::NotDone;
        let code = if unasked && state == State::Unknown { UNASKED } else { o.code.unwrap_or(state.name()) };
        let audit = self.a.audit(json!({
            "at": at, "event": if conflict { "operation.conflict" } else { "operation.end" }, "op": op_key, "attempt": attempt, "state": state.name(),
            "by": o.by, "result": o.result_digest, "code": code,
        }))?;
        let kept = if unasked { Some(UNASKED) } else { o.code };
        self.a.run(
            "UPDATE anchor.operations SET state = ?, finished_at = ?, result_digest = ?, code = ?, conflict = MAX(conflict, ?), end_audit = ? WHERE op_key = ? AND attempt = ?",
            &[&state.name(), &at, &o.result_digest, &kept, &conflict, &audit, &op_key, &attempt],
        )?;
        Ok(Some(state))
    }
    /// Gives the recorded state. On an error the record still says `started`.
    pub fn finish(&self, t: &Ticket, state: State, result_digest: Option<&str>, code: Option<&str>) -> std::result::Result<State, DsiError> {
        let bad_digest = result_digest.is_some_and(|d| !dsi_policy::shapes::is_digest(d));
        if state == State::Started || bad_digest || code.is_some_and(|c| !is_reason(c)) {
            return Err(DsiError::new(Kind::Usage, "operation_state"));
        }
        let Some(r) = self.of_ticket(t)? else {
            return Err(error("operation_unknown"));
        };
        if state != State::Done && r.state != State::Started {
            return Ok(r.state);
        }
        let o = Outcome { result_digest: result_digest.filter(|_| state == State::Done), code, by: "executor", found: false };
        let recorded = self.a.tx(URGENT, |now, m| self.record(&r.op_key, r.attempt, state, &o, now, m))?;
        Ok(recorded.unwrap_or(r.state))
    }
    /// The service has asked who decided. Once somebody has recorded how it ended, the service is too late and must not
    /// store anything.
    pub fn confirm(&self, t: &Ticket) -> std::result::Result<(), DsiError> {
        self.a.tx(URGENT, |now, m| {
            let Some(r) = self.of_ticket(t)?.filter(|r| r.state == State::Started) else {
                return refuse("operation_not_started");
            };
            if scoped_purpose(&r.operation).is_some() {
                if m.halted || self.a.stopping() {
                    return refuse("halted");
                }
                let Some(now) = now.filter(|n| *n >= m.last_seen_ms - self.max_backward_ms) else {
                    return refuse("clock_invalid");
                };
                if let Some(reason) = self.lost(&r, now.max(m.last_seen_ms), m.epoch)? {
                    return refuse(reason);
                }
                self.a.observe_time(now)?;
            }
            self.a.run("UPDATE anchor.operations SET code = NULL WHERE op_key = ? AND attempt = ?", &[&r.op_key, &r.attempt])?;
            Ok(())
        })?;
        Ok(())
    }

    /// The whole flow for an effect inside this process.
    pub fn run(&self, envelope: &Value, request: Option<&Request>, effect: &mut dyn Effect) -> Ran {
        if effect.external() {
            return Ran::Refused(Refused { code: "real_effect_not_authorized", audit_id: None });
        }
        let (t, accepted) = match self.begin(envelope, request, effect.asks()) {
            Err(r) => return Ran::Refused(r),
            Ok(Begun::Started { ticket, accepted }) => (ticket, accepted),
            Ok(other) => return Ran::NotStarted(other),
        };
        let ended = |state, code: Option<&str>, result| Ran::Ended {
            state,
            code: code.map(str::to_owned),
            result,
            op_key: t.op_key.clone(),
            assurance: accepted.assurance,
        };
        // The store can be busy for a while. That is no refusal, and giving up would use up the approval for nothing.
        let busy = "authority_busy";
        if let Some(why) = self.insist(&t, || self.check(&t), |r| r.as_ref().is_some_and(|r| r.code == busy)) {
            return match self.finish(&t, State::NotDone, None, Some(why.code)) {
                Ok(_) => ended(State::NotDone, Some(why.code), None),
                Err(_) => ended(State::Unknown, Some("outcome_not_recorded"), None),
            };
        }
        let act = Act { ledger: self, ticket: &t, decision: accepted.decision(), ends: Instant::now() + self.left(&t) };
        let (mut state, mut code, mut result) = match effect.perform(&act) {
            Ok(v) => (State::Done, None, Some(v)),
            Err(e) => {
                let found = effect.probe();
                let state = if matches!(found, State::Done | State::NotDone) { found } else { State::Unknown };
                (state, Some(if is_reason(&e.code) { e.code } else { "effect_failed".to_owned() }), None)
            }
        };
        let result_digest = result.as_ref().and_then(|v| digest(v).ok());
        let recorded = self.insist(&t, || self.finish(&t, state, result_digest.as_deref(), code.as_deref()), |r| r.as_ref().is_err_and(|e| e.code == busy));
        match recorded {
            Err(_) => return ended(State::Unknown, Some("outcome_not_recorded"), None),
            Ok(State::Unknown) if state == State::Done => (state, code, result) = (State::Unknown, Some(UNASKED.to_owned()), None),
            Ok(_) => {}
        }
        ended(state, code.as_deref(), result.take())
    }

    fn left(&self, t: &Ticket) -> Duration {
        Duration::from_millis(self.a.meta().map_or(0, |m| t.deadline - m.last_seen_ms).max(0).unsigned_abs())
    }
    /// Asks again while the store is busy, until the time of the operation is over.
    fn insist<T>(&self, t: &Ticket, mut ask: impl FnMut() -> T, busy: impl Fn(&T) -> bool) -> T {
        let ends = Instant::now() + self.left(t);
        loop {
            let answer = ask();
            if !busy(&answer) || Instant::now() >= ends {
                return answer;
            }
        }
    }

    /// After a crash or a lost reply: records what a probe of the target has found. Never repeats the effect. None means
    /// that it is too early to say `not_done`.
    pub fn reconcile(&self, op_key: &str, found: State, by: &str) -> std::result::Result<Option<State>, DsiError> {
        let Some(r) = self.last(op_key)? else {
            return Err(error("operation_unknown"));
        };
        if !r.state.open() || !matches!(found, State::Done | State::NotDone) {
            return Ok(Some(r.state));
        }
        let by = hash(by);
        let o = Outcome { result_digest: None, code: Some("reconciled"), by: &by, found: true };
        Ok(self.a.tx(URGENT, |now, m| self.record(&r.op_key, r.attempt, found, &o, now, m))?)
    }

    /// What a person signs to state the outcome of an operation that nobody can probe. It names the attempt: a later one
    /// can have ended differently.
    pub fn resolution(&self, op_key: &str, state: State, c: &Context) -> Result<Request> {
        let attempt = self.last(op_key)?.map_or(0, |r| r.attempt);
        let v = json!({ "schema": "dsi.operation-resolution.v2", "op_key": op_key, "attempt": attempt, "state": state.name() });
        Ok(c.request("operation_resolve", "authority", "receipt", &digest(&v)?))
    }
    /// Both records change in one transaction, so a crash leaves no half-used statement.
    pub fn resolve(&self, op_key: &str, state: State, envelope: &Value, c: &Context) -> std::result::Result<State, Refused> {
        let request = self.resolution(op_key, state, c).map_err(|e| Refused { code: e.code(), audit_id: None })?;
        self.tx("operation.resolve", &Self::fields(Some(&request)), |now, m| {
            let r = self.last(op_key)?.filter(|r| r.state.open() && matches!(state, State::Done | State::NotDone));
            // Another attempt can have begun since the request was built.
            let Some(r) = r.filter(|_| self.resolution(op_key, state, c).is_ok_and(|x| x.input_digest == request.input_digest)) else {
                return refuse("operation_not_open");
            };
            // Whoever ran the operation does not also certify how it ended.
            let mut request = request.clone();
            if !request.authors.contains(&r.actor) {
                request.authors.push(r.actor.clone());
            }
            let Begun::Started { ticket: t, accepted } = self.begin_in(envelope, Some(&request), now, m)? else {
                return refuse("operation_not_open");
            };
            let o = Outcome { result_digest: None, code: Some("resolved_by_person"), by: accepted.reviewer(), found: true };
            match self.record(&r.op_key, r.attempt, state, &o, Some(now), m)? {
                None => return refuse("operation_still_running"),
                Some(s) if s != state => return refuse(UNASKED),
                Some(_) => {}
            }
            self.own_done(&t, now, m)?;
            Ok(state)
        })
    }
    /// The ledger itself was the effect.
    fn own_done(&self, t: &Ticket, now: i64, m: &Meta) -> Result<()> {
        let o = Outcome { result_digest: None, code: None, by: "ledger", found: false };
        self.record(&t.op_key, t.attempt, State::Done, &o, Some(now), m).map(|_| ())
    }

    /// The request that a person signs under the policy in force to replace it.
    pub fn policy_update(next: &Trust, c: &Context) -> Request {
        c.request("trust_policy_update", "authority", "contract", &next.digest)
    }
    /// Adding trust needs a signature. Removing it does not: a revocation works at once.
    pub fn adopt_policy(&self, next: Trust, envelope: &Value, c: &Context) -> std::result::Result<(), Refused> {
        let request = Self::policy_update(&next, c);
        self.tx("trust.update", &map(json!({ "policy": next.digest })), |now, m| {
            if next.epoch != self.trust().epoch + 1 {
                return refuse("trust_epoch_not_next");
            }
            // Never recorded before, so any other answer means that somebody else has this update.
            let Begun::Started { ticket: t, accepted } = self.begin_in(envelope, Some(&request), now, m)? else {
                return refuse("trust_policy_changed");
            };
            self.a.run("UPDATE anchor.trust SET epoch = ?, digest = ?", &[&next.epoch, &next.digest])?;
            self.a.audit(json!({
                "at": now, "event": "trust.update", "policy": next.digest, "trust_epoch": next.epoch, "reviewer": accepted.reviewer(), "code": "done",
            }))?;
            self.own_done(&t, now, m)
        })?;
        *self.trust.borrow_mut() = Rc::new(next);
        Ok(())
    }

    /// Why the broker must not take this envelope as an approval, or None. It has to be the one of an operation that the
    /// ledger has started and that may still have its effect.
    pub(crate) fn approval_problem(&self, e: &Value, x: Expected, permission: &Value, now: i64, epoch: i64) -> Result<Option<&'static str>> {
        let Ok(d) = digest(e) else { return Ok(Some("approval_malformed")) };
        let Some(r) = self.a.get("SELECT * FROM anchor.operations WHERE envelope_digest = ?", &[&d], row)? else {
            return Ok(Some("approval_mismatch"));
        };
        if let Some(why) = self.lost(&r, now, epoch)? {
            return Ok(Some(if why == "operation_deadline" { "approval_expired" } else { "approval_mismatch" }));
        }
        let s = statement(e);
        let same = s["operation"] == x.operation
            && s["actor"].as_str() == x.actor
            && s["task_id"] == permission["task_id"]
            && s["purpose"] == permission["purpose"]
            && s["decision"]["subject"]["kind"] == x.subject_kind
            && s["decision"]["subject"]["digest"] == x.binding;
        Ok((!same).then_some("approval_mismatch"))
    }

    /// What is recorded for an operation, without using a decision. For a caller that lost the first reply.
    pub fn outcome(&self, op_key: &str) -> Result<Option<(State, i64)>> {
        self.a.read(|| Ok(self.last(op_key)?.map(|r| (r.state, r.attempt))))
    }

    /// For an operator. Digests, codes and registered names only.
    pub fn report(&self) -> Result<Value> {
        let mut out = self.a.read(|| {
            let m = self.a.meta()?;
            let trust = self.trust();
            let rows = self.a.all("SELECT * FROM anchor.operations ORDER BY started_at, op_key, attempt", &[], row)?;
            let mut counts = BTreeMap::from([("started", 0), ("done", 0), ("not_done", 0), ("unknown", 0)]);
            let (mut open, mut doubtful) = (vec![], vec![]);
            for r in &rows {
                *counts.entry(r.state.name()).or_default() += 1;
                if r.state.open() || r.conflict {
                    let next = if r.conflict {
                        "incident"
                    } else if r.state == State::Started && m.last_seen_ms < r.deadline {
                        "wait"
                    } else {
                        "reconcile_or_resolve"
                    };
                    open.push(json!({
                        "op_key": r.op_key, "operation": r.operation, "state": if r.conflict { "conflict" } else { r.state.name() }, "reviewer": r.reviewer,
                        "assurance": r.assurance, "started_at": utc_text(r.started_at), "next": next,
                    }));
                }
                // Decisions that a key or a reviewer made before being withdrawn. A person has to look at these effects.
                if r.state != State::NotDone && (self.a.is_revoked("signing-key", &r.keyid)? || self.any_revoked(&r.reviewer)?) {
                    doubtful.push(r.op_key.clone());
                }
            }
            Ok(json!({
                "trust_epoch": trust.epoch, "trust_digest": trust.digest, "trust_current": self.is_current()?, "environment": trust.environment,
                "halted": m.halted, "epoch": m.epoch, "counts": counts, "open": open, "doubtful": doubtful,
            }))
        })?;
        out["stopping"] = self.a.stopping().into();
        out["audit"] = self.verify_audit()?.to_value();
        out["qualified"] = false.into();
        Ok(out)
    }

    /// Every record has its audit entries, and every audited start or end has its record.
    pub fn verify_audit(&self) -> Result<Verified> {
        let seen: RefCell<BTreeMap<String, (String, i64)>> = RefCell::default();
        let gaps: RefCell<Vec<(i64, i64)>> = RefCell::default();
        let (mut missing, mut lost) = (BTreeSet::new(), BTreeSet::new());
        let chain = self.a.verify_audit_with(
            |e| {
                let b = e.event();
                if b["event"] == "recovered" {
                    let n = as_count(&b["lost_audit_entries"]).unwrap_or(0);
                    gaps.borrow_mut().push((e.seq - n - 1, n));
                }
                if let Some(n) = as_count(&b["attempt"]) {
                    seen.borrow_mut().insert(e.id(), (b["op"].as_str().unwrap_or_default().to_owned(), n));
                }
            },
            || {
                let in_gap = |id: &str| {
                    let n: i64 = id.split('-').nth(1).and_then(|n| n.parse().ok()).unwrap_or(-1);
                    gaps.borrow().iter().any(|(after, lost)| n > *after && n <= after + lost)
                };
                let mut used = BTreeSet::new();
                for r in self.a.all("SELECT * FROM anchor.operations", &[], row)? {
                    let this = (r.op_key.clone(), r.attempt);
                    for id in [Some(&r.begin_audit), r.end_audit.as_ref()] {
                        let Some(id) = id else {
                            if r.state != State::Started {
                                missing.insert(r.op_key.clone());
                            }
                            continue;
                        };
                        match seen.borrow().get(id) {
                            None if in_gap(id) => lost.insert(r.op_key.clone()),
                            None => missing.insert(r.op_key.clone()),
                            Some(b) if *b != this => missing.insert(r.op_key.clone()),
                            Some(_) => false,
                        };
                        used.insert(this.clone());
                    }
                }
                missing.extend(seen.borrow().values().filter(|b| !used.contains(b)).map(|b| b.0.clone()));
                Ok(())
            },
        )?;
        if !chain.ok() {
            return Ok(Verified { chain, missing: BTreeSet::new(), lost: BTreeSet::new() });
        }
        Ok(Verified { chain, missing, lost })
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
/// The result of the full check.
pub struct Verified {
    /// The state of the chain itself.
    pub chain: Chain,
    /// Operations whose record and audit entries do not belong together.
    pub missing: BTreeSet<String>,
    /// Operations whose entries went with a restored copy. A recovery entry accounts for them.
    pub lost: BTreeSet<String>,
}
impl Verified {
    /// True when nothing is wrong.
    pub fn ok(&self) -> bool {
        self.chain.ok() && self.missing.is_empty()
    }
    /// The form for reports.
    pub fn to_value(&self) -> Value {
        json!({ "ok": self.ok(), "chain": self.chain.to_value(), "missing": self.missing, "lost": self.lost })
    }
}
