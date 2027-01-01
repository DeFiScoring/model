//! Backup and restore of the local state. A restore builds a new folder beside nothing in use, checks everything, applies
//! the rights of now, and only then takes the final name. The result is halted.
use crate::files::{Listed, Partial, copy, from_io, inside, list, list_value, names, private_folder, remove_partials, sync_all, there, write_new};
use crate::{Hook, drift, evidence, no, refused};
use dsi_authority::copy::copy_state;
use dsi_authority::store::{ANCHOR_FILE, Authority, Clock, Dirs, SCHEMA_VERSION};
use dsi_contracts::canonical::{canonical, compare, digest};
use dsi_contracts::error::{DsiError, Kind as Fail, Result};
use dsi_contracts::json::parse;
use dsi_contracts::time::utc_text;
use dsi_policy::shapes::{as_count, has_exact_keys, is_revision};
use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};

const REGISTRY: &str = "backups.jsonl";
const SCHEMA: &str = "dsi.backup.v1";
/// The file that allows local inference. Without it, inference is stopped.
const SWITCH: &str = "inference.switch";

/// What a store holds, and so how it is copied and checked.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// The state of the authority.
    Authority,
    /// Records with rights.
    Evidence,
    /// Plain files without rights of their own.
    Files,
}
impl Kind {
    /// The name in a manifest.
    pub const fn name(self) -> &'static str {
        match self {
            Self::Authority => "authority",
            Self::Evidence => "evidence",
            Self::Files => "files",
        }
    }
    /// The kind with this name.
    pub fn from_name(s: &str) -> Option<Self> {
        [Self::Authority, Self::Evidence, Self::Files].into_iter().find(|k| k.name() == s)
    }
}
/// One folder to save.
#[derive(Clone, Debug)]
pub struct Store {
    /// Its name in the backup.
    pub name: String,
    /// What it holds.
    pub kind: Kind,
    /// Where it is.
    pub dir: PathBuf,
}
/// What to save.
pub struct Backup<'a> {
    /// The stores.
    pub stores: &'a [Store],
    /// Names of stores that are built again and not saved, such as an index.
    pub derived: &'a [String],
    /// The new folder.
    pub out: &'a Path,
    /// The anchor of the authority. It is never saved.
    pub anchor: &'a Path,
    /// Every other anchor and watermark. None may lie in a saved store.
    pub floors: &'a [PathBuf],
    /// The commit that runs.
    pub revision: &'a str,
}
fn floor_file(path: &str) -> bool {
    let p = path.to_ascii_lowercase();
    p.contains("anchor") || p.contains("watermark")
}
fn store_name(n: &str) -> bool {
    n.len() <= 32 && n.starts_with(|c: char| c.is_ascii_lowercase()) && n.bytes().all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'-'))
}
fn never(n: &str) -> bool {
    floor_file(n) || ["blind", "holdout", "heldout", "secret"].iter().any(|w| n.contains(w)) || n.ends_with("key") || n.ends_with("keys")
}
fn inference_switch(f: &Listed) -> bool {
    Path::new(&f.path).file_name().is_some_and(|n| n == SWITCH)
}
fn text_time(clock: &Clock) -> Result<String> {
    clock().and_then(utc_text).ok_or_else(|| DsiError::new(Fail::Unavailable, "clock_invalid"))
}
fn anchor_there(anchor: &Path) -> Result<()> {
    if anchor.join(ANCHOR_FILE).exists() { Ok(()) } else { Err(DsiError::new(Fail::Unavailable, "anchor_missing")) }
}

