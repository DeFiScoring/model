//! Synthetic people, tools, policy and clock. The keys are made per run and
//! authorize nothing outside the test process.
#![allow(dead_code)]
use dsi_authority::broker::{request_binding, tools_from, Approvals, Broker, Opening, Session, Tools};
use dsi_authority::ledger::{Act, Begun, Context, Effect, Ledger, Ran, State, Ticket};
use dsi_authority::store::{Authority, Clock, Dirs, ANCHOR_FILE, DB_FILE};
use dsi_policy::approval::sign_decision;
use dsi_policy::canonical::digest;
use dsi_policy::decision::{statement_for, Request};
use dsi_policy::envelope::{seal, AUTHORIZATION};
use dsi_policy::error::DsiError;
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use dsi_policy::signing::{public_key_text, SigningKey};
use dsi_policy::time::utc_text;
use dsi_policy::trust::{rule, Trust, OPERATIONS};
use rusqlite::Connection;
use serde_json::{json, Map, Value};
use std::cell::Cell;
use std::collections::BTreeMap;
use std::path::Path;
use std::sync::atomic::{AtomicI64, Ordering::SeqCst};
use std::sync::Arc;
use tempfile::TempDir;

pub const T0: i64 = 1_900_000_000_000;
pub const MINUTE: i64 = 60_000;
pub const HOUR: i64 = 60 * MINUTE;
pub const YEAR: i64 = 365 * 24 * HOUR;
/// The role that hands work to a person, and so the only one that may submit.
pub const SUBMITTER: &str = "pr-submitter";
pub const ANALYST: &str = "repository-analyst";
pub const WRITER: &str = "python-ml-engineer";
pub const REVIEWER: &str = "independent-code-reviewer";
pub const REPO: &str = "synthetic-owner/synthetic-repo";
pub const TOOL_NAMES: [&str; 10] = [
    "repo-reader",
    "knowledge-reader",
    "catalog-reader",
    "task-ledger",
    "model-gateway",
    "worktree-editor",
    "sandbox-runner",
    "store-writer",
    "store-reader",
    "pr-submitter",
];

pub fn sha() -> String {
    "a".repeat(40)
}
pub fn d(s: &str) -> String {
    digest(&json!(format!("synthetic:{s}"))).unwrap()
}
pub fn utc(ms: i64) -> String {
    utc_text(ms).unwrap()
}
pub fn new_key() -> SigningKey {
    let mut b = [0; 32];
    getrandom::fill(&mut b).unwrap();
    SigningKey::from_bytes(&b)
}
pub fn all_tools() -> Tools {
    let one = |n: &&str| {
        (
            (*n).to_owned(),
            json!({ "version": "1.0.0", "digest": digest(&json!(format!("synthetic-tool:{n}"))).unwrap() }),
        )
    };
    tools_from(&Value::Object(TOOL_NAMES.iter().map(one).collect())).unwrap()
}
/// Puts every field of `over` into `v`. Fields inside other objects are named by their path with dots.
pub fn with(mut v: Value, over: Value) -> Value {
    for (path, x) in over.as_object().unwrap() {
        let mut at = &mut v;
        for k in path.split('.') {
            at = at.as_object_mut().unwrap().entry(k).or_insert(Value::Null);
        }
        *at = x.clone();
    }
    v
}

/// A clock that a test turns. NONE stands for a clock that gives no usable number.
#[derive(Clone)]
pub struct Hands(Arc<AtomicI64>);
pub const NONE: i64 = i64::MIN;
impl Hands {
    pub fn at(t: i64) -> Self {
        Self(Arc::new(AtomicI64::new(t)))
    }
    pub fn t(&self) -> i64 {
        self.0.load(SeqCst)
    }
    pub fn set(&self, t: i64) {
        self.0.store(t, SeqCst);
    }
    pub fn add(&self, ms: i64) {
        self.0.fetch_add(ms, SeqCst);
    }
    pub fn clock(&self) -> Clock {
        let c = self.clone();
        Box::new(move || Some(c.t()).filter(|t| *t != NONE))
    }
}

