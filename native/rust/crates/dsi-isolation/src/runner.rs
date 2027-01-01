//! The disposable Linux runner.
//!
//! It refuses instead of relaxing: a missing feature, a failed probe, a changed image or a host that is not an attested
//! disposable VM means no run.
use crate::host::{self, Facts, Setting};
use crate::image::{self, Programs, file_digest, folder};
use crate::limits::Limits;
use crate::probes::{self, Probe};
use crate::seccomp::{self, Op};
use crate::tree::{self, Change, ChangeLimits, Entry, Files};
use crate::{no, refusal};
use dsi_contracts::error::Result;
use dsi_contracts::{digest, sha256};
use dsi_policy::paths::check_relative_path;
use dsi_policy::redaction::redact;
use dsi_policy::shapes::is_id;
use serde_json::{Map, Value, json};
use std::collections::BTreeSet;
use std::fs::{self, Permissions};
use std::io::{self, Read};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Component, Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, SyncSender, sync_channel};
use std::sync::{Mutex, PoisonError};
use std::time::{Duration, Instant};

/// Bytes and entries of `/work`.
pub const WORK_LIMITS: (u64, u64) = (256 * 1_048_576, 60_000);
const QUALIFICATION_TTL_MS: i64 = 86_400_000;
const JAIL_SOURCE: &str = include_str!("../native/jail.c");
const PROBE_SOURCE: &str = include_str!("../native/probe.c");
/// The time in milliseconds.
pub type Clock = Box<dyn Fn() -> i64 + Send + Sync>;

/// Who says that this machine can be thrown away. The code records that as unverified.
#[derive(Clone, Debug, Default)]
pub struct Disposable {
    /// A person or a job.
    pub attested_by: String,
    /// What they say.
    pub vm_is_disposable: bool,
}
/// Reasons why this host may not run jobs. Empty when it may be probed.
#[must_use]
pub fn host_refusals(f: &Facts, d: &Disposable) -> Vec<&'static str> {
    let all = [
        (f.platform != "linux", "not_linux"),
        (f.arch != "x86_64", "arch_unsupported"),
        (f.uid != 0, "not_root"),
        (f.cgroup.is_none(), "cgroup_unavailable"),
        (!f.vm, "not_a_virtual_machine"),
        (f.swap && f.cgroup == Some(1), "swap_uncontrolled"),
        (!is_id(&d.attested_by) || !d.vm_is_disposable, "vm_disposability_unattested"),
    ];
    all.into_iter().filter_map(|(no, why)| no.then_some(why)).collect()
}

/// Everything that keeps a job in. Only the tests of this crate change it, to show that the probes notice.
pub(crate) struct Controls {
    pub jail: String,
    pub filter: Vec<Op>,
    pub settings: fn(u8, &Limits) -> Vec<Setting>,
    pub env: fn() -> Vec<(String, String)>,
    pub uid: fn() -> Result<u32>,
}
impl Controls {
    pub(crate) fn full() -> Self {
        Self { jail: JAIL_SOURCE.to_owned(), filter: seccomp::program(), settings: host::settings, env: Vec::new, uid: jail_uid }
    }
}
fn random<const N: usize>() -> Result<[u8; N]> {
    let mut b = [0; N];
    getrandom::fill(&mut b).map_err(|_| refusal("randomness_unavailable", ""))?;
    Ok(b)
}
fn random_hex<const N: usize>() -> Result<String> {
    Ok(random::<N>()?.iter().map(|x| format!("{x:02x}")).collect())
}
/// Each workspace gets its own user, far above any real account. The kernel counts some things by user, such as timers
/// and the memory for pipes, so with one shared user a job could use up what another one needs.
fn jail_uid() -> Result<u32> {
    Ok(1_000_000_000 + u32::from_le_bytes(random()?) % 1_000_000_000)
}

/// What a runner is made from.
pub struct Setup<'a> {
    /// A folder that only this runner's user can read.
    pub state_dir: &'a Path,
    /// The statement of the operator.
    pub disposable: Disposable,
    /// The only image that may be used, if it is known already.
    pub image_digest: Option<&'a str>,
    /// What the image holds.
    pub programs: Programs,
    /// Facts about this host.
    pub facts: Facts,
    /// The time.
    pub now: Clock,
}

/// The time of this host.
#[must_use]
pub fn system_clock() -> Clock {
    // A clock before 1970 gives a time at which nothing is qualified.
    Box::new(|| std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).ok().and_then(|d| i64::try_from(d.as_millis()).ok()).unwrap_or(-1))
}

/// Jobs that a sweep removed, and jobs of supervisors that still run.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Swept {
    /// Gone now.
    pub removed: Vec<String>,
    /// Never touched.
    pub kept: Vec<String>,
}
/// What is left on the host. Everything is empty after a clean end.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Leftovers {
    /// Folders of jobs.
    pub jobs: Vec<String>,
    /// Mount points.
    pub mounts: Vec<PathBuf>,
    /// Cgroups of these jobs.
    pub cgroups: Vec<String>,
}

