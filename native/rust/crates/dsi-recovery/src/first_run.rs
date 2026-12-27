//! The first run on a new machine, with synthetic data only: one answer, one denial and one patch receipt. A second
//! operator compares the digests with `data/expected.v1.json`. People, keys and records here are made for one run. None
//! of them is a default for anything.
use crate::evidence;
use crate::files::{Partial, from_io, private_folder, write_new};
use dsi_authority::broker::{Approvals, Broker, Opening, Pin, Tools};
use dsi_authority::store::{Authority, Dirs, system_clock as authority_clock};
use dsi_contracts::canonical::{digest, sha256};
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::time::utc_text;
use dsi_isolation::host::Facts;
use dsi_isolation::image::{default_programs, probe_program};
use dsi_isolation::leased::{Desk, Who};
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::{Disposable, Jail, Runner, Setup, host_refusals, system_clock};
use dsi_isolation::tree::Change;
use dsi_policy::approval::sign_decision;
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use dsi_policy::signing::{SigningKey, public_key_text};
use dsi_policy::trust::{OPERATIONS, Trust};
use dsi_review::candidate::Candidate;
use dsi_review::office::Office;
use dsi_review::receipt::{receipt_problem, verdict_digest};
use dsi_review::verify::{Order, Reviews, verify_candidate};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;
use std::path::Path;
use std::process::Command;

const EXPECTED: &str = include_str!("../data/expected.v1.json");
const REPO: &str = "synthetic-owner/synthetic-repo";
const BUG: &str = "clamp() { if [ \"$1\" -gt \"$3\" ]; then echo \"$3\"; else echo \"$1\"; fi; }\n";
const FIX: &str = "clamp() { if [ \"$1\" -gt \"$3\" ]; then echo \"$3\"; elif [ \"$1\" -lt \"$2\" ]; then echo \"$2\"; else echo \"$1\"; fi; }\n";
const MARK: &str = "synthetic-first-run-marker";
const HOUR: i64 = 3_600_000;
/// Name, kind and role. Each one has an own key.
const PEOPLE: [(&str, &str, &str); 5] = [
    ("reader", "model", "repository-analyst"),
    ("writer", "model", "python-ml-engineer"),
    ("verifier", "tool", "independent-code-reviewer"),
    ("review.code", "human", "independent-code-reviewer"),
    ("review.security", "human", "security-reviewer"),
];

fn broken(step: &str) -> DsiError {
    DsiError::with(Kind::Failed, "first_run_failed", step)
}
fn utc(ms: i64) -> Result<String> {
    utc_text(ms).ok_or_else(|| DsiError::new(Kind::Unavailable, "clock_invalid"))
}
fn actor(name: &str) -> Value {
    PEOPLE.iter().find(|p| p.0 == name).map_or(Value::Null, |(id, kind, role)| json!({ "id": id, "role": role, "kind": kind }))
}
fn plan() -> Value {
    json!({
        "id": "plan.first-run", "canary": MARK, "repeats": 2,
        "files": [{ "path": ".dsi-verify/clamp.sh", "content": format!("# {MARK}\n. /work/src/clamp.sh\nclamp -3 0 5\nclamp 9 0 5\n") }],
        "cases": [{ "id": "bounds", "kind": "regression", "argv": ["/bin/sh", "/work/.dsi-verify/clamp.sh"], "required": true, "expect": { "exit_code": 0, "stdout": "0\n5\n" } }],
    })
}
/// A synthetic record of the evidence store.
pub fn record(id: &str) -> Value {
    let summary = format!("Synthetic statement {id}.");
    json!({
        "schema": "dsi.evidence.v1", "id": id, "kind": "research", "trust": "reviewed", "admission": "admitted", "classification": "internal",
        "summary": summary, "content_digest": sha256(summary.as_bytes()),
        "citations": [{
            "schema": "dsi.citation.v1", "kind": "git", "repo": REPO, "commit": "a".repeat(40), "path": "docs/synthetic.md", "start_line": 1, "end_line": 1,
            "start_byte": 0, "end_byte": 10, "blob": "b".repeat(40), "span_sha256": sha256(id.as_bytes()),
        }],
        "produced_by": { "id": "owner", "role": "human-owner", "kind": "human" }, "produced_at": "2026-01-01T00:00:00Z", "parents": [],
    })
}
/// One commit with fixed names and dates, so every operator gets the same ID.
fn repository(dir: &Path) -> Result<String> {
    private_folder(&dir.join("src"))?;
    write_new(&dir.join("src/clamp.sh"), BUG.as_bytes())?;
    let git = |args: &[&str]| -> Result<String> {
        let mut c = Command::new("git");
        c.env_clear().env("PATH", std::env::var_os("PATH").unwrap_or_default());
        for (k, v) in [("HOME", "/nonexistent"), ("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_CONFIG_GLOBAL", "/dev/null"), ("TZ", "UTC")] {
            c.env(k, v);
        }
        for who in ["AUTHOR", "COMMITTER"] {
            for (k, v) in [("NAME", "synthetic"), ("EMAIL", "synthetic@example.com"), ("DATE", "2026-01-01T00:00:00Z")] {
                c.env(format!("GIT_{who}_{k}"), v);
            }
        }
        let out = c.args(["-c", "core.hooksPath=/dev/null", "-C"]).arg(dir).args(args).output().map_err(|_| broken("git"))?;
        if out.status.success() { Ok(String::from_utf8_lossy(&out.stdout).trim().to_owned()) } else { Err(broken("git")) }
    };
    git(&["init", "-q", "--object-format=sha1", "-b", "main"])?;
    git(&["add", "-A"])?;
    git(&["commit", "-q", "-m", "synthetic base"])?;
    git(&["rev-parse", "HEAD"])
}

