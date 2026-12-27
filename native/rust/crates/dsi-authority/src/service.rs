//! The questions that other programs can ask over standard input and output, in the shared process protocol. The one
//! who asks is not known here, so an answer never depends on it: a session token, a grant, a ticket or a signature
//! decides. A refusal is an error of the protocol, so nobody can take it for an answer.
use crate::broker::{Approvals, Broker, Decided, Held, Tools};
use crate::fault::{Fault, error};
use crate::ledger::{Begun, Ledger, Refused, State, Ticket};
use crate::store::Authority;
use dsi_contracts::process::Request as Message;
use dsi_contracts::{DsiError, Kind, Result, Value};
use dsi_policy::decision::{Accepted, Request};
use dsi_policy::denials::explain;
use dsi_policy::policy::Policy;
use dsi_policy::shapes::{as_count, as_integer, has_exact_keys, is_digest, is_id, is_reason};
use serde_json::json;

/// Who starts the service. It is fixed by whoever installs it and is never part of a message.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Audience {
    /// Agents and their tools: only what a session token or a grant decides.
    Worker,
    /// Trusted services that perform effects. They can also use signed decisions and record outcomes.
    Host,
}

/// The commands of [`Audience::Worker`].
pub const WORKER_COMMANDS: [&str; 11] =
    ["status", "explain", "session.open", "authorize", "redeem", "check", "settle", "lease.acquire", "lease.renew", "lease.release", "lease.accept"];
/// The further commands of [`Audience::Host`].
pub const HOST_COMMANDS: [&str; 10] = [
    "decision.verify",
    "decision.objection",
    "reviewer.standing",
    "operation.begin",
    "operation.confirm",
    "operation.check",
    "operation.finish",
    "operation.outcome",
    "operation.standing",
    "operation.reconcile",
];

/// One open authority with its rules.
pub struct Service<'a> {
    ledger: &'a Ledger<'a>,
    broker: Broker<'a>,
    audience: Audience,
}

fn malformed() -> DsiError {
    DsiError::new(Kind::Usage, "request_malformed")
}
fn refused(r: Refused) -> DsiError {
    error(r.code)
}
fn failed(f: Fault) -> DsiError {
    error(f.code())
}
fn granted<T>(d: Decided<T>) -> Result<(T, Value)> {
    let (code, id) = (d.code, json!(d.audit_id));
    d.value.map(|v| (v, id)).ok_or_else(|| error(code))
}
fn word<'v>(v: &'v Value, k: &str) -> Result<&'v str> {
    v[k].as_str().ok_or_else(malformed)
}
fn count(v: &Value, k: &str) -> Result<i64> {
    as_count(&v[k]).ok_or_else(malformed)
}
/// The reason of the ledger for a malformed request, which it also puts into the audit, so None goes on.
fn asked(v: &Value) -> Option<Request> {
    Request::from_value(&v["request"])
}
fn accepted(a: &Accepted) -> Value {
    json!({ "decision": a.decision(), "reviewer": a.reviewer(), "keyid": a.keyid, "assurance": a.assurance, "expires_at": a.expires_at() })
}
fn ticket(v: &Value) -> Result<Ticket> {
    let t = &v["ticket"];
    if !has_exact_keys(t, &["op_key", "attempt", "token", "deadline"]) {
        return Err(malformed());
    }
    let deadline = as_integer(&t["deadline"]).ok_or_else(malformed)?;
    Ok(Ticket { op_key: word(t, "op_key")?.to_owned(), attempt: count(t, "attempt")?, token: word(t, "token")?.to_owned(), deadline })
}
fn begun(b: Begun) -> Value {
    match b {
        Begun::Started { ticket: t, accepted: a } => {
            let ticket = json!({ "op_key": t.op_key, "attempt": t.attempt, "token": t.token, "deadline": t.deadline });
            json!({ "state": "started", "ticket": ticket, "accepted": accepted(&a) })
        }
        Begun::AlreadyDone { op_key, result_digest } => json!({ "state": "already_done", "op_key": op_key, "result_digest": result_digest }),
        Begun::InProgress { op_key } => json!({ "state": "in_progress", "op_key": op_key }),
        Begun::Unknown { op_key } => json!({ "state": "unknown", "op_key": op_key }),
    }
}

