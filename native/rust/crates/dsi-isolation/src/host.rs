//! Facts about the host, cgroups, mounts and the identity of processes.
use crate::limits::Limits;
use crate::{no, refusal};
use dsi_contracts::error::Result;
use rustix::mount::{MountFlags, UnmountFlags, mount, unmount};
use rustix::process::{Pid, Signal, kill_process};
use serde_json::{Value, json};
use std::collections::BTreeSet;
use std::ffi::CString;
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

const CG: &str = "/sys/fs/cgroup";

fn read(p: impl AsRef<Path>) -> Option<String> {
    fs::read_to_string(p).ok().map(|s| s.trim().to_owned())
}

/// 2 when the unified tree holds the controllers that are needed, else 1, else nothing.
#[must_use]
pub fn cgroup_version() -> Option<u8> {
    let unified = read(format!("{CG}/cgroup.controllers")).unwrap_or_default();
    if ["memory", "pids", "cpu"].iter().all(|c| unified.split(' ').any(|x| x == *c)) {
        return Some(2);
    }
    V1.iter().all(|c| Path::new(&format!("{CG}/{c}/cgroup.procs")).exists()).then_some(1)
}

/// What this host is. Nothing here is a judgement.
#[derive(Clone, Debug)]
pub struct Facts {
    /// The operating system, as `std::env::consts::OS`.
    pub platform: String,
    /// The architecture, as `std::env::consts::ARCH`.
    pub arch: String,
    /// The release of the kernel.
    pub kernel: String,
    /// Changes with every start of the host.
    pub boot_id: Option<String>,
    /// The user of this process.
    pub uid: u32,
    /// The usable version of cgroups.
    pub cgroup: Option<u8>,
    /// The CPU says that it runs under a hypervisor. That shows a VM, not that the VM is disposable: an operator has to
    /// state that.
    pub vm: bool,
    /// Memory limits do not bind if pages can move to swap uncounted.
    pub swap: bool,
}
impl Facts {
    /// Of this host, now.
    #[must_use]
    pub fn read() -> Self {
        let cpu = read("/proc/cpuinfo").unwrap_or_default();
        let hypervisor = |l: &str| l.split_once(':').is_some_and(|(k, v)| k.trim() == "flags" && v.split_whitespace().any(|f| f == "hypervisor"));
        Self {
            platform: std::env::consts::OS.to_owned(),
            arch: std::env::consts::ARCH.to_owned(),
            kernel: rustix::system::uname().release().to_string_lossy().into_owned(),
            boot_id: boot_id(),
            uid: rustix::process::geteuid().as_raw(),
            cgroup: cgroup_version(),
            vm: cpu.lines().any(hypervisor),
            // Without the list nobody knows that there is none.
            swap: read("/proc/swaps").is_none_or(|s| s.lines().count() > 1),
        }
    }
}
/// The number of this start of the host.
#[must_use]
pub fn boot_id() -> Option<String> {
    read("/proc/sys/kernel/random/boot_id")
}

// ---------------------------------------------------------------- cgroups
const V1: [&str; 4] = ["memory", "pids", "cpu", "cpuacct"];
fn parents(v: u8) -> Vec<PathBuf> {
    if v == 2 { vec![PathBuf::from(format!("{CG}/dsi"))] } else { V1.iter().map(|c| PathBuf::from(format!("{CG}/{c}/dsi"))).collect() }
}
/// The folders of one job, one for each controller in version 1.
#[must_use]
pub fn cgroup_dirs(id: &str) -> Vec<PathBuf> {
    cgroup_version().map_or_else(Vec::new, |v| parents(v).into_iter().map(|p| p.join(id)).collect())
}
/// One value that a job's cgroup needs.
pub struct Setting {
    dir: usize,
    /// The file that takes the value.
    pub file: &'static str,
    value: String,
    /// The kernel can lack it. Then the host check has to cover it.
    optional: bool,
}
/// Every value for these limits.
#[must_use]
pub fn settings(version: u8, l: &Limits) -> Vec<Setting> {
    let s = |dir, file, value: String| Setting { dir, file, value, optional: file.contains("sw") };
    let (memory, pids, quota) = (l.memory_bytes.to_string(), l.processes.to_string(), l.cpu_millicores * 100);
    if version == 2 {
        let swap = s(0, "memory.swap.max", "0".to_owned());
        return vec![
            s(0, "memory.max", memory),
            s(0, "memory.oom.group", "1".to_owned()),
            swap,
            s(0, "pids.max", pids),
            s(0, "cpu.max", format!("{quota} 100000")),
        ];
    }
    let period = s(2, "cpu.cfs_period_us", "100000".to_owned());
    vec![
        s(0, "memory.limit_in_bytes", memory.clone()),
        s(0, "memory.memsw.limit_in_bytes", memory),
        s(1, "pids.max", pids),
        period,
        s(2, "cpu.cfs_quota_us", quota.to_string()),
    ]
}