/// Saves the stores. Gives the digest, which is written beside the anchor: a backup that is not in that list was not made
/// here, or was changed.
pub fn create(b: &Backup, clock: &Clock, hook: Hook) -> Result<Value> {
    if there(b.out) {
        return no("backup_exists");
    }
    if !is_revision(b.revision) {
        return Err(DsiError::new(Fail::Usage, "revision_not_pinned"));
    }
    anchor_there(b.anchor)?;
    if b.stores.is_empty() || b.stores.iter().map(|s| &s.name).collect::<BTreeSet<_>>().len() != b.stores.len() {
        return Err(DsiError::new(Fail::Usage, "backup_stores_invalid"));
    }
    let floors: Vec<&Path> = std::iter::once(b.anchor).chain(b.floors.iter().map(PathBuf::as_path)).collect();
    for s in b.stores {
        if !store_name(&s.name) || never(&s.name) {
            return no("store_must_not_be_backed_up");
        }
        for f in &floors {
            if inside(f, &s.dir)? || inside(&s.dir, f)? {
                return no("floor_inside_store");
            }
        }
        // The anchor of another store can lie in a folder that looks harmless. Restored with its state, it proves nothing.
        if s.kind != Kind::Authority && list(&s.dir)?.iter().any(|f| floor_file(&f.path)) {
            return no("floor_inside_store");
        }
        if inside(b.out, &s.dir)? {
            return no("backup_inside_store");
        }
    }
    for f in &floors {
        if inside(b.out, f)? {
            return no("backup_beside_anchor");
        }
    }
    let tmp = Partial::new(b.out)?;
    let (mut saved, mut bytes) = (vec![], 0);
    for s in b.stores {
        let to = tmp.path.join("stores").join(&s.name);
        private_folder(&to)?;
        if s.kind == Kind::Authority {
            copy_state(&s.dir, &to)?
        } else {
            copy(&s.dir, &to, &list(&s.dir)?)?
        }
        hook(&format!("saved:{}", s.name));
        let files = list(&to)?;
        bytes += files.iter().map(|f| f.bytes).sum::<u64>();
        saved.push((&s.name, json!({ "name": s.name, "kind": s.kind.name(), "files": list_value(&files) })));
    }
    saved.sort_by(|a, b| compare(a.0, b.0));
    let mut rebuild = b.derived.to_vec();
    rebuild.sort_by(|a, b| compare(a, b));
    let created_at = text_time(clock)?;
    let stores: Vec<Value> = saved.into_iter().map(|s| s.1).collect();
    let manifest =
        json!({ "schema": SCHEMA, "created_at": created_at, "revision": b.revision, "authority_schema": SCHEMA_VERSION, "stores": stores, "rebuild": rebuild });
    write_new(&tmp.path.join("manifest.json"), canonical(&manifest)?.as_bytes())?;
    sync_all(&tmp.path)?;
    let id = digest(&manifest)?;
    tmp.finish(b.out)?;
    let line = canonical(&json!({ "digest": id, "created_at": created_at }))?;
    let note = || {
        let mut f = OpenOptions::new().append(true).create(true).mode(0o600).open(b.anchor.join(REGISTRY))?;
        // The line before may have been cut off in a crash.
        f.write_all(format!("\n{line}\n").as_bytes())?;
        f.sync_all()
    };
    if let Err(e) = note() {
        // Nobody could ever restore it.
        let _ = fs::remove_dir_all(b.out);
        return Err(from_io(e));
    }
    Ok(json!({ "digest": id, "bytes": bytes, "created_at": created_at }))
}

