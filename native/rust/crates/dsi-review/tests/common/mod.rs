//! A synthetic repository with one bug, its fix, and the people around it. All keys are made for each run. The stub returns
//! canned results: tests that use it show the logic of the verdict, not isolation.
#![allow(dead_code)]
#[path = "../../../dsi-isolation/tests/common/mod.rs"]
pub mod jail;
#[path = "../../../dsi-authority/tests/common/mod.rs"]
pub mod people;

use dsi_authority::broker::{Approvals, Broker, Pin};
use dsi_contracts::error::Result;
use dsi_isolation::leased::{Desk, Who};
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::{Jail, Outcome, RunOptions, Status, Usage};
use dsi_isolation::tree::Change;
use dsi_policy::approval::sign_decision;
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use dsi_policy::signing::{SigningKey, public_key_text};
use dsi_policy::trust::Trust;
use dsi_review::bundle::Parts;
use dsi_review::candidate::Candidate;
use dsi_review::office::Office;
use dsi_review::verify::{Order, Reviews, Verdict, verify_candidate};
use jail::Repo;
use people::{HOUR, REPO, REVIEWER, SUBMITTER, T0, W, WRITER, new_key, utc, with};
use serde_json::{Value, json};
use std::cell::Cell;
use std::collections::BTreeMap;
use std::path::Path;

pub const BUG: &str = "clamp() { if [ \"$1\" -gt \"$3\" ]; then echo \"$3\"; else echo \"$1\"; fi; }\n";
pub const FIX: &str = "clamp() { if [ \"$1\" -gt \"$3\" ]; then echo \"$3\"; elif [ \"$1\" -lt \"$2\" ]; then echo \"$2\"; else echo \"$1\"; fi; }\n";
pub const BASE_TEST: &str = "import assert from 'node:assert/strict';\ntest('upper bound', () => { assert.equal(clamp(9, 0, 5), 5); });\n";
pub const CANARY: &str = "synthetic-holdout-marker-4f1d";
pub const TESTER: &str = "test-simulation-engineer";
pub const SECURITY: &str = "security-reviewer";

pub fn plan() -> Value {
    let driver = |calls: &str| format!("# {CANARY}\n. /work/src/clamp.sh\n{calls}");
    json!({
        "id": "plan.clamp", "canary": CANARY, "repeats": 2,
        "files": [{ "path": ".dsi-verify/low.sh", "content": driver("clamp -3 0 5\nclamp -1 2 4\n") }, { "path": ".dsi-verify/high.sh", "content": driver("clamp 9 0 5\nclamp 3 0 5\n") }],
        "cases": [
            { "id": "low", "kind": "regression", "argv": ["/bin/sh", "/work/.dsi-verify/low.sh"], "required": true, "expect": { "exit_code": 0, "stdout": "0\n2\n" } },
            { "id": "high", "kind": "preserve", "argv": ["/bin/sh", "/work/.dsi-verify/high.sh"], "required": true, "expect": { "exit_code": 0, "stdout": "5\n3\n" } },
        ],
    })
}
pub fn file(path: &str, content: &str) -> Change {
    Change { path: path.to_owned(), now: Some((content.to_owned(), false)) }
}
pub fn gone(path: &str) -> Change {
    Change { path: path.to_owned(), now: None }
}