impl<'a> Service<'a> {
    /// A service for this audience. The actors are those of the trust policy.
    pub fn new(ledger: &'a Ledger<'a>, tools: Tools, policy: Policy, audience: Audience) -> Self {
        let broker = Broker::new(ledger.authority(), ledger.trust().broker_principals(), tools, policy, Approvals::Ledger { ledger, resume: None });
        Self { ledger, broker, audience }
    }
    fn a(&self) -> &Authority {
        self.ledger.authority()
    }

    /// Answers one message.
    ///
    /// # Errors
    /// The reason of every refusal, with its kind. Nothing of the message is repeated.
    pub fn answer(&self, m: &Message) -> Result<Value> {
        let host = self.audience == Audience::Host;
        let v = &m.input;
        if !WORKER_COMMANDS.contains(&m.command.as_str()) && !(host && HOST_COMMANDS.contains(&m.command.as_str())) {
            return Err(DsiError::new(Kind::Usage, "unknown_command"));
        }
        let only = |keys: &[&str]| if has_exact_keys(v, keys) { Ok(()) } else { Err(malformed()) };
        match m.command.as_str() {
            "status" => {
                only(&[])?;
                self.status()
            }
            "explain" => {
                only(&["code"])?;
                Ok(explain(word(v, "code")?))
            }
            "session.open" => {
                only(&["envelope"])?;
                let (s, id) = granted(self.broker.open_session_signed(self.ledger, &v["envelope"]))?;
                Ok(json!({ "session": s.token, "session_ref": s.session_ref, "epoch": s.epoch, "audit_id": id }))
            }
            "authorize" => {
                only(&["request"])?;
                let (d, record) = self.broker.authorize(&v["request"]);
                let (g, id) = granted(d)?;
                let grant = json!({ "grant_id": g.grant_id, "operation": g.operation, "binding": g.binding, "expires_at": g.expires_at, "epoch": g.epoch });
                Ok(json!({ "grant": grant, "decision": record, "audit_id": id }))
            }
            "redeem" => {
                only(&["grant_id", "request"])?;
                let (operation, id) = granted(self.broker.redeem(word(v, "grant_id")?, &v["request"]))?;
                Ok(json!({ "operation": operation, "audit_id": id }))
            }
            "check" => {
                only(&["grant_id"])?;
                self.broker.check(word(v, "grant_id")?).map_or_else(|| Ok(json!({ "active": true })), |code| Err(error(code)))
            }
            "settle" => {
                only(&["grant_id", "usage"])?;
                let (left, id) = granted(self.broker.settle(word(v, "grant_id")?, &v["usage"]))?;
                Ok(json!({ "charged": left.to_value(), "audit_id": id }))
            }
            command if command.starts_with("lease.") => self.lease(command, v),
            command => self.operation(command, v),
        }
    }

    fn status(&self) -> Result<Value> {
        let m = self.a().meta().map_err(failed)?;
        let trust = self.ledger.trust();
        Ok(json!({
            "halted": m.halted, "stopping": self.a().stopping(), "epoch": m.epoch, "trust_epoch": trust.epoch, "trust_digest": trust.digest,
            "policy_digest": self.broker.policy_digest(), "environment": trust.environment,
        }))
    }