/// Makes the cgroup of one job and returns the files that a process joins it with.
pub fn create_cgroup(id: &str, settings: &[Setting]) -> Result<Vec<PathBuf>> {
    let Some(v) = cgroup_version() else { return no("cgroup_unavailable") };
    let dirs = cgroup_dirs(id);
    let make = || -> std::io::Result<()> {
        for p in parents(v) {
            fs::create_dir_all(&p)?;
        }
        if v == 2 {
            for p in [CG.to_owned(), format!("{CG}/dsi")] {
                fs::write(format!("{p}/cgroup.subtree_control"), "+memory +pids +cpu")?;
            }
        }
        for d in &dirs {
            fs::create_dir(d)?;
        }
        for s in settings {
            let f = dirs.get(s.dir).ok_or(ErrorKind::NotFound)?.join(s.file);
            if !s.optional || f.exists() {
                fs::write(f, &s.value)?;
            }
        }
        Ok(())
    };
    if let Err(e) = make() {
        remove_cgroup(id)?;
        return Err(refusal("cgroup_setup_failed", e.raw_os_error().map_or_else(String::new, |n| n.to_string())));
    }
    Ok(dirs.iter().map(|d| d.join("cgroup.procs")).collect())
}

/// What the processes of a job have used so far.
#[derive(Clone, Copy, Debug, Default)]
pub struct Used {
    /// CPU time of all processes.
    pub cpu_ms: Option<i64>,
    /// How often the kernel held the job back.
    pub cpu_throttled: Option<i64>,
    /// The most memory at once.
    pub memory_peak: Option<i64>,
    /// Processes that the kernel ended for lack of memory.
    pub oom_kills: Option<i64>,
}
/// Of the job `id`. A value that cannot be read is nothing.
#[must_use]
pub fn cgroup_usage(id: &str) -> Used {
    let dirs = cgroup_dirs(id);
    let field = |f: PathBuf, key: &str| -> Option<i64> { read(f)?.lines().find_map(|l| l.strip_prefix(key)?.strip_prefix(' ')?.parse().ok()) };
    let one = |f: PathBuf| -> Option<i64> { read(f)?.parse().ok() };
    match dirs.as_slice() {
        [d] => Used {
            cpu_ms: field(d.join("cpu.stat"), "usage_usec").map(|n| n / 1000),
            cpu_throttled: field(d.join("cpu.stat"), "nr_throttled"),
            memory_peak: one(d.join("memory.peak")),
            oom_kills: field(d.join("memory.events"), "oom_kill"),
        },
        [memory, _, cpu, acct] => Used {
            cpu_ms: one(acct.join("cpuacct.usage")).map(|n| n / 1_000_000),
            cpu_throttled: field(cpu.join("cpu.stat"), "nr_throttled"),
            memory_peak: one(memory.join("memory.max_usage_in_bytes")),
            oom_kills: field(memory.join("memory.oom_control"), "oom_kill"),
        },
        _ => Used::default(),
    }
}

