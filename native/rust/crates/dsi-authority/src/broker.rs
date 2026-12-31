//! Deny-by-default capability broker (#3).
//!
//! A session belongs to one authenticated actor. Every operation then needs
//! [`Broker::authorize`], a grant, and [`Broker::redeem`]; long work calls
//! [`Broker::check`] until it ends. Each step reads durable state again, so a
//! halt, a revocation, an expiry or a lost lease takes effect on the next call,
//! in every process that shares the authority.
//!
//! The broker decides. It does not enforce by itself: an operation is bounded
//! only if the code that performs it can be reached solely through `redeem`.
use crate::fault::{Fault, Result};
use crate::ledger::{Context, Ledger};
use crate::side_files::random_hex;
use crate::store::{Authority, HALTS, Meta, Mode, NORMAL, REVOCABLE, URGENT};
use dsi_contracts::json::{MAX_SAFE_INTEGER as MAX_SAFE, parse};
use dsi_contracts::time::{utc_millis, utc_text};
use dsi_contracts::{canonical, digest};
use dsi_policy::approval::{At, Expected, approval_problem};
use dsi_policy::envelope::{SESSION_REQUEST, keyid_of, open};
use dsi_policy::paths::check_relative_path;
use dsi_policy::policy::{Limits, NEVER_OPERATIONS, Policy};
use dsi_policy::principals::{Principal, Principals};
use dsi_policy::shapes::hash;
use dsi_policy::shapes::{as_count, has_exact_keys, is_count, is_digest, is_id, is_revision, valid};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

/// A signed clock reset names a time. The clock of this host has to agree with it by then.
const CLOCK_AGREES_MS: i64 = 300_000;
/// How old a signed session request may be.
const SESSION_REQUEST_AGE_MS: i64 = 60_000;

fn deny<T>(code: &'static str) -> Result<T> {
    Err(Fault::Deny(code))
}

/// What an approval signs: every field that defines the effect of a permission request.
pub fn request_binding(permission: &Value) -> Option<String> {
    let mut effect = permission.as_object()?.clone();
    for k in ["id", "approval_digest", "requested_at", "expires_at"] {
        effect.remove(k);
    }
    digest(&Value::Object(effect)).ok()
}

/// A tool as the host has pinned it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pin {
    /// Its version.
    pub version: String,
    /// The digest of its content.
    pub digest: String,
}
/// The registered tools by name.
pub type Tools = BTreeMap<String, Pin>;
/// `{ name: { version, digest } }`. Any other form is refused.
pub fn tools_from(v: &Value) -> Option<Tools> {
    let one = |(name, t): (&String, &Value)| {
        let pin = Pin { version: t["version"].as_str()?.to_owned(), digest: t["digest"].as_str().filter(|d| is_digest(d))?.to_owned() };
        (is_id(name) && has_exact_keys(t, &["version", "digest"])).then(|| (name.clone(), pin))
    };
    v.as_object()?.iter().map(one).collect()
}

/// An answer of the broker. Without `value` it is a denial, whatever else it says.
#[derive(Clone, Debug)]
pub struct Decided<T> {
    /// `allowed` or the reason of the refusal.
    pub code: &'static str,
    /// None when the refusal could not be written into the audit. It is still a refusal.
    pub audit_id: Option<String>,
    /// Only there when it is allowed.
    pub value: Option<T>,
}
impl<T> Decided<T> {
    /// True when the authority said yes.
    pub fn allowed(&self) -> bool {
        self.value.is_some()
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
/// An open session. The token is known only to its owner.
pub struct Session {
    /// The secret. Only its digest is stored.
    pub token: String,
    /// Names the session in the audit. It opens nothing.
    pub session_ref: String,
    /// The epoch in which it was made. A later epoch ends it.
    pub epoch: i64,
}
#[derive(Clone, Debug, PartialEq, Eq)]
/// One permission for one use.
pub struct Grant {
    /// The secret name of the grant.
    pub grant_id: String,
    /// The operation that it allows.
    pub operation: String,
    /// The digest of the exact request.
    pub binding: String,
    /// Its end in milliseconds since 1970.
    pub expires_at: i64,
    /// The epoch in which it was made. A later epoch ends it.
    pub epoch: i64,
}
#[derive(Clone, Debug, PartialEq, Eq)]
/// The right to write in one worktree.
pub struct Lease {
    /// The worktree.
    pub worktree_id: String,
    /// The actor who holds it.
    pub holder: String,
    /// The commit that the work is based on.
    pub base_sha: String,
    /// Grows with every lease, so a late writer is recognised.
    pub fencing_token: i64,
    /// The epoch in which it was made. A later epoch ends it.
    pub epoch: i64,
    /// Its end in milliseconds since 1970.
    pub expires_at: i64,
}
/// Names a lease that the caller believes to hold.
#[derive(Clone, Copy, Debug)]
pub struct Held<'a> {
    /// The token of the session.
    pub session: &'a str,
    /// The worktree.
    pub worktree_id: &'a str,
    /// Grows with every lease, so a late writer is recognised.
    pub fencing_token: i64,
}
#[derive(Clone, Copy, Debug)]
/// What somebody asks for when a session starts.
pub struct Opening<'a> {
    /// The registered name.
    pub actor: &'a str,
    /// The role to take.
    pub role: &'a str,
    /// The purpose of the session.
    pub purpose: &'a str,
    /// The task.
    pub task_id: &'a str,
    /// The lifetime.
    pub ttl_ms: i64,
}
/// What a person signs for the authority itself.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Binding {
    /// The epoch in which it was made. A later epoch ends it.
    pub epoch: i64,
    /// The policy in force.
    pub policy_digest: String,
    /// The digest that an approval has to name.
    pub digest: String,
}

/// Which signed form of an approval counts.
#[derive(Clone, Copy)]
pub enum Approvals<'a> {
    /// `dsi.signed-decision.v1`, checked against the registered keys of the principals.
    SignedDecision,
    /// The envelope of the ledger, and only for an operation that the ledger has started. So one signature covers both,
    /// and neither can be used alone. `resume` holds the request fields for a restart or a clock reset: the ledger is
    /// halted then, so the decision is checked directly, and the new epoch makes it single use.
    Ledger {
        /// The ledger that holds the trust policy.
        ledger: &'a Ledger<'a>,
        /// What a decision to resume belongs to. Without it nobody can resume.
        resume: Option<&'a Context>,
    },
}

