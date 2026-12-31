//! `dsi-isolation serve`: runs a job for another program, in the shared process protocol. The authority decides about each
//! job by the session in the message. The host names the repository and the runner. No message can name a folder, because
//! this program is root.
use crate::leased::{Desk, Place, Who, must, with_reason};
use crate::limits::Limits;
use crate::runner::{RunOptions, Runner};
use crate::tree::{Change, ChangeLimits, Files};
use crate::{no, refusal};
use dsi_authority::broker::{Approvals, Broker, Held, Tools};
use dsi_authority::ledger::Ledger;
use dsi_contracts::digest;
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::process::Request;
use dsi_policy::paths::check_relative_path;
use dsi_policy::policy::Policy;
use dsi_policy::shapes::{as_count, has_exact_keys, is_digest, is_id, is_revision};
use regex::RegexSet;
use serde_json::{Value, json};
use std::collections::{BTreeSet, HashSet};
use std::path::PathBuf;
use std::sync::OnceLock;

/// The most of each output stream. With the largest set of changes, an answer then always fits into one message.
pub const OUTPUT_BYTES: i64 = 262_144;
/// Which paths hold evaluation cases or answers. The Go and Python readers embed the same file.
const RULES: &str = include_str!("../data/evaluation-rules.v1.json");
struct Rules {
    held: RegexSet,
    /// Start and end of the paths that describe the method.
    open: Vec<(String, String)>,
}
/// `None` when the file is damaged. Then no job may see anything.
fn read_rules(text: &str) -> Option<Rules> {
    let v: Value = serde_json::from_str(text).ok()?;
    let held: Vec<&str> = v["held"].as_array()?.iter().map(|p| p.as_str().filter(|p| !p.is_empty())).collect::<Option<_>>()?;
    let part = |e: &Value, k: &str| e[k].as_str().filter(|s| !s.is_empty()).map(str::to_owned);
    let open = v["exceptions"].as_array()?.iter().map(|e| Some((part(e, "prefix")?, part(e, "suffix")?))).collect::<Option<_>>()?;
    let known = v["schema"] == "dsi.evaluation-rules.v1" && !held.is_empty();
    known.then(|| RegexSet::new(held).ok()).flatten().map(|held| Rules { held, open })
}
/// Whether no job may see this path, whatever the host says. Only the method in `docs/evaluation/` is open.
#[must_use]
pub fn is_evaluation(path: &str) -> bool {
    static ALL: OnceLock<Option<Rules>> = OnceLock::new();
    let Some(rules) = ALL.get_or_init(|| read_rules(RULES)) else { return true };
    let below = rules.open.iter().find(|(start, end)| path.starts_with(start) && path.ends_with(end)).map_or(path, |(start, _)| &path[start.len()..]);
    rules.held.is_match(&below.to_ascii_lowercase().replace('\\', "/"))
}
/// The files of a commit that no job may see: those that `by_name` holds back, and evaluation content under any other name.
#[must_use]
pub fn left_out(files: &Files, by_name: &dyn Fn(&str) -> bool) -> BTreeSet<String> {
    let held: HashSet<&str> = files.iter().filter(|(p, f)| !f.content.is_empty() && is_evaluation(p)).map(|(_, f)| f.digest.as_str()).collect();
    files.iter().filter(|(p, f)| by_name(p) || held.contains(f.digest.as_str())).map(|(p, _)| p.clone()).collect()
}
const KEYS: [&str; 12] = ["session", "actor", "task_id", "purpose", "lease", "base_sha", "tree_digest", "changes", "argv", "cwd", "limits", "return_changes"];