/// A backup whose files are what its manifest says.
#[derive(Debug)]
pub struct Verified {
    /// The whole manifest.
    pub manifest: Value,
    /// Its digest.
    pub digest: String,
    stores: Vec<(String, Kind, Vec<Listed>)>,
}
impl Verified {
    /// The names of the stores.
    pub fn stores(&self) -> Vec<&str> {
        self.stores.iter().map(|s| s.0.as_str()).collect()
    }
}
fn corrupt(what: &str) -> DsiError {
    DsiError::with(Fail::Drift, "backup_corrupt", what)
}
fn listed(v: &Value) -> Option<Listed> {
    if !has_exact_keys(v, &["path", "bytes", "digest"]) {
        return None;
    }
    Some(Listed { path: v["path"].as_str()?.to_owned(), bytes: u64::try_from(as_count(&v["bytes"])?).ok()?, digest: v["digest"].as_str()?.to_owned() })
}
fn stored(v: &Value) -> Option<(String, Kind, Vec<Listed>)> {
    let ok = has_exact_keys(v, &["name", "kind", "files"]);
    let name = v["name"].as_str().filter(|n| ok && store_name(n) && !never(n))?;
    Some((name.to_owned(), Kind::from_name(v["kind"].as_str()?)?, v["files"].as_array()?.iter().map(listed).collect::<Option<_>>()?))
}
/// Compares every file with the manifest.
pub fn verify(dir: &Path) -> Result<Verified> {
    let bad = || corrupt("manifest");
    let text = fs::read(dir.join("manifest.json")).map_err(|_| bad())?;
    let manifest = parse(&text).map_err(|_| bad())?;
    if manifest["schema"] != SCHEMA || manifest["authority_schema"] != SCHEMA_VERSION {
        return Err(drift("backup_schema_unsupported"));
    }
    let keys = ["schema", "created_at", "revision", "authority_schema", "stores", "rebuild"];
    if !has_exact_keys(&manifest, &keys) || canonical(&manifest)?.as_bytes() != text {
        return Err(bad());
    }
    let stores: Vec<_> = manifest["stores"].as_array().and_then(|l| l.iter().map(stored).collect::<Option<_>>()).ok_or_else(bad)?;
    let wrong = |_| corrupt("stores");
    if names(&dir.join("stores")).map_err(wrong)? != stores.iter().map(|s| s.0.clone()).collect::<Vec<_>>() || names(dir).map_err(wrong)?.len() != 2 {
        return Err(corrupt("stores"));
    }
    for (name, _, files) in &stores {
        if list(&dir.join("stores").join(name)).map_err(|_| corrupt(name))? != *files {
            return Err(corrupt(name));
        }
    }
    Ok(Verified { digest: digest(&manifest)?, manifest, stores })
}

fn registered(anchor: &Path, id: &str) -> bool {
    let Ok(text) = fs::read_to_string(anchor.join(REGISTRY)) else { return false };
    // Half a last line belongs to a backup that was never confirmed.
    let Some((whole, _)) = text.rsplit_once('\n') else { return false };
    whole.lines().filter_map(|l| parse(l.as_bytes()).ok()).any(|v| v["digest"] == id)
}

/// Looks at one restored store with the restored authority, before the switch.
pub type Check<'a> = &'a dyn Fn(&Path, &Authority) -> Result<()>;
/// What to restore.
pub struct Restore<'a> {
    /// The backup.
    pub backup: &'a Path,
    /// The new folder.
    pub target: &'a Path,
    /// The anchor that survived.
    pub anchor: &'a Path,
    /// A store of plain files has no rights of its own, so it needs a check here...
    pub checks: BTreeMap<&'a str, Check<'a>>,
    /// ...or its name here. That says: somebody else decides what may come back.
    pub unchecked: &'a [String],
}
/// Restores into a new folder. The state in use is not touched. The result is halted, and only a person can resume it.
pub fn restore(r: &Restore, clock: Clock, hook: Hook) -> Result<Value> {
    restore_inspected(r, clock, hook, None)
}

/// Read-only inspection of the private staged copy, before recovery advances the surviving authority.
pub(crate) type Inspect<'a> = &'a dyn Fn(&Path, &[&str]) -> Result<Value>;