/// Row of `sessions`.
struct Row {
    session_ref: String,
    actor: String,
    role: String,
    duty: String,
    purpose: String,
    task_id: String,
    epoch: i64,
    expires_at: i64,
    revoked: bool,
    taint: i64,
    limits: String,
    used: String,
    reserved: String,
}
fn row(r: &rusqlite::Row) -> rusqlite::Result<Row> {
    Ok(Row {
        session_ref: r.get("session_ref")?,
        actor: r.get("actor")?,
        role: r.get("role")?,
        duty: r.get("duty")?,
        purpose: r.get("purpose")?,
        task_id: r.get("task_id")?,
        epoch: r.get("epoch")?,
        expires_at: r.get("expires_at")?,
        revoked: r.get::<_, i64>("revoked")? != 0,
        taint: r.get("taint")?,
        limits: r.get("limits")?,
        used: r.get("used")?,
        reserved: r.get("reserved")?,
    })
}
struct Live {
    operation: String,
    binding: String,
}

fn limits(text: &str) -> Result<Limits> {
    serde_json::from_str(text).ok().and_then(|v| Limits::from_value(&v)).ok_or(Fault::Authority("authority_unavailable"))
}
fn store(l: Limits) -> Result<String> {
    Ok(canonical(&l.to_value())?)
}

/// The form of a request: `{ permission, session, lease, approval }`, a shared `dsi.permission.v1` plus what only the host attaches.
fn well_formed(r: &Value) -> bool {
    let l = &r["lease"];
    has_exact_keys(r, &["permission", "session", "lease", "approval"])
        && valid("permission", &r["permission"])
        && r["session"].as_str().is_some_and(is_digest)
        && (l.is_null()
            || (has_exact_keys(l, &["worktree_id", "fencing_token"])
                && l["worktree_id"].as_str().is_some_and(is_id)
                && as_count(&l["fencing_token"]).is_some()))
}
fn text<'a>(v: &'a Value, k: &str) -> &'a str {
    v[k].as_str().unwrap_or_default()
}

/// Answers every request of an agent. Everything that no rule allows is refused.
pub struct Broker<'a> {
    a: &'a Authority,
    policy: Policy,
    principals: Principals,
    tools: Tools,
    approvals: Approvals<'a>,
}

impl<'a> Broker<'a> {
    /// A broker for these actors, tools and rules.
    pub fn new(a: &'a Authority, principals: Principals, tools: Tools, policy: Policy, approvals: Approvals<'a>) -> Self {
        Self { a, policy, principals, tools, approvals }
    }
    /// The digest of the policy in force.
    pub fn policy_digest(&self) -> &str {
        &self.policy.digest
    }
    /// The store below.
    pub fn authority(&self) -> &Authority {
        self.a
    }

    fn any_revoked(&self, actor: &str) -> Result<bool> {
        for n in self.principals.names(actor) {
            if self.a.is_revoked("actor", &n)? {
                return Ok(true);
            }
        }
        Ok(false)
    }
    /// True when this person or model was withdrawn under any name, or the key that they signed with.
    pub fn withdrawn(&self, actor: &str, key_id: Option<&str>) -> Result<bool> {
        Ok(self.any_revoked(actor)?
            || match key_id {
                Some(k) => self.a.is_revoked("signing-key", k)?,
                None => false,
            })
    }
    /// Who held the duty to write for a task, by name.
    pub fn writers_of(&self, task_id: &str) -> Result<Vec<String>> {
        self.a.all("SELECT actor FROM duties WHERE task_id = ? AND duty = 'write' ORDER BY actor", &[&task_id], |r| r.get(0))
    }
    /// Halted, or somebody is stopping everything right now.
    pub fn stopped(&self) -> Result<bool> {
        Ok(self.a.stopping() || self.a.meta()?.halted)
    }

    /// Runs `f` in one transaction. A denial rolls back what `f` did and is then audited in its own transaction, so a
    /// refusal never consumes an approval.
    fn decide<T>(
        &self,
        event: &str,
        fields: Map<String, Value>,
        mode: Mode,
        turns_clock_back: bool,
        mut f: impl FnMut(i64, &Meta) -> Result<(Value, T)>,
    ) -> Decided<T> {
        let entry = |at: i64, more: &Value, code: &str| {
            let mut e = fields.clone();
            e.extend(more.as_object().cloned().unwrap_or_default());
            e.extend([("at".to_owned(), at.into()), ("event".to_owned(), event.into()), ("code".to_owned(), code.into())]);
            Value::Object(e)
        };
        let run = self.a.tx(mode, |now, m| {
            let seen = m.last_seen_ms;
            let now = match now {
                Some(n) if turns_clock_back || n >= seen - self.policy.max_backward_ms => n,
                _ => return deny("clock_invalid"),
            };
            if !turns_clock_back {
                self.a.observe_time(now)?;
            }
            let at = if turns_clock_back { now } else { now.max(seen) };
            let (more, value) = f(at, m)?;
            Ok((self.a.audit(entry(at, &more, "allowed"))?, value))
        });
        let code = match run {
            Ok((audit_id, value)) => return Decided { code: "allowed", audit_id, value: Some(value) },
            Err(Fault::Deny(c)) => c,
            Err(Fault::Authority("halted")) => "halted",
            Err(_) => "authority_unavailable",
        };
        let written = self.a.tx(NORMAL, |now, m| {
            // The rollback of the refused call also undid its time. Keep it: otherwise turning the clock back revives
            // what just expired.
            let now = now.filter(|_| code != "clock_invalid");
            if let Some(t) = now {
                self.a.observe_time(t)?;
            }
            self.a.audit(entry(now.unwrap_or(0).max(m.last_seen_ms), &Value::Null, code))
        });
        let audit_id = match written {
            Ok(id) => id,
            Err(e) => {
                // Otherwise the authority is unusable. That is still a denial.
                if code == "halted" || e.code() == "halted" {
                    self.a.note_refusal(entry(0, &Value::Null, code));
                }
                None
            }
        };
        Decided { code, audit_id, value: None }
    }

    fn actor_ok(&self, actor: &str) -> Result<&Principal> {
        let Some(p) = self.principals.get(actor) else {
            return deny("actor_unknown");
        };
        if self.any_revoked(actor)? {
            return deny("actor_revoked");
        }
        Ok(p)
    }