/// One job's folder with the read-only base and the writable work. Dropping it removes both.
#[derive(Debug)]
pub struct Workspace {
    id: String,
    dir: PathBuf,
    uid: u32,
    sha: Option<String>,
    files: Files,
    base_digest: String,
    /// Files of the commit that were left out, because their name says that they hold credentials.
    pub masked: Vec<String>,
    runs: u64,
    gone: bool,
}
impl Workspace {
    /// The name of the job.
    #[must_use]
    pub fn id(&self) -> &str {
        &self.id
    }
    /// Of all files at the start, see [`tree::tree_digest`].
    #[must_use]
    pub fn tree_digest(&self) -> &str {
        &self.base_digest
    }
    /// The writable folder, as the host sees it.
    #[must_use]
    pub fn work(&self) -> PathBuf {
        self.dir.join("work")
    }
    pub(crate) fn uid(&self) -> u32 {
        self.uid
    }
    pub(crate) fn dir(&self) -> &Path {
        &self.dir
    }
}
impl Drop for Workspace {
    fn drop(&mut self) {
        if !self.gone {
            // The journal is still there if this fails, so the next sweep tries again.
            let _ = remove_job(&self.id, &self.dir);
        }
    }
}
fn remove_job(id: &str, dir: &Path) -> Result<()> {
    host::kill_cgroup(id)?;
    host::remove_cgroup(id)?;
    host::unmount_under(dir)?;
    // First another name with its owner. The journal goes at some moment while the folder is removed, and a sweep would
    // then take the rest for a job that crashed.
    let last = dir.with_file_name(staging("gone")?);
    let gone = |r: io::Result<()>| r.or_else(|e| if e.kind() == io::ErrorKind::NotFound { Ok(()) } else { no("workspace_cleanup_failed") });
    gone(fs::rename(dir, &last))?;
    gone(fs::remove_dir_all(last))
}

/// Options of one run.
#[derive(Default)]
pub struct RunOptions<'a> {
    /// What it may use.
    pub limits: Limits,
    /// More variables. Names of loaders and values that look like credentials are refused.
    pub env: Vec<(String, String)>,
    /// The folder to start in. `/work` when empty.
    pub cwd: String,
    /// The job cannot change `/work`.
    pub read_only_work: bool,
    /// Ends the job when it becomes true.
    pub cancel: Option<&'a AtomicBool>,
    /// Asked before the start and every 50 ms. An answer ends the job and is its code. Pass the check of the broker, so
    /// that a halt or a lost lease ends the job.
    pub check: Option<&'a dyn Fn() -> Option<String>>,
}

/// What a run has used.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Usage {
    /// Time on the clock.
    pub wall_ms: i64,
    /// CPU time of all processes.
    pub cpu_ms: i64,
    /// How often the kernel held it back.
    pub cpu_throttled: Option<i64>,
    /// The most memory at once.
    pub memory_peak_bytes: Option<i64>,
    /// Everything that it printed, also what was cut.
    pub output_bytes: i64,
}
/// How a run ended.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Status {
    /// The command ended by itself.
    Completed,
    /// It reached a limit and was ended.
    Limit,
    /// Somebody ended it.
    Cancelled,
    /// It never ran, or nobody can say how it ended.
    Refused,
}
impl Status {
    /// The name in the record.
    #[must_use]
    pub const fn name(self) -> &'static str {
        match self {
            Self::Completed => "completed",
            Self::Limit => "limit",
            Self::Cancelled => "cancelled",
            Self::Refused => "refused",
        }
    }
}
/// The result of one run.
#[derive(Clone, Debug)]
pub struct Outcome {
    /// How it ended.
    pub status: Status,
    /// Why, unless it completed.
    pub code: Option<String>,
    /// The step and error number of a failed set-up.
    pub detail: Option<String>,
    /// Of the command.
    pub exit_code: Option<i64>,
    /// The signal that ended the command.
    pub exit_signal: Option<i64>,
    /// At most `output_bytes`.
    pub stdout: String,
    /// At most `output_bytes`.
    pub stderr: String,
    /// Nothing when it never started.
    pub usage: Option<Usage>,
    /// What it was allowed.
    pub limits: Limits,
    /// Of the runner's identity.
    pub runner_digest: String,
    /// The commit.
    pub base_sha: Option<String>,
    /// Of all files of the base.
    pub base_digest: String,
    /// The number of this run in its workspace.
    pub run: u64,
}
impl Outcome {
    /// The command ended by itself with 0.
    #[must_use]
    pub fn ok(&self) -> bool {
        self.status == Status::Completed && self.exit_code == Some(0)
    }
    /// A regular command exit can return screened edits, even when a test exits nonzero.
    pub(crate) fn can_harvest(&self) -> bool {
        self.status == Status::Completed && self.exit_code.is_some() && self.exit_signal.is_none()
    }
    /// The part that may be stored: digests in place of the output.
    #[must_use]
    pub fn receipt(&self) -> Value {
        let u = self.usage.as_ref().map(|u| {
            json!({ "wall_ms": u.wall_ms, "cpu_ms": u.cpu_ms, "cpu_throttled": u.cpu_throttled, "memory_peak_bytes": u.memory_peak_bytes, "output_bytes": u.output_bytes })
        });
        json!({
            "schema": "dsi.sandbox-result.v2", "status": self.status.name(), "code": self.code, "exit_code": self.exit_code, "exit_signal": self.exit_signal, "usage": u,
            "limits": self.limits.to_value(), "ok": self.ok(), "runner_digest": self.runner_digest, "base_sha": self.base_sha, "base_digest": self.base_digest, "run": self.run,
            "stdout_digest": sha256(self.stdout.as_bytes()), "stderr_digest": sha256(self.stderr.as_bytes()),
        })
    }
}