    fn lease(&self, command: &str, v: &Value) -> Result<Value> {
        let keys: &[&str] = match command {
            "lease.acquire" => &["session", "worktree_id", "base_sha", "ttl_ms"],
            "lease.renew" => &["session", "worktree_id", "fencing_token", "ttl_ms"],
            _ => &["session", "worktree_id", "fencing_token"],
        };
        if !has_exact_keys(v, keys) {
            return Err(malformed());
        }
        let (session, worktree_id) = (word(v, "session")?, word(v, "worktree_id")?);
        if command == "lease.acquire" {
            let (l, id) = granted(self.broker.acquire_lease(session, worktree_id, word(v, "base_sha")?, count(v, "ttl_ms")?))?;
            return Ok(json!({
                "worktree_id": l.worktree_id, "holder": l.holder, "base_sha": l.base_sha, "fencing_token": l.fencing_token, "epoch": l.epoch,
                "expires_at": l.expires_at, "audit_id": id,
            }));
        }
        let held = Held { session, worktree_id, fencing_token: count(v, "fencing_token")? };
        match command {
            "lease.renew" => granted(self.broker.renew_lease(held, count(v, "ttl_ms")?)).map(|(end, id)| json!({ "expires_at": end, "audit_id": id })),
            "lease.release" => granted(self.broker.release_lease(held)).map(|((), id)| json!({ "released": true, "audit_id": id })),
            _ => granted(self.broker.accept_output(held, || Ok(()))).map(|((), id)| json!({ "accepted": true, "audit_id": id })),
        }
    }

    fn operation(&self, command: &str, v: &Value) -> Result<Value> {
        let keys: &[&str] = match command {
            "decision.verify" | "decision.objection" => &["request", "envelope"],
            "reviewer.standing" => &["reviewer"],
            "operation.begin" => &["request", "envelope", "asks"],
            "operation.confirm" | "operation.check" => &["ticket"],
            "operation.finish" => &["ticket", "state", "result_digest", "code"],
            "operation.outcome" | "operation.standing" => &["request"],
            _ => &["op_key", "found", "by"],
        };
        if !has_exact_keys(v, keys) {
            return Err(malformed());
        }
        let optional = |k: &str, ok: fn(&str) -> bool| match &v[k] {
            Value::Null => Ok(None),
            x => x.as_str().filter(|s| ok(s)).map(Some).ok_or_else(malformed),
        };
        let state = |k: &str| State::from_text(word(v, k)?).filter(|s| *s != State::Started).ok_or_else(malformed);
        match command {
            "decision.verify" => self.ledger.verify(&v["envelope"], asked(v).as_ref()).map(|a| accepted(&a)).map_err(error),
            "decision.objection" => self.ledger.objection(&v["envelope"], asked(v).as_ref()).map(|a| accepted(&a)).map_err(error),
            "reviewer.standing" => {
                let id = word(v, "reviewer")?;
                let yes = || json!({ "reviewer": id, "active": true, "trust_epoch": self.ledger.trust().epoch });
                self.ledger.reviewer_problem(id).map_or_else(|| Ok(yes()), |code| Err(error(code)))
            }
            "operation.begin" => {
                let asks = v["asks"].as_bool().ok_or_else(malformed)?;
                self.ledger.begin(&v["envelope"], asked(v).as_ref(), asks).map(begun).map_err(refused)
            }
            "operation.confirm" => self.ledger.confirm(&ticket(v)?).map(|()| json!({ "confirmed": true })),
            "operation.check" => self.ledger.check(&ticket(v)?).map_or_else(|| Ok(json!({ "active": true })), |r| Err(refused(r))),
            "operation.finish" => {
                let (digest, code) = (optional("result_digest", is_digest)?, optional("code", is_reason)?);
                self.ledger.finish(&ticket(v)?, state("state")?, digest, code).map(|s| json!({ "state": s.name() }))
            }
            "operation.outcome" => {
                let key = asked(v).ok_or_else(malformed)?.operation_key();
                let found = self.ledger.outcome(&key).map_err(failed)?;
                Ok(json!({ "op_key": key, "state": found.map(|f| f.0.name()), "attempt": found.map(|f| f.1) }))
            }
            "operation.standing" => self.ledger.standing(asked(v).as_ref()).map_or_else(|| Ok(json!({ "standing": true })), |code| Err(error(code))),
            _ => {
                let (key, by) = (word(v, "op_key")?, word(v, "by")?);
                if !is_digest(key) || !is_id(by) {
                    return Err(malformed());
                }
                let recorded = self.ledger.reconcile(key, state("found")?, by)?;
                // Too early to say `not_done`: the attempt still has time.
                Ok(json!({ "state": recorded.map(State::name), "wait": recorded.is_none() }))
            }
        }
    }
}