    // ---------------------------------------------------------- sessions
    /// Only for a host that has authenticated `actor` itself. Everybody else uses [`Broker::open_session_signed`].
    pub fn open_session(&self, o: Opening) -> Decided<Session> {
        self.session_with(o, |_, _| Ok(None))
    }

    fn session_with(&self, o: Opening, mut proof: impl FnMut(i64, &Meta) -> Result<Option<Proof>>) -> Decided<Session> {
        let known = [o.actor, o.role, o.purpose, o.task_id].iter().all(|x| (1..=128).contains(&x.len()));
        // Names of a caller reach the audit only when they are registered.
        let fields = json!({
            "actor": if self.principals.get(o.actor).is_some() { o.actor } else { "unrecognised" },
            "role": if self.policy.roles.contains_key(o.role) { o.role } else { "unrecognised" },
            "task": known.then(|| hash(o.task_id)),
        });
        self.decide("session.open", map(fields), NORMAL, false, |now, m| {
            if !known || !is_count(o.ttl_ms) || o.ttl_ms == 0 || o.ttl_ms > self.policy.session_max_ttl_ms {
                return deny("request_malformed");
            }
            if m.halted {
                return deny("halted");
            }
            let proof = proof(now, m)?;
            let who = self.actor_ok(o.actor)?;
            let Some(role) = self.policy.roles.get(o.role) else { return deny("role_unknown") };
            if !who.roles.iter().any(|r| r == o.role) {
                return deny("role_not_held");
            }
            if !role.purposes.iter().any(|p| p == o.purpose) {
                return deny("purpose_not_allowed");
            }
            for name in self.principals.names(o.actor) {
                let held = self.a.all("SELECT duty FROM duties WHERE task_id = ? AND actor = ?", &[&o.task_id, &name], |r| r.get::<_, String>(0))?;
                if held.iter().any(|h| self.policy.duties_conflict(&role.duty, h)) {
                    return deny("separation_of_duties");
                }
            }
            self.a.run("INSERT OR IGNORE INTO duties VALUES (?, ?, ?)", &[&o.task_id, &o.actor, &role.duty])?;
            let token = random_hex(32)?;
            let session_ref = format!("s-{}", random_hex(8)?);
            let zero = store(Limits::default())?;
            // A session ends with the key that opened it.
            let ends = (now + o.ttl_ms).min(proof.as_ref().map_or(i64::MAX, |p| p.ends));
            if let Some(p) = proof {
                self.a.run("INSERT INTO approvals_used VALUES (?, ?, ?)", &[&proof_of(&session_ref), &p.body, &now])?;
            }
            self.a.run(
                "INSERT INTO sessions (token_hash, session_ref, actor, role, duty, purpose, task_id, epoch, expires_at, limits, used, reserved) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                &[
                    &hash(&token), &session_ref, &o.actor, &o.role, &role.duty, &o.purpose, &o.task_id, &m.epoch, &ends,
                    &store(role.limits)?, &zero, &zero,
                ],
            )?;
            Ok((json!({ "session": session_ref }), Session { token, session_ref, epoch: m.epoch }))
        })
    }

    /// A session for whoever holds a key that belongs to one registered principal alone. So a host cannot invent an
    /// actor. The request counts once, for a minute, and only in the epoch that it names.
    pub fn open_session_signed(&self, ledger: &Ledger, envelope: &Value) -> Decided<Session> {
        const KEYS: [&str; 9] = ["schema", "actor", "role", "purpose", "task_id", "ttl_ms", "nonce", "issued_at", "authority_epoch"];
        let refused = |code: &'static str| self.decide("session.open", map(json!({ "signed": true })), NORMAL, false, |_, _| deny(code));
        let trust = ledger.trust();
        let Some(key) = keyid_of(SESSION_REQUEST, envelope).and_then(|k| Some((k, trust.key_of(k)?))) else {
            return refused("session_signature");
        };
        let (keyid, key) = key;
        let Some(s) = open(SESSION_REQUEST, envelope, &key.key) else {
            return refused("session_signature");
        };
        let (Some(at), Some(epoch), Some(ttl_ms), true) = (
            s["issued_at"].as_str().and_then(utc_millis),
            as_count(&s["authority_epoch"]),
            as_count(&s["ttl_ms"]),
            has_exact_keys(&s, &KEYS) && s["schema"] == "dsi.session-request.v1" && s["nonce"].as_str().is_some_and(is_digest),
        ) else {
            return refused("request_malformed");
        };
        let actor = text(&s, "actor");
        let alone = trust.issuer(&key.issuer).is_some_and(|i| i.principals.as_slice() == [actor.to_owned()]);
        if !alone || !trust.principal(actor).is_some_and(|p| p.active) {
            return refused("session_signature");
        }
        let o = Opening { actor, role: text(&s, "role"), purpose: text(&s, "purpose"), task_id: text(&s, "task_id"), ttl_ms };
        self.session_with(o, |now, m| {
            if !ledger.is_current()? {
                return deny("trust_policy_changed");
            }
            if !key.active || now < key.from || now >= key.to || self.a.is_revoked("signing-key", keyid)? || self.a.is_revoked("actor", &key.issuer)? {
                return deny("session_signature");
            }
            if epoch != m.epoch {
                return deny("session_stale_epoch");
            }
            if now < at || now - at > SESSION_REQUEST_AGE_MS {
                return deny("request_expired");
            }
            // A slash is in no decision ID, so the two kinds of entries cannot meet.
            let used = format!("session/{}", text(&s, "nonce"));
            if self.a.exists("SELECT 1 FROM approvals_used WHERE approval_id = ?", &[&used])? {
                return deny("session_request_reused");
            }
            self.a.run("INSERT INTO approvals_used VALUES (?, ?, ?)", &[&used, &digest(envelope)?, &now])?;
            Ok(Some(Proof { body: canonical(&json!({ "key": keyid, "issuer": key.issuer, "policy": trust.digest }))?, ends: key.to }))
        })
    }

    /// Who can use a stolen key can also use every session that it opened. So these end when the key, or whoever vouches for
    /// it, is withdrawn, and when another trust policy is adopted.
    fn proof_ok(&self, session_ref: &str) -> Result<()> {
        let body = self.a.get("SELECT binding FROM approvals_used WHERE approval_id = ?", &[&proof_of(session_ref)], |r| r.get::<_, String>(0))?;
        // The host opened this one itself, see `open_session`.
        let Some(body) = body else { return Ok(()) };
        let p = parse(body.as_bytes()).map_err(|_| Fault::Authority("authority_unavailable"))?;
        if self.a.is_revoked("signing-key", text(&p, "key"))? || self.a.is_revoked("actor", text(&p, "issuer"))? {
            return deny("session_key_revoked");
        }
        if !self.a.exists("SELECT 1 FROM anchor.trust WHERE digest = ?", &[&text(&p, "policy")])? {
            return deny("trust_policy_changed");
        }
        Ok(())
    }

    fn session(&self, token: &str, now: i64, m: &Meta) -> Result<Row> {
        if m.halted {
            return deny("halted");
        }
        let Some(s) = self.a.get("SELECT * FROM sessions WHERE token_hash = ?", &[&hash(token)], row)? else {
            return deny("session_unknown");
        };
        if s.revoked {
            return deny("session_revoked");
        }
        if s.epoch != m.epoch {
            return deny("session_stale_epoch");
        }
        if now >= s.expires_at {
            return deny("session_expired");
        }
        self.actor_ok(&s.actor)?;
        self.proof_ok(&s.session_ref)?;
        Ok(s)
    }

    fn lease_current(&self, worktree: &str, token: i64, session_ref: &str, now: i64, epoch: i64) -> Result<bool> {
        self.a.exists(
            "SELECT 1 FROM leases WHERE worktree_id = ? AND state = 'active' AND fencing_token = ? AND session_ref = ? AND epoch = ? AND expires_at > ?",
            &[&worktree, &token, &session_ref, &epoch, &now],
        )
    }

    // ---------------------------------------------------------- requests
    /// A path in the permission is `<workspace>/<path>`; `<workspace>/` or a slash at the end grants the folder. `host`
    /// names a destination of the policy. Returns the decision and its record as a shared `dsi.decision.v1`. The record
    /// is null when there is no valid subject, or when the refusal has no audit entry to point to.
    pub fn authorize(&self, request: &Value) -> (Decided<Grant>, Value) {
        let good = well_formed(request);
        let p = &request["permission"];
        let binding = if good { request_binding(p) } else { None };
        let known = |yes: bool, name: &str| if yes { name.to_owned() } else { "unrecognised".to_owned() };
        let (actor, role, operation) = (text(&p["actor"], "id"), text(&p["actor"], "role"), text(p, "operation"));
        // Only registered names and digests reach the audit; never a path.
        let fields = match &binding {
            None => Map::new(),
            Some(b) => map(json!({
                "request": hash(text(p, "id")), "binding": b, "actor": known(self.principals.get(actor).is_some(), actor),
                "role": known(self.policy.roles.contains_key(role), role), "operation": known(self.policy.operations.contains_key(operation), operation),
            })),
        };
        let d = self.decide("authorize", fields, NORMAL, false, |now, m| match &binding {
            None => deny("request_malformed"),
            Some(b) => self.grant(request, b, now, m),
        });
        let record = if good { self.record(&d, p).unwrap_or(Value::Null) } else { Value::Null };
        (d, record)
    }

    fn grant(&self, r: &Value, binding: &str, now: i64, m: &Meta) -> Result<(Value, Grant)> {
        let policy = &self.policy;
        let p = &r["permission"];
        let (actor, role_name, operation) = (text(&p["actor"], "id"), text(&p["actor"], "role"), text(p, "operation"));
        let count = |v: &Value| as_count(v).ok_or(Fault::Deny("request_malformed"));
        let time = |k: &str| utc_millis(text(p, k)).ok_or(Fault::Deny("request_malformed"));

        let s = self.session(text(r, "session"), now, m)?;
        let kind = self.principals.get(actor).map(|x| x.kind.name());
        if s.actor != actor || s.role != role_name || s.purpose != text(p, "purpose") || s.task_id != text(p, "task_id") || kind != p["actor"]["kind"].as_str()
        {
            return deny("session_mismatch");
        }
        let ends = time("expires_at")?;
        if now >= ends {
            return deny("request_expired");
        }
        if time("requested_at")? > now + policy.max_backward_ms {
            return deny("request_not_yet_valid");
        }
        if ends - now > policy.grant_max_ttl_ms {
            return deny("request_lifetime");
        }
        let Some(role) = policy.roles.get(role_name) else {
            return deny("role_unknown");
        };
        if !self.principals.get(actor).is_some_and(|x| x.roles.iter().any(|r| r == role_name)) {
            return deny("role_not_held");
        }

        if NEVER_OPERATIONS.contains(&operation) {
            return deny("operation_forbidden");
        }
        let Some(op) = policy.operations.get(operation) else {
            return deny("operation_unknown");
        };
        if !role.operations.iter().any(|o| o == operation) {
            return deny("operation_not_allowed");
        }

        let tool = &p["tool"];
        if !op.tools.iter().any(|t| t == text(tool, "name")) {
            return deny("tool_not_allowed");
        }
        let Some(pin) = self.tools.get(text(tool, "name")) else {
            return deny("tool_unpinned");
        };
        if pin.version != text(tool, "version") || pin.digest != text(tool, "digest") {
            return deny("tool_mismatch");
        }
        if self.a.is_revoked("tool-digest", &pin.digest)? {
            return deny("tool_revoked");
        }

        let session_taint = usize::try_from(s.taint).map_err(|_| Fault::Authority("authority_unavailable"))?;
        let (taint, needs_lease) = self.scopes(p, op.mode.as_deref(), &op.workspaces, role, session_taint)?;
        let needs_approval = self.outbound(p, op.destinations.as_deref(), role.clearance, session_taint)?;

        let lease = if needs_lease {
            if r["lease"].is_null() {
                return deny("lease_required");
            }
            let (worktree, token) = (text(&r["lease"], "worktree_id"), count(&r["lease"]["fencing_token"])?);
            if !self.lease_current(worktree, token, &s.session_ref, now, m.epoch)? {
                return deny("lease_not_current");
            }
            Some((worktree, token))
        } else if !r["lease"].is_null() {
            return deny("request_malformed");
        } else {
            None
        };

        let b = &p["budget"];
        let cost = Limits([count(&b["max_steps"])?, count(&p["max_bytes"])?, count(&b["max_tokens"])?, count(&b["max_wall_ms"])?]);
        let reserved = limits(&s.reserved)?.plus(cost);
        let total = reserved.and_then(|x| x.plus(limits(&s.used).ok()?));
        let allowed = limits(&s.limits)?;
        let Some((reserved, _)) = reserved.zip(total).filter(|(_, t)| !t.exceeds(allowed)) else {
            return deny("budget_exhausted");
        };

        // A grant never outlives the approval or session behind it.
        let mut expires_at = ends.min(s.expires_at);
        let approval = &r["approval"];
        if needs_approval {
            let expected = Expected { actor: Some(actor), operation, subject_kind: "permission", binding };
            if let Some(why) = self.approval_problem(approval, expected, Some(p), now, m)? {
                return deny(why);
            }
            if p["approval_digest"] != digest(approval)?.as_str() {
                return deny("approval_mismatch");
            }
            let approval_ends = self.use_approval(approval, binding, now)?.1;
            expires_at = expires_at.min(approval_ends);
        } else if !approval.is_null() || !p["approval_digest"].is_null() {
            return deny("approval_unexpected");
        }

        let grant_id = format!("g-{}", random_hex(16)?);
        self.a.run(
            "INSERT INTO grants VALUES (?, ?, ?, ?, ?, ?, ?, 'issued', ?, ?, ?)",
            &[&grant_id, &s.session_ref, &operation, &pin.digest, &binding, &m.epoch, &expires_at, &store(cost)?, &lease.map(|l| l.0), &lease.map(|l| l.1)],
        )?;
        let taint = i64::try_from(taint).map_err(|_| Fault::Authority("authority_unavailable"))?;
        self.a.run("UPDATE sessions SET reserved = ?, taint = ? WHERE session_ref = ?", &[&store(reserved)?, &taint, &s.session_ref])?;
        let audit = json!({ "session": s.session_ref, "grant": hash(&grant_id) });
        Ok((audit, Grant { grant_id, operation: operation.to_owned(), binding: binding.to_owned(), expires_at, epoch: m.epoch }))
    }

    /// Checks every path. Gives the most sensitive class that the session has then read, and whether a lease is needed.
    fn scopes(&self, p: &Value, mode: Option<&str>, workspaces: &[String], role: &dsi_policy::policy::Role, session_taint: usize) -> Result<(usize, bool)> {
        let paths = p["paths"].as_array().map(Vec::as_slice).unwrap_or_default();
        if mode.is_some() && paths.is_empty() {
            return deny("path_required");
        }
        let (mut taint, mut needs_lease) = (session_taint, false);
        for scope in paths {
            let scope = scope.as_str().unwrap_or_default();
            let (workspace, rest) = scope.split_once('/').unwrap_or(("", scope));
            let rest = rest.strip_suffix('/').unwrap_or(rest);
            if let Some(bad) = Some(rest).filter(|r| !r.is_empty()).and_then(check_relative_path) {
                return deny(bad);
            }
            let (Some(held), Some(w), true) =
                (role.workspaces.get(workspace), self.policy.workspaces.get(workspace), workspaces.iter().any(|x| x == workspace))
            else {
                return deny("workspace_not_allowed");
            };
            let Some(mode) = mode.filter(|x| held.iter().any(|h| h == x) && w.modes.iter().any(|h| h == x)) else {
                return deny("mode_not_allowed");
            };
            if w.rank > role.clearance {
                return deny("data_class_exceeds_clearance");
            }
            if mode == "read" {
                taint = taint.max(w.rank);
            } else if mode == "write" && session_taint > w.rank && !w.lease {
                // A session that read internal data must not write it to a lower class.
                return deny("session_tainted");
            }
            needs_lease |= w.lease;
        }
        Ok((taint, needs_lease))
    }

    /// Checks what leaves. Gives whether a person has to approve it.
    fn outbound(&self, p: &Value, destinations: Option<&[String]>, clearance: usize, session_taint: usize) -> Result<bool> {
        let inputs = p["inputs"].as_array().map(Vec::as_slice).unwrap_or_default();
        let bytes = inputs.iter().try_fold(0i64, |n, x| n.checked_add(as_count(&x["bytes"])?));
        if bytes.is_none_or(|n| as_count(&p["max_bytes"]).is_none_or(|max| n > max)) {
            return deny("request_malformed");
        }
        let mut top = None;
        for x in inputs {
            // A class that the policy does not know is no lower class.
            let Some(rank) = self.policy.rank(text(x, "classification")) else {
                return deny("data_class_exceeds_clearance");
            };
            top = top.max(Some(rank));
        }
        if top > Some(clearance) {
            return deny("data_class_exceeds_clearance");
        }
        let host = p["host"].as_str();
        let Some(destinations) = destinations else {
            return if host.is_none() { Ok(false) } else { deny("destination_not_allowed") };
        };
        let Some(host) = host else { return deny("destination_required") };
        let Some(dest) = self.policy.destinations.get(host).filter(|_| destinations.iter().any(|d| d == host)) else {
            return deny("destination_not_allowed");
        };
        if !dest.enabled {
            return deny("destination_disabled");
        }
        if inputs.is_empty() {
            return deny("payload_required");
        }
        if top > Some(dest.clearance) {
            return deny("payload_exceeds_destination");
        }
        // The declared class is a claim; what the session has read is a fact.
        if session_taint > dest.clearance {
            return deny("session_tainted");
        }
        Ok(dest.approval)
    }

    fn approval_problem(&self, a: &Value, expected: Expected, permission: Option<&Value>, now: i64, m: &Meta) -> Result<Option<&'static str>> {
        match self.approvals {
            Approvals::SignedDecision => {
                let at = At { epoch: m.epoch, now, max_age_ms: self.policy.approval_max_age_ms, policy_digest: &self.policy.digest };
                Ok(approval_problem(a, &self.principals, expected, at))
            }
            Approvals::Ledger { ledger, resume } => {
                if a.is_null() {
                    return Ok(Some("approval_required"));
                }
                if ["authority_resume", "clock_reset"].contains(&expected.operation) {
                    let Some(c) = resume else { return Ok(Some("approver_not_authorized")) };
                    let request = c.request(expected.operation, "authority", "permission", expected.binding);
                    return ledger.authority_problem(a, &request, now, m.epoch);
                }
                match permission {
                    None => Ok(Some("approval_malformed")),
                    Some(p) => ledger.approval_problem(a, expected, p, now, m.epoch),
                }
            }
        }
    }
    /// Marks a checked approval as used. Gives who signed and when it ends.
    fn use_approval(&self, a: &Value, binding: &str, now: i64) -> Result<(String, i64)> {
        let decision = match self.approvals {
            Approvals::SignedDecision => a["decision"].clone(),
            Approvals::Ledger { .. } => crate::ledger::statement(a)["decision"].clone(),
        };
        let (id, by) = (text(&decision, "id"), text(&decision["decided_by"], "id"));
        if self.any_revoked(by)? {
            return deny("approver_not_authorized");
        }
        if self.a.is_revoked("approval", id)? {
            return deny("approval_revoked");
        }
        if self.a.exists("SELECT 1 FROM approvals_used WHERE approval_id = ?", &[&id])? {
            return deny("approval_reused");
        }
        self.a.run("INSERT INTO approvals_used VALUES (?, ?, ?)", &[&id, &binding, &now])?;
        let ends = decision["expires_at"].as_str().and_then(utc_millis).ok_or(Fault::Deny("approval_malformed"))?;
        Ok((by.to_owned(), ends))
    }

    fn record(&self, d: &Decided<Grant>, permission: &Value) -> Option<Value> {
        let id = d.audit_id.as_ref()?;
        let at = self.a.meta().ok()?.last_seen_ms;
        Some(json!({
            "schema": "dsi.decision.v1", "id": id, "kind": "permission", "subject": { "kind": "permission", "digest": digest(permission).ok()? },
            "outcome": if d.allowed() { "allow" } else { "deny" }, "reason": d.code,
            "decided_by": { "id": "capability-broker", "role": "capability-broker", "kind": "tool" }, "policy_digest": self.policy.digest, "evidence_ids": [],
            "decided_at": utc_text(at)?, "expires_at": utc_text(d.value.as_ref().map_or(at + 1, |g| g.expires_at))?,
        }))
    }

    fn live_grant(&self, id: &str, state: &str, now: i64, m: &Meta) -> Result<Live> {
        if m.halted {
            return deny("halted");
        }
        type G = (String, String, String, i64, i64, String, String, Option<String>, Option<i64>);
        let read = |r: &rusqlite::Row| -> rusqlite::Result<G> {
            Ok((
                r.get("state")?,
                r.get("operation")?,
                r.get("binding")?,
                r.get("epoch")?,
                r.get("expires_at")?,
                r.get("tool_digest")?,
                r.get("session_ref")?,
                r.get("lease_worktree")?,
                r.get("lease_token")?,
            ))
        };
        let Some((now_state, operation, binding, epoch, ends, tool, session_ref, worktree, token)) =
            self.a.get("SELECT * FROM grants WHERE grant_id = ?", &[&id], read)?
        else {
            return deny("grant_unknown");
        };
        if now_state == "revoked" {
            return deny("grant_revoked");
        }
        if now_state != state {
            return deny(if state == "issued" { "grant_not_issued" } else { "grant_not_active" });
        }
        if epoch != m.epoch {
            return deny("grant_stale_epoch");
        }
        if now >= ends {
            return deny("grant_expired");
        }
        if self.a.is_revoked("tool-digest", &tool)? {
            return deny("tool_revoked");
        }
        let Some(s) = self.a.get("SELECT * FROM sessions WHERE session_ref = ?", &[&session_ref], row)?.filter(|s| !s.revoked) else {
            return deny("session_revoked");
        };
        if now >= s.expires_at {
            return deny("session_expired");
        }
        self.actor_ok(&s.actor)?;
        self.proof_ok(&s.session_ref)?;
        if let Some(w) = worktree
            && !self.lease_current(&w, token.unwrap_or(-1), &session_ref, now, m.epoch)?
        {
            return deny("lease_not_current");
        }
        Ok(Live { operation, binding })
    }

    /// Called by the code that performs the operation, immediately before it. `request` is what is about to be done; it
    /// must hash to what was allowed. Gives the operation.
    pub fn redeem(&self, grant_id: &str, request: &Value) -> Decided<String> {
        self.decide("redeem", map(json!({ "grant": hash(grant_id) })), NORMAL, false, |now, m| {
            let g = self.live_grant(grant_id, "issued", now, m)?;
            if !well_formed(request) || request_binding(&request["permission"]).as_ref() != Some(&g.binding) {
                return deny("grant_mismatch");
            }
            self.a.run("UPDATE grants SET state = 'redeemed' WHERE grant_id = ?", &[&grant_id])?;
            Ok((Value::Null, g.operation))
        })
    }

    /// Cheap read-only poll for running work; no audit entry. None while the work may go on, else a code.
    pub fn check(&self, grant_id: &str) -> Option<&'static str> {
        if self.a.stopping() {
            return Some("halted");
        }
        let asked = self.a.read(|| {
            let m = self.a.same_moment()?;
            match self.a.now().filter(|n| *n >= m.last_seen_ms - self.policy.max_backward_ms) {
                None => deny("clock_invalid"),
                Some(now) => self.live_grant(grant_id, "redeemed", now.max(m.last_seen_ms), &m).map(|_| ()),
            }
        });
        match asked {
            Ok(()) => None,
            Err(Fault::Deny(c)) => Some(c),
            Err(_) => Some("authority_unavailable"),
        }
    }

    /// Replaces the reservation with what was used and gives the new sum. Works after a halt or expiry, because spent
    /// resources stay spent. A second call is refused. A grant that is never settled keeps its full reservation charged.
    pub fn settle(&self, grant_id: &str, actual: &Value) -> Decided<Limits> {
        self.decide("settle", map(json!({ "grant": hash(grant_id) })), URGENT, false, |_, _| {
            let Some(actual) = Limits::from_value(actual) else {
                return deny("request_malformed");
            };
            let read = |r: &rusqlite::Row| Ok((r.get::<_, String>("state")?, r.get::<_, String>("session_ref")?, r.get::<_, String>("cost")?));
            let Some((state, session_ref, cost)) = self.a.get("SELECT * FROM grants WHERE grant_id = ?", &[&grant_id], read)? else {
                return deny("grant_unknown");
            };
            if state == "settled" {
                return deny("grant_not_active");
            }
            let gone = Fault::Authority("authority_unavailable");
            let s = self.a.get("SELECT * FROM sessions WHERE session_ref = ?", &[&session_ref], row)?.ok_or(gone)?;
            // A sum that no longer fits stays at the top, so the budget is spent and not free again.
            let (mut used, before) = (actual, limits(&s.used)?);
            for (n, b) in used.0.iter_mut().zip(before.0) {
                *n = n.saturating_add(b).min(MAX_SAFE);
            }
            let reserved = limits(&s.reserved)?.minus(limits(&cost)?).ok_or(Fault::Authority("authority_unavailable"))?;
            self.a.run("UPDATE sessions SET used = ?, reserved = ? WHERE session_ref = ?", &[&store(used)?, &store(reserved)?, &session_ref])?;
            self.a.run("UPDATE grants SET state = 'settled' WHERE grant_id = ?", &[&grant_id])?;
            Ok((json!({ "used": actual.to_value() }), used))
        })
    }

    // ---------------------------------------------------------- withdrawal
    /// Emergency stop. Needs no approval: stopping is always allowed. If it fails halfway, everything stays refused until
    /// it is repeated.
    pub fn halt(&self, by: &str, reason: &str) -> Result<Option<String>> {
        // On a full disk the halt itself may still work.
        let _ = self.a.announce_stop();
        let mut stops = vec![];
        let id = self.admin("halt", by, json!({ "reason": hash(reason) }), HALTS, |_| {
            // Whoever asks after this moment has to finish their own stop.
            stops = self.a.stops();
            self.a.run("UPDATE meta SET halted = 1", &[])?;
            self.a.bump_epoch()?;
            // The new epoch has ended all of these. Damage to their tables must not keep the halt from becoming durable.
            self.a.tidy("UPDATE grants SET state = 'revoked' WHERE state IN ('issued','redeemed')", &[])?;
            self.a.tidy("UPDATE leases SET state = 'released' WHERE state = 'active'", &[])?;
            self.a.tidy("UPDATE sessions SET revoked = 1", &[])
        })?;
        self.a.end_stop(&stops);
        // The stop has succeeded without this. Whatever stays behind is shown in the status and taken along next time.
        let _ = self.a.record_refusals();
        Ok(id)
    }

    /// Withdraws an actor, a key, a tool, an approval or a record, and everything that rests on it.
    pub fn revoke(&self, kind: &str, id: &str, by: &str, reason: &str) -> Result<Option<String>> {
        if !REVOCABLE.contains(&kind) || id.is_empty() || id.len() > 256 {
            return Err(Fault::Authority("revocation_invalid"));
        }
        let short: String = reason.chars().take(64).collect();
        self.admin("revoke", by, json!({ "kind": kind, "id": hash(id), "reason": hash(reason) }), URGENT, |now| {
            self.a.run("INSERT OR IGNORE INTO anchor.revoked VALUES (?, ?, ?, ?)", &[&kind, &id, &short, &now])?;
            self.a.must(self.a.is_revoked(kind, id)?)
        })
    }

    /// Ends one session with its grants and leases.
    pub fn revoke_session(&self, session_ref: &str, by: &str) -> Result<Option<String>> {
        self.admin("session.revoke", by, json!({ "session": hash(session_ref) }), URGENT, |_| {
            // On damaged tables this halts everything instead, see Authority::tx().
            self.a.tidy("UPDATE sessions SET revoked = 1 WHERE session_ref = ?", &[&session_ref])?;
            self.a.tidy("UPDATE grants SET state = 'revoked' WHERE session_ref = ? AND state IN ('issued','redeemed')", &[&session_ref])?;
            self.a.tidy("UPDATE leases SET state = 'released' WHERE session_ref = ?", &[&session_ref])?;
            // A halt has ended the session and its grants anyway.
            let left = "SELECT 1 FROM sessions WHERE session_ref = ?1 AND revoked = 0 UNION ALL SELECT 1 FROM grants WHERE session_ref = ?1 AND state IN ('issued','redeemed')
                UNION ALL SELECT 1 FROM leases WHERE session_ref = ?1 AND state = 'active' LIMIT 1";
            self.a.must(self.a.meta()?.halted || !self.a.exists(left, &[&session_ref])?)
        })
    }

    /// Stopping must work with a bad clock, so no clock check here.
    fn admin(&self, event: &str, by: &str, fields: Value, mode: Mode, mut f: impl FnMut(i64) -> Result<()>) -> Result<Option<String>> {
        self.a.tx(mode, |now, m| {
            let at = now.unwrap_or(0).max(m.last_seen_ms);
            f(at)?;
            let mut e = fields.clone();
            e["at"] = at.into();
            e["event"] = event.into();
            e["by"] = by.chars().take(128).collect::<String>().into();
            e["code"] = "done".into();
            self.a.audit(e)
        })
    }

    // ---------------------------------------------------------- restart
    fn signed_by(&self, approval: &Value, operation: &str, binding: &str, now: i64, m: &Meta) -> Result<String> {
        let expected = Expected { actor: None, operation, subject_kind: "permission", binding };
        if let Some(why) = self.approval_problem(approval, expected, None, now, m)? {
            return deny(why);
        }
        Ok(self.use_approval(approval, binding, now)?.0)
    }

    /// What a person signs after the clock of this host ran ahead and was corrected. `to` is the right time, as a UTC
    /// text, so the person states it. Bound to the epoch and to the time that is remembered, so usable once.
    pub fn clock_binding(&self, to: &str) -> Result<Binding> {
        let m = self.a.read(|| self.a.meta())?;
        let v = json!({ "operation": "clock_reset", "epoch": m.epoch, "ahead": m.last_seen_ms, "to": to, "policy": self.policy.digest });
        Ok(Binding { epoch: m.epoch, policy_digest: self.policy.digest.clone(), digest: digest(&v)? })
    }
    /// Works only while halted, and leaves everything halted: work starts again with [`Broker::resume`] and its own signature.
    pub fn reset_clock(&self, approval: &Value, to: &str) -> Decided<()> {
        self.decide("clock.reset", Map::new(), NORMAL, true, |now, m| {
            if !m.halted {
                return deny("not_halted");
            }
            if utc_millis(to).is_none_or(|t| (now - t).abs() > CLOCK_AGREES_MS) {
                return deny("clock_not_confirmed");
            }
            if now >= m.last_seen_ms - self.policy.max_backward_ms {
                return deny("clock_not_ahead");
            }
            let who = self.signed_by(approval, "clock_reset", &self.clock_binding(to)?.digest, now, m)?;
            self.a.turn_back(now)?;
            Ok((json!({ "approver": who, "from": m.last_seen_ms }), ()))
        })
    }

    /// What a person signs to resume: bound to this epoch, so usable once.
    pub fn resume_binding(&self) -> Result<Binding> {
        let epoch = self.a.meta()?.epoch;
        let v = json!({ "operation": "authority_resume", "epoch": epoch, "policy": self.policy.digest });
        Ok(Binding { epoch, policy_digest: self.policy.digest.clone(), digest: digest(&v)? })
    }
    /// Ends a halt, with the approval of a person for exactly this state.
    pub fn resume(&self, approval: &Value) -> Decided<()> {
        let _ = self.a.record_refusals();
        self.decide("resume", Map::new(), NORMAL, false, |now, m| {
            let who = self.signed_by(approval, "authority_resume", &self.resume_binding()?.digest, now, m)?;
            if !m.halted {
                return deny("approval_reused");
            }
            // Work does not start again on a history that somebody changed. A restore is the way out.
            if !self.a.verify_audit()?.ok() {
                return deny("audit_broken");
            }
            self.a.run("UPDATE meta SET halted = 0", &[])?;
            self.a.bump_epoch()?;
            Ok((json!({ "approver": who }), ()))
        })
    }

    // ---------------------------------------------------------- leases
    /// One active writer for each worktree. An expired lease may be taken over; its token is then dead.
    pub fn acquire_lease(&self, session: &str, worktree_id: &str, base_sha: &str, ttl_ms: i64) -> Decided<Lease> {
        let ok = is_id(worktree_id) && is_revision(base_sha) && is_count(ttl_ms) && ttl_ms > 0;
        self.decide("lease.acquire", map(json!({ "worktree": ok.then(|| hash(worktree_id)) })), NORMAL, false, |now, m| {
            if !ok || ttl_ms > self.policy.grant_max_ttl_ms {
                return deny("request_malformed");
            }
            let s = self.session(session, now, m)?;
            if s.duty != "write" {
                return deny("operation_not_allowed");
            }
            let held = "SELECT 1 FROM leases WHERE worktree_id = ? AND state = 'active' AND epoch = ? AND expires_at > ?";
            if self.a.exists(held, &[&worktree_id, &m.epoch, &now])? {
                return deny("lease_not_current");
            }
            let fencing_token = self.a.next_fence()?;
            let expires_at = (now + ttl_ms).min(s.expires_at);
            self.a.run(
                "INSERT OR REPLACE INTO leases VALUES (?, ?, ?, ?, ?, ?, ?, 'active')",
                &[&worktree_id, &s.actor, &s.session_ref, &base_sha, &fencing_token, &m.epoch, &expires_at],
            )?;
            let audit = json!({ "session": s.session_ref, "fencing_token": fencing_token });
            let lease =
                Lease { worktree_id: worktree_id.to_owned(), holder: s.actor, base_sha: base_sha.to_owned(), fencing_token, epoch: m.epoch, expires_at };
            Ok((audit, lease))
        })
    }
    fn lease_op<T>(&self, event: &str, l: Held, mut f: impl FnMut(i64, &Row) -> Result<T>) -> Decided<T> {
        self.decide(event, Map::new(), NORMAL, false, |now, m| {
            let s = self.session(l.session, now, m)?;
            if !self.lease_current(l.worktree_id, l.fencing_token, &s.session_ref, now, m.epoch)? {
                return deny("lease_not_current");
            }
            Ok((json!({ "session": s.session_ref, "fencing_token": l.fencing_token }), f(now, &s)?))
        })
    }
    /// Gives the new end.
    pub fn renew_lease(&self, l: Held, ttl_ms: i64) -> Decided<i64> {
        self.lease_op("lease.renew", l, |now, s| {
            if !is_count(ttl_ms) || ttl_ms == 0 || ttl_ms > self.policy.grant_max_ttl_ms {
                return deny("request_malformed");
            }
            let expires_at = (now + ttl_ms).min(s.expires_at);
            self.a.run("UPDATE leases SET expires_at = ? WHERE worktree_id = ?", &[&expires_at, &l.worktree_id])?;
            Ok(expires_at)
        })
    }
    /// Gives the lease back.
    pub fn release_lease(&self, l: Held) -> Decided<()> {
        self.lease_op("lease.release", l, |_, _| self.a.run("UPDATE leases SET state = 'released' WHERE worktree_id = ?", &[&l.worktree_id]).map(|_| ()))
    }
    /// Checks the current holder and the immutable base before a worker opens the leased tree.
    pub fn check_lease_base(&self, l: Held, base_sha: &str) -> Decided<()> {
        self.lease_op("lease.check_base", l, |_, _| self.require_lease_base(l, base_sha))
    }
    fn require_lease_base(&self, l: Held, base_sha: &str) -> Result<()> {
        if self.a.exists("SELECT 1 FROM leases WHERE worktree_id = ? AND base_sha = ?", &[&l.worktree_id, &base_sha])? {
            Ok(())
        } else {
            deny("revision_changed")
        }
    }
    /// Accepts output only while the same holder, fence and pinned base still match in one transaction.
    pub fn accept_output_at_base<T>(&self, l: Held, base_sha: &str, mut accept: impl FnMut() -> Result<T>) -> Decided<T> {
        self.lease_op("lease.accept", l, |_, _| {
            self.require_lease_base(l, base_sha)?;
            accept()
        })
    }
    /// The fencing check at the moment output is accepted. `accept` runs inside the transaction, so nobody else can take
    /// the worktree meanwhile.
    pub fn accept_output<T>(&self, l: Held, mut accept: impl FnMut() -> Result<T>) -> Decided<T> {
        self.lease_op("lease.accept", l, |_, _| accept())
    }
}

/// The key behind a session, and until when it counts.
struct Proof {
    body: String,
    ends: i64,
}
/// A slash is in no decision ID, and no nonce starts like this.
fn proof_of(session_ref: &str) -> String {
    format!("session/key/{session_ref}")
}

pub(crate) fn map(v: Value) -> Map<String, Value> {
    match v {
        Value::Object(m) => m,
        _ => Map::new(),
    }
}