/// A new authority in its own folder.
pub struct State0 {
    pub root: TempDir,
    pub dirs: Dirs,
    pub clock: Hands,
    a: Option<Authority>,
}
impl State0 {
    pub fn new(start: i64) -> Self {
        let root = tempfile::Builder::new().prefix("dsi-authority-").tempdir().unwrap();
        let dirs = Dirs::new(root.path().join("authority"), root.path().join("anchor"));
        let clock = Hands::at(start);
        let a = Some(Authority::create(&dirs, clock.clock()).unwrap());
        Self { root, dirs, clock, a }
    }
    pub fn a(&self) -> &Authority {
        self.a.as_ref().expect("closed by the test")
    }
    pub fn close(&mut self) {
        self.a = None;
    }
    pub fn set(&mut self, a: Authority) {
        self.a = Some(a);
    }
    pub fn open(&self) -> Authority {
        self.try_open().unwrap()
    }
    pub fn try_open(&self) -> Result<Authority, dsi_authority::fault::Fault> {
        Authority::open(&self.dirs, self.clock.clock())
    }
    pub fn recover(&self) -> Result<(Authority, i64), &'static str> {
        Authority::recover(&self.dirs, self.clock.clock()).map_err(|e| e.code())
    }
    pub fn path(&self, name: &str) -> std::path::PathBuf {
        self.root.path().join(name)
    }
    /// Somebody else at the files, without this module.
    pub fn db(&self) -> Connection {
        raw(&self.dirs.dir)
    }
    pub fn edit(&self, sql: &str) {
        self.db().execute_batch(sql).unwrap();
    }
    pub fn edit_anchor(&self, sql: &str) {
        Connection::open(self.dirs.anchor.join(ANCHOR_FILE)).unwrap().execute_batch(sql).unwrap();
    }
    pub fn number(&self, sql: &str) -> i64 {
        self.db().query_row(sql, [], |r| r.get(0)).unwrap()
    }
    pub fn text(&self, sql: &str) -> String {
        self.db().query_row(sql, [], |r| r.get(0)).unwrap()
    }
    pub fn bodies(&self) -> Vec<Value> {
        let db = self.db();
        let mut s = db.prepare("SELECT body FROM audit ORDER BY seq").unwrap();
        let l = s.query_map([], |r| r.get::<_, String>(0)).unwrap();
        l.map(|b| serde_json::from_str(&b.unwrap()).unwrap()).collect()
    }
    pub fn events(&self, name: &str) -> Vec<Value> {
        self.bodies().into_iter().filter(|b| b["event"] == name).collect()
    }
    pub fn whole(&self) -> bool {
        self.a().verify_audit().unwrap().ok()
    }
    pub fn copy_to(&self, name: &str) -> std::path::PathBuf {
        let to = self.path(name);
        copy_dir(&self.dirs.dir, &to);
        to
    }
}
pub fn raw(dir: &Path) -> Connection {
    let c = Connection::open(dir.join(DB_FILE)).unwrap();
    c.busy_timeout(std::time::Duration::from_secs(10)).unwrap();
    c
}
pub fn copy_dir(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for e in std::fs::read_dir(from).unwrap() {
        let e = e.unwrap();
        std::fs::copy(e.path(), to.join(e.file_name())).unwrap();
    }
}