/// Every process of the job. A folder that is gone has none. One that cannot be read is an error and never an empty one.
pub fn members(id: &str) -> Result<BTreeSet<i32>> {
    let mut all = BTreeSet::new();
    for d in cgroup_dirs(id) {
        match fs::read_to_string(d.join("cgroup.procs")) {
            Ok(s) => all.extend(s.lines().filter_map(|l| l.parse::<i32>().ok())),
            Err(e) if e.kind() == ErrorKind::NotFound => {}
            // A cgroup that is being removed.
            Err(e) if e.raw_os_error() == Some(19) => {}
            Err(_) => return no("process_cleanup_failed"),
        }
    }
    Ok(all)
}
const PAUSE: Duration = Duration::from_millis(5);
/// Kills every member and returns only when none is left.
pub fn kill_cgroup(id: &str) -> Result<()> {
    let until = Instant::now() + Duration::from_secs(5);
    loop {
        let pids = members(id)?;
        if pids.is_empty() {
            return Ok(());
        }
        if Instant::now() > until {
            return Err(refusal("process_cleanup_failed", pids.len().to_string()));
        }
        let at_once = cgroup_dirs(id).first().map(|d| d.join("cgroup.kill")).filter(|f| f.exists());
        if at_once.is_none_or(|f| fs::write(f, "1").is_err()) {
            for pid in pids.into_iter().filter(|p| *p > 1).filter_map(Pid::from_raw) {
                // It may be gone already. The next round looks.
                let _ = kill_process(pid, Signal::KILL);
            }
        }
        std::thread::sleep(PAUSE);
    }
}
/// Removes the empty cgroup of a job.
pub fn remove_cgroup(id: &str) -> Result<()> {
    for d in cgroup_dirs(id) {
        let mut left = 200;
        while let Err(e) = fs::remove_dir(&d) {
            if e.kind() == ErrorKind::NotFound {
                break;
            }
            if left == 0 {
                return no("cgroup_cleanup_failed");
            }
            left -= 1;
            std::thread::sleep(PAUSE);
        }
    }
    Ok(())
}
/// The jobs that have a cgroup.
#[must_use]
pub fn list_cgroups() -> BTreeSet<String> {
    let entries = parents(cgroup_version().unwrap_or(1)).into_iter().filter_map(|p| fs::read_dir(p).ok()).flatten().flatten();
    entries.filter(|e| e.file_type().is_ok_and(|t| t.is_dir())).map(|e| e.file_name().to_string_lossy().into_owned()).collect()
}

// ----------------------------------------------------------------- mounts
/// A file system in memory for the work of one job.
pub fn mount_tmpfs(path: &Path, bytes: u64, inodes: u64, uid: u32) -> Result<()> {
    let options = CString::new(format!("size={bytes},nr_inodes={inodes},mode=0755,uid={uid},gid={uid}"));
    let done = options.is_ok_and(|o| mount("dsi-work", path, "tmpfs", MountFlags::NOSUID | MountFlags::NODEV, o.as_c_str()).is_ok());
    if done { Ok(()) } else { no("mount_failed") }
}
/// Mount points at or below `prefix`, the deepest first.
#[must_use]
pub fn mounts_under(prefix: &Path) -> Vec<PathBuf> {
    let plain = |s: &str| {
        // The kernel writes a space, a tab, a line end and a backslash as an octal number.
        let mut out = String::new();
        let mut rest = s;
        while let Some(i) = rest.find('\\') {
            let (before, after) = rest.split_at(i);
            out.push_str(before);
            let c = after.get(1..4).and_then(|o| u8::from_str_radix(o, 8).ok());
            out.push(c.map_or('\\', char::from));
            rest = after.get(if c.is_some() { 4 } else { 1 }..).unwrap_or("");
        }
        PathBuf::from(out + rest)
    };
    let info = read("/proc/self/mountinfo").unwrap_or_default();
    let mut all: Vec<PathBuf> = info.lines().filter_map(|l| l.split(' ').nth(4)).map(plain).filter(|m| m.starts_with(prefix)).collect();
    all.sort_by_key(|m| std::cmp::Reverse(m.as_os_str().len()));
    all
}
/// Takes every mount at or below `prefix` away.
pub fn unmount_under(prefix: &Path) -> Result<()> {
    for m in mounts_under(prefix) {
        if unmount(&m, UnmountFlags::NOFOLLOW).is_err() {
            return no("unmount_failed");
        }
    }
    Ok(())
}

// -------------------------------------------------------------- processes
/// The number of a process, its start and the start of the host. A number that is used again does not match.
#[must_use]
pub fn process_identity(pid: u32) -> Option<Value> {
    let stat = read(format!("/proc/{pid}/stat"))?;
    let start = stat.rsplit_once(')')?.1.split_whitespace().nth(19)?;
    Some(json!({ "pid": pid, "start": start, "boot_id": boot_id()? }))
}
/// Whether that very process still runs.
#[must_use]
pub fn is_alive(identity: &Value) -> bool {
    let pid = identity["pid"].as_u64().and_then(|p| u32::try_from(p).ok());
    pid.and_then(process_identity).is_some_and(|now| now == *identity)
}