fn malformed() -> DsiError {
    DsiError::new(Kind::Usage, "request_malformed")
}
fn word(v: &Value, k: &str) -> Result<String> {
    v[k].as_str().map(str::to_owned).ok_or_else(malformed)
}
/// Reads `[{ path, mode, content }]` as in a candidate. Text only, like everything that a job gives back.
fn changes(v: &Value) -> Result<Vec<Change>> {
    let most = ChangeLimits::default();
    let list = v.as_array().ok_or_else(malformed)?;
    let (mut out, mut seen, mut bytes) = (vec![], HashSet::new(), 0);
    for f in list {
        if !has_exact_keys(f, &["path", "mode", "content"]) {
            return Err(malformed());
        }
        let path = word(f, "path")?;
        let now = match (f["mode"].as_str(), f["content"].as_str()) {
            (None, None) if f["mode"].is_null() && f["content"].is_null() => None,
            (Some(m @ ("100644" | "100755")), Some(c)) => Some((c.to_owned(), m == "100755")),
            _ => return Err(malformed()),
        };
        if check_relative_path(&path).is_some() || !seen.insert(path.to_lowercase()) {
            return no("change_path_refused");
        }
        bytes += now.as_ref().map_or(0, |(c, _)| c.len() as u64);
        out.push(Change { path, now });
    }
    if out.len() > most.files || bytes > most.bytes { Err(DsiError::new(Kind::Usage, "changes_too_large")) } else { Ok(out) }
}

