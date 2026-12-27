//! Submission of a ready bundle, behind one human approval for exactly that bundle. Only the mock in memory exists: this
//! module has no code that reaches GitHub, and the policy keeps that destination disabled.
use crate::bundle::{Bundle, Parts, build_bundle};
use crate::no;
use crate::office::{Office, id_of};
use dsi_authority::broker::{Broker, Pin, request_binding};
use dsi_authority::ledger::{Act, Effect, Ledger, Ran, State};
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::time::utc_text;
use dsi_isolation::leased::Who;
use dsi_isolation::tree::Change;
use dsi_policy::decision::Request;
use serde_json::{Value, json};
use std::collections::BTreeMap;

/// A draft at the mock.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pull {
    /// Its number.
    pub number: usize,
    /// The content of the bundle.
    pub content: Value,
    /// The digest of the bundle.
    pub bundle_digest: String,
    /// The changed files.
    pub files: Vec<Change>,
}
/// How the mock fails.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fault {
    /// Before the change.
    Reject,
    /// After the change.
    LostReply,
}
/// Stands in memory for the few calls that a draft submission needs. It opens no connection. Results here say nothing about
/// the real service.
#[derive(Debug, Default)]
pub struct MockGitHub {
    /// The names of the calls so far.
    pub calls: Vec<&'static str>,
    /// The drafts.
    pub pulls: Vec<Pull>,
    /// The commit of each repository and branch.
    pub heads: BTreeMap<(String, String), String>,
    faults: Vec<(&'static str, usize, Fault)>,
}
type Lost<T> = std::result::Result<T, ()>;
impl MockGitHub {
    /// A mock with these branches.
    #[must_use]
    pub fn new(heads: BTreeMap<(String, String), String>) -> Self {
        Self { heads, ..Self::default() }
    }
    /// The call `name` fails once, after `skip` of them went well.
    pub fn fail(&mut self, name: &'static str, skip: usize, fault: Fault) {
        self.faults.push((name, skip, fault));
    }
    fn call<T>(&mut self, name: &'static str, f: impl FnOnce(&mut Self) -> Lost<T>) -> Lost<T> {
        self.calls.push(name);
        let hit = self.faults.iter().position(|(n, skip, _)| *n == name && *skip == 0).map(|i| self.faults.remove(i).2);
        if hit.is_none() {
            self.faults.iter_mut().filter(|(n, ..)| *n == name).for_each(|(_, skip, _)| *skip -= 1);
        }
        if hit == Some(Fault::Reject) {
            return Err(());
        }
        let out = f(self);
        if hit == Some(Fault::LostReply) { Err(()) } else { out }
    }
    fn branch_head(&mut self, repo: &str, branch: &str) -> Lost<Option<String>> {
        self.call("branch_head", |m| Ok(m.heads.get(&(repo.to_owned(), branch.to_owned())).cloned()))
    }
    fn find_by_head(&mut self, repo: &str, head: &str) -> Lost<Vec<Pull>> {
        self.call("find_by_head", |m| Ok(m.pulls.iter().filter(|p| p.content["repo"] == repo && p.content["head_branch"] == head).cloned().collect()))
    }
    fn create_draft(&mut self, b: &Bundle, files: &[Change]) -> Lost<usize> {
        self.call("create_draft", |m| {
            let head = m.heads.get(&(b.text("repo").to_owned(), b.text("base_branch").to_owned()));
            let same = |p: &Pull| p.content["repo"] == b.content["repo"] && p.content["head_branch"] == b.content["head_branch"];
            if b.content["draft"] != true || head.map(String::as_str) != Some(b.text("base_sha")) || m.pulls.iter().any(same) {
                return Err(());
            }
            let number = m.pulls.len() + 1;
            m.pulls.push(Pull { number, content: b.content.clone(), bundle_digest: b.digest.clone(), files: files.to_vec() });
            Ok(number)
        })
    }
}

/// The permission that a person signs. It names the bundle by digest.
pub fn submission_permission(bundle: &Bundle, who: &Who, pin: &Pin, id: &str, now: i64) -> Result<Value> {
    let utc = |t| utc_text(t).ok_or_else(|| DsiError::new(Kind::Usage, "time_invalid"));
    Ok(json!({
        "schema": "dsi.permission.v1", "id": id, "actor": who.actor, "task_id": who.task_id, "purpose": who.purpose, "operation": "pr_submit",
        "tool": { "name": "pr-submitter", "version": pin.version, "digest": pin.digest }, "paths": [], "host": "github-mock",
        "inputs": [{ "digest": bundle.digest, "classification": "public", "bytes": bundle.text("body").len() }], "max_bytes": 1_048_576,
        "budget": { "max_steps": 1, "max_wall_ms": 30_000, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0 }, "approval_digest": null,
        "requested_at": utc(now)?, "expires_at": utc(now.saturating_add(60_000))?,
    }))
}

/// How a submission ended well.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Submitted {
    /// It is new.
    New(usize),
    /// It was there before. The approval was not used.
    Already(usize),
    /// The reply was lost, and the draft was found afterwards.
    Reconciled(usize),
}
/// One submission.
pub struct Submission<'a> {
    /// The bundle is built again from them, so an edited one never gets here.
    pub parts: &'a Parts,
    /// The digest that the person saw.
    pub bundle_digest: &'a str,
    /// The permission that the person signed.
    pub permission: &'a Value,
    /// The token of the submitter's session.
    pub session: &'a str,
    /// The signed approval.
    pub approval: &'a Value,
}

