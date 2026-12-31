//! The way an implementation agent reaches the runner: every execution is authorized and redeemed at the broker, runs
//! under the lease of the writer, stops when either is withdrawn, and its output is accepted only while the fencing token
//! is still current.
use crate::refusal;
use crate::runner::{Jail, Outcome, RunOptions};
use crate::tree::Change;
use dsi_authority::broker::{Broker, Decided, Grant, Held, Lease};
use dsi_contracts::error::{DsiError, Result};
use dsi_contracts::time::utc_text;
use dsi_policy::shapes::is_reason;
use serde_json::{Value, json};
use std::path::Path;

/// Somebody with an open session.
#[derive(Clone, Debug)]
pub struct Who {
    /// The token of the session.
    pub session: String,
    /// `{ id, role, kind }`.
    pub actor: Value,
    /// The task of the session.
    pub task_id: String,
    /// The purpose of the session.
    pub purpose: String,
}
/// The process protocol carries no detail, and the reason of the authority is in it.
#[must_use]
pub fn with_reason(e: DsiError) -> DsiError {
    if e.code == "broker_denied" && is_reason(&e.detail) { DsiError::new(e.kind, e.detail) } else { e }
}
pub(crate) fn must<T>(d: Decided<T>) -> Result<T> {
    let code = d.code;
    d.value.ok_or_else(|| refusal("broker_denied", code))
}
fn random_id() -> Result<String> {
    let mut b = [0; 8];
    getrandom::fill(&mut b).map_err(|_| refusal("randomness_unavailable", ""))?;
    Ok(format!("run-{}", b.iter().map(|x| format!("{x:02x}")).collect::<String>()))
}

/// The authority, and a runner whose pin the authority knows as `sandbox-runner`.
pub struct Desk<'a, 'b, J: Jail> {
    /// Decides.
    pub broker: &'a Broker<'b>,
    /// Runs.
    pub runner: &'a J,
    /// The time that a request is made at.
    pub now: &'a dyn Fn() -> i64,
}
/// The workspace that the policy knows, and the lease on it.
#[derive(Clone, Copy)]
pub struct Place<'a> {
    /// `worktree/` with a lease, `verification-root/` without one.
    pub path: &'a str,
    /// The worktree and its fencing token.
    pub lease: Option<(&'a str, i64)>,
}
impl<J: Jail> Desk<'_, '_, J> {
    /// One metered execution: authorize, redeem, run, settle. A `check` in the options can also end it.
    pub fn run(&self, who: &Who, ws: &mut J::Space, at: Place, argv: &[&str], options: RunOptions) -> Result<Outcome> {
        let limits = options.limits.clone().checked()?;
        let t = (self.now)();
        let utc = |ms: i64| utc_text(ms).ok_or_else(|| refusal("time_invalid", ""));
        let (version, digest) = self.runner.tool_pin();
        let max_bytes = 2 * limits.output_bytes;
        let request = json!({
            "permission": {
                "schema": "dsi.permission.v1", "id": random_id()?, "actor": who.actor, "task_id": who.task_id, "purpose": who.purpose, "operation": "sandbox_execute",
                "tool": { "name": "sandbox-runner", "version": version, "digest": digest }, "inputs": [], "paths": [at.path], "host": null, "max_bytes": max_bytes,
                "budget": { "max_steps": 1, "max_wall_ms": limits.wall_ms, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0 }, "approval_digest": null,
                "requested_at": utc(t)?, "expires_at": utc(t.saturating_add(limits.wall_ms + 30_000))?,
            },
            "session": who.session, "lease": at.lease.map(|(id, token)| json!({ "worktree_id": id, "fencing_token": token })), "approval": null,
        });
        let Grant { grant_id, .. } = must(self.broker.authorize(&request).0)?;
        must(self.broker.redeem(&grant_id, &request))?;
        let more = options.check;
        let check = || self.broker.check(&grant_id).map(str::to_owned).or_else(|| more.and_then(|c| c()));
        let ran = self.runner.run(ws, argv, &RunOptions { limits: limits.clone(), check: Some(&check), ..options });
        // Without a measurement the whole reservation is charged.
        let (bytes, wall_ms) = ran.as_ref().ok().and_then(|r| r.usage.as_ref()).map_or((max_bytes, limits.wall_ms), |u| (u.output_bytes, u.wall_ms));
        // If this is refused, the reservation stays, which is the stricter side.
        let _ = self.broker.settle(&grant_id, &json!({ "calls": 1, "bytes": bytes, "tokens": 0, "wall_ms": wall_ms }));
        ran
    }
    /// A copy of one commit that only the holder of the lease works on.
    pub fn open<'a>(&'a self, who: Who, repo: &Path, sha: &str, worktree_id: &str, ttl_ms: i64) -> Result<LeasedWorktree<'a, J>>
    where
        Self: Sized,
    {
        let lease = must(self.broker.acquire_lease(&who.session, worktree_id, sha, ttl_ms))?;
        let mut w =
            LeasedWorktree { broker: self.broker, runner: self.runner, now: self.now, who, lease, sha: sha.to_owned(), ws: None, discard_changes: false };
        // If this fails, the lease goes back.
        w.ws = Some(self.runner.create_workspace(repo, sha, &[])?);
        Ok(w)
    }
}