pub(crate) fn restore_inspected(r: &Restore, clock: Clock, hook: Hook, inspect: Option<Inspect<'_>>) -> Result<Value> {
    let target = std::path::absolute(r.target).map_err(from_io)?;
    let parent = target.parent().ok_or_else(|| refused("path_invalid"))?;
    let guard = File::open(parent).map_err(from_io)?;
    rustix::fs::flock(&guard, rustix::fs::FlockOperation::NonBlockingLockExclusive)
        .map_err(|e| if e == rustix::io::Errno::WOULDBLOCK { refused("restore_in_progress") } else { from_io(e.into()) })?;
    if there(r.target) {
        return no("restore_target_exists");
    }
    if inside(r.target, r.anchor)? || inside(r.anchor, r.target)? {
        return no("restore_beside_anchor");
    }
    if inside(r.target, r.backup)? {
        return no("restore_inside_backup");
    }
    anchor_there(r.anchor)?;
    let b = verify(r.backup)?;
    if !registered(r.anchor, &b.digest) {
        return no("backup_not_registered");
    }
    let own: Vec<&String> = b.stores.iter().filter(|s| s.1 == Kind::Authority).map(|s| &s.0).collect();
    let [own] = own.as_slice() else { return no("backup_without_authority") };
    let open: Vec<&String> = b.stores.iter().filter(|s| s.1 == Kind::Files && !r.checks.contains_key(s.0.as_str())).map(|s| &s.0).collect();
    let nobody: Vec<&str> = open.iter().filter(|n| !r.unchecked.contains(n)).map(|n| n.as_str()).collect();
    if inspect.is_some() && !r.unchecked.is_empty() {
        return Err(DsiError::new(Fail::Usage, "unchecked_with_verification"));
    }
    if inspect.is_none() && !nobody.is_empty() {
        return Err(DsiError::with(Fail::Refused, "store_needs_a_check", nobody.join(", ")));
    }
    // A check with a wrong name would never run.
    if r.checks.keys().any(|n| !b.stores().contains(n)) || r.unchecked.iter().any(|n| !open.contains(&n)) {
        return Err(DsiError::new(Fail::Usage, "store_unknown"));
    }
    let disk = rustix::fs::statvfs(parent).map_err(|e| from_io(e.into()))?;
    let need: u64 = b.stores.iter().flat_map(|s| &s.2).map(|f| f.bytes).sum();
    if disk.f_bavail.saturating_mul(disk.f_frsize) < need.saturating_add(need / 5) {
        return Err(DsiError::new(Fail::Unavailable, "disk_full"));
    }

    let restored_at = text_time(&clock)?;
    // Retry cleanup and staging share a lock. A retry cannot delete a copy a live restore is building.
    remove_partials(r.target)?;
    let tmp = Partial::new(r.target)?;
    let mut stopped = vec![];
    for (name, _, files) in &b.stores {
        let to = tmp.path.join(name);
        private_folder(&to)?;
        copy(&r.backup.join("stores").join(name), &to, files)?;
        // The backup could have changed after it was verified.
        if list(&to)? != *files {
            return Err(corrupt(name));
        }
        // Somebody can have stopped inference after the backup. So an old permission never comes back, and a person gives a new one.
        for f in files.iter().filter(|f| inference_switch(f)) {
            fs::remove_file(to.join(&f.path)).map_err(from_io)?;
            stopped.push(format!("{name}/{}", f.path));
        }
        hook(&format!("copied:{name}"));
    }
    let verified = inspect.map(|inspect| inspect(&tmp.path, &nobody)).transpose()?;
    if verified.is_some() {
        let mut expected = b.stores();
        expected.sort_unstable();
        if names(&tmp.path)? != expected {
            return no("restore_verifier_changed_copy");
        }
        for (name, _, files) in &b.stores {
            let after = list(&tmp.path.join(name))?;
            if !after.iter().eq(files.iter().filter(|f| !inference_switch(f))) {
                return no("restore_verifier_changed_copy");
            }
        }
    }
    // From here the anchor moves on, and the old state would need a recovery too.
    let (authority, lost) = Authority::recover(&Dirs::new(tmp.path.join(own.as_str()), r.anchor), clock)?;
    hook("recovered");
    let mut withheld = Map::new();
    for (name, _, files) in b.stores.iter().filter(|s| s.1 == Kind::Evidence) {
        withheld.insert(name.clone(), evidence::clean(&tmp.path.join(name), files, &authority)?.into());
    }
    for (name, check) in &r.checks {
        check(&tmp.path.join(name), &authority)?;
    }
    let mut result = json!({
        "schema": "dsi.restore.v1", "backup": b.digest, "backup_created_at": b.manifest["created_at"], "restored_at": restored_at, "lost_audit_entries": lost,
        "withheld": withheld, "inference_stopped": stopped, "unchecked": if verified.is_some() { vec![] } else { open }, "rebuild": b.manifest["rebuild"], "halted": true,
    });
    if let Some(report) = verified {
        result["verification"] = report;
        let floor = authority.floor()?;
        result["verification"]["authority"] =
            json!({ "generation": floor.generation, "epoch": floor.epoch, "fence": floor.fence, "audit_head": floor.audit_hash });
    }
    write_new(&tmp.path.join("restore.json"), canonical(&result)?.as_bytes())?;
    drop(authority);
    sync_all(&tmp.path)?;
    hook("before-switch");
    tmp.finish(r.target).map_err(|e| if e.code == "target_exists" { refused("restore_target_exists") } else { e })?;
    Ok(result)
}