struct Ended {
    status: Status,
    code: Option<String>,
    detail: Option<String>,
    exit_code: Option<i64>,
    exit_signal: Option<i64>,
}
impl Ended {
    fn new(status: Status, code: &str) -> Self {
        Self { status, code: Some(code.to_owned()), detail: None, exit_code: None, exit_signal: None }
    }
}
struct Qualification {
    at: i64,
    expires_at: i64,
    receipt: Value,
}
struct Binaries {
    jail: PathBuf,
    probe: PathBuf,
    filter: PathBuf,
}

/// Runs jobs on this host. Several threads may use one runner at once.
pub struct Runner {
    dir: PathBuf,
    own: PathBuf,
    facts: Facts,
    now: Clock,
    controls: Controls,
    identity: Value,
    identity_digest: String,
    bin: Binaries,
    qualified: Mutex<Option<Qualification>>,
    /// What the start removed and kept.
    pub recovered: Swept,
}

fn compile(name: &str, source: &str, dir: &Path) -> Result<PathBuf> {
    let (out, from) = (dir.join(name), dir.join(format!("{name}.c")));
    let make = || -> io::Result<bool> {
        fs::write(&from, source)?;
        let mut c = Command::new("/usr/bin/gcc");
        c.args(["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-static", "-o"])
            .arg(&out)
            .arg(&from)
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .env("LC_ALL", "C");
        let done = c.stdin(Stdio::null()).output()?.status.success();
        fs::set_permissions(&out, Permissions::from_mode(0o555))?;
        Ok(done)
    };
    if make().unwrap_or(false) { Ok(out) } else { Err(refusal("native_build_failed", name)) }
}