/// What a run gives: status, output and exit code.
pub type Answer = (Status, &'static str, Option<i64>);
pub const fn prints(s: &'static str) -> Answer {
    (Status::Completed, s, Some(0))
}
/// Called with the case, whether it runs on the base, and the number of the run.
pub type Answers = fn(&str, bool, usize) -> Answer;
pub fn good(case: &str, base: bool, _: usize) -> Answer {
    prints(if case == "high" {
        "5\n3\n"
    } else if base {
        "-3\n-1\n"
    } else {
        "0\n2\n"
    })
}
pub struct Stub {
    answers: Answers,
    pub runs: Cell<usize>,
    pub spaces: Cell<usize>,
    pub destroyed: Cell<usize>,
}
impl Stub {
    pub fn new(answers: Answers) -> Self {
        Self { answers, runs: Cell::new(0), spaces: Cell::new(0), destroyed: Cell::new(0) }
    }
    pub fn seen(&self) -> (usize, usize, usize) {
        (self.runs.get(), self.spaces.get(), self.destroyed.get())
    }
}
impl Jail for Stub {
    type Space = bool;
    fn tool_pin(&self) -> (String, String) {
        ("1".to_owned(), "7".repeat(64))
    }
    fn create_workspace(&self, _: &Path, _: &str, overlay: &[Change]) -> Result<bool> {
        self.spaces.set(self.spaces.get() + 1);
        Ok(!overlay.iter().any(|f| f.path.starts_with("src/")))
    }
    fn run(&self, base: &mut bool, argv: &[&str], o: &RunOptions) -> Result<Outcome> {
        assert!(o.read_only_work, "the candidate must be read-only");
        let case = argv.last().unwrap().rsplit('/').next().unwrap().trim_end_matches(".sh");
        let (status, stdout, exit_code) = (self.answers)(case, *base, self.runs.get());
        self.runs.set(self.runs.get() + 1);
        let usage = Usage { wall_ms: 1, cpu_ms: 1, cpu_throttled: None, memory_peak_bytes: None, output_bytes: stdout.len() as i64 };
        let text = String::new;
        Ok(Outcome {
            status,
            code: None,
            detail: None,
            exit_code,
            exit_signal: None,
            stdout: stdout.to_owned(),
            stderr: text(),
            usage: (status == Status::Completed).then_some(usage),
            limits: o.limits.clone(),
            runner_digest: text(),
            base_sha: None,
            base_digest: text(),
            run: 0,
        })
    }
    fn harvest(&self, _: &bool) -> Result<Vec<Change>> {
        Ok(vec![])
    }
    fn destroy(&self, _: bool) -> Result<()> {
        self.destroyed.set(self.destroyed.get() + 1);
        Ok(())
    }
}

/// Name, identity, kind and role. Everybody has an own key.
const PEOPLE: [(&str, &str, &str, &str); 13] = [
    ("agent-a", "writer", "model", WRITER),
    ("agent-a2", "writer", "model", SECURITY),
    ("agent-a3", "writer", "model", REVIEWER),
    ("agent-b", "verifier", "model", REVIEWER),
    ("agent-c", "second", "model", TESTER),
    ("agent-d", "other-writer", "model", WRITER),
    ("agent-s", "submitter", "model", SUBMITTER),
    ("agent-s2", "verifier", "model", SUBMITTER),
    ("agent-s3", "writer", "model", SUBMITTER),
    ("reviewer-code", "code", "human", REVIEWER),
    ("reviewer-security", "security", "human", SECURITY),
    ("reviewer-both", "code", "human", SECURITY),
    ("model-security", "model", "model", SECURITY),
];
pub fn actor(name: &str) -> Value {
    let (_, _, kind, role) = PEOPLE.iter().find(|p| p.0 == name).unwrap();
    json!({ "id": name, "role": role, "kind": kind })
}

pub struct World {
    pub w: W,
    pub keys: BTreeMap<&'static str, SigningKey>,
    pub trust: Trust,
    pub repo: Repo,
    pub task: Value,
    /// Names that can hold a session, and the owner who signs in the first format.
    principals: Value,
}
impl World {
    pub fn new() -> Self {
        Self::at(T0)
    }
    pub fn at(start: i64) -> Self {
        let keys: BTreeMap<_, _> = PEOPLE.iter().map(|p| (p.0, new_key())).collect();
        let w = W::with(start, |p| {
            for (name, identity, kind, role) in PEOPLE {
                p["principals"][name] = json!({ "identity": identity, "kind": kind, "roles": [role], "status": "active" });
                let k = people::key_entry(&format!("key-{name}"), &keys[name]);
                p["issuers"][format!("issuer-{name}")] = json!({ "principals": [name], "audiences": ["review"], "keys": [k] });
            }
        });
        let mut principals =
            json!({ "owner-1": { "kind": "human", "approves": ["pr_submit"], "public_key": public_key_text(&w.keys["people"].verifying_key()) } });
        for (name, _, _, role) in PEOPLE.iter().filter(|p| p.2 == "model") {
            principals[name] = json!({ "kind": "model", "roles": [role] });
        }
        let files = [
            ("src/clamp.sh", Some(BUG)),
            ("test/clamp.test.mjs", Some(BASE_TEST)),
            ("package.json", Some("{\"name\":\"synthetic\"}\n")),
            ("docs/a.md", Some("a\n")),
        ];
        let repo = Repo::new(&[&files]);
        let task = json!({
            "schema": "dsi.task.v1", "id": "task-1", "parent": null, "title": "Fix clamp", "goal": "Respect the lower bound", "profile": WRITER, "mode": "write", "state": "scoped",
            "target": { "repo": REPO, "base_sha": repo.shas[0] },
            "scope": { "read": ["src/", "test/"], "write": ["src/", "test/", "package.json", ".github/", "docs/a.md"], "exclude": ["src/private/"] },
            "depends_on": [], "evidence_ids": [], "missing_evidence": [],
            "budget": { "max_steps": 10, "max_wall_ms": 60000, "max_tokens": 0, "max_files": 5, "max_changed_lines": 100 },
            "lease": null, "checkpoint": null, "terminal_reason": null, "created_at": utc(start), "updated_at": utc(start),
        });
        let trust = w.trust();
        Self { w, keys, trust, repo, task, principals }
    }
    pub fn now(&self) -> i64 {
        self.w.clock.t()
    }
    /// A broker that knows the pin of the runner. Approvals are in the first format.
    pub fn broker(&self, pin: (String, String)) -> Broker<'_> {
        let mut tools = people::all_tools();
        tools.insert("sandbox-runner".to_owned(), Pin { version: pin.0, digest: pin.1 });
        Broker::new(self.w.a(), Principals::from_value(&self.principals).unwrap(), tools, Policy::shipped(), Approvals::SignedDecision)
    }
    pub fn plain(&self) -> Broker<'_> {
        self.broker(("1".to_owned(), "7".repeat(64)))
    }
    pub fn office<'a>(&'a self, broker: &'a Broker<'a>) -> Office<'a> {
        Office { broker, trust: &self.trust, now: self.now() }
    }
    pub fn candidate(&self, files: Vec<Change>) -> Candidate {
        Candidate::new(REPO, &self.repo.shas[0], files).unwrap()
    }
    pub fn fixed(&self) -> Candidate {
        self.candidate(vec![file("src/clamp.sh", FIX)])
    }
    pub fn try_open(&self, name: &str) -> std::result::Result<Who, &'static str> {
        let a = actor(name);
        let role = a["role"].as_str().unwrap();
        let purpose = Policy::shipped().roles[role].purposes[0].clone();
        let b = self.plain();
        let s = b.open_session(dsi_authority::broker::Opening { actor: name, role, purpose: &purpose, task_id: "task-1", ttl_ms: HOUR });
        let session = s.value.ok_or(s.code)?.token;
        Ok(Who { session, actor: a, task_id: "task-1".to_owned(), purpose })
    }
    pub fn who(&self, name: &str) -> Who {
        self.try_open(name).unwrap()
    }
    pub fn review_by(&self, name: &str, c: &Candidate, over: Value) -> Value {
        self.review_with(name, c, over, &self.keys[name], self.w.a().meta().unwrap().epoch)
    }
    pub fn review_with(&self, name: &str, c: &Candidate, over: Value, key: &SigningKey, epoch: i64) -> Value {
        let t = self.now();
        let d = json!({
            "schema": "dsi.decision.v1", "id": format!("review.{name}"), "kind": "review", "subject": { "kind": "patch", "digest": c.digest() }, "outcome": "allow",
            "reason": "reviewed", "decided_by": actor(name), "policy_digest": null, "evidence_ids": [], "decided_at": utc(t), "expires_at": utc(t + HOUR),
        });
        sign_decision(with(d, over), epoch, key).unwrap()
    }
    pub fn reviews(&self, c: &Candidate) -> Reviews {
        [("review.code", "reviewer-code"), ("review.security", "reviewer-security")].map(|(id, by)| (id.to_owned(), self.review_by(by, c, json!({})))).into()
    }
    pub fn job<'a>(&'a self, c: &'a Candidate) -> Job<'a> {
        Job {
            world: self,
            candidate: c,
            author: "agent-a",
            verifier: "agent-b",
            reviews: self.reviews(c),
            limits: Limits::default(),
            who: None,
            task: self.task.clone(),
        }
    }
    pub fn verify(&self, c: &Candidate) -> Verdict {
        self.job(c).run(&Stub::new(good)).unwrap()
    }
    pub fn parts(&self, c: &Candidate, v: &Verdict) -> Parts {
        let s = str::to_owned;
        Parts {
            task: self.task.clone(),
            candidate: c.clone(),
            envelope: v.envelope.clone(),
            risks: v.risks.clone(),
            title: s("Respect the lower bound in clamp"),
            rationale: s("clamp ignored lo."),
            reproduction: s("Run the clamp tests."),
            rollback: s("Revert the commit."),
            repo: s(REPO),
            base_branch: s("main"),
        }
    }
}
pub struct Job<'a> {
    pub world: &'a World,
    pub candidate: &'a Candidate,
    pub author: &'a str,
    pub verifier: &'static str,
    pub reviews: Reviews,
    pub limits: Limits,
    pub who: Option<Who>,
    pub task: Value,
}
impl Job<'_> {
    pub fn run<J: Jail>(self, jail: &J) -> Result<Verdict> {
        let w = self.world;
        let who = self.who.unwrap_or_else(|| w.who(self.verifier));
        let broker = w.broker(jail.tool_pin());
        let now = || w.now();
        let order = Order {
            task: &self.task,
            candidate: self.candidate,
            author: &actor(self.author),
            plan: &plan(),
            repo: &w.repo.path(),
            who: &who,
            reviews: &self.reviews,
            limits: self.limits,
            key: &w.keys[self.verifier],
        };
        verify_candidate(&Desk { broker: &broker, runner: jail, now: &now }, &w.trust, &order)
    }
}
pub fn outcome(v: &Verdict, id: &str) -> String {
    let l = v.receipt()["checks"].as_array().unwrap();
    l.iter().find(|c| c["id"] == id).unwrap()["outcome"].as_str().unwrap().to_owned()
}
pub fn why(v: &Verdict, id: &str) -> String {
    v.findings.get(id).map(|l| l[0].code.to_string()).unwrap_or_default()
}
pub fn code<T>(r: Result<T>) -> String {
    r.err().map(|e| if e.detail.is_empty() { e.code } else { format!("{}: {}", e.code, e.detail) }).unwrap()
}