/// For the first approval format: four principals and one person.
pub struct H {
    pub s: State0,
    pub owner: SigningKey,
    pub agent: SigningKey,
    pub principals: Value,
    pub tools: Tools,
}
impl std::ops::Deref for H {
    type Target = State0;
    fn deref(&self) -> &State0 {
        &self.s
    }
}
impl std::ops::DerefMut for H {
    fn deref_mut(&mut self) -> &mut State0 {
        &mut self.s
    }
}
#[derive(Clone)]
pub struct Opened {
    pub session: String,
    pub session_ref: String,
    pub task_id: String,
}
impl H {
    pub fn new() -> Self {
        Self::at(T0)
    }
    pub fn at(start: i64) -> Self {
        let (owner, agent) = (new_key(), new_key());
        let roles: Vec<String> = Policy::shipped().roles.keys().cloned().collect();
        let principals = json!({
            "agent-a": { "kind": "model", "roles": roles }, "agent-b": { "kind": "model", "roles": roles },
            "agent-narrow": { "kind": "model", "roles": [ANALYST], "public_key": public_key_text(&agent.verifying_key()) },
            "owner-1": { "kind": "human", "approves": ["pr_submit", "authority_resume"], "public_key": public_key_text(&owner.verifying_key()) },
        });
        Self {
            s: State0::new(start),
            owner,
            agent,
            principals,
            tools: all_tools(),
        }
    }
    /// The owner of this one may also confirm the time.
    pub fn may_reset_clock(mut self) -> Self {
        self.principals["owner-1"]["approves"].as_array_mut().unwrap().push("clock_reset".into());
        self
    }
    pub fn broker(&self) -> Broker<'_> {
        self.broker_on(self.a())
    }
    pub fn broker_on<'a>(&self, a: &'a Authority) -> Broker<'a> {
        Broker::new(
            a,
            Principals::from_value(&self.principals).unwrap(),
            self.tools.clone(),
            Policy::shipped(),
            Approvals::SignedDecision,
        )
    }
    pub fn open_as(&self, actor: &str, role: &str, task: &str) -> Result<Session, &'static str> {
        self.open_on(&self.broker(), actor, role, task, HOUR)
    }
    pub fn open_on(&self, b: &Broker, actor: &str, role: &str, task: &str, ttl_ms: i64) -> Result<Session, &'static str> {
        let purpose = Policy::shipped().roles.get(role).map_or("x".to_owned(), |r| r.purposes[0].clone());
        let s = b.open_session(Opening {
            actor,
            role,
            purpose: &purpose,
            task_id: task,
            ttl_ms,
        });
        s.value.ok_or(s.code)
    }
    pub fn session(&self, role: &str) -> Opened {
        self.session_of("agent-a", role, "task-1")
    }
    pub fn session_of(&self, actor: &str, role: &str, task: &str) -> Opened {
        let s = self.open_as(actor, role, task).unwrap();
        Opened {
            session: s.token,
            session_ref: s.session_ref,
            task_id: task.to_owned(),
        }
    }
    pub fn tool(&self, name: &str) -> Value {
        let p = &self.tools[name];
        json!({ "name": name, "version": p.version, "digest": p.digest })
    }
    /// A valid request of `role`, then `over` by path.
    pub fn request(&self, role: &str, s: &Opened, over: Value) -> Value {
        let t = self.clock.t();
        // Built also when the tool is not registered.
        let tool = json!({ "name": "repo-reader", "version": "1.0.0", "digest": digest(&json!("synthetic-tool:repo-reader")).unwrap() });
        let p = json!({
            "schema": "dsi.permission.v1", "id": "request.one", "actor": { "id": "agent-a", "role": role, "kind": "model" }, "task_id": s.task_id,
            "purpose": Policy::shipped().roles[role].purposes[0], "operation": "repo_read", "tool": tool, "inputs": [], "paths": ["product-snapshot/src/index.js"],
            "host": null, "max_bytes": 1000, "budget": { "max_steps": 1, "max_wall_ms": 1000, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0 },
            "approval_digest": null, "requested_at": utc(t), "expires_at": utc(t + MINUTE),
        });
        with(json!({ "permission": p, "session": s.session, "lease": null, "approval": null }), over)
    }
    pub fn read(&self, s: &Opened) -> Value {
        self.request(ANALYST, s, json!({}))
    }
    pub fn submit(&self, s: &Opened) -> Value {
        self.request(
            SUBMITTER,
            s,
            json!({
                "permission.operation": "pr_submit", "permission.tool": self.tool("pr-submitter"), "permission.paths": [], "permission.host": "github-mock",
                "permission.inputs": [{ "digest": digest(&json!("bundle")).unwrap(), "classification": "public", "bytes": 500 }],
            }),
        )
    }
    pub fn decision(&self, subject: &str, over: Value) -> Value {
        let t = self.clock.t();
        with(
            json!({
                "schema": "dsi.decision.v1", "id": "approval.one", "kind": "human-approval", "subject": { "kind": "permission", "digest": subject },
                "outcome": "allow", "reason": "reviewed", "decided_by": { "id": "owner-1", "role": "human-owner", "kind": "human" },
                "policy_digest": Policy::shipped().digest, "evidence_ids": [], "decided_at": utc(t), "expires_at": utc(t + 600_000),
            }),
            over,
        )
    }
    pub fn sign(&self, r: &Value, over: Value, key: &SigningKey, epoch: i64) -> Value {
        sign_decision(self.decision(&request_binding(&r["permission"]).unwrap(), over), epoch, key).unwrap()
    }
    pub fn approve(&self, r: &Value, over: Value) -> Value {
        self.sign(r, over, &self.owner, self.a().meta().unwrap().epoch)
    }
    pub fn resume(&self, id: &str) -> &'static str {
        self.resume_on(&self.broker(), id)
    }
    pub fn resume_on(&self, b: &Broker, id: &str) -> &'static str {
        let e = b.resume_binding().unwrap();
        let x = self.decision(&e.digest, json!({ "id": id, "expires_at": utc(self.clock.t() + MINUTE) }));
        b.resume(&sign_decision(x, e.epoch, &self.owner).unwrap()).code
    }
    pub fn ask(&self, r: &Value) -> &'static str {
        self.broker().authorize(r).0.code
    }
    /// An operation that is running: a session, its request and a redeemed grant.
    pub fn running(&self) -> (Opened, Value, String) {
        let s = self.session(ANALYST);
        let r = self.read(&s);
        let g = self.broker().authorize(&r).0.value.unwrap().grant_id;
        assert_eq!(self.broker().redeem(&g, &r).code, "allowed");
        (s, r, g)
    }
    pub fn halt(&self) {
        self.broker().halt("owner-1", "drill").unwrap();
    }
    pub fn state(&self) -> (bool, bool) {
        (self.a().meta().unwrap().halted, self.a().stopping())
    }
}
pub fn with_approval(r: &Value, approval: &Value) -> Value {
    with(
        r.clone(),
        json!({ "permission.approval_digest": digest(approval).unwrap(), "approval": approval }),
    )
}
pub fn usage(calls: i64, bytes: i64, tokens: i64, wall_ms: i64) -> Value {
    json!({ "calls": calls, "bytes": bytes, "tokens": tokens, "wall_ms": wall_ms })
}