/// A name that holds its owner, for a folder that has no journal yet.
fn staging(kind: &str) -> Result<String> {
    let me = host::process_identity(std::process::id()).ok_or_else(|| refusal("process_identity_unavailable", ""))?;
    Ok(format!("new-{kind}-{}-{}-{}", me["pid"], me["start"].as_str().unwrap_or_default(), random_hex::<6>()?))
}
fn is_staging(name: &str) -> bool {
    let part: Vec<&str> = name.split('-').collect();
    matches!(part.as_slice(), ["new", _, pid, _, end] if pid.parse::<u32>().is_ok() && is_name(end, "", 12))
}
fn staging_is_alive(name: &str) -> bool {
    let part: Vec<&str> = name.split('-').collect();
    let [_, _, pid, start, _] = part.as_slice() else { return false };
    pid.parse().ok().and_then(host::process_identity).is_some_and(|i| i["start"] == *start)
}
/// Makes a folder that names its owner from the first moment, so that no other runner takes it for one that crashed.
fn owned_folder(parent: &Path, kind: &str, name: &str, journal: &str) -> Result<PathBuf> {
    let owner = host::process_identity(std::process::id());
    let (first, last) = (parent.join(staging(kind)?), parent.join(name));
    let make = || -> io::Result<()> {
        folder(&first, 0o700)?;
        fs::write(first.join(journal), json!({ "id": name, "supervisor": owner }).to_string())?;
        fs::rename(&first, &last)
    };
    make().map_err(|_| refusal("state_dir_unwritable", ""))?;
    Ok(last)
}
fn owner_of(dir: &Path, journal: &str) -> Option<Value> {
    dsi_contracts::json::parse(&fs::read(dir.join(journal)).ok()?).ok().map(|v| v["supervisor"].clone())
}
fn names(dir: &Path) -> Result<Vec<String>> {
    let unexpected = || refusal("state_dir_unexpected", "");
    let mut l =
        fs::read_dir(dir).map_err(|_| unexpected())?.map(|e| e.ok()?.file_name().into_string().ok()).collect::<Option<Vec<_>>>().ok_or_else(unexpected)?;
    l.sort();
    Ok(l)
}
fn is_name(name: &str, prefix: &str, digits: usize) -> bool {
    name.strip_prefix(prefix).is_some_and(|h| h.len() == digits && h.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')))
}
/// What is on the host for this state folder. An operator can ask without a qualified runner.
pub fn leftovers(dir: &Path) -> Result<Leftovers> {
    let jobs = names(&dir.join("jobs"))?;
    let cgroups = host::list_cgroups().into_iter().filter(|id| jobs.contains(id)).collect();
    Ok(Leftovers { mounts: host::mounts_under(dir), cgroups, jobs })
}
/// Removes what crashed supervisors left. Jobs of live supervisors are kept. An operator can ask without a qualified
/// runner. A folder without `jobs` is refused, and only names that a runner gives are touched.
pub fn sweep(dir: &Path) -> Result<Swept> {
    let mut out = Swept::default();
    let jobs = dir.join("jobs");
    for id in names(&jobs)? {
        let at = jobs.join(&id);
        if is_staging(&id) {
            if !staging_is_alive(&id) {
                remove_job(&id, &at)?;
            }
            continue;
        }
        if !is_name(&id, "job-", 16) {
            return no("state_dir_unexpected");
        }
        if owner_of(&at, "job.json").is_some_and(|o| host::is_alive(&o)) {
            out.kept.push(id);
        } else if at.exists() {
            remove_job(&id, &at)?;
            out.removed.push(id);
        }
    }
    for name in names(dir)? {
        let at = dir.join(&name);
        let dead = if is_staging(&name) {
            !staging_is_alive(&name)
        } else {
            is_name(&name, "runner-", 12) && !owner_of(&at, "owner.json").is_some_and(|o| host::is_alive(&o))
        };
        if dead {
            // Another start can be faster.
            let _ = fs::remove_dir_all(at);
        }
    }
    Ok(out)
}

fn state_dir(dir: &Path) -> Result<()> {
    let odd = |b: &u8| b.is_ascii_whitespace() || matches!(b, b',' | b'\\');
    let text = dir.to_str().ok_or_else(|| refusal("state_dir_invalid", ""))?;
    let plain: PathBuf = dir.components().filter(|c| matches!(c, Component::RootDir | Component::Normal(_))).collect();
    if !dir.is_absolute() || plain.to_str() != Some(text) || text.bytes().any(|b| odd(&b)) {
        return no("state_dir_invalid");
    }
    // The probes listen on a socket below it, and the kernel cuts such a path at 107 bytes.
    if text.len() > 88 {
        return Err(refusal("state_dir_invalid", "too_long"));
    }
    let make = || -> io::Result<bool> {
        fs::create_dir_all(dir)?;
        let m = fs::symlink_metadata(dir)?;
        if !m.is_dir() || m.uid() != 0 {
            return Ok(false);
        }
        fs::set_permissions(dir, Permissions::from_mode(0o700))?;
        let jobs = dir.join("jobs");
        if !jobs.exists() {
            // Another runner can make it at the same time.
            folder(&jobs, 0o700).or_else(|e| if jobs.is_dir() { Ok(()) } else { Err(e) })?;
        }
        Ok(true)
    };
    if make().unwrap_or(false) { Ok(()) } else { no("state_dir_invalid") }
}

impl Runner {
    /// Removes what crashed runners left, builds the image and the jail, and runs every probe. Refuses if one fails.
    pub fn prepare(setup: Setup) -> Result<Self> {
        Self::prepare_with(setup, Controls::full(), &probes::run)
    }
    pub(crate) fn prepare_with(s: Setup, controls: Controls, probes: &dyn Fn(&Self) -> Result<Vec<Probe>>) -> Result<Self> {
        let refusals = host_refusals(&s.facts, &s.disposable);
        if !refusals.is_empty() {
            return Err(refusal("host_refused", refusals.join(",")));
        }
        state_dir(s.state_dir)?;
        let recovered = sweep(s.state_dir)?;
        // A private build per runner: a second runner never replaces files in use.
        let own = owned_folder(s.state_dir, "runner", &format!("runner-{}", random_hex::<6>()?), "owner.json")?;
        let bin = Binaries { jail: own.join("jail"), probe: own.join("probe"), filter: own.join("filter.bpf") };
        let mut r = Self {
            dir: s.state_dir.to_owned(),
            own,
            facts: s.facts,
            now: s.now,
            controls,
            identity: Value::Null,
            identity_digest: String::new(),
            bin,
            qualified: Mutex::new(None),
            recovered,
        };
        r.build(&s.programs, s.image_digest)?;
        r.qualify(&s.disposable, probes)?;
        Ok(r)
    }
    fn build(&mut self, programs: &Programs, pinned: Option<&str>) -> Result<()> {
        let image = image::build(&self.image_root(), programs)?;
        if pinned.is_some_and(|p| image["digest"] != p) {
            return no("image_digest_mismatch");
        }
        compile("jail", &self.controls.jail, &self.own)?;
        compile("probe", PROBE_SOURCE, &self.own)?;
        let unwritable = |_| refusal("state_dir_unwritable", "");
        fs::write(&self.bin.filter, seccomp::bytes(&self.controls.filter)).map_err(unwritable)?;
        self.identity = json!({
            "backend": "linux-jail-v2", "image": image["digest"], "seccomp": file_digest(&self.bin.filter).map_err(unwritable)?, "jail": file_digest(&self.bin.jail).map_err(unwritable)?,
            "jail_source": sha256(self.controls.jail.as_bytes()), "kernel": self.facts.kernel, "boot_id": self.facts.boot_id, "cgroup": self.facts.cgroup,
            "supervisor_source": crate::revision::source_digest()?,
        });
        self.identity_digest = digest(&self.identity)?;
        Ok(())
    }
    fn qualify(&self, disposable: &Disposable, probes: &dyn Fn(&Self) -> Result<Vec<Probe>>) -> Result<()> {
        let results = probes(self)?;
        let failed: Vec<&str> = results.iter().filter(|p| !p.pass).map(|p| p.id.as_str()).collect();
        if results.is_empty() || !failed.is_empty() {
            return Err(refusal("probe_failed", if results.is_empty() { "none_ran".to_owned() } else { failed.join(",") }));
        }
        let at = (self.now)();
        let expires_at = at.saturating_add(QUALIFICATION_TTL_MS);
        let receipt = json!({
            "schema": "dsi.isolation-qualification.v1", "runner": self.identity, "runner_digest": self.identity_digest, "virtual_machine": self.facts.vm,
            "disposable_vm": { "attested_by": disposable.attested_by, "verified": false },
            "probes": results.iter().map(Probe::to_value).collect::<Vec<_>>(), "passed": true, "at": at, "expires_at": expires_at,
        });
        *self.lock() = Some(Qualification { at, expires_at, receipt });
        Ok(())
    }
    fn lock(&self) -> std::sync::MutexGuard<'_, Option<Qualification>> {
        self.qualified.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The image, jail, filter, kernel and start of the host that were probed.
    #[must_use]
    pub fn identity(&self) -> &Value {
        &self.identity
    }
    /// The record of the probes, while it counts.
    #[must_use]
    pub fn qualification(&self) -> Option<Value> {
        self.lock().as_ref().map(|q| q.receipt.clone())
    }
    /// The folder that the jail shows as `/`.
    #[must_use]
    pub fn image_root(&self) -> PathBuf {
        self.own.join("image")
    }
    pub(crate) fn own_dir(&self) -> &Path {
        &self.own
    }
    pub(crate) fn probe_binary(&self) -> &Path {
        &self.bin.probe
    }
    /// Pin for the tools of the broker. Any change to the runner changes it.
    #[must_use]
    pub fn tool_pin(&self) -> (String, String) {
        ("2".to_owned(), self.identity_digest.clone())
    }

    fn require_qualified(&self) -> Result<()> {
        let now = (self.now)();
        if !self.lock().as_ref().is_some_and(|q| (q.at..q.expires_at).contains(&now)) {
            return no("not_qualified");
        }
        if host::boot_id() != self.facts.boot_id || self.facts.boot_id.is_none() {
            return Err(refusal("not_qualified", "rebooted"));
        }
        // Each run uses the image that was probed, byte for byte.
        let same = |f: &Path, k: &str| file_digest(f).is_ok_and(|d| self.identity[k] == d.as_str());
        let image = image::manifest(&self.image_root()).is_ok_and(|m| m["digest"] == self.identity["image"]);
        if !image || !same(&self.bin.jail, "jail") || !same(&self.bin.filter, "seccomp") {
            // It does not recover by itself.
            *self.lock() = None;
            return no("runner_changed");
        }
        Ok(())
    }

    // ------------------------------------------------------------ workspaces
    pub(crate) fn allocate(&self, files: Files, sha: Option<String>, masked: Vec<String>) -> Result<Workspace> {
        let id = format!("job-{}", random_hex::<8>()?);
        let (base_digest, uid) = (tree::tree_digest(&files)?, (self.controls.uid)()?);
        // The journal comes first, so a crash at any later point can be swept.
        let dir = owned_folder(&self.dir.join("jobs"), "job", &id, "job.json")?;
        let ws = Workspace { id, dir, uid, sha, files, base_digest, masked, runs: 0, gone: false };
        let unwritable = |_: io::Error| refusal("workspace_unwritable", "");
        for d in ["root", "base", "work"] {
            folder(&ws.dir.join(d), 0o755).map_err(unwritable)?;
        }
        host::mount_tmpfs(&ws.work(), WORK_LIMITS.0, WORK_LIMITS.1, uid)?;
        tree::write_tree(&ws.dir.join("base"), &ws.files, 0).map_err(unwritable)?;
        tree::write_tree(&ws.work(), &ws.files, uid).map_err(unwritable)?;
        Ok(ws)
    }
    /// The files of a pinned commit with the changes of `overlay`, once as the read-only `/base` and once as `/work`.
    pub fn create_workspace(&self, repo: &Path, sha: &str, overlay: &[Change]) -> Result<Workspace> {
        self.create_workspace_without(repo, sha, overlay, &|_| BTreeSet::new()).map(|w| w.0)
    }
    /// The same without the files that `leave_out` picks, and which these are. A change of one of them is refused.
    pub fn create_workspace_without(
        &self,
        repo: &Path,
        sha: &str,
        overlay: &[Change],
        leave_out: &dyn Fn(&Files) -> BTreeSet<String>,
    ) -> Result<(Workspace, BTreeSet<String>)> {
        self.require_qualified()?;
        // Root writes these files, so a path may never lead out of the folder.
        if overlay.iter().any(|c| check_relative_path(&c.path).is_some()) {
            return no("change_path_refused");
        }
        let mut rev = tree::read_revision(repo, sha)?;
        let left_out = leave_out(&rev.files);
        if overlay.iter().any(|c| left_out.contains(&c.path)) {
            return no("change_path_left_out");
        }
        rev.files.retain(|p, _| !left_out.contains(p));
        for c in overlay {
            match &c.now {
                Some((content, executable)) => rev.files.insert(c.path.clone(), Entry::new(content.clone().into_bytes(), *executable)),
                None => rev.files.remove(&c.path),
            };
        }
        Ok((self.allocate(rev.files, Some(sha.to_owned()), rev.masked)?, left_out))
    }
    /// Removes processes, mounts and files of a job, and says so if that fails.
    pub fn destroy(&self, mut ws: Workspace) -> Result<()> {
        remove_job(&ws.id, &ws.dir)?;
        ws.gone = true;
        Ok(())
    }
    /// The changed text files. No run can go on, because a run borrows the workspace.
    pub fn harvest(&self, ws: &Workspace, ignore: &[&str], limits: ChangeLimits) -> Result<Vec<Change>> {
        tree::harvest(&ws.work(), &ws.files, ignore, limits)
    }
    /// Removes what crashed supervisors left. Jobs of live supervisors are kept.
    pub fn sweep(&self) -> Result<Swept> {
        sweep(&self.dir)
    }
    /// What is on the host for this state folder.
    pub fn leftovers(&self) -> Result<Leftovers> {
        leftovers(&self.dir)
    }

    // ------------------------------------------------------------- execution
    /// Runs one command. When it returns, no process of the job is left.
    pub fn run(&self, ws: &mut Workspace, argv: &[&str], o: &RunOptions) -> Result<Outcome> {
        self.require_qualified()?;
        self.execute(ws, argv, o)
    }
    pub(crate) fn execute(&self, ws: &mut Workspace, argv: &[&str], o: &RunOptions) -> Result<Outcome> {
        let limits = o.limits.clone().checked()?;
        let cwd = if o.cwd.is_empty() { "/work" } else { &o.cwd };
        if !argv.first().is_some_and(|p| p.starts_with('/')) || argv.iter().any(|a| a.contains('\0') || a.len() >= 65536) || !inside(cwd) {
            return no("command_invalid");
        }
        if let Some((k, _)) = o.env.iter().find(|(k, v)| !may_have(k, v)) {
            return Err(refusal("env_refused", k));
        }
        ws.runs += 1;
        let refused = o.cancel.is_some_and(|c| c.load(Ordering::SeqCst)).then(|| "aborted".to_owned()).or_else(|| o.check.and_then(|c| c()));
        let (e, streams, usage) = match refused {
            Some(code) => (Ended::new(Status::Cancelled, &code), [String::new(), String::new()], None),
            None => {
                let ran = self.supervised(ws, argv, o, &limits, cwd);
                // Nothing is returned before every process of the job is gone.
                host::kill_cgroup(&ws.id)?;
                host::remove_cgroup(&ws.id)?;
                ran?
            }
        };
        let [stdout, stderr] = streams;
        let Ended { status, code, detail, exit_code, exit_signal } = e;
        let (runner_digest, base_sha, base_digest) = (self.identity_digest.clone(), ws.sha.clone(), ws.base_digest.clone());
        Ok(Outcome { status, code, detail, exit_code, exit_signal, stdout, stderr, usage, limits, runner_digest, base_sha, base_digest, run: ws.runs })
    }

    fn supervised(&self, ws: &Workspace, argv: &[&str], o: &RunOptions, l: &Limits, cwd: &str) -> Result<(Ended, [String; 2], Option<Usage>)> {
        let version = self.facts.cgroup.ok_or_else(|| refusal("cgroup_unavailable", ""))?;
        let procs = host::create_cgroup(&ws.id, &(self.controls.settings)(version, l))?;
        // The last value of a name counts, so nobody can replace the fixed ones.
        let fixed = [("PATH", "/usr/bin:/bin"), ("HOME", "/tmp"), ("TMPDIR", "/tmp"), ("LANG", "C.UTF-8"), ("TZ", "UTC")];
        let mut env = Map::new();
        env.extend((self.controls.env)().into_iter().chain(o.env.iter().cloned()).map(|(k, v)| (k, v.into())));
        env.extend(fixed.map(|(k, v)| (k.to_owned(), v.into())));
        let env: Vec<String> = env.iter().filter_map(|(k, v)| Some(format!("{k}={}", v.as_str()?))).collect();

        let mut c = Command::new(&self.bin.jail);
        c.env_clear().current_dir("/").arg(ws.dir.join("root")).arg(self.image_root()).arg(ws.dir.join("base")).arg(ws.work());
        c.arg(if o.read_only_work { "ro" } else { "rw" }).args([l.tmp_bytes, l.file_bytes, l.open_files].map(|n| n.to_string())).arg(&self.bin.filter);
        c.arg(procs.iter().map(|p| p.to_string_lossy()).collect::<Vec<_>>().join(","))
            .arg(cwd)
            .arg(ws.uid.to_string())
            .arg(env.len().to_string())
            .args(env)
            .args(argv);
        let failed = |_: io::Error| refusal("jail_spawn_failed", "");
        let (status, theirs) = io::pipe().map_err(failed)?;
        let mut child = c.stdin(theirs).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(failed)?;
        // This side of the pipe has to be closed, or its end never comes.
        drop(c);
        let ran = Supervisor::watch(&ws.id, &mut child, status, o, l);
        // The jail itself is outside its process namespace, but it is in the cgroup. It ends now in any case.
        let killed = host::kill_cgroup(&ws.id);
        if ran.is_err() || killed.is_err() {
            let _ = child.kill();
        }
        let waited = child.wait();
        killed?;
        waited.map_err(|_| refusal("process_cleanup_failed", "supervisor_wait_failed"))?;
        ran
    }
}
impl Drop for Runner {
    fn drop(&mut self) {
        // The next start removes it if this fails.
        let _ = fs::remove_dir_all(&self.own);
    }
}

fn inside(cwd: &str) -> bool {
    let Some(rest) = ["/work", "/tmp", "/base"].iter().find_map(|r| cwd.strip_prefix(r)) else { return false };
    let part = |p: &str| !p.is_empty() && !p.contains("..") && p.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'));
    rest.is_empty() || rest.strip_prefix('/').is_some_and(|r| r.split('/').all(part))
}
fn may_have(k: &str, v: &str) -> bool {
    let name = k.len() <= 64 && k.starts_with(|c: char| c.is_ascii_uppercase()) && k.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_');
    let loads =
        ["LD_", "GLIBC_", "GCONV_"].iter().any(|p| k.starts_with(p)) || ["NODE_OPTIONS", "PATH", "HOME", "PYTHONSTARTUP", "BASH_ENV", "ENV"].contains(&k);
    name && !loads && !v.contains('\0') && redact(&format!("{k}={v}")).findings.is_empty()
}

const STATUS: usize = 2;
struct Part(usize, Option<Vec<u8>>);
fn pump(from: impl Read + Send + 'static, which: usize, to: SyncSender<Part>) {
    std::thread::spawn(move || {
        let mut from = from;
        let mut b = vec![0; 65536];
        loop {
            let read = match from.read(&mut b) {
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                r => r.unwrap_or(0),
            };
            let part = (read > 0).then(|| b.get(..read).unwrap_or_default().to_vec());
            let end = part.is_none();
            if to.send(Part(which, part)).is_err() || end {
                return;
            }
        }
    });
}
/// Follows one jail from its start until nothing of it is left.
struct Supervisor<'a> {
    id: &'a str,
    limits: &'a Limits,
    stop: Option<Ended>,
    data: [Vec<u8>; 3],
    size: [i64; 2],
    cpu_peak: i64,
}
impl Supervisor<'_> {
    fn watch(id: &str, child: &mut Child, status: io::PipeReader, o: &RunOptions, limits: &Limits) -> Result<(Ended, [String; 2], Option<Usage>)> {
        const POLL: Duration = Duration::from_millis(50);
        let begin = Instant::now();
        let ms = || i64::try_from(begin.elapsed().as_millis()).unwrap_or(i64::MAX);
        let mut s = Supervisor { id, limits, stop: None, data: Default::default(), size: [0; 2], cpu_peak: 0 };
        // Bounded, so a job that floods its output waits instead of filling the memory here.
        let (to, from) = sync_channel(16);
        let streams = (child.stdout.take(), child.stderr.take());
        let (Some(stdout), Some(stderr)) = streams else { return no("jail_spawn_failed") };
        pump(stdout, 0, to.clone());
        pump(stderr, 1, to.clone());
        pump(status, STATUS, to);
        let (mut open, mut running, mut next, mut give_up) = (3, true, Instant::now() + POLL, None);
        while open > 0 {
            match Self::next(&from, next) {
                Some(Part(STATUS, None)) => {
                    // The jail itself has ended. A process that is left could hold the other two open.
                    host::kill_cgroup(id)?;
                    (open, running) = (open - 1, false);
                }
                Some(Part(_, None)) => open -= 1,
                Some(Part(which, Some(b))) => s.take(which, &b)?,
                None => {}
            }
            if running && ms() > limits.wall_ms {
                s.kill(Ended::new(Status::Limit, "wall_limit"))?;
            }
            if running && s.stop.is_none() && Instant::now() >= next {
                s.poll(o)?;
            }
            if Instant::now() >= next {
                next = Instant::now() + POLL;
            }
            if open > 0 && (!running || s.stop.is_some()) && Instant::now() > *give_up.get_or_insert_with(|| Instant::now() + Duration::from_secs(10)) {
                return Err(refusal("process_cleanup_failed", "output_held_open"));
            }
        }
        let used = host::cgroup_usage(id);
        let ended = s.verdict(used.oom_kills, used.cpu_ms);
        let usage = Usage {
            wall_ms: ms(),
            cpu_ms: s.cpu_peak.max(used.cpu_ms.unwrap_or(0)),
            cpu_throttled: used.cpu_throttled,
            memory_peak_bytes: used.memory_peak,
            output_bytes: s.size[0].saturating_add(s.size[1]),
        };
        let text = |b: &[u8]| String::from_utf8_lossy(b).into_owned();
        Ok((ended, [text(&s.data[0]), text(&s.data[1])], Some(usage)))
    }
    fn next(from: &Receiver<Part>, until: Instant) -> Option<Part> {
        match from.recv_timeout(until.saturating_duration_since(Instant::now())) {
            Ok(p) => Some(p),
            Err(RecvTimeoutError::Timeout) => None,
            // Every reader says that it has ended before it goes.
            Err(RecvTimeoutError::Disconnected) => Some(Part(0, None)),
        }
    }
    fn kill(&mut self, why: Ended) -> Result<()> {
        if self.stop.is_none() {
            self.stop = Some(why);
            host::kill_cgroup(self.id)?;
        }
        Ok(())
    }
    fn take(&mut self, which: usize, b: &[u8]) -> Result<()> {
        let most = if which == STATUS { 4096 } else { usize::try_from(self.limits.output_bytes).unwrap_or(0) };
        if let Some(d) = self.data.get_mut(which) {
            d.extend(b.iter().take(most.saturating_sub(d.len())));
        }
        let Some(size) = self.size.get_mut(which) else { return Ok(()) };
        *size = size.saturating_add(i64::try_from(b.len()).unwrap_or(i64::MAX));
        if *size > self.limits.output_bytes { self.kill(Ended::new(Status::Limit, "output_limit")) } else { Ok(()) }
    }
    fn poll(&mut self, o: &RunOptions) -> Result<()> {
        let cpu = host::cgroup_usage(self.id).cpu_ms;
        self.cpu_peak = self.cpu_peak.max(cpu.unwrap_or(0));
        let why = match cpu {
            None => Some(Ended::new(Status::Limit, "cpu_usage_unreadable")),
            Some(n) if n > self.limits.cpu_ms => Some(Ended::new(Status::Limit, "cpu_limit")),
            _ if o.cancel.is_some_and(|c| c.load(Ordering::SeqCst)) => Some(Ended::new(Status::Cancelled, "aborted")),
            _ => o.check.and_then(|c| c()).map(|code| Ended::new(Status::Cancelled, &code)),
        };
        why.map_or(Ok(()), |w| self.kill(w))
    }
    fn verdict(&mut self, oom_kills: Option<i64>, cpu: Option<i64>) -> Ended {
        if let Some(e) = self.stop.take() {
            return e;
        }
        let text = String::from_utf8_lossy(&self.data[STATUS]).into_owned();
        let lines: Vec<Vec<&str>> = text.lines().map(|l| l.split(' ').collect()).collect();
        if let Some([_, step, errno]) = lines.iter().map(Vec::as_slice).find(|l| l.first() == Some(&"setup-failed")) {
            return Ended { detail: Some(format!("{step}:{errno}")), ..Ended::new(Status::Refused, "setup_failed") };
        }
        if oom_kills.is_some_and(|n| n > 0) {
            return Ended::new(Status::Limit, "memory_limit");
        }
        if cpu.is_some_and(|n| n > self.limits.cpu_ms) {
            return Ended::new(Status::Limit, "cpu_limit");
        }
        let end = match lines.as_slice() {
            [ready, end, ..] if *ready == ["ready", "-", "0"] => end.as_slice(),
            _ => &[],
        };
        let done = |exit_code, exit_signal| Ended { status: Status::Completed, code: None, detail: None, exit_code, exit_signal };
        match end {
            ["exit", "code", n] if n.parse::<i64>().is_ok() => done(n.parse().ok(), None),
            ["exit", "signal", n] if n.parse::<i64>().is_ok() => done(None, n.parse().ok()),
            _ => Ended::new(Status::Refused, "no_exit_report"),
        }
    }
}

