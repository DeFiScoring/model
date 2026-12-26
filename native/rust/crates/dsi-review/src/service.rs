//! The questions that other programs can ask, in the shared process protocol: `verify` and `bundle`. Whoever installs the
//! service fixes the key, the plan, the repository and the runner. None of them can come from a message, so a writer
//! cannot choose how its patch is checked. Nothing here submits anything.
use crate::bundle::{Parts, build_bundle};
use crate::candidate::Candidate;
use crate::office::Office;
use crate::receipt::verdict_digest;
use crate::verify::{Order, REQUIRED_REVIEWS, Reviews, verify_candidate};
use crate::{Finding, list};
use dsi_authority::broker::{Approvals, Broker, Tools};
use dsi_authority::ledger::Ledger;
use dsi_contracts::contract::assert_contract;
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::process::Request;
use dsi_isolation::leased::{Desk, Who};
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::Jail;
use dsi_policy::policy::Policy;
use dsi_policy::shapes::{has_exact_keys, is_reason};
use dsi_policy::signing::SigningKey;
use serde_json::{Map, Value, json};
use std::path::PathBuf;

/// Risks of the longest list that is read.
const MAX_RISKS: usize = 10_000;

/// What only the verifier has.
pub struct Verifier<J> {
    /// Runs the cases.
    pub jail: J,
    /// `{ id, role, kind }` of the verifier, from the trust policy.
    pub actor: Value,
    /// Signs the receipts.
    pub key: SigningKey,
    /// See [`crate::verify::Plan::from_value`]. No answer holds a part of it.
    pub plan: Value,
    /// The clone that holds the base.
    pub repo: PathBuf,
}
/// One open authority, and a verifier if this process may verify.
pub struct Service<'a, J: Jail> {
    ledger: &'a Ledger<'a>,
    broker: Broker<'a>,
    now: &'a dyn Fn() -> i64,
    verifier: Option<Verifier<J>>,
}

fn malformed() -> DsiError {
    DsiError::new(Kind::Usage, "request_malformed")
}
fn word(v: &Value, k: &str) -> Result<String> {
    v[k].as_str().map(str::to_owned).ok_or_else(malformed)
}
fn risks(v: &Value) -> Result<Vec<Finding>> {
    let one = |f: &Value| {
        let path = match &f["path"] {
            Value::Null => None,
            p => Some(p.as_str()?.to_owned()),
        };
        let code = f["code"].as_str().filter(|c| is_reason(c) && has_exact_keys(f, &["code", "path"]))?.to_owned();
        Some(Finding { code: code.into(), path })
    };
    v.as_array().filter(|l| l.len() <= MAX_RISKS).and_then(|l| l.iter().map(one).collect()).ok_or_else(malformed)
}
/// The protocol carries no detail, and the reason of the authority is in it.
fn with_reason(e: DsiError) -> DsiError {
    if e.code == "broker_denied" && is_reason(&e.detail) { DsiError::new(e.kind, e.detail) } else { e }
}

impl<'a, J: Jail> Service<'a, J> {
    /// `tools` are the pins that the host registered. A runner with another pin runs nothing.
    pub fn new(ledger: &'a Ledger<'a>, tools: Tools, now: &'a dyn Fn() -> i64, verifier: Option<Verifier<J>>) -> Self {
        let approvals = Approvals::Ledger { ledger, resume: None };
        let broker = Broker::new(ledger.authority(), ledger.trust().broker_principals(), tools, Policy::shipped(), approvals);
        Self { ledger, broker, now, verifier }
    }

    /// Answers one message.
    ///
    /// # Errors
    /// The reason of every refusal, with its kind. Nothing of the message or of the plan is repeated.
    pub fn answer(&self, m: &Request) -> Result<Value> {
        self.current()?;
        let out = match (m.command.as_str(), &self.verifier) {
            ("verify", Some(v)) => self.verify(m, v),
            ("bundle", _) => self.bundle(&m.input),
            _ => Err(DsiError::new(Kind::Usage, "unknown_command")),
        };
        let out = out.map_err(with_reason)?;
        // A verification takes a while. Nothing leaves here that the policy of now does not know.
        self.current()?;
        Ok(out)
    }
    fn current(&self) -> Result<()> {
        if self.ledger.is_current()? { Ok(()) } else { Err(DsiError::new(Kind::Refused, "trust_policy_changed")) }
    }

    fn verify(&self, m: &Request, mine: &Verifier<J>) -> Result<Value> {
        let v = &m.input;
        if !has_exact_keys(v, &["session", "purpose", "task", "candidate", "author", "reviews"]) || !has_exact_keys(&v["author"], &["id", "role", "kind"]) {
            return Err(malformed());
        }
        let known = |id: &String| REQUIRED_REVIEWS.iter().any(|r| r.0 == id);
        let reviews: Reviews = v["reviews"].as_object().filter(|l| l.keys().all(known)).ok_or_else(malformed)?.clone().into_iter().collect();
        let candidate = Candidate::from_value(&v["candidate"])?;
        if m.revision.as_deref().is_some_and(|r| r != candidate.base_sha()) {
            return Err(DsiError::new(Kind::Refused, "candidate_wrong_base"));
        }
        assert_contract("task", &v["task"])?;
        let who = Who { session: word(v, "session")?, actor: mine.actor.clone(), task_id: word(&v["task"], "id")?, purpose: word(v, "purpose")? };
        let order = Order {
            task: &v["task"],
            candidate: &candidate,
            author: &v["author"],
            plan: &mine.plan,
            repo: &mine.repo,
            who: &who,
            reviews: &reviews,
            limits: Limits::default(),
            key: &mine.key,
        };
        let found = verify_candidate(&Desk { broker: &self.broker, runner: &mine.jail, now: self.now }, &self.ledger.trust(), &order)?;
        let findings: Map<_, _> = found.findings.iter().map(|(id, l)| (id.clone(), list(l))).collect();
        Ok(json!({
            "envelope": found.envelope, "result": found.receipt()["result"], "candidate_digest": candidate.digest(), "verdict_digest": verdict_digest(found.receipt())?,
            "findings": findings, "risks": list(&found.risks),
        }))
    }

    fn bundle(&self, v: &Value) -> Result<Value> {
        const TEXTS: [&str; 6] = ["title", "rationale", "reproduction", "rollback", "repo", "base_branch"];
        if !has_exact_keys(v, &[&["task", "candidate", "envelope", "risks"], &TEXTS[..]].concat()) {
            return Err(malformed());
        }
        assert_contract("task", &v["task"])?;
        let parts = Parts {
            task: v["task"].clone(),
            candidate: Candidate::from_value(&v["candidate"])?,
            envelope: v["envelope"].clone(),
            risks: risks(&v["risks"])?,
            title: word(v, "title")?,
            rationale: word(v, "rationale")?,
            reproduction: word(v, "reproduction")?,
            rollback: word(v, "rollback")?,
            repo: word(v, "repo")?,
            base_branch: word(v, "base_branch")?,
        };
        let b = build_bundle(&parts, &Office { broker: &self.broker, trust: &self.ledger.trust(), now: (self.now)() })?;
        // Ready means that a person may be asked. It is no approval.
        Ok(json!({ "content": b.content, "digest": b.digest, "blockers": b.blockers, "ready": b.ready() }))
    }
}