// ------------------------------------------------------------------ signed decisions
fn person(identity: &str, kind: &str, role: &str) -> Value {
    json!({ "identity": identity, "kind": kind, "roles": [role], "status": "active" })
}
pub const SIGNERS: [&str; 5] = ["people", "model", "tool", "security", "stranger"];
pub type Keys = BTreeMap<&'static str, SigningKey>;
pub fn key_entry(id: &str, k: &SigningKey) -> Value {
    json!({ "keyid": id, "public_key": public_key_text(&k.verifying_key()), "not_before": "2026-01-01T00:00:00Z", "not_after": utc(T0 + 30 * 24 * HOUR), "status": "active" })
}
pub fn trust_policy(keys: &Keys) -> Value {
    let mut audiences: Vec<&str> = OPERATIONS.iter().map(|o| o.audience).collect();
    audiences.sort_unstable();
    audiences.dedup();
    let one = |who: &str, key: &str| json!({ "principals": [who], "audiences": ["scheduler", "review"], "keys": [key_entry(&format!("key-{key}"), &keys[key])] });
    let operation = |o: &dsi_policy::trust::Rule| {
        let roles = if o.person {
            vec!["human-owner"]
        } else {
            vec![REVIEWER, "test-simulation-engineer", "security-reviewer"]
        };
        (
            o.name.to_owned(),
            json!({ "reviewer_roles": roles, "purposes": ["delivery", "recovery", "submit"], "max_age_ms": HOUR, "max_run_ms": MINUTE }),
        )
    };
    json!({
        "schema": "dsi.trust-policy.v1", "epoch": 1, "environment": "test",
        "principals": {
            "owner-1": person("owner-1", "human", "human-owner"), "owner-2": person("owner-2", "human", "human-owner"),
            // The same person as owner-1 under a second name, and a writer who is also an owner elsewhere.
            "owner-1b": person("owner-1", "human", "human-owner"), "writer-human": person("owner-2", "human", WRITER),
            "model-writer": person("model-w", "model", WRITER), "model-reviewer": person("model-r", "model", REVIEWER),
            "tool-verifier": person("tool-v", "tool", "test-simulation-engineer"), "tool-security": person("tool-s", "tool", "security-reviewer"),
            "host-1": person("host-1", "tool", "lead-orchestrator"),
        },
        "issuers": {
            "issuer-people": { "principals": ["owner-1", "owner-1b", "owner-2", "writer-human"], "audiences": audiences, "keys": [key_entry("key-people", &keys["people"])] },
            "issuer-model": one("model-reviewer", "model"), "issuer-tool": one("tool-verifier", "tool"), "issuer-security": one("tool-security", "security"),
        },
        "operations": OPERATIONS.iter().map(operation).collect::<Map<_, _>>(),
    })
}
pub fn context(task: &str) -> Context {
    let s = str::to_owned;
    Context {
        purpose: s("recovery"),
        actor: s("host-1"),
        task_id: s(task),
        issue: 47,
        repo: s(REPO),
        revision: sha(),
        authors: vec![s("host-1")],
    }
}
pub fn request() -> Request {
    let s = str::to_owned;
    Request {
        operation: s("knowledge_admit"),
        audience: s("knowledge"),
        purpose: s("delivery"),
        actor: s("host-1"),
        task_id: s("task.one"),
        issue: 47,
        repo: s(REPO),
        revision: sha(),
        input_digest: d("input"),
        patch_digest: Some(d("patch")),
        subject_kind: s("evidence"),
        subject_digest: d("subject"),
        authors: vec![s("model-writer")],
    }
}
pub fn request_on(input: &str) -> Request {
    Request {
        input_digest: d(input),
        ..request()
    }
}

