//! Builds the lock and compares it with another revision.
use std::collections::{BTreeMap, BTreeSet};

use dsi_contracts::error::fail;
use dsi_contracts::json::parse_legacy;
use dsi_contracts::{DsiError, Kind, Map as Object, Result, Value, compare, sha256};
use dsi_git::{Entry, Git};
use serde_json::json;

use crate::map::{Capability, Map};

type Tree = BTreeMap<String, Entry>;

struct Pending {
    number: u64,
    head: String,
    merged: bool,
    /// Path to the blob that the pull request brings, or `None` when it brings no file.
    changed: BTreeMap<String, Option<String>>,
}

fn role_of(path: &str) -> &'static str {
    let starts = |p| path.starts_with(p);
    match path {
        _ if path.ends_with(".sql") => "migration",
        _ if starts("tools/intel/contracts/") => "contract",
        _ if starts("docs/") => "doc",
        _ if starts("test/") => "test",
        _ if starts(".github/workflows/") => "workflow",
        _ => "module",
    }
}

fn tree(git: &Git, commit: &str) -> Result<Tree> {
    // Git's display spelling for a non-UTF-8 path can match a different, valid UTF-8 path in the lock.
    Ok(git.list_tree(commit)?.into_iter().filter(|e| e.valid_path).map(|e| (e.path.clone(), e)).collect())
}
fn file<'a>(tree: &'a Tree, path: &str) -> Option<&'a Entry> {
    tree.get(path).filter(|e| e.is_file())
}
fn sorted<T: Ord>(items: impl IntoIterator<Item = T>) -> Vec<T> {
    items.into_iter().collect::<BTreeSet<_>>().into_iter().collect()
}
fn by_units<'a>(items: impl IntoIterator<Item = &'a str>) -> Vec<&'a str> {
    let mut list: Vec<_> = items.into_iter().collect();
    list.sort_by(|a, b| compare(a, b));
    list.dedup();
    list
}
/// Sorted, with repeats, as the map has them.
fn in_order(numbers: &[u64]) -> Vec<u64> {
    let mut list = numbers.to_vec();
    list.sort_unstable();
    list
}

/// The status that a contract declares. The lock is public. A status is one word, and anything else in that field stays upstream.
fn declared_status(bytes: &[u8]) -> String {
    let status = match parse_legacy(String::from_utf8_lossy(bytes).as_bytes()) {
        Err(_) | Ok(Value::Null) => return "unreadable".into(),
        Ok(Value::Object(mut o)) => o.remove("status"),
        Ok(_) => None,
    };
    let is_word =
        |s: &str| s.len() <= 41 && s.starts_with(|c: char| c.is_ascii_alphabetic()) && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-');
    match status {
        None => "undeclared".into(),
        Some(Value::String(s)) if is_word(&s) => s,
        Some(_) => "unreadable".into(),
    }
}

fn pending(git: &Git, map: &Map, baseline: &Tree) -> Result<Vec<Pending>> {
    let mut out = Vec::new();
    for pr in &map.pull_requests {
        let head = git.resolve_commit(&pr.head)?;
        let mut changed = BTreeMap::new();
        let merged = git.is_ancestor(&head, &map.baseline)?;
        if !merged {
            let Some(base) = git.merge_base(&head, &map.baseline)? else {
                return Err(DsiError::with(Kind::Drift, "unrelated_pull_request", pr.number.to_string()));
            };
            let new = tree(git, &head)?;
            for c in git.changed_paths(&base, &head)? {
                if new.get(&c.path).map(|e| &e.oid) != baseline.get(&c.path).map(|e| &e.oid) {
                    let blob = file(&new, &c.path).map(|e| e.oid.clone());
                    changed.insert(c.path, blob);
                }
            }
        }
        out.push(Pending { number: pr.number, head, merged, changed });
    }
    out.sort_by_key(|p| p.number);
    Ok(out)
}

/// Builds the lock for the pinned commit of the map.
///
/// # Errors
/// `drift` when a pinned commit is missing or a pull request has no common history.
pub fn build_lock(git: &Git, map: &Map) -> Result<Value> {
    if git.resolve_commit(&map.baseline)? != map.baseline {
        return fail(Kind::Drift, "baseline_mismatch");
    }
    let tree = tree(git, &map.baseline)?;
    let pending = pending(git, map, &tree)?;
    let paths = sorted(map.capabilities.iter().flat_map(|c| &c.artifacts).chain(map.related.iter().map(|r| &r.path)));
    let blobs = git.read_blobs(paths.iter().filter_map(|p| file(&tree, p)).map(|e| e.oid.as_str()))?;
    let mut artifacts = Object::new();
    for path in paths {
        let prs: Vec<_> = pending.iter().filter(|p| p.changed.contains_key(path)).map(|p| p.number).collect();
        let role = role_of(path);
        let row = if let Some((e, bytes)) = file(&tree, path).and_then(|e| Some((e, blobs.get(&e.oid)?))) {
            let mut row = json!({ "role": role, "pending_prs": prs, "presence": "present", "blob": e.oid, "sha256": sha256(bytes), "bytes": bytes.len() });
            if role == "contract" {
                row["declared_status"] = declared_status(bytes).into();
            }
            row
        } else {
            // A pull request that only deletes the path, or makes it a link, brings no file.
            let brought = pending.iter().any(|p| matches!(p.changed.get(path), Some(Some(_))));
            let presence = match (brought, tree.contains_key(path)) {
                (true, _) => "unmerged",
                (false, true) => "unsupported",
                (false, false) => "missing",
            };
            json!({ "role": role, "pending_prs": prs, "presence": presence })
        };
        artifacts.insert(path.clone(), row);
    }
    let mut capabilities: Vec<_> = map.capabilities.iter().map(|c| capability(c, &artifacts)).collect();
    capabilities.sort_by(|a, b| a["id"].as_str().cmp(&b["id"].as_str()));
    let mut related: Vec<_> = map.related.iter().collect();
    related.sort_by(|a, b| compare(&a.path, &b.path));
    Ok(json!({
        "schema": "dsi.compat-lock.v1",
        "product": { "repo": map.repo, "commit": map.baseline },
        "pull_requests": pending.iter().map(|p| json!({ "number": p.number, "head": p.head, "merged": p.merged })).collect::<Vec<_>>(),
        "licence": map.licence,
        "capabilities": capabilities,
        "extra_interfaces": map.extra_interfaces,
        "related": related.iter().map(|r| json!({ "path": r.path, "consumers": in_order(&r.consumers) })).collect::<Vec<_>>(),
        "artifacts": artifacts,
    }))
}