struct People {
    keys: BTreeMap<&'static str, SigningKey>,
    trust: Trust,
}
fn people(now: i64) -> Result<People> {
    let mut keys = BTreeMap::new();
    for p in PEOPLE {
        let mut b = [0; 32];
        getrandom::fill(&mut b).map_err(|_| DsiError::new(Kind::Unavailable, "randomness_unavailable"))?;
        keys.insert(p.0, SigningKey::from_bytes(&b));
    }
    let (from, to) = (utc(now - HOUR)?, utc(now + 24 * HOUR)?);
    let principals: Map<_, _> =
        PEOPLE.iter().map(|(id, kind, role)| ((*id).to_owned(), json!({ "identity": id, "kind": kind, "roles": [role], "status": "active" }))).collect();
    let issuer = |id: &str, k: &SigningKey| {
        let key =
            json!({ "keyid": format!("key-{id}"), "public_key": public_key_text(&k.verifying_key()), "not_before": from, "not_after": to, "status": "active" });
        (format!("issuer-{id}"), json!({ "principals": [id], "audiences": ["review"], "keys": [key] }))
    };
    let operation = |o: &dsi_policy::trust::Rule| {
        let role = if o.person { "human-owner" } else { "independent-code-reviewer" };
        (o.name.to_owned(), json!({ "reviewer_roles": [role], "purposes": ["delivery"], "max_age_ms": HOUR, "max_run_ms": 60_000 }))
    };
    let policy = json!({
        "schema": "dsi.trust-policy.v1", "epoch": 1, "environment": "test", "principals": principals,
        "issuers": keys.iter().map(|(id, k)| issuer(id, k)).collect::<Map<_, _>>(), "operations": OPERATIONS.iter().map(operation).collect::<Map<_, _>>(),
    });
    Ok(People { trust: Trust::from_value(&policy)?, keys })
}
fn session(b: &Broker, name: &str, purpose: &str, task_id: &str) -> Result<Who> {
    let actor = actor(name);
    let role = actor["role"].as_str().unwrap_or_default();
    let s = b.open_session(Opening { actor: name, role, purpose, task_id, ttl_ms: HOUR });
    let session = s.value.ok_or_else(|| broken(s.code))?.token;
    Ok(Who { session, actor, task_id: task_id.to_owned(), purpose: purpose.to_owned() })
}

fn read_and_deny(root: &Path, b: &Broker, a: &Authority, tool: &Pin, now: i64) -> Result<(String, String)> {
    let store = root.join("knowledge");
    evidence::put(&store, &record("claim.first-run"))?;
    let who = session(b, "reader", "answer", "task.answer")?;
    let ask = |operation: &str, paths: Value| -> Result<Value> {
        Ok(json!({
            "permission": {
                "schema": "dsi.permission.v1", "id": "request.synthetic", "actor": who.actor, "task_id": who.task_id, "purpose": who.purpose, "operation": operation,
                "tool": { "name": "knowledge-reader", "version": tool.version, "digest": tool.digest }, "inputs": [], "paths": paths, "host": null, "max_bytes": 100_000,
                "budget": { "max_steps": 1, "max_wall_ms": 1000, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0 }, "approval_digest": null,
                "requested_at": utc(now)?, "expires_at": utc(now + 60_000)?,
            },
            "session": who.session, "lease": null, "approval": null,
        }))
    };
    let read = ask("knowledge_read", json!(["knowledge-release/claim.first-run"]))?;
    let d = b.authorize(&read).0;
    let grant = d.value.ok_or_else(|| broken(d.code))?.grant_id;
    let used = b.redeem(&grant, &read);
    if !used.allowed() {
        return Err(broken(used.code));
    }
    let answer = digest(&evidence::answer(&store, "claim.first-run", a)?)?;
    Ok((answer, b.authorize(&ask("deploy", json!([]))?).0.code.to_owned()))
}