/// Who signs, and what is changed before the signature: `s` the statement and `d` the decision.
#[derive(Clone)]
pub struct By {
    pub id: &'static str,
    pub role: &'static str,
    pub kind: &'static str,
    pub signer: &'static str,
    pub epoch: Option<i64>,
    pub s: Value,
    pub d: Value,
}
impl Default for By {
    fn default() -> Self {
        Self {
            id: "owner-1",
            role: "human-owner",
            kind: "human",
            signer: "people",
            epoch: None,
            s: json!({}),
            d: json!({}),
        }
    }
}
pub fn by(id: &'static str) -> By {
    By { id, ..By::default() }
}
pub fn model() -> By {
    By {
        id: "model-reviewer",
        role: REVIEWER,
        kind: "model",
        signer: "model",
        ..By::default()
    }
}

pub struct W {
    pub st: State0,
    pub keys: Keys,
    pub policy: Value,
    pub resume_context: Context,
    n: Cell<u32>,
}
impl std::ops::Deref for W {
    type Target = State0;
    fn deref(&self) -> &State0 {
        &self.st
    }
}
impl std::ops::DerefMut for W {
    fn deref_mut(&mut self) -> &mut State0 {
        &mut self.st
    }
}
impl W {
    pub fn new() -> Self {
        Self::with(T0, |_| {})
    }
    pub fn with(start: i64, change: impl FnOnce(&mut Value)) -> Self {
        let keys: Keys = SIGNERS.iter().map(|k| (*k, new_key())).collect();
        let mut policy = trust_policy(&keys);
        change(&mut policy);
        let st = State0::new(start);
        Ledger::install(st.a(), Trust::from_value(&policy).unwrap()).unwrap();
        Self {
            st,
            keys,
            policy,
            resume_context: context("authority.resume"),
            n: Cell::new(0),
        }
    }
    pub fn trust(&self) -> Trust {
        Trust::from_value(&self.policy).unwrap()
    }
    pub fn ledger(&self) -> Ledger<'_> {
        self.ledger_on(self.a())
    }
    pub fn ledger_on<'a>(&self, a: &'a Authority) -> Ledger<'a> {
        Ledger::open(a, self.trust()).unwrap()
    }
    pub fn broker<'a>(&'a self, l: &'a Ledger<'a>) -> Broker<'a> {
        let approvals = Approvals::Ledger {
            ledger: l,
            resume: Some(&self.resume_context),
        };
        Broker::new(l.authority(), l.trust().broker_principals(), all_tools(), Policy::shipped(), approvals)
    }
    pub fn approve(&self, r: &Request) -> Value {
        self.sign(r, By::default())
    }
    pub fn sign(&self, r: &Request, b: By) -> Value {
        self.n.set(self.n.get() + 1);
        let t = self.clock.t();
        let epoch = b
            .epoch
            .unwrap_or_else(|| self.db().query_row("SELECT epoch FROM meta", [], |r| r.get(0)).unwrap());
        let decision = json!({
            "schema": "dsi.decision.v1", "id": format!("decision.n{}", self.n.get()), "kind": rule(&r.operation).map_or("human-approval", |o| o.kind), "outcome": "allow",
            "reason": "reviewed", "decided_by": { "id": b.id, "role": b.role, "kind": b.kind }, "evidence_ids": [], "decided_at": utc(t), "expires_at": utc(t + 600_000),
        });
        let mut st = statement_for(r, &format!("issuer-{}", b.signer), &[r.issue], &self.trust(), epoch, &decision);
        st["decision"] = with(st["decision"].take(), b.d);
        seal(AUTHORIZATION, &with(st, b.s), &format!("key-{}", b.signer), &self.keys[b.signer]).unwrap()
    }
    pub fn revoke(&self, kind: &str, id: &str) {
        let l = self.ledger();
        self.broker(&l).revoke(kind, id, "operator", "x").unwrap();
    }
    pub fn halt(&self) {
        let l = self.ledger();
        self.broker(&l).halt("operator", "x").unwrap();
    }
    pub fn resume(&self) -> &'static str {
        let l = self.ledger();
        let b = self.broker(&l);
        let r = self
            .resume_context
            .request("authority_resume", "authority", "permission", &b.resume_binding().unwrap().digest);
        b.resume(&self.approve(&r)).code
    }
    /// `status` or `status:code` of one run.
    pub fn run(&self, e: &Value, r: &Request, x: &mut dyn Effect) -> String {
        say(&self.ledger().run(e, Some(r), x))
    }
}
pub fn decision_id(e: &Value) -> String {
    use dsi_policy::signing::base64_exact;
    let s: Value = serde_json::from_slice(&base64_exact(e["payload"].as_str().unwrap()).unwrap()).unwrap();
    s["decision"]["id"].as_str().unwrap().to_owned()
}
pub fn begun(b: &Begun) -> &'static str {
    match b {
        Begun::Started { .. } => "started",
        Begun::AlreadyDone { .. } => "already_done",
        Begun::InProgress { .. } => "in_progress",
        Begun::Unknown { .. } => "unknown",
    }
}
pub fn say(r: &Ran) -> String {
    match r {
        Ran::Refused(x) => format!("refused:{}", x.code),
        Ran::NotStarted(b) => begun(b).to_owned(),
        Ran::Ended { state, code: Some(c), .. } => format!("{}:{c}", state.name()),
        Ran::Ended { state, .. } => state.name().to_owned(),
    }
}
/// The state or code of a begin.
pub fn start(l: &Ledger, e: &Value, r: &Request) -> &'static str {
    match l.begin(e, Some(r), false) {
        Ok(b) => begun(&b),
        Err(x) => x.code,
    }
}
pub fn ticket(l: &Ledger, e: &Value, r: &Request) -> Ticket {
    match l.begin(e, Some(r), false) {
        Ok(Begun::Started { ticket, .. }) => ticket,
        other => panic!("not started: {other:?}"),
    }
}