/// What a finished worktree hands over.
#[derive(Debug)]
pub struct Accepted {
    /// The commit that the changes are based on.
    pub base_sha: String,
    /// The screened changes.
    pub files: Vec<Change>,
    /// Of all changes.
    pub files_digest: String,
    /// The number of the lease.
    pub fencing_token: i64,
}
/// An open worktree. It ends when it is finished or dropped, and then the lease goes back.
pub struct LeasedWorktree<'a, J: Jail> {
    broker: &'a Broker<'a>,
    runner: &'a J,
    now: &'a dyn Fn() -> i64,
    who: Who,
    /// The lease with its fencing token.
    pub lease: Lease,
    sha: String,
    ws: Option<J::Space>,
    discard_changes: bool,
}
impl<J: Jail> LeasedWorktree<'_, J> {
    fn held(&self) -> Held<'_> {
        Held { session: &self.who.session, worktree_id: &self.lease.worktree_id, fencing_token: self.lease.fencing_token }
    }
    /// Runs one command in the worktree.
    pub fn execute(&mut self, argv: &[&str], options: RunOptions) -> Result<Outcome> {
        let ws = self.ws.as_mut().ok_or_else(|| refusal("worktree_closed", ""))?;
        let at = Place { path: "worktree/", lease: Some((&self.lease.worktree_id, self.lease.fencing_token)) };
        let outcome = Desk { broker: self.broker, runner: self.runner, now: self.now }.run(&self.who, ws, at, argv, options);
        self.discard_changes |= !outcome.as_ref().is_ok_and(Outcome::can_harvest);
        outcome
    }
    /// Screens the work folder and hands it over. The worktree is gone afterwards in any case.
    pub fn finish(mut self) -> Result<Accepted> {
        let ws = self.ws.take().ok_or_else(|| refusal("worktree_closed", ""))?;
        let files = if self.discard_changes { Ok(Vec::new()) } else { self.runner.harvest(&ws) };
        // Nothing is handed over before the job is gone.
        self.runner.destroy(ws)?;
        let files = files?;
        let files_digest = dsi_contracts::digest(&Value::Array(files.iter().map(Change::to_value).collect()))?;
        must(self.broker.accept_output_at_base(self.held(), &self.sha, || Ok(())))?;
        Ok(Accepted { base_sha: self.sha.clone(), files, files_digest, fencing_token: self.lease.fencing_token })
    }
}
impl<J: Jail> Drop for LeasedWorktree<'_, J> {
    fn drop(&mut self) {
        if let Some(ws) = self.ws.take() {
            let _ = self.runner.destroy(ws);
        }
        // If the authority is stopped or the lease has gone already, there is nothing to give back.
        let _ = self.broker.release_lease(self.held());
    }
}