fn patch(root: &Path, b: &Broker, a: &Authority, p: &People, runner: &Runner, now: i64) -> Result<String> {
    let repo = root.join("repo");
    let base_sha = repository(&repo)?;
    let task = json!({
        "schema": "dsi.task.v1", "id": "task.patch", "parent": null, "title": "Fix clamp", "goal": "Respect the lower bound", "profile": "python-ml-engineer", "mode": "write",
        "state": "scoped", "target": { "repo": REPO, "base_sha": base_sha }, "scope": { "read": ["src/"], "write": ["src/"], "exclude": [] }, "depends_on": [], "evidence_ids": [],
        "missing_evidence": [], "budget": { "max_steps": 10, "max_wall_ms": 60_000, "max_tokens": 0, "max_files": 1, "max_changed_lines": 10 }, "lease": null,
        "checkpoint": null, "terminal_reason": null, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
    });
    let candidate = Candidate::new(REPO, &base_sha, vec![Change { path: "src/clamp.sh".to_owned(), now: Some((FIX.to_owned(), false)) }])?;
    let epoch = a.meta()?.epoch;
    let mut reviews = Reviews::new();
    for id in ["review.code", "review.security"] {
        let d = json!({
            "schema": "dsi.decision.v1", "id": format!("decision.{id}"), "kind": "review", "subject": { "kind": "patch", "digest": candidate.digest() }, "outcome": "allow",
            "reason": "synthetic_drill", "decided_by": actor(id), "policy_digest": null, "evidence_ids": [], "decided_at": utc(now)?, "expires_at": utc(now + 600_000)?,
        });
        reviews.insert(id.to_owned(), sign_decision(d, epoch, &p.keys[id])?);
    }
    let clock = system_clock();
    let who = session(b, "verifier", "review", "task.patch")?;
    let order = Order {
        task: &task,
        candidate: &candidate,
        author: &actor("writer"),
        plan: &plan(),
        repo: &repo,
        who: &who,
        reviews: &reviews,
        limits: Limits::default(),
        key: &p.keys["verifier"],
    };
    let v = verify_candidate(&Desk { broker: b, runner, now: &clock }, &p.trust, &order)?;
    if let Some(code) = receipt_problem(&v.envelope, &Office { broker: b, trust: &p.trust, now: clock() }) {
        return Err(broken(code));
    }
    if v.receipt()["result"] != "passed" {
        return Err(broken(&v.findings.keys().cloned().collect::<Vec<_>>().join(", ")));
    }
    verdict_digest(v.receipt())
}

/// Runs it below the folder `parent`, and leaves nothing there. Without a statement that this machine may be lost, or on
/// a host that cannot isolate, `patch` is `not_run`, with the reasons.
pub fn first_run(parent: &Path, disposable_by: Option<&str>) -> Result<Value> {
    let root = Partial::new(&parent.join("dsi-first-run"))?;
    let root = root.path.as_path();
    let disposable = Disposable { attested_by: disposable_by.unwrap_or_default().to_owned(), vm_is_disposable: disposable_by.is_some() };
    let reasons = host_refusals(&Facts::read(), &disposable);
    let state_dir = root.join("runner");
    let runner = if reasons.is_empty() {
        let programs = default_programs(&probe_program()?);
        Some(Runner::prepare(Setup { state_dir: &state_dir, disposable, image_digest: None, programs, facts: Facts::read(), now: system_clock() })?)
    } else {
        None
    };
    let reader = Pin { version: "1.0.0".to_owned(), digest: digest(&json!("synthetic-tool:knowledge-reader"))? };
    let mut tools: Tools = BTreeMap::from([("knowledge-reader".to_owned(), reader.clone())]);
    if let Some(r) = &runner {
        let (version, digest) = Jail::tool_pin(r);
        tools.insert("sandbox-runner".to_owned(), Pin { version, digest });
    }
    let now = system_clock()();
    let p = people(now)?;
    let known: Map<_, _> =
        PEOPLE.iter().filter(|x| x.1 != "human").map(|(id, kind, role)| ((*id).to_owned(), json!({ "kind": kind, "roles": [role] }))).collect();
    let a = Authority::create(&Dirs::new(root.join("authority"), root.join("anchor")), authority_clock())?;
    let b = Broker::new(&a, Principals::from_value(&known.into())?, tools, Policy::shipped(), Approvals::SignedDecision);
    let (answer, denial) = read_and_deny(root, &b, &a, &reader, now)?;
    let patch = match &runner {
        Some(r) => patch(root, &b, &a, &p, r, now)?,
        None => "not_run".to_owned(),
    };
    Ok(json!({ "answer": answer, "denial": denial, "patch": patch, "reasons": reasons }))
}

/// Compares with the published digests: which ones are equal.
pub fn compare(got: &Value) -> Result<Value> {
    let want = dsi_contracts::json::parse(EXPECTED.as_bytes())?;
    Ok(["answer", "denial", "patch"].map(|k| (k.to_owned(), Value::Bool(got[k] == want[k]))).into_iter().collect::<Map<_, _>>().into())
}
#[doc(hidden)]
pub fn temporary() -> Result<tempfile::TempDir> {
    tempfile::Builder::new().prefix("dsi-").tempdir().map_err(from_io)
}