/// One open authority and one runner.
pub struct Service<'a> {
    /// Decides.
    pub ledger: &'a Ledger<'a>,
    /// Asks it.
    pub broker: Broker<'a>,
    /// Runs.
    pub runner: Runner,
    /// The clone that holds the commits.
    pub repo: PathBuf,
    /// Folders that no job sees, below the root of the repository.
    pub left_out: Vec<String>,
    /// The time.
    pub now: &'a dyn Fn() -> i64,
    /// True when nobody waits for the answer any more.
    pub alone: &'a dyn Fn() -> bool,
}
impl<'a> Service<'a> {
    /// The broker of this service. `tools` are the pins that the host registered.
    #[must_use]
    pub fn broker(ledger: &'a Ledger<'a>, tools: Tools) -> Broker<'a> {
        Broker::new(ledger.authority(), ledger.trust().broker_principals(), tools, Policy::shipped(), Approvals::Ledger { ledger, resume: None })
    }
    fn is_left_out(&self, path: &str) -> bool {
        let below = |f: &String| path.strip_prefix(f.as_str()).is_some_and(|r| r.is_empty() || r.starts_with('/'));
        is_evaluation(path) || self.left_out.iter().any(below)
    }

    /// Answers one message.
    ///
    /// # Errors
    /// The reason of every refusal. A job that ran and failed, or was ended, is an answer and not an error.
    pub fn answer(&self, m: &Request) -> Result<Value> {
        if m.command != "run" {
            return Err(DsiError::new(Kind::Usage, "unknown_command"));
        }
        if !self.ledger.is_current()? {
            return Err(DsiError::new(Kind::Refused, "trust_policy_changed"));
        }
        self.run(m).map_err(with_reason)
    }

    fn run(&self, m: &Request) -> Result<Value> {
        let v = &m.input;
        if !has_exact_keys(v, &KEYS) || !has_exact_keys(&v["actor"], &["id", "role", "kind"]) {
            return Err(malformed());
        }
        let argv: Vec<&str> = v["argv"].as_array().and_then(|l| l.iter().map(Value::as_str).collect()).ok_or_else(malformed)?;
        let (sha, cwd, wants) = (word(v, "base_sha")?, word(v, "cwd")?, v["return_changes"].as_bool().ok_or_else(malformed)?);
        let lease = match &v["lease"] {
            Value::Null => None,
            l => {
                let id = l["worktree_id"].as_str().filter(|x| is_id(x) && has_exact_keys(l, &["worktree_id", "fencing_token"]));
                Some((id.ok_or_else(malformed)?, as_count(&l["fencing_token"]).ok_or_else(malformed)?))
            }
        };
        let expected = match &v["tree_digest"] {
            Value::Null => None,
            d => Some(d.as_str().filter(|d| is_digest(d)).ok_or_else(malformed)?),
        };
        if m.revision.as_deref().is_some_and(|r| r != sha) {
            return Err(DsiError::new(Kind::Usage, "revision_is_not_the_base"));
        }
        if !is_revision(&sha) {
            return no("revision_not_pinned");
        }
        let limits = limits(&v["limits"], m.deadline_ms)?;
        let changes = changes(&v["changes"])?;
        if changes.iter().any(|c| self.is_left_out(&c.path)) {
            return Err(DsiError::new(Kind::Refused, "change_path_left_out"));
        }
        let who = Who { session: word(v, "session")?, actor: v["actor"].clone(), task_id: word(v, "task_id")?, purpose: word(v, "purpose")? };
        let desk = Desk { broker: &self.broker, runner: &self.runner, now: self.now };
        let held = lease.map(|(worktree_id, fencing_token)| Held { session: &who.session, worktree_id, fencing_token });
        if wants && held.is_none() {
            return no("lease_required");
        }
        if let Some(l) = held {
            must(self.broker.check_lease_base(l, &sha))?;
        }
        let (mut ws, hidden) = self.runner.create_workspace_without(&self.repo, &sha, &changes, &|files| left_out(files, &|p| self.is_left_out(p)))?;
        let tree = ws.tree_digest().to_owned();
        if expected.is_some_and(|d| d != tree) {
            self.runner.destroy(ws)?;
            return no("tree_mismatch");
        }
        let at = Place { path: if lease.is_some() { "worktree/" } else { "verification-root/" }, lease };
        let alone = || (self.alone)().then(|| "caller_gone".to_owned());
        let out = desk.run(&who, &mut ws, at, &argv, RunOptions { limits, cwd, check: Some(&alone), ..RunOptions::default() })?;
        let credentials = ws.masked.len();
        let accept = held.filter(|_| wants && out.can_harvest());
        let made = match accept {
            Some(_) => self.runner.harvest(&ws, &[], ChangeLimits::default()).map(Some),
            None => Ok(wants.then(Vec::new)),
        };
        // Nothing is handed over before the job is gone.
        self.runner.destroy(ws)?;
        let made = made?;
        if made.iter().flatten().any(|c| self.is_left_out(&c.path) || hidden.contains(&c.path)) {
            return Err(DsiError::new(Kind::Refused, "output_path_left_out"));
        }
        let made = made.map(|l| Value::Array(l.iter().map(Change::to_value).collect()));
        let changes_digest = made.as_ref().map(digest).transpose()?;
        if let Some(l) = accept {
            must(self.broker.accept_output_at_base(l, &sha, || Ok(())))?;
        }
        Ok(json!({
            "status": out.status.name(), "code": out.code, "exit_code": out.exit_code, "exit_signal": out.exit_signal, "stdout": out.stdout, "stderr": out.stderr,
            "truncated": out.code.as_deref() == Some("output_limit"), "receipt": out.receipt(), "tree_digest": tree, "fencing_token": lease.map(|l| l.1),
            "left_out": { "credentials": credentials, "protected": hidden.len() }, "changes_digest": changes_digest, "changes": made,
        }))
    }
}

fn limits(v: &Value, deadline_ms: u64) -> Result<Limits> {
    let mut l = Limits::from_value(v)?;
    if v["output_bytes"].is_null() {
        l.output_bytes = OUTPUT_BYTES;
    }
    if l.output_bytes > OUTPUT_BYTES {
        return Err(refusal("limit_out_of_range", "output_bytes"));
    }
    // Otherwise the caller would kill this program in the middle, and the whole reservation would stay charged.
    if u64::try_from(l.wall_ms).map_or(true, |w| w >= deadline_ms) { Err(DsiError::new(Kind::Usage, "limit_beyond_deadline")) } else { Ok(l) }
}

#[cfg(test)]
mod tests {
    use super::{RULES, read_rules};

    #[test]
    fn damaged_rules_are_no_rules() {
        assert!(read_rules(RULES).is_some());
        for (from, to) in [("evaluation-rules.v1", "x"), ("\"held\"", "\"other\""), ("\"exceptions\"", "\"other\""), ("(^|/)", "("), ("docs/evaluation/", "")] {
            let damaged = RULES.replace(from, to);
            assert!(damaged != RULES && read_rules(&damaged).is_none(), "{from}");
        }
        assert!(read_rules("").is_none());
    }
}