fn capability(c: &Capability, artifacts: &Object<String, Value>) -> Value {
    let rows: Vec<_> = c.artifacts.iter().map(|p| (p.as_str(), &artifacts[p])).collect();
    let role = |r: &&(&str, &Value), role: &str| r.1["role"] == role;
    let present: Vec<_> = rows.iter().filter(|r| r.1["presence"] == "present").collect();
    let has_code = present.iter().any(|r| !role(r, "doc") && !role(r, "test"));
    let statuses = by_units(present.iter().filter_map(|r| r.1["declared_status"].as_str()));
    let mut gaps: Vec<String> = Vec::new();
    for (path, row) in &rows {
        if let Some(presence) = row["presence"].as_str().filter(|p| *p != "present") {
            gaps.push(format!("{presence}: {path}"));
        }
    }
    for (kind, gap) in [("test", "no dedicated upstream test identified"), ("contract", "no dedicated upstream contract file identified")] {
        if !rows.iter().any(|r| role(&r, kind)) {
            gaps.push(gap.into());
        }
    }
    let state = if !has_code {
        if rows.iter().any(|r| r.1["presence"] == "unmerged") { "unmerged" } else { "missing" }
    } else if gaps.is_empty() && !statuses.is_empty() && statuses.iter().all(|s| ["accepted", "final"].contains(s)) {
        "implemented"
    } else {
        "provisional"
    };
    gaps.extend(c.known_gaps.iter().cloned());
    json!({
        "id": c.id, "website_issue": c.website_issue, "title": c.title, "title_source": c.title_source, "state": state,
        "code_and_test_on_main": has_code && present.iter().any(|r| role(r, "test")),
        "artifacts": by_units(c.artifacts.iter().map(String::as_str)), "declared_statuses": statuses,
        "pending_prs": sorted(rows.iter().flat_map(|r| r.1["pending_prs"].as_array().into_iter().flatten()).filter_map(Value::as_u64)),
        "consumers": in_order(&c.consumers), "gaps": gaps,
    })
}

fn list<'a>(v: &'a Value, key: &str) -> impl Iterator<Item = &'a Value> {
    v[key].as_array().into_iter().flatten()
}

/// Compares the locked files with another revision. Only capabilities that use a changed path are affected.
///
/// # Errors
/// `usage` for a lock with another form, `drift` for an unknown revision or an unavailable blob.
pub fn drift(git: &Git, lock: &Value, rev: &str) -> Result<Value> {
    let bad = || DsiError::new(Kind::Usage, "bad_lock");
    if lock["schema"] != "dsi.compat-lock.v1" {
        return Err(bad());
    }
    let locked = lock["artifacts"].as_object().ok_or_else(bad)?;
    let commit = git.resolve_commit(rev)?;
    let tree = tree(git, &commit)?;
    let mut changes = BTreeMap::new();
    for (path, row) in locked {
        let now = file(&tree, path);
        let change = match (row["presence"].as_str().ok_or_else(bad)?, now) {
            ("present", None) => "removed",
            ("present", Some(e)) if row["blob"] != e.oid.as_str() => "modified",
            ("present", Some(_)) | (_, None) => continue,
            (_, Some(_)) => "added",
        };
        changes.insert(path.as_str(), change);
    }
    let hit = |p: &Value| p.as_str().is_some_and(|p| changes.contains_key(p));
    let affected: Vec<_> = list(lock, "capabilities").filter(|c| list(c, "artifacts").any(hit)).collect();
    let consumers =
        affected.iter().copied().chain(list(lock, "related").filter(|r| hit(&r["path"]))).flat_map(|r| list(r, "consumers")).filter_map(Value::as_u64);
    Ok(json!({
        "from": lock["product"]["commit"], "to": commit,
        "changes": by_units(changes.keys().copied()).iter().map(|p| json!({ "path": p, "change": changes[p] })).collect::<Vec<_>>(),
        "capabilities": affected.iter().map(|c| c["id"].clone()).collect::<Vec<_>>(),
        "consumers": sorted(consumers),
    }))
}