/// What the callers of a runner need from it. The tests of the review use one that runs nothing.
pub trait Jail {
    /// A place for one job.
    type Space;
    /// Version and digest for the tools of the broker.
    fn tool_pin(&self) -> (String, String);
    /// See [`Runner::create_workspace`].
    fn create_workspace(&self, repo: &Path, sha: &str, overlay: &[Change]) -> Result<Self::Space>;
    /// See [`Runner::run`].
    fn run(&self, ws: &mut Self::Space, argv: &[&str], o: &RunOptions) -> Result<Outcome>;
    /// See [`Runner::harvest`].
    fn harvest(&self, ws: &Self::Space) -> Result<Vec<Change>>;
    /// See [`Runner::destroy`].
    fn destroy(&self, ws: Self::Space) -> Result<()>;
}
impl Jail for Runner {
    type Space = Workspace;
    fn tool_pin(&self) -> (String, String) {
        Self::tool_pin(self)
    }
    fn create_workspace(&self, repo: &Path, sha: &str, overlay: &[Change]) -> Result<Workspace> {
        Self::create_workspace(self, repo, sha, overlay)
    }
    fn run(&self, ws: &mut Workspace, argv: &[&str], o: &RunOptions) -> Result<Outcome> {
        Self::run(self, ws, argv, o)
    }
    fn harvest(&self, ws: &Workspace) -> Result<Vec<Change>> {
        Self::harvest(self, ws, &[], ChangeLimits::default())
    }
    fn destroy(&self, ws: Workspace) -> Result<()> {
        Self::destroy(self, ws)
    }
}