/// A simulated target that counts what reaches it.
#[derive(Default)]
pub struct Target {
    pub effects: Vec<String>,
    pub fail_before: bool,
    pub fail_after: bool,
    /// Nobody can ask it afterwards.
    pub silent: bool,
}
pub fn synthetic() -> DsiError {
    dsi_authority::fault::error("synthetic_failure")
}
impl Effect for Target {
    fn perform(&mut self, act: &Act) -> Result<Value, DsiError> {
        if self.fail_before {
            return Err(synthetic());
        }
        self.effects.push(act.idempotency_key().to_owned());
        if self.fail_after {
            return Err(synthetic());
        }
        Ok(json!({ "n": self.effects.len() }))
    }
    fn probe(&mut self) -> State {
        match (self.silent, self.effects.is_empty()) {
            (true, _) => State::Unknown,
            (_, true) => State::NotDone,
            _ => State::Done,
        }
    }
}
/// An effect from a closure.
pub struct Do<F> {
    pub f: F,
    pub asks: bool,
    pub found: State,
}
pub fn act<F: FnMut(&Act) -> Result<Value, DsiError>>(f: F) -> Do<F> {
    Do {
        f,
        asks: false,
        found: State::Unknown,
    }
}
impl<F: FnMut(&Act) -> Result<Value, DsiError>> Effect for Do<F> {
    fn asks(&self) -> bool {
        self.asks
    }
    fn perform(&mut self, a: &Act) -> Result<Value, DsiError> {
        (self.f)(a)
    }
    fn probe(&mut self) -> State {
        self.found
    }
}
