//! Lets the authority decide, then calculates. A message names no file, program or address, and gets no longer than its deadline.
use crate::calculate::{Build, answer};
use crate::catalog;
use dsi_authority::broker::{Approvals, Broker, Decided, Grant, Tools};
use dsi_authority::ledger::Ledger;
use dsi_contracts::error::{DsiError, Kind, Result, fail};
use dsi_contracts::process::Request;
use dsi_contracts::time::utc_text;
use dsi_contracts::{canonical, digest};
use dsi_policy::policy::Policy;
use dsi_policy::shapes::has_exact_keys;
use serde_json::{Value, json};
use std::cell::Cell;
use std::sync::mpsc::{RecvTimeoutError, sync_channel};
use std::thread;
use std::time::{Duration, Instant};

/// Name of this tool in the policy and in receipts.
pub const TOOL: &str = "domain-tools";
/// The operation that the authority decides about.
pub const OPERATION: &str = "domain_calculate";
/// Most calls in one message.
pub const MAX_CALLS: usize = 64;
/// Largest answer.
pub const MAX_ANSWER_BYTES: usize = 6 * 1_048_576;
/// Longest calculation, whatever the caller would wait.
pub const MAX_WALL_MS: u64 = 120_000;
/// How often a running calculation asks whether it may go on.
const STEP: Duration = Duration::from_millis(50);
/// Deep input must not end the program.
const STACK: usize = 64 * 1_048_576;
const KEYS: [&str; 6] = ["session", "actor", "task_id", "purpose", "classification", "calls"];

fn malformed() -> DsiError {
    DsiError::new(Kind::Usage, "request_malformed")
}
fn must<T>(d: Decided<T>) -> Result<T> {
    let code = d.code;
    d.value.ok_or_else(|| DsiError::new(Kind::Refused, code))
}
fn random_id() -> Result<String> {
    let mut b = [0; 8];
    getrandom::fill(&mut b).map_err(|_| DsiError::new(Kind::Unavailable, "randomness_unavailable"))?;
    Ok(format!("calc-{}", b.iter().map(|x| format!("{x:02x}")).collect::<String>()))
}
fn size(v: &Value) -> Result<usize> {
    Ok(canonical(v)?.len())
}

/// One open authority.
pub struct Service<'a> {
    ledger: &'a Ledger<'a>,
    broker: Broker<'a>,
    build: Build,
    now: &'a dyn Fn() -> i64,
    /// True when nobody waits for the answer any more.
    alone: &'a dyn Fn() -> bool,
    /// A calculation that did not end in time still runs. Only the end of the program stops it.
    busy: Cell<bool>,
}
impl<'a> Service<'a> {
    /// `tools` are the pins that the host registered. This program has to be the one that they name.
    #[must_use]
    pub fn new(ledger: &'a Ledger<'a>, tools: Tools, build: Build, now: &'a dyn Fn() -> i64, alone: &'a dyn Fn() -> bool) -> Self {
        let broker = Broker::new(ledger.authority(), ledger.trust().broker_principals(), tools, Policy::shipped(), Approvals::Ledger { ledger, resume: None });
        Self { ledger, broker, build, now, alone, busy: Cell::new(false) }
    }

    /// Answers one message: `methods` or `calculate`.
    ///
    /// # Errors
    /// The reason of every refusal. A call that is refused among others is an entry of the answer.
    pub fn answer(&self, m: &Request) -> Result<Value> {
        match m.command.as_str() {
            "methods" if has_exact_keys(&m.input, &[]) => Ok(catalog::to_value()?),
            "methods" => Err(malformed()),
            "calculate" => self.calculate(m),
            _ => fail(Kind::Usage, "unknown_command"),
        }
    }

    fn calculate(&self, m: &Request) -> Result<Value> {
        let started = Instant::now();
        let v = &m.input;
        if self.busy.get() {
            return fail(Kind::Unavailable, "earlier_calculation_still_runs");
        }
        if !self.ledger.is_current()? {
            return fail(Kind::Refused, "trust_policy_changed");
        }
        if !has_exact_keys(v, &KEYS) || !has_exact_keys(&v["actor"], &["id", "role", "kind"]) {
            return Err(malformed());
        }
        let calls = v["calls"].as_array().filter(|l| (1..=MAX_CALLS).contains(&l.len())).ok_or_else(malformed)?;
        // Every call names the revision that it works with, and the message must not name another one.
        if m.revision.as_deref().is_some_and(|r| calls.iter().any(|c| c["revision"] != r)) {
            return fail(Kind::Usage, "revision_differs");
        }
        let wall = m.deadline_ms.min(MAX_WALL_MS);
        let until = started + Duration::from_millis(wall);
        let mut inputs = vec![];
        let mut bytes = 0;
        for c in calls {
            let n = size(c)?;
            bytes += n;
            inputs.push(json!({ "digest": digest(c)?, "classification": v["classification"], "bytes": n }));
        }
        self.waiting(until)?;
        let (grant, record) = self.permitted(v, &inputs, bytes + MAX_ANSWER_BYTES, wall)?;
        let out = self.run(calls, &grant, until);
        let made = out.as_ref().map_or(MAX_ANSWER_BYTES, |(_, bytes)| *bytes);
        let spent = u64::try_from(started.elapsed().as_millis()).unwrap_or(wall).min(wall);
        // If this is refused, the reservation stays, which is the stricter side.
        let _ = self.broker.settle(&grant.grant_id, &json!({ "calls": 1, "bytes": bytes + made, "tokens": 0, "wall_ms": spent }));
        let (answers, _) = out?;
        Ok(json!({ "answers": answers, "authority": { "operation": OPERATION, "decision": record, "policy_digest": self.broker.policy_digest() } }))
    }