/// Sends one draft to the mock. After a lost reply it looks once for the draft and never sends twice.
pub fn submit_draft(s: &Submission, broker: &Broker, office: &Office, transport: &mut MockGitHub) -> Result<Submitted> {
    let b = build_bundle(s.parts, office)?;
    if b.digest != s.bundle_digest {
        return Err(DsiError::new(Kind::Drift, "bundle_changed"));
    }
    if !b.ready() {
        return Err(DsiError::with(Kind::Refused, "bundle_not_ready", b.blockers.join(",")));
    }
    let p = s.permission;
    let inputs = p["inputs"].as_array().map(Vec::as_slice).unwrap_or_default();
    if p["operation"] != "pr_submit" || !matches!(inputs, [i] if i["digest"] == *b.digest) {
        return no("permission_for_another_bundle");
    }
    let r = &s.parts.envelope["receipt"];
    let [me, author, verifier] = [&p["actor"], &r["author"], &r["verifier"]].map(|a| office.identity(id_of(a)));
    if me.is_none() || author.is_none() || verifier.is_none() {
        return no("identity_not_registered");
    }
    if me == author || me == verifier {
        return no("submitter_not_independent");
    }
    let files = s.parts.candidate.files();
    let existing = |t: &mut MockGitHub| match t.find_by_head(b.text("repo"), b.text("head_branch")) {
        Err(()) => Err(DsiError::new(Kind::Unavailable, "submission_outcome_unknown")),
        Ok(found) => match found.as_slice() {
            [] => Ok(None),
            [p] if p.bundle_digest == b.digest && p.content == b.content && p.files == files => Ok(Some(p.number)),
            _ => no("head_branch_in_use"),
        },
    };
    if let Some(n) = existing(transport)? {
        return Ok(Submitted::Already(n));
    }
    let head = transport.branch_head(b.text("repo"), b.text("base_branch")).map_err(|()| DsiError::new(Kind::Unavailable, "transport_unavailable"))?;
    if head.as_deref() != Some(b.text("base_sha")) {
        return Err(DsiError::new(Kind::Drift, "base_moved"));
    }

    let request = json!({ "permission": p, "session": s.session, "lease": null, "approval": s.approval });
    let denied = |code: &str| DsiError::with(Kind::Refused, "broker_denied", code);
    let d = broker.authorize(&request).0;
    let grant = d.value.ok_or_else(|| denied(d.code))?.grant_id;
    let d = broker.redeem(&grant, &request);
    if !d.allowed() {
        return Err(denied(d.code));
    }
    let out = match transport.create_draft(&b, files) {
        Ok(n) => Ok(Submitted::New(n)),
        Err(()) => match existing(transport) {
            Ok(Some(n)) => Ok(Submitted::Reconciled(n)),
            // The approval is spent. A person looks at it and signs again.
            Ok(None) => Err(DsiError::new(Kind::Failed, "submission_failed")),
            Err(e) => Err(e),
        },
    };
    // If this is refused, the reservation stays, which is the stricter side.
    let _ = broker.settle(&grant, &json!({ "calls": 1, "bytes": b.text("body").len(), "tokens": 0, "wall_ms": 0 }));
    out
}

/// The request that a person signs at the ledger to let this exact bundle out as a draft.
#[must_use]
pub fn submission_request(bundle: &Bundle, parts: &Parts, permission: &Value, issue: i64) -> Option<Request> {
    let text = |v: &Value| v.as_str().map(str::to_owned);
    let r = &parts.envelope["receipt"];
    Some(Request {
        operation: "pr_submit".to_owned(),
        audience: "review".to_owned(),
        purpose: text(&permission["purpose"])?,
        actor: text(&permission["actor"]["id"])?,
        task_id: text(&permission["task_id"])?,
        issue,
        repo: bundle.text("repo").to_owned(),
        revision: bundle.text("base_sha").to_owned(),
        input_digest: bundle.digest.clone(),
        patch_digest: Some(parts.candidate.digest().to_owned()),
        subject_kind: "permission".to_owned(),
        subject_digest: request_binding(permission)?,
        authors: vec![text(&r["author"]["id"])?, text(&r["verifier"]["id"])?],
    })
}

struct Send<'a, 'b> {
    s: &'a Submission<'a>,
    broker: &'a Broker<'b>,
    office: &'a Office<'a>,
    transport: &'a mut MockGitHub,
    head: (String, String),
}
impl Effect for Send<'_, '_> {
    fn perform(&mut self, act: &Act) -> Result<Value> {
        act.check()?;
        let (status, number) = match submit_draft(self.s, self.broker, self.office, self.transport)? {
            Submitted::New(n) => ("submitted", n),
            Submitted::Already(n) => ("already_submitted", n),
            Submitted::Reconciled(n) => ("reconciled", n),
        };
        Ok(json!({ "status": status, "number": number }))
    }
    // The mock answers at once and completely. A real service can lag, and then an empty answer proves nothing.
    fn probe(&mut self) -> State {
        match self.transport.find_by_head(&self.head.0, &self.head.1) {
            Err(()) => State::Unknown,
            Ok(l) if l.iter().any(|p| p.bundle_digest == self.s.bundle_digest) => State::Done,
            Ok(_) => State::NotDone,
        }
    }
}
/// The same through the ledger, so a repeated delivery finds the record of the first. `broker` has to use the approvals of
/// this ledger. One envelope then covers both.
pub fn submit_bundle(ledger: &Ledger, issue: i64, s: &Submission, broker: &Broker, office: &Office, transport: &mut MockGitHub) -> Result<Ran> {
    let b = build_bundle(s.parts, office)?;
    if !b.ready() {
        return Err(DsiError::with(Kind::Refused, "bundle_not_ready", b.blockers.join(",")));
    }
    let request = submission_request(&b, s.parts, s.permission, issue);
    let head = (b.text("repo").to_owned(), b.text("head_branch").to_owned());
    Ok(ledger.run(s.approval, request.as_ref(), &mut Send { s, broker, office, transport, head }))
}