    /// Asks for exactly these calls and uses the grant.
    fn permitted(&self, v: &Value, inputs: &[Value], max_bytes: usize, wall: u64) -> Result<(Grant, Value)> {
        let t = (self.now)();
        let utc = |ms: i64| utc_text(ms).ok_or_else(|| DsiError::new(Kind::Unavailable, "time_invalid"));
        let until = i64::try_from(wall).map_or(t, |w| t.saturating_add(w).saturating_add(10_000));
        let request = json!({
            "permission": {
                "schema": "dsi.permission.v1", "id": random_id()?, "actor": v["actor"], "task_id": v["task_id"], "purpose": v["purpose"], "operation": OPERATION,
                "tool": { "name": TOOL, "version": self.build.version, "digest": self.build.digest }, "inputs": inputs, "paths": [], "host": null,
                "max_bytes": max_bytes, "budget": { "max_steps": 1, "max_wall_ms": wall, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0 },
                "approval_digest": null, "requested_at": utc(t)?, "expires_at": utc(until)?,
            },
            "session": v["session"], "lease": null, "approval": null,
        });
        let (decided, record) = self.broker.authorize(&request);
        let grant = must(decided)?;
        must(self.broker.redeem(&grant.grant_id, &request))?;
        Ok((grant, record))
    }

    /// The calculation has its own thread, so that a deadline, a stop or a withdrawal ends the wait for it.
    fn run(&self, calls: &[Value], grant: &Grant, until: Instant) -> Result<(Value, usize)> {
        self.waiting(until)?;
        let (send, receive) = sync_channel(0);
        let (list, build) = (calls.to_vec(), self.build.clone());
        let work = move || {
            for raw in &list {
                let one = answer(raw, &build).and_then(|a| a.to_value());
                if send.send(one.unwrap_or_else(|e| json!({ "error": { "kind": e.kind.name(), "code": e.code } }))).is_err() {
                    return;
                }
            }
        };
        let thread = thread::Builder::new().stack_size(STACK).spawn(work).map_err(|_| DsiError::new(Kind::Unavailable, "thread_not_started"))?;
        self.busy.set(true);
        let mut answers = vec![];
        let mut bytes = 2; // The surrounding brackets in canonical JSON.
        while answers.len() < calls.len() {
            match receive.recv_timeout(STEP.min(until.saturating_duration_since(Instant::now()))) {
                Ok(a) => {
                    bytes += usize::from(!answers.is_empty()) + size(&a)?;
                    if bytes > MAX_ANSWER_BYTES {
                        return fail(Kind::Unavailable, "answer_too_large");
                    }
                    answers.push(a);
                }
                Err(RecvTimeoutError::Disconnected) => {
                    self.busy.set(false);
                    return fail(Kind::Internal, "calculation_failed");
                }
                Err(RecvTimeoutError::Timeout) => {
                    self.waiting(until)?;
                    self.still_allowed(grant)?;
                    continue;
                }
            }
            self.waiting(until)?;
        }
        let joined = thread.join();
        self.busy.set(false);
        joined.map_err(|_| DsiError::new(Kind::Internal, "calculation_failed"))?;
        // A withdrawal during a short calculation counts too.
        self.still_allowed(grant)?;
        self.waiting(until)?;
        Ok((Value::Array(answers), bytes))
    }
    fn waiting(&self, until: Instant) -> Result<()> {
        if Instant::now() >= until {
            fail(Kind::Unavailable, "deadline_exceeded")
        } else if (self.alone)() {
            fail(Kind::Unavailable, "caller_gone")
        } else {
            Ok(())
        }
    }
    fn still_allowed(&self, grant: &Grant) -> Result<()> {
        self.broker.check(&grant.grant_id).map_or(Ok(()), |code| fail(Kind::Refused, code))
    }
}
